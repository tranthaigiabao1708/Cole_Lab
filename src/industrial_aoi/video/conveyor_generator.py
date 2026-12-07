"""Controlled Conveyor-Line Test Video Generator (100% Locked Held-Out Real Test Images + Exact Pixel GT)."""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from industrial_aoi.schemas import DefectGroundTruth, GroundTruthTimeline, ProductTimelineEntry, SplitManifest, SplitSampleRecord
from industrial_aoi.video.rle import encode_rle


def select_24_scenario_products(
    manifest: SplitManifest,
    composition: dict[str, int] | None = None,
    seed: int = 2026,
    priority_zeroday_ids: set[str] | None = None,
) -> list[tuple[SplitSampleRecord, str]]:
    """Select curated E1+E2 products STRICTLY from locked_test_* partitions with anti-leakage assertion."""
    comp = composition or {
        "clean_ok": 8,
        "hard_ok": 3,
        "macro_known_ng": 4,
        "micro_known_ng": 5,
        "zero_day_ng": 4,
    }
    rng = random.Random(seed)

    train_val_shas = {
        s.image_sha256 for s in manifest.samples if s.split.startswith("train_") or s.split.startswith("val_")
    }
    locked_ok = [s for s in manifest.samples if s.split == "locked_test_ok"]
    locked_known_ng = [s for s in manifest.samples if s.split == "locked_test_known_ng"]
    locked_zd_ng = [s for s in manifest.samples if s.split == "locked_test_zeroday_ng"]

    # Hard OK: pick highest-luminance (strongest specular reflection) OK samples
    ok_sorted_lum = sorted(locked_ok, key=lambda s: s.mean_luminance, reverse=True)
    hard_ok = ok_sorted_lum[: comp["hard_ok"]]
    hard_ids = {s.sample_id for s in hard_ok}
    rem_ok = [s for s in locked_ok if s.sample_id not in hard_ids]
    rng.shuffle(rem_ok)
    clean_ok = rem_ok[: comp["clean_ok"]]

    # Micro Known NG: pick smallest defect_area_ratio first (E1 star cases!)
    known_asc = sorted(locked_known_ng, key=lambda s: s.defect_area_ratio)
    micro_ng = known_asc[: comp["micro_known_ng"]]
    micro_ids = {s.sample_id for s in micro_ng}

    # Macro Known NG: pick largest defect_area_ratio from remaining Known NG
    known_desc = [s for s in reversed(known_asc) if s.sample_id not in micro_ids]
    macro_ng = known_desc[: comp["macro_known_ng"]]

    # Zero-Day NG: prioritize real Locked-Test Zero-Day boards where Closed-Set actually escaped (if error analysis exists)
    zd_list = list(locked_zd_ng)
    rng.shuffle(zd_list)
    if priority_zeroday_ids:
        zd_list.sort(key=lambda s: (0 if s.sample_id in priority_zeroday_ids else 1))
    zd_ng = zd_list[: comp["zero_day_ng"]]

    chosen: list[tuple[SplitSampleRecord, str]] = (
        [(s, "CLEAN_OK") for s in clean_ok]
        + [(s, "HARD_OK") for s in hard_ok]
        + [(s, "MACRO_KNOWN_NG") for s in macro_ng]
        + [(s, "E1_MICRO_KNOWN") for s in micro_ng]
        + [(s, "E2_ZERO_DAY_NG") for s in zd_ng]
    )

    # Hard Anti-Leakage Assertion: 0% overlap with Train/Val SHA-256!
    for rec, _ in chosen:
        if not rec.split.startswith("locked_test_"):
            raise AssertionError(f"Non-locked sample attempted in video: {rec.sample_id} ({rec.split})")
        if rec.image_sha256 in train_val_shas:
            raise AssertionError(f"Train/Val SHA-256 leakage detected in video sample: {rec.sample_id}")

    # Interleave realistically (start with Clean OK, then mix Easy/Micro/Hard-OK/Zero-Day)
    rng.shuffle(chosen)
    for idx, (rec, tag) in enumerate(chosen):
        if tag == "CLEAN_OK":
            chosen[0], chosen[idx] = chosen[idx], chosen[0]
            break
    return chosen


def _compute_fit_resize(src_w: int, src_h: int, box_w: int, box_h: int) -> tuple[int, int]:
    scale = min(box_w / float(src_w), box_h / float(src_h))
    return max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))


def _make_esd_belt_background(
    width: int,
    height: int,
    belt_scroll_px: float,
    station_roi_xywh: tuple[int, int, int, int],
    belt_rgb: tuple[int, int, int] = (26, 30, 36),
) -> np.ndarray:
    canvas = np.full((height, width, 3), belt_rgb, dtype=np.uint8)
    # Subtle matte conveyor ribs moving smoothly horizontally
    stripe_spacing = 80
    offset = int(belt_scroll_px) % stripe_spacing
    for x in range(offset, width, stripe_spacing):
        cv2.line(canvas, (x, 90), (x, height - 90), (33, 38, 46), 2)
    # Upper and lower anodized aluminum conveyor rails
    cv2.rectangle(canvas, (0, 0), (width, 86), (18, 22, 27), -1)
    cv2.rectangle(canvas, (0, height - 86), (width, height), (18, 22, 27), -1)
    cv2.line(canvas, (0, 86), (width, 86), (52, 62, 74), 2)
    cv2.line(canvas, (0, height - 86), (width, height - 86), (52, 62, 74), 2)

    # Corner alignment ticks OUTSIDE station ROI (zero occlusion of PCB)
    rx, ry, rw, rh = station_roi_xywh
    pad = 12
    tick = 26
    col = (72, 86, 102)
    x1, y1, x2, y2 = rx - pad, ry - pad, rx + rw + pad, ry + rh + pad
    for cx, cy, dx, dy in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
        cv2.line(canvas, (cx, cy), (cx + dx * tick, cy), col, 2)
        cv2.line(canvas, (cx, cy), (cx, cy + dy * tick), col, 2)
    return canvas


def _place_board_with_exact_affine(
    canvas: np.ndarray,
    board_rgb: np.ndarray,
    mask_bin: np.ndarray | None,
    center_x: float,
    center_y: float,
    angle_deg: float,
    brightness_delta: float,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Composite board onto canvas with exact affine transform applied identically to GT mask."""
    ch, cw = canvas.shape[:2]
    bh, bw = board_rgb.shape[:2]

    # Photometric jitter applied ONLY to RGB board
    board_adj = np.clip(board_rgb.astype(np.float32) * (1.0 + brightness_delta), 0, 255).astype(np.uint8)

    # Affine matrix mapping board local coords -> canvas coords
    m_rot = cv2.getRotationMatrix2D((bw / 2.0, bh / 2.0), angle_deg, 1.0)
    m_rot[0, 2] += center_x - bw / 2.0
    m_rot[1, 2] += center_y - bh / 2.0

    warped_board = cv2.warpAffine(board_adj, m_rot, (cw, ch), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    alpha = cv2.warpAffine(np.full((bh, bw), 255, dtype=np.uint8), m_rot, (cw, ch), flags=cv2.INTER_NEAREST, borderValue=0)

    out = canvas.copy()
    fg = alpha > 127
    out[fg] = warped_board[fg]

    warped_mask = None
    if mask_bin is not None:
        wm = cv2.warpAffine(
            (mask_bin > 0).astype(np.uint8) * 255,
            m_rot,
            (cw, ch),
            flags=cv2.INTER_NEAREST,
            borderValue=0,
        )
        warped_mask = (wm > 127).astype(np.uint8)
    return out, warped_mask


def generate_controlled_conveyor_video(
    visa_root: str | Path,
    manifest: SplitManifest,
    output_video_path: str | Path,
    output_gt_json_path: str | Path,
    video_id: str = "controlled_conveyor_24units_v1",
    resolution: tuple[int, int] = (1920, 1080),
    fps: int = 30,
    frames_per_product: int = 90,
    dwell_start_offset: int = 27,
    trigger_offset: int = 45,
    dwell_end_offset: int = 63,
    station_roi_size: tuple[int, int] = (960, 720),
    composition: dict[str, int] | None = None,
    max_rotation_deg: float = 2.0,
    max_brightness_delta: float = 0.03,
    max_vibration_px: float = 1.0,
    seed: int = 2026,
    priority_zeroday_ids: set[str] | None = None,
) -> GroundTruthTimeline:
    """Synthesize deterministic conveyor-line test video strictly from Locked Test Set with exact pixel GT."""
    root = Path(visa_root)
    out_vid = Path(output_video_path)
    out_gt = Path(output_gt_json_path)
    out_vid.parent.mkdir(parents=True, exist_ok=True)
    out_gt.parent.mkdir(parents=True, exist_ok=True)

    selected = select_24_scenario_products(
        manifest, composition=composition, seed=seed, priority_zeroday_ids=priority_zeroday_ids
    )
    rng = random.Random(seed)
    w, h = resolution
    roi_w, roi_h = station_roi_size
    roi_x = (w - roi_w) // 2
    roi_y = (h - roi_h) // 2
    station_roi = (roi_x, roi_y, roi_w, roi_h)
    center_x_dwell = w / 2.0
    center_y_dwell = h / 2.0

    # OpenCV MP4 writer (mp4v universally available; re-encode with ffmpeg H.264 CRF 16 if present on Web Lab)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out_vid), fourcc, float(fps), (w, h))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open VideoWriter at {out_vid}")

    products_gt: list[ProductTimelineEntry] = []
    belt_scroll = 0.0
    global_frame = 0

    try:
        for p_idx, (rec, scenario_tag) in enumerate(selected, start=1):
            product_id = f"PCB-TEST-{p_idx:04d}"
            with Image.open(root / rec.image_relpath) as im:
                raw_rgb = np.array(im.convert("RGB"))
            raw_mask: np.ndarray | None = None
            if rec.mask_relpath:
                with Image.open(root / rec.mask_relpath) as pm:
                    raw_mask = (np.array(pm.convert("L")) > 0).astype(np.uint8)

            # Fill station ROI cleanly (exact 100% station_roi_size, zero black conveyor border bleed into AOI crop!)
            fit_w, fit_h = roi_w, roi_h
            board_rgb = cv2.resize(raw_rgb, (fit_w, fit_h), interpolation=cv2.INTER_AREA)
            board_mask = cv2.resize(raw_mask, (fit_w, fit_h), interpolation=cv2.INTER_NEAREST) if raw_mask is not None else None

            # Use exact 0 deg at trigger_frame (mechanical alignment clamp in AOI station) so zero border triangles appear
            angle_deg = 0.0
            bright_base = rng.uniform(-max_brightness_delta, max_brightness_delta)
            entry_f = global_frame
            dwell_start_f = entry_f + dwell_start_offset
            trigger_f = entry_f + trigger_offset
            dwell_end_f = entry_f + dwell_end_offset
            exit_f = entry_f + frames_per_product - 1

            trigger_defects_gt: list[DefectGroundTruth] = []

            for local_f in range(frames_per_product):
                if local_f < dwell_start_offset:
                    t = local_f / float(max(1, dwell_start_offset))
                    ease = 1.0 - (1.0 - t) ** 3
                    cx = (-fit_w / 2.0) + ease * (center_x_dwell + fit_w / 2.0)
                    cy = center_y_dwell
                    belt_scroll += 18.0 * (1.0 - 0.6 * t)
                elif local_f <= dwell_end_offset:
                    vib_x = rng.uniform(-max_vibration_px, max_vibration_px) if local_f != trigger_offset else 0.0
                    vib_y = rng.uniform(-max_vibration_px, max_vibration_px) if local_f != trigger_offset else 0.0
                    cx = center_x_dwell + vib_x
                    cy = center_y_dwell + vib_y
                else:
                    t = (local_f - dwell_end_offset) / float(max(1, frames_per_product - 1 - dwell_end_offset))
                    ease = t**3
                    cx = center_x_dwell + ease * (w + fit_w / 2.0 - center_x_dwell)
                    cy = center_y_dwell
                    belt_scroll += 18.0 * (0.4 + 0.6 * t)

                bg = _make_esd_belt_background(w, h, belt_scroll, station_roi)
                frame_rgb, warped_mask = _place_board_with_exact_affine(
                    bg,
                    board_rgb,
                    board_mask if local_f == trigger_offset else None,
                    center_x=cx,
                    center_y=cy,
                    angle_deg=angle_deg,
                    brightness_delta=bright_base,
                )

                if local_f == trigger_offset and warped_mask is not None and warped_mask.sum() > 0:
                    # Extract exact transformed GT bounding boxes & full-frame RLE mask at trigger_frame
                    n_c, labels_c, stats_c, _ = cv2.connectedComponentsWithStats(warped_mask, connectivity=8)
                    for cid in range(1, n_c):
                        area = int(stats_c[cid, cv2.CC_STAT_AREA])
                        if area <= 0:
                            continue
                        comp_m = (labels_c == cid).astype(np.uint8)
                        bbox = [
                            int(stats_c[cid, cv2.CC_STAT_LEFT]),
                            int(stats_c[cid, cv2.CC_STAT_TOP]),
                            int(stats_c[cid, cv2.CC_STAT_WIDTH]),
                            int(stats_c[cid, cv2.CC_STAT_HEIGHT]),
                        ]
                        trigger_defects_gt.append(
                            DefectGroundTruth(
                                defect_type=rec.defect_type,
                                is_zero_day_unseen_class=rec.is_zero_day_class,
                                area_ratio=rec.defect_area_ratio,
                                size_bucket=rec.size_bucket if rec.size_bucket != "NONE" else "MEDIUM",
                                bbox_at_trigger_xywh=bbox,
                                mask_rle_at_trigger=encode_rle(comp_m),
                            )
                        )

                writer.write(cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR))
                global_frame += 1

            products_gt.append(
                ProductTimelineEntry(
                    product_id=product_id,
                    board_family=rec.board_family,
                    source_image_relpath=rec.image_relpath,
                    source_image_sha256=rec.image_sha256,
                    entry_frame=entry_f,
                    dwell_start_frame=dwell_start_f,
                    trigger_frame=trigger_f,
                    dwell_end_frame=dwell_end_f,
                    exit_frame=exit_f,
                    gt_result="FAIL" if rec.label == "NG" else "PASS",
                    scenario_tag=scenario_tag,  # type: ignore[arg-type]
                    gt_defects=trigger_defects_gt,
                )
            )
    finally:
        writer.release()

    timeline = GroundTruthTimeline(
        video_id=video_id,
        video_category="CONTROLLED_CONVEYOR_HELD_OUT_REAL_TEST_IMAGES",
        source_attribution="VisA PCBA Locked Test Set (Amazon Science, CC BY 4.0) — 0% Train/Val Overlap Verified",
        manifest_sha256=manifest.manifest_sha256,
        fps=fps,
        resolution=resolution,
        total_frames=global_frame,
        station_roi_xywh=list(station_roi),
        products=products_gt,
    )
    out_gt.write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    return timeline
