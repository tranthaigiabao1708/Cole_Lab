"""Fair 3-Tier Hardware Benchmark Engine with Anti-Bias Controls (NB04 / D5: PA1)."""

from __future__ import annotations

import gc
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil
import torch
from torch.utils.data import DataLoader, TensorDataset

from industrial_aoi.models.factory import build_model
from industrial_aoi.utils.hardware import ResourceMonitor, verify_hardware_environment
from industrial_aoi.utils.reproducibility import utc_now_iso


def _sync(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def _amp_ctx(device: torch.device, precision: str):
    if device.type == "cuda" and precision in {"bf16", "bfloat16"}:
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return torch.amp.autocast("cuda", dtype=dtype)
    if device.type == "cuda" and precision in {"fp16", "float16"}:
        return torch.amp.autocast("cuda", dtype=torch.float16)
    return torch.amp.autocast("cpu", enabled=False)


def configure_fair_cpu_threads() -> int:
    """Explicitly enable ALL physical CPU cores (anti-bias rule: never handicap CPU to 1 thread)."""
    physical = psutil.cpu_count(logical=False) or 1
    torch.set_num_threads(physical)
    return physical


def find_max_batch_size_before_oom(
    architecture: str,
    resolution: int,
    device: torch.device,
    precision: str = "bf16",
    candidate_batches: tuple[int, ...] = (1, 2, 4, 8, 12, 16, 24, 32),
    model_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Probe exact Max Trainable Batch Size before CUDA OOM on the active GPU."""
    if device.type != "cuda":
        return {"max_batch_size": None, "first_oom_batch": None, "note": "OOM probe applies to CUDA devices."}

    max_ok = 0
    first_oom = None
    peak_vram_at_max = 0.0

    for bs in candidate_batches:
        gc.collect()
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats(device)
        try:
            model = build_model(architecture, model_kwargs).to(device).train()
            x = torch.randn(bs, 3, resolution, resolution, device=device)
            with _amp_ctx(device, precision):
                if architecture.startswith("unetpp"):
                    m = torch.zeros(bs, 1, resolution, resolution, device=device)
                    loss = model.compute_loss(x, m)
                elif architecture.startswith("dinomaly"):
                    loss = model.compute_loss(x, hard_mining_p=0.5)
                else:
                    loss = model.compute_loss(x)
            loss.backward()
            _sync(device)
            max_ok = bs
            peak_vram_at_max = round(torch.cuda.max_memory_allocated(device) / (1024**2), 1)
            del model, x, loss
        except torch.cuda.OutOfMemoryError:
            first_oom = bs
            gc.collect()
            torch.cuda.empty_cache()
            break
    gc.collect()
    torch.cuda.empty_cache()
    return {
        "architecture": architecture,
        "resolution": resolution,
        "precision": precision,
        "max_batch_size": max_ok,
        "first_oom_batch": first_oom,
        "peak_vram_at_max_mib": peak_vram_at_max,
    }


def benchmark_training_step(
    architecture: str,
    resolution: int,
    batch_size: int,
    device: torch.device,
    precision: str = "bf16",
    warmup_steps: int = 20,
    measured_steps: int = 30,
    dataset_size_for_epoch: int = 3216,
    model_kwargs: dict[str, Any] | None = None,
    dataloader: DataLoader | None = None,
) -> dict[str, Any]:
    """Measure fair training throughput separating data_load_ms vs compute_ms with warmup & CUDA sync."""
    if device.type == "cpu":
        configure_fair_cpu_threads()
    else:
        gc.collect()
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats(device)

    model = build_model(architecture, model_kwargs).to(device)
    params = model.trainable_parameters() if hasattr(model, "trainable_parameters") else list(model.parameters())
    optimizer = torch.optim.AdamW(params, lr=1e-3)
    model.train()

    if dataloader is None:
        # Synthetic tensor batch matching exact shapes when profiling pure compute
        n_synth = max(batch_size * 4, batch_size)
        ds = TensorDataset(
            torch.randn(n_synth, 3, resolution, resolution),
            torch.zeros(n_synth, 1, resolution, resolution),
        )
        loader = DataLoader(ds, batch_size=batch_size, shuffle=False, pin_memory=(device.type == "cuda"))
        is_dict_loader = False
    else:
        loader = dataloader
        is_dict_loader = True

    it = iter(loader)
    data_times_ms: list[float] = []
    compute_times_ms: list[float] = []
    total_steps = warmup_steps + measured_steps

    with ResourceMonitor() as mon:
        for step in range(total_steps):
            t_d0 = time.perf_counter()
            try:
                batch = next(it)
            except StopIteration:
                it = iter(loader)
                batch = next(it)
            if is_dict_loader:
                imgs = batch["image"].to(device, non_blocking=True)
                masks = batch["mask"].to(device, non_blocking=True) if "mask" in batch else None
            else:
                imgs = batch[0].to(device, non_blocking=True)
                masks = batch[1].to(device, non_blocking=True)
            _sync(device)
            t_d1 = time.perf_counter()

            optimizer.zero_grad(set_to_none=True)
            with _amp_ctx(device, precision):
                if architecture.startswith("unetpp"):
                    loss = model.compute_loss(imgs, masks)
                elif architecture.startswith("dinomaly"):
                    loss = model.compute_loss(imgs, hard_mining_p=0.5)
                else:
                    loss = model.compute_loss(imgs)
            loss.backward()
            optimizer.step()
            _sync(device)
            t_c1 = time.perf_counter()

            if step >= warmup_steps:
                data_times_ms.append((t_d1 - t_d0) * 1000.0)
                compute_times_ms.append((t_c1 - t_d1) * 1000.0)

    hw = mon.summary()
    avg_step_s = (float(np.mean(data_times_ms)) + float(np.mean(compute_times_ms))) / 1000.0
    imgs_per_sec = batch_size / max(1e-6, avg_step_s)
    est_epoch_s = dataset_size_for_epoch / max(1e-6, imgs_per_sec)

    return {
        "architecture": architecture,
        "resolution": resolution,
        "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "CPU",
        "device_type": device.type,
        "precision": precision,
        "batch_size": batch_size,
        "warmup_steps": warmup_steps,
        "measured_steps": measured_steps,
        "avg_data_load_ms": round(float(np.mean(data_times_ms)), 3),
        "avg_compute_ms": round(float(np.mean(compute_times_ms)), 3),
        "images_per_sec": round(float(imgs_per_sec), 2),
        "estimated_epoch_time_s": round(float(est_epoch_s), 2),
        "extrapolated_from_steps": measured_steps,
        "dataset_size_ref": dataset_size_for_epoch,
        **hw,
    }


@torch.no_grad()
def benchmark_inference_latency(
    architecture: str,
    resolution: int,
    device: torch.device,
    precision: str = "bf16",
    batch_sizes: tuple[int, ...] = (1, 8),
    warmup_iters: int = 20,
    measured_iters: int = 60,
    model_kwargs: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Measure P50/P95/P99 latency (ms) and throughput (FPS) for Batch=1 and Batch=8."""
    if device.type == "cpu":
        configure_fair_cpu_threads()
    model = build_model(architecture, model_kwargs).to(device).eval()

    results = []
    for bs in batch_sizes:
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats(device)
        x = torch.randn(bs, 3, resolution, resolution, device=device)
        latencies_ms: list[float] = []
        with ResourceMonitor() as mon:
            for step in range(warmup_iters + measured_iters):
                _sync(device)
                t0 = time.perf_counter()
                with _amp_ctx(device, precision):
                    _ = model(x)
                _sync(device)
                t1 = time.perf_counter()
                if step >= warmup_iters:
                    latencies_ms.append((t1 - t0) * 1000.0)
        arr = np.asarray(latencies_ms, dtype=np.float64)
        mean_ms = float(arr.mean())
        fps = (bs * 1000.0) / max(1e-6, mean_ms)
        hw = mon.summary()
        results.append(
            {
                "architecture": architecture,
                "resolution": resolution,
                "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "CPU",
                "precision": precision,
                "batch_size": bs,
                "p50_ms": round(float(np.percentile(arr, 50)), 2),
                "p95_ms": round(float(np.percentile(arr, 95)), 2),
                "p99_ms": round(float(np.percentile(arr, 99)), 2),
                "fps": round(float(fps), 2),
                **hw,
            }
        )
    return results


def benchmark_dataloader_workers(
    dataset: Any,
    batch_size: int = 16,
    worker_counts: tuple[int, ...] = (0, 2, 4, 6),
    max_batches: int = 20,
) -> list[dict[str, Any]]:
    """Demonstrate CPU DataLoader bottleneck vs optimized num_workers + pin_memory honestly."""
    out = []
    for nw in worker_counts:
        loader = DataLoader(
            dataset,
            batch_size=batch_size,
            shuffle=False,
            num_workers=nw,
            pin_memory=torch.cuda.is_available(),
            persistent_workers=(nw > 0),
        )
        t0 = time.perf_counter()
        n_imgs = 0
        for b_idx, batch in enumerate(loader):
            n_imgs += int(batch["image"].shape[0])
            if b_idx + 1 >= max_batches:
                break
        elapsed = max(1e-6, time.perf_counter() - t0)
        out.append(
            {
                "num_workers": nw,
                "pin_memory": torch.cuda.is_available(),
                "images_loaded": n_imgs,
                "elapsed_s": round(elapsed, 3),
                "load_images_per_sec": round(n_imgs / elapsed, 2),
            }
        )
    return out


def save_benchmark_report(report: dict[str, Any], output_path: str | Path) -> Path:
    env = verify_hardware_environment()
    payload = {
        "generated_at_utc": utc_now_iso(),
        "host_hardware": env.model_dump(),
        "results": report,
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out
