---
name: verify
description: Check a change to Vāgdhenu Goṣṭhī Studio with its story checks and frontend build. Use after changing the backend or frontend, and before calling work finished.
---

# Verify Vāgdhenu Goṣṭhī Studio

The full suite is `make setup` once, then `make verify-all`. It is meant for an Apple Silicon Mac with the model weights installed.

## Without the models

These parts run on any computer with Python and Node:

```sh
pip install -r backend/requirements.txt
git clone --depth 1 https://github.com/prathoshap/vagdhenu.git backend/vendor/vagdhenu
python backend/tests/verify_us02_db.py
python backend/tests/verify_us03_parser.py
python backend/tests/verify_us07_mixer.py
python backend/tests/verify_access.py
cd frontend && npm install && npm run typecheck && npm run build
```

Each check must exit with code 0 and print `VERIFY_PASS`. Run them in a copy of the repository, because some write into `backend/storage/`, which is partly tracked by git. `frontend/tsconfig.tsbuildinfo` also changes on each type check; leave it out of commits.

## By hand

Audio quality cannot be tested by script. For a change to chanting, voices or mixing, render one short verse, listen to it, and say if nobody has.

## Baseline

24 December 2026, on Linux without the models: US-02 to US-08, the access check, the frontend type check and the build passed. US-01 was not run, because it needs an Apple Silicon Mac. US-05 and US-06 pass without the models because the studio makes tones in place of chanting, so they do not show that real voices work.
