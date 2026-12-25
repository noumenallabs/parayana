"""Vāgdhenu Goṣṭhī Studio — Seed-VC voice conversion.

Turns one chanted take into another person's voice and keeps its melody and timing.
The pitch is never shifted: Seed-VC follows the take's own F0 (`f0_condition=True`,
`auto_f0_adjust=False`, `semi_tone_shift=0`), so every voice stays in unison.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import librosa
import numpy as np
import torch
import torchaudio

from config import (
    DEVICE,
    MPS_LOCK,
    SAMPLE_RATE_SEEDVC,
    SEEDVC_CAMPPLUS_WEIGHTS,
    SEEDVC_CONFIG,
    SEEDVC_DIR,
    SEEDVC_DIT_WEIGHTS,
    SEEDVC_RMVPE_WEIGHTS,
    SEEDVC_STEPS,
    TONIC_CSHARP3_HZ,
)

CFG_RATE = 0.7
# Seed-VC sees 30 seconds at a time, shared by the voice sample and the chant.
MAX_REFERENCE_SEC = 12.0
MAX_SEGMENT_SEC = 17.0
MEL_BINS = 128


class VoiceConversionError(RuntimeError):
    """Voices cannot be converted. The message is written for the person using the studio."""


def missing_seedvc_files() -> List[Path]:
    """Lists the Seed-VC files that are absent, or too small to be the real download."""
    minimum_bytes = {
        SEEDVC_DIT_WEIGHTS: 100_000_000,
        SEEDVC_RMVPE_WEIGHTS: 100_000_000,
        SEEDVC_CAMPPLUS_WEIGHTS: 1_000_000,
        SEEDVC_CONFIG: 1,
        SEEDVC_DIR / "modules" / "commons.py": 1,
    }
    return [p for p, size in minimum_bytes.items() if not p.exists() or p.stat().st_size < size]


def require_seedvc() -> None:
    """Raises VoiceConversionError if Seed-VC is not installed."""
    missing = missing_seedvc_files()
    if missing:
        names = ", ".join(p.name for p in missing)
        raise VoiceConversionError(
            f"The five-voice conversion is not installed (missing: {names}). "
            "Run `make setup`, then restart the studio."
        )


def is_real_voice(voice: Dict[str, torch.Tensor]) -> bool:
    """Tells a voice made by Seed-VC from the stand-in data that older versions saved."""
    return voice["mel2"].shape[1] == MEL_BINS


class SeedVC:
    """Holds the Seed-VC models in memory. Use `SeedVC.shared()` to load them once."""

    _shared: Optional["SeedVC"] = None

    @classmethod
    def shared(cls) -> "SeedVC":
        with MPS_LOCK:
            if cls._shared is None:
                require_seedvc()
                try:
                    cls._shared = cls()
                except Exception as e:
                    raise VoiceConversionError(f"Seed-VC could not be loaded: {e}") from e
                print(f"Seed-VC loaded on {DEVICE}.")
        return cls._shared

    def __init__(self) -> None:
        import yaml
        from modules.audio import mel_spectrogram
        from modules.bigvgan import bigvgan
        from modules.campplus.DTDNN import CAMPPlus
        from modules.commons import build_model, load_checkpoint, recursive_munch
        from modules.rmvpe import RMVPE
        from transformers import AutoFeatureExtractor, WhisperModel

        self.device = DEVICE
        self.sr = SAMPLE_RATE_SEEDVC
        settings = yaml.safe_load(SEEDVC_CONFIG.read_text())
        params = recursive_munch(settings["model_params"])
        params.dit_type = "DiT"

        self.model = build_model(params, stage="DiT")
        load_checkpoint(self.model, None, str(SEEDVC_DIT_WEIGHTS), load_only_params=True)
        for part in self.model.values():
            part.eval().to(self.device)
        self.model.cfm.estimator.setup_caches(max_batch_size=1, max_seq_length=8192)

        self.speaker = CAMPPlus(feat_dim=80, embedding_size=192)
        self.speaker.load_state_dict(
            torch.load(SEEDVC_CAMPPLUS_WEIGHTS, map_location="cpu", weights_only=True)
        )
        self.speaker.eval().to(self.device)

        self.vocoder = bigvgan.BigVGAN.from_pretrained(params.vocoder.name, use_cuda_kernel=False)
        self.vocoder.remove_weight_norm()
        self.vocoder.eval().to(self.device)

        # float32 throughout: half precision produces NaN on Apple GPUs
        whisper = params.speech_tokenizer.name
        self.whisper = WhisperModel.from_pretrained(whisper).encoder.eval().to(self.device)
        self.features = AutoFeatureExtractor.from_pretrained(whisper)
        self.pitch = RMVPE(str(SEEDVC_RMVPE_WEIGHTS), is_half=False, device=self.device)

        spect = settings["preprocess_params"]["spect_params"]
        self.mel = lambda wave: mel_spectrogram(
            wave,
            n_fft=spect["n_fft"],
            win_size=spect["win_length"],
            hop_size=spect["hop_length"],
            num_mels=spect["n_mels"],
            sampling_rate=self.sr,
            fmin=0,
            fmax=None,
            center=False,
        )

    def _analyse(self, audio: np.ndarray):
        """Returns the waveform at 44.1 and 16 kHz, its speech content and its F0."""
        wave = torch.from_numpy(audio.astype(np.float32))[None].to(self.device)
        wave_16k = torchaudio.functional.resample(wave, self.sr, 16000)
        inputs = self.features(
            wave_16k[0].cpu().numpy(), sampling_rate=16000, return_tensors="pt"
        ).input_features.to(self.device)
        content = self.whisper(inputs).last_hidden_state[:, : wave_16k.shape[-1] // 320 + 1]
        f0 = torch.from_numpy(self.pitch.infer_from_audio(wave_16k[0], thred=0.03))
        return wave, wave_16k, content, f0.float()[None].to(self.device)

    @torch.no_grad()
    def embed(self, wave_16k: torch.Tensor) -> torch.Tensor:
        """Returns the 192-number CAMPPlus speaker embedding of a 16 kHz waveform."""
        bands = torchaudio.compliance.kaldi.fbank(
            wave_16k, num_mel_bins=80, dither=0, sample_frequency=16000
        )
        return self.speaker((bands - bands.mean(dim=0, keepdim=True))[None])

    @torch.no_grad()
    def encode_voice(self, audio: np.ndarray) -> Dict[str, torch.Tensor]:
        """Prepares a 44.1 kHz voice sample for `convert`."""
        audio = audio[: int(MAX_REFERENCE_SEC * self.sr)]
        with MPS_LOCK:
            wave, wave_16k, content, f0 = self._analyse(audio)
            voiced = f0 > 1
            if voiced.any():
                f0 = f0 * TONIC_CSHARP3_HZ / f0[voiced].median()
            return {
                # clone: a slice would save Whisper's whole 30-second buffer
                "S_ori": content.clone().cpu(),
                "mel2": self.mel(wave).cpu(),
                "F0_ori": f0.cpu(),
                "style2": self.embed(wave_16k).cpu(),
            }

    @torch.no_grad()
    def convert(
        self, audio: np.ndarray, voice: Dict[str, torch.Tensor], seed: int, steps: int = SEEDVC_STEPS
    ) -> np.ndarray:
        """Chants 44.1 kHz `audio` in `voice`. The result has the same length."""
        if len(audio) > MAX_SEGMENT_SEC * self.sr:
            cut = self._quietest_point(audio)
            return np.concatenate(
                [self.convert(part, voice, seed, steps) for part in (audio[:cut], audio[cut:])]
            )

        with MPS_LOCK:
            torch.manual_seed(seed)
            wave, _, content, f0 = self._analyse(audio)
            target_len = torch.LongTensor([self.mel(wave).shape[2]]).to(self.device)
            style = voice["style2"].to(self.device)
            prompt_mel = voice["mel2"].to(self.device)
            prompt_len = torch.LongTensor([prompt_mel.shape[2]]).to(self.device)

            regulate = self.model.length_regulator
            chant = regulate(content, ylens=target_len, n_quantizers=3, f0=f0)[0]
            prompt = regulate(
                voice["S_ori"].to(self.device),
                ylens=prompt_len,
                n_quantizers=3,
                f0=voice["F0_ori"].to(self.device),
            )[0]
            condition = torch.cat([prompt, chant], dim=1)
            mel = self.model.cfm.inference(
                condition,
                torch.LongTensor([condition.shape[1]]).to(self.device),
                prompt_mel,
                style,
                None,
                steps,
                inference_cfg_rate=CFG_RATE,
            )[:, :, prompt_mel.shape[2] :]
            out = self.vocoder(mel.float()).squeeze().cpu().numpy()
        return librosa.util.fix_length(out, size=len(audio))

    def _quietest_point(self, audio: np.ndarray) -> int:
        """Finds the quietest moment in the middle third, so a cut falls between words."""
        window = int(0.05 * self.sr)
        start, stop = len(audio) // 3, 2 * len(audio) // 3
        starts = range(start, stop, window)
        return min(starts, key=lambda i: float(np.sum(audio[i : i + window] ** 2))) + window // 2
