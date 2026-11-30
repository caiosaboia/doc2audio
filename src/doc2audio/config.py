"""Configuracoes centrais, diretorios e catalogo de vozes do doc2audio."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class VoiceProfile:
    id: str
    name: str
    language: str
    lang_code: str
    gender: str
    engine: str = "kokoro-onnx"


# Catalogo de vozes nativas do Kokoro-82M v1.0
KOKORO_VOICES: tuple[VoiceProfile, ...] = (
    # Portugues (Brasil)
    VoiceProfile("pf_dora", "Dora (PT-BR Feminina)", "Portugues (BR)", "pt-br", "F"),
    VoiceProfile("pm_alex", "Alex (PT-BR Masculina)", "Portugues (BR)", "pt-br", "M"),
    VoiceProfile("pm_santa", "Santa (PT-BR Grave)", "Portugues (BR)", "pt-br", "M"),
    # Ingles (EUA)
    VoiceProfile("af_heart", "Heart (EN-US Feminina)", "English (US)", "en-us", "F"),
    VoiceProfile("af_bella", "Bella (EN-US Feminina)", "English (US)", "en-us", "F"),
    VoiceProfile("af_sky", "Sky (EN-US Feminina)", "English (US)", "en-us", "F"),
    VoiceProfile("am_michael", "Michael (EN-US Masculina)", "English (US)", "en-us", "M"),
    VoiceProfile("am_adam", "Adam (EN-US Masculina)", "English (US)", "en-us", "M"),
    # Ingles (Reino Unido)
    VoiceProfile("bf_emma", "Emma (EN-GB Feminina)", "English (UK)", "en-gb", "F"),
    VoiceProfile("bm_george", "George (EN-GB Masculina)", "English (UK)", "en-gb", "M"),
    # Espanhol
    VoiceProfile("ef_dora", "Dora (ES Feminina)", "Espanol", "es", "F"),
    VoiceProfile("em_alex", "Alex (ES Masculina)", "Espanol", "es", "M"),
    # Frances
    VoiceProfile("ff_siwis", "Siwis (FR Feminina)", "Francais", "fr-fr", "F"),
    # Italiano
    VoiceProfile("if_sara", "Sara (IT Feminina)", "Italiano", "it", "F"),
    VoiceProfile("im_nicola", "Nicola (IT Masculina)", "Italiano", "it", "M"),
)

DEFAULT_VOICE_BY_LANG: dict[str, str] = {
    "pt": "pf_dora",
    "pt-br": "pf_dora",
    "en": "af_heart",
    "en-us": "af_heart",
    "en-gb": "bf_emma",
    "es": "ef_dora",
    "fr": "ff_siwis",
    "fr-fr": "ff_siwis",
    "it": "if_sara",
}

VOICE_MAP: dict[str, VoiceProfile] = {v.id: v for v in KOKORO_VOICES}


def get_app_data_dir() -> Path:
    custom = os.environ.get("DOC2AUDIO_HOME")
    if custom:
        base = Path(custom)
    else:
        base = Path.home() / ".doc2audio"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_models_dir() -> Path:
    d = get_app_data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_cache_dir() -> Path:
    d = get_app_data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_jobs_dir() -> Path:
    d = get_app_data_dir() / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_settings_file() -> Path:
    return get_app_data_dir() / "settings.json"


def load_settings() -> dict[str, str]:
    path = get_settings_file()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
    return {}


def save_settings(updates: dict[str, str]) -> dict[str, str]:
    current = load_settings()
    current.update(updates)
    path = get_settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def get_outputs_dir() -> Path:
    settings = load_settings()
    custom = settings.get("output_dir", "").strip()
    if custom:
        d = Path(custom).expanduser()
    else:
        d = get_app_data_dir() / "outputs"
    d.mkdir(parents=True, exist_ok=True)
    return d
