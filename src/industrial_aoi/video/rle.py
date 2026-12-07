"""Exact binary mask Run-Length Encoding (RLE) and non-occluding outer contour extraction."""

from __future__ import annotations

import cv2
import numpy as np


def encode_rle(mask: np.ndarray) -> str:
    """Encode 2D binary mask into compact 'H,W:start len start len ...' string (row-major)."""
    m = (np.asarray(mask) > 0).astype(np.uint8)
    h, w = m.shape[:2]
    flat = m.reshape(-1)
    if flat.sum() == 0:
        return f"{h},{w}:"
    padded = np.concatenate([[0], flat, [0]])
    diffs = np.diff(padded)
    starts = np.where(diffs == 1)[0]
    ends = np.where(diffs == -1)[0]
    lengths = ends - starts
    pairs = " ".join(f"{int(s)} {int(l)}" for s, l in zip(starts, lengths))
    return f"{h},{w}:{pairs}"


def decode_rle(rle_str: str) -> np.ndarray:
    """Decode RLE string produced by encode_rle() back to exact uint8 {0, 1} mask."""
    header, body = rle_str.split(":", 1)
    h_s, w_s = header.split(",")
    h, w = int(h_s), int(w_s)
    flat = np.zeros(h * w, dtype=np.uint8)
    body = body.strip()
    if not body:
        return flat.reshape((h, w))
    nums = [int(x) for x in body.split()]
    for i in range(0, len(nums), 2):
        start, length = nums[i], nums[i + 1]
        flat[start : start + length] = 1
    return flat.reshape((h, w))


def extract_defects_from_binary_mask(
    binary_mask: np.ndarray,
    score_map: np.ndarray | None = None,
    min_area_px: int = 8,
    margin_pad_px: int = 4,
    offset_xy: tuple[int, int] = (0, 0),
) -> list[dict[str, object]]:
    """Extract connected components, outer contour polygons, and margin-padded bboxes (never covering defect)."""
    h, w = binary_mask.shape[:2]
    total_px = max(1, h * w)
    ox, oy = offset_xy

    # Mild morphological close to bridge 1-px noise while keeping hairline scratches intact
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    clean = cv2.morphologyEx((binary_mask > 0).astype(np.uint8), cv2.MORPH_CLOSE, kernel)

    n_comp, labels, stats, _ = cv2.connectedComponentsWithStats(clean, connectivity=8)
    defects: list[dict[str, object]] = []
    did = 0
    for cid in range(1, n_comp):
        area = int(stats[cid, cv2.CC_STAT_AREA])
        if area < min_area_px:
            continue
        did += 1
        x = int(stats[cid, cv2.CC_STAT_LEFT])
        y = int(stats[cid, cv2.CC_STAT_TOP])
        bw = int(stats[cid, cv2.CC_STAT_WIDTH])
        bh = int(stats[cid, cv2.CC_STAT_HEIGHT])

        # Pad bounding box outward by margin_pad_px so box lines sit strictly OUTSIDE defect pixels
        px1 = max(0, x - margin_pad_px)
        py1 = max(0, y - margin_pad_px)
        px2 = min(w, x + bw + margin_pad_px)
        py2 = min(h, y + bh + margin_pad_px)

        comp_mask = (labels == cid).astype(np.uint8)
        contours, _ = cv2.findContours(comp_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        poly: list[list[int]] = []
        if contours:
            largest = max(contours, key=cv2.contourArea)
            eps = 0.01 * cv2.arcLength(largest, True)
            approx = cv2.approxPolyDP(largest, eps, True)
            poly = [[int(pt[0][0]) + ox, int(pt[0][1]) + oy] for pt in approx]

        max_sc = float(score_map[labels == cid].max()) if score_map is not None else 1.0
        defects.append(
            {
                "defect_id": did,
                "bbox_local_xywh": [x, y, bw, bh],
                "bbox_xywh": [px1 + ox, py1 + oy, px2 - px1, py2 - py1],
                "contour_polygon": poly,
                "area_px": area,
                "area_pct": round((area / float(total_px)) * 100.0, 4),
                "raw_score": max_sc,
            }
        )
    return defects
