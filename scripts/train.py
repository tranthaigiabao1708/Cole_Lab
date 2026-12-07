"""Unified Training CLI for PatchCore, Dinomaly Resolution Ladder, EfficientAD-M, U-Net++, and Stage-2."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Cole Lab containers may default HF_HUB_OFFLINE=1 even with open internet; allow pretrained timm downloads
os.environ["HF_HUB_OFFLINE"] = "0"
os.environ["TRANSFORMERS_OFFLINE"] = "0"

import torch
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from industrial_aoi.data.audit import load_manifest
from industrial_aoi.data.datasets import Stage2ROIDataset, VisAClosedSetDataset, VisAOpenSetDataset
from industrial_aoi.models.dinomaly import DinomalyModel
from industrial_aoi.models.efficientad import EfficientADModel
from industrial_aoi.models.patchcore import PatchCoreModel
from industrial_aoi.models.stage2_classifier import Stage2ROIClassifier
from industrial_aoi.models.unetpp import UNetPlusPlusModel
from industrial_aoi.training.engine import (
    train_dinomaly,
    train_efficientad,
    train_patchcore,
    train_stage2_classifier,
    train_unetpp_closedset,
)
from industrial_aoi.utils.reproducibility import seed_worker, set_global_seed


def main() -> int:
    parser = argparse.ArgumentParser(description="Train Industrial AOI models directly on Web Lab GPU.")
    parser.add_argument("--arch", required=True, choices=["patchcore", "dinomaly", "efficientad", "unetpp", "stage2"])
    parser.add_argument("--visa-root", default="datasets/VisA")
    parser.add_argument("--manifest", default="artifacts/manifests/visa_pcb_split_v1.json")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--checkpoints-dir", default="artifacts/checkpoints")
    parser.add_argument("--resize", type=int, default=560)
    parser.add_argument("--crop", type=int, default=518)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--grad-accum", type=int, default=1)
    parser.add_argument("--iters", type=int, default=10000)
    parser.add_argument("--eval-every", type=int, default=1000)
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--precision", default="bf16", choices=["bf16", "fp16", "fp32"])
    parser.add_argument("--num-workers", type=int, default=4)
    parser.add_argument("--no-pretrained", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    set_global_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    manifest = load_manifest(args.manifest)
    run_dir = Path(args.checkpoints_dir) / args.run_id
    pin = device.type == "cuda"
    pretrained = not args.no_pretrained

    if args.arch == "patchcore":
        ds_tr = VisAOpenSetDataset(args.visa_root, manifest, ("train_ok",), resize_size=args.crop, crop_size=args.crop)
        ds_va = VisAOpenSetDataset(args.visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=args.crop, crop_size=args.crop)
        dl_tr = DataLoader(ds_tr, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        dl_va = DataLoader(ds_va, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        model = PatchCoreModel(pretrained=pretrained)
        meta = train_patchcore(
            model, dl_tr, dl_va, run_dir, args.run_id, (args.crop, args.crop), manifest.dataset_source, device,
            model_kwargs={"pretrained": pretrained}, seed=args.seed,
        )
    elif args.arch == "dinomaly":
        ds_tr = VisAOpenSetDataset(args.visa_root, manifest, ("train_ok",), resize_size=args.resize, crop_size=args.crop, augment=True)
        ds_va = VisAOpenSetDataset(args.visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=args.resize, crop_size=args.crop)
        dl_tr = DataLoader(ds_tr, batch_size=args.batch_size, shuffle=True, drop_last=True, num_workers=args.num_workers, pin_memory=pin, worker_init_fn=seed_worker)
        dl_va = DataLoader(ds_va, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        model = DinomalyModel(pretrained=pretrained)
        meta = train_dinomaly(
            model, dl_tr, dl_va, run_dir, args.run_id, (args.crop, args.crop), manifest.dataset_source, device,
            total_iters=args.iters, eval_every_iters=args.eval_every, grad_accum=args.grad_accum,
            precision=args.precision, model_kwargs={"pretrained": pretrained}, seed=args.seed,
        )
    elif args.arch == "efficientad":
        ds_tr = VisAOpenSetDataset(args.visa_root, manifest, ("train_ok",), resize_size=args.crop, crop_size=args.crop, augment=True)
        ds_va = VisAOpenSetDataset(args.visa_root, manifest, ("val_ok", "val_known_ng"), resize_size=args.crop, crop_size=args.crop)
        dl_tr = DataLoader(ds_tr, batch_size=args.batch_size, shuffle=True, drop_last=True, num_workers=args.num_workers, pin_memory=pin, worker_init_fn=seed_worker)
        dl_va = DataLoader(ds_va, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        model = EfficientADModel()
        meta = train_efficientad(
            model, dl_tr, dl_va, run_dir, args.run_id, (args.crop, args.crop), manifest.dataset_source, device,
            total_iters=args.iters, eval_every_iters=args.eval_every, precision=args.precision, seed=args.seed,
        )
    elif args.arch == "unetpp":
        ds_tr = VisAClosedSetDataset(args.visa_root, manifest, ("train_ok", "train_known_ng"), image_size=args.crop, augment=True)
        ds_va = VisAClosedSetDataset(args.visa_root, manifest, ("val_ok", "val_known_ng"), image_size=args.crop, augment=False)
        sampler = ds_tr.build_balanced_sampler(positive_fraction=0.5)
        dl_tr = DataLoader(ds_tr, batch_size=args.batch_size, sampler=sampler, num_workers=args.num_workers, pin_memory=pin, worker_init_fn=seed_worker)
        dl_va = DataLoader(ds_va, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        model = UNetPlusPlusModel(pretrained=pretrained)
        meta = train_unetpp_closedset(
            model, dl_tr, dl_va, run_dir, args.run_id, (args.crop, args.crop), manifest.dataset_source, device,
            epochs=args.epochs, grad_accum=args.grad_accum, precision=args.precision,
            model_kwargs={"pretrained": pretrained}, seed=args.seed,
        )
    else:  # stage2
        ds_tr = Stage2ROIDataset(args.visa_root, manifest, ("train_known_ng",), roi_size=224, augment=True)
        ds_va = Stage2ROIDataset(args.visa_root, manifest, ("val_known_ng",), class_to_idx=ds_tr.class_to_idx, roi_size=224)
        dl_tr = DataLoader(ds_tr, batch_size=args.batch_size, shuffle=True, num_workers=args.num_workers, pin_memory=pin, worker_init_fn=seed_worker)
        dl_va = DataLoader(ds_va, batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, pin_memory=pin)
        class_names = [ds_tr.idx_to_class[i] for i in range(len(ds_tr.class_to_idx))]
        model = Stage2ROIClassifier(num_classes=len(class_names), class_names=class_names, pretrained=pretrained)
        meta = train_stage2_classifier(
            model, dl_tr, dl_va, run_dir, args.run_id, manifest.dataset_source, device,
            epochs=args.epochs, precision=args.precision, model_kwargs={"pretrained": pretrained}, seed=args.seed,
        )

    print(json.dumps(meta.model_dump(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
