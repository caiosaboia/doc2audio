"""Orquestrador principal do pipeline doc2audio com paralelismo por capitulo, cache SHA-256 e retomada."""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import queue
import re
import threading
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import soundfile as sf

from doc2audio.audio.packager import (
    ChapterAudioInfo,
    export_single_chapter,
    package_audiobook,
    stitch_wav_segments,
)
from doc2audio.config import (
    DEFAULT_VOICE_BY_LANG,
    VOICE_MAP,
    get_cache_dir,
    get_models_dir,
    get_outputs_dir,
)
from doc2audio.engines import KokoroONNXEngine, TTSEngine, get_engine
from doc2audio.engines.kokoro_engine import ensure_kokoro_weights
from doc2audio.models import (
    ChapterProgress,
    ConversionRequest,
    JobState,
    JobStatus,
    OutputFormat,
)
from doc2audio.parsers import parse_document
from doc2audio.processing.chunker import TextChunk, chunk_text_semantic
from doc2audio.processing.normalizer import normalize_text_for_tts


ProgressCallback = Callable[[JobState], None]

# Instancia de engine mantida por processo filho no ProcessPoolExecutor (Windows spawn)
_WORKER_ENGINE: Optional[TTSEngine] = None


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "_", name).strip()
    return cleaned[:100] or "audiobook"


def resolve_worker_count(
    requested: Optional[int],
    num_chapters: int,
    cpu_count: Optional[int] = None,
) -> int:
    """Resolve o numero efetivo de workers paralelos para capitulos."""
    if num_chapters <= 1:
        return 1
    if requested is not None:
        return max(1, min(num_chapters, int(requested)))
    cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
    auto_workers = min(4, max(1, cpus // 4))
    return min(num_chapters, auto_workers)


def _chunk_cache_key(engine_name: str, voice: str, lang: str, speed: float, text: str) -> str:
    payload = f"{engine_name}|{voice}|{lang}|{speed:.2f}|{text}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _write_cached_wav_atomic(cached_wav: Path, samples: Any, sr: int) -> None:
    """Grava um WAV no cache de forma atomica e imutavel (sem sobrescrever leitores concorrentes)."""
    if cached_wav.exists():
        return
    tmp_wav = cached_wav.parent / f"{cached_wav.stem}.{os.getpid()}.{threading.get_ident()}.tmp.wav"
    try:
        sf.write(str(tmp_wav), samples, sr, subtype="PCM_16")
        try:
            # Atomic create-only hardlink: nao bloqueia nem sobrescreve leitores em NTFS/POSIX
            os.link(tmp_wav, cached_wav)
        except FileExistsError:
            pass
        except OSError:
            # Fallback para sistemas de arquivos sem suporte a hardlink (ex.: FAT32/exFAT)
            if not cached_wav.exists():
                try:
                    os.replace(tmp_wav, cached_wav)
                except OSError:
                    if not cached_wav.exists():
                        raise
    finally:
        if tmp_wav.exists():
            try:
                tmp_wav.unlink()
            except OSError:
                pass


def _init_kokoro_worker(intra_op_threads: int, models_dir_str: Optional[str]) -> None:
    """Inicializador top-level de processo filho para Kokoro-82M ONNX."""
    global _WORKER_ENGINE
    models_dir = Path(models_dir_str) if models_dir_str else None
    engine = KokoroONNXEngine(models_dir=models_dir, intra_op_threads=intra_op_threads)
    engine.load()
    _WORKER_ENGINE = engine


def _synthesize_chapter_process_worker(
    ch_pos: int,
    ch_idx: int,
    ch_title: str,
    chunk_specs: list[tuple[str, int]],
    effective_voice: str,
    effective_lang: str,
    speed: float,
    cache_dir_str: str,
    chapters_dir_str: str,
    mp_cancel_event: Any,
    progress_queue: Any,
) -> Optional[tuple[int, int, str, str, float]]:
    """Sintetiza um capitulo completo dentro de um processo filho do ProcessPoolExecutor."""
    assert _WORKER_ENGINE is not None
    engine = _WORKER_ENGINE
    cache_dir = Path(cache_dir_str)
    chapters_dir = Path(chapters_dir_str)
    segments: list[tuple[Path, int]] = []

    for chunk_text, pause_after_ms in chunk_specs:
        if mp_cancel_event is not None and mp_cancel_event.is_set():
            return None

        key = _chunk_cache_key(engine.name, effective_voice, effective_lang, speed, chunk_text)
        cached_wav = cache_dir / f"{key}.wav"
        if not cached_wav.exists():
            samples, sr = engine.synthesize(
                text=chunk_text,
                voice=effective_voice,
                lang=effective_lang,
                speed=speed,
            )
            _write_cached_wav_atomic(cached_wav, samples, sr)

        segments.append((cached_wav, pause_after_ms))
        if progress_queue is not None:
            progress_queue.put(("chunk", ch_pos))

    if mp_cancel_event is not None and mp_cancel_event.is_set():
        return None

    chapter_wav = chapters_dir / f"chapter_{ch_idx:04d}.wav"
    ch_duration = stitch_wav_segments(segments, chapter_wav)
    if progress_queue is not None:
        progress_queue.put(("chapter", ch_pos, round(ch_duration, 2)))
    return (ch_pos, ch_idx, ch_title, str(chapter_wav), ch_duration)


class ConversionPipeline:
    """Executa a conversao completa de um documento em audio com paralelismo por capitulo e cache por chunk."""

    def __init__(self, engine: Optional[TTSEngine] = None) -> None:
        self._engine = engine
        self._injected_engine = engine is not None

    def _get_engine(self, engine_name: str) -> TTSEngine:
        if self._engine is not None and self._engine.name == engine_name:
            return self._engine
        self._engine = get_engine(engine_name)
        return self._engine

    def run(
        self,
        input_path: str | Path,
        request: ConversionRequest,
        output_path: Optional[str | Path] = None,
        job_id: str = "cli",
        work_dir: Optional[Path] = None,
        on_progress: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> JobState:
        src = Path(input_path)
        state = JobState(
            job_id=job_id,
            filename=src.name,
            title=src.stem,
            status=JobStatus.PARSING,
            voice=request.voice,
            speed=request.speed,
            output_format=request.output_format,
            output_dir=request.output_dir,
            request=request,
        )
        state_lock = threading.Lock()

        def _emit() -> None:
            state.updated_at = datetime.now()
            if on_progress:
                on_progress(state)

        _emit()

        try:
            # 1. Parsing do documento
            doc = parse_document(src)
            state.title = doc.title
            state.author = doc.author
            state.detected_language = doc.detected_language

            effective_lang = request.language or doc.detected_language
            effective_voice = request.voice
            if effective_voice == "auto" or effective_voice not in VOICE_MAP:
                effective_voice = DEFAULT_VOICE_BY_LANG.get(effective_lang, "pf_dora")
            state.voice = effective_voice

            # 2. Normalizacao + Chunking semantico por capitulo
            chapter_chunks: list[tuple[int, str, list[TextChunk]]] = []
            total_chunks = 0
            for ch in doc.chapters:
                normalized = normalize_text_for_tts(
                    ch.text,
                    lang_code=effective_lang,
                    normalize_numbers=request.normalize_numbers,
                )
                chunks = chunk_text_semantic(normalized, max_chars=request.max_chunk_chars)
                if not chunks:
                    continue
                chapter_chunks.append((ch.index, ch.title, chunks))
                total_chunks += len(chunks)

            if total_chunks == 0:
                raise ValueError("Nenhum texto falavel restou apos a normalizacao do documento.")

            state.total_chapters = len(chapter_chunks)
            state.total_chunks = total_chunks
            state.chapters = [
                ChapterProgress(index=idx, title=title, total_chunks=len(chunks))
                for idx, title, chunks in chapter_chunks
            ]
            state.status = JobStatus.SYNTHESIZING
            _emit()

            cache_dir = get_cache_dir()
            job_work_dir = work_dir or (get_outputs_dir() / f"_work_{job_id}")
            chapters_dir = job_work_dir / "chapters"
            chapters_dir.mkdir(parents=True, exist_ok=True)

            effective_workers = resolve_worker_count(request.max_workers, len(chapter_chunks))

            def _record_chunk_done(ch_pos: int) -> None:
                with state_lock:
                    state.completed_chunks += 1
                    state.chapters[ch_pos].completed_chunks += 1
                    state.progress_percent = round((state.completed_chunks / total_chunks) * 90.0, 1)
                    _emit()

            def _record_chapter_done(ch_pos: int, duration_seconds: float) -> None:
                with state_lock:
                    state.chapters[ch_pos].audio_ready = True
                    state.chapters[ch_pos].duration_seconds = round(duration_seconds, 2)
                    _emit()

            # 3. Sintese de capitulos (direta, ProcessPool para Kokoro-ONNX ou ThreadPool para engine injetada)
            if effective_workers <= 1:
                chapter_audios = self._synthesize_sequential(
                    chapter_chunks=chapter_chunks,
                    request=request,
                    effective_voice=effective_voice,
                    effective_lang=effective_lang,
                    cache_dir=cache_dir,
                    chapters_dir=chapters_dir,
                    on_chunk_done=_record_chunk_done,
                    on_chapter_done=_record_chapter_done,
                    cancel_event=cancel_event,
                )
            elif not self._injected_engine and request.engine == "kokoro-onnx":
                chapter_audios = self._synthesize_parallel_processes(
                    chapter_chunks=chapter_chunks,
                    request=request,
                    effective_voice=effective_voice,
                    effective_lang=effective_lang,
                    cache_dir=cache_dir,
                    chapters_dir=chapters_dir,
                    effective_workers=effective_workers,
                    on_chunk_done=_record_chunk_done,
                    on_chapter_done=_record_chapter_done,
                    cancel_event=cancel_event,
                )
            else:
                chapter_audios = self._synthesize_parallel_threads(
                    chapter_chunks=chapter_chunks,
                    request=request,
                    effective_voice=effective_voice,
                    effective_lang=effective_lang,
                    cache_dir=cache_dir,
                    chapters_dir=chapters_dir,
                    effective_workers=effective_workers,
                    on_chunk_done=_record_chunk_done,
                    on_chapter_done=_record_chapter_done,
                    cancel_event=cancel_event,
                )

            if chapter_audios is None or (cancel_event is not None and cancel_event.is_set()):
                with state_lock:
                    state.status = JobStatus.PAUSED
                    state.error = None
                    _emit()
                return state

            chapter_audios.sort(key=lambda c: c.index)

            # 4. Empacotamento final em pasta propria do livro/arquivo (.mp3 / .m4b / .wav + capitulos ordenados)
            state.status = JobStatus.PACKAGING
            state.progress_percent = 92.0
            _emit()

            safe_book_name = _safe_filename(doc.title or src.stem)
            if output_path is not None:
                final_out = Path(output_path)
                book_dir = final_out.parent
            else:
                ext = request.output_format.value
                base_out_dir = (
                    Path(request.output_dir).expanduser()
                    if request.output_dir and request.output_dir.strip()
                    else get_outputs_dir()
                )
                book_dir = base_out_dir / safe_book_name
                book_dir.mkdir(parents=True, exist_ok=True)
                final_out = book_dir / f"{safe_book_name}.{ext}"

            package_audiobook(
                chapters=chapter_audios,
                output_path=final_out,
                output_format=request.output_format,
                title=doc.title,
                author=doc.author,
                normalize_loudness=request.normalize_loudness,
                work_dir=job_work_dir,
            )

            exported_chapters: list[str] = []
            if request.export_chapter_files and len(chapter_audios) > 1:
                pad = max(2, len(str(len(chapter_audios))))
                ch_ext = "wav" if request.output_format == OutputFormat.WAV else "mp3"
                export_jobs: list[tuple[ChapterAudioInfo, Path]] = []
                for ch_info in chapter_audios:
                    safe_ch_title = _safe_filename(ch_info.title)[:70]
                    ch_filename = f"{ch_info.index:0{pad}d} - {safe_ch_title}.{ch_ext}"
                    export_jobs.append((ch_info, book_dir / ch_filename))

                if effective_workers > 1:
                    exported_by_index: dict[int, str] = {}
                    with ThreadPoolExecutor(max_workers=effective_workers) as pool:
                        futures = {
                            pool.submit(
                                export_single_chapter,
                                chapter=ch_info,
                                output_path=ch_out,
                                output_format=request.output_format,
                                book_title=doc.title,
                                author=doc.author,
                                normalize_loudness=request.normalize_loudness,
                            ): ch_info.index
                            for ch_info, ch_out in export_jobs
                        }
                        for fut in as_completed(futures):
                            idx = futures[fut]
                            out_file = fut.result()
                            exported_by_index[idx] = str(out_file.resolve())
                    exported_chapters = [
                        exported_by_index[ch_info.index] for ch_info in chapter_audios
                    ]
                else:
                    for ch_info, ch_out in export_jobs:
                        export_single_chapter(
                            chapter=ch_info,
                            output_path=ch_out,
                            output_format=request.output_format,
                            book_title=doc.title,
                            author=doc.author,
                            normalize_loudness=request.normalize_loudness,
                        )
                        exported_chapters.append(str(ch_out.resolve()))

            state.output_dir = str(book_dir.resolve())
            state.output_file = str(final_out.resolve())
            state.chapter_files = exported_chapters
            state.duration_seconds = round(sum(c.duration_seconds for c in chapter_audios), 2)
            state.progress_percent = 100.0
            state.status = JobStatus.COMPLETED
            _emit()
            return state

        except Exception as exc:
            state.status = JobStatus.FAILED
            state.error = str(exc)
            _emit()
            raise

    def _synthesize_one_chapter(
        self,
        engine: TTSEngine,
        ch_pos: int,
        ch_idx: int,
        ch_title: str,
        chunks: list[TextChunk],
        effective_voice: str,
        effective_lang: str,
        speed: float,
        cache_dir: Path,
        chapters_dir: Path,
        on_chunk_done: Callable[[int], None],
        on_chapter_done: Callable[[int, float], None],
        cancel_event: Optional[threading.Event],
    ) -> Optional[ChapterAudioInfo]:
        segments: list[tuple[Path, int]] = []
        for chunk in chunks:
            if cancel_event is not None and cancel_event.is_set():
                return None

            key = _chunk_cache_key(engine.name, effective_voice, effective_lang, speed, chunk.text)
            cached_wav = cache_dir / f"{key}.wav"
            if not cached_wav.exists():
                samples, sr = engine.synthesize(
                    text=chunk.text,
                    voice=effective_voice,
                    lang=effective_lang,
                    speed=speed,
                )
                _write_cached_wav_atomic(cached_wav, samples, sr)

            segments.append((cached_wav, chunk.pause_after_ms))
            on_chunk_done(ch_pos)

        if cancel_event is not None and cancel_event.is_set():
            return None

        chapter_wav = chapters_dir / f"chapter_{ch_idx:04d}.wav"
        ch_duration = stitch_wav_segments(segments, chapter_wav)
        on_chapter_done(ch_pos, ch_duration)
        return ChapterAudioInfo(
            index=ch_idx,
            title=ch_title,
            wav_path=chapter_wav,
            duration_seconds=ch_duration,
        )

    def _synthesize_sequential(
        self,
        chapter_chunks: list[tuple[int, str, list[TextChunk]]],
        request: ConversionRequest,
        effective_voice: str,
        effective_lang: str,
        cache_dir: Path,
        chapters_dir: Path,
        on_chunk_done: Callable[[int], None],
        on_chapter_done: Callable[[int, float], None],
        cancel_event: Optional[threading.Event],
    ) -> Optional[list[ChapterAudioInfo]]:
        engine = self._get_engine(request.engine)
        engine.load()
        results: list[ChapterAudioInfo] = []
        for ch_pos, (ch_idx, ch_title, chunks) in enumerate(chapter_chunks):
            ch_audio = self._synthesize_one_chapter(
                engine=engine,
                ch_pos=ch_pos,
                ch_idx=ch_idx,
                ch_title=ch_title,
                chunks=chunks,
                effective_voice=effective_voice,
                effective_lang=effective_lang,
                speed=request.speed,
                cache_dir=cache_dir,
                chapters_dir=chapters_dir,
                on_chunk_done=on_chunk_done,
                on_chapter_done=on_chapter_done,
                cancel_event=cancel_event,
            )
            if ch_audio is None:
                return None
            results.append(ch_audio)
        return results

    def _synthesize_parallel_threads(
        self,
        chapter_chunks: list[tuple[int, str, list[TextChunk]]],
        request: ConversionRequest,
        effective_voice: str,
        effective_lang: str,
        cache_dir: Path,
        chapters_dir: Path,
        effective_workers: int,
        on_chunk_done: Callable[[int], None],
        on_chapter_done: Callable[[int, float], None],
        cancel_event: Optional[threading.Event],
    ) -> Optional[list[ChapterAudioInfo]]:
        engine = self._get_engine(request.engine)
        engine.load()
        results_by_pos: dict[int, ChapterAudioInfo] = {}
        cancelled = False

        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            futures: dict[Future[Optional[ChapterAudioInfo]], int] = {
                pool.submit(
                    self._synthesize_one_chapter,
                    engine,
                    ch_pos,
                    ch_idx,
                    ch_title,
                    chunks,
                    effective_voice,
                    effective_lang,
                    request.speed,
                    cache_dir,
                    chapters_dir,
                    on_chunk_done,
                    on_chapter_done,
                    cancel_event,
                ): ch_pos
                for ch_pos, (ch_idx, ch_title, chunks) in enumerate(chapter_chunks)
            }
            for fut in as_completed(futures):
                ch_pos = futures[fut]
                ch_audio = fut.result()
                if ch_audio is None:
                    cancelled = True
                    for pending in futures:
                        pending.cancel()
                else:
                    results_by_pos[ch_pos] = ch_audio

        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            return None
        return [results_by_pos[pos] for pos in sorted(results_by_pos)]

    def _synthesize_parallel_processes(
        self,
        chapter_chunks: list[tuple[int, str, list[TextChunk]]],
        request: ConversionRequest,
        effective_voice: str,
        effective_lang: str,
        cache_dir: Path,
        chapters_dir: Path,
        effective_workers: int,
        on_chunk_done: Callable[[int], None],
        on_chapter_done: Callable[[int, float], None],
        cancel_event: Optional[threading.Event],
    ) -> Optional[list[ChapterAudioInfo]]:
        # Garante pesos baixados uma unica vez no processo principal antes de spawnar workers
        models_dir = get_models_dir()
        ensure_kokoro_weights(models_dir)

        threads_per_worker = max(1, (os.cpu_count() or 1) // effective_workers)
        results_by_pos: dict[int, ChapterAudioInfo] = {}
        cancelled = False

        with multiprocessing.Manager() as manager:
            mp_cancel_event = manager.Event()
            progress_queue = manager.Queue()
            stop_monitor = threading.Event()

            def _drain_progress() -> None:
                while not stop_monitor.is_set() or not progress_queue.empty():
                    if cancel_event is not None and cancel_event.is_set() and not mp_cancel_event.is_set():
                        mp_cancel_event.set()
                    try:
                        event = progress_queue.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    kind = event[0]
                    if kind == "chunk":
                        on_chunk_done(event[1])
                    elif kind == "chapter":
                        on_chapter_done(event[1], event[2])

            monitor_thread = threading.Thread(target=_drain_progress, daemon=True)
            monitor_thread.start()

            try:
                with ProcessPoolExecutor(
                    max_workers=effective_workers,
                    initializer=_init_kokoro_worker,
                    initargs=(threads_per_worker, str(models_dir)),
                ) as pool:
                    futures: dict[Future[Optional[tuple[int, int, str, str, float]]], int] = {}
                    for ch_pos, (ch_idx, ch_title, chunks) in enumerate(chapter_chunks):
                        chunk_specs = [(c.text, c.pause_after_ms) for c in chunks]
                        fut = pool.submit(
                            _synthesize_chapter_process_worker,
                            ch_pos,
                            ch_idx,
                            ch_title,
                            chunk_specs,
                            effective_voice,
                            effective_lang,
                            request.speed,
                            str(cache_dir),
                            str(chapters_dir),
                            mp_cancel_event,
                            progress_queue,
                        )
                        futures[fut] = ch_pos

                    for fut in as_completed(futures):
                        res = fut.result()
                        if res is None:
                            cancelled = True
                            mp_cancel_event.set()
                            for pending in futures:
                                pending.cancel()
                        else:
                            ch_pos, ch_idx, ch_title, wav_str, ch_dur = res
                            results_by_pos[ch_pos] = ChapterAudioInfo(
                                index=ch_idx,
                                title=ch_title,
                                wav_path=Path(wav_str),
                                duration_seconds=ch_dur,
                            )
            finally:
                stop_monitor.set()
                monitor_thread.join(timeout=5.0)

        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            return None
        return [results_by_pos[pos] for pos in sorted(results_by_pos)]
