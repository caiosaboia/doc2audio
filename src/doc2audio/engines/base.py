"""Interface abstrata para motores TTS plugaveis."""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np

from doc2audio.config import VoiceProfile


class TTSEngine(ABC):
    """Contrato base para qualquer motor TTS local ou remoto."""

    name: str = "base"

    @abstractmethod
    def load(self) -> None:
        """Garante que os pesos do modelo estejam baixados e carregados em memoria."""

    @abstractmethod
    def list_voices(self) -> list[VoiceProfile]:
        """Retorna a lista de vozes suportadas pelo motor."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        voice: str,
        lang: str = "pt-br",
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        """Sintetiza um trecho de texto retornando (samples_float32, sample_rate)."""
