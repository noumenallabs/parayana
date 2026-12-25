"""Vāgdhenu Goṣṭhī Studio — installs the chanting and voice conversion code and checkpoints on any system.

Everything comes from the sources named in the specification, at fixed versions.
Running it again only fetches what is missing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from huggingface_hub import hf_hub_download

BACKEND_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = BACKEND_DIR / "vendor"
WEIGHTS_DIR = BACKEND_DIR / "storage" / "weights"

REPOSITORIES = {
    "vagdhenu": ("https://github.com/prathoshap/vagdhenu.git", "8bd7733dd1aba6352235fe83eb3dfac322a343eb"),
    "IndicF5": ("https://github.com/AI4Bharat/IndicF5.git", "13f7c4d627cc10111aea8fe9c0039462cacacdc7"),
    "BigVGAN": ("https://github.com/NVIDIA/BigVGAN.git", "7d2b454564a6c7d014227f635b7423881f14bdac"),
    "seed-vc": ("https://github.com/Plachtaa/seed-vc.git", "51383efd921027683c89e5348211d93ff12ac2a8"),
}

# (folder, source, revision, file, smallest size it can have)
# A smaller file is a stand-in from an older check, so it is downloaded again.
VAGDHENU = ("vagdhenu", "prathoshap/vagdhenu", "0b8b7474c1899471b3d2b6a3ee919ab6c9373ebc")
SEEDVC = ("seedvc", "Plachta/Seed-VC", "257283f9f41585055e8f858fba4fd044e5caed6e")
WEIGHT_FILES = [
    (*VAGDHENU, "voice_steer_ema_2026-06-17.pt", 100_000_000),
    (*VAGDHENU, "voice_armA_ema_2026-06-11.pt", 100_000_000),
    (*VAGDHENU, "voc_bigvgan_EMA_2026-06-11.pth", 100_000_000),
    (*VAGDHENU, "vocab.txt", 1),
    (*SEEDVC, "DiT_seed_v2_uvit_whisper_base_f0_44k_bigvgan_pruned_ft_ema_v2.pth", 100_000_000),
    (*SEEDVC, "config_dit_mel_seed_uvit_whisper_base_f0_44k.yml", 1),
    ("seedvc", "lj1995/VoiceConversionWebUI", "e6d0c1a17da07c33557852f9dfa2bd44cc75737d", "rmvpe.pt", 100_000_000),
    ("seedvc", "funasr/campplus", "4fabf087b172c8d3c2e461a824025321bfab0240", "campplus_cn_common.bin", 1_000_000),
]

# Base models that Vāgdhenu and Seed-VC load by name, fetched now so the first render does not wait.
BASE_MODEL_FILES = [
    ("nvidia/bigvgan_v2_24khz_100band_256x", "config.json"),
    ("nvidia/bigvgan_v2_24khz_100band_256x", "bigvgan_generator.pt"),
    ("charactr/vocos-mel-24khz", "config.yaml"),
    ("charactr/vocos-mel-24khz", "pytorch_model.bin"),
    ("nvidia/bigvgan_v2_44khz_128band_512x", "config.json"),
    ("nvidia/bigvgan_v2_44khz_128band_512x", "bigvgan_generator.pt"),
    ("openai/whisper-small", "config.json"),
    ("openai/whisper-small", "preprocessor_config.json"),
    ("openai/whisper-small", "model.safetensors"),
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
    for folder, repo_id, revision, filename, minimum_bytes in WEIGHT_FILES:
        target = WEIGHTS_DIR / folder / filename
        if target.exists() and target.stat().st_size >= minimum_bytes:
            print(f"Found {filename}")
            continue
        print(f"Downloading {filename}...")
        hf_hub_download(
            repo_id,
            filename,
            revision=revision,
            local_dir=target.parent,
            force_download=target.exists(),
        )
    for repo_id, filename in BASE_MODEL_FILES:
        print(f"Checking {repo_id}/{filename}...")
        hf_hub_download(repo_id, filename)


if __name__ == "__main__":
    for repo_name, (repo_url, repo_commit) in REPOSITORIES.items():
        install_repository(repo_name, repo_url, repo_commit)
    install_weights()
    print("Voice models installed.")
