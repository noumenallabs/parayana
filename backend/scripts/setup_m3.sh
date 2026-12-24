#!/usr/bin/env bash
# Vāgdhenu Goṣṭhī Studio — macOS Apple Silicon (M3 Pro) Setup Bootstrap
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
REPO_ROOT="$(dirname "$BACKEND_DIR")"

echo "=== Vāgdhenu Goṣṭhī Studio Setup (M3 Pro / macOS Apple Silicon) ==="

cd "$BACKEND_DIR"

# 1. Python 3.10 Virtual Environment
if [ ! -d ".venv" ]; then
    echo "Creating Python 3.10 virtual environment..."
    python3.10 -m venv .venv || uv venv --seed --python 3.10 .venv
fi

source .venv/bin/activate

# 2. Upgrade pip and install PyTorch with MPS support
echo "Installing dependencies..."
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt

# 3. Voice model code and checkpoints
python scripts/install_models.py

# 4. Seed-VC code (not used by the studio yet)
export GIT_TERMINAL_PROMPT=0
if [ ! -d "vendor/seed-vc" ]; then
    echo "Cloning Plachtaa/seed-vc..."
    git clone --depth 1 https://github.com/Plachtaa/seed-vc.git vendor/seed-vc
fi

# 5. Create Storage Dirs
mkdir -p storage/weights/seedvc storage/personas storage/acoustics storage/projects

# 6. Synthesize Acoustic References
echo "Synthesizing acoustic references (C#3 Tanpura & Temple Mandapa IR)..."
python scripts/generate_acoustics.py

echo "=== Setup Complete! Run 'python tests/verify_us01_env.py' to verify. ==="
