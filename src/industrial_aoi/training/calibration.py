"""Validation-only threshold calibration (cost-sensitive FN policy + Stage-2 Temperature Scaling)."""

from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from industrial_aoi.schemas import CalibrationConfig


def calibrate_image_and_pixel_thresholds(
    val_labels: np.ndarray,
    val_image_scores: np.ndarray,
    val_gt_masks: np.ndarray,
    val_anomaly_maps: np.ndarray,
    target_val_recall: float = 0.98,
    fn_cost: float = 20.0,
    fp_cost: float = 1.0,
) -> CalibrationConfig:
    """Select frozen PASS/FAIL image threshold and pixel contour threshold strictly on Validation Set."""
    yt = np.asarray(val_labels, dtype=np.int32)
    ys = np.asarray(val_image_scores, dtype=np.float64)

    candidates = np.unique(np.concatenate([ys, np.linspace(float(ys.min()), float(ys.max()), 120)]))
    best_tau = float(np.median(ys))
    best_fpr_under_recall = float("inf")
    best_cost = float("inf")
    found_recall_feasible = False

    for tau in candidates:
        yp = (ys >= tau).astype(np.int32)
        tp = int(((yp == 1) & (yt == 1)).sum())
        fn = int(((yp == 0) & (yt == 1)).sum())
        fp = int(((yp == 1) & (yt == 0)).sum())
        tn = int(((yp == 0) & (yt == 0)).sum())
        rec = tp / max(1, tp + fn)
        fpr = fp / max(1, fp + tn)
        cost = fn_cost * fn + fp_cost * fp

        if rec >= target_val_recall:
            if not found_recall_feasible or fpr < best_fpr_under_recall or (fpr == best_fpr_under_recall and cost < best_cost):
                found_recall_feasible = True
                best_fpr_under_recall = fpr
                best_cost = cost
                best_tau = float(tau)
        elif not found_recall_feasible and cost < best_cost:
            best_cost = cost
            best_tau = float(tau)

    # Optimal pixel F1 (Dice) threshold on Validation anomaly maps
    gt_px = (np.asarray(val_gt_masks) > 0).astype(np.uint8)
    am_px = np.asarray(val_anomaly_maps, dtype=np.float32)
    px_cands = np.quantile(am_px, np.linspace(0.85, 0.999, 40)) if am_px.size > 0 else np.array([0.5])
    best_px_tau = float(px_cands[0])
    best_dice = -1.0
    for pt in px_cands:
        pred = (am_px >= pt).astype(np.uint8)
        inter = int((pred & gt_px).sum())
        denom = int(pred.sum() + gt_px.sum())
        dice = (2.0 * inter) / max(1, denom)
        if dice > best_dice:
            best_dice = dice
            best_px_tau = float(pt)

    score_min = float(np.quantile(ys, 0.01))
    score_max = float(np.quantile(ys, 0.99))
    if score_max <= score_min:
        score_max = score_min + 1e-4

    return CalibrationConfig(
        calibrated_on_split="validation_only",
        threshold_policy=f"val_recall_ge_{int(target_val_recall*100)}pct_cost_{int(fn_cost)}_to_{int(fp_cost)}",
        image_threshold_tau=round(best_tau, 6),
        pixel_threshold_tau=round(best_px_tau, 6),
        score_norm_min=round(score_min, 6),
        score_norm_max=round(score_max, 6),
    )


def score_to_calibrated_confidence(score: float, cal: CalibrationConfig) -> float:
    """Convert raw anomaly score into a meaningful [0, 1] confidence relative to calibrated tau."""
    span = max(1e-5, cal.score_norm_max - cal.score_norm_min)
    # Center logistic sigmoid at image_threshold_tau scaled by validation spread
    z = (score - cal.image_threshold_tau) / (0.25 * span)
    prob_fail = float(1.0 / (1.0 + np.exp(-np.clip(z, -20.0, 20.0))))
    return round(prob_fail if score >= cal.image_threshold_tau else (1.0 - prob_fail), 4)


def calibrate_stage2_temperature_and_reject(
    val_logits: torch.Tensor,
    val_targets: torch.Tensor,
    unknown_quantile: float = 0.05,
) -> tuple[float, float]:
    """Optimize scalar temperature T via NLL on Validation Known-Defect logits & pick open-set reject tau."""
    logits = val_logits.detach().float().cpu()
    targets = val_targets.detach().long().cpu()
    if logits.shape[0] < 2:
        return 1.0, 0.55

    log_temp = nn.Parameter(torch.zeros(1))
    optimizer = torch.optim.LBFGS([log_temp], lr=0.1, max_iter=50)

    def _closure() -> torch.Tensor:
        optimizer.zero_grad()
        temp = torch.exp(log_temp).clamp(0.05, 10.0)
        loss = F.cross_entropy(logits / temp, targets)
        loss.backward()
        return loss

    optimizer.step(_closure)
    best_t = float(torch.exp(log_temp).clamp(0.05, 10.0).item())
    probs = torch.softmax(logits / best_t, dim=-1)
    max_probs = probs.max(dim=-1).values.numpy()
    tau_unknown = float(np.clip(np.quantile(max_probs, unknown_quantile), 0.35, 0.90))
    return round(best_t, 4), round(tau_unknown, 4)
