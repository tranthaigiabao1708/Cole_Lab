"""Tests for Jupyter Notebook validity (NB00-NB05), FastAPI AOI Viewer API, and Industrial UI QA Copy Lint."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import torch
from fastapi.testclient import TestClient
from torch.utils.data import DataLoader

from industrial_aoi.data.audit import audit_and_build_visa_split
from industrial_aoi.data.datasets import VisAOpenSetDataset
from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.training.engine import train_dinomaly
from industrial_aoi.video.conveyor_generator import generate_controlled_conveyor_video
from tests.test_schemas_and_audit import create_synthetic_visa_fixture

REPO_ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_UI_PHRASES = [
    "ai is thinking",
    "ai magic",
    "smart ai",
    "powered by ai",
    "ai analyzing",
    "welcome to ai",
    "intelligence detected",
    "neural engine",
    "deep learning magic",
]


def test_all_six_weblab_notebooks_valid_json_and_python_syntax():
    nb_dir = REPO_ROOT / "notebooks"
    expected = [
        "NB00_env_hardware_gate.ipynb",
        "NB01_data_audit_and_split.ipynb",
        "NB02_train_openset_resolution_ladder.ipynb",
        "NB03_train_closedset_comparator.ipynb",
        "NB04_benchmark_3tier_gpu_vs_cpu.ipynb",
        "NB05_locked_test_eval_and_video_gen.ipynb",
    ]
    for name in expected:
        p = nb_dir / name
        assert p.exists(), f"Missing notebook: {name}"
        nb = json.loads(p.read_text(encoding="utf-8"))
        assert nb["nbformat"] == 4
        assert len(nb["cells"]) >= 2
        for idx, cell in enumerate(nb["cells"]):
            if cell["cell_type"] == "code":
                # Zero pre-fabricated outputs
                assert cell.get("outputs", []) == [], f"Notebook {name} cell {idx} should not contain pre-baked outputs"
                src = "".join(cell["source"])
                ast.parse(src, filename=f"{name}:cell_{idx}")


def test_frontend_industrial_ui_forbidden_copy_qa_gate():
    fe_root = REPO_ROOT / "app/frontend"
    files = list((fe_root / "src").rglob("*.ts")) + list((fe_root / "src").rglob("*.tsx")) + list((fe_root / "src").rglob("*.css")) + [fe_root / "index.html"]
    assert len(files) >= 8
    for f in files:
        content = f.read_text(encoding="utf-8").lower()
        for phrase in FORBIDDEN_UI_PHRASES:
            assert phrase not in content, f"Forbidden decorative phrase '{phrase}' found in {f}"


def test_fastapi_aoi_viewer_endpoints_end_to_end(tmp_path: Path, monkeypatch):
    # Prepare isolated real artifacts directory
    art_root = tmp_path / "artifacts"
    visa_root = create_synthetic_visa_fixture(tmp_path / "VisA", img_size=128)
    manifest, _ = audit_and_build_visa_split(
        visa_root=visa_root,
        output_manifest_path=art_root / "manifests/visa_pcb_split_v1.json",
        categories=("pcb1", "pcb4"),
        val_ok_per_board=3,
        locked_test_ok_per_board=3,
    )
    ds_tr = VisAOpenSetDataset(visa_root, manifest, ("train_ok",), resize_size=128, crop_size=112)
    ds_va = VisAOpenSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=128, crop_size=112)

    for run_id in ("dinomaly_left", "dinomaly_right"):
        train_dinomaly(
            DinomalyModel(pretrained=False, decoder_depth=2),
            DataLoader(ds_tr, batch_size=2, shuffle=True, drop_last=True),
            DataLoader(ds_va, batch_size=2, shuffle=False),
            art_root / "checkpoints" / run_id,
            run_id,
            (112, 112),
            manifest.dataset_source,
            torch.device("cpu"),
            total_iters=2,
            eval_every_iters=2,
            warmup_iters=1,
            precision="fp32",
            model_kwargs={"pretrained": False, "decoder_depth": 2},
        )

    timeline = generate_controlled_conveyor_video(
        visa_root=visa_root,
        manifest=manifest,
        output_video_path=art_root / "videos/controlled_conveyor_24units.mp4",
        output_gt_json_path=art_root / "videos/ground_truth_timeline.json",
        video_id="controlled_conveyor_24units",
        resolution=(640, 360),
        fps=15,
        frames_per_product=12,
        dwell_start_offset=4,
        trigger_offset=6,
        dwell_end_offset=8,
        station_roi_size=(320, 240),
        composition={"clean_ok": 2, "hard_ok": 1, "macro_known_ng": 1, "micro_known_ng": 1, "zero_day_ng": 1},
    )

    monkeypatch.setenv("AOI_ARTIFACTS_DIR", str(art_root))
    from app.backend.main import app, registry

    registry.engines.clear()
    registry.timelines.clear()
    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "READY"

    r_ckpts = client.get("/api/checkpoints")
    assert r_ckpts.status_code == 200
    assert len(r_ckpts.json()) == 2

    r_vids = client.get("/api/videos")
    assert r_vids.status_code == 200
    vids = r_vids.json()
    assert len(vids) == 1 and vids[0]["has_ground_truth"] is True

    trigger_f = timeline.products[0].trigger_frame
    r_frame = client.get(f"/api/video/controlled_conveyor_24units/frame/{trigger_f}")
    assert r_frame.status_code == 200 and r_frame.headers["content-type"] == "image/jpeg"

    r_inf = client.post(
        "/api/infer/frame",
        json={
            "run_id": "dinomaly_left",
            "video_id": "controlled_conveyor_24units",
            "frame_index": trigger_f,
            "include_heatmap": True,
        },
    )
    assert r_inf.status_code == 200
    body = r_inf.json()
    assert body["result"]["inspection_result"] in {"PASS", "FAIL"}
    assert body["result"]["verification"]["gt_loaded"] is True
    assert body["heatmap_png_b64"] is not None

    r_cmp = client.post(
        "/api/infer/compare",
        json={
            "left_run_id": "dinomaly_left",
            "right_run_id": "dinomaly_right",
            "video_id": "controlled_conveyor_24units",
            "frame_index": trigger_f,
        },
    )
    assert r_cmp.status_code == 200
    assert "left" in r_cmp.json() and "right" in r_cmp.json()

    r_exp = client.post(
        "/api/export",
        json={"run_id": "dinomaly_left", "video_id": "controlled_conveyor_24units"},
    )
    assert r_exp.status_code == 200
    csv_url = r_exp.json()["files"]["csv"]
    assert client.get(csv_url).status_code == 200
