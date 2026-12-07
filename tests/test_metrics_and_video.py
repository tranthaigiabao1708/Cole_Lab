"""Tests for 3-level metrics (AUPRO/FNR/FPR/mAP/ECE), RLE masks, and Controlled Conveyor Video geometry."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import torch
from torch.utils.data import DataLoader

from industrial_aoi.data.audit import audit_and_build_visa_split
from industrial_aoi.data.datasets import VisAOpenSetDataset
from industrial_aoi.evaluation.error_analysis import (
    build_e1_size_sliced_metrics,
    build_e2_known_vs_zeroday_metrics,
)
from industrial_aoi.evaluation.metrics import (
    compute_aupro,
    compute_image_level_metrics,
    compute_multiclass_and_calibration_metrics,
    compute_object_map_from_masks,
    compute_pixel_level_metrics,
)
from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.training.engine import train_dinomaly
from industrial_aoi.video.conveyor_generator import generate_controlled_conveyor_video
from industrial_aoi.video.inference_engine import AOIVideoInferenceEngine
from industrial_aoi.video.rle import decode_rle, encode_rle
from tests.test_schemas_and_audit import create_synthetic_visa_fixture


def test_rle_exact_roundtrip():
    m = np.zeros((64, 96), dtype=np.uint8)
    m[10:22, 15:35] = 1
    m[50:55, 70:88] = 1
    rle = encode_rle(m)
    decoded = decode_rle(rle)
    assert np.array_equal(m, decoded)


def test_three_level_metrics_exactness():
    # Image-level cost & escape rate
    yt = [0, 0, 0, 0, 1, 1, 1, 1]
    ys = [0.1, 0.2, 0.3, 0.6, 0.4, 0.8, 0.9, 0.95]
    img_m = compute_image_level_metrics(yt, ys, threshold=0.5, fn_cost=20.0, fp_cost=1.0)
    assert img_m["tp"] == 3 and img_m["fn"] == 1 and img_m["fp"] == 1 and img_m["tn"] == 3
    assert img_m["fnr_escape_rate"] == 0.25
    assert img_m["asymmetric_cost"] == 21.0

    # Pixel-level AUPRO: 1 tiny 3x3 defect + 1 large 20x20 defect
    gt = np.zeros((2, 64, 64), dtype=np.uint8)
    gt[0, 10:13, 10:13] = 1
    gt[1, 20:40, 20:40] = 1

    perfect_map = gt.astype(np.float32) * 0.9 + 0.05
    aupro_perfect = compute_aupro(gt, perfect_map, max_fpr=0.30)
    assert aupro_perfect > 0.95

    miss_small_map = np.full((2, 64, 64), 0.05, dtype=np.float32)
    miss_small_map[1, 20:40, 20:40] = 0.95
    # AUPRO weights small region equally to large region -> score must be ~0.5, NOT >0.95!
    aupro_miss_small = compute_aupro(gt, miss_small_map, max_fpr=0.30)
    assert 0.40 <= aupro_miss_small <= 0.60

    px_m = compute_pixel_level_metrics(gt, perfect_map, pixel_threshold=0.5)
    assert px_m["pixel_dice_f1"] == 1.0 and px_m["pixel_miou"] == 1.0

    obj_m = compute_object_map_from_masks(gt, perfect_map, pixel_threshold=0.5)
    assert obj_m["map50"] == 1.0 and obj_m["map50_95"] == 1.0

    mc = compute_multiclass_and_calibration_metrics(
        ["scratch", "missing", "UNKNOWN_DEFECT", "scratch"],
        ["scratch", "missing", "UNKNOWN_DEFECT", "bent"],
        [0.9, 0.95, 0.4, 0.7],
    )
    assert 0.0 <= mc["macro_f1"] <= 1.0
    assert 0.0 <= mc["ece"] <= 1.0


def test_e1_and_e2_proof_table_builders():
    meta = [
        {"label": 0, "size_bucket": "NONE", "is_zero_day": False},
        {"label": 0, "size_bucket": "NONE", "is_zero_day": False},
        {"label": 1, "size_bucket": "MICRO", "is_zero_day": False},
        {"label": 1, "size_bucket": "LARGE", "is_zero_day": True},
    ]
    scores = np.array([0.1, 0.2, 0.3, 0.9])
    gt = np.zeros((4, 32, 32), dtype=np.uint8)
    gt[2, 5:7, 5:7] = 1
    gt[3, 8:20, 8:20] = 1
    am = gt.astype(np.float32) * 0.9

    e1 = build_e1_size_sliced_metrics(meta, scores, gt, am, threshold=0.5)
    assert e1["by_size_bucket"]["MICRO"]["fn_count"] == 1
    assert e1["by_size_bucket"]["LARGE"]["fn_count"] == 0

    e2 = build_e2_known_vs_zeroday_metrics(
        meta, scores, gt, am, threshold=0.5, predicted_defect_types=["OK", "OK", "OK", "UNKNOWN_DEFECT"]
    )
    assert e2["zeroday_unseen_classes"]["recall"] == 1.0
    assert e2["zeroday_unknown_defect_recall"] == 1.0


def test_controlled_conveyor_video_exact_mask_alignment_and_inference(tmp_path: Path):
    visa_root = create_synthetic_visa_fixture(tmp_path / "VisA", img_size=128)
    manifest, _ = audit_and_build_visa_split(
        visa_root=visa_root,
        output_manifest_path=tmp_path / "manifest.json",
        categories=("pcb1", "pcb4"),
        val_ok_per_board=3,
        locked_test_ok_per_board=3,
    )

    vid_path = tmp_path / "conveyor.mp4"
    gt_path = tmp_path / "gt_timeline.json"
    timeline = generate_controlled_conveyor_video(
        visa_root=visa_root,
        manifest=manifest,
        output_video_path=vid_path,
        output_gt_json_path=gt_path,
        resolution=(640, 360),
        fps=15,
        frames_per_product=12,
        dwell_start_offset=4,
        trigger_offset=6,
        dwell_end_offset=8,
        station_roi_size=(320, 240),
        composition={"clean_ok": 2, "hard_ok": 1, "macro_known_ng": 1, "micro_known_ng": 1, "zero_day_ng": 1},
        max_rotation_deg=0.0,
        max_brightness_delta=0.0,
        max_vibration_px=0.0,
    )
    assert vid_path.exists() and gt_path.exists()
    assert len(timeline.products) == 6
    assert timeline.total_frames == 72

    # Verify exact pixel alignment between red synthetic defect in video frame and GT mask RLE!
    cap = cv2.VideoCapture(str(vid_path))
    ng_prods = [p for p in timeline.products if p.gt_result == "FAIL"]
    assert len(ng_prods) == 3
    for prod in ng_prods:
        assert len(prod.gt_defects) >= 1
        cap.set(cv2.CAP_PROP_POS_FRAMES, prod.trigger_frame)
        ok, bgr = cap.read()
        assert ok
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        gt_m = decode_rle(prod.gt_defects[0].mask_rle_at_trigger)
        assert gt_m.shape == (360, 640) and gt_m.sum() > 0
        # Inside GT mask pixels, red channel must dominate (synthetic defects were painted RGB=(230,40,40))
        red_mean = float(rgb[gt_m > 0, 0].mean())
        green_mean = float(rgb[gt_m > 0, 1].mean())
        assert red_mean > green_mean + 60.0
    cap.release()

    # Run real 2-stage video inference + export
    ds_tr = VisAOpenSetDataset(visa_root, manifest, ("train_ok",), resize_size=128, crop_size=112)
    ds_va = VisAOpenSetDataset(visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=128, crop_size=112)
    ckpt_dir = tmp_path / "ckpts/dinomaly_vid"
    train_dinomaly(
        DinomalyModel(pretrained=False, decoder_depth=2),
        DataLoader(ds_tr, batch_size=2, shuffle=True, drop_last=True),
        DataLoader(ds_va, batch_size=2, shuffle=False),
        ckpt_dir, "dinomaly_vid", (112, 112), manifest.dataset_source, torch.device("cpu"),
        total_iters=2, eval_every_iters=2, warmup_iters=1, precision="fp32",
        model_kwargs={"pretrained": False, "decoder_depth": 2},
    )

    engine = AOIVideoInferenceEngine(ckpt_dir, device="cpu", verify_sha256=True)
    export_dir = tmp_path / "exports"
    results = engine.run_on_video(vid_path, timeline=timeline, export_dir=export_dir)
    assert len(results) == 72
    assert (export_dir / "annotated_inspection.mp4").exists()
    assert (export_dir / "inspection_report.csv").exists()
    assert (export_dir / "inspection_log.json").exists()
