"""Closed-Set Supervised Comparator: U-Net++ with ConvNeXt-Small / ResNet Encoder + Focal+Dice Loss."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class _ConvBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int) -> None:
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.GELU(),
            nn.Conv2d(out_ch, out_ch, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.GELU(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class _MultiScaleEncoder(nn.Module):
    """4-stage pyramid encoder preferring ConvNeXt-Small (timm or torchvision)."""

    def __init__(
        self,
        encoder_name: str = "convnext_small.fb_in22k_ft_in1k",
        pretrained: bool = True,
        backend_preference: str | None = None,
    ) -> None:
        super().__init__()
        self._mode = "torchvision_convnext"

        def _init_timm() -> bool:
            try:
                import timm

                self.timm_enc = timm.create_model(encoder_name, pretrained=pretrained, features_only=True, out_indices=(0, 1, 2, 3))
                self.channels = list(self.timm_enc.feature_info.channels())
                self._mode = "timm"
                return True
            except Exception:
                return False

        def _init_torchvision() -> bool:
            try:
                from torchvision import models

                weights = models.ConvNeXt_Small_Weights.IMAGENET1K_V1 if pretrained else None
                base = models.convnext_small(weights=weights)
                self.s0 = nn.Sequential(base.features[0], base.features[1])
                self.s1 = nn.Sequential(base.features[2], base.features[3])
                self.s2 = nn.Sequential(base.features[4], base.features[5])
                self.s3 = nn.Sequential(base.features[6], base.features[7])
                self.channels = [96, 192, 384, 768]
                self._mode = "torchvision_convnext"
                return True
            except Exception:
                return False

        def _init_fallback() -> None:
            self._mode = "fallback"
            self.s0 = nn.Sequential(
                nn.Conv2d(3, 32, 4, stride=4), nn.BatchNorm2d(32), nn.GELU(),
            )
            self.s1 = nn.Sequential(nn.Conv2d(32, 64, 3, stride=2, padding=1), nn.BatchNorm2d(64), nn.GELU())
            self.s2 = nn.Sequential(nn.Conv2d(64, 128, 3, stride=2, padding=1), nn.BatchNorm2d(128), nn.GELU())
            self.s3 = nn.Sequential(nn.Conv2d(128, 256, 3, stride=2, padding=1), nn.BatchNorm2d(256), nn.GELU())
            self.channels = [32, 64, 128, 256]

        if backend_preference == "torchvision":
            if not _init_torchvision():
                _init_fallback()
        elif backend_preference == "fallback":
            _init_fallback()
        elif backend_preference == "timm":
            if not _init_timm():
                if not _init_torchvision():
                    _init_fallback()
        else:
            if not _init_timm():
                if not _init_torchvision():
                    _init_fallback()

    def forward(self, x: torch.Tensor) -> list[torch.Tensor]:
        if self._mode == "timm":
            return list(self.timm_enc(x))
        c0 = self.s0(x)
        c1 = self.s1(c0)
        c2 = self.s2(c1)
        c3 = self.s3(c2)
        return [c0, c1, c2, c3]


class FocalDiceLoss(nn.Module):
    """0.5 * Binary Focal Loss + 0.5 * Soft Dice Loss for imbalanced PCB surface defects."""

    def __init__(self, alpha: float = 0.75, gamma: float = 2.0, focal_weight: float = 0.5, dice_weight: float = 0.5) -> None:
        super().__init__()
        self.alpha = alpha
        self.gamma = gamma
        self.focal_weight = focal_weight
        self.dice_weight = dice_weight

    def forward(self, logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        logits_f = logits.float()
        targets_f = targets.float()
        bce = F.binary_cross_entropy_with_logits(logits_f, targets_f, reduction="none")
        probs = torch.sigmoid(logits_f)
        p_t = probs * targets_f + (1.0 - probs) * (1.0 - targets_f)
        alpha_t = self.alpha * targets_f + (1.0 - self.alpha) * (1.0 - targets_f)
        focal = (alpha_t * ((1.0 - p_t) ** self.gamma) * bce).mean()

        inter = (probs * targets_f).sum(dim=(1, 2, 3))
        denom = probs.sum(dim=(1, 2, 3)) + targets_f.sum(dim=(1, 2, 3))
        dice_loss = (1.0 - (2.0 * inter + 1.0) / (denom + 1.0)).mean()
        return self.focal_weight * focal + self.dice_weight * dice_loss


class UNetPlusPlusModel(nn.Module):
    """Nested U-Net++ with ConvNeXt-Small encoder for fair Closed-Set Supervised Comparison (E2)."""

    def __init__(
        self,
        encoder_name: str = "convnext_small.fb_in22k_ft_in1k",
        pretrained: bool = True,
        decoder_channels: tuple[int, int, int] = (256, 128, 64),
        topk_score_ratio: float = 0.005,
        backend_preference: str | None = None,
    ) -> None:
        super().__init__()
        self.encoder = _MultiScaleEncoder(
            encoder_name=encoder_name, pretrained=pretrained, backend_preference=backend_preference
        )
        c0, c1, c2, c3 = self.encoder.channels
        d2, d1, d0 = decoder_channels
        self.topk_score_ratio = topk_score_ratio

        # Nested U-Net++ nodes
        self.x2_1 = _ConvBlock(c2 + c3, d2)
        self.x1_1 = _ConvBlock(c1 + c2, d1)
        self.x0_1 = _ConvBlock(c0 + c1, d0)

        self.x1_2 = _ConvBlock(c1 + d1 + d2, d1)
        self.x0_2 = _ConvBlock(c0 + d0 + d1, d0)

        self.x0_3 = _ConvBlock(c0 + d0 + d0 + d1, d0)

        self.seg_head = nn.Sequential(
            nn.Conv2d(d0, 32, kernel_size=3, padding=1),
            nn.GELU(),
            nn.Conv2d(32, 1, kernel_size=1),
        )
        self.loss_fn = FocalDiceLoss()

    def _up(self, x: torch.Tensor, ref: torch.Tensor) -> torch.Tensor:
        return F.interpolate(x, size=ref.shape[-2:], mode="bilinear", align_corners=False)

    def forward_logits(self, x: torch.Tensor) -> torch.Tensor:
        x0_0, x1_0, x2_0, x3_0 = self.encoder(x)
        x2_1 = self.x2_1(torch.cat([x2_0, self._up(x3_0, x2_0)], dim=1))
        x1_1 = self.x1_1(torch.cat([x1_0, self._up(x2_0, x1_0)], dim=1))
        x0_1 = self.x0_1(torch.cat([x0_0, self._up(x1_0, x0_0)], dim=1))

        x1_2 = self.x1_2(torch.cat([x1_0, x1_1, self._up(x2_1, x1_0)], dim=1))
        x0_2 = self.x0_2(torch.cat([x0_0, x0_1, self._up(x1_1, x0_0)], dim=1))

        x0_3 = self.x0_3(torch.cat([x0_0, x0_1, x0_2, self._up(x1_2, x0_0)], dim=1))
        logits_s4 = self.seg_head(x0_3)
        return F.interpolate(logits_s4, size=x.shape[-2:], mode="bilinear", align_corners=False)

    def compute_loss(self, x: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        logits = self.forward_logits(x)
        return self.loss_fn(logits, mask)

    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        logits = self.forward_logits(x)
        probs = torch.sigmoid(logits.float())
        flat = probs.flatten(1)
        topk_n = max(1, int(round(flat.shape[1] * self.topk_score_ratio)))
        img_score = torch.topk(flat, k=topk_n, dim=1).values.mean(dim=1)
        return {
            "logits": logits,
            "anomaly_map": probs,
            "image_score": img_score,
        }
