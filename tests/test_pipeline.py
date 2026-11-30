"""Testes unitarios e de integracao do pipeline doc2audio."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import numpy as np
from fastapi.testclient import TestClient

from doc2audio.config import KOKORO_VOICES, VoiceProfile
from doc2audio.engines.base import TTSEngine
from doc2audio.models import ConversionRequest, JobStatus, OutputFormat
from doc2audio.parsers import parse_document
from doc2audio.pipeline import ConversionPipeline
from doc2audio.processing.chunker import chunk_text_semantic
from doc2audio.processing.normalizer import normalize_text_for_tts
from doc2audio.web.app import app


class DummySineEngine(TTSEngine):
    """Motor TTS deterministico para testes rapidos sem download de pesos."""

    name = "dummy-sine"

    def __init__(self) -> None:
        self.calls = 0

    def load(self) -> None:
        pass

    def list_voices(self) -> list[VoiceProfile]:
        return list(KOKORO_VOICES)

    def synthesize(
        self,
        text: str,
        voice: str,
        lang: str = "pt-br",
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        self.calls += 1
        sr = 24000
        t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False, dtype=np.float32)
        samples = 0.2 * np.sin(2 * np.pi * 440.0 * t).astype(np.float32)
        return samples, sr


def test_normalizer_pt_br() -> None:
    raw = "O Dr. Silva comprou R$ 150,50 com 25% de des-\nconto na pag. 12."
    out = normalize_text_for_tts(raw, lang_code="pt-br", normalize_numbers=True)
    assert "Doutor" in out
    assert "cento e cinquenta reais e cinquenta centavos" in out
    assert "vinte e cinco por cento" in out
    assert "desconto" in out
    assert "pagina" in out


def test_chunker_respects_max_chars_and_pauses() -> None:
    text = (
        "Primeira frase curta do paragrafo um. Segunda frase um pouco maior para testar o limite.\n\n"
        "Segundo paragrafo independente com uma frase final."
    )
    chunks = chunk_text_semantic(text, max_chars=70)
    assert len(chunks) >= 3
    assert all(len(c.text) <= 70 for c in chunks)
    # Ultimo chunk de cada paragrafo tem pausa maior (550ms)
    assert chunks[-1].pause_after_ms == 550


def test_pdf_parser_strips_repeating_headers_and_page_numbers(tmp_path: Path) -> None:
    pdf_path = tmp_path / "relatorio.pdf"
    doc = pymupdf.open()
    for i in range(1, 5):
        page = doc.new_page()
        page.insert_text((72, 40), "RELATORIO ANUAL CONFIDENCIAL")
        page.insert_text(
            (72, 120),
            f"Este e o conteudo principal da pagina {i} em portugues para validacao do parser.",
        )
        page.insert_text((72, 760), f"{i}")
    doc.save(pdf_path)
    doc.close()

    parsed = parse_document(pdf_path)
    assert parsed.source_format == "pdf"
    assert parsed.detected_language == "pt-br"
    full_text = "\n".join(ch.text for ch in parsed.chapters)
    assert "RELATORIO ANUAL CONFIDENCIAL" not in full_text
    assert "conteudo principal da pagina 1" in full_text


def test_markdown_parser_splits_chapters(tmp_path: Path) -> None:
    md_path = tmp_path / "guia.md"
    md_path.write_text(
        "# Introducao\n\nBem-vindo ao guia completo em portugues.\n\n"
        "# Capitulo Dois\n\nAqui explicamos os detalhes tecnicos.\n\n```python\nprint('oi')\n```\n",
        encoding="utf-8",
    )
    parsed = parse_document(md_path)
    assert len(parsed.chapters) == 2
    assert parsed.chapters[0].title == "Introducao"
    assert parsed.chapters[1].title == "Capitulo Dois"
    assert "Bloco de codigo omitido" in parsed.chapters[1].text


def test_pipeline_end_to_end_m4b_and_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    txt_path = tmp_path / "livro.txt"
    txt_path.write_text(
        "Capitulo 1\n\nEra uma vez um teste automatizado em portugues.\n\n"
        "Capitulo 2\n\nE o segundo capitulo tambem funcionou perfeitamente.\n",
        encoding="utf-8",
    )

    engine = DummySineEngine()
    pipeline = ConversionPipeline(engine=engine)
    out_m4b = tmp_path / "saida.m4b"
    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.M4B,
        engine="dummy-sine",
    )

    state1 = pipeline.run(txt_path, req, output_path=out_m4b, job_id="t1")
    assert state1.status == JobStatus.COMPLETED
    assert out_m4b.exists() and out_m4b.stat().st_size > 1000
    assert state1.total_chapters == 2
    calls_after_first = engine.calls
    assert calls_after_first >= 2

    # Segunda execucao com mesmo texto deve usar 100% cache (0 novas chamadas ao engine)
    out_mp3 = tmp_path / "saida.mp3"
    req_mp3 = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.MP3,
        engine="dummy-sine",
    )
    state2 = pipeline.run(txt_path, req_mp3, output_path=out_mp3, job_id="t2")
    assert state2.status == JobStatus.COMPLETED
    assert out_mp3.exists() and out_mp3.stat().st_size > 1000
    assert engine.calls == calls_after_first


def test_web_api_health_and_voices() -> None:
    client = TestClient(app)
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_voices = client.get("/api/voices")
    assert r_voices.status_code == 200
    voices = r_voices.json()
    assert any(v["id"] == "pf_dora" for v in voices)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "doc2audio" in r_home.text


def test_book_subfolder_and_ordered_chapters(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    custom_out = tmp_path / "MeusAudiobooks"

    txt_path = tmp_path / "Dom_Casmurro.txt"
    txt_path.write_text(
        "Capitulo 1\n\nPrimeiro capitulo de teste em portugues.\n\n"
        "Capitulo 2\n\nSegundo capitulo de teste em portugues.\n",
        encoding="utf-8",
    )

    engine = DummySineEngine()
    pipeline = ConversionPipeline(engine=engine)
    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.MP3,
        engine="dummy-sine",
        output_dir=str(custom_out),
        export_chapter_files=True,
    )

    state = pipeline.run(txt_path, req, job_id="book1")
    assert state.status == JobStatus.COMPLETED
    book_folder = Path(state.output_dir)
    assert book_folder == (custom_out / "Dom_Casmurro").resolve()
    assert (book_folder / "Dom_Casmurro.mp3").exists()
    assert len(state.chapter_files) == 2
    names = sorted(Path(p).name for p in state.chapter_files)
    assert names[0].startswith("01 - ")
    assert names[1].startswith("02 - ")
    assert all(Path(p).exists() for p in state.chapter_files)


def test_settings_and_storage_cleanup_api(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    client = TestClient(app)

    new_dir = tmp_path / "DestinoCustom"
    r_put = client.put("/api/settings", json={"output_dir": str(new_dir)})
    assert r_put.status_code == 200
    assert Path(r_put.json()["output_dir"]) == new_dir.resolve()

    # Cria arquivo fake no cache e limpa via endpoint
    cache_file = tmp_path / "home" / "cache" / "dummy.wav"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_bytes(b"12345")

    r_clear = client.delete("/api/storage/cache")
    assert r_clear.status_code == 200
    assert r_clear.json()["removed_files"] >= 1
    assert not cache_file.exists()


def test_pipeline_pause_and_resume_uses_cache(tmp_path: Path, monkeypatch) -> None:
    import threading

    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    txt_path = tmp_path / "pausa_teste.txt"
    txt_path.write_text(
        "Capitulo 1\n\nPrimeiro paragrafo longo o suficiente para gerar chunk um.\n\n"
        "Segundo paragrafo independente para gerar chunk dois.\n\n"
        "Terceiro paragrafo independente para gerar chunk tres.\n",
        encoding="utf-8",
    )

    engine = DummySineEngine()
    pipeline = ConversionPipeline(engine=engine)
    cancel_event = threading.Event()

    def _pause_after_first(state) -> None:
        if state.completed_chunks >= 1:
            cancel_event.set()

    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.MP3,
        engine="dummy-sine",
        output_dir=str(tmp_path / "out"),
    )

    paused_state = pipeline.run(
        txt_path,
        req,
        job_id="pause1",
        on_progress=_pause_after_first,
        cancel_event=cancel_event,
    )
    assert paused_state.status == JobStatus.PAUSED
    assert paused_state.completed_chunks == 1
    assert engine.calls == 1

    # Retoma sem cancelar: o primeiro chunk vem do cache (apenas os 2 restantes sao sintetizados)
    resumed_state = pipeline.run(txt_path, req, job_id="pause1")
    assert resumed_state.status == JobStatus.COMPLETED
    assert engine.calls == 3
    assert Path(resumed_state.output_file).exists()
