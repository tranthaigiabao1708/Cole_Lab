"""Official public dataset download utilities with transparent source attribution."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import urllib.request
from pathlib import Path
from typing import Iterable

from tqdm import tqdm

from industrial_aoi.utils.reproducibility import sha256_file

VISA_S3_URL = "https://amazon-visual-anomaly.s3.us-west-2.amazonaws.com/VisA_20220922.tar"
MMVIAD_GITHUB_URL = "https://github.com/Georgekeepmoving/MMVIAD.git"


class _TqdmHook:
    def __init__(self, desc: str) -> None:
        self.pbar: tqdm | None = None
        self.desc = desc

    def __call__(self, block_num: int, block_size: int, total_size: int) -> None:
        if self.pbar is None:
            total = total_size if total_size > 0 else None
            self.pbar = tqdm(total=total, unit="B", unit_scale=True, desc=self.desc)
        self.pbar.update(block_size)

    def close(self) -> None:
        if self.pbar is not None:
            self.pbar.close()


def download_visa_pcba(
    dest_dir: str | Path = "datasets/VisA",
    categories: Iterable[str] = ("pcb1", "pcb2", "pcb3", "pcb4"),
    extract_all: bool = False,
    keep_archive: bool = True,
) -> dict[str, object]:
    """Download official VisA_20220922.tar from AWS Open Data S3 and extract PCBA categories."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    archive_path = dest.parent / "VisA_20220922.tar"
    wanted = set(categories)

    if not archive_path.exists():
        hook = _TqdmHook("Downloading VisA_20220922.tar")
        try:
            urllib.request.urlretrieve(VISA_S3_URL, archive_path, reporthook=hook)
        finally:
            hook.close()

    archive_sha = sha256_file(archive_path)
    license_files: list[str] = []

    with tarfile.open(archive_path, "r") as tar:
        members = tar.getmembers()
        selected = []
        for m in members:
            norm = m.name.lstrip("./")
            top = norm.split("/")[0] if "/" in norm else norm
            if "license" in norm.lower() or norm.endswith(".csv"):
                selected.append(m)
                if "license" in norm.lower():
                    license_files.append(norm)
            elif extract_all or top in wanted:
                selected.append(m)
        for m in tqdm(selected, desc="Extracting VisA PCBA"):
            # Guard against path traversal
            target = (dest / m.name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise ValueError(f"Unsafe tar member path: {m.name}")
            tar.extract(m, path=dest)

    if not keep_archive and archive_path.exists():
        archive_path.unlink()

    return {
        "dataset": "VisA",
        "source_url": VISA_S3_URL,
        "official_repo": "https://github.com/amazon-science/spot-diff",
        "license": "CC BY 4.0 (AWS Open Data Registry)",
        "archive_sha256": archive_sha,
        "extracted_dir": str(dest.resolve()),
        "extracted_categories": sorted(wanted) if not extract_all else ["ALL_12_CLASSES"],
        "license_files_found_in_archive": license_files,
    }


def fetch_mmviad_repo(dest_dir: str | Path = "datasets/MMVIAD") -> dict[str, object]:
    """Clone MMVIAD repository metadata for OOD multi-view clip discovery (CC BY 4.0)."""
    dest = Path(dest_dir)
    if dest.exists() and (dest / ".git").exists():
        status = "already_cloned"
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not shutil.which("git"):
            raise RuntimeError("git is required to clone Georgekeepmoving/MMVIAD")
        subprocess.run(
            ["git", "clone", "--depth", "1", MMVIAD_GITHUB_URL, str(dest)],
            check=True,
        )
        status = "cloned"

    return {
        "dataset": "MMVIAD",
        "official_repo": "https://github.com/Georgekeepmoving/MMVIAD",
        "paper": "arXiv:2605.10833",
        "license": "CC BY 4.0",
        "status": status,
        "local_dir": str(dest.resolve()),
        "note": "Follow repository README instructions on Web Lab to download selected 2-second multi-view clips.",
    }
