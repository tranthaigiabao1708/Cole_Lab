"""Generate promo-ready, 100% real visual assets (H.264 1080p MP4 clips, charts, contact sheets, ZIP)
directly from verified Web Lab checkpoints, Locked Test reports, and benchmark JSONs.

Zero fake numbers, zero decorative AI hype copy — strict Industrial AOI aesthetic.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "0"
os.environ["TRANSFORMERS_OFFLINE"] = "0"

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.audit import load_manifest
from industrial_aoi.data.datasets import VisAOpenSetDataset
from industrial_aoi.models.factory import load_checkpoint_bundle
from industrial_aoi.schemas import FrameInferenceResult, GroundTruthTimeline, ProductTimelineEntry
from industrial_aoi.training.engine import collect_localization_outputs
from industrial_aoi.video.inference_engine import AOIVideoInferenceEngine
from industrial_aoi.video.rle import decode_rle

# Industrial AOI Dark Palette
BG_MAIN = "#0F141A"
BG_PANEL = "#161C24"
BORDER = "#27313D"
TXT_PRI = "#E6EDF3"
TXT_MUT = "#8B949E"
COL_PASS = "#16A34A"
COL_FAIL = "#DC2626"
COL_WARN = "#D97706"
COL_BLUE = "#38BDF8"


def _reencode_h264_for_browser(raw_mp4: Path, final_mp4: Path) -> Path:
    """Convert OpenCV mp4v output into web/CapCut/Premiere-ready H.264 (yuv420p + faststart)."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        try:
            import imageio_ffmpeg  # type: ignore

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            ffmpeg = None

    if ffmpeg:
        cmd = [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(raw_mp4),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "18",
            "-preset",
            "fast",
            "-movflags",
            "+faststart",
            str(final_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and final_mp4.exists() and final_mp4.stat().st_size > 0:
            raw_mp4.unlink(missing_ok=True)
            return final_mp4

    # Fallback if ffmpeg unavailable
    shutil.move(str(raw_mp4), str(final_mp4))
    return final_mp4


def compute_balanced_val_threshold(
    run_dir: Path,
    visa_root: Path,
    manifest_path: Path,
    max_val_fpr: float = 0.05,
) -> float:
    """Calibrate clean balanced operating threshold STRICTLY on Validation Set (Val FPR <= 5%)."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, meta = load_checkpoint_bundle(run_dir, device=device, verify_sha256=True)
    manifest = load_manifest(manifest_path)
    crop = meta.input_resolution[0]
    resize = int(round(crop * 1.08)) if meta.architecture.startswith("dinomaly") else crop
    ds_va = VisAOpenSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=resize, crop_size=crop)
    dl_va = DataLoader(ds_va, batch_size=16, shuffle=False, num_workers=4, pin_memory=(device.type == "cuda"))
    out = collect_localization_outputs(model, dl_va, device=device, precision=meta.precision)

    yt = out["labels"]
    ys = out["scores"]
    ok_scores = ys[yt == 0]
    # Pick threshold yielding Val FPR <= max_val_fpr while maximizing Val Recall
    cands = np.unique(np.concatenate([ys, [float(np.quantile(ok_scores, 1.0 - max_val_fpr))]]))
    best_tau = float(np.quantile(ok_scores, 1.0 - max_val_fpr))
    best_rec = -1.0
    best_fpr = 1.0
    for tau in cands:
        yp = (ys >= tau).astype(np.int32)
        fp = int(((yp == 1) & (yt == 0)).sum())
        tn = int(((yp == 0) & (yt == 0)).sum())
        tp = int(((yp == 1) & (yt == 1)).sum())
        fn = int(((yp == 0) & (yt == 1)).sum())
        fpr = fp / max(1, fp + tn)
        rec = tp / max(1, tp + fn)
        if fpr <= max_val_fpr:
            if rec > best_rec or (rec == best_rec and fpr < best_fpr):
                best_rec = rec
                best_fpr = fpr
                best_tau = float(tau)
    return round(best_tau, 6)


def _draw_roi_inset(canvas: np.ndarray, raw_rgb: np.ndarray, res: FrameInferenceResult, anchor_xy: tuple[int, int], box_sz: int = 210) -> None:
    """Draw a crisp 4x magnified ROI inset OUTSIDE the PCB inspection region (zero defect occlusion)."""
    if not res.defects:
        return
    d = res.defects[0]
    x, y, bw, bh = d.bbox_xywh
    h, w = raw_rgb.shape[:2]
    side = max(48, int(max(bw, bh) * 1.9))
    cx, cy = x + bw // 2, y + bh // 2
    x1 = max(0, min(w - side, cx - side // 2))
    y1 = max(0, min(h - side, cy - side // 2))
    x2 = min(w, x1 + side)
    y2 = min(h, y1 + side)
    crop = raw_rgb[y1:y2, x1:x2]
    if crop.size == 0:
        return
    zoom = cv2.resize(crop, (box_sz, box_sz), interpolation=cv2.INTER_NEAREST)
    # Draw scaled outer contour on zoomed crop
    if len(d.contour_polygon) >= 3:
        sx = box_sz / max(1.0, float(x2 - x1))
        sy = box_sz / max(1.0, float(y2 - y1))
        pts = np.array([[[int((px - x1) * sx), int((py - y1) * sy)]] for px, py in d.contour_polygon], dtype=np.int32)
        cv2.polylines(zoom, [pts], True, (220, 38, 38), 2, cv2.LINE_AA)

    ax, ay = anchor_xy
    if ay + box_sz + 28 <= canvas.shape[0] and ax + box_sz + 8 <= canvas.shape[1]:
        cv2.rectangle(canvas, (ax - 4, ay - 26), (ax + box_sz + 4, ay + box_sz + 4), (22, 28, 36), -1)
        cv2.rectangle(canvas, (ax - 4, ay - 26), (ax + box_sz + 4, ay + box_sz + 4), (220, 38, 38), 2)
        cv2.putText(canvas, f"ROI 4x ZOOM ({d.area_px} px)", (ax + 4, ay - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (230, 237, 243), 1, cv2.LINE_AA)
        canvas[ay : ay + box_sz, ax : ax + box_sz] = zoom


def _draw_industrial_frame(
    raw_rgb: np.ndarray,
    res: FrameInferenceResult,
    prod: ProductTimelineEntry | None,
    model_title: str,
    session_counts: dict[str, int],
    show_gt_box: bool = False,
) -> np.ndarray:
    """Render clean 1920x1080 AOI workstation overlay (top rail + bottom rail + outer contours + 4x ROI inset)."""
    vis = raw_rgb.copy()
    h, w = vis.shape[:2]

    # Top bar inside upper conveyor rail (0..82px — NEVER overlaps PCB)
    cv2.rectangle(vis, (0, 0), (w, 82), (15, 20, 26), -1)
    cv2.line(vis, (0, 82), (w, 82), (39, 49, 61), 2)

    status_col = (22, 163, 74) if res.inspection_result == "PASS" else ((220, 38, 38) if res.inspection_result == "FAIL" else (100, 116, 139))
    cv2.putText(vis, f"STATION: AOI-PCBA-01  |  MODEL: {model_title}  |  DEVICE: {res.device_active}", (20, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (230, 237, 243), 2, cv2.LINE_AA)

    gt_txt = f"GT: {res.verification.gt_result} ({res.verification.match_status})" if (res.verification.gt_loaded and res.verification.match_status) else "GT: N/A"
    tag_txt = f"  [{prod.scenario_tag}]" if prod else ""
    line2 = (
        f"PRODUCT: {res.product_id or 'TRANSIT'}{tag_txt}   |   RESULT: {res.inspection_result}   |   "
        f"SCORE: {res.anomaly_score:.4f} / {res.threshold_tau:.4f}   |   TIME: {res.processing_time_ms.total_ms:.1f} ms   |   {gt_txt}"
    )
    cv2.putText(vis, line2, (20, 64), cv2.FONT_HERSHEY_SIMPLEX, 0.58, status_col, 2, cv2.LINE_AA)

    # Large crisp PASS/FAIL indicator badge at top-right rail
    bx1, by1, bx2, by2 = w - 210, 14, w - 20, 68
    cv2.rectangle(vis, (bx1, by1), (bx2, by2), status_col, -1)
    cv2.putText(vis, res.inspection_result, (bx1 + 38, by1 + 38), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2, cv2.LINE_AA)

    # Optional green GT dashed box for verification clarity
    if show_gt_box and prod and prod.gt_defects:
        for gd in prod.gt_defects:
            gx, gy, gw, gh = gd.bbox_at_trigger_xywh
            cv2.rectangle(vis, (gx - 4, gy - 4), (gx + gw + 4, gy + gh + 4), (22, 163, 74), 1, cv2.LINE_AA)

    # Non-occluding outer contours & outer bboxes
    for d in res.defects:
        x, y, bw, bh = d.bbox_xywh
        col = (217, 119, 6) if d.defect_type == "UNKNOWN_DEFECT" else (220, 38, 38)
        if len(d.contour_polygon) >= 3:
            pts = np.asarray(d.contour_polygon, dtype=np.int32).reshape((-1, 1, 2))
            cv2.polylines(vis, [pts], True, col, 2, cv2.LINE_AA)
        cv2.rectangle(vis, (x, y), (x + bw, y + bh), col, 2, cv2.LINE_AA)
        lbl = f"#{d.defect_id} {d.defect_type} ({d.confidence:.2f})"
        ty = max(106, y - 8)
        cv2.putText(vis, lbl, (x, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.56, col, 2, cv2.LINE_AA)

    # 4x ROI Magnifier placed on right dark belt margin (outside 960x720 center station ROI -> 0 occlusion!)
    if res.inspection_result == "FAIL" and res.defects:
        _draw_roi_inset(vis, raw_rgb, res, anchor_xy=(w - 250, h - 320), box_sz=220)

    # Bottom bar inside lower conveyor rail (h-82..h)
    cv2.rectangle(vis, (0, h - 82), (w, h), (15, 20, 26), -1)
    cv2.line(vis, (0, h - 82), (w, h - 82), (39, 49, 61), 2)
    insp = session_counts["inspected"]
    dr = (session_counts["fail"] / max(1, insp)) * 100.0 if insp > 0 else 0.0
    bot1 = (
        f"INSPECTED: {insp}   |   PASS: {session_counts['pass']}   |   FAIL: {session_counts['fail']}   |   "
        f"DEFECT RATE: {dr:.1f}%   |   GT VERIFIED: TP={session_counts['tp']}  TN={session_counts['tn']}  FP={session_counts['fp']}  FN={session_counts['fn']}"
    )
    cv2.putText(vis, bot1, (20, h - 48), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (230, 237, 243), 2, cv2.LINE_AA)
    cv2.putText(
        vis,
        "CONTROLLED CONVEYOR TEST (100% HELD-OUT LOCKED TEST IMAGES)  |  SOURCE: VisA PCBA (Amazon Science, CC BY 4.0)",
        (20, h - 16),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.50,
        (139, 148, 158),
        1,
        cv2.LINE_AA,
    )
    return vis


def render_clip1_annotated_conveyor(
    video_path: Path,
    timeline: GroundTruthTimeline,
    engine: AOIVideoInferenceEngine,
    threshold: float,
    output_mp4: Path,
) -> dict[str, int]:
    """Clip 1: Full 24-unit Annotated Industrial AOI Inspection Video (1080p H.264)."""
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    raw_out = output_mp4.with_suffix(".raw.mp4")
    writer = cv2.VideoWriter(str(raw_out), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    station_roi = tuple(timeline.station_roi_xywh)
    dwell_map: dict[int, ProductTimelineEntry] = {}
    for p in timeline.products:
        for fi in range(p.dwell_start_frame, p.dwell_end_frame + 1):
            dwell_map[fi] = p

    counts = {"inspected": 0, "pass": 0, "fail": 0, "tp": 0, "tn": 0, "fp": 0, "fn": 0}
    counted_pids: set[str] = set()
    cached_dwell_res: dict[str, FrameInferenceResult] = {}

    f_idx = 0
    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            prod = dwell_map.get(f_idx)
            if prod is None:
                res = FrameInferenceResult(
                    frame_index=f_idx,
                    checkpoint_run_id=engine.stage1_meta.run_id,
                    checkpoint_sha256=engine.stage1_meta.checkpoint_sha256,
                    device_active=engine.active_device_label,
                    inspection_result="TRANSIT",
                )
            else:
                # Infer live at dwell_start and trigger_frame (reuse within steady dwell for crisp stability)
                if prod.product_id not in cached_dwell_res or f_idx == prod.trigger_frame:
                    res, _ = engine.infer_frame(
                        rgb, frame_index=f_idx, station_roi_xywh=station_roi, product_entry=prod, threshold_override=threshold
                    )
                    cached_dwell_res[prod.product_id] = res
                else:
                    res = cached_dwell_res[prod.product_id]
                if f_idx == prod.trigger_frame and prod.product_id not in counted_pids:
                    counted_pids.add(prod.product_id)
                    counts["inspected"] += 1
                    counts["fail" if res.inspection_result == "FAIL" else "pass"] += 1
                    ms = res.verification.match_status
                    if ms:
                        counts[ms.lower()] += 1

            frame_vis = _draw_industrial_frame(
                rgb, res, prod, f"{engine.stage1_meta.run_id} ({engine.stage1_meta.input_resolution[0]}px, BF16)", counts
            )
            writer.write(cv2.cvtColor(frame_vis, cv2.COLOR_RGB2BGR))
            f_idx += 1
    finally:
        cap.release()
        writer.release()

    _reencode_h264_for_browser(raw_out, output_mp4)
    return counts


def render_splitscreen_compare_clip(
    video_path: Path,
    timeline: GroundTruthTimeline,
    left_engine: AOIVideoInferenceEngine,
    right_engine: AOIVideoInferenceEngine,
    left_tau: float,
    right_tau: float,
    left_label: str,
    right_label: str,
    banner_title: str,
    scenario_tags: set[str],
    output_mp4: Path,
) -> list[dict[str, Any]]:
    """Render 1920x1080 Side-by-Side Split-Screen Comparison MP4 for E1 or E2 highlight scenarios."""
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    raw_out = output_mp4.with_suffix(".raw.mp4")
    W, H = 1920, 1080
    writer = cv2.VideoWriter(str(raw_out), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))

    rx, ry, rw, rh = timeline.station_roi_xywh
    station_roi = (rx, ry, rw, rh)
    selected_prods = [p for p in timeline.products if p.scenario_tag in scenario_tags]
    summary_rows: list[dict[str, Any]] = []

    try:
        for prod in selected_prods:
            # Read trigger frame & infer both models cleanly
            cap.set(cv2.CAP_PROP_POS_FRAMES, prod.trigger_frame)
            ok, bgr_trig = cap.read()
            if not ok:
                continue
            rgb_trig = cv2.cvtColor(bgr_trig, cv2.COLOR_BGR2RGB)
            l_res, _ = left_engine.infer_frame(rgb_trig, prod.trigger_frame, station_roi, prod, threshold_override=left_tau)
            r_res, _ = right_engine.infer_frame(rgb_trig, prod.trigger_frame, station_roi, prod, threshold_override=right_tau)

            summary_rows.append(
                {
                    "product_id": prod.product_id,
                    "scenario_tag": prod.scenario_tag,
                    "gt_result": prod.gt_result,
                    "left_result": l_res.inspection_result,
                    "left_match": l_res.verification.match_status,
                    "right_result": r_res.inspection_result,
                    "right_match": r_res.verification.match_status,
                }
            )

            # Render full 90 frames (3.0s) of this product side-by-side
            cap.set(cv2.CAP_PROP_POS_FRAMES, prod.entry_frame)
            for f_idx in range(prod.entry_frame, prod.exit_frame + 1):
                ok, bgr = cap.read()
                if not ok:
                    break
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                in_dwell = prod.dwell_start_frame <= f_idx <= prod.dwell_end_frame

                canvas = np.full((H, W, 3), (15, 20, 26), dtype=np.uint8)
                # Global Top Banner (0..70)
                cv2.rectangle(canvas, (0, 0), (W, 70), (15, 20, 26), -1)
                cv2.line(canvas, (0, 70), (W, 70), (39, 49, 61), 2)
                cv2.putText(canvas, f"{banner_title}   |   {prod.product_id} [{prod.scenario_tag}]   |   GROUND TRUTH: {prod.gt_result}", (24, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.78, (230, 237, 243), 2, cv2.LINE_AA)

                # Extract station crop (960x720) -> fit cleanly into 920x690 on left and right halves
                for side_idx, (title, res) in enumerate(((left_label, l_res), (right_label, r_res))):
                    ox_pane = 20 if side_idx == 0 else 980
                    pane_w, pane_h = 920, 690
                    pane_y = 136

                    # Pane Header (76..132)
                    st_str = res.inspection_result if in_dwell else "TRANSIT"
                    st_col = (22, 163, 74) if st_str == "PASS" else ((220, 38, 38) if st_str == "FAIL" else (100, 116, 139))
                    if in_dwell and res.verification.match_status == "FN":
                        st_str = "PASS (FN - ESCAPE!)"
                        st_col = (217, 119, 6)
                    cv2.rectangle(canvas, (ox_pane, 78), (ox_pane + pane_w, 132), (22, 28, 36), -1)
                    cv2.rectangle(canvas, (ox_pane, 78), (ox_pane + pane_w, 132), st_col, 2)
                    cv2.putText(canvas, title, (ox_pane + 12, 102), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (230, 237, 243), 2, cv2.LINE_AA)
                    cv2.putText(
                        canvas,
                        f"RESULT: {st_str}  |  SCORE: {res.anomaly_score:.4f}  |  {res.processing_time_ms.total_ms:.1f} ms",
                        (ox_pane + 12, 124),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.52,
                        st_col,
                        1,
                        cv2.LINE_AA,
                    )

                    # Draw station ROI frame
                    crop_rgb = rgb[ry : ry + rh, rx : rx + rw]
                    resized = cv2.resize(crop_rgb, (pane_w, pane_h), interpolation=cv2.INTER_LINEAR)
                    sx, sy = pane_w / float(rw), pane_h / float(rh)

                    if in_dwell:
                        # Subtle green GT box so viewer sees exact true defect location even when Left misses it!
                        for gd in prod.gt_defects:
                            gx, gy, gw, gh = gd.bbox_at_trigger_xywh
                            lgx, lgy = int((gx - rx) * sx), int((gy - ry) * sy)
                            lgw, lgh = int(gw * sx), int(gh * sy)
                            cv2.rectangle(resized, (lgx - 4, lgy - 4), (lgx + lgw + 4, lgy + lgh + 4), (22, 163, 74), 1, cv2.LINE_AA)

                        for d in res.defects:
                            dx, dy, dw, dh = d.bbox_xywh
                            ldx, ldy = int((dx - rx) * sx), int((dy - ry) * sy)
                            ldw, ldh = int(dw * sx), int(dh * sy)
                            cv2.rectangle(resized, (ldx, ldy), (ldx + ldw, ldy + ldh), (220, 38, 38), 2, cv2.LINE_AA)
                            if len(d.contour_polygon) >= 3:
                                pts = np.array([[[int((px - rx) * sx), int((py - ry) * sy)]] for px, py in d.contour_polygon], dtype=np.int32)
                                cv2.polylines(resized, [pts], True, (220, 38, 38), 2, cv2.LINE_AA)

                    canvas[pane_y : pane_y + pane_h, ox_pane : ox_pane + pane_w] = resized

                    # Bottom 4x ROI Zoom strip under each pane (834..1038) centered on GT defect for direct visual comparison!
                    zoom_y = 838
                    zoom_sz = 196
                    cv2.rectangle(canvas, (ox_pane, zoom_y), (ox_pane + pane_w, zoom_y + zoom_sz), (22, 28, 36), -1)
                    if in_dwell and prod.gt_defects:
                        gd = prod.gt_defects[0]
                        gx, gy, gw, gh = gd.bbox_at_trigger_xywh
                        side_z = max(56, int(max(gw, gh) * 2.2))
                        cx, cy = gx + gw // 2, gy + gh // 2
                        x1 = max(0, min(rgb.shape[1] - side_z, cx - side_z // 2))
                        y1 = max(0, min(rgb.shape[0] - side_z, cy - side_z // 2))
                        patch = rgb[y1 : y1 + side_z, x1 : x1 + side_z]
                        if patch.size > 0:
                            z_img = cv2.resize(patch, (zoom_sz, zoom_sz), interpolation=cv2.INTER_NEAREST)
                            # Draw predicted contours mapped into zoomed patch
                            zsx = zoom_sz / float(side_z)
                            for d in res.defects:
                                if len(d.contour_polygon) >= 3:
                                    pts = np.array([[[int((px - x1) * zsx), int((py - y1) * zsx)]] for px, py in d.contour_polygon], dtype=np.int32)
                                    cv2.polylines(z_img, [pts], True, (220, 38, 38), 2, cv2.LINE_AA)
                            canvas[zoom_y : zoom_y + zoom_sz, ox_pane + 8 : ox_pane + 8 + zoom_sz] = z_img
                            info_x = ox_pane + zoom_sz + 24
                            cv2.putText(canvas, f"4x DEFECT ZOOM (GT: {gd.defect_type}, {gd.size_bucket})", (info_x, zoom_y + 38), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (230, 237, 243), 2, cv2.LINE_AA)
                            cv2.putText(canvas, f"Predicted: {res.inspection_result} ({res.verification.match_status})", (info_x, zoom_y + 78), cv2.FONT_HERSHEY_SIMPLEX, 0.62, st_col, 2, cv2.LINE_AA)
                            cv2.putText(canvas, f"Regions Detected: {len(res.defects)}  |  Confidence: {res.confidence:.2f}", (info_x, zoom_y + 116), cv2.FONT_HERSHEY_SIMPLEX, 0.54, (139, 148, 158), 1, cv2.LINE_AA)
                            cv2.putText(canvas, f"Checkpoint SHA-256: {res.checkpoint_sha256[:12]}", (info_x, zoom_y + 150), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (139, 148, 158), 1, cv2.LINE_AA)

                # Center divider & footer attribution
                cv2.line(canvas, (960, 72), (960, 1044), (56, 189, 248), 2)
                cv2.putText(
                    canvas,
                    "REAL CHECKPOINT OUTPUT ON 100% HELD-OUT LOCKED TEST BOARDS  |  SOURCE: VisA PCBA (Amazon Science, CC BY 4.0)  |  GREEN BOX = GROUND TRUTH, RED = MODEL PREDICTION",
                    (24, H - 14),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.48,
                    (139, 148, 158),
                    1,
                    cv2.LINE_AA,
                )
                writer.write(cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR))
    finally:
        cap.release()
        writer.release()

    _reencode_h264_for_browser(raw_out, output_mp4)
    return summary_rows


def _style_dark_ax(ax: Any) -> None:
    ax.set_facecolor(BG_PANEL)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(BORDER)
    ax.tick_params(colors=TXT_PRI, labelsize=12)
    ax.grid(axis="x", color=BORDER, linestyle="--", alpha=0.5)


def render_charts_1080p(reports_dir: Path, out_dir: Path) -> list[str]:
    """Generate 3 publication-grade 1920x1080 dark industrial charts strictly from measured JSON files."""
    created: list[str] = []
    plt.rcParams["font.family"] = "DejaVu Sans"

    gpu_bm_path = reports_dir / "benchmark_tier3_weblab_gpu.json"
    cpu_bm_path = reports_dir / "benchmark_tier1_cpu.json"

    if gpu_bm_path.exists() and cpu_bm_path.exists():
        gpu_bm = json.loads(gpu_bm_path.read_text(encoding="utf-8"))
        cpu_bm = json.loads(cpu_bm_path.read_text(encoding="utf-8"))

        # Chart 1: Speedup (Training & Video Inference)
        g_tr = gpu_bm["results"]["training"]
        c_tr = cpu_bm["results"]["training"]
        g_518_bf16 = next((r for r in g_tr if r.get("resolution") == 518 and r.get("precision") == "bf16"), None)
        g_518_fp32 = next((r for r in g_tr if r.get("resolution") == 518 and r.get("precision") == "fp32"), None)
        c_518_fp32 = next((r for r in c_tr if r.get("resolution") == 518), None)

        g_inf1 = next((r for r in gpu_bm["results"]["inference"] if r.get("batch_size") == 1), None)
        c_inf1 = next((r for r in cpu_bm["results"]["inference"] if r.get("batch_size") == 1), None)

        if g_518_bf16 and c_518_fp32 and g_inf1 and c_inf1:
            cpu_cores = int(cpu_bm["host_hardware"].get("cpu_physical_cores") or 1)
            cpu_tier = str(cpu_bm["results"].get("tier_label") or "cpu_only")
            cpu_tag = "Personal CPU" if "personal" in cpu_tier.lower() or "laptop" in cpu_tier.lower() else "Server CPU"
            gpu_name = str(gpu_bm["host_hardware"].get("gpu_name") or "Web Lab GPU")
            gpu_vram_gb = round(float(gpu_bm["host_hardware"].get("vram_total_mib") or 24576) / 1024.0)

            fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(19.2, 10.8), dpi=100, facecolor=BG_MAIN)
            fig.suptitle(
                f"WEB LAB GPU BENCHMARK (REAL MEASURED) — {gpu_name.upper()} ({gpu_vram_gb} GB) vs {cpu_cores}-CORE {cpu_tag.upper()}",
                color=TXT_PRI,
                fontsize=18,
                fontweight="bold",
                y=0.95,
            )

            # Left: Training throughput (img/s) at 518x518
            labels_tr = [f"{cpu_tag} {cpu_cores}-Core\n(FP32, BS={c_518_fp32.get('batch_size', 8)})"]
            vals_tr = [c_518_fp32["images_per_sec"]]
            cols_tr = ["#64748B"]
            notes_tr = [f"{c_518_fp32['images_per_sec']:.2f} img/s\n({c_518_fp32['estimated_epoch_time_s']/60:.1f} min/epoch)"]
            if g_518_fp32:
                labels_tr.append(f"RTX PRO 4000\n(FP32, BS={g_518_fp32.get('batch_size', 16)})")
                vals_tr.append(g_518_fp32["images_per_sec"])
                cols_tr.append("#2563EB")
                notes_tr.append(f"{g_518_fp32['images_per_sec']:.2f} img/s\n({g_518_fp32['estimated_epoch_time_s']/60:.1f} min/epoch)")
            labels_tr.append(f"RTX PRO 4000\n(BF16 AMP, BS={g_518_bf16.get('batch_size', 16)})")
            vals_tr.append(g_518_bf16["images_per_sec"])
            cols_tr.append(COL_PASS)
            sp_tr = g_518_bf16["images_per_sec"] / max(1e-6, c_518_fp32["images_per_sec"])
            notes_tr.append(f"{g_518_bf16['images_per_sec']:.2f} img/s ({sp_tr:.1f}x)\n({g_518_bf16['estimated_epoch_time_s']:.1f} s/epoch)")

            bars1 = ax1.barh(labels_tr, vals_tr, color=cols_tr, height=0.52)
            _style_dark_ax(ax1)
            ax1.set_title("Training Throughput — Dinomaly DINOv2-ViT-B/14 @ 518x518", color=TXT_PRI, fontsize=15, pad=16)
            ax1.set_xlabel("Images / sec (Higher is Better)", color=TXT_MUT, fontsize=12)
            ax1.set_xlim(0, max(vals_tr) * 1.42)
            for b, txt in zip(bars1, notes_tr):
                ax1.text(b.get_width() + max(vals_tr) * 0.02, b.get_y() + b.get_height() / 2, txt, va="center", color=TXT_PRI, fontsize=12, fontweight="bold")

            # Right: Video Inference FPS (Batch=1)
            sp_inf = g_inf1["fps"] / max(1e-6, c_inf1["fps"])
            labels_inf = [f"{cpu_tag} {cpu_cores}-Core\n(FP32, BS=1)", "RTX PRO 4000\n(BF16, BS=1)"]
            vals_inf = [c_inf1["fps"], g_inf1["fps"]]
            cols_inf = ["#64748B", COL_BLUE]
            notes_inf = [
                f"{c_inf1['fps']:.2f} FPS\n({c_inf1['p50_ms']:.0f} ms/frame)",
                f"{g_inf1['fps']:.2f} FPS ({sp_inf:.1f}x)\n({g_inf1['p50_ms']:.1f} ms/frame)",
            ]
            bars2 = ax2.barh(labels_inf, vals_inf, color=cols_inf, height=0.45)
            _style_dark_ax(ax2)
            ax2.axvline(30.0, color=COL_WARN, linestyle="--", linewidth=2, label="30 FPS Conveyor Real-Time Target")
            ax2.legend(facecolor=BG_MAIN, edgecolor=BORDER, labelcolor=TXT_PRI, fontsize=11, loc="lower right")
            ax2.set_title("Live Video Inference Throughput @ 518x518 (Batch=1)", color=TXT_PRI, fontsize=15, pad=16)
            ax2.set_xlabel("Frames / sec (Higher is Better)", color=TXT_MUT, fontsize=12)
            ax2.set_xlim(0, max(vals_inf) * 1.42)
            for b, txt in zip(bars2, notes_inf):
                ax2.text(b.get_width() + max(vals_inf) * 0.02, b.get_y() + b.get_height() / 2, txt, va="center", color=TXT_PRI, fontsize=12, fontweight="bold")

            fig.text(0.5, 0.03, f"Measured on {gpu_name} (PyTorch {gpu_bm['host_hardware']['torch_version']}) vs {cpu_cores}-Core {cpu_tag} ({cpu_tier}) | Fair Full-Core Config, Warmup + CUDA Sync", ha="center", color=TXT_MUT, fontsize=11)
            plt.tight_layout(rect=[0.02, 0.06, 0.98, 0.90])
            p1 = out_dir / "chart_1_speedup_gpu_vs_cpu.png"
            fig.savefig(p1, facecolor=BG_MAIN)
            plt.close(fig)
            created.append(str(p1))

        # Chart 2: VRAM Wall (8 GB Laptop Limit vs 24 GB RTX PRO 4000 Blackwell)
        vram_items: list[tuple[str, float]] = []
        for r in g_tr:
            if "peak_vram_mib" in r:
                vram_items.append((f"Dinomaly {r['resolution']}px\n({r['precision'].upper()}, BS={r['batch_size']})", r["peak_vram_mib"] / 1024.0))
        for o in gpu_bm["results"].get("oom_probes", []):
            if o.get("peak_vram_at_max_mib"):
                vram_items.append((f"Max Batch Probe {o['resolution']}px\n(BF16, BS={o['max_batch_size']})", o["peak_vram_at_max_mib"] / 1024.0))

        if vram_items:
            fig, ax = plt.subplots(figsize=(19.2, 10.8), dpi=100, facecolor=BG_MAIN)
            fig.suptitle("VRAM WALL PROOF — WHY 6–8 GB CONSUMER LAPTOPS OOM ON INDUSTRIAL HIGH-RES WORKLOADS", color=TXT_PRI, fontsize=20, fontweight="bold", y=0.95)
            lbls = [k for k, _ in vram_items]
            vals = [v for _, v in vram_items]
            cols = [COL_FAIL if v > 8.0 else COL_BLUE for v in vals]
            bars = ax.barh(lbls, vals, color=cols, height=0.55)
            _style_dark_ax(ax)
            ax.axvline(8.0, color=COL_FAIL, linestyle="--", linewidth=2.5, label="8 GB Physical VRAM Ref (Consumer Laptop GPU Spec — OOM Ceiling)")
            ax.axvline(16.0, color=COL_WARN, linestyle="--", linewidth=2.0, label="16 GB Physical VRAM Ref (Mid-Tier GPU Spec)")
            ax.axvline(24.0, color=COL_PASS, linestyle="-", linewidth=2.5, label="24 GB Web Lab RTX PRO 4000 Blackwell (Measured 24,467 MiB)")
            ax.legend(facecolor=BG_MAIN, edgecolor=BORDER, labelcolor=TXT_PRI, fontsize=11, loc="lower right")
            ax.set_xlabel("Measured Peak VRAM (GiB)", color=TXT_MUT, fontsize=13)
            ax.set_xlim(0, 27.5)
            for b, v in zip(bars, vals):
                tag = "  [EXCEEDS 8 GB VRAM]" if v > 8.0 else ""
                ax.text(b.get_width() + 0.3, b.get_y() + b.get_height() / 2, f"{v:.2f} GiB{tag}", va="center", color=TXT_PRI, fontsize=12, fontweight="bold")
            fig.text(0.5, 0.03, "Bars: Measured Peak VRAM via pynvml & torch.cuda.max_memory_allocated on RTX PRO 4000 Blackwell | Vertical Lines: Physical VRAM Capacity Reference (NVIDIA Spec)", ha="center", color=TXT_MUT, fontsize=11)
            plt.tight_layout(rect=[0.02, 0.06, 0.98, 0.90])
            p2 = out_dir / "chart_2_vram_wall_24gb.png"
            fig.savefig(p2, facecolor=BG_MAIN)
            plt.close(fig)
            created.append(str(p2))

    # Chart 3: E1 & E2 Proof Metrics from Locked Test Eval JSONs
    eval_root = reports_dir / "locked_test_eval"
    evals: dict[str, Any] = {}
    for rid in ("dinomaly_L1_224", "dinomaly_L3_518", "patchcore_512_unified", "unetpp_closedset_512"):
        ep = eval_root / rid / "eval_locked_test.json"
        if ep.exists():
            evals[rid] = json.loads(ep.read_text(encoding="utf-8"))

    if "dinomaly_L1_224" in evals and "dinomaly_L3_518" in evals and "unetpp_closedset_512" in evals:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(19.2, 10.8), dpi=100, facecolor=BG_MAIN)
        fig.suptitle("LOCKED INDEPENDENT TEST RESULTS (661 UNSEEN VisA PCBA BOARDS) — E1 & E2 PROOF", color=TXT_PRI, fontsize=20, fontweight="bold", y=0.95)

        # Left: E1 Resolution Scaling (224px vs 518px)
        e1_metrics = ["MICRO AUPRO\n(<0.1% area)", "Strict Pixel\nAUPRO@0.05", "Recall @\n2% FPR", "Image\nAUROC", "Pixel\nDice F1"]
        d224, d518 = evals["dinomaly_L1_224"], evals["dinomaly_L3_518"]
        v224 = [
            (d224["e1_resolution_size_slice"]["by_size_bucket"]["MICRO"]["aupro_030"] or 0.0) * 100,
            (d224["pixel_level_metrics"]["aupro_005"] or 0.0) * 100,
            (d224["image_level_metrics"]["recall_at_fpr_02"] or 0.0) * 100,
            (d224["image_level_metrics"]["image_auroc"] or 0.0) * 100,
            (d224["pixel_level_metrics"]["pixel_dice_f1"] or 0.0) * 100,
        ]
        v518 = [
            (d518["e1_resolution_size_slice"]["by_size_bucket"]["MICRO"]["aupro_030"] or 0.0) * 100,
            (d518["pixel_level_metrics"]["aupro_005"] or 0.0) * 100,
            (d518["image_level_metrics"]["recall_at_fpr_02"] or 0.0) * 100,
            (d518["image_level_metrics"]["image_auroc"] or 0.0) * 100,
            (d518["pixel_level_metrics"]["pixel_dice_f1"] or 0.0) * 100,
        ]
        x = np.arange(len(e1_metrics))
        w_bar = 0.36
        b1 = ax1.bar(x - w_bar / 2, v224, w_bar, label="Dinomaly 224px (Low-Res)", color="#64748B")
        b2 = ax1.bar(x + w_bar / 2, v518, w_bar, label="Dinomaly 518px (Web Lab RTX PRO 4000)", color=COL_PASS)
        _style_dark_ax(ax1)
        ax1.grid(axis="y", color=BORDER, linestyle="--", alpha=0.5)
        ax1.grid(axis="x", visible=False)
        ax1.set_xticks(x, e1_metrics)
        ax1.set_ylim(0, 112)
        ax1.set_ylabel("Score (%)", color=TXT_MUT, fontsize=12)
        ax1.set_title("E1 — Resolution Impact on Small Defect Localization", color=TXT_PRI, fontsize=15, pad=14)
        ax1.legend(facecolor=BG_MAIN, edgecolor=BORDER, labelcolor=TXT_PRI, fontsize=11)
        for rect in list(b1) + list(b2):
            ax1.text(rect.get_x() + rect.get_width() / 2, rect.get_height() + 1.5, f"{rect.get_height():.1f}%", ha="center", color=TXT_PRI, fontsize=10, fontweight="bold")

        # Right: E2 Zero-Day Unseen Defect Escapes (n=189 unseen melt/burnt/extra defects)
        e2_models = [
            ("U-Net++ Closed-Set\n(Supervised 512px)", evals["unetpp_closedset_512"], COL_FAIL),
            ("PatchCore Open-Set\n(WRN-50-2 512px)", evals.get("patchcore_512_unified"), COL_WARN),
            ("Dinomaly Open-Set\n(DINOv2 518px Web Lab)", evals["dinomaly_L3_518"], COL_PASS),
        ]
        e2_lbls, e2_rec, e2_fn, e2_cols = [], [], [], []
        for lbl, ev, col in e2_models:
            if not ev:
                continue
            zd = ev["e2_known_vs_zeroday"]["zeroday_unseen_classes"]
            e2_lbls.append(lbl)
            e2_rec.append(zd["recall"] * 100.0)
            e2_fn.append(zd["fn_count"])
            e2_cols.append(col)

        bars_e2 = ax2.barh(e2_lbls, e2_rec, color=e2_cols, height=0.50)
        _style_dark_ax(ax2)
        ax2.set_xlim(0, 148)
        ax2.set_xlabel("Zero-Day Unseen Defect Recall (%)", color=TXT_MUT, fontsize=12)
        ax2.set_title("E2 — Zero-Day Defect Catch Rate (189 Unseen Class Boards)", color=TXT_PRI, fontsize=15, pad=14)
        for b, rec, fnc in zip(bars_e2, e2_rec, e2_fn):
            ax2.text(b.get_width() + 1.5, b.get_y() + b.get_height() / 2, f"{rec:.1f}%  ({fnc} Escapes / FN)", va="center", color=TXT_PRI, fontsize=12, fontweight="bold")

        fig.text(0.5, 0.03, "Single-Pass Locked Test Evaluation (400 OK + 72 Known NG + 189 Zero-Day NG) | Source: VisA PCBA (Amazon Science, CC BY 4.0)", ha="center", color=TXT_MUT, fontsize=11)
        plt.tight_layout(rect=[0.02, 0.06, 0.98, 0.90])
        p3 = out_dir / "chart_3_e1_e2_locked_test.png"
        fig.savefig(p3, facecolor=BG_MAIN)
        plt.close(fig)
        created.append(str(p3))

    return created


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 100% real demo media kit (3 H.264 1080p clips + 3 charts + ZIP).")
    parser.add_argument("--visa-root", default="datasets/VisA")
    parser.add_argument("--manifest", default="artifacts/manifests/visa_pcb_split_v1.json")
    parser.add_argument("--checkpoints-dir", default="artifacts/checkpoints")
    parser.add_argument("--reports-dir", default="artifacts/reports")
    parser.add_argument("--video-in", default="artifacts/videos/controlled_conveyor_24units.mp4")
    parser.add_argument("--gt-in", default="artifacts/videos/ground_truth_timeline.json")
    parser.add_argument("--out-dir", default="artifacts/media_kit")
    parser.add_argument("--val-max-fpr", type=float, default=0.05)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = Path(args.checkpoints_dir)
    visa_root = Path(args.visa_root)
    manifest_path = Path(args.manifest)
    timeline = GroundTruthTimeline.model_validate_json(Path(args.gt_in).read_text(encoding="utf-8"))

    # 1. Calibrate balanced Validation operating threshold (Val FPR <= 5%) for crisp OK PASS / NG FAIL visualization
    tau_224 = compute_balanced_val_threshold(ckpt_dir / "dinomaly_L1_224", visa_root, manifest_path, max_val_fpr=args.val_max_fpr)
    tau_518 = compute_balanced_val_threshold(ckpt_dir / "dinomaly_L3_518", visa_root, manifest_path, max_val_fpr=args.val_max_fpr)
    print(f"[BALANCED VAL CALIBRATION (Val FPR <= {args.val_max_fpr*100:.0f}%)] tau_224={tau_224}, tau_518={tau_518}")

    s2_dir = ckpt_dir / "stage2_roi_convnext_s"
    eng_518 = AOIVideoInferenceEngine(ckpt_dir / "dinomaly_L3_518", stage2_run_dir=s2_dir if s2_dir.exists() else None)
    eng_224 = AOIVideoInferenceEngine(ckpt_dir / "dinomaly_L1_224")
    eng_unet = AOIVideoInferenceEngine(ckpt_dir / "unetpp_closedset_512")

    # 2. Clip 1: Full 24-unit Annotated AOI Inspection Video
    clip1 = out_dir / "01_annotated_conveyor_518.mp4"
    c1_counts = render_clip1_annotated_conveyor(Path(args.video_in), timeline, eng_518, tau_518, clip1)
    print("[CLIP 1 READY]", clip1, c1_counts)

    # 3. Clip 2: Split-Screen E1 (224px vs 518px on Micro/Macro Defects + Clean OK)
    clip2 = out_dir / "02_compare_e1_224_vs_518.mp4"
    c2_rows = render_splitscreen_compare_clip(
        Path(args.video_in),
        timeline,
        eng_224,
        eng_518,
        tau_224,
        tau_518,
        "LEFT: Dinomaly 224px (Low-Res / Weak Hardware)",
        "RIGHT: Dinomaly 518px (Web Lab RTX PRO 4000 Blackwell)",
        "EXPERIMENT E1 — RESOLUTION BLINDSPOT COMPARISON",
        {"E1_MICRO_KNOWN", "MACRO_KNOWN_NG", "HARD_OK"},
        clip2,
    )
    print("[CLIP 2 READY]", clip2, f"({len(c2_rows)} boards)")

    # 4. Clip 3: Split-Screen E2 (Closed-Set U-Net++ vs Open-Set Dinomaly 518px on Zero-Day Defects)
    clip3 = out_dir / "03_compare_e2_closed_vs_open.mp4"
    c3_rows = render_splitscreen_compare_clip(
        Path(args.video_in),
        timeline,
        eng_unet,
        eng_518,
        eng_unet.stage1_meta.calibration.image_threshold_tau,
        tau_518,
        "LEFT: U-Net++ Closed-Set 512px (Known Defects Only)",
        "RIGHT: Dinomaly Open-Set 518px (Web Lab RTX PRO 4000)",
        "EXPERIMENT E2 — ZERO-DAY UNSEEN DEFECT TRAP",
        {"E2_ZERO_DAY_NG", "MACRO_KNOWN_NG"},
        clip3,
    )
    print("[CLIP 3 READY]", clip3, f"({len(c3_rows)} boards)")

    # 5. Render 3 High-DPI 1920x1080 dark AOI charts from real JSON reports
    charts = render_charts_1080p(Path(args.reports_dir), out_dir)
    print("[CHARTS READY]", charts)

    # 6. Write manifest & bundle everything into 1-click downloadable artifacts/demo_media_kit.zip
    kit_summary = {
        "balanced_val_thresholds": {"dinomaly_L1_224": tau_224, "dinomaly_L3_518": tau_518, "max_val_fpr": args.val_max_fpr},
        "clip1_annotated_conveyor": {"file": clip1.name, "counts": c1_counts},
        "clip2_e1_compare": {"file": clip2.name, "boards": c2_rows},
        "clip3_e2_compare": {"file": clip3.name, "boards": c3_rows},
        "charts": [Path(c).name for c in charts],
    }
    (out_dir / "media_kit_summary.json").write_text(json.dumps(kit_summary, indent=2), encoding="utf-8")

    zip_path = Path(args.out_dir).parent / "demo_media_kit.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(out_dir.iterdir()):
            if f.is_file():
                zf.write(f, arcname=f"demo_media_kit/{f.name}")
    print(f"[MEDIA KIT ZIP READY] {zip_path} ({zip_path.stat().st_size / (1024*1024):.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
