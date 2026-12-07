"""3-Level Industrial AOI Evaluation Metrics: Image (FNR/FPR/AUROC), Object (mAP/Macro-F1/ECE), Pixel (AUPRO/Dice/mIoU)."""

from __future__ import annotations

from typing import Any, Sequence

import cv2
import numpy as np
from sklearn.metrics import average_precision_score, confusion_matrix, f1_score, precision_recall_fscore_support, roc_auc_score, roc_curve


def compute_image_level_metrics(
    y_true: Sequence[int] | np.ndarray,
    y_score: Sequence[float] | np.ndarray,
    threshold: float,
    fn_cost: float = 20.0,
    fp_cost: float = 1.0,
) -> dict[str, Any]:
    """Compute Image-Level product PASS/FAIL metrics emphasizing False Negative Rate (Escape Rate)."""
    yt = np.asarray(y_true, dtype=np.int32)
    ys = np.asarray(y_score, dtype=np.float64)
    yp = (ys >= threshold).astype(np.int32)

    tp = int(((yp == 1) & (yt == 1)).sum())
    tn = int(((yp == 0) & (yt == 0)).sum())
    fp = int(((yp == 1) & (yt == 0)).sum())
    fn = int(((yp == 0) & (yt == 1)).sum())

    recall = tp / max(1, tp + fn)
    fnr = fn / max(1, tp + fn)
    fpr = fp / max(1, fp + tn)
    precision = tp / max(1, tp + fp)
    f1 = (2.0 * precision * recall) / max(1e-12, precision + recall)
    cost = fn_cost * fn + fp_cost * fp

    has_both = len(np.unique(yt)) == 2
    auroc = float(roc_auc_score(yt, ys)) if has_both else float("nan")
    ap = float(average_precision_score(yt, ys)) if has_both else float("nan")

    fpr_at_rec99 = float("nan")
    rec_at_fpr02 = float("nan")
    if has_both:
        fprs, tprs, _ = roc_curve(yt, ys)
        valid_rec = fprs[tprs >= 0.99]
        fpr_at_rec99 = float(valid_rec.min()) if len(valid_rec) > 0 else 1.0
        valid_fpr = tprs[fprs <= 0.02]
        rec_at_fpr02 = float(valid_fpr.max()) if len(valid_fpr) > 0 else 0.0

    return {
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "threshold": float(threshold),
        "recall": round(float(recall), 4),
        "fnr_escape_rate": round(float(fnr), 4),
        "fpr_overkill_rate": round(float(fpr), 4),
        "precision": round(float(precision), 4),
        "f1": round(float(f1), 4),
        "image_auroc": round(auroc, 4) if np.isfinite(auroc) else None,
        "image_ap": round(ap, 4) if np.isfinite(ap) else None,
        "fpr_at_recall_99": round(fpr_at_rec99, 4) if np.isfinite(fpr_at_rec99) else None,
        "recall_at_fpr_02": round(rec_at_fpr02, 4) if np.isfinite(rec_at_fpr02) else None,
        "asymmetric_cost": round(float(cost), 2),
        "cost_ratio_fn_fp": f"{int(fn_cost)}:{int(fp_cost)}",
    }


def compute_aupro(
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    max_fpr: float = 0.30,
    num_thresholds: int = 80,
) -> float:
    """Compute true Area Under Per-Region Overlap (AUPRO) up to max_fpr (MVTec/VisA standard).

    gt_masks: (N, H, W) binary {0, 1}
    anomaly_maps: (N, H, W) continuous float
    """
    gt = (np.asarray(gt_masks) > 0).astype(np.uint8)
    am = np.asarray(anomaly_maps, dtype=np.float32)

    # Extract every connected component region across all GT masks
    regions: list[tuple[int, np.ndarray]] = []
    for idx in range(gt.shape[0]):
        if gt[idx].sum() == 0:
            continue
        n_comp, labels = cv2.connectedComponents(gt[idx], connectivity=8)
        for cid in range(1, n_comp):
            region_mask = labels == cid
            if region_mask.sum() > 0:
                regions.append((idx, region_mask))

    if not regions:
        return float("nan")

    bg_mask = gt == 0
    total_bg = int(bg_mask.sum())
    if total_bg == 0:
        return float("nan")

    # Threshold grid spanning full anomaly score range (log/quantile focused near high tail)
    bg_scores = am[bg_mask]
    fg_scores = am[gt > 0]
    q_bg = np.quantile(bg_scores, np.linspace(max(0.0, 1.0 - max_fpr * 1.25), 1.0, num_thresholds // 2))
    q_all = np.linspace(float(am.min()), float(am.max()), num_thresholds // 2)
    thresholds = np.unique(np.concatenate([q_bg, q_all, [float(fg_scores.min()), float(am.max()) + 1e-6]]))[::-1]

    fprs: list[float] = [0.0]
    pros: list[float] = [0.0]

    for th in thresholds:
        pred = am >= th
        fpr = float((pred & bg_mask).sum()) / float(total_bg)
        overlaps = [float(pred[img_i][reg_m].sum()) / float(reg_m.sum()) for img_i, reg_m in regions]
        pro = float(np.mean(overlaps))
        fprs.append(fpr)
        pros.append(pro)
        if fpr >= max_fpr:
            break

    fprs_arr = np.asarray(fprs, dtype=np.float64)
    pros_arr = np.asarray(pros, dtype=np.float64)
    order = np.argsort(fprs_arr)
    fprs_arr = fprs_arr[order]
    pros_arr = pros_arr[order]

    # Interpolate exact endpoint at max_fpr
    if fprs_arr[-1] < max_fpr:
        fprs_arr = np.append(fprs_arr, max_fpr)
        pros_arr = np.append(pros_arr, pros_arr[-1])
    else:
        pro_at_limit = float(np.interp(max_fpr, fprs_arr, pros_arr))
        keep = fprs_arr < max_fpr
        fprs_arr = np.append(fprs_arr[keep], max_fpr)
        pros_arr = np.append(pros_arr[keep], pro_at_limit)

    area = float(np.trapezoid(pros_arr, fprs_arr) / max_fpr)
    return float(np.clip(area, 0.0, 1.0))


def compute_pixel_level_metrics(
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    pixel_threshold: float,
) -> dict[str, Any]:
    """Compute Pixel-level localization metrics: AUPRO@0.30, AUPRO@0.05, Pixel-AUROC, Dice, mIoU."""
    gt = (np.asarray(gt_masks) > 0).astype(np.uint8)
    am = np.asarray(anomaly_maps, dtype=np.float32)
    pred = (am >= pixel_threshold).astype(np.uint8)

    inter = int((pred & gt).sum())
    pred_sum = int(pred.sum())
    gt_sum = int(gt.sum())
    union = int((pred | gt).sum())

    dice = (2.0 * inter) / max(1, pred_sum + gt_sum)
    iou = inter / max(1, union)

    # Subsample pixels if massive (>2M) for fast exact-estimate Pixel-AUROC
    flat_gt = gt.reshape(-1)
    flat_am = am.reshape(-1)
    if len(np.unique(flat_gt)) == 2:
        if flat_gt.size > 1_500_000:
            rng = np.random.default_rng(42)
            idx = rng.choice(flat_gt.size, size=1_500_000, replace=False)
            p_auroc = float(roc_auc_score(flat_gt[idx], flat_am[idx]))
        else:
            p_auroc = float(roc_auc_score(flat_gt, flat_am))
    else:
        p_auroc = float("nan")

    aupro_30 = compute_aupro(gt, am, max_fpr=0.30)
    aupro_05 = compute_aupro(gt, am, max_fpr=0.05)

    return {
        "pixel_threshold": float(pixel_threshold),
        "aupro_030": round(aupro_30, 4) if np.isfinite(aupro_30) else None,
        "aupro_005": round(aupro_05, 4) if np.isfinite(aupro_05) else None,
        "pixel_auroc": round(p_auroc, 4) if np.isfinite(p_auroc) else None,
        "pixel_dice_f1": round(float(dice), 4),
        "pixel_miou": round(float(iou), 4),
    }


def _mask_to_boxes(mask: np.ndarray, score_map: np.ndarray | None = None, min_area: int = 4) -> list[tuple[list[int], float]]:
    m = (mask > 0).astype(np.uint8)
    n_comp, labels, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    out: list[tuple[list[int], float]] = []
    for cid in range(1, n_comp):
        area = int(stats[cid, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        x = int(stats[cid, cv2.CC_STAT_LEFT])
        y = int(stats[cid, cv2.CC_STAT_TOP])
        w = int(stats[cid, cv2.CC_STAT_WIDTH])
        h = int(stats[cid, cv2.CC_STAT_HEIGHT])
        sc = float(score_map[labels == cid].max()) if score_map is not None else 1.0
        out.append(([x, y, x + w, y + h], sc))
    return out


def _bbox_iou(a: list[int], b: list[int]) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def compute_object_map_from_masks(
    gt_masks: np.ndarray,
    anomaly_maps: np.ndarray,
    pixel_threshold: float,
    iou_thresholds: Sequence[float] = (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95),
) -> dict[str, float]:
    """Compute class-agnostic defect instance mAP@50 and mAP@50-95 from predicted masks vs GT masks."""
    gt = (np.asarray(gt_masks) > 0).astype(np.uint8)
    am = np.asarray(anomaly_maps, dtype=np.float32)

    all_gt_boxes: list[list[list[int]]] = []
    all_pred_entries: list[tuple[int, list[int], float]] = []
    total_gt = 0

    for i in range(gt.shape[0]):
        gboxes = [b for b, _ in _mask_to_boxes(gt[i], None)]
        all_gt_boxes.append(gboxes)
        total_gt += len(gboxes)
        pred_bin = (am[i] >= pixel_threshold).astype(np.uint8)
        for pbox, pscore in _mask_to_boxes(pred_bin, am[i]):
            all_pred_entries.append((i, pbox, pscore))

    if total_gt == 0:
        return {"map50": 0.0, "map50_95": 0.0}

    all_pred_entries.sort(key=lambda t: t[2], reverse=True)
    aps: dict[float, float] = {}

    for iou_th in iou_thresholds:
        matched = [np.zeros(len(g), dtype=bool) for g in all_gt_boxes]
        tp = np.zeros(len(all_pred_entries), dtype=np.float64)
        fp = np.zeros(len(all_pred_entries), dtype=np.float64)

        for idx, (img_i, pbox, _) in enumerate(all_pred_entries):
            gboxes = all_gt_boxes[img_i]
            best_iou = 0.0
            best_j = -1
            for j, gbox in enumerate(gboxes):
                if matched[img_i][j]:
                    continue
                v = _bbox_iou(pbox, gbox)
                if v > best_iou:
                    best_iou = v
                    best_j = j
            if best_iou >= iou_th and best_j >= 0:
                tp[idx] = 1.0
                matched[img_i][best_j] = True
            else:
                fp[idx] = 1.0

        cum_tp = np.cumsum(tp)
        cum_fp = np.cumsum(fp)
        rec = cum_tp / float(total_gt)
        prec = cum_tp / np.maximum(1.0, cum_tp + cum_fp)
        # 101-point COCO AP interpolation
        rec_grid = np.linspace(0.0, 1.0, 101)
        ap = float(np.mean([prec[rec >= r].max() if (rec >= r).any() else 0.0 for r in rec_grid]))
        aps[iou_th] = ap

    return {
        "map50": round(aps.get(0.50, 0.0), 4),
        "map50_95": round(float(np.mean(list(aps.values()))), 4),
    }


def compute_multiclass_and_calibration_metrics(
    y_true_names: Sequence[str],
    y_pred_names: Sequence[str],
    confidences: Sequence[float],
) -> dict[str, Any]:
    """Compute Per-Class Precision/Recall/F1, Macro-F1, Confusion Matrix, and 10-bin ECE."""
    labels = sorted(set(y_true_names) | set(y_pred_names))
    p, r, f, sup = precision_recall_fscore_support(y_true_names, y_pred_names, labels=labels, zero_division=0)
    per_class = {
        lbl: {
            "precision": round(float(p[i]), 4),
            "recall": round(float(r[i]), 4),
            "f1": round(float(f[i]), 4),
            "support": int(sup[i]),
        }
        for i, lbl in enumerate(labels)
    }
    macro_f1 = float(f1_score(y_true_names, y_pred_names, labels=labels, average="macro", zero_division=0))
    cm = confusion_matrix(y_true_names, y_pred_names, labels=labels).tolist()

    # Expected Calibration Error (10 equal-width confidence bins)
    confs = np.asarray(confidences, dtype=np.float64)
    correct = np.asarray([1.0 if t == pr else 0.0 for t, pr in zip(y_true_names, y_pred_names)], dtype=np.float64)
    ece = 0.0
    n = max(1, len(correct))
    bins = np.linspace(0.0, 1.0, 11)
    for b in range(10):
        lo, hi = bins[b], bins[b + 1]
        in_bin = (confs >= lo) & (confs <= hi if b == 9 else confs < hi)
        cnt = int(in_bin.sum())
        if cnt > 0:
            ece += (cnt / n) * abs(float(correct[in_bin].mean()) - float(confs[in_bin].mean()))

    return {
        "labels": labels,
        "per_class": per_class,
        "macro_f1": round(macro_f1, 4),
        "confusion_matrix": cm,
        "ece": round(float(ece), 4),
    }
