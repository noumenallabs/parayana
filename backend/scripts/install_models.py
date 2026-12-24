"""Vāgdhenu Goṣṭhī Studio — installs the voice model code and checkpoints on any system.

Everything comes from the sources named in the specification, at fixed versions.
Running it again only fetches what is missing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from huggingface_hub import hf_hub_download

BACKEND_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = BACKEND_DIR / "vendor"
WEIGHTS_DIR = BACKEND_DIR / "storage" / "weights" / "vagdhenu"

REPOSITORIES = {
    "vagdhenu": ("https://github.com/prathoshap/vagdhenu.git", "8bd7733dd1aba6352235fe83eb3dfac322a343eb"),
    "IndicF5": ("https://github.com/AI4Bharat/IndicF5.git", "13f7c4d627cc10111aea8fe9c0039462cacacdc7"),
    "BigVGAN": ("https://github.com/NVIDIA/BigVGAN.git", "7d2b454564a6c7d014227f635b7423881f14bdac"),
}

VAGDHENU_REVISION = "0b8b7474c1899471b3d2b6a3ee919ab6c9373ebc"
# Smallest size each file can have. A smaller file is a stand-in from an older check.
VAGDHENU_FILES = {
    "voice_steer_ema_2026-06-17.pt": 100_000_000,
    "voice_armA_ema_2026-06-11.pt": 100_000_000,
    "voc_bigvgan_EMA_2026-06-11.pth": 100_000_000,
    "vocab.txt": 1,
}

# Base vocoders that Vāgdhenu loads by name, fetched now so the first render does not wait.
BASE_MODEL_FILES = [
    ("nvidia/bigvgan_v2_24khz_100band_256x", "config.json"),
    ("nvidia/bigvgan_v2_24khz_100band_256x", "bigvgan_generator.pt"),
    ("charactr/vocos-mel-24khz", "config.yaml"),
    ("charactr/vocos-mel-24khz", "pytorch_model.bin"),
]


def install_repository(name: str, url: str, commit: str) -> None:
    target = VENDOR_DIR / name
    if not target.exists():
        subprocess.run(["git", "init", "--quiet", str(target)], check=True)
        subprocess.run(["git", "-C", str(target), "remote", "add", "origin", url], check=True)
    print(f"Fetching {name} at {commit[:7]}...")
    subprocess.run(["git", "-C", str(target), "fetch", "--quiet", "--depth", "1", "origin", commit], check=True)
    subprocess.run(["git", "-C", str(target), "checkout", "--quiet", commit], check=True)


def install_weights() -> None:
    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    for filename, minimum_bytes in VAGDHENU_FILES.items():
        target = WEIGHTS_DIR / filename
        if target.exists() and target.stat().st_size >= minimum_bytes:
            print(f"Found {filename}")
            continue
        print(f"Downloading {filename}...")
        hf_hub_download(
            "prathoshap/vagdhenu",
            filename,
            revision=VAGDHENU_REVISION,
            local_dir=WEIGHTS_DIR,
            force_download=target.exists(),
        )
    for repo_id, filename in BASE_MODEL_FILES:
        print(f"Checking {repo_id}/{filename}...")
        hf_hub_download(repo_id, filename)


if __name__ == "__main__":
    for repo_name, (repo_url, repo_commit) in REPOSITORIES.items():
        install_repository(repo_name, repo_url, repo_commit)
    install_weights()
    print("Voice model installed.")
