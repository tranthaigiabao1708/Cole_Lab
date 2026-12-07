"""Shared synthetic VisA PCBA fixture builder for offline unit & integration tests."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

import numpy as np
from PIL import Image


def create_synthetic_visa_fixture(root: Path, img_size: int = 128) -> Path:
    """Create a realistic mini VisA PCBA fixture (pcb1 + pcb4) with OK, Known NG, Zero-Day NG, and duplicates."""
    rng = np.random.default_rng(123)
    specs = {
        "pcb1": {"ok": 12, "known": [("scratch", 6, 3), ("bent", 6, 12)], "zeroday": [("melt", 4, 14)]},
        "pcb4": {"ok": 12, "known": [("scratch", 6, 3), ("missing", 6, 18)], "zeroday": [("burnt", 4, 16)]},
    }
    for board, cfg in specs.items():
        ok_dir = root / board / "Data" / "Images" / "Normal"
        ng_dir = root / board / "Data" / "Images" / "Anomaly"
        mk_dir = root / board / "Data" / "Masks" / "Anomaly"
        ok_dir.mkdir(parents=True, exist_ok=True)
        ng_dir.mkdir(parents=True, exist_ok=True)
        mk_dir.mkdir(parents=True, exist_ok=True)

        rows = []
        base_color = (25, 95, 45) if board == "pcb1" else (25, 55, 110)

        for i in range(cfg["ok"]):
            arr = np.full((img_size, img_size, 3), base_color, dtype=np.uint8)
            noise = rng.integers(0, 45, size=(img_size, img_size, 3), dtype=np.uint8)
            arr = np.clip(arr.astype(np.int32) + noise + (i * 2), 0, 255).astype(np.uint8)
            x0 = 10 + (i * 7) % (img_size - 30)
            arr[x0 : x0 + 8, 10 : img_size - 10] = (180, 170, 90)
            fname = f"ok_{i:03d}.png"
            Image.fromarray(arr).save(ok_dir / fname)
            rows.append({"image": f"Data/Images/Normal/{fname}", "label": "normal", "mask": ""})

        shutil.copyfile(ok_dir / "ok_000.png", ok_dir / "ok_dup_exact.png")
        rows.append({"image": "Data/Images/Normal/ok_dup_exact.png", "label": "normal", "mask": ""})

        ng_idx = 0
        for defect_name, count, box_side in cfg["known"] + cfg["zeroday"]:
            for j in range(count):
                arr = np.full((img_size, img_size, 3), base_color, dtype=np.uint8)
                noise = rng.integers(0, 40, size=(img_size, img_size, 3), dtype=np.uint8)
                arr = np.clip(arr.astype(np.int32) + noise, 0, 255).astype(np.uint8)
                mask = np.zeros((img_size, img_size), dtype=np.uint8)
                cx = 20 + ((ng_idx * 17 + j * 11) % (img_size - 40))
                cy = 20 + ((ng_idx * 13 + j * 9) % (img_size - 40))
                arr[cy : cy + box_side, cx : cx + box_side] = (230, 40, 40)
                mask[cy : cy + box_side, cx : cx + box_side] = 255
                fname = f"ng_{ng_idx:03d}_{defect_name}.png"
                mname = f"ng_{ng_idx:03d}_{defect_name}.png"
                Image.fromarray(arr).save(ng_dir / fname)
                Image.fromarray(mask).save(mk_dir / mname)
                rows.append({"image": f"Data/Images/Anomaly/{fname}", "label": defect_name, "mask": f"Data/Masks/Anomaly/{mname}"})
                ng_idx += 1

        with open(root / board / "image_anno.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["image", "label", "mask"])
            w.writeheader()
            w.writerows(rows)
    return root
