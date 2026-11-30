"""Orquestrador principal do pipeline doc2audio com cache SHA-256 e retomada."""

from __future__ import annotations

import hashlib
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import soundfile as sf

from doc2audio.audio.packager import (
    ChapterAudioInfo,
    export_single_chapter,
    package_audiobook,
    stitch_wav_segments,
)
from doc2audio.config import DEFAULT_VOICE_BY_LANG, VOICE_MAP, get_cache_dir, get_outputs_dir
from doc2audio.engines import TTSEngine, get_engine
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


class ConversionPipeline:
    """Executa a conversao completa de um documento em audio com cache por chunk."""

    def __init__(self, engine: Optional[TTSEngine] = None) -> None:
        self._engine = engine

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

            # 3. Carregamento do motor TTS e sintese com cache SHA-256
            engine = self._get_engine(request.engine)
            engine.load()

            cache_dir = get_cache_dir()
            job_work_dir = work_dir or (get_outputs_dir() / f"_work_{job_id}")
            chapters_dir = job_work_dir / "chapters"
            chapters_dir.mkdir(parents=True, exist_ok=True)

            chapter_audios: list[ChapterAudioInfo] = []
            completed_global = 0

            for ch_pos, (ch_idx, ch_title, chunks) in enumerate(chapter_chunks):
                segments: list[tuple[Path, int]] = []
                for chunk in chunks:
                    if cancel_event is not None and cancel_event.is_set():
                        state.status = JobStatus.PAUSED
                        state.error = None
                        _emit()
                        return state

                    key = _chunk_cache_key(
                        engine.name,
                        effective_voice,
                        effective_lang,
                        request.speed,
                        chunk.text,
                    )
                    cached_wav = cache_dir / f"{key}.wav"
                    if not cached_wav.exists():
                        samples, sr = engine.synthesize(
                            text=chunk.text,
                            voice=effective_voice,
                            lang=effective_lang,
                            speed=request.speed,
                        )
                        tmp_wav = cached_wav.with_suffix(".tmp.wav")
                        sf.write(str(tmp_wav), samples, sr, subtype="PCM_16")
                        tmp_wav.replace(cached_wav)

                    segments.append((cached_wav, chunk.pause_after_ms))
                    completed_global += 1
                    state.completed_chunks = completed_global
                    state.chapters[ch_pos].completed_chunks += 1
                    state.progress_percent = round((completed_global / total_chunks) * 90.0, 1)
                    _emit()

                if cancel_event is not None and cancel_event.is_set():
                    state.status = JobStatus.PAUSED
                    state.error = None
                    _emit()
                    return state

                chapter_wav = chapters_dir / f"chapter_{ch_idx:04d}.wav"
                ch_duration = stitch_wav_segments(segments, chapter_wav)
                state.chapters[ch_pos].audio_ready = True
                state.chapters[ch_pos].duration_seconds = round(ch_duration, 2)
                chapter_audios.append(
                    ChapterAudioInfo(
                        index=ch_idx,
                        title=ch_title,
                        wav_path=chapter_wav,
                        duration_seconds=ch_duration,
                    )
                )
                _emit()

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
                for ch_info in chapter_audios:
                    safe_ch_title = _safe_filename(ch_info.title)[:70]
                    ch_filename = f"{ch_info.index:0{pad}d} - {safe_ch_title}.{ch_ext}"
                    ch_out = book_dir / ch_filename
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
