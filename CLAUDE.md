# Vāgdhenu Goṣṭhī Studio

Makes multi-voice Sanskrit chanting on an Apple Silicon Mac. FastAPI and PyTorch in `backend/`, Next.js in `frontend/`.

- The specification at the repository root sets the rules: pitch lock, one śloka at a time, and pinned model sources.
- `backend/engine/`: parsing, chanting, voice conversion, mixing and video. `backend/storage/`: voices, acoustics and the database.
- `make setup` installs everything, including the models. `make dev` starts both parts.
- Never commit project recordings, model weights or absolute file paths.

## Principles and checks

- `docs/PRODUCT.md`, `docs/DESIGN.md` and `docs/SECURITY.md`
- Before calling work finished, use the `verify` skill in `.claude/skills/verify/`.
