"""Motor TTS Kokoro-82M v1.0 via ONNX Runtime (100% local em CPU com download automatico)."""

from __future__ import annotations

import threading
import urllib.request
from pathlib import Path

import espeakng_loader
import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from kokoro_onnx import Kokoro
from kokoro_onnx.config import EspeakConfig
from kokoro_onnx.session import resolve_providers

from doc2audio.config import KOKORO_VOICES, VOICE_MAP, VoiceProfile, get_models_dir
from doc2audio.engines.base import TTSEngine


_HF_REPOS: tuple[tuple[str, str, str], ...] = (
    # (repo_id, model_filename, voices_filename)
    ("leonelhs/kokoro-thewh1teagle", "kokoro-v1.0.onnx", "voices-v1.0.bin"),
)

_GITHUB_FALLBACK_URLS: dict[str, str] = {
    "kokoro-v1.0.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
    ),
    "voices-v1.0.bin": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
    ),
}

_LANG_NORMALIZATION: dict[str, str] = {
    "pt": "pt-br",
    "pt_br": "pt-br",
    "pt-br": "pt-br",
    "en": "en-us",
    "en_us": "en-us",
    "en-us": "en-us",
    "en_gb": "en-gb",
    "en-gb": "en-gb",
    "es": "es",
    "fr": "fr-fr",
    "fr-fr": "fr-fr",
    "it": "it",
}


def _download_url(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(dest)


def ensure_kokoro_weights(models_dir: Path | None = None) -> tuple[Path, Path]:
    """Garante a presenca de kokoro-v1.0.onnx e voices-v1.0.bin localmente."""
    target_dir = (models_dir or get_models_dir()) / "kokoro-v1.0"
    target_dir.mkdir(parents=True, exist_ok=True)

    model_path = target_dir / "kokoro-v1.0.onnx"
    voices_path = target_dir / "voices-v1.0.bin"

    if model_path.exists() and voices_path.exists():
        return model_path, voices_path

    # Tenta primeiro via Hugging Face Hub
    for repo_id, model_file, voices_file in _HF_REPOS:
        try:
            if not model_path.exists():
                downloaded_model = hf_hub_download(
                    repo_id=repo_id,
                    filename=model_file,
                    local_dir=str(target_dir),
                )
                model_path = Path(downloaded_model)
            if not voices_path.exists():
                downloaded_voices = hf_hub_download(
                    repo_id=repo_id,
                    filename=voices_file,
                    local_dir=str(target_dir),
                )
                voices_path = Path(downloaded_voices)
            if model_path.exists() and voices_path.exists():
                return model_path, voices_path
        except Exception:
            continue

    # Fallback para release oficial do kokoro-onnx no GitHub
    if not model_path.exists():
        _download_url(_GITHUB_FALLBACK_URLS["kokoro-v1.0.onnx"], model_path)
    if not voices_path.exists():
        _download_url(_GITHUB_FALLBACK_URLS["voices-v1.0.bin"], voices_path)

    return model_path, voices_path


class KokoroONNXEngine(TTSEngine):
    """Implementacao local em CPU do Kokoro-82M v1.0 usando ONNX Runtime."""

    name = "kokoro-onnx"

    def __init__(
        self,
        models_dir: Path | None = None,
        intra_op_threads: int | None = None,
    ) -> None:
        self._models_dir = models_dir
        self._intra_op_threads = intra_op_threads
        self._kokoro: Kokoro | None = None
        self._lock = threading.Lock()

    def load(self) -> None:
        if self._kokoro is not None:
            return
        with self._lock:
            if self._kokoro is not None:
                return
            model_path, voices_path = ensure_kokoro_weights(self._models_dir)
            espeak_cfg = EspeakConfig(
                lib_path=espeakng_loader.get_library_path(),
                data_path=espeakng_loader.get_data_path(),
            )
            if self._intra_op_threads is not None and self._intra_op_threads > 0:
                sess_options = ort.SessionOptions()
                sess_options.intra_op_num_threads = int(self._intra_op_threads)
                sess_options.inter_op_num_threads = 1
                session = ort.InferenceSession(
                    str(model_path),
                    sess_options=sess_options,
                    providers=resolve_providers(),
                )
                self._kokoro = Kokoro.from_session(
                    session=session,
                    voices_path=str(voices_path),
                    espeak_config=espeak_cfg,
                )
            else:
                self._kokoro = Kokoro(
                    str(model_path),
                    str(voices_path),
                    espeak_config=espeak_cfg,
                )

    def list_voices(self) -> list[VoiceProfile]:
        return list(KOKORO_VOICES)

    def synthesize(
        self,
        text: str,
        voice: str = "pf_dora",
        lang: str = "pt-br",
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        self.load()
        assert self._kokoro is not None

        resolved_voice = voice if voice in VOICE_MAP else "pf_dora"
        resolved_lang = _LANG_NORMALIZATION.get(lang.lower(), VOICE_MAP[resolved_voice].lang_code)

        samples, sample_rate = self._kokoro.create(
            text=text,
            voice=resolved_voice,
            speed=float(speed),
            lang=resolved_lang,
            trim=True,
        )
        return np.asarray(samples, dtype=np.float32), int(sample_rate)
