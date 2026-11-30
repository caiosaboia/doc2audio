"""Motores TTS plugaveis (arquitetura extensivel para modelos open-source do Hugging Face)."""

from doc2audio.engines.base import TTSEngine
from doc2audio.engines.kokoro_engine import KokoroONNXEngine

ENGINE_REGISTRY: dict[str, type[TTSEngine]] = {
    "kokoro-onnx": KokoroONNXEngine,
}


def get_engine(name: str = "kokoro-onnx", **kwargs: object) -> TTSEngine:
    cls = ENGINE_REGISTRY.get(name)
    if cls is None:
        available = ", ".join(sorted(ENGINE_REGISTRY))
        raise ValueError(f"Motor TTS desconhecido: '{name}'. Disponiveis: {available}")
    return cls(**kwargs)


__all__ = ["TTSEngine", "KokoroONNXEngine", "ENGINE_REGISTRY", "get_engine"]
