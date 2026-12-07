"""Web Lab Pre-Flight Hardware Gate (NB00), GPU auto-profiling, and live resource telemetry."""

from __future__ import annotations

import platform
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil
import torch
import torch.nn.functional as F

from industrial_aoi.schemas import HardwareProfile
from industrial_aoi.utils.reproducibility import utc_now_iso


def query_nvidia_smi() -> dict[str, Any]:
    """Query exact GPU name, VRAM, driver, compute capability and power limit via nvidia-smi."""
    if not shutil.which("nvidia-smi"):
        return {
            "available": False,
            "gpu_name": "NO_NVIDIA_SMI",
            "vram_total_mib": 0,
            "vram_free_mib": 0,
            "driver_version": "N/A",
            "compute_capability": "N/A",
            "power_limit_w": "N/A",
        }
    cmd = [
        "nvidia-smi",
        "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap,power.limit",
        "--format=csv,noheader,nounits",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return {
            "available": False,
            "gpu_name": "NVIDIA_SMI_ERROR",
            "vram_total_mib": 0,
            "vram_free_mib": 0,
            "driver_version": "N/A",
            "compute_capability": "N/A",
            "power_limit_w": "N/A",
        }
    first_line = res.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in first_line.split(",")]
    while len(parts) < 6:
        parts.append("N/A")
    return {
        "available": True,
        "gpu_name": parts[0],
        "vram_total_mib": int(float(parts[1])) if parts[1].replace(".", "", 1).isdigit() else 0,
        "vram_free_mib": int(float(parts[2])) if parts[2].replace(".", "", 1).isdigit() else 0,
        "driver_version": parts[3],
        "compute_capability": parts[4],
        "power_limit_w": parts[5],
    }


def run_cuda_bf16_sdpa_sanity() -> tuple[bool, bool]:
    """Verify BF16 matmul and Flash/SDPA attention execute without CUDA kernel errors."""
    if not torch.cuda.is_available():
        return False, False
    bf16_ok = bool(torch.cuda.is_bf16_supported())
    sdpa_ok = False
    try:
        dtype = torch.bfloat16 if bf16_ok else torch.float16
        a = torch.randn(4, 16, 64, device="cuda", dtype=dtype)
        b = torch.randn(4, 64, 16, device="cuda", dtype=dtype)
        _ = torch.bmm(a, b)
        q = torch.randn(2, 8, 256, 64, device="cuda", dtype=dtype)
        k = torch.randn(2, 8, 256, 64, device="cuda", dtype=dtype)
        v = torch.randn(2, 8, 256, 64, device="cuda", dtype=dtype)
        out = F.scaled_dot_product_attention(q, k, v)
        torch.cuda.synchronize()
        sdpa_ok = bool(torch.isfinite(out).all().item())
    except Exception:
        sdpa_ok = False
    return bf16_ok, sdpa_ok


def select_hardware_profile_name(vram_total_mib: int, cuda_available: bool) -> tuple[str, str]:
    """Map verified VRAM to hardware profile YAML matching Document 02 Section 1.1."""
    if not cuda_available:
        return "cpu_only", "CPU_ONLY"
    vram_gib = vram_total_mib / 1024.0
    if vram_gib >= 22.0:
        return "profile_24gb", "PASS"
    if vram_gib >= 18.5:
        return "profile_20gb", "PASS"
    if vram_gib >= 14.0:
        return "profile_16gb", "WARN_FALLBACK"
    return "under_spec_vram", "ABORT_UNDER_SPEC"


def run_disk_io_sanity(sample_dir: str | Path | None = None, num_files: int = 64) -> dict[str, Any]:
    """Measure sequential/random file read throughput to detect slow network storage on Web Lab."""
    if sample_dir and Path(sample_dir).exists():
        image_files = [
            p for p in Path(sample_dir).rglob("*")
            if p.suffix.lower() in {".jpg", ".jpeg", ".png"}
        ][:num_files]
    else:
        image_files = []

    if image_files:
        t0 = time.perf_counter()
        total_bytes = 0
        for p in image_files:
            data = p.read_bytes()
            total_bytes += len(data)
        elapsed = max(time.perf_counter() - t0, 1e-6)
        return {
            "mode": "dataset_files",
            "files_read": len(image_files),
            "total_mb": round(total_bytes / (1024 * 1024), 2),
            "read_mb_per_sec": round((total_bytes / (1024 * 1024)) / elapsed, 2),
            "files_per_sec": round(len(image_files) / elapsed, 2),
        }

    # Fallback scratch test when dataset is not yet downloaded
    with tempfile.TemporaryDirectory() as tmp:
        payload = np.random.randint(0, 255, size=(512 * 1024,), dtype=np.uint8).tobytes()
        paths = []
        for idx in range(min(num_files, 32)):
            fp = Path(tmp) / f"io_probe_{idx}.bin"
            fp.write_bytes(payload)
            paths.append(fp)
        t0 = time.perf_counter()
        total_bytes = sum(len(fp.read_bytes()) for fp in paths)
        elapsed = max(time.perf_counter() - t0, 1e-6)
    return {
        "mode": "scratch_probe",
        "files_read": len(paths),
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "read_mb_per_sec": round((total_bytes / (1024 * 1024)) / elapsed, 2),
        "files_per_sec": round(len(paths) / elapsed, 2),
    }


def verify_hardware_environment(
    output_json: str | Path | None = None,
    dataset_dir: str | Path | None = None,
) -> HardwareProfile:
    """Execute Pre-Flight Gate #0 and persist verified environment profile JSON."""
    smi = query_nvidia_smi()
    cuda_available = bool(torch.cuda.is_available())
    bf16_ok, sdpa_ok = run_cuda_bf16_sdpa_sanity()

    vram_total = smi["vram_total_mib"]
    gpu_name = smi["gpu_name"]
    if cuda_available and vram_total == 0:
        props = torch.cuda.get_device_properties(0)
        gpu_name = props.name
        vram_total = int(props.total_memory // (1024 * 1024))

    profile_name, gate_status = select_hardware_profile_name(vram_total, cuda_available)
    io_summary = run_disk_io_sanity(dataset_dir)

    profile = HardwareProfile(
        verified_at_utc=utc_now_iso(),
        hostname=socket.gethostname(),
        platform_str=platform.platform(),
        python_version=platform.python_version(),
        torch_version=str(torch.__version__),
        torch_cuda_version=str(torch.version.cuda) if torch.version.cuda else None,
        cuda_available=cuda_available,
        gpu_name=gpu_name,
        vram_total_mib=vram_total,
        vram_free_mib=smi["vram_free_mib"],
        driver_version=smi["driver_version"],
        compute_capability=smi["compute_capability"],
        power_limit_w=smi["power_limit_w"],
        bf16_supported=bf16_ok,
        sdpa_sanity_passed=sdpa_ok,
        cpu_model=platform.processor() or platform.machine(),
        cpu_physical_cores=psutil.cpu_count(logical=False) or 1,
        cpu_logical_cores=psutil.cpu_count(logical=True) or 1,
        ram_total_gib=round(psutil.virtual_memory().total / (1024**3), 2),
        selected_profile=profile_name,
        gate_status=gate_status,
        disk_io_summary=io_summary,
    )
    if output_json:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    return profile


class ResourceMonitor:
    """Background 200ms telemetry sampler using pynvml (if available) + psutil."""

    def __init__(self, interval_s: float = 0.2, gpu_index: int = 0) -> None:
        self.interval_s = interval_s
        self.gpu_index = gpu_index
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc = psutil.Process()
        self.cpu_pcts: list[float] = []
        self.ram_gibs: list[float] = []
        self.gpu_utils: list[float] = []
        self.vram_mibs: list[float] = []
        self.power_ws: list[float] = []
        self.temp_cs: list[float] = []
        self._nvml = None
        self._handle = None

    def _init_nvml(self) -> None:
        if not torch.cuda.is_available():
            return
        try:
            import pynvml  # type: ignore

            pynvml.nvmlInit()
            self._nvml = pynvml
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(self.gpu_index)
        except Exception:
            self._nvml = None
            self._handle = None

    def _sample_loop(self) -> None:
        self._proc.cpu_percent(interval=None)
        while not self._stop.is_set():
            self.cpu_pcts.append(psutil.cpu_percent(interval=None))
            self.ram_gibs.append(self._proc.memory_info().rss / (1024**3))
            if self._nvml is not None and self._handle is not None:
                try:
                    util = self._nvml.nvmlDeviceGetUtilizationRates(self._handle)
                    mem = self._nvml.nvmlDeviceGetMemoryInfo(self._handle)
                    self.gpu_utils.append(float(util.gpu))
                    self.vram_mibs.append(float(mem.used) / (1024**2))
                    try:
                        pw = self._nvml.nvmlDeviceGetPowerUsage(self._handle) / 1000.0
                        self.power_ws.append(float(pw))
                    except Exception:
                        pass
                    try:
                        temp = self._nvml.nvmlDeviceGetTemperature(
                            self._handle, self._nvml.NVML_TEMPERATURE_GPU
                        )
                        self.temp_cs.append(float(temp))
                    except Exception:
                        pass
                except Exception:
                    pass
            elif torch.cuda.is_available():
                self.vram_mibs.append(torch.cuda.memory_allocated(self.gpu_index) / (1024**2))
            self._stop.wait(self.interval_s)

    def __enter__(self) -> "ResourceMonitor":
        self._init_nvml()
        self._stop.clear()
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._nvml is not None:
            try:
                self._nvml.nvmlShutdown()
            except Exception:
                pass

    def summary(self) -> dict[str, float]:
        peak_torch_vram = (
            torch.cuda.max_memory_allocated(self.gpu_index) / (1024**2)
            if torch.cuda.is_available()
            else 0.0
        )
        peak_nvml_vram = max(self.vram_mibs) if self.vram_mibs else 0.0
        return {
            "avg_cpu_pct": round(float(np.mean(self.cpu_pcts)), 2) if self.cpu_pcts else 0.0,
            "peak_ram_gib": round(float(max(self.ram_gibs)), 3) if self.ram_gibs else 0.0,
            "avg_gpu_util_pct": round(float(np.mean(self.gpu_utils)), 2) if self.gpu_utils else 0.0,
            "peak_vram_mib": round(max(peak_torch_vram, peak_nvml_vram), 1),
            "peak_torch_vram_mib": round(peak_torch_vram, 1),
            "avg_power_w": round(float(np.mean(self.power_ws)), 1) if self.power_ws else 0.0,
            "max_temp_c": round(float(max(self.temp_cs)), 1) if self.temp_cs else 0.0,
        }
