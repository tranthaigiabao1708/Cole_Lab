"""PyTorch Datasets for Open-Set AD (Dinomaly/PatchCore/EfficientAD), Closed-Set U-Net++, and Stage-2 ROI.

Uses pure PIL + OpenCV + PyTorch tensor transforms (zero fragile torchvision C++ ABI dependency).
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
from PIL import Image, ImageEnhance
from torch.utils.data import Dataset, WeightedRandomSampler

from industrial_aoi.schemas import SplitManifest, SplitSampleRecord

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def rgb_to_normalized_tensor(rgb: np.ndarray, noise_std: float = 0.0) -> torch.Tensor:
    """Convert uint8 RGB (H, W, 3) array to ImageNet-normalized float32 tensor (3, H, W)."""
    arr = rgb.astype(np.float32) / 255.0
    if noise_std > 0.0:
        arr = np.clip(arr + np.random.normal(0.0, noise_std, size=arr.shape).astype(np.float32), 0.0, 1.0)
    arr = (arr - IMAGENET_MEAN) / IMAGENET_STD
    return torch.from_numpy(np.ascontiguousarray(arr.transpose(2, 0, 1)))


def resize_center_crop_pair(
    image: Image.Image,
    mask: Image.Image | None,
    resize_size: int,
    crop_size: int,
) -> tuple[Image.Image, Image.Image | None]:
    """Apply exact Dinomaly-style Resize -> CenterCrop consistently to both image and mask."""
    img_r = image.resize((resize_size, resize_size), Image.BILINEAR)
    left = max(0, (resize_size - crop_size) // 2)
    top = max(0, (resize_size - crop_size) // 2)
    box = (left, top, left + crop_size, top + crop_size)
    img_c = img_r.crop(box) if resize_size >= crop_size else img_r.resize((crop_size, crop_size), Image.BILINEAR)
    if mask is None:
        return img_c, None
    mask_r = mask.resize((resize_size, resize_size), Image.NEAREST)
    mask_c = mask_r.crop(box) if resize_size >= crop_size else mask_r.resize((crop_size, crop_size), Image.NEAREST)
    return img_c, mask_c


def _apply_industrial_photometric_jitter(img: Image.Image, brightness: float = 0.06, contrast: float = 0.06) -> Image.Image:
    b_factor = 1.0 + random.uniform(-brightness, brightness)
    c_factor = 1.0 + random.uniform(-contrast, contrast)
    img = ImageEnhance.Brightness(img).enhance(b_factor)
    img = ImageEnhance.Contrast(img).enhance(c_factor)
    return img


def _apply_mild_affine(
    rgb: np.ndarray,
    mask: np.ndarray | None,
    max_angle: float = 2.0,
    max_translate_frac: float = 0.015,
) -> tuple[np.ndarray, np.ndarray | None]:
    h, w = rgb.shape[:2]
    angle = random.uniform(-max_angle, max_angle)
    tx = random.uniform(-max_translate_frac * w, max_translate_frac * w)
    ty = random.uniform(-max_translate_frac * h, max_translate_frac * h)
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    m[0, 2] += tx
    m[1, 2] += ty
    rgb_w = cv2.warpAffine(rgb, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
    mask_w = (
        cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        if mask is not None
        else None
    )
    return rgb_w, mask_w


class VisAOpenSetDataset(Dataset):
    """Dataset for Open-Set Anomaly Detection (PatchCore, Dinomaly, EfficientAD)."""

    def __init__(
        self,
        visa_root: str | Path,
        manifest: SplitManifest,
        splits: tuple[str, ...],
        resize_size: int = 560,
        crop_size: int = 518,
        board_filter: str | None = None,
        augment: bool = False,
        noise_std: float = 0.01,
    ) -> None:
        self.root = Path(visa_root)
        self.resize_size = resize_size
        self.crop_size = crop_size
        self.augment = augment
        self.noise_std = noise_std
        self.samples: list[SplitSampleRecord] = [
            s
            for s in manifest.samples
            if s.split in splits and (board_filter is None or s.board_family == board_filter)
        ]

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        rec = self.samples[idx]
        with Image.open(self.root / rec.image_relpath) as im:
            img = im.convert("RGB")
        mask: Image.Image | None = None
        if rec.mask_relpath:
            with Image.open(self.root / rec.mask_relpath) as pm:
                mask = pm.convert("L")

        img, mask = resize_center_crop_pair(img, mask, self.resize_size, self.crop_size)
        if self.augment:
            img = _apply_industrial_photometric_jitter(img, brightness=0.06, contrast=0.06)

        rgb_np = np.array(img, dtype=np.uint8)
        mask_np = (np.array(mask, dtype=np.uint8) > 0).astype(np.uint8) if mask is not None else None
        if self.augment:
            rgb_np, mask_np = _apply_mild_affine(rgb_np, mask_np, max_angle=2.0, max_translate_frac=0.015)

        tensor = rgb_to_normalized_tensor(rgb_np, noise_std=self.noise_std if self.augment else 0.0)
        if mask_np is not None:
            mask_t = torch.from_numpy(mask_np.astype(np.float32)).unsqueeze(0)
        else:
            mask_t = torch.zeros((1, self.crop_size, self.crop_size), dtype=torch.float32)

        return {
            "image": tensor,
            "mask": mask_t,
            "label": 1 if rec.label == "NG" else 0,
            "sample_id": rec.sample_id,
            "board_family": rec.board_family,
            "defect_type": rec.defect_type,
            "is_zero_day": rec.is_zero_day_class,
            "size_bucket": rec.size_bucket,
            "image_relpath": rec.image_relpath,
        }


class VisAClosedSetDataset(Dataset):
    """Fair Supervised Closed-Set Segmentation Dataset with Copy-Paste Known-Defect Augmentation."""

    def __init__(
        self,
        visa_root: str | Path,
        manifest: SplitManifest,
        splits: tuple[str, ...],
        image_size: int = 512,
        augment: bool = False,
        copy_paste_prob: float = 0.5,
    ) -> None:
        self.root = Path(visa_root)
        self.image_size = image_size
        self.augment = augment
        self.copy_paste_prob = copy_paste_prob
        self.samples: list[SplitSampleRecord] = [s for s in manifest.samples if s.split in splits]
        self.ng_by_board: dict[str, list[SplitSampleRecord]] = {}
        for s in self.samples:
            if s.label == "NG" and not s.is_zero_day_class:
                self.ng_by_board.setdefault(s.board_family, []).append(s)

    def build_balanced_sampler(self, positive_fraction: float = 0.5) -> WeightedRandomSampler:
        pos_count = sum(1 for s in self.samples if s.label == "NG")
        neg_count = max(1, len(self.samples) - pos_count)
        pos_w = positive_fraction / max(1, pos_count)
        neg_w = (1.0 - positive_fraction) / neg_count
        weights = [pos_w if s.label == "NG" else neg_w for s in self.samples]
        return WeightedRandomSampler(weights, num_samples=len(self.samples), replacement=True)

    def __len__(self) -> int:
        return len(self.samples)

    def _apply_copy_paste(self, base_rgb: np.ndarray, board: str) -> tuple[np.ndarray, np.ndarray]:
        candidates = self.ng_by_board.get(board, [])
        mask_out = np.zeros(base_rgb.shape[:2], dtype=np.uint8)
        if not candidates:
            return base_rgb, mask_out
        donor = random.choice(candidates)
        if not donor.mask_relpath:
            return base_rgb, mask_out
        with Image.open(self.root / donor.image_relpath) as im:
            d_rgb = np.array(im.convert("RGB").resize((self.image_size, self.image_size), Image.BILINEAR))
        with Image.open(self.root / donor.mask_relpath) as pm:
            d_mask = (np.array(pm.convert("L").resize((self.image_size, self.image_size), Image.NEAREST)) > 0).astype(np.uint8)
        if d_mask.sum() == 0:
            return base_rgb, mask_out
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        soft = cv2.GaussianBlur(cv2.dilate(d_mask * 255, kernel), (5, 5), 0).astype(np.float32) / 255.0
        soft_3 = soft[:, :, None]
        blended = np.clip(base_rgb.astype(np.float32) * (1.0 - soft_3) + d_rgb.astype(np.float32) * soft_3, 0, 255).astype(np.uint8)
        return blended, d_mask

    def __getitem__(self, idx: int) -> dict[str, Any]:
        rec = self.samples[idx]
        with Image.open(self.root / rec.image_relpath) as im:
            img = im.convert("RGB").resize((self.image_size, self.image_size), Image.BILINEAR)
        if rec.mask_relpath:
            with Image.open(self.root / rec.mask_relpath) as pm:
                mask_arr = (np.array(pm.convert("L").resize((self.image_size, self.image_size), Image.NEAREST)) > 0).astype(np.uint8)
        else:
            mask_arr = np.zeros((self.image_size, self.image_size), dtype=np.uint8)

        label_int = 1 if rec.label == "NG" else 0
        rgb_np = np.array(img, dtype=np.uint8)
        if self.augment and rec.label == "OK" and random.random() < self.copy_paste_prob:
            rgb_np, pasted_mask = self._apply_copy_paste(rgb_np, rec.board_family)
            if pasted_mask.sum() > 0:
                mask_arr = pasted_mask
                label_int = 1

        if self.augment:
            rgb_np = np.array(_apply_industrial_photometric_jitter(Image.fromarray(rgb_np), 0.08, 0.08), dtype=np.uint8)
            rgb_np, mask_w = _apply_mild_affine(rgb_np, mask_arr, max_angle=3.0, max_translate_frac=0.015)
            mask_arr = mask_w if mask_w is not None else mask_arr

        tensor = rgb_to_normalized_tensor(rgb_np)
        mask_t = torch.from_numpy((mask_arr > 0).astype(np.float32)).unsqueeze(0)
        return {
            "image": tensor,
            "mask": mask_t,
            "label": label_int,
            "sample_id": rec.sample_id,
            "board_family": rec.board_family,
            "defect_type": rec.defect_type,
            "is_zero_day": rec.is_zero_day_class,
            "size_bucket": rec.size_bucket,
        }


def extract_multiscale_roi_crop(
    image_rgb: np.ndarray,
    bbox_xywh: tuple[int, int, int, int],
    roi_size: int = 224,
    context_scale: float = 2.0,
) -> torch.Tensor:
    """Extract 6-channel tensor: [3ch tight defect ROI | 3ch 2x context ROI] normalized."""
    h, w = image_rgb.shape[:2]
    x, y, bw, bh = bbox_xywh
    cx = x + bw / 2.0
    cy = y + bh / 2.0

    def _crop_square(side: float) -> np.ndarray:
        half = max(16.0, side / 2.0)
        x1 = max(0, int(round(cx - half)))
        y1 = max(0, int(round(cy - half)))
        x2 = min(w, int(round(cx + half)))
        y2 = min(h, int(round(cy + half)))
        patch = image_rgb[y1:y2, x1:x2]
        if patch.size == 0:
            patch = image_rgb
        return cv2.resize(patch, (roi_size, roi_size), interpolation=cv2.INTER_LINEAR)

    tight_side = max(bw, bh) * 1.25
    ctx_side = tight_side * context_scale
    t_tight = rgb_to_normalized_tensor(_crop_square(tight_side))
    t_ctx = rgb_to_normalized_tensor(_crop_square(ctx_side))
    return torch.cat([t_tight, t_ctx], dim=0)


class Stage2ROIDataset(Dataset):
    """Multi-scale 6-channel ROI dataset extracted from known-defect connected components."""

    def __init__(
        self,
        visa_root: str | Path,
        manifest: SplitManifest,
        splits: tuple[str, ...],
        class_to_idx: dict[str, int] | None = None,
        roi_size: int = 224,
        context_scale: float = 2.0,
        augment: bool = False,
    ) -> None:
        self.root = Path(visa_root)
        self.roi_size = roi_size
        self.context_scale = context_scale
        self.augment = augment

        ng_recs = [s for s in manifest.samples if s.split in splits and s.label == "NG" and s.mask_relpath]
        def _canonical_defect(raw_lbl: str) -> str:
            return raw_lbl.split(",")[0].strip().lower() or "anomaly"

        if class_to_idx is None:
            unique_classes = sorted({_canonical_defect(s.defect_type) for s in ng_recs})
            self.class_to_idx = {c: i for i, c in enumerate(unique_classes)}
        else:
            self.class_to_idx = dict(class_to_idx)
        self.idx_to_class = {v: k for k, v in self.class_to_idx.items()}

        self.roi_entries: list[tuple[SplitSampleRecord, tuple[int, int, int, int], int]] = []
        for rec in ng_recs:
            cname = _canonical_defect(rec.defect_type)
            if cname not in self.class_to_idx:
                continue
            cls_id = self.class_to_idx[cname]
            with Image.open(self.root / rec.mask_relpath) as pm:
                m = (np.array(pm.convert("L")) > 0).astype(np.uint8)
            n_comp, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
            added = 0
            for cid in range(1, n_comp):
                area = int(stats[cid, cv2.CC_STAT_AREA])
                if area < 4:
                    continue
                bbox = (
                    int(stats[cid, cv2.CC_STAT_LEFT]),
                    int(stats[cid, cv2.CC_STAT_TOP]),
                    int(stats[cid, cv2.CC_STAT_WIDTH]),
                    int(stats[cid, cv2.CC_STAT_HEIGHT]),
                )
                self.roi_entries.append((rec, bbox, cls_id))
                added += 1
            if added == 0:
                ys, xs = np.where(m > 0)
                if len(ys) > 0:
                    bbox = (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
                    self.roi_entries.append((rec, bbox, cls_id))

    def __len__(self) -> int:
        return len(self.roi_entries)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        rec, bbox, cls_id = self.roi_entries[idx]
        with Image.open(self.root / rec.image_relpath) as im:
            rgb = np.array(im.convert("RGB"))
        x = extract_multiscale_roi_crop(rgb, bbox, roi_size=self.roi_size, context_scale=self.context_scale)
        if self.augment:
            k = random.randint(0, 3)
            if k > 0:
                x = torch.rot90(x, k=k, dims=(1, 2))
            if random.random() < 0.5:
                x = torch.flip(x, dims=(2,))
        return {
            "roi": x,
            "class_id": cls_id,
            "defect_type": rec.defect_type,
            "sample_id": rec.sample_id,
        }
