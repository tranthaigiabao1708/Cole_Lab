"""PatchCore (WideResNet-50-2 + Greedy K-Center Coreset + Faiss/PyTorch kNN) Baseline."""

from __future__ import annotations

import math
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F


def gaussian_blur_2d(x: torch.Tensor, sigma: float = 4.0) -> torch.Tensor:
    """Separable 2D Gaussian blur on (B, 1, H, W) anomaly maps."""
    if sigma <= 0:
        return x
    radius = max(1, int(math.ceil(3.0 * sigma)))
    coords = torch.arange(-radius, radius + 1, device=x.device, dtype=x.dtype)
    k1d = torch.exp(-(coords**2) / (2.0 * sigma * sigma))
    k1d = k1d / k1d.sum()
    kh = k1d.view(1, 1, 1, -1)
    kv = k1d.view(1, 1, -1, 1)
    x = F.pad(x, (radius, radius, 0, 0), mode="reflect")
    x = F.conv2d(x, kh)
    x = F.pad(x, (0, 0, radius, radius), mode="reflect")
    x = F.conv2d(x, kv)
    return x


class PatchCoreModel(nn.Module):
    """WideResNet-50-2 local patch memory bank model (Roth et al., CVPR 2022)."""

    def __init__(
        self,
        pretrained: bool = True,
        coreset_ratio: float = 0.10,
        k_neighbors: int = 9,
        proj_dim: int = 128,
        blur_sigma: float = 4.0,
        backend_preference: str | None = None,
    ) -> None:
        super().__init__()
        self.using_fallback_backbone = False

        def _init_timm() -> int | None:
            try:
                import timm

                self._timm_enc = timm.create_model("wide_resnet50_2", pretrained=pretrained, features_only=True, out_indices=(2, 3))
                self._backend = "timm"
                return sum(self._timm_enc.feature_info.channels())
            except Exception:
                return None

        def _init_torchvision() -> int | None:
            try:
                from torchvision import models

                weights = models.Wide_ResNet50_2_Weights.IMAGENET1K_V1 if pretrained else None
                backbone = models.wide_resnet50_2(weights=weights)
                self.stem = nn.Sequential(backbone.conv1, backbone.bn1, backbone.relu, backbone.maxpool)
                self.layer1 = backbone.layer1
                self.layer2 = backbone.layer2
                self.layer3 = backbone.layer3
                self._backend = "torchvision"
                return 1536
            except Exception:
                return None

        def _init_fallback() -> int:
            self.using_fallback_backbone = True
            self._backend = "fallback"
            self.fb_s2 = nn.Sequential(
                nn.Conv2d(3, 64, 3, stride=2, padding=1), nn.ReLU(inplace=True),
                nn.Conv2d(64, 128, 3, stride=2, padding=1), nn.ReLU(inplace=True),
                nn.Conv2d(128, 128, 3, stride=2, padding=1), nn.ReLU(inplace=True),
            )
            self.fb_s3 = nn.Sequential(nn.Conv2d(128, 256, 3, stride=2, padding=1), nn.ReLU(inplace=True))
            return 384

        feat_dim: int | None = None
        if backend_preference == "torchvision":
            feat_dim = _init_torchvision()
        elif backend_preference == "fallback":
            feat_dim = _init_fallback()
        elif backend_preference == "timm":
            feat_dim = _init_timm() or _init_torchvision()
        else:
            feat_dim = _init_timm() or _init_torchvision()
        if feat_dim is None:
            feat_dim = _init_fallback()

        for p in self.parameters():
            p.requires_grad = False

        self.coreset_ratio = coreset_ratio
        self.k_neighbors = k_neighbors
        self.proj_dim = proj_dim
        self.blur_sigma = blur_sigma
        self.register_buffer("memory_bank", torch.empty(0, feat_dim))
        self._faiss_index: Any = None

    def _load_from_state_dict(
        self, state_dict, prefix, local_metadata, strict, missing_keys, unexpected_keys, error_msgs
    ) -> None:
        key = prefix + "memory_bank"
        if key in state_dict:
            self.memory_bank = torch.empty_like(state_dict[key])
        super()._load_from_state_dict(
            state_dict, prefix, local_metadata, strict, missing_keys, unexpected_keys, error_msgs
        )

    @torch.no_grad()
    def extract_patch_features(self, x: torch.Tensor) -> tuple[torch.Tensor, tuple[int, int]]:
        self.eval()
        if self._backend == "timm":
            f2, f3 = self._timm_enc(x)
        elif self._backend == "torchvision":
            h = self.stem(x)
            h = self.layer1(h)
            f2 = self.layer2(h)
            f3 = self.layer3(f2)
        else:
            f2 = self.fb_s2(x)
            f3 = self.fb_s3(f2)

        f2 = F.avg_pool2d(f2, kernel_size=3, stride=1, padding=1)
        f3 = F.avg_pool2d(f3, kernel_size=3, stride=1, padding=1)
        f3_up = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)

        feat = torch.cat([f2, f3_up], dim=1)  # (B, 1536, gh, gw)
        feat = F.normalize(feat, p=2, dim=1)
        b, c, gh, gw = feat.shape
        patches = feat.permute(0, 2, 3, 1).reshape(b, gh * gw, c)
        return patches, (gh, gw)

    @torch.no_grad()
    def fit_memory_bank(self, dataloader: Any, device: torch.device, max_samples_before_coreset: int = 120000) -> dict[str, Any]:
        self.to(device).eval()
        all_chunks: list[torch.Tensor] = []
        total_patches = 0
        n_batches = max(1, len(dataloader)) if hasattr(dataloader, "__len__") else 200
        per_batch_cap = max(512, (max_samples_before_coreset // n_batches) + 1)

        for batch in dataloader:
            imgs = batch["image"].to(device, non_blocking=True)
            patches, _ = self.extract_patch_features(imgs)
            flat = patches.reshape(-1, patches.shape[-1]).float()
            total_patches += int(flat.shape[0])
            if flat.shape[0] > per_batch_cap:
                idx = torch.randperm(flat.shape[0], device=flat.device)[:per_batch_cap]
                flat = flat[idx]
            all_chunks.append(flat.cpu())

        bank_full = torch.cat(all_chunks, dim=0)
        if bank_full.shape[0] > max_samples_before_coreset:
            perm = torch.randperm(bank_full.shape[0])[:max_samples_before_coreset]
            bank_full = bank_full[perm]

        target_n = max(16, int(round(bank_full.shape[0] * self.coreset_ratio)))
        coreset_idx = self._greedy_kcenter_coreset(bank_full, target_n, device=device)
        self.memory_bank = bank_full[coreset_idx].to(device)
        self._build_faiss_index()
        return {
            "total_extracted_patches": total_patches,
            "coreset_size": int(self.memory_bank.shape[0]),
            "memory_bank_mb": round(self.memory_bank.element_size() * self.memory_bank.nelement() / (1024**2), 2),
        }

    @torch.no_grad()
    def _greedy_kcenter_coreset(self, features: torch.Tensor, target_n: int, device: torch.device) -> torch.Tensor:
        n, d = features.shape
        if target_n >= n:
            return torch.arange(n, dtype=torch.long)
        # Random Johnson-Lindenstrauss projection for fast k-center selection
        proj = torch.randn(d, min(self.proj_dim, d), device=device) / math.sqrt(min(self.proj_dim, d))
        feats_dev = features.to(device)
        z = feats_dev @ proj
        selected = torch.empty(target_n, dtype=torch.long, device=device)
        first = int(torch.randint(0, n, (1,), device=device).item())
        selected[0] = first
        min_dists = torch.cdist(z, z[first : first + 1], p=2).squeeze(1)

        for i in range(1, target_n):
            next_idx = int(torch.argmax(min_dists).item())
            selected[i] = next_idx
            d_new = torch.cdist(z, z[next_idx : next_idx + 1], p=2).squeeze(1)
            min_dists = torch.minimum(min_dists, d_new)
        return selected.cpu()

    def _build_faiss_index(self) -> None:
        self._faiss_index = None
        if self.memory_bank.numel() == 0:
            return
        try:
            import faiss  # type: ignore

            # Only use Faiss when GPU resources exist or when running on CPU;
            # on CUDA without faiss-gpu, PyTorch chunked torch.cdist on GPU is >100x faster than faiss-cpu!
            if self.memory_bank.is_cuda and not hasattr(faiss, "StandardGpuResources"):
                self._faiss_index = None
                return
            dim = self.memory_bank.shape[1]
            index = faiss.IndexFlatL2(dim)
            if self.memory_bank.is_cuda and hasattr(faiss, "StandardGpuResources"):
                res = faiss.StandardGpuResources()
                index = faiss.index_cpu_to_gpu(res, 0, index)
            index.add(self.memory_bank.detach().float().cpu().numpy())
            self._faiss_index = index
        except Exception:
            self._faiss_index = None

    @torch.no_grad()
    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        if self.memory_bank.numel() == 0:
            raise RuntimeError("PatchCore memory_bank is empty. Run fit_memory_bank() first.")
        patches, (gh, gw) = self.extract_patch_features(x)
        b, n_p, d = patches.shape
        flat = patches.reshape(b * n_p, d).float()
        k = min(self.k_neighbors, int(self.memory_bank.shape[0]))

        if self._faiss_index is not None:
            dists_sq, _ = self._faiss_index.search(flat.cpu().numpy(), k)
            dists = torch.from_numpy(dists_sq).clamp_min(0.0).sqrt().to(x.device)
        else:
            bank = self.memory_bank.to(x.device, dtype=torch.float32)
            # Chunked cdist to prevent VRAM spikes
            chunks = []
            chunk_sz = 2048
            for start in range(0, flat.shape[0], chunk_sz):
                cd = torch.cdist(flat[start : start + chunk_sz], bank, p=2)
                topk_d, _ = torch.topk(cd, k=k, dim=1, largest=False)
                chunks.append(topk_d)
            dists = torch.cat(chunks, dim=0)

        min_d = dists[:, 0]  # (B*N_p,)
        # PatchCore reweighting on image-level score
        pmap = min_d.view(b, 1, gh, gw)
        pmap_up = F.interpolate(pmap, size=x.shape[-2:], mode="bilinear", align_corners=False)
        pmap_smooth = gaussian_blur_2d(pmap_up, sigma=self.blur_sigma)

        # Max patch with k-neighbor density reweighting
        dists_b = dists.view(b, n_p, k)
        max_idx = torch.argmax(dists_b[:, :, 0], dim=1)
        batch_idx = torch.arange(b, device=x.device)
        top_k_for_max = dists_b[batch_idx, max_idx]  # (B, k)
        weights = torch.softmax(top_k_for_max, dim=1)[:, 0]
        img_score = (1.0 - weights) * top_k_for_max[:, 0] + 0.5 * top_k_for_max[:, 0]

        return {
            "anomaly_map": pmap_smooth,
            "image_score": img_score,
        }
