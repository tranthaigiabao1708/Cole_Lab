"""EfficientAD-M: Fast Asymmetric Student-Teacher + Autoencoder Anomaly Localizer."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from industrial_aoi.models.patchcore import gaussian_blur_2d


class PDNMedium(nn.Module):
    """Patch Description Network (Medium variant) from Batzner et al., WACV 2024."""

    def __init__(self, out_channels: int = 384) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(3, 256, kernel_size=4, padding=3),
            nn.ReLU(inplace=True),
            nn.AvgPool2d(kernel_size=2, stride=2, padding=1),
            nn.Conv2d(256, 512, kernel_size=4, padding=3),
            nn.ReLU(inplace=True),
            nn.AvgPool2d(kernel_size=2, stride=2, padding=1),
            nn.Conv2d(512, 512, kernel_size=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(512, 512, kernel_size=3, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(512, out_channels, kernel_size=4),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_channels, out_channels, kernel_size=1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class ConvAutoencoder(nn.Module):
    """Global structural autoencoder branch catching logical/missing-component PCB defects."""

    def __init__(self, out_channels: int = 384, latent_dim: int = 64) -> None:
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Conv2d(3, 32, kernel_size=4, stride=2, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(32, 32, kernel_size=4, stride=2, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(32, 64, kernel_size=4, stride=2, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(64, 64, kernel_size=4, stride=2, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(64, 64, kernel_size=4, stride=2, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(64, latent_dim, kernel_size=4, stride=2, padding=1),
        )
        self.decoder = nn.Sequential(
            nn.Upsample(scale_factor=2, mode="bilinear", align_corners=False),
            nn.Conv2d(latent_dim, 64, kernel_size=3, padding=1),
            nn.ReLU(inplace=True),
            nn.Upsample(scale_factor=2, mode="bilinear", align_corners=False),
            nn.Conv2d(64, 64, kernel_size=3, padding=1),
            nn.ReLU(inplace=True),
            nn.Upsample(scale_factor=2, mode="bilinear", align_corners=False),
            nn.Conv2d(64, 64, kernel_size=3, padding=1),
            nn.ReLU(inplace=True),
            nn.Upsample(scale_factor=2, mode="bilinear", align_corners=False),
            nn.Conv2d(64, 128, kernel_size=3, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(128, out_channels, kernel_size=3, padding=1),
        )

    def forward(self, x: torch.Tensor, target_hw: tuple[int, int]) -> torch.Tensor:
        z = self.encoder(x)
        y = self.decoder(z)
        if y.shape[-2:] != target_hw:
            y = F.interpolate(y, size=target_hw, mode="bilinear", align_corners=False)
        return y


class EfficientADModel(nn.Module):
    """High-FPS Student-Teacher + Autoencoder anomaly detector."""

    def __init__(self, out_channels: int = 384, blur_sigma: float = 2.0) -> None:
        super().__init__()
        self.out_channels = out_channels
        self.blur_sigma = blur_sigma
        self.teacher = PDNMedium(out_channels=out_channels)
        for p in self.teacher.parameters():
            p.requires_grad = False
        self.student = PDNMedium(out_channels=out_channels * 2)
        self.autoencoder = ConvAutoencoder(out_channels=out_channels)

        self.register_buffer("teacher_mean", torch.zeros(1, out_channels, 1, 1))
        self.register_buffer("teacher_std", torch.ones(1, out_channels, 1, 1))
        self.register_buffer("q_st_start", torch.tensor(0.0))
        self.register_buffer("q_st_end", torch.tensor(1.0))
        self.register_buffer("q_ae_start", torch.tensor(0.0))
        self.register_buffer("q_ae_end", torch.tensor(1.0))

    def trainable_parameters(self):
        return list(self.student.parameters()) + list(self.autoencoder.parameters())

    @torch.no_grad()
    def fit_teacher_stats(self, dataloader, device: torch.device, max_batches: int = 64) -> None:
        self.teacher.to(device).eval()
        means = []
        sq_means = []
        for idx, batch in enumerate(dataloader):
            if idx >= max_batches:
                break
            x = batch["image"].to(device, non_blocking=True)
            t = self.teacher(x).float()
            means.append(t.mean(dim=(0, 2, 3), keepdim=True))
            sq_means.append((t * t).mean(dim=(0, 2, 3), keepdim=True))
        if means:
            m = torch.stack(means, dim=0).mean(dim=0)
            v = (torch.stack(sq_means, dim=0).mean(dim=0) - m * m).clamp_min(1e-6)
            self.teacher_mean.copy_(m)
            self.teacher_std.copy_(v.sqrt())

    def compute_loss(self, x: torch.Tensor) -> torch.Tensor:
        with torch.no_grad():
            t_out = (self.teacher(x) - self.teacher_mean) / self.teacher_std.clamp_min(1e-5)
        s_out = self.student(x)
        s_st = s_out[:, : self.out_channels]
        s_ae = s_out[:, self.out_channels :]
        ae_out = self.autoencoder(x, target_hw=t_out.shape[-2:])

        # Hard-mining top 10% Student-Teacher MSE
        dist_st = (t_out - s_st) ** 2
        q90 = torch.quantile(dist_st.detach().float(), 0.9)
        loss_st = dist_st[dist_st >= q90].mean() if (dist_st >= q90).any() else dist_st.mean()

        loss_ae = ((t_out - ae_out) ** 2).mean()
        loss_stae = ((ae_out - s_ae) ** 2).mean()
        return loss_st + loss_ae + loss_stae

    @torch.no_grad()
    def calibrate_quantiles(self, dataloader, device: torch.device, max_batches: int = 32) -> None:
        self.to(device).eval()
        st_maps, ae_maps = [], []
        for idx, batch in enumerate(dataloader):
            if idx >= max_batches:
                break
            x = batch["image"].to(device, non_blocking=True)
            m_st, m_ae = self._raw_maps(x)
            st_maps.append(m_st.flatten().cpu())
            ae_maps.append(m_ae.flatten().cpu())
        if st_maps:
            st_all = torch.cat(st_maps)
            ae_all = torch.cat(ae_maps)
            self.q_st_start.fill_(float(torch.quantile(st_all, 0.90)))
            self.q_st_end.fill_(float(torch.quantile(st_all, 0.995)))
            self.q_ae_start.fill_(float(torch.quantile(ae_all, 0.90)))
            self.q_ae_end.fill_(float(torch.quantile(ae_all, 0.995)))

    def _raw_maps(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        t_out = (self.teacher(x) - self.teacher_mean) / self.teacher_std.clamp_min(1e-5)
        s_out = self.student(x)
        s_st = s_out[:, : self.out_channels]
        s_ae = s_out[:, self.out_channels :]
        ae_out = self.autoencoder(x, target_hw=t_out.shape[-2:])
        map_st = ((t_out - s_st) ** 2).mean(dim=1, keepdim=True)
        map_ae = ((ae_out - s_ae) ** 2).mean(dim=1, keepdim=True)
        return map_st.float(), map_ae.float()

    @torch.no_grad()
    def forward(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        map_st, map_ae = self._raw_maps(x)
        denom_st = (self.q_st_end - self.q_st_start).clamp_min(1e-5)
        denom_ae = (self.q_ae_end - self.q_ae_start).clamp_min(1e-5)
        norm_st = (map_st - self.q_st_start) / denom_st
        norm_ae = (map_ae - self.q_ae_start) / denom_ae
        combined = (0.5 * norm_st + 0.5 * norm_ae).clamp_min(0.0)
        pmap_up = F.interpolate(combined, size=x.shape[-2:], mode="bilinear", align_corners=False)
        pmap_smooth = gaussian_blur_2d(pmap_up, sigma=self.blur_sigma)
        flat = pmap_smooth.flatten(1)
        topk_n = max(1, int(round(flat.shape[1] * 0.01)))
        img_score = torch.topk(flat, k=topk_n, dim=1).values.mean(dim=1)
        return {
            "anomaly_map": pmap_smooth,
            "image_score": img_score,
        }
