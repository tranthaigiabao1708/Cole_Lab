"""Tests for all 5 PyTorch models, training loops, SHA-256 tamper detection, and calibration."""

from __future__ import annotations

from pathlib import Path

import pytest
import torch
from torch.utils.data import DataLoader

from industrial_aoi.benchmark.runner import benchmark_inference_latency, benchmark_training_step
from industrial_aoi.data.audit import audit_and_build_visa_split
from industrial_aoi.data.datasets import Stage2ROIDataset, VisAClosedSetDataset, VisAOpenSetDataset
from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.models.efficientad import EfficientADModel
from industrial_aoi.models.factory import load_checkpoint_bundle
from industrial_aoi.models.patchcore import PatchCoreModel
from industrial_aoi.models.stage2_classifier import Stage2ROIClassifier
from industrial_aoi.models.unetpp import UNetPlusPlusModel
from industrial_aoi.training.calibration import calibrate_stage2_temperature_and_reject
from industrial_aoi.training.engine import (
    train_dinomaly,
    train_patchcore,
    train_stage2_classifier,
    train_unetpp_closedset,
)
from tests.test_schemas_and_audit import create_synthetic_visa_fixture


def test_dinomaly_patch14_resolution_ladder_shapes_and_loss():
    model = DinomalyModel(pretrained=False, decoder_depth=2)
    for res in (224, 392):
        x = torch.randn(2, 3, res, res)
        loss = model.compute_loss(x, hard_mining_p=0.5)
        assert torch.isfinite(loss)
        loss.backward()
        out = model(x)
        assert out["anomaly_map"].shape == (2, 1, res, res)
        assert out["image_score"].shape == (2,)


def test_efficientad_and_unetpp_forward_and_loss():
    eff = EfficientADModel(out_channels=64)
    x = torch.randn(2, 3, 128, 128)
    loss_eff = eff.compute_loss(x)
    assert torch.isfinite(loss_eff)
    out_eff = eff(x)
    assert out_eff["anomaly_map"].shape == (2, 1, 128, 128)

    unet = UNetPlusPlusModel(pretrained=False)
    m = torch.zeros(2, 1, 128, 128)
    m[:, :, 30:50, 30:50] = 1.0
    loss_u = unet.compute_loss(x, m)
    assert torch.isfinite(loss_u)
    loss_u.backward()
    out_u = unet(x)
    assert out_u["anomaly_map"].shape == (2, 1, 128, 128)
    assert out_u["image_score"].shape == (2,)


def test_stage2_open_set_unknown_defect_rejection():
    clf = Stage2ROIClassifier(num_classes=3, class_names=["scratch", "bent", "missing"], pretrained=False)
    # Set reject threshold very high -> forces UNKNOWN_DEFECT fallback cleanly
    clf.unknown_reject_tau.fill_(0.99)
    x = torch.randn(2, 6, 128, 128)
    preds = clf.predict_with_open_set_reject(x)
    assert len(preds) == 2
    assert all(p["defect_type"] == "UNKNOWN_DEFECT" and p["is_unknown"] is True for p in preds)

    # Temperature scaling sanity
    logits = torch.tensor([[3.0, 0.1, -1.0], [0.2, 2.5, -0.5], [-1.0, 0.0, 3.2], [2.8, 0.2, -0.8]])
    targets = torch.tensor([0, 1, 2, 0])
    temp, tau_unk = calibrate_stage2_temperature_and_reject(logits, targets)
    assert 0.05 <= temp <= 10.0
    assert 0.35 <= tau_unk <= 0.90


def test_end_to_end_mini_training_and_sha256_verification(tmp_path: Path):
    visa_root = create_synthetic_visa_fixture(tmp_path / "VisA", img_size=128)
    manifest, _ = audit_and_build_visa_split(
        visa_root=visa_root,
        output_manifest_path=tmp_path / "manifest.json",
        categories=("pcb1", "pcb4"),
        val_ok_per_board=3,
        locked_test_ok_per_board=3,
    )
    device = torch.device("cpu")

    # 1. PatchCore fit + save + SHA-256 load + tamper check
    ds_tr = VisAOpenSetDataset(visa_root, manifest, ("train_ok",), resize_size=128, crop_size=128)
    ds_va = VisAOpenSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=128, crop_size=128)
    dl_tr = DataLoader(ds_tr, batch_size=4, shuffle=False)
    dl_va = DataLoader(ds_va, batch_size=4, shuffle=False)

    pc_dir = tmp_path / "ckpts/patchcore_test"
    pc_meta = train_patchcore(
        PatchCoreModel(pretrained=False, coreset_ratio=0.25, k_neighbors=3),
        dl_tr, dl_va, pc_dir, "patchcore_test", (128, 128), manifest.dataset_source, device,
        model_kwargs={"pretrained": False, "coreset_ratio": 0.25, "k_neighbors": 3},
    )
    loaded_pc, loaded_meta = load_checkpoint_bundle(pc_dir, device="cpu", verify_sha256=True)
    assert loaded_meta.checkpoint_sha256 == pc_meta.checkpoint_sha256
    assert loaded_pc(torch.randn(1, 3, 128, 128))["anomaly_map"].shape == (1, 1, 128, 128)

    # Tamper detection test
    with open(pc_dir / loaded_meta.checkpoint_file, "ab") as f:
        f.write(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_checkpoint_bundle(pc_dir, device="cpu", verify_sha256=True)

    # 2. Dinomaly mini train (2 steps at 112px = 8x14)
    ds_tr_d = VisAOpenSetDataset(visa_root, manifest, ("train_ok",), resize_size=128, crop_size=112, augment=True)
    ds_va_d = VisAOpenSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=128, crop_size=112)
    dl_tr_d = DataLoader(ds_tr_d, batch_size=2, shuffle=True, drop_last=True)
    dl_va_d = DataLoader(ds_va_d, batch_size=2, shuffle=False)
    d_meta = train_dinomaly(
        DinomalyModel(pretrained=False, decoder_depth=2),
        dl_tr_d, dl_va_d, tmp_path / "ckpts/dinomaly_mini", "dinomaly_mini", (112, 112),
        manifest.dataset_source, device, total_iters=2, eval_every_iters=2, warmup_iters=1,
        precision="fp32", model_kwargs={"pretrained": False, "decoder_depth": 2},
    )
    assert (tmp_path / "ckpts/dinomaly_mini/checkpoint_meta.json").exists()
    assert d_meta.calibration.calibrated_on_split == "validation_only"

    # 3. Closed-Set U-Net++ mini train (1 epoch)
    ds_cs_tr = VisAClosedSetDataset(visa_root, manifest, ("train_ok", "train_known_ng"), image_size=128, augment=True)
    ds_cs_va = VisAClosedSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), image_size=128, augment=False)
    dl_cs_tr = DataLoader(ds_cs_tr, batch_size=2, sampler=ds_cs_tr.build_balanced_sampler())
    dl_cs_va = DataLoader(ds_cs_va, batch_size=2, shuffle=False)
    u_meta = train_unetpp_closedset(
        UNetPlusPlusModel(pretrained=False),
        dl_cs_tr, dl_cs_va, tmp_path / "ckpts/unetpp_mini", "unetpp_mini", (128, 128),
        manifest.dataset_source, device, epochs=1, precision="fp32", model_kwargs={"pretrained": False},
    )
    assert u_meta.paradigm == "closed_set_supervised_segmentation"

    # 4. Stage-2 ROI Classifier mini train (1 epoch)
    ds_s2_tr = Stage2ROIDataset(visa_root, manifest, ("train_known_ng",), roi_size=112, augment=True)
    ds_s2_va = Stage2ROIDataset(visa_root, manifest, ("val_known_ng",), class_to_idx=ds_s2_tr.class_to_idx, roi_size=112)
    cnames = [ds_s2_tr.idx_to_class[i] for i in range(len(ds_s2_tr.class_to_idx))]
    s2_meta = train_stage2_classifier(
        Stage2ROIClassifier(num_classes=len(cnames), class_names=cnames, pretrained=False),
        DataLoader(ds_s2_tr, batch_size=2, shuffle=True),
        DataLoader(ds_s2_va, batch_size=2, shuffle=False),
        tmp_path / "ckpts/stage2_mini", "stage2_mini", manifest.dataset_source, device,
        epochs=1, precision="fp32", model_kwargs={"pretrained": False},
    )
    assert s2_meta.paradigm == "calibrated_roi_defect_classifier"


def test_fair_benchmark_runner_cpu_smoke():
    tr = benchmark_training_step(
        "dinomaly_dinov2_vitb14_unified", resolution=112, batch_size=2,
        device=torch.device("cpu"), precision="fp32", warmup_steps=1, measured_steps=2,
        model_kwargs={"pretrained": False, "decoder_depth": 2},
    )
    assert tr["images_per_sec"] > 0
    assert tr["avg_compute_ms"] > 0

    inf = benchmark_inference_latency(
        "dinomaly_dinov2_vitb14_unified", resolution=112, device=torch.device("cpu"),
        precision="fp32", batch_sizes=(1,), warmup_iters=1, measured_iters=2,
        model_kwargs={"pretrained": False, "decoder_depth": 2},
    )
    assert len(inf) == 1 and inf[0]["fps"] > 0
