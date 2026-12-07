"""E1 (Resolution x Size), E2 (Known vs Zero-Day) Proof Tables & 100% FN / Top-10 FP Error Analysis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from industrial_aoi.evaluation.metrics import compute_aupro, compute_image_level_metrics


def build_e1_size_sliced_metrics(
    records_meta: list[dict[str, Any]],
    image_scores: np.ndarray,
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    """Slice Locked Test performance by Defect Size Bucket (MICRO / SMALL / MEDIUM / LARGE)."""
    labels = np.array([1 if m["label"] == 1 else 0 for m in records_meta], dtype=np.int32)
    overall = compute_image_level_metrics(labels, image_scores, threshold=threshold)
    ok_indices = [i for i, m in enumerate(records_meta) if m["label"] == 0]

    by_bucket: dict[str, Any] = {}
    for bucket in ("MICRO", "SMALL", "MEDIUM", "LARGE"):
        ng_indices = [i for i, m in enumerate(records_meta) if m["label"] == 1 and m["size_bucket"] == bucket]
        if not ng_indices:
            by_bucket[bucket] = {"count_ng": 0, "recall": None, "fnr": None, "aupro_030": None}
            continue
        sub_idx = ok_indices + ng_indices
        sub_yt = labels[sub_idx]
        sub_ys = image_scores[sub_idx]
        sub_img = compute_image_level_metrics(sub_yt, sub_ys, threshold=threshold)
        sub_aupro = compute_aupro(gt_masks[sub_idx], anomaly_maps[sub_idx], max_fpr=0.30)
        by_bucket[bucket] = {
            "count_ng": len(ng_indices),
            "recall": sub_img["recall"],
            "fnr": sub_img["fnr_escape_rate"],
            "fn_count": sub_img["fn"],
            "aupro_030": round(sub_aupro, 4) if np.isfinite(sub_aupro) else None,
        }

    return {
        "overall": overall,
        "by_size_bucket": by_bucket,
    }


def build_e2_known_vs_zeroday_metrics(
    records_meta: list[dict[str, Any]],
    image_scores: np.ndarray,
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    threshold: float,
    predicted_defect_types: list[str] | None = None,
) -> dict[str, Any]:
    """Compare performance separately on Known Defects (Unseen Boards) vs Zero-Day Held-Out Classes."""
    ok_idx = [i for i, m in enumerate(records_meta) if m["label"] == 0]
    known_idx = [i for i, m in enumerate(records_meta) if m["label"] == 1 and not m["is_zero_day"]]
    zd_idx = [i for i, m in enumerate(records_meta) if m["label"] == 1 and m["is_zero_day"]]

    labels = np.array([1 if m["label"] == 1 else 0 for m in records_meta], dtype=np.int32)

    def _eval_subset(pos_indices: list[int]) -> dict[str, Any]:
        if not pos_indices:
            return {"count_ng": 0, "recall": None, "fn_count": 0, "aupro_030": None}
        sub = ok_idx + pos_indices
        img_m = compute_image_level_metrics(labels[sub], image_scores[sub], threshold=threshold)
        aupro = compute_aupro(gt_masks[sub], anomaly_maps[sub], max_fpr=0.30)
        return {
            "count_ng": len(pos_indices),
            "recall": img_m["recall"],
            "fnr_escape_rate": img_m["fnr_escape_rate"],
            "fn_count": img_m["fn"],
            "aupro_030": round(aupro, 4) if np.isfinite(aupro) else None,
        }

    ok_scores = image_scores[ok_idx]
    ok_fp = int((ok_scores >= threshold).sum())
    ok_fpr = ok_fp / max(1, len(ok_idx))

    unknown_defect_recall = None
    if predicted_defect_types is not None and zd_idx:
        caught_as_unknown = sum(1 for i in zd_idx if predicted_defect_types[i] == "UNKNOWN_DEFECT")
        unknown_defect_recall = round(caught_as_unknown / float(len(zd_idx)), 4)

    return {
        "known_defects": _eval_subset(known_idx),
        "zeroday_unseen_classes": _eval_subset(zd_idx),
        "normal_ok_count": len(ok_idx),
        "normal_ok_fp_count": ok_fp,
        "normal_ok_fpr_overkill": round(float(ok_fpr), 4),
        "zeroday_unknown_defect_recall": unknown_defect_recall,
    }


def export_error_analysis_panels(
    output_dir: str | Path,
    records_meta: list[dict[str, Any]],
    raw_images_rgb: list[np.ndarray],
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    image_scores: np.ndarray,
    image_threshold: float,
    pixel_threshold: float,
    top_k_fp: int = 10,
) -> dict[str, Any]:
    """Export 100% of False Negatives (Escapes) + Top-K worst False Positives as 4-column visual grids."""
    out = Path(output_dir)
    fn_dir = out / "false_negatives"
    fp_dir = out / "false_positives"
    fn_dir.mkdir(parents=True, exist_ok=True)
    fp_dir.mkdir(parents=True, exist_ok=True)

    fn_cases = []
    fp_cases = []
    for idx, meta in enumerate(records_meta):
        pred = 1 if image_scores[idx] >= image_threshold else 0
        yt = int(meta["label"])
        if yt == 1 and pred == 0:
            fn_cases.append((idx, float(image_scores[idx])))
        elif yt == 0 and pred == 1:
            fp_cases.append((idx, float(image_scores[idx])))

    # Sort FNs lowest score first (worst misses), FPs highest score first (worst false calls)
    fn_cases.sort(key=lambda t: t[1])
    fp_cases.sort(key=lambda t: t[1], reverse=True)

    saved_fn = []
    for idx, score in fn_cases:
        panel = _render_4col_panel(raw_images_rgb[idx], gt_masks[idx], anomaly_maps[idx], pixel_threshold)
        fname = f"FN_{records_meta[idx]['sample_id']}_score_{score:.3f}.png"
        cv2.imwrite(str(fn_dir / fname), cv2.cvtColor(panel, cv2.COLOR_RGB2BGR))
        saved_fn.append(
            {
                "sample_id": records_meta[idx]["sample_id"],
                "board_family": records_meta[idx]["board_family"],
                "defect_type": records_meta[idx]["defect_type"],
                "size_bucket": records_meta[idx]["size_bucket"],
                "is_zero_day": records_meta[idx]["is_zero_day"],
                "score": round(score, 4),
                "panel_file": f"false_negatives/{fname}",
            }
        )

    saved_fp = []
    for idx, score in fp_cases[:top_k_fp]:
        panel = _render_4col_panel(raw_images_rgb[idx], gt_masks[idx], anomaly_maps[idx], pixel_threshold)
        fname = f"FP_{records_meta[idx]['sample_id']}_score_{score:.3f}.png"
        cv2.imwrite(str(fp_dir / fname), cv2.cvtColor(panel, cv2.COLOR_RGB2BGR))
        saved_fp.append(
            {
                "sample_id": records_meta[idx]["sample_id"],
                "board_family": records_meta[idx]["board_family"],
                "score": round(score, 4),
                "panel_file": f"false_positives/{fname}",
            }
        )

    summary = {
        "total_false_negatives": len(saved_fn),
        "total_false_positives": len(fp_cases),
        "exported_false_positives": len(saved_fp),
        "false_negatives": saved_fn,
        "top_false_positives": saved_fp,
    }
    (out / "error_analysis_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def _render_4col_panel(
    raw_rgb: np.ndarray,
    gt_mask: np.ndarray,
    anom_map: np.ndarray,
    pixel_threshold: float,
) -> np.ndarray:
    h, w = gt_mask.shape[:2]
    raw = cv2.resize(raw_rgb, (w, h), interpolation=cv2.INTER_LINEAR)

    # Column 2: GT mask highlighted with green outline on raw image
    gt_vis = raw.copy()
    gt_contours, _ = cv2.findContours((gt_mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(gt_vis, gt_contours, -1, (22, 163, 74), 2)

    # Column 3: Normalized anomaly heatmap
    am_min, am_max = float(anom_map.min()), float(anom_map.max())
    am_norm = ((anom_map - am_min) / max(1e-6, am_max - am_min) * 255.0).astype(np.uint8)
    heat_bgr = cv2.applyColorMap(am_norm, cv2.COLORMAP_INFERNO)
    heat_rgb = cv2.cvtColor(heat_bgr, cv2.COLOR_BGR2RGB)
    heat_blend = cv2.addWeighted(raw, 0.65, heat_rgb, 0.35, 0)

    # Column 4: Predicted non-occluding outer contour (red)
    pred_vis = raw.copy()
    pred_bin = (anom_map >= pixel_threshold).astype(np.uint8)
    p_contours, _ = cv2.findContours(pred_bin, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(pred_vis, p_contours, -1, (220, 38, 38), 2)

    return np.concatenate([raw, gt_vis, heat_blend, pred_vis], axis=1)
