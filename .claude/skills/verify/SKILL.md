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
export STUDIO_TEST_TONES=1
python backend/tests/verify_us02_db.py
python backend/tests/verify_us03_parser.py
python backend/tests/verify_us04_voice_forge.py
python backend/tests/verify_us05_chant_worker.py
python backend/tests/verify_us06_vc_worker.py
python backend/tests/verify_us07_mixer.py
python backend/tests/verify_us08_api.py
python backend/tests/verify_access.py
cd frontend && npm install && npm run typecheck && npm run build
```

`STUDIO_TEST_TONES=1` makes short tones in place of chanting, so these checks do not show that real voices work. Without it, a missing voice model is an error.

Each check must exit with code 0 and print `VERIFY_PASS`. Run them one at a time, because checks that start together can corrupt librosa's compiled cache and crash. Run them in a copy of the repository, because some write into `backend/storage/`, which is partly tracked by git. `frontend/tsconfig.tsbuildinfo` also changes on each type check; leave it out of commits.

## By hand

Audio quality cannot be tested by script. For a change to chanting, voices or mixing, render one short verse, listen to it, and say if nobody has.

## With the models

`python backend/scripts/install_models.py` downloads about 3.6 GB. A verse at 64 steps then takes several minutes without a GPU, so on such a computer run only `verify_us01_env.py` and `verify_us05_chant_worker.py`, without `STUDIO_TEST_TONES`.

## Baseline

24 December 2026, on Linux without a GPU:

- With test tones, US-02 to US-08, the access check, the frontend type check and the build passed.
- With the models, US-01 passed. US-05 failed only its last comparison: two takes matched at 0.69, below the 0.80 it asks for. Both takes passed quality control. The specification notes that separate takes drift apart, and the studio now uses one take per verse, so the owner needs to decide whether that comparison should stay.
- Not run: anything on an Apple Silicon Mac or on Windows, and US-06 to US-08 with the models.
