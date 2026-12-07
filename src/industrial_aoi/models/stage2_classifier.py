"""Stage-2 Multi-Scale 6-Channel ROI Defect Classifier with Temperature Scaling & UNKNOWN_DEFECT Gate."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class Stage2ROIClassifier(nn.Module):
    """ConvNeXt-Small adapted cleanly to 6 input channels [tight ROI | 2x context ROI]."""

    def __init__(
        self,
        num_classes: int,
        class_names: list[str],
        backbone_name: str = "convnext_small.fb_in22k_ft_in1k",
        pretrained: bool = True,
        in_chans: int = 6,
        backend_preference: str | None = None,
    ) -> None:
        super().__init__()
        self.num_classes = num_classes
        self.class_names = list(class_names)
        self.register_buffer("temperature", torch.tensor(1.0))
        self.register_buffer("unknown_reject_tau", torch.tensor(0.55))

        def _init_timm() -> bool:
            try:
                import timm

                self.net = timm.create_model(
                    backbone_name,
                    pretrained=pretrained,
                    in_chans=in_chans,
                    num_classes=num_classes,
                )
                return True
            except Exception:
                return False

        def _init_torchvision() -> bool:
            try:
                from torchvision import models

                weights = models.ConvNeXt_Small_Weights.IMAGENET1K_V1 if pretrained else None
                net = models.convnext_small(weights=weights)
                old_conv: nn.Conv2d = net.features[0][0]
                new_conv = nn.Conv2d(
                    in_chans,
                    old_conv.out_channels,
                    kernel_size=old_conv.kernel_size,
                    stride=old_conv.stride,
                    padding=old_conv.padding,
                    bias=old_conv.bias is not None,
                )
                with torch.no_grad():
                    if in_chans == 6:
                        new_conv.weight[:, :3].copy_(old_conv.weight * 0.5)
                        new_conv.weight[:, 3:6].copy_(old_conv.weight * 0.5)
                    if old_conv.bias is not None and new_conv.bias is not None:
                        new_conv.bias.copy_(old_conv.bias)
                net.features[0][0] = new_conv
                in_feat = net.classifier[2].in_features
                net.classifier[2] = nn.Linear(in_feat, num_classes)
                self.net = net
                return True
            except Exception:
                return False

        def _init_fallback() -> None:
            self.net = nn.Sequential(
                nn.Conv2d(in_chans, 32, 3, stride=2, padding=1), nn.BatchNorm2d(32), nn.GELU(),
                nn.Conv2d(32, 64, 3, stride=2, padding=1), nn.BatchNorm2d(64), nn.GELU(),
                nn.Conv2d(64, 128, 3, stride=2, padding=1), nn.BatchNorm2d(128), nn.GELU(),
                nn.AdaptiveAvgPool2d(1),
                nn.Flatten(),
                nn.Linear(128, num_classes),
            )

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

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)

    def calibrated_probs(self, x: torch.Tensor) -> torch.Tensor:
        logits = self.forward(x).float()
        return torch.softmax(logits / self.temperature.clamp_min(0.05), dim=-1)

    @torch.no_grad()
    def predict_with_open_set_reject(self, x: torch.Tensor) -> list[dict[str, object]]:
        self.eval()
        probs = self.calibrated_probs(x)
        max_p, pred_idx = probs.max(dim=-1)
        tau = float(self.unknown_reject_tau.item())
        results = []
        for p, idx in zip(max_p.tolist(), pred_idx.tolist()):
            if p < tau or idx >= len(self.class_names):
                results.append(
                    {
                        "defect_type": "UNKNOWN_DEFECT",
                        "confidence": round(float(p), 4),
                        "is_unknown": True,
                    }
                )
            else:
                results.append(
                    {
                        "defect_type": self.class_names[idx],
                        "confidence": round(float(p), 4),
                        "is_unknown": False,
                    }
                )
        return results


class FocalLabelSmoothingLoss(nn.Module):
    def __init__(self, gamma: float = 2.0, label_smoothing: float = 0.05, class_weights: torch.Tensor | None = None) -> None:
        super().__init__()
        self.gamma = gamma
        self.label_smoothing = label_smoothing
        self.class_weights = class_weights

    def forward(self, logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        ce = F.cross_entropy(
            logits.float(),
            targets,
            weight=self.class_weights.to(logits.device) if self.class_weights is not None else None,
            reduction="none",
            label_smoothing=self.label_smoothing,
        )
        pt = torch.exp(-ce)
        return (((1.0 - pt) ** self.gamma) * ce).mean()
