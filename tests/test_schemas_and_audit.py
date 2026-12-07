"""Tests for JSON schemas, Web Lab hardware profile selection, and 3-tier anti-leakage dataset audit."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

from industrial_aoi.data.audit import audit_and_build_visa_split, load_manifest, verify_zero_leakage
from industrial_aoi.utils.hardware import select_hardware_profile_name, verify_hardware_environment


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
            # Draw distinct unique traces per image so they are not flagged as duplicates
            x0 = 10 + (i * 7) % (img_size - 30)
            arr[x0 : x0 + 8, 10 : img_size - 10] = (180, 170, 90)
            fname = f"ok_{i:03d}.png"
            Image.fromarray(arr).save(ok_dir / fname)
            rows.append({"image": f"Data/Images/Normal/{fname}", "label": "normal", "mask": ""})

        # Add 1 intentional exact duplicate of ok_000 to verify anti-leakage grouping keeps them together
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


def test_hardware_profile_selection_rules():
    assert select_hardware_profile_name(24576, True) == ("profile_24gb", "PASS")
    assert select_hardware_profile_name(20480, True) == ("profile_20gb", "PASS")
    assert select_hardware_profile_name(16311, True) == ("profile_16gb", "WARN_FALLBACK")
    assert select_hardware_profile_name(8192, True) == ("under_spec_vram", "ABORT_UNDER_SPEC")
    assert select_hardware_profile_name(0, False) == ("cpu_only", "CPU_ONLY")


def test_verify_hardware_environment_writes_valid_json(tmp_path: Path):
    out_json = tmp_path / "hw.json"
    prof = verify_hardware_environment(output_json=out_json)
    assert out_json.exists()
    assert prof.cpu_physical_cores >= 1
    assert prof.ram_total_gib > 0


def test_anti_leakage_audit_and_unified_e1_e2_split(tmp_path: Path):
    visa_root = create_synthetic_visa_fixture(tmp_path / "VisA")
    manifest_path = tmp_path / "manifest.json"
    report_path = tmp_path / "audit.json"

    manifest, report = audit_and_build_visa_split(
        visa_root=visa_root,
        output_manifest_path=manifest_path,
        output_audit_report_path=report_path,
        categories=("pcb1", "pcb4"),
        val_ok_per_board=3,
        locked_test_ok_per_board=3,
        seed=42,
        use_dinov2_embeddings=False,
    )

    assert manifest.leakage_check_passed is True
    assert len(manifest.manifest_sha256) == 64
    assert report["dedup_stats"]["exact_sha256_duplicate_pairs"] >= 2
    assert report["leakage_verification"]["passed"] is True
    assert report["leakage_verification"]["zeroday_in_train"] == 0
    assert report["leakage_verification"]["zeroday_in_val"] == 0

    # Verify exact duplicate pair stays in the exact same split
    reloaded = load_manifest(manifest_path)
    passed, details = verify_zero_leakage(reloaded.samples)
    assert passed is True, details

    ok0 = next(s for s in reloaded.samples if s.sample_id == "pcb1_ok_ok_000")
    ok_dup = next(s for s in reloaded.samples if s.sample_id == "pcb1_ok_ok_dup_exact")
    assert ok0.leakage_group_id == ok_dup.leakage_group_id
    assert ok0.split == ok_dup.split

    # Verify Zero-Day samples (melt, burnt) exist strictly in locked_test_zeroday_ng
    zd_samples = [s for s in reloaded.samples if s.is_zero_day_class]
    assert len(zd_samples) == 8
    assert all(s.split == "locked_test_zeroday_ng" for s in zd_samples)
