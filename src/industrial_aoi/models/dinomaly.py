"""Dinomaly (CVPR 2025): Unified Multi-Class Open-Set Anomaly Detection with DINOv2-ViT-B/14."""

from __future__ import annotations

import math
import os
from typing import Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F

from industrial_aoi.models.patchcore import gaussian_blur_2d


class _SDPATransformerBlock(nn.Module):
    """Transformer decoder block leveraging PyTorch native SDPA / FlashAttention (BF16-friendly)."""

    def __init__(self, dim: int, num_heads: int = 12, mlp_ratio: float = 4.0, drop: float = 0.0) -> None:
        super().__init__()
        self.norm1 = nn.LayerNorm(dim)
        self.num_heads = num_heads
        self.head_dim = dim // num_heads
        self.qkv = nn.Linear(dim, dim * 3, bias=True)
        self.proj = nn.Linear(dim, dim)
        self.drop = nn.Dropout(drop)
        self.norm2 = nn.LayerNorm(dim)
        hidden = int(dim * mlp_ratio)
        self.mlp = nn.Sequential(
            nn.Linear(dim, hidden),
            nn.GELU(),
            nn.Dropout(drop),
            nn.Linear(hidden, dim),
            nn.Dropout(drop),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, n, c = x.shape
        qkv = self.qkv(self.norm1(x)).reshape(b, n, 3, self.num_heads, self.head_dim).permute(2, 0, 3, 1, 4)
        q, k, v = qkv.unbind(0)
        attn = F.scaled_dot_product_attention(q, k, v, dropout_p=0.0)
        attn = attn.transpose(1, 2).reshape(b, n, c)
        x = x + self.drop(self.proj(attn))
        x = x + self.mlp(self.norm2(x))
        return x


class _PurePyTorchPatch14Encoder(nn.Module):
    """Lightweight Patch-14 ViT encoder fallback strictly for offline CI unit tests when timm is absent."""

    def __init__(self, embed_dim: int = 384, depth: int = 10, num_heads: int = 6, patch_size: int = 14) -> None:
        super().__init__()
        self.embed_dim = embed_dim
        self.patch_size = patch_size
        self.patch_embed = nn.Conv2d(3, embed_dim, kernel_size=patch_size, stride=patch_size)
        self.blocks = nn.ModuleList([_SDPATransformerBlock(embed_dim, num_heads=num_heads) for _ in range(depth)])
        self.norm = nn.LayerNorm(embed_dim)
        for p in self.parameters():
            p.requires_grad = False

    def forward_intermediates(self, x: torch.Tensor, layer_indices: Sequence[int]) -> tuple[list[torch.Tensor], tuple[int, int]]:
        feat = self.patch_embed(x)  # (B, C, gh, gw)
        gh, gw = feat.shape[-2], feat.shape[-1]
        tokens = feat.flatten(2).transpose(1, 2)  # (B, N, C)
        out: list[torch.Tensor] = []
        wanted = set(layer_indices)
        for i, blk in enumerate(self.blocks):
            tokens = blk(tokens)
            if i in wanted:
                out.append(self.norm(tokens))
        return out, (gh, gw)


class _TimmDINOv2Encoder(nn.Module):
    """Frozen DINOv2-ViT-B/14 encoder backed by timm with dynamic resolution support (224/392/518/784px)."""

    def __init__(self, model_name: str, fallback_name: str, pretrained: bool = True) -> None:
        super().__init__()
        if pretrained:
            os.environ["HF_HUB_OFFLINE"] = "0"
            os.environ["TRANSFORMERS_OFFLINE"] = "0"
            try:
                import huggingface_hub.constants as hf_c

                hf_c.HF_HUB_OFFLINE = False
            except Exception:
                pass
        import timm

        try:
            self.vit = timm.create_model(model_name, pretrained=pretrained, dynamic_img_size=True)
        except Exception:
            self.vit = timm.create_model(fallback_name, pretrained=pretrained, dynamic_img_size=True)
        self.vit.eval()
        for p in self.vit.parameters():
            p.requires_grad = False
        self.embed_dim = int(self.vit.embed_dim)
        self.patch_size = int(self.vit.patch_embed.patch_size[0])
        self.num_prefix_tokens = int(getattr(self.vit, "num_prefix_tokens", 1))

    @torch.no_grad()
    def forward_intermediates(self, x: torch.Tensor, layer_indices: Sequence[int]) -> tuple[list[torch.Tensor], tuple[int, int]]:
        self.vit.eval()
        h, w = x.shape[-2], x.shape[-1]
        gh, gw = h // self.patch_size, w // self.patch_size
        tokens = self.vit.patch_embed(x)
        tokens = self.vit._pos_embed(tokens)
        tokens = self.vit.patch_drop(tokens)
        tokens = self.vit.norm_pre(tokens)

        out: list[torch.Tensor] = []
        wanted = set(layer_indices)
        for i, blk in enumerate(self.vit.blocks):
            tokens = blk(tokens)
            if i in wanted:
                spatial = tokens[:, self.num_prefix_tokens :, :]
                out.append(self.vit.norm(spatial))
        return out, (gh, gw)


class DinomalyModel(nn.Module):
    """Dinomaly Unified Multi-Class Anomaly Localization (Guo et al., CVPR 2025).

    Architecture:
      1. Frozen DINOv2-ViT-B/14 encoder extracting layers [2..9] grouped into 2 semantic groups.
      2. Noisy MLP Bottleneck (heavy dropout preventing identity shortcut).
      3. Trainable Transformer Decoder (SDPA) reconstructing both encoder feature groups.
      4. Loose-Constraint Hard-Mining Cosine Distance Loss.
    """

    def __init__(
        self,
        encoder_name: str = "vit_base_patch14_reg4_dinov2.lvd142m",
        fallback_encoder_name: str = "vit_base_patch14_dinov2.lvd142m",
        pretrained: bool = True,
        decoder_depth: int = 8,
        bottleneck_dropout: float = 0.3,
        blur_sigma: float = 4.0,
        topk_score_ratio: float = 0.01,
        backend_preference: str | None = None,
    ) -> None:
        super().__init__()
        self.layer_indices = (2, 3, 4, 5, 6, 7, 8, 9)
        self.blur_sigma = blur_sigma
        self.topk_score_ratio = topk_score_ratio

        if backend_preference == "fallback":
            self.encoder = _PurePyTorchPatch14Encoder(embed_dim=384, depth=10, num_heads=6, patch_size=14)
            self.using_fallback_encoder = True
        else:
            try:
                import timm  # noqa: F401

                self.encoder = _TimmDINOv2Encoder(encoder_name, fallback_encoder_name, pretrained=pretrained)
                self.using_fallback_encoder = False
            except Exception as exc:
                if pretrained:
                    raise RuntimeError(
                        f"Failed to load pretrained DINOv2 encoder ({encoder_name}). "
                        f"Check internet/HF_HUB_OFFLINE=0 instead of silently using random weights: {exc}"
                    ) from exc
                self.encoder = _PurePyTorchPatch14Encoder(embed_dim=384, depth=10, num_heads=6, patch_size=14)
                self.using_fallback_encoder = True

        dim = int(self.encoder.embed_dim)
        num_heads = 12 if dim % 12 == 0 else 6
        self.embed_dim = dim
        self.patch_size = int(self.encoder.patch_size)

        # Noisy bottleneck (prevents identity copy of anomalies)
        self.bottleneck = nn.Sequential(
            nn.Dropout(p=bottleneck_dropout),
            nn.Linear(dim, dim),
            nn.GELU(),
            nn.Dropout(p=bottleneck_dropout),
            nn.Linear(dim, dim),
        )
        self.decoder = nn.ModuleList(
            [_SDPATransformerBlock(dim=dim, num_heads=num_heads, mlp_ratio=4.0, drop=0.0) for _ in range(decoder_depth)]
        )
        self.dec_norm = nn.LayerNorm(dim)

    def trainable_parameters(self):
        return list(self.bottleneck.parameters()) + list(self.decoder.parameters()) + list(self.dec_norm.parameters())

    def _encode_groups(self, x: torch.Tensor) -> tuple[list[torch.Tensor], tuple[int, int]]:
        with torch.no_grad():
            feats, grid_hw = self.encoder.forward_intermediates(x, self.layer_indices)
        # Group into 2 loose-constraint semantic groups: layers [2..5] and [6..9]
        g1 = torch.stack(feats[:4], dim=0).mean(dim=0)
        g2 = torch.stack(feats[4:], dim=0).mean(dim=0)
        return [g1, g2], grid_hw

    def _decode_groups(self, enc_groups: list[torch.Tensor]) -> list[torch.Tensor]:
        fused = (enc_groups[0] + enc_groups[1]) * 0.5
        h = self.bottleneck(fused)
        mid_idx = len(self.decoder) // 2
        dec_outputs: list[torch.Tensor] = []
        for idx, blk in enumerate(self.decoder):
            h = blk(h)
            if idx == mid_idx - 1:
                dec_outputs.append(self.dec_norm(h))
        dec_outputs.append(self.dec_norm(h))
        # Align high-level first / low-level second symmetrically with encoder groups
        return [dec_outputs[1], dec_outputs[0]]

    def compute_loss(
        self,
        x: torch.Tensor,
        hard_mining_p: float = 0.5,
    ) -> torch.Tensor:
        """Loose-Constraint Cosine Reconstruction Loss with Dynamic Hard Mining."""
        enc_groups, _ = self._encode_groups(x)
        dec_groups = self._decode_groups(enc_groups)

        total_loss = torch.tensor(0.0, device=x.device, dtype=torch.float32)
        for e, d in zip(enc_groups, dec_groups):
            e_n = F.normalize(e.float(), p=2, dim=-1)
            d_n = F.normalize(d.float(), p=2, dim=-1)
            cos_dist = 1.0 - (e_n * d_n).sum(dim=-1)  # (B, N)
            if hard_mining_p > 0.0:
                flat = cos_dist.reshape(-1)
                k = max(1, int(math.ceil(flat.numel() * (1.0 - min(hard_mining_p, 0.95)))))
                topk_vals, _ = torch.topk(flat, k=k, largest=True)
                # Combine hard-mined patches with full mean for gradient stability
                loss_g = 0.7 * topk_vals.mean() + 0.3 * flat.mean()
            else:
                loss_g = cos_dist.mean()
            total_loss = total_loss + loss_g
        return total_loss / float(len(enc_groups))

    @torch.no_grad()
    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        enc_groups, (gh, gw) = self._encode_groups(x)
        dec_groups = self._decode_groups(enc_groups)

        dist_maps = []
        for e, d in zip(enc_groups, dec_groups):
            e_n = F.normalize(e.float(), p=2, dim=-1)
            d_n = F.normalize(d.float(), p=2, dim=-1)
            cos_dist = (1.0 - (e_n * d_n).sum(dim=-1)).clamp_min(0.0)  # (B, N)
            dist_maps.append(cos_dist.view(x.shape[0], 1, gh, gw))

        pmap = torch.stack(dist_maps, dim=0).mean(dim=0)  # (B, 1, gh, gw)
        pmap_up = F.interpolate(pmap, size=x.shape[-2:], mode="bilinear", align_corners=False)
        pmap_smooth = gaussian_blur_2d(pmap_up, sigma=self.blur_sigma)

        flat = pmap_smooth.flatten(1)
        topk_n = max(1, int(round(flat.shape[1] * self.topk_score_ratio)))
        img_score = torch.topk(flat, k=topk_n, dim=1).values.mean(dim=1)

        return {
            "anomaly_map": pmap_smooth,
            "image_score": img_score,
        }
