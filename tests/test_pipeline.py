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


def test_resolve_worker_count_auto_and_explicit(tmp_path: Path, monkeypatch) -> None:
    import pytest
    from pydantic import ValidationError

    from doc2audio import pipeline as pipeline_mod
    from doc2audio.pipeline import resolve_worker_count

    # Capitulo unico sempre executa com 1 worker (sem overhead de pool)
    assert resolve_worker_count(None, num_chapters=1, cpu_count=16) == 1
    assert resolve_worker_count(8, num_chapters=1, cpu_count=16) == 1

    # Auto-tuning: min(4, max(1, cpu_count // 4)) limitado pelo numero de capitulos
    assert resolve_worker_count(None, num_chapters=10, cpu_count=16) == 4
    assert resolve_worker_count(None, num_chapters=2, cpu_count=16) == 2
    assert resolve_worker_count(None, num_chapters=10, cpu_count=8) == 2
    assert resolve_worker_count(None, num_chapters=10, cpu_count=2) == 1
    assert resolve_worker_count(None, num_chapters=10, cpu_count=32) == 4

    # Explicito respeita teto de capitulos
    assert resolve_worker_count(6, num_chapters=4, cpu_count=16) == 4
    assert resolve_worker_count(6, num_chapters=10, cpu_count=16) == 6
    assert resolve_worker_count(1, num_chapters=10, cpu_count=16) == 1

    # Validacao de limites no ConversionRequest (1..16)
    assert ConversionRequest(max_workers=None).max_workers is None
    assert ConversionRequest(max_workers=1).max_workers == 1
    assert ConversionRequest(max_workers=16).max_workers == 16
    with pytest.raises(ValidationError):
        ConversionRequest(max_workers=0)
    with pytest.raises(ValidationError):
        ConversionRequest(max_workers=17)

    # PAR-02 AC 1: documento de 1 capitulo (mesmo com max_workers=8) e multi-capitulo com max_workers=1
    # nao devem instanciar ProcessPoolExecutor nem ThreadPoolExecutor
    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))

    def _forbid_pool(*args, **kwargs):
        raise AssertionError("Nenhum pool deve ser instanciado quando effective_workers == 1")

    monkeypatch.setattr(pipeline_mod, "ProcessPoolExecutor", _forbid_pool)
    monkeypatch.setattr(pipeline_mod, "ThreadPoolExecutor", _forbid_pool)

    one_ch = tmp_path / "unico.txt"
    one_ch.write_text("Apenas um capitulo simples em portugues.", encoding="utf-8")
    st1 = ConversionPipeline(engine=DummySineEngine()).run(
        one_ch,
        ConversionRequest(
            voice="pf_dora",
            output_format=OutputFormat.WAV,
            engine="dummy-sine",
            output_dir=str(tmp_path / "out1"),
            max_workers=8,
        ),
        job_id="one1",
    )
    assert st1.status == JobStatus.COMPLETED and st1.total_chapters == 1

    two_ch = tmp_path / "dois.txt"
    two_ch.write_text("Capitulo 1\n\nPrimeiro.\n\nCapitulo 2\n\nSegundo.\n", encoding="utf-8")
    st2 = ConversionPipeline(engine=DummySineEngine()).run(
        two_ch,
        ConversionRequest(
            voice="pf_dora",
            output_format=OutputFormat.WAV,
            engine="dummy-sine",
            output_dir=str(tmp_path / "out2"),
            export_chapter_files=True,
            max_workers=1,
        ),
        job_id="two1",
    )
    assert st2.status == JobStatus.COMPLETED and st2.total_chapters == 2


def test_kokoro_engine_custom_intra_op_threads(tmp_path: Path, monkeypatch) -> None:
    from concurrent.futures import Future

    from doc2audio import pipeline as pipeline_mod
    from doc2audio.engines import kokoro_engine

    captured: dict[str, object] = {}
    fake_model = tmp_path / "kokoro-v1.0.onnx"
    fake_voices = tmp_path / "voices-v1.0.bin"
    fake_model.write_bytes(b"fake")
    fake_voices.write_bytes(b"fake")

    monkeypatch.setattr(
        kokoro_engine,
        "ensure_kokoro_weights",
        lambda models_dir=None: (fake_model, fake_voices),
    )
    monkeypatch.setattr(kokoro_engine, "resolve_providers", lambda: ["CPUExecutionProvider"])

    class FakeSession:
        def __init__(self, model_path, sess_options=None, providers=None):
            captured["model_path"] = model_path
            captured["intra_op_num_threads"] = sess_options.intra_op_num_threads
            captured["inter_op_num_threads"] = sess_options.inter_op_num_threads
            captured["providers"] = providers

    def fake_from_session(session, voices_path, espeak_config=None):
        captured["from_session_called"] = True
        captured["voices_path"] = voices_path
        return object()

    monkeypatch.setattr(kokoro_engine.ort, "InferenceSession", FakeSession)
    monkeypatch.setattr(kokoro_engine.Kokoro, "from_session", staticmethod(fake_from_session))

    engine = kokoro_engine.KokoroONNXEngine(models_dir=tmp_path, intra_op_threads=4)
    engine.load()

    assert captured["from_session_called"] is True
    assert captured["intra_op_num_threads"] == 4
    assert captured["inter_op_num_threads"] == 1
    assert captured["providers"] == ["CPUExecutionProvider"]

    # PAR-03 AC 1: valida despacho de ProcessPoolExecutor com intra_op_threads = max(1, cpu_count // effective_workers)
    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(pipeline_mod.os, "cpu_count", lambda: 12)
    monkeypatch.setattr(
        pipeline_mod,
        "ensure_kokoro_weights",
        lambda models_dir=None: (fake_model, fake_voices),
    )

    pool_capture: dict[str, object] = {}

    class FakeProcessPool:
        def __init__(self, max_workers=None, initializer=None, initargs=()):
            pool_capture["max_workers"] = max_workers
            pool_capture["initializer"] = initializer
            pool_capture["initargs"] = initargs

        def __enter__(self):
            pipeline_mod._WORKER_ENGINE = DummySineEngine()
            return self

        def __exit__(self, exc_type, exc, tb):
            pipeline_mod._WORKER_ENGINE = None
            return False

        def submit(self, fn, *args, **kwargs):
            fut: Future = Future()
            fut.set_result(fn(*args, **kwargs))
            return fut

    monkeypatch.setattr(pipeline_mod, "ProcessPoolExecutor", FakeProcessPool)

    md_path = tmp_path / "proc_test.md"
    md_path.write_text(
        "# Cap 1\n\nPrimeiro texto em portugues.\n\n"
        "# Cap 2\n\nSegundo texto em portugues.\n\n"
        "# Cap 3\n\nTerceiro texto em portugues.\n",
        encoding="utf-8",
    )
    st = ConversionPipeline().run(
        md_path,
        ConversionRequest(
            voice="pf_dora",
            output_format=OutputFormat.WAV,
            engine="kokoro-onnx",
            output_dir=str(tmp_path / "out_proc"),
            export_chapter_files=False,
            max_workers=3,
        ),
        job_id="proc1",
    )
    assert st.status == JobStatus.COMPLETED
    assert st.total_chapters == 3
    assert st.completed_chunks == st.total_chunks
    assert st.progress_percent == 100.0
    assert pool_capture["max_workers"] == 3
    assert pool_capture["initializer"] is pipeline_mod._init_kokoro_worker
    assert pool_capture["initargs"][0] == 4  # 12 // 3


def test_parallel_chapters_thread_mode_preserves_order_and_concurrent_execution(
    tmp_path: Path, monkeypatch
) -> None:
    import threading
    import time

    from doc2audio import pipeline as pipeline_mod

    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    txt_path = tmp_path / "livro_paralelo.txt"
    txt_path.write_text(
        "Capitulo 1\n\nTexto exclusivo do primeiro capitulo em portugues.\n\n"
        "Capitulo 2\n\nTexto exclusivo do segundo capitulo em portugues.\n\n"
        "Capitulo 3\n\nTexto exclusivo do terceiro capitulo em portugues.\n",
        encoding="utf-8",
    )

    synth_barrier = threading.Barrier(3, timeout=5.0)
    export_barrier = threading.Barrier(3, timeout=5.0)
    packaged_indices: list[int] = []

    class BarrierOutOfOrderEngine(DummySineEngine):
        def synthesize(self, text: str, voice: str, lang: str = "pt-br", speed: float = 1.0):
            # Prova execucao concorrente real na sintese
            synth_barrier.wait()
            if "primeiro" in text:
                time.sleep(0.12)
            elif "segundo" in text:
                time.sleep(0.06)
            return super().synthesize(text, voice, lang, speed)

    orig_package = pipeline_mod.package_audiobook
    orig_export = pipeline_mod.export_single_chapter

    def _spy_package(*, chapters, **kwargs):
        packaged_indices.extend(c.index for c in chapters)
        return orig_package(chapters=chapters, **kwargs)

    def _barrier_export(*args, **kwargs):
        # Prova execucao concorrente real na exportacao individual de capitulos (PAR-07)
        export_barrier.wait()
        return orig_export(*args, **kwargs)

    monkeypatch.setattr(pipeline_mod, "package_audiobook", _spy_package)
    monkeypatch.setattr(pipeline_mod, "export_single_chapter", _barrier_export)

    engine = BarrierOutOfOrderEngine()
    pipeline = ConversionPipeline(engine=engine)
    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.MP3,
        engine="dummy-sine",
        output_dir=str(tmp_path / "out"),
        export_chapter_files=True,
        max_workers=3,
    )

    state = pipeline.run(txt_path, req, job_id="par1")
    assert state.status == JobStatus.COMPLETED
    assert state.total_chapters == 3
    assert state.completed_chunks == state.total_chunks
    assert state.progress_percent == 100.0
    assert all(ch.audio_ready and ch.completed_chunks == ch.total_chunks for ch in state.chapters)
    assert [ch.index for ch in state.chapters] == [1, 2, 3]
    assert packaged_indices == [1, 2, 3]
    assert len(state.chapter_files) == 3
    file_names = [Path(p).name for p in state.chapter_files]
    assert file_names[0].startswith("01 - ")
    assert file_names[1].startswith("02 - ")
    assert file_names[2].startswith("03 - ")
    assert all(Path(p).exists() for p in state.chapter_files)
    assert Path(state.output_file).exists()


def test_parallel_cache_write_is_race_free(tmp_path: Path, monkeypatch) -> None:
    import threading

    import soundfile as sf

    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    txt_path = tmp_path / "cache_race.txt"
    same_body = "Mesmo texto repetido em varios capitulos simultaneos."
    txt_path.write_text(
        f"Capitulo 1\n\n{same_body}\n\n"
        f"Capitulo 2\n\n{same_body}\n\n"
        f"Capitulo 3\n\n{same_body}\n\n"
        f"Capitulo 4\n\n{same_body}\n",
        encoding="utf-8",
    )

    barrier = threading.Barrier(4, timeout=5.0)

    class SimultaneousSameKeyEngine(DummySineEngine):
        def synthesize(self, text: str, voice: str, lang: str = "pt-br", speed: float = 1.0):
            barrier.wait()
            return super().synthesize(text, voice, lang, speed)

    pipeline = ConversionPipeline(engine=SimultaneousSameKeyEngine())
    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.WAV,
        engine="dummy-sine",
        output_dir=str(tmp_path / "out"),
        export_chapter_files=False,
        max_workers=4,
    )

    state = pipeline.run(txt_path, req, job_id="race1")
    assert state.status == JobStatus.COMPLETED
    cache_dir = tmp_path / "home" / "cache"
    tmp_leftovers = list(cache_dir.glob("*.tmp.wav"))
    assert tmp_leftovers == []
    wav_files = list(cache_dir.glob("*.wav"))
    assert len(wav_files) == 1
    data, sr = sf.read(str(wav_files[0]))
    assert sr == 24000 and len(data) > 0


def test_parallel_pause_and_resume_reuses_cache(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time

    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    txt_path = tmp_path / "pausa_paralela.txt"
    txt_path.write_text(
        "Capitulo 1\n\nParagrafo um do capitulo um.\n\nParagrafo dois do capitulo um.\n\n"
        "Capitulo 2\n\nParagrafo um do capitulo dois.\n\nParagrafo dois do capitulo dois.\n\n"
        "Capitulo 3\n\nParagrafo um do capitulo tres.\n\nParagrafo dois do capitulo tres.\n\n"
        "Capitulo 4\n\nParagrafo um do capitulo quatro.\n\nParagrafo dois do capitulo quatro.\n",
        encoding="utf-8",
    )

    class ThreadSafeSlowEngine(DummySineEngine):
        def __init__(self) -> None:
            super().__init__()
            self._lock = threading.Lock()

        def synthesize(self, text: str, voice: str, lang: str = "pt-br", speed: float = 1.0):
            time.sleep(0.04)
            with self._lock:
                return super().synthesize(text, voice, lang, speed)

    engine = ThreadSafeSlowEngine()
    pipeline = ConversionPipeline(engine=engine)
    cancel_event = threading.Event()

    def _pause_soon(state) -> None:
        if state.completed_chunks >= 2:
            cancel_event.set()

    req = ConversionRequest(
        voice="pf_dora",
        output_format=OutputFormat.MP3,
        engine="dummy-sine",
        output_dir=str(tmp_path / "out"),
        max_workers=2,
    )

    paused_state = pipeline.run(
        txt_path,
        req,
        job_id="parpause1",
        on_progress=_pause_soon,
        cancel_event=cancel_event,
    )
    assert paused_state.status == JobStatus.PAUSED
    assert paused_state.error is None
    assert 2 <= engine.calls < paused_state.total_chunks

    # Retoma sem cancelar: chunks ja no cache nao sao re-sintetizados
    resumed_state = pipeline.run(txt_path, req, job_id="parpause1")
    assert resumed_state.status == JobStatus.COMPLETED
    assert engine.calls == resumed_state.total_chunks
    assert Path(resumed_state.output_file).exists()


def test_cli_and_web_api_accept_max_workers(tmp_path: Path, monkeypatch) -> None:
    import os

    from typer.testing import CliRunner

    from doc2audio import cli as cli_mod
    from doc2audio.models import JobState
    from doc2audio.pipeline import resolve_worker_count
    from doc2audio.web import app as web_module

    monkeypatch.setenv("DOC2AUDIO_HOME", str(tmp_path / "home"))
    client = TestClient(app)

    r_settings = client.get("/api/settings")
    assert r_settings.status_code == 200
    settings = r_settings.json()
    expected_cpus = os.cpu_count() or 1
    assert settings["cpu_count"] == expected_cpus
    assert settings["default_workers"] == resolve_worker_count(None, num_chapters=16, cpu_count=expected_cpus)

    for bad_workers in ("0", "17", "99"):
        r_bad = client.post(
            "/api/jobs",
            files={"file": ("livro.txt", b"Capitulo 1\n\nTexto de teste.", "text/plain")},
            data={"max_workers": bad_workers},
        )
        assert r_bad.status_code == 400

    monkeypatch.setattr(web_module._executor, "submit", lambda *args, **kwargs: None)
    for valid_workers in ("1", "2", "16"):
        r_ok = client.post(
            "/api/jobs",
            files={"file": ("livro.txt", b"Capitulo 1\n\nTexto de teste.", "text/plain")},
            data={"max_workers": valid_workers},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["request"]["max_workers"] == int(valid_workers)

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert 'id="workersSelect"' in r_home.text

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert 'workersSelect.value !== "auto"' in r_js.text
    assert 'formData.append("max_workers", workersSelect.value)' in r_js.text
    assert "data.default_workers" in r_js.text

    # CLI: valida repasse real de --workers N -> ConversionRequest.max_workers e rejeicao de 0 / 17
    captured_cli_req: list[ConversionRequest] = []

    def _fake_cli_run(self, input_path, request, output_path=None, job_id="cli", on_progress=None, **kwargs):
        captured_cli_req.append(request)
        return JobState(
            job_id=job_id,
            filename=Path(input_path).name,
            status=JobStatus.COMPLETED,
            output_file=str(output_path),
            total_chapters=1,
            duration_seconds=1.0,
        )

    monkeypatch.setattr(cli_mod.ConversionPipeline, "run", _fake_cli_run)
    sample_txt = tmp_path / "cli_sample.txt"
    sample_txt.write_text("Texto de teste CLI.", encoding="utf-8")

    runner = CliRunner()
    cli_ok = runner.invoke(cli_mod.app, ["convert", str(sample_txt), "--workers", "3"])
    assert cli_ok.exit_code == 0
    assert len(captured_cli_req) == 1 and captured_cli_req[0].max_workers == 3

    assert runner.invoke(cli_mod.app, ["convert", str(sample_txt), "--workers", "0"]).exit_code != 0
    assert runner.invoke(cli_mod.app, ["convert", str(sample_txt), "--workers", "17"]).exit_code != 0
