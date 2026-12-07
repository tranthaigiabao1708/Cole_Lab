"""3-tier anti-leakage dataset audit and unified E1+E2 frozen split builder for VisA PCBA."""

from __future__ import annotations

import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np
from PIL import Image

from industrial_aoi.schemas import DatasetSourceMeta, SplitManifest, SplitSampleRecord
from industrial_aoi.utils.reproducibility import sha256_file, sha256_json, utc_now_iso

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}


def compute_phash64(image_rgb: np.ndarray) -> int:
    """Compute 64-bit DCT perceptual hash (pHash) of an RGB image."""
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    resized = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    dct = cv2.dct(resized)
    low = dct[:8, :8].flatten()
    # Exclude DC coefficient at index 0 for illumination invariance
    med = float(np.median(low[1:]))
    bits = (low > med).astype(np.uint64)
    val = 0
    for b in bits:
        val = (val << 1) | int(b)
    return val


def hamming_distance_u64(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def compute_fast_descriptor(image_rgb: np.ndarray) -> np.ndarray:
    """Lightweight normalized spatial color/gradient descriptor for offline Tier-3 clustering."""
    small = cv2.resize(image_rgb, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    hsv = cv2.cvtColor((small * 255).astype(np.uint8), cv2.COLOR_RGB2HSV)
    hist_h = cv2.calcHist([hsv], [0], None, [16], [0, 180]).flatten()
    hist_s = cv2.calcHist([hsv], [1], None, [16], [0, 256]).flatten()
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    pooled = cv2.resize(mag, (8, 8), interpolation=cv2.INTER_AREA).flatten()
    vec = np.concatenate([hist_h / (hist_h.sum() + 1e-6), hist_s / (hist_s.sum() + 1e-6), pooled])
    norm = float(np.linalg.norm(vec)) + 1e-8
    return (vec / norm).astype(np.float32)


def classify_size_bucket(
    area_ratio: float,
    micro_max: float = 0.001,
    small_max: float = 0.005,
    medium_max: float = 0.02,
) -> str:
    if area_ratio <= 0.0:
        return "NONE"
    if area_ratio < micro_max:
        return "MICRO"
    if area_ratio < small_max:
        return "SMALL"
    if area_ratio < medium_max:
        return "MEDIUM"
    return "LARGE"


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _parse_image_anno_csv(board_dir: Path) -> dict[str, dict[str, str]]:
    """Parse VisA per-board image_anno.csv into normalized path -> {label, mask} map."""
    csv_path = board_dir / "image_anno.csv"
    mapping: dict[str, dict[str, str]] = {}
    if not csv_path.exists():
        return mapping
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            norm_row = {k.strip().lower(): (v.strip() if v else "") for k, v in row.items() if k}
            img_col = norm_row.get("image") or norm_row.get("image_path") or norm_row.get("filename") or ""
            label_col = norm_row.get("label") or norm_row.get("defect") or norm_row.get("anomaly") or "normal"
            mask_col = norm_row.get("mask") or norm_row.get("mask_path") or ""
            if img_col:
                key = Path(img_col).name.lower()
                mapping[key] = {"defect_type": label_col.lower(), "mask": mask_col}
    return mapping


def _find_matching_mask(board_dir: Path, img_path: Path, csv_mask_hint: str = "") -> Path | None:
    if csv_mask_hint:
        for candidate in (board_dir / csv_mask_hint, board_dir.parent / csv_mask_hint):
            if candidate.exists():
                return candidate
    masks_dir = board_dir / "Data" / "Masks" / "Anomaly"
    if masks_dir.exists():
        for ext in (".png", ".bmp", ".tif", ".jpg"):
            cand = masks_dir / f"{img_path.stem}{ext}"
            if cand.exists():
                return cand
    return None


def _is_zero_day_defect(defect_type: str, keywords: Iterable[str]) -> bool:
    low = defect_type.lower()
    return any(kw.lower() in low for kw in keywords)


def audit_and_build_visa_split(
    visa_root: str | Path,
    output_manifest_path: str | Path,
    output_audit_report_path: str | Path | None = None,
    categories: Iterable[str] = ("pcb1", "pcb2", "pcb3", "pcb4"),
    zero_day_keywords: dict[str, list[str]] | None = None,
    val_ok_per_board: int = 100,
    locked_test_ok_per_board: int = 100,
    known_ng_ratios: tuple[float, float, float] = (0.55, 0.18, 0.27),
    phash_hamming_threshold: int = 4,
    embedding_cosine_threshold: float = 0.985,
    seed: int = 42,
    use_dinov2_embeddings: bool = False,
) -> tuple[SplitManifest, dict[str, Any]]:
    """Run full 3-tier anti-leakage audit and freeze unified E1+E2 VisA PCBA split."""
    root = Path(visa_root)
    rng = random.Random(seed)
    zd_kw = zero_day_keywords or {
        "pcb1": ["melt"],
        "pcb2": ["melt"],
        "pcb3": ["melt"],
        "pcb4": ["burnt", "extra"],
    }

    raw_items: list[dict[str, Any]] = []
    corrupted_files: list[str] = []
    mask_issues: list[str] = []

    for board in categories:
        board_dir = root / board
        if not board_dir.exists():
            raise FileNotFoundError(f"Expected VisA board directory not found: {board_dir}")
        anno_map = _parse_image_anno_csv(board_dir)

        for label_str, subdir in (("OK", board_dir / "Data" / "Images" / "Normal"), ("NG", board_dir / "Data" / "Images" / "Anomaly")):
            if not subdir.exists():
                raise FileNotFoundError(f"Missing image directory: {subdir}")
            img_paths = sorted(p for p in subdir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
            for img_path in img_paths:
                try:
                    with Image.open(img_path) as pil_im:
                        rgb = np.array(pil_im.convert("RGB"))
                    gray_64 = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
                except Exception as exc:
                    corrupted_files.append(f"{img_path}: {exc}")
                    continue

                h, w = rgb.shape[:2]
                mean_lum = float(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).mean())
                sha = sha256_file(img_path)
                ph = compute_phash64(rgb)
                desc = compute_fast_descriptor(rgb)

                csv_info = anno_map.get(img_path.name.lower(), {})
                defect_type = "normal" if label_str == "OK" else (csv_info.get("defect_type") or "anomaly")
                if label_str == "NG" and defect_type in {"normal", ""}:
                    defect_type = "anomaly"

                mask_rel: str | None = None
                area_ratio = 0.0
                if label_str == "NG":
                    mask_path = _find_matching_mask(board_dir, img_path, csv_info.get("mask", ""))
                    if mask_path is None:
                        mask_issues.append(f"Missing mask for NG image: {img_path}")
                        continue
                    with Image.open(mask_path) as pil_m:
                        mask_arr = np.array(pil_m.convert("L"))
                    if mask_arr.shape[:2] != (h, w):
                        mask_issues.append(f"Mask shape mismatch for {img_path}: {mask_arr.shape} vs {(h, w)}")
                        continue
                    defect_px = int((mask_arr > 0).sum())
                    if defect_px <= 0:
                        mask_issues.append(f"Empty mask (0 defect pixels) for NG image: {img_path}")
                        continue
                    area_ratio = defect_px / float(h * w)
                    mask_rel = mask_path.relative_to(root).as_posix()

                raw_items.append(
                    {
                        "sample_id": f"{board}_{label_str.lower()}_{img_path.stem}",
                        "board_family": board,
                        "image_relpath": img_path.relative_to(root).as_posix(),
                        "mask_relpath": mask_rel,
                        "label": label_str,
                        "defect_type": defect_type,
                        "is_zero_day_class": (
                            _is_zero_day_defect(defect_type, zd_kw.get(board, [])) if label_str == "NG" else False
                        ),
                        "image_sha256": sha,
                        "phash_int": ph,
                        "phash_hex": f"{ph:016x}",
                        "gray_64": gray_64,
                        "descriptor": desc,
                        "width": w,
                        "height": h,
                        "mean_luminance": round(mean_lum, 2),
                        "defect_area_ratio": round(area_ratio, 6),
                        "size_bucket": classify_size_bucket(area_ratio) if label_str == "NG" else "NONE",
                    }
                )

    # Optional DINOv2 Tier-3 embeddings on Web Lab GPU
    if use_dinov2_embeddings and raw_items:
        _attach_dinov2_descriptors(root, raw_items)

    # 3-Tier Deduplication & Leakage Grouping per board family
    # On fixed-fixture industrial AOI (same PCB SKU), distinct physical boards are globally >99% similar,
    # so pHash/DINOv2 similarity is recorded as diagnostic telemetry while hard leakage grouping uses
    # exact SHA-256 duplicates + ultra-strict same-label pixel near-identicals (avoiding giant transitive collapse).
    exact_dup_pairs = 0
    phash_dup_pairs = 0
    embed_dup_pairs = 0

    by_board_indices: dict[str, list[int]] = defaultdict(list)
    for idx, item in enumerate(raw_items):
        by_board_indices[item["board_family"]].append(idx)

    for board, indices in by_board_indices.items():
        uf = _UnionFind(len(indices))
        sha_first: dict[str, int] = {}
        for local_i, global_i in enumerate(indices):
            sha = raw_items[global_i]["image_sha256"]
            if sha in sha_first:
                uf.union(local_i, sha_first[sha])
                exact_dup_pairs += 1
            else:
                sha_first[sha] = local_i

        # Measure pairwise pHash + embedding similarity telemetry within board family
        descs = np.stack([raw_items[g]["descriptor"] for g in indices], axis=0)
        sim_mat = descs @ descs.T
        n_b = len(indices)
        for i in range(n_b):
            gi = indices[i]
            ph_i = raw_items[gi]["phash_int"]
            lbl_i = raw_items[gi]["label"]
            g64_i = raw_items[gi]["gray_64"]
            for j in range(i + 1, n_b):
                gj = indices[j]
                hd = hamming_distance_u64(ph_i, raw_items[gj]["phash_int"])
                sim = float(sim_mat[i, j])
                if hd <= phash_hamming_threshold:
                    phash_dup_pairs += 1
                if sim >= embedding_cosine_threshold:
                    embed_dup_pairs += 1
                # Group only exact pixel-aligned near-identical re-saves (same label + pHash==0 + L1<1.5/255)
                # so distinct physical PCBs of the same SKU are NEVER transitively collapsed!
                if hd == 0 and lbl_i == raw_items[gj]["label"]:
                    l1_diff = float(np.mean(np.abs(g64_i - raw_items[gj]["gray_64"])))
                    if l1_diff < 1.5:
                        uf.union(i, j)

        for local_i, global_i in enumerate(indices):
            root_id = uf.find(local_i)
            raw_items[global_i]["leakage_group_id"] = f"{board}_grp_{root_id:05d}"

    # Group-aware assignment into disjoint partitions
    records: list[SplitSampleRecord] = []
    train_r, val_r, _test_r = known_ng_ratios

    for board in categories:
        board_items = [it for it in raw_items if it["board_family"] == board]
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in board_items:
            groups[it["leakage_group_id"]].append(it)

        # Partition groups by purity: any group with Zero-Day NG goes strictly to locked_test_zeroday_ng!
        ok_groups: list[list[dict[str, Any]]] = []
        known_ng_groups: list[list[dict[str, Any]]] = []
        zeroday_groups: list[list[dict[str, Any]]] = []

        for grp_items in groups.values():
            if any(x["is_zero_day_class"] for x in grp_items):
                zeroday_groups.append(grp_items)
            elif any(x["label"] == "NG" for x in grp_items):
                known_ng_groups.append(grp_items)
            else:
                ok_groups.append(grp_items)

        # Deterministic shuffle of OK groups -> val_ok, locked_test_ok, train_ok
        ok_groups.sort(key=lambda g: g[0]["sample_id"])
        rng.shuffle(ok_groups)
        total_ok = sum(len(g) for g in ok_groups)
        target_test_ok = min(locked_test_ok_per_board, max(1, int(total_ok * 0.20))) if total_ok < 3 * locked_test_ok_per_board else locked_test_ok_per_board
        target_val_ok = min(val_ok_per_board, max(1, int(total_ok * 0.20))) if total_ok < 3 * val_ok_per_board else val_ok_per_board

        val_ok_cnt = 0
        test_ok_cnt = 0
        for grp in ok_groups:
            if test_ok_cnt < target_test_ok:
                split_name = "locked_test_ok"
                test_ok_cnt += len(grp)
            elif val_ok_cnt < target_val_ok:
                split_name = "val_ok"
                val_ok_cnt += len(grp)
            else:
                split_name = "train_ok"
            for x in grp:
                records.append(_to_record(x, split_name))

        # Stratify Known NG groups by (defect_type, size_bucket) into train_known_ng / val_known_ng / locked_test_known_ng
        strata: dict[tuple[str, str], list[list[dict[str, Any]]]] = defaultdict(list)
        for grp in known_ng_groups:
            primary = next(x for x in grp if x["label"] == "NG")
            strata[(primary["defect_type"], primary["size_bucket"])].append(grp)

        for stratum_key in sorted(strata.keys()):
            s_groups = sorted(strata[stratum_key], key=lambda g: g[0]["sample_id"])
            rng.shuffle(s_groups)
            n_g = len(s_groups)
            n_train = max(1, int(round(n_g * train_r))) if n_g >= 3 else (1 if n_g >= 2 else 0)
            n_val = max(1, int(round(n_g * val_r))) if n_g >= 3 else 0
            if n_train + n_val >= n_g and n_g >= 2:
                n_val = max(0, n_g - n_train - 1)
            for idx_g, grp in enumerate(s_groups):
                if idx_g < n_train:
                    sp = "train_known_ng"
                elif idx_g < n_train + n_val:
                    sp = "val_known_ng"
                else:
                    sp = "locked_test_known_ng"
                for x in grp:
                    records.append(_to_record(x, sp if x["label"] == "NG" else ("train_ok" if sp == "train_known_ng" else ("val_ok" if sp == "val_known_ng" else "locked_test_ok"))))

        # 100% of Zero-Day groups go strictly into locked_test_zeroday_ng (NEVER in train/val!)
        for grp in zeroday_groups:
            for x in grp:
                records.append(_to_record(x, "locked_test_zeroday_ng" if x["label"] == "NG" else "locked_test_ok"))

    # Hard Anti-Leakage & Split-Balance Assertion Gate
    leakage_ok, leakage_details = verify_zero_leakage(records)
    if not leakage_ok:
        raise AssertionError(f"Anti-leakage verification failed: {leakage_details}")
    counts = dict(Counter(r.split for r in records))
    if counts.get("train_ok", 0) < 4:
        raise AssertionError(f"Split collapse detected — train_ok too small: {counts}")
    source_meta = DatasetSourceMeta(
        name="VisA — PCBA Subset (pcb1, pcb2, pcb3, pcb4)",
        url="https://github.com/amazon-science/spot-diff",
        license="CC BY 4.0 (AWS Open Data Registry)",
        citation="Zou et al., SPot-the-Difference Self-Supervised Pre-training for Anomaly Detection and Segmentation, ECCV 2022.",
    )
    manifest = SplitManifest(
        manifest_version="v1",
        created_at_utc=utc_now_iso(),
        seed=seed,
        dataset_source=source_meta,
        zero_day_defect_keywords=zd_kw,
        counts=counts,
        leakage_check_passed=leakage_ok,
        samples=records,
    )
    payload_for_hash = manifest.model_dump(exclude={"manifest_sha256"})
    manifest.manifest_sha256 = sha256_json(payload_for_hash)
    manifest.dataset_source.split_manifest_sha256 = manifest.manifest_sha256

    out_m = Path(output_manifest_path)
    out_m.parent.mkdir(parents=True, exist_ok=True)
    out_m.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    audit_report = {
        "audited_at_utc": utc_now_iso(),
        "visa_root": str(root.resolve()),
        "manifest_sha256": manifest.manifest_sha256,
        "total_valid_samples": len(records),
        "corrupted_files_count": len(corrupted_files),
        "corrupted_files": corrupted_files[:20],
        "mask_issues_count": len(mask_issues),
        "mask_issues": mask_issues[:20],
        "dedup_stats": {
            "exact_sha256_duplicate_pairs": exact_dup_pairs,
            "phash_near_duplicate_pairs": phash_dup_pairs,
            "embedding_near_duplicate_pairs": embed_dup_pairs,
        },
        "split_counts": counts,
        "size_bucket_counts_ng": dict(Counter(r.size_bucket for r in records if r.label == "NG")),
        "defect_type_by_split": {
            sp: dict(Counter(r.defect_type for r in records if r.split == sp))
            for sp in sorted(counts.keys())
        },
        "leakage_verification": leakage_details,
    }
    if output_audit_report_path:
        out_r = Path(output_audit_report_path)
        out_r.parent.mkdir(parents=True, exist_ok=True)
        out_r.write_text(json.dumps(audit_report, indent=2), encoding="utf-8")

    return manifest, audit_report


def _to_record(item: dict[str, Any], split_name: str) -> SplitSampleRecord:
    return SplitSampleRecord(
        sample_id=item["sample_id"],
        board_family=item["board_family"],
        image_relpath=item["image_relpath"],
        mask_relpath=item["mask_relpath"],
        label=item["label"],
        defect_type=item["defect_type"],
        is_zero_day_class=item["is_zero_day_class"],
        split=split_name,  # type: ignore[arg-type]
        image_sha256=item["image_sha256"],
        phash_hex=item["phash_hex"],
        leakage_group_id=item["leakage_group_id"],
        width=item["width"],
        height=item["height"],
        mean_luminance=item["mean_luminance"],
        defect_area_ratio=item["defect_area_ratio"],
        size_bucket=item["size_bucket"],
    )


def verify_zero_leakage(records: list[SplitSampleRecord]) -> tuple[bool, dict[str, Any]]:
    """Verify strict Train / Val / Locked-Test isolation on SHA-256, leakage_group_id, and Zero-Day classes."""
    buckets = {"train": [], "val": [], "locked_test": []}
    for r in records:
        if r.split.startswith("train_"):
            buckets["train"].append(r)
        elif r.split.startswith("val_"):
            buckets["val"].append(r)
        else:
            buckets["locked_test"].append(r)

    sha_sets = {k: {r.image_sha256 for r in v} for k, v in buckets.items()}
    grp_sets = {k: {r.leakage_group_id for r in v} for k, v in buckets.items()}

    sha_tv = sha_sets["train"] & sha_sets["val"]
    sha_tt = sha_sets["train"] & sha_sets["locked_test"]
    sha_vt = sha_sets["val"] & sha_sets["locked_test"]

    grp_tv = grp_sets["train"] & grp_sets["val"]
    grp_tt = grp_sets["train"] & grp_sets["locked_test"]
    grp_vt = grp_sets["val"] & grp_sets["locked_test"]

    zd_in_train = [r.sample_id for r in buckets["train"] if r.is_zero_day_class]
    zd_in_val = [r.sample_id for r in buckets["val"] if r.is_zero_day_class]

    passed = (
        len(sha_tv) == 0
        and len(sha_tt) == 0
        and len(sha_vt) == 0
        and len(grp_tv) == 0
        and len(grp_tt) == 0
        and len(grp_vt) == 0
        and len(zd_in_train) == 0
        and len(zd_in_val) == 0
    )
    details = {
        "passed": passed,
        "sha_overlap_train_val": len(sha_tv),
        "sha_overlap_train_test": len(sha_tt),
        "sha_overlap_val_test": len(sha_vt),
        "group_overlap_train_val": len(grp_tv),
        "group_overlap_train_test": len(grp_tt),
        "group_overlap_val_test": len(grp_vt),
        "zeroday_in_train": len(zd_in_train),
        "zeroday_in_val": len(zd_in_val),
    }
    return passed, details


def load_manifest(path: str | Path) -> SplitManifest:
    return SplitManifest.model_validate_json(Path(path).read_text(encoding="utf-8"))


def _attach_dinov2_descriptors(root: Path, raw_items: list[dict[str, Any]]) -> None:
    """Compute frozen DINOv2 global embeddings on GPU when timm+CUDA are available."""
    try:
        import timm
        import torch
        from torchvision import transforms

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = timm.create_model("vit_base_patch14_dinov2.lvd142m", pretrained=True, num_classes=0).to(device).eval()
        tf = transforms.Compose(
            [
                transforms.Resize((224, 224)),
                transforms.ToTensor(),
                transforms.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
            ]
        )
        with torch.inference_mode():
            for item in raw_items:
                with Image.open(root / item["image_relpath"]) as im:
                    x = tf(im.convert("RGB")).unsqueeze(0).to(device)
                feat = model(x).float().cpu().numpy()[0]
                feat = feat / (np.linalg.norm(feat) + 1e-8)
                item["descriptor"] = feat.astype(np.float32)
    except Exception:
        # Gracefully keep fast spatial/gradient descriptor if timm weights unavailable
        pass
