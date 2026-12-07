"""Unified PyTorch Training Engine for PatchCore, Dinomaly, EfficientAD-M, U-Net++, and Stage-2 ROI."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.utils.data import DataLoader

from industrial_aoi.evaluation.metrics import compute_aupro, compute_image_level_metrics
from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.models.efficientad import EfficientADModel
from industrial_aoi.models.factory import save_checkpoint_bundle
from industrial_aoi.models.patchcore import PatchCoreModel
from industrial_aoi.models.stage2_classifier import FocalLabelSmoothingLoss, Stage2ROIClassifier
from industrial_aoi.models.unetpp import UNetPlusPlusModel
from industrial_aoi.schemas import CalibrationConfig, CheckpointMeta, DatasetSourceMeta
from industrial_aoi.training.calibration import (
    calibrate_image_and_pixel_thresholds,
    calibrate_stage2_temperature_and_reject,
)
from industrial_aoi.utils.hardware import ResourceMonitor
from industrial_aoi.utils.reproducibility import seed_worker, set_global_seed, write_env_freeze


def _get_amp_context(device: torch.device, precision: str):
    if device.type == "cuda" and precision in {"bf16", "bfloat16"}:
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return torch.amp.autocast("cuda", dtype=dtype)
    if device.type == "cuda" and precision in {"fp16", "float16"}:
        return torch.amp.autocast("cuda", dtype=torch.float16)
    return torch.amp.autocast("cpu", enabled=False)


@torch.no_grad()
def collect_localization_outputs(
    model: torch.nn.Module,
    loader: DataLoader,
    device: torch.device,
    precision: str = "bf16",
) -> dict[str, Any]:
    """Run deterministic inference on a validation/test loader collecting scores, masks, and metadata."""
    model.to(device).eval()
    all_labels: list[int] = []
    all_scores: list[float] = []
    all_gt_masks: list[np.ndarray] = []
    all_amaps: list[np.ndarray] = []
    all_meta: list[dict[str, Any]] = []

    for batch in loader:
        imgs = batch["image"].to(device, non_blocking=True)
        with _get_amp_context(device, precision):
            out = model(imgs)
        scores = out["image_score"].float().cpu().numpy()
        amaps = out["anomaly_map"].squeeze(1).float().cpu().numpy()
        gt_m = batch["mask"].squeeze(1).numpy().astype(np.uint8)
        labels = batch["label"].numpy().astype(np.int32)

        for i in range(len(labels)):
            all_labels.append(int(labels[i]))
            all_scores.append(float(scores[i]))
            all_gt_masks.append(gt_m[i])
            all_amaps.append(amaps[i])
            all_meta.append(
                {
                    "sample_id": batch["sample_id"][i],
                    "board_family": batch["board_family"][i],
                    "defect_type": batch["defect_type"][i],
                    "is_zero_day": bool(batch["is_zero_day"][i]),
                    "size_bucket": batch["size_bucket"][i],
                    "label": int(labels[i]),
                }
            )

    return {
        "labels": np.asarray(all_labels, dtype=np.int32),
        "scores": np.asarray(all_scores, dtype=np.float64),
        "gt_masks": np.stack(all_gt_masks, axis=0) if all_gt_masks else np.empty((0, 1, 1), dtype=np.uint8),
        "anomaly_maps": np.stack(all_amaps, axis=0) if all_amaps else np.empty((0, 1, 1), dtype=np.float32),
        "meta": all_meta,
    }


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def train_patchcore(
    model: PatchCoreModel,
    train_loader: DataLoader,
    val_loader: DataLoader,
    run_dir: str | Path,
    run_id: str,
    input_resolution: tuple[int, int],
    dataset_source: DatasetSourceMeta,
    device: torch.device,
    model_kwargs: dict[str, Any] | None = None,
    seed: int = 42,
) -> CheckpointMeta:
    set_global_seed(seed)
    rdir = Path(run_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    write_env_freeze(rdir / "env_freeze.txt")

    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)
    t0 = time.perf_counter()
    with ResourceMonitor() as mon:
        bank_stats = model.fit_memory_bank(train_loader, device=device)
        val_out = collect_localization_outputs(model, val_loader, device=device, precision="fp32")
    elapsed = time.perf_counter() - t0
    hw = mon.summary()

    cal = calibrate_image_and_pixel_thresholds(
        val_out["labels"], val_out["scores"], val_out["gt_masks"], val_out["anomaly_maps"]
    )
    img_m = compute_image_level_metrics(val_out["labels"], val_out["scores"], threshold=cal.image_threshold_tau)
    aupro = compute_aupro(val_out["gt_masks"], val_out["anomaly_maps"], max_fpr=0.30)

    log_row = {
        "step": 1,
        "fit_time_s": round(elapsed, 2),
        "val_aupro_030": round(aupro, 4) if np.isfinite(aupro) else None,
        "val_image_auroc": img_m["image_auroc"],
        "val_fnr": img_m["fnr_escape_rate"],
        "val_fpr": img_m["fpr_overkill_rate"],
        **bank_stats,
        **hw,
    }
    _append_jsonl(rdir / "metrics.jsonl", log_row)

    _, meta = save_checkpoint_bundle(
        model=model,
        run_dir=rdir,
        run_id=run_id,
        architecture="patchcore_wrn50_2",
        paradigm="open_set_anomaly_localization",
        input_resolution=input_resolution,
        dataset_source=dataset_source,
        calibration=cal,
        precision="fp32",
        filename="best_safety.pt",
        model_kwargs=model_kwargs,
        extra_metrics=log_row,
    )
    return meta


def train_dinomaly(
    model: DinomalyModel,
    train_loader: DataLoader,
    val_loader: DataLoader,
    run_dir: str | Path,
    run_id: str,
    input_resolution: tuple[int, int],
    dataset_source: DatasetSourceMeta,
    device: torch.device,
    total_iters: int = 10000,
    eval_every_iters: int = 1000,
    warmup_iters: int = 100,
    lr: float = 2e-3,
    weight_decay: float = 1e-4,
    grad_accum: int = 1,
    precision: str = "bf16",
    hard_mining_p_start: float = 0.1,
    hard_mining_p_end: float = 0.9,
    model_kwargs: dict[str, Any] | None = None,
    seed: int = 42,
) -> CheckpointMeta:
    set_global_seed(seed)
    rdir = Path(run_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    write_env_freeze(rdir / "env_freeze.txt")

    model.to(device)
    optimizer = torch.optim.AdamW(model.trainable_parameters(), lr=lr, weight_decay=weight_decay, betas=(0.9, 0.999))

    def _lr_lambda(step: int) -> float:
        if step < warmup_iters:
            return float(step + 1) / float(max(1, warmup_iters))
        prog = float(step - warmup_iters) / float(max(1, total_iters - warmup_iters))
        return 0.005 + 0.995 * 0.5 * (1.0 + math.cos(math.pi * min(1.0, prog)))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda=_lr_lambda)
    scaler = torch.amp.GradScaler("cuda", enabled=(device.type == "cuda" and precision in {"fp16", "float16"}))

    best_aupro = -1.0
    best_cost = float("inf")
    best_cal = CalibrationConfig()
    best_metrics_row: dict[str, Any] = {}

    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    data_iter = iter(train_loader)
    metrics_file = rdir / "metrics.jsonl"

    with ResourceMonitor() as mon:
        step = 0
        running_loss = 0.0
        running_imgs = 0
        data_time_acc = 0.0
        compute_time_acc = 0.0
        window_t0 = time.perf_counter()

        while step < total_iters:
            model.train()
            model.encoder.eval()
            optimizer.zero_grad(set_to_none=True)
            p_mine = hard_mining_p_start + (hard_mining_p_end - hard_mining_p_start) * (step / max(1, total_iters))

            for _ in range(grad_accum):
                t_d0 = time.perf_counter()
                try:
                    batch = next(data_iter)
                except StopIteration:
                    data_iter = iter(train_loader)
                    batch = next(data_iter)
                imgs = batch["image"].to(device, non_blocking=True)
                data_time_acc += time.perf_counter() - t_d0

                t_c0 = time.perf_counter()
                with _get_amp_context(device, precision):
                    loss = model.compute_loss(imgs, hard_mining_p=p_mine) / float(grad_accum)
                if scaler.is_enabled():
                    scaler.scale(loss).backward()
                else:
                    loss.backward()
                if device.type == "cuda":
                    torch.cuda.synchronize(device)
                compute_time_acc += time.perf_counter() - t_c0

                running_loss += float(loss.item()) * grad_accum
                running_imgs += int(imgs.shape[0])

            if scaler.is_enabled():
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.trainable_parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
            else:
                torch.nn.utils.clip_grad_norm_(model.trainable_parameters(), 1.0)
                optimizer.step()
            scheduler.step()
            step += 1

            if step % eval_every_iters == 0 or step == total_iters:
                win_elapsed = max(1e-6, time.perf_counter() - window_t0)
                val_out = collect_localization_outputs(model, val_loader, device=device, precision=precision)
                cal = calibrate_image_and_pixel_thresholds(
                    val_out["labels"], val_out["scores"], val_out["gt_masks"], val_out["anomaly_maps"]
                )
                img_m = compute_image_level_metrics(val_out["labels"], val_out["scores"], threshold=cal.image_threshold_tau)
                aupro = compute_aupro(val_out["gt_masks"], val_out["anomaly_maps"], max_fpr=0.30)
                hw = mon.summary()

                row = {
                    "step": step,
                    "train_loss": round(running_loss / max(1, eval_every_iters), 5),
                    "lr": round(float(scheduler.get_last_lr()[0]), 6),
                    "val_aupro_030": round(aupro, 4) if np.isfinite(aupro) else 0.0,
                    "val_image_auroc": img_m["image_auroc"],
                    "val_fnr": img_m["fnr_escape_rate"],
                    "val_fpr": img_m["fpr_overkill_rate"],
                    "val_cost": img_m["asymmetric_cost"],
                    "window_time_s": round(win_elapsed, 2),
                    "data_time_s": round(data_time_acc, 2),
                    "compute_time_s": round(compute_time_acc, 2),
                    "images_per_sec": round(running_imgs / win_elapsed, 2),
                    **hw,
                }
                _append_jsonl(metrics_file, row)

                if row["val_aupro_030"] >= best_aupro:
                    best_aupro = row["val_aupro_030"]
                    save_checkpoint_bundle(
                        model=model,
                        run_dir=rdir,
                        run_id=run_id,
                        architecture="dinomaly_dinov2_vitb14_unified",
                        paradigm="open_set_anomaly_localization",
                        input_resolution=input_resolution,
                        dataset_source=dataset_source,
                        calibration=cal,
                        precision=precision,
                        filename="best_localization.pt",
                        model_kwargs=model_kwargs,
                        extra_metrics=row,
                    )

                if img_m["asymmetric_cost"] <= best_cost:
                    best_cost = img_m["asymmetric_cost"]
                    best_cal = cal
                    best_metrics_row = row
                    save_checkpoint_bundle(
                        model=model,
                        run_dir=rdir,
                        run_id=run_id,
                        architecture="dinomaly_dinov2_vitb14_unified",
                        paradigm="open_set_anomaly_localization",
                        input_resolution=input_resolution,
                        dataset_source=dataset_source,
                        calibration=cal,
                        precision=precision,
                        filename="best_safety.pt",
                        model_kwargs=model_kwargs,
                        extra_metrics=row,
                    )

                running_loss = 0.0
                running_imgs = 0
                data_time_acc = 0.0
                compute_time_acc = 0.0
                window_t0 = time.perf_counter()

    # Save resumable last checkpoint
    torch.save(
        {
            "step": total_iters,
            "model_state_dict": model.state_dict(),
            "optimizer_state_dict": optimizer.state_dict(),
            "scheduler_state_dict": scheduler.state_dict(),
        },
        rdir / "last.pt",
    )

    # Ensure checkpoint_meta.json points to best_safety.pt
    _, final_meta = save_checkpoint_bundle(
        model=model,
        run_dir=rdir,
        run_id=run_id,
        architecture="dinomaly_dinov2_vitb14_unified",
        paradigm="open_set_anomaly_localization",
        input_resolution=input_resolution,
        dataset_source=dataset_source,
        calibration=best_cal,
        precision=precision,
        filename="best_safety.pt" if not (rdir / "best_safety.pt").exists() else "last_weights.pt",
        model_kwargs=model_kwargs,
        extra_metrics=best_metrics_row,
    )
    # Restore meta pointer to best_safety.pt if it was written earlier
    if (rdir / "best_safety.pt").exists():
        from industrial_aoi.utils.reproducibility import sha256_file

        final_meta.checkpoint_file = "best_safety.pt"
        final_meta.checkpoint_sha256 = sha256_file(rdir / "best_safety.pt")
        (rdir / "checkpoint_meta.json").write_text(final_meta.model_dump_json(indent=2), encoding="utf-8")
    return final_meta


def train_efficientad(
    model: EfficientADModel,
    train_loader: DataLoader,
    val_loader: DataLoader,
    run_dir: str | Path,
    run_id: str,
    input_resolution: tuple[int, int],
    dataset_source: DatasetSourceMeta,
    device: torch.device,
    total_iters: int = 25000,
    eval_every_iters: int = 2500,
    lr: float = 1e-4,
    weight_decay: float = 1e-5,
    precision: str = "bf16",
    model_kwargs: dict[str, Any] | None = None,
    seed: int = 42,
) -> CheckpointMeta:
    set_global_seed(seed)
    rdir = Path(run_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    write_env_freeze(rdir / "env_freeze.txt")

    model.to(device)
    model.fit_teacher_stats(train_loader, device=device)
    optimizer = torch.optim.Adam(model.trainable_parameters(), lr=lr, weight_decay=weight_decay)

    data_iter = iter(train_loader)
    best_cal = CalibrationConfig()
    best_row: dict[str, Any] = {}
    metrics_file = rdir / "metrics.jsonl"

    with ResourceMonitor() as mon:
        for step in range(1, total_iters + 1):
            model.train()
            model.teacher.eval()
            try:
                batch = next(data_iter)
            except StopIteration:
                data_iter = iter(train_loader)
                batch = next(data_iter)
            imgs = batch["image"].to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with _get_amp_context(device, precision):
                loss = model.compute_loss(imgs)
            loss.backward()
            optimizer.step()

            if step % eval_every_iters == 0 or step == total_iters:
                model.calibrate_quantiles(train_loader, device=device)
                val_out = collect_localization_outputs(model, val_loader, device=device, precision=precision)
                cal = calibrate_image_and_pixel_thresholds(
                    val_out["labels"], val_out["scores"], val_out["gt_masks"], val_out["anomaly_maps"]
                )
                img_m = compute_image_level_metrics(val_out["labels"], val_out["scores"], threshold=cal.image_threshold_tau)
                aupro = compute_aupro(val_out["gt_masks"], val_out["anomaly_maps"], max_fpr=0.30)
                best_cal = cal
                best_row = {
                    "step": step,
                    "train_loss": round(float(loss.item()), 5),
                    "val_aupro_030": round(aupro, 4) if np.isfinite(aupro) else 0.0,
                    "val_fnr": img_m["fnr_escape_rate"],
                    "val_fpr": img_m["fpr_overkill_rate"],
                    **mon.summary(),
                }
                _append_jsonl(metrics_file, best_row)

    _, meta = save_checkpoint_bundle(
        model=model,
        run_dir=rdir,
        run_id=run_id,
        architecture="efficientad_m",
        paradigm="open_set_anomaly_localization",
        input_resolution=input_resolution,
        dataset_source=dataset_source,
        calibration=best_cal,
        precision=precision,
        filename="best_safety.pt",
        model_kwargs=model_kwargs,
        extra_metrics=best_row,
    )
    return meta


def train_unetpp_closedset(
    model: UNetPlusPlusModel,
    train_loader: DataLoader,
    val_loader: DataLoader,
    run_dir: str | Path,
    run_id: str,
    input_resolution: tuple[int, int],
    dataset_source: DatasetSourceMeta,
    device: torch.device,
    epochs: int = 60,
    lr_decoder: float = 2e-4,
    lr_encoder: float = 5e-5,
    weight_decay: float = 1e-2,
    grad_accum: int = 1,
    precision: str = "bf16",
    early_stop_patience: int = 12,
    model_kwargs: dict[str, Any] | None = None,
    seed: int = 42,
) -> CheckpointMeta:
    """Fair Closed-Set Supervised Segmentation Trainer on Train_OK + Train_Known_NG."""
    set_global_seed(seed)
    rdir = Path(run_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    write_env_freeze(rdir / "env_freeze.txt")

    model.to(device)
    enc_params = list(model.encoder.parameters())
    enc_ids = {id(p) for p in enc_params}
    dec_params = [p for p in model.parameters() if id(p) not in enc_ids]
    optimizer = torch.optim.AdamW(
        [
            {"params": enc_params, "lr": lr_encoder},
            {"params": dec_params, "lr": lr_decoder},
        ],
        weight_decay=weight_decay,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs), eta_min=1e-6)
    metrics_file = rdir / "metrics.jsonl"

    best_aupro = -1.0
    best_cal = CalibrationConfig()
    best_row: dict[str, Any] = {}
    no_improve = 0

    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    with ResourceMonitor() as mon:
        for epoch in range(1, epochs + 1):
            model.train()
            t0 = time.perf_counter()
            loss_acc = 0.0
            n_imgs = 0
            optimizer.zero_grad(set_to_none=True)

            for b_idx, batch in enumerate(train_loader, start=1):
                imgs = batch["image"].to(device, non_blocking=True)
                masks = batch["mask"].to(device, non_blocking=True)
                with _get_amp_context(device, precision):
                    loss = model.compute_loss(imgs, masks) / float(grad_accum)
                loss.backward()
                loss_acc += float(loss.item()) * grad_accum
                n_imgs += int(imgs.shape[0])
                if b_idx % grad_accum == 0 or b_idx == len(train_loader):
                    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)

            scheduler.step()
            if device.type == "cuda":
                torch.cuda.synchronize(device)
            ep_time = max(1e-6, time.perf_counter() - t0)

            val_out = collect_localization_outputs(model, val_loader, device=device, precision=precision)
            cal = calibrate_image_and_pixel_thresholds(
                val_out["labels"], val_out["scores"], val_out["gt_masks"], val_out["anomaly_maps"]
            )
            img_m = compute_image_level_metrics(val_out["labels"], val_out["scores"], threshold=cal.image_threshold_tau)
            aupro = compute_aupro(val_out["gt_masks"], val_out["anomaly_maps"], max_fpr=0.30)
            aupro_val = round(aupro, 4) if np.isfinite(aupro) else 0.0

            row = {
                "epoch": epoch,
                "train_loss": round(loss_acc / max(1, len(train_loader)), 5),
                "val_aupro_030": aupro_val,
                "val_image_auroc": img_m["image_auroc"],
                "val_fnr": img_m["fnr_escape_rate"],
                "val_fpr": img_m["fpr_overkill_rate"],
                "epoch_time_s": round(ep_time, 2),
                "images_per_sec": round(n_imgs / ep_time, 2),
                **mon.summary(),
            }
            _append_jsonl(metrics_file, row)

            if aupro_val >= best_aupro:
                best_aupro = aupro_val
                best_cal = cal
                best_row = row
                no_improve = 0
                save_checkpoint_bundle(
                    model=model,
                    run_dir=rdir,
                    run_id=run_id,
                    architecture="unetpp_convnext_small",
                    paradigm="closed_set_supervised_segmentation",
                    input_resolution=input_resolution,
                    dataset_source=dataset_source,
                    calibration=cal,
                    precision=precision,
                    filename="best_safety.pt",
                    model_kwargs=model_kwargs,
                    extra_metrics=row,
                )
            else:
                no_improve += 1
                if no_improve >= early_stop_patience:
                    break

    from industrial_aoi.models.factory import load_checkpoint_bundle

    _, meta = load_checkpoint_bundle(rdir, device="cpu", verify_sha256=True)
    return meta


def train_stage2_classifier(
    model: Stage2ROIClassifier,
    train_loader: DataLoader,
    val_loader: DataLoader,
    run_dir: str | Path,
    run_id: str,
    dataset_source: DatasetSourceMeta,
    device: torch.device,
    epochs: int = 40,
    lr: float = 2e-4,
    weight_decay: float = 1e-2,
    precision: str = "bf16",
    model_kwargs: dict[str, Any] | None = None,
    seed: int = 42,
) -> CheckpointMeta:
    """Train Stage-2 Multi-Scale 6-ch ROI Defect Classifier + Temperature Scaling + UNKNOWN_DEFECT gate."""
    set_global_seed(seed)
    rdir = Path(run_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    write_env_freeze(rdir / "env_freeze.txt")

    model.to(device)
    loss_fn = FocalLabelSmoothingLoss(gamma=2.0, label_smoothing=0.05)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, epochs), eta_min=1e-6)
    metrics_file = rdir / "metrics.jsonl"

    best_acc = -1.0
    best_state = None
    best_val_logits = None
    best_val_targets = None

    for epoch in range(1, epochs + 1):
        model.train()
        loss_sum = 0.0
        for batch in train_loader:
            x = batch["roi"].to(device, non_blocking=True)
            y = batch["class_id"].to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with _get_amp_context(device, precision):
                logits = model(x)
                loss = loss_fn(logits, y)
            loss.backward()
            optimizer.step()
            loss_sum += float(loss.item())
        scheduler.step()

        # Validate
        model.eval()
        v_logits, v_targets = [], []
        with torch.no_grad():
            for batch in val_loader:
                x = batch["roi"].to(device, non_blocking=True)
                y = batch["class_id"].to(device, non_blocking=True)
                v_logits.append(model(x).float().cpu())
                v_targets.append(y.cpu())
        if v_logits:
            lg = torch.cat(v_logits, dim=0)
            tg = torch.cat(v_targets, dim=0)
            acc = float((lg.argmax(dim=-1) == tg).float().mean().item())
        else:
            lg = torch.empty((0, model.num_classes))
            tg = torch.empty((0,), dtype=torch.long)
            acc = 0.0

        _append_jsonl(metrics_file, {"epoch": epoch, "train_loss": round(loss_sum / max(1, len(train_loader)), 5), "val_acc": round(acc, 4)})
        if acc >= best_acc:
            best_acc = acc
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            best_val_logits = lg
            best_val_targets = tg

    if best_state is not None:
        model.load_state_dict(best_state)

    if best_val_logits is not None and best_val_targets is not None and best_val_logits.shape[0] > 0:
        temp, tau_unk = calibrate_stage2_temperature_and_reject(best_val_logits, best_val_targets)
    else:
        temp, tau_unk = 1.0, 0.55

    model.temperature.fill_(temp)
    model.unknown_reject_tau.fill_(tau_unk)

    cal = CalibrationConfig(
        calibrated_on_split="validation_only",
        threshold_policy="temperature_scaling_nll_5th_pct_unknown_reject",
        stage2_temperature=temp,
        stage2_unknown_reject_tau=tau_unk,
    )
    kw = dict(model_kwargs or {})
    kw["num_classes"] = model.num_classes
    kw["class_names"] = model.class_names

    _, meta = save_checkpoint_bundle(
        model=model,
        run_dir=rdir,
        run_id=run_id,
        architecture="convnext_small_multiscale_roi",
        paradigm="calibrated_roi_defect_classifier",
        input_resolution=(224, 224),
        dataset_source=dataset_source,
        calibration=cal,
        precision=precision,
        filename="best_stage2.pt",
        model_kwargs=kw,
        extra_metrics={"val_acc": round(best_acc, 4), "temperature": temp, "unknown_reject_tau": tau_unk},
    )
    return meta
