"""Unified 2-Stage Video Inference Engine & Non-Occluding Industrial Export Pipeline."""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch

from industrial_aoi.data.datasets import extract_multiscale_roi_crop, rgb_to_normalized_tensor
from industrial_aoi.models.factory import load_checkpoint_bundle
from industrial_aoi.models.stage2_classifier import Stage2ROIClassifier
from industrial_aoi.schemas import (
    CheckpointMeta,
    DetectedDefect,
    FrameInferenceResult,
    GroundTruthTimeline,
    ProcessingTimeBreakdown,
    ProductTimelineEntry,
    VerificationMatch,
)
from industrial_aoi.training.calibration import score_to_calibrated_confidence
from industrial_aoi.video.rle import extract_defects_from_binary_mask


class AOIVideoInferenceEngine:
    """Loads verified Jupyter checkpoints and performs real frame/video AOI inspection."""

    def __init__(
        self,
        stage1_run_dir: str | Path,
        stage2_run_dir: str | Path | None = None,
        device: str | torch.device | None = None,
        verify_sha256: bool = True,
    ) -> None:
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.stage1_model, self.stage1_meta = load_checkpoint_bundle(
            stage1_run_dir, device=self.device, verify_sha256=verify_sha256
        )
        self.stage2_model: Stage2ROIClassifier | None = None
        self.stage2_meta: CheckpointMeta | None = None
        if stage2_run_dir and Path(stage2_run_dir).exists():
            m2, meta2 = load_checkpoint_bundle(stage2_run_dir, device=self.device, verify_sha256=verify_sha256)
            if isinstance(m2, Stage2ROIClassifier):
                self.stage2_model = m2
                self.stage2_meta = meta2

        self.in_h, self.in_w = self.stage1_meta.input_resolution

    @property
    def active_device_label(self) -> str:
        return torch.cuda.get_device_name(0) if self.device.type == "cuda" else "CPU"

    @torch.no_grad()
    def infer_frame(
        self,
        frame_rgb: np.ndarray,
        frame_index: int = 0,
        station_roi_xywh: tuple[int, int, int, int] | None = None,
        product_entry: ProductTimelineEntry | None = None,
        threshold_override: float | None = None,
        return_heatmap: bool = False,
    ) -> tuple[FrameInferenceResult, np.ndarray | None]:
        """Run real Stage-1 (+ optional Stage-2) inference on a single RGB frame."""
        t0 = time.perf_counter()
        fh, fw = frame_rgb.shape[:2]

        if station_roi_xywh is not None:
            rx, ry, rw, rh = station_roi_xywh
            roi_rgb = frame_rgb[ry : ry + rh, rx : rx + rw]
            ox, oy = rx, ry
        else:
            roi_rgb = frame_rgb
            ox, oy = 0, 0
            rw, rh = fw, fh

        # Resize ROI to exact model input resolution
        resized = cv2.resize(roi_rgb, (self.in_w, self.in_h), interpolation=cv2.INTER_LINEAR)
        tensor = rgb_to_normalized_tensor(resized).unsqueeze(0).to(self.device)
        t1 = time.perf_counter()

        amp_enabled = self.device.type == "cuda" and self.stage1_meta.precision in {"bf16", "bfloat16", "fp16", "float16"}
        amp_dtype = torch.bfloat16 if (self.device.type == "cuda" and torch.cuda.is_bf16_supported() and "bf16" in self.stage1_meta.precision) else torch.float16
        with torch.amp.autocast("cuda", dtype=amp_dtype, enabled=amp_enabled):
            out = self.stage1_model(tensor)
        if self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
        t2 = time.perf_counter()

        raw_score = float(out["image_score"].float().item())
        amap_model = out["anomaly_map"].squeeze().float().cpu().numpy()
        amap_roi = cv2.resize(amap_model, (rw, rh), interpolation=cv2.INTER_LINEAR)

        cal = self.stage1_meta.calibration
        tau_img = float(threshold_override) if threshold_override is not None else cal.image_threshold_tau
        tau_px = cal.pixel_threshold_tau
        is_fail = raw_score >= tau_img
        confidence = score_to_calibrated_confidence(raw_score, cal)

        detected: list[DetectedDefect] = []
        if is_fail:
            bin_mask = (amap_roi >= tau_px).astype(np.uint8)
            raw_defs = extract_defects_from_binary_mask(
                bin_mask,
                score_map=amap_roi,
                min_area_px=12,
                margin_pad_px=4,
                offset_xy=(ox, oy),
            )
            # Fallback if image score passed tau_img but pixel map peak was slightly below tau_px
            if not raw_defs and amap_roi.size > 0:
                hi_mask = (amap_roi >= float(np.quantile(amap_roi, 0.995))).astype(np.uint8)
                raw_defs = extract_defects_from_binary_mask(
                    hi_mask, score_map=amap_roi, min_area_px=4, margin_pad_px=4, offset_xy=(ox, oy)
                )

            for d in raw_defs:
                defect_label = "ANOMALY" if self.stage1_meta.paradigm == "open_set_anomaly_localization" else "DEFECT"
                defect_conf = confidence
                if self.stage2_model is not None:
                    lx, ly, lw, lh = d["bbox_local_xywh"]  # type: ignore[misc]
                    roi_t = extract_multiscale_roi_crop(roi_rgb, (lx, ly, lw, lh)).unsqueeze(0).to(self.device)
                    s2 = self.stage2_model.predict_with_open_set_reject(roi_t)[0]
                    defect_label = str(s2["defect_type"])
                    defect_conf = float(s2["confidence"])

                detected.append(
                    DetectedDefect(
                        defect_id=int(d["defect_id"]),  # type: ignore[arg-type]
                        defect_type=defect_label,
                        bbox_xywh=[int(v) for v in d["bbox_xywh"]],  # type: ignore[union-attr]
                        contour_polygon=d["contour_polygon"],  # type: ignore[arg-type]
                        area_px=int(d["area_px"]),  # type: ignore[arg-type]
                        area_pct=float(d["area_pct"]),  # type: ignore[arg-type]
                        confidence=round(defect_conf, 4),
                    )
                )

        # Ground-truth verification (strictly post-hoc, NEVER used during inference!)
        ver = VerificationMatch(gt_loaded=False)
        product_id = None
        if product_entry is not None:
            product_id = product_entry.product_id
            gt_res = product_entry.gt_result
            pred_res = "FAIL" if is_fail else "PASS"
            if gt_res == "FAIL" and pred_res == "FAIL":
                m_status = "TP"
            elif gt_res == "PASS" and pred_res == "PASS":
                m_status = "TN"
            elif gt_res == "PASS" and pred_res == "FAIL":
                m_status = "FP"
            else:
                m_status = "FN"
            ver = VerificationMatch(gt_loaded=True, gt_result=gt_res, match_status=m_status)

        t3 = time.perf_counter()
        result = FrameInferenceResult(
            frame_index=frame_index,
            product_id=product_id,
            checkpoint_run_id=self.stage1_meta.run_id,
            checkpoint_sha256=self.stage1_meta.checkpoint_sha256,
            device_active=self.active_device_label,
            inspection_result="FAIL" if is_fail else "PASS",
            anomaly_score=round(raw_score, 5),
            threshold_tau=round(tau_img, 5),
            confidence=confidence,
            processing_time_ms=ProcessingTimeBreakdown(
                preprocess_ms=round((t1 - t0) * 1000.0, 2),
                gpu_forward_ms=round((t2 - t1) * 1000.0, 2),
                postprocess_ms=round((t3 - t2) * 1000.0, 2),
                total_ms=round((t3 - t0) * 1000.0, 2),
            ),
            defects=detected,
            verification=ver,
        )

        full_heatmap = None
        if return_heatmap:
            full_heatmap = np.zeros((fh, fw), dtype=np.float32)
            full_heatmap[oy : oy + rh, ox : ox + rw] = amap_roi
        return result, full_heatmap

    def run_on_video(
        self,
        video_path: str | Path,
        timeline: GroundTruthTimeline | None = None,
        threshold_override: float | None = None,
        export_dir: str | Path | None = None,
    ) -> list[FrameInferenceResult]:
        """Run full video inspection and optionally export non-occluding annotated MP4, CSV, JSON, and ROI PNGs."""
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise FileNotFoundError(f"Unable to open video: {video_path}")

        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        station_roi = tuple(timeline.station_roi_xywh) if (timeline and len(timeline.station_roi_xywh) == 4) else None

        # Map frame_index -> active product during dwell window
        frame_to_product: dict[int, ProductTimelineEntry] = {}
        if timeline is not None:
            for p in timeline.products:
                for f_idx in range(p.dwell_start_frame, p.dwell_end_frame + 1):
                    frame_to_product[f_idx] = p

        writer = None
        snap_dir = None
        if export_dir is not None:
            edir = Path(export_dir)
            edir.mkdir(parents=True, exist_ok=True)
            snap_dir = edir / "defect_snapshots"
            snap_dir.mkdir(exist_ok=True)
            writer = cv2.VideoWriter(str(edir / "annotated_inspection.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

        results: list[FrameInferenceResult] = []
        f_idx = 0
        try:
            while True:
                ok, bgr = cap.read()
                if not ok:
                    break
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                prod = frame_to_product.get(f_idx)

                if timeline is not None and prod is None:
                    # Board in transit between station triggers
                    res = FrameInferenceResult(
                        frame_index=f_idx,
                        product_id=None,
                        checkpoint_run_id=self.stage1_meta.run_id,
                        checkpoint_sha256=self.stage1_meta.checkpoint_sha256,
                        device_active=self.active_device_label,
                        inspection_result="TRANSIT",
                    )
                else:
                    res, _ = self.infer_frame(
                        rgb,
                        frame_index=f_idx,
                        station_roi_xywh=station_roi,
                        product_entry=prod,
                        threshold_override=threshold_override,
                    )
                results.append(res)

                if writer is not None:
                    annotated = draw_non_occluding_overlay(rgb, res)
                    writer.write(cv2.cvtColor(annotated, cv2.COLOR_RGB2BGR))
                if snap_dir is not None and prod is not None and f_idx == prod.trigger_frame and res.inspection_result == "FAIL":
                    cv2.imwrite(str(snap_dir / f"{prod.product_id}_FAIL.png"), bgr)
                f_idx += 1
        finally:
            cap.release()
            if writer is not None:
                writer.release()

        if export_dir is not None:
            export_inspection_reports(results, export_dir, timeline=timeline)

        return results


def draw_non_occluding_overlay(frame_rgb: np.ndarray, res: FrameInferenceResult) -> np.ndarray:
    """Draw thin 2px outer contours/bboxes + outer header bar ONLY (never covering defect pixels)."""
    vis = frame_rgb.copy()
    h, w = vis.shape[:2]

    # Top industrial telemetry strip sits strictly inside top dark rail (0..44px), never over PCB
    cv2.rectangle(vis, (0, 0), (w, 44), (15, 20, 26), -1)
    status_color = (22, 163, 74) if res.inspection_result == "PASS" else ((220, 38, 38) if res.inspection_result == "FAIL" else (100, 116, 139))
    header = (
        f"PRODUCT: {res.product_id or 'TRANSIT'}  |  RESULT: {res.inspection_result}  |  "
        f"CONF: {res.confidence:.2f}  |  TIME: {res.processing_time_ms.total_ms:.1f} ms"
    )
    if res.verification.gt_loaded and res.verification.match_status:
        header += f"  |  GT: {res.verification.gt_result} ({res.verification.match_status})"
    cv2.putText(vis, header, (16, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.62, status_color, 2, cv2.LINE_AA)

    for d in res.defects:
        x, y, bw, bh = d.bbox_xywh
        box_color = (217, 119, 6) if d.defect_type == "UNKNOWN_DEFECT" else (220, 38, 38)
        if len(d.contour_polygon) >= 3:
            pts = np.asarray(d.contour_polygon, dtype=np.int32).reshape((-1, 1, 2))
            cv2.polylines(vis, [pts], True, box_color, 2, cv2.LINE_AA)
        cv2.rectangle(vis, (x, y), (x + bw, y + bh), box_color, 1, cv2.LINE_AA)
        # Place label cleanly ABOVE outer bbox margin (never inside defect)
        tag = f"#{d.defect_id} {d.defect_type} ({d.confidence:.2f})"
        ty = max(58, y - 6)
        cv2.putText(vis, tag, (x, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.5, box_color, 1, cv2.LINE_AA)
    return vis


def export_inspection_reports(
    results: list[FrameInferenceResult],
    export_dir: str | Path,
    timeline: GroundTruthTimeline | None = None,
) -> dict[str, str]:
    """Write verifiable inspection_report.csv and inspection_log.json."""
    edir = Path(export_dir)
    edir.mkdir(parents=True, exist_ok=True)
    json_path = edir / "inspection_log.json"
    csv_path = edir / "inspection_report.csv"

    # Extract per-product rows at trigger_frame when timeline is present, else all frames
    trigger_frames = {p.trigger_frame for p in timeline.products} if timeline else None
    selected = [r for r in results if trigger_frames is None or r.frame_index in trigger_frames]

    json_path.write_text(json.dumps([r.model_dump() for r in selected], indent=2), encoding="utf-8")

    fieldnames = [
        "frame_index",
        "product_id",
        "inspection_result",
        "defect_types",
        "defect_count",
        "defect_locations",
        "anomaly_score",
        "threshold_tau",
        "confidence",
        "processing_time_ms",
        "ground_truth",
        "match_status",
        "checkpoint_run_id",
        "device_active",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in selected:
            writer.writerow(
                {
                    "frame_index": r.frame_index,
                    "product_id": r.product_id or "",
                    "inspection_result": r.inspection_result,
                    "defect_types": ";".join(d.defect_type for d in r.defects),
                    "defect_count": len(r.defects),
                    "defect_locations": ";".join(str(d.bbox_xywh) for d in r.defects),
                    "anomaly_score": r.anomaly_score,
                    "threshold_tau": r.threshold_tau,
                    "confidence": r.confidence,
                    "processing_time_ms": r.processing_time_ms.total_ms,
                    "ground_truth": r.verification.gt_result or "N/A",
                    "match_status": r.verification.match_status or "N/A",
                    "checkpoint_run_id": r.checkpoint_run_id,
                    "device_active": r.device_active,
                }
            )
    return {"json_path": str(json_path), "csv_path": str(csv_path)}
