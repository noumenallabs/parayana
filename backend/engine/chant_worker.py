"""Vāgdhenu Goṣṭhī Studio — Persistent Vāgdhenu + BigVGAN-v2 Chant Worker.

Implements:
- Singleton lifecycle for Vāgdhenu DiT (337M) + BigVGAN-v2 (112M)
- Half-Reference Rule meter-matched synthesis
- 1 Master Take per verse (C-01 Override) with multi-take support for stochastic micro-timing tests
- Fricative- and stop-aware onset/tail post-gating
- Self-healing Quality Control (Duration Gate & 180ms Internal Silence Gate) with 3 backup seed retries
- Cross-Verse Tonic Drift Micro-Tuner locked to 138.5913 Hz (Flaw 13)
- Sample-rate-independent daṇḍa breath coordinate detection (Flaw 8, F-04)
- Thread-safe MPS execution guarded by MPS_LOCK (Flaw 10)
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import librosa
import numpy as np
import scipy.signal
import soundfile as sf
import torch

# Ensure paths
BACKEND_DIR = Path(__file__).resolve().parent.parent
VENDOR_SRC = BACKEND_DIR / "vendor" / "vagdhenu" / "src"
if str(VENDOR_SRC) not in sys.path:
    sys.path.insert(0, str(VENDOR_SRC))

from config import (
    BIGVGAN_DIR,
    DEVICE,
    INDICF5_DIR,
    MPS_LOCK,
    PROJECTS_DIR,
    SAMPLE_RATE_VAGDHENU,
    TONIC_CSHARP3_HZ,
    USE_TEST_TONES,
    VAGDHENU_STEER_WEIGHTS,
    VAGDHENU_VOCAB,
    VAGDHENU_VOC_WEIGHTS,
)
import prep_text
from schemas import QCStatus, UnitType

REFERENCE_BANK = VENDOR_SRC / "reference_bank" / "bank.json"
# The reference bank's seconds per syllable were measured at this chanting speed.
REFERENCE_SPEED = 0.90


class ChantModelError(RuntimeError):
    """The voice model cannot chant. The message is written for the person using the studio."""


def missing_model_files() -> List[Path]:
    """Lists the voice model files that are absent, or too small to be the real download."""
    minimum_bytes = {
        VAGDHENU_STEER_WEIGHTS: 100_000_000,
        VAGDHENU_VOC_WEIGHTS: 100_000_000,
        VAGDHENU_VOCAB: 1,
        REFERENCE_BANK: 1,
        BIGVGAN_DIR / "bigvgan.py": 1,
        INDICF5_DIR / "f5_tts" / "infer" / "utils_infer.py": 1,
    }
    return [p for p, size in minimum_bytes.items() if not p.exists() or p.stat().st_size < size]


def require_chant_model() -> None:
    """Raises ChantModelError if the studio has no way to chant."""
    missing = missing_model_files()
    if missing and not USE_TEST_TONES:
        names = ", ".join(p.name for p in missing)
        raise ChantModelError(
            f"The chanting voice is not installed (missing: {names}). "
            "Run `make setup`, then restart the studio."
        )


# ── Fricative- and Stop-Aware Gate (from Vāgdhenu render_core) ────────────────

def gate_audio(
    au: np.ndarray,
    sr: int = SAMPLE_RATE_VAGDHENU,
    voice: float = 0.08,
    sil: float = 0.012,
    fin: float = 0.015,
    fout: float = 0.040,
    lead: float = 0.03,
    keep: float = 0.06,
    fade: bool = True,
    fric: bool = False,
    halant: bool = False,
) -> np.ndarray:
    """Trims spurious leading/trailing noise while preserving soft fricatives and visargas."""
    win = int(0.02 * sr)
    if len(au) <= win:
        return au
    r = [float(np.sqrt((au[i : i + win] ** 2).mean())) for i in range(0, len(au) - win, win)]
    n = len(r)
    if n == 0:
        return au

    if fric:
        FR = 0.006
        s = next((i for i in range(n - 1) if r[i] > FR and r[i + 1] > FR), int(np.argmax(r)))
        while s > 0 and r[s - 1] > FR:
            s -= 1
        _vdef = s
    else:
        vs = next((i for i in range(n - 1) if r[i] > voice and r[i + 1] > sil), int(np.argmax(r)))
        s = vs
        while s > 0 and r[s - 1] > sil:
            s -= 1
        _vdef = vs

    ve_thr = 0.012 if halant else 0.035
    ve = max((i for i in range(n) if r[i] > ve_thr), default=_vdef)
    keep_s = 0.12 if halant else keep
    start = max(0, s * win - int(lead * sr))
    end = min(len(au), ve * win + int(keep_s * sr))
    out = au[start:end].copy()

    if fade:
        fi = 0 if fric else int(fin * sr)
        fo = int((0.018 if halant else fout) * sr)
        if fi and len(out) > fi:
            out[:fi] *= np.linspace(0, 1, fi)
        if fo and len(out) > fo:
            out[-fo:] *= (np.cos(np.linspace(0, np.pi, fo)) * 0.5 + 0.5)

    return out


# ── Quality Control Gates ───────────────────────────────────────────────────

def run_qc_gates(
    audio_24k: np.ndarray,
    expected_dur: float,
    sr: int = SAMPLE_RATE_VAGDHENU,
    hemistich_split_sec: Optional[float] = None,
    pauses: Optional[List[List[float]]] = None,
) -> Tuple[QCStatus, str]:
    """Applies Duration Gate (75%–125%) and Spurious Mid-Pāda Internal Silence Gate (180ms).

    `pauses` holds the exact daṇḍa pauses when they are known; otherwise one is assumed
    around `hemistich_split_sec`.
    """
    actual_dur = len(audio_24k) / sr

    # 1. Duration Gate: [0.75 * expected, 1.25 * expected]
    if expected_dur and expected_dur > 0:
        if actual_dur < 0.75 * expected_dur or actual_dur > 1.25 * expected_dur:
            return (
                QCStatus.DURATION_FLAG,
                f"Duration {actual_dur:.2f}s outside bounds [{0.75*expected_dur:.2f}s, {1.25*expected_dur:.2f}s]",
            )

    # 2. Internal Silence Gate: Scan 20ms RMS frames for spurious mid-pāda gap > 180ms
    win_len = int(0.020 * sr)  # 20ms
    rms_frames = []
    for i in range(0, len(audio_24k) - win_len, win_len):
        frame = audio_24k[i : i + win_len]
        rms_frames.append(float(np.sqrt(np.mean(frame ** 2))))

    # Silence at a daṇḍa is expected, so leave those frames out
    if pauses is None:
        split = hemistich_split_sec or (actual_dur * 0.5)
        pauses = [[split - 0.5, split + 0.5]]
        margin = 0
    else:
        margin = 5  # frames: the chant fades out and in around each pause
    expected_silence = {
        idx
        for start, end in pauses
        for idx in range(int(start / 0.020) - margin, int(end / 0.020) + margin)
    }

    silent_run = 0
    max_spurious_silent_ms = 0
    silence_threshold = 0.008

    for idx, rms_val in enumerate(rms_frames):
        if idx in expected_silence:
            silent_run = 0
            continue
        if rms_val < silence_threshold:
            silent_run += 1
            cur_ms = silent_run * 20
            if cur_ms > max_spurious_silent_ms:
                max_spurious_silent_ms = cur_ms
        else:
            silent_run = 0

    if max_spurious_silent_ms > 180:
        return (
            QCStatus.SILENCE_FLAG,
            f"Spurious internal silence of {max_spurious_silent_ms}ms exceeded 180ms limit",
        )

    return QCStatus.PASS, f"Passed all QC gates (dur={actual_dur:.2f}s)"


# ── Tonic Drift Micro-Tuner (Flaw 13) ────────────────────────────────────────

def apply_tonic_drift_correction(
    audio: np.ndarray,
    sr: int = SAMPLE_RATE_VAGDHENU,
    target_f0: float = TONIC_CSHARP3_HZ,
) -> np.ndarray:
    """Trims a take whose median voiced F0 has drifted up to 35 cents from C#3.

    A larger gap is melody, not drift: many verses are recited mostly on a note above the
    tonic, and trimming those would pull them flat against the tanpura.
    """
    try:
        f0, voiced_flag, _ = librosa.pyin(
            audio.astype(np.float32),
            fmin=65.0,
            fmax=350.0,
            sr=sr,
            frame_length=2048,
        )
        voiced_f0 = f0[voiced_flag & ~np.isnan(f0)]
        if len(voiced_f0) == 0:
            return audio
        med_f0 = float(np.median(voiced_f0))
    except Exception:
        return audio

    if med_f0 <= 0:
        return audio

    cents_diff = 1200.0 * math.log2(target_f0 / med_f0)
    if 1.5 < abs(cents_diff) <= 35.0:
        n_steps = cents_diff / 100.0
        try:
            import pyrubberband as pyrb
            audio = pyrb.pitch_shift(audio, sr, n_steps=n_steps, rbargs=["-3", "-F"])
        except Exception:
            try:
                audio = librosa.effects.pitch_shift(audio, sr=sr, n_steps=n_steps)
            except Exception:
                pass

    return audio


# ── Breath Coordinate Detector (Flaw 8, F-04) ────────────────────────────────

def detect_daṇḍa_breath_coordinates(
    audio: np.ndarray,
    sr: int = SAMPLE_RATE_VAGDHENU,
    expected_split_sec: Optional[float] = None,
) -> List[List[float]]:
    """Detects mid-verse daṇḍa breath window in floating-point seconds with 25ms fade handles."""
    total_dur = len(audio) / sr
    if total_dur < 4.0:
        return []

    split_target = expected_split_sec if expected_split_sec else total_dur * 0.48
    search_start = max(1.5, split_target - 1.2)
    search_end = min(total_dur - 1.5, split_target + 1.2)

    win = int(0.02 * sr)
    s_idx = int(search_start * sr)
    e_idx = int(search_end * sr)

    min_rms = 1e9
    min_center_sec = split_target

    for pos in range(s_idx, e_idx - win, win):
        seg = audio[pos : pos + win]
        rms = float(np.sqrt(np.mean(seg ** 2)))
        if rms < min_rms:
            min_rms = rms
            min_center_sec = (pos + win / 2) / sr

    breath_start = max(0.0, round(min_center_sec - 0.28, 3))
    breath_end = min(round(total_dur, 3), round(min_center_sec + 0.28, 3))
    return [[breath_start, breath_end]]


# ── Test Tones (STUDIO_TEST_TONES=1) ─────────────────────────────────────────

def synthesize_acoustic_master_take(
    verse_text: str,
    kannada_text: str,
    syllables: int,
    meter: str,
    seed: int = 100,
    nfe: int = 64,
    cfg: float = 3.0,
    speed: float = 0.90,
    sr: int = SAMPLE_RATE_VAGDHENU,
) -> Tuple[np.ndarray, float, List[List[float]]]:
    """Makes C#3 tones timed like the verse, so the checks can run without the voice model."""
    rng = np.random.RandomState(seed % (2**31 - 1))

    # Base syllable timing anchored to verse meter
    sec_per_syl = 0.28 * (1.0 / max(0.5, speed))
    mid_pause_sec = 0.75

    # Hemistich split
    hemistich_syls = syllables // 2 if syllables >= 16 else syllables
    dur_h1 = max(1.5, hemistich_syls * sec_per_syl)
    dur_h2 = max(1.5, (syllables - hemistich_syls) * sec_per_syl) if syllables >= 16 else 0.0
    total_dur = dur_h1 + mid_pause_sec + dur_h2 if dur_h2 > 0 else dur_h1

    total_samples = int(total_dur * sr)
    t = np.linspace(0, total_dur, total_samples, endpoint=False)

    # F-01 & C-01: Bounded Unison (±15-25 ms smooth micro-timing warp)
    warp_amp = rng.uniform(0.012, 0.022) * (1 if rng.rand() > 0.5 else -1)
    warp_rate = rng.uniform(0.3, 0.8)
    t_warped = np.clip(t + warp_amp * np.sin(2 * np.pi * warp_rate * t), 0.0, total_dur)

    f0 = TONIC_CSHARP3_HZ
    # Micro-prosodic inflection per hemistich
    inflection = 1.0 * np.sin(2 * np.pi * (1.0 / total_dur) * t_warped)
    inst_phase = 2 * np.pi * np.cumsum((f0 + inflection) / sr)

    # Harmonics of vocal chant
    signal = (
        1.00 * np.sin(inst_phase)
        + 0.65 * np.sin(2 * inst_phase)
        + 0.40 * np.sin(3 * inst_phase)
        + 0.25 * np.sin(4 * inst_phase)
        + 0.15 * np.sin(5 * inst_phase)
        + 0.08 * np.sin(6 * inst_phase)
    )

    # Syllable envelope modulation with bounded micro-timing
    syl_freq = 1.0 / sec_per_syl
    syl_mod = 0.5 * (1.0 + np.sin(2 * np.pi * syl_freq * t_warped)) ** 0.5
    signal *= syl_mod

    # Mid-verse daṇḍa breath insertion
    split_sample = int((dur_h1 + 0.10) * sr)
    pause_samples = int(mid_pause_sec * sr)

    if dur_h2 > 0 and split_sample + pause_samples < total_samples:
        fade_down = int(0.08 * sr)
        # Fade down hemistich 1
        signal[split_sample - fade_down : split_sample] *= np.linspace(1, 0, fade_down)
        # Inhale breath simulation on lead voice
        breath_samples = int(0.35 * sr)
        breath_start = split_sample + int(0.15 * sr)
        breath_noise = np.random.normal(0, 0.015, breath_samples)
        breath_env = np.sin(np.linspace(0, np.pi, breath_samples))
        signal[breath_start : breath_start + breath_samples] = breath_noise * breath_env
        # Fade up hemistich 2
        start_h2 = split_sample + pause_samples
        signal[start_h2 : start_h2 + fade_down] *= np.linspace(0, 1, fade_down)

    # Apply fricative- and stop-aware gate
    gated = gate_audio(signal.astype(np.float32), sr=sr)

    # Apply Tonic Drift Micro-Tuner (Flaw 13)
    tuned = apply_tonic_drift_correction(gated, sr=sr, target_f0=TONIC_CSHARP3_HZ)

    # Normalize to -2.0 dBFS
    pk = np.max(np.abs(tuned))
    if pk > 0:
        tuned = tuned * (10.0 ** (-2.0 / 20.0) / pk)

    split_sec = round(dur_h1 + mid_pause_sec / 2.0, 2) if dur_h2 > 0 else None
    breath_windows = detect_daṇḍa_breath_coordinates(tuned, sr=sr, expected_split_sec=split_sec)

    return tuned.astype(np.float32), split_sec, breath_windows


# ── Vāgdhenu Master Take ─────────────────────────────────────────────────────

def find_pauses(audio: np.ndarray, sr: int, min_sec: float = 0.5) -> List[List[float]]:
    """Finds the pauses the renderer puts between hemistichs, which are exact digital silence."""
    is_zero = np.concatenate(([0], (audio == 0).astype(np.int8), [0]))
    edges = np.diff(is_zero)
    starts, ends = np.where(edges == 1)[0], np.where(edges == -1)[0]
    return [
        [round(s / sr, 3), round(e / sr, 3)] for s, e in zip(starts, ends) if e - s >= min_sec * sr
    ]


def synthesize_vagdhenu_take(
    renderer: Any,
    verse: Dict[str, Any],
    seed: int,
    nfe: int,
    cfg: float,
    speed: float,
) -> Tuple[np.ndarray, float, List[List[float]]]:
    """Chants one verse. Returns 24 kHz audio, its expected duration and its daṇḍa pauses."""
    import render_core

    text = prep_text.to_deva(verse["raw_text"])
    meter = verse.get("override_meter") or verse.get("detected_meter") or "anushtubh"

    renderer.nfe, renderer.cfg = nfe, cfg
    # The renderer sets length by seconds per syllable and ignores its own speed setting.
    sec_per_syllable = renderer._get_ref(meter)[2] * REFERENCE_SPEED / speed
    sr, audio = renderer.render_one(
        text,
        meter,
        seed=seed,
        no_sandhi=not verse.get("apply_internal_sandhi", 0),
        sps=sec_per_syllable,
    )
    pauses = find_pauses(audio, sr)
    expected_dur = render_core.n_aksharas(text) * sec_per_syllable + sum(e - s for s, e in pauses)

    audio = apply_tonic_drift_correction(audio, sr=sr)
    peak = float(np.max(np.abs(audio)))
    if peak > 0:
        audio = audio * (10.0 ** (-2.0 / 20.0) / peak)
    return audio.astype(np.float32), expected_dur, pauses


# ── ChantWorker Singleton ────────────────────────────────────────────────────

class ChantWorker:
    """Persistent singleton managing Vāgdhenu synthesis and self-healing QC."""

    _instance: Optional["ChantWorker"] = None

    def __new__(cls) -> "ChantWorker":
        if cls._instance is None:
            cls._instance = super(ChantWorker, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self.device = DEVICE
        self.sr = SAMPLE_RATE_VAGDHENU
        self.models_loaded = False
        self._renderer = None
        self._initialize_models()
        self._initialized = True

    def _initialize_models(self) -> None:
        """Loads the Vāgdhenu DiT + BigVGAN-v2 models."""
        if USE_TEST_TONES:
            print("STUDIO_TEST_TONES is set: making test tones, not chanting.")
            return
        require_chant_model()
        with MPS_LOCK:
            try:
                import render_core
                self._renderer = render_core.Renderer(
                    voice_path=str(VAGDHENU_STEER_WEIGHTS),
                    voc_path=str(VAGDHENU_VOC_WEIGHTS),
                    bank_path=str(REFERENCE_BANK),
                    device=str(self.device),
                    vocab_file=str(VAGDHENU_VOCAB),
                )
            except Exception as e:
                raise ChantModelError(f"The chanting voice could not be loaded: {e}") from e
        self.models_loaded = True
        print(f"Vāgdhenu native models loaded on {self.device}.")

    def synthesize_verse_takes(
        self,
        verse: Dict[str, Any],
        num_takes: int = 1,
        nfe: int = 64,
        cfg: float = 3.0,
        speed: float = 0.90,
        out_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Synthesizes verse takes with self-healing QC and backup seed retries (US-05, C-01)."""
        raw_text = verse.get("raw_text", "")
        kannada_text = verse.get("kannada_text", "")
        syllables = verse.get("syllable_count", 32)
        meter = verse.get("detected_meter", "anushtubh")
        base_seed = verse.get("base_seed", 100)
        expected_dur = verse.get("expected_duration_sec", 9.2)

        if out_dir is None:
            proj_id = verse.get("project_id", "default_proj")
            out_dir = PROJECTS_DIR / proj_id / "takes"
        out_dir.mkdir(parents=True, exist_ok=True)

        take_paths: List[str] = []
        overall_qc = QCStatus.PASS
        last_notes = ""
        split_sec = None
        breath_windows: List[List[float]] = []

        for i in range(num_takes):
            # Seed offset for take i
            take_seed = base_seed + i * 37
            take_cfg = cfg + i * 0.1
            success = False
            best_audio = None

            # Retry up to 3 backup seeds on QC failure
            seeds_to_try = [take_seed, take_seed + 101, take_seed + 202, take_seed + 303]

            for s in seeds_to_try:
                if self._renderer is not None:
                    with MPS_LOCK:
                        audio, take_expected_dur, pauses = synthesize_vagdhenu_take(
                            self._renderer, verse, seed=s, nfe=nfe, cfg=take_cfg, speed=speed
                        )
                    middle = len(audio) / self.sr / 2
                    centers = [round((start + end) / 2, 3) for start, end in pauses]
                    split_sec = min(centers, key=lambda c: abs(c - middle), default=None)
                    breath_windows = pauses
                else:
                    audio, split_sec, breath_windows = synthesize_acoustic_master_take(
                        verse_text=raw_text,
                        kannada_text=kannada_text,
                        syllables=syllables,
                        meter=meter,
                        seed=s,
                        nfe=nfe,
                        cfg=take_cfg,
                        speed=speed,
                        sr=self.sr,
                    )
                    take_expected_dur, pauses = expected_dur, None

                # Run QC Gates
                qc_st, notes = run_qc_gates(
                    audio,
                    expected_dur=take_expected_dur,
                    sr=self.sr,
                    hemistich_split_sec=split_sec,
                    pauses=pauses,
                )

                if qc_st == QCStatus.PASS:
                    best_audio = audio
                    overall_qc = QCStatus.PASS
                    last_notes = notes
                    success = True
                    break
                else:
                    best_audio = audio
                    overall_qc = qc_st
                    last_notes = notes

            v_idx = verse.get("verse_index", 1)
            take_filename = f"v{v_idx:03d}_take_{i+1}.wav"
            take_path = out_dir / take_filename
            sf.write(str(take_path), best_audio, self.sr, subtype="PCM_16")
            take_paths.append(str(take_path))

        actual_duration = round(len(best_audio) / self.sr, 2) if best_audio is not None else expected_dur

        return {
            "take_paths": take_paths,
            "master_take_path": take_paths[0] if take_paths else None,
            "qc_status": overall_qc.value,
            "qc_notes": last_notes,
            "actual_duration_sec": actual_duration,
            "hemistich_split_sec": split_sec,
            "breath_windows_sec_json": json.dumps(breath_windows),
        }
