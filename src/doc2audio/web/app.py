"""Servidor FastAPI para upload, fila assincrona de conversao, streaming e gerenciamento de armazenamento."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from doc2audio.config import (
    KOKORO_VOICES,
    get_cache_dir,
    get_jobs_dir,
    get_outputs_dir,
    save_settings,
)
from doc2audio.models import ConversionRequest, JobState, JobStatus, OutputFormat
from doc2audio.parsers import SUPPORTED_EXTENSIONS
from doc2audio.pipeline import ConversionPipeline, resolve_worker_count


STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="doc2audio",
    description="Conversor local de PDF, EPUB, TXT e Markdown em audio/audiobook via Kokoro-82M ONNX.",
    version="0.1.0",
)

_executor = ThreadPoolExecutor(max_workers=1)
_pipeline = ConversionPipeline()
_jobs_lock = threading.Lock()
_jobs: dict[str, JobState] = {}
_cancel_events: dict[str, threading.Event] = {}

_ACTIVE_STATUSES = {
    JobStatus.QUEUED,
    JobStatus.PARSING,
    JobStatus.SYNTHESIZING,
    JobStatus.PACKAGING,
}
_TERMINAL_OR_PAUSED = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.PAUSED}


class SettingsUpdate(BaseModel):
    output_dir: str


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None


def _dir_stats(directory: Path) -> tuple[int, int]:
    total_bytes = 0
    file_count = 0
    if not directory.exists():
        return 0, 0
    for item in directory.rglob("*"):
        if item.is_file():
            file_count += 1
            try:
                total_bytes += item.stat().st_size
            except OSError:
                pass
    return total_bytes, file_count


def _job_state_file(job_id: str) -> Path:
    return get_jobs_dir() / job_id / "state.json"


def _persist_job(state: JobState) -> None:
    path = _job_state_file(state.job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(state.model_dump_json(indent=2), encoding="utf-8")


def _load_existing_jobs() -> None:
    jobs_root = get_jobs_dir()
    for state_file in jobs_root.glob("*/state.json"):
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            st = JobState.model_validate(data)
            # Jobs que estavam ativos quando o servidor parou viram PAUSED para permitir retomada
            if st.status in _ACTIVE_STATUSES:
                st.status = JobStatus.PAUSED
                st.error = None
                _persist_job(st)
            _jobs[st.job_id] = st
        except Exception:
            continue


_load_existing_jobs()


def _find_job_source_file(job_id: str) -> Optional[Path]:
    job_dir = get_jobs_dir() / job_id
    for candidate in job_dir.glob("source.*"):
        if candidate.is_file():
            return candidate
    return None


def _run_job_worker(
    job_id: str,
    upload_path: Path,
    req: ConversionRequest,
    cancel_event: threading.Event,
    original_filename: str,
) -> None:
    work_dir = get_jobs_dir() / job_id

    if cancel_event.is_set():
        with _jobs_lock:
            st = _jobs.get(job_id)
            if st:
                st.status = JobStatus.PAUSED
                st.error = None
                _persist_job(st)
        return

    def _on_progress(state: JobState) -> None:
        state.filename = original_filename
        with _jobs_lock:
            _jobs[job_id] = state.model_copy(deep=True)
        _persist_job(state)

    try:
        _pipeline.run(
            input_path=upload_path,
            request=req,
            job_id=job_id,
            work_dir=work_dir,
            on_progress=_on_progress,
            cancel_event=cancel_event,
        )
    except Exception:
        pass
    finally:
        with _jobs_lock:
            if _cancel_events.get(job_id) is cancel_event:
                _cancel_events.pop(job_id, None)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "engine": "kokoro-onnx"}


@app.get("/api/voices")
def list_voices() -> list[dict[str, str]]:
    return [
        {
            "id": v.id,
            "name": v.name,
            "language": v.language,
            "lang_code": v.lang_code,
            "gender": v.gender,
            "engine": v.engine,
        }
        for v in KOKORO_VOICES
    ]


@app.get("/api/settings")
def get_settings() -> dict[str, object]:
    cache_bytes, cache_files = _dir_stats(get_cache_dir())
    jobs_bytes, jobs_files = _dir_stats(get_jobs_dir())
    with _jobs_lock:
        total_jobs = len(_jobs)
        cleanable_jobs = sum(1 for j in _jobs.values() if j.status in _TERMINAL_OR_PAUSED)
    return {
        "output_dir": str(get_outputs_dir().resolve()),
        "cache_size_bytes": cache_bytes,
        "cache_files": cache_files,
        "jobs_size_bytes": jobs_bytes,
        "jobs_files": jobs_files,
        "total_jobs": total_jobs,
        "cleanable_jobs": cleanable_jobs,
        "cpu_count": os.cpu_count() or 1,
        "default_workers": resolve_worker_count(None, num_chapters=16),
    }


@app.put("/api/settings")
def update_settings(payload: SettingsUpdate) -> dict[str, object]:
    raw = payload.output_dir.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Informe um caminho valido para a pasta de destino.")
    target = Path(raw).expanduser()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Nao foi possivel criar/acessar a pasta: {exc}") from exc
    save_settings({"output_dir": str(target.resolve())})
    return get_settings()


@app.post("/api/settings/browse")
def browse_output_folder() -> dict[str, Optional[str]]:
    """Abre o seletor nativo de pastas do sistema operacional."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(
            title="Selecione a pasta de destino para os audiobooks",
            initialdir=str(get_outputs_dir()),
        )
        root.destroy()
        if selected:
            target = Path(selected).resolve()
            target.mkdir(parents=True, exist_ok=True)
            save_settings({"output_dir": str(target)})
            return {"selected": str(target)}
        return {"selected": None}
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Seletor nativo indisponivel neste ambiente ({exc}). Digite o caminho manualmente.",
        ) from exc


@app.post("/api/open-folder")
def open_folder(payload: OpenFolderRequest) -> dict[str, str]:
    target = Path(payload.path).expanduser() if payload.path else get_outputs_dir()
    if not target.exists():
        raise HTTPException(status_code=404, detail="Pasta nao encontrada no disco.")
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Nao foi possivel abrir a pasta: {exc}") from exc
    return {"opened": str(target.resolve())}


@app.delete("/api/storage/cache")
def clear_cache() -> dict[str, object]:
    cache_dir = get_cache_dir()
    before_bytes, removed_files = _dir_stats(cache_dir)
    for item in cache_dir.glob("*"):
        try:
            if item.is_file():
                item.unlink()
            elif item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
        except OSError:
            pass
    return {"freed_bytes": before_bytes, "removed_files": removed_files}


@app.delete("/api/storage/jobs")
def clear_finished_jobs() -> dict[str, object]:
    """Remove jobs concluidos ou com falha do historico e limpa seus arquivos temporarios (preserva os audios finais)."""
    removed_ids: list[str] = []
    freed_bytes = 0
    with _jobs_lock:
        for job_id, st in list(_jobs.items()):
            if st.status in _TERMINAL_OR_PAUSED:
                removed_ids.append(job_id)
                del _jobs[job_id]

    for job_id in removed_ids:
        job_dir = get_jobs_dir() / job_id
        if job_dir.exists():
            size_b, _ = _dir_stats(job_dir)
            freed_bytes += size_b
            shutil.rmtree(job_dir, ignore_errors=True)

    return {"removed_jobs": len(removed_ids), "freed_bytes": freed_bytes}


@app.post("/api/jobs/{job_id}/pause", response_model=JobState)
def pause_job(job_id: str) -> JobState:
    with _jobs_lock:
        st = _jobs.get(job_id)
        if not st:
            raise HTTPException(status_code=404, detail="Job nao encontrado.")
        if st.status not in _ACTIVE_STATUSES:
            return st
        ev = _cancel_events.get(job_id)
        if ev is not None:
            ev.set()
        if st.status == JobStatus.QUEUED or ev is None:
            st.status = JobStatus.PAUSED
            st.error = None
            _persist_job(st)
        return st.model_copy(deep=True)


@app.post("/api/jobs/{job_id}/resume", response_model=JobState)
def resume_job(job_id: str) -> JobState:
    source_file = _find_job_source_file(job_id)
    if not source_file:
        raise HTTPException(
            status_code=404,
            detail="Arquivo original deste job nao foi encontrado para retomada.",
        )

    with _jobs_lock:
        st = _jobs.get(job_id)
        if not st:
            raise HTTPException(status_code=404, detail="Job nao encontrado.")
        if st.status in _ACTIVE_STATUSES:
            return st.model_copy(deep=True)

        req = st.request or ConversionRequest(
            voice=st.voice,
            language=st.detected_language or None,
            speed=st.speed,
            output_format=st.output_format,
            output_dir=str(get_outputs_dir()),
        )
        st.status = JobStatus.QUEUED
        st.error = None
        _persist_job(st)

        cancel_event = threading.Event()
        _cancel_events[job_id] = cancel_event
        original_filename = st.filename
        snapshot = st.model_copy(deep=True)

    _executor.submit(_run_job_worker, job_id, source_file, req, cancel_event, original_filename)
    return snapshot


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict[str, object]:
    with _jobs_lock:
        st = _jobs.get(job_id)
        if not st:
            raise HTTPException(status_code=404, detail="Job nao encontrado.")
        if st.status not in _TERMINAL_OR_PAUSED:
            raise HTTPException(
                status_code=409,
                detail="Pause o job antes de exclui-lo.",
            )
        del _jobs[job_id]

    job_dir = get_jobs_dir() / job_id
    freed_bytes = 0
    if job_dir.exists():
        freed_bytes, _ = _dir_stats(job_dir)
        shutil.rmtree(job_dir, ignore_errors=True)
    return {"deleted": job_id, "freed_bytes": freed_bytes}


@app.get("/api/jobs")
def list_jobs() -> list[JobState]:
    with _jobs_lock:
        items = list(_jobs.values())
    items.sort(key=lambda j: j.created_at, reverse=True)
    return items


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> JobState:
    with _jobs_lock:
        state = _jobs.get(job_id)
    if not state:
        raise HTTPException(status_code=404, detail="Job nao encontrado.")
    return state


@app.post("/api/jobs", response_model=JobState)
async def create_job(
    file: UploadFile = File(...),
    voice: str = Form("pf_dora"),
    language: Optional[str] = Form(None),
    speed: float = Form(1.0),
    output_format: OutputFormat = Form(OutputFormat.MP3),
    normalize_numbers: bool = Form(True),
    normalize_loudness: bool = Form(True),
    export_chapter_files: bool = Form(True),
    output_dir: Optional[str] = Form(None),
    max_workers: Optional[int] = Form(None),
) -> JobState:
    if max_workers is not None and not (1 <= max_workers <= 16):
        raise HTTPException(status_code=400, detail="max_workers deve estar entre 1 e 16.")

    filename = file.filename or "documento.txt"
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Formato nao suportado: '{ext}'. Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    job_id = uuid.uuid4().hex[:10]
    job_dir = get_jobs_dir() / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    upload_path = job_dir / f"source{ext}"

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="O arquivo enviado esta vazio.")
    upload_path.write_bytes(content)

    lang_val = language.strip() if language and language.strip() and language != "auto" else None
    out_dir_val = output_dir.strip() if output_dir and output_dir.strip() else str(get_outputs_dir())

    req = ConversionRequest(
        voice=voice,
        language=lang_val,
        speed=speed,
        output_format=output_format,
        normalize_numbers=normalize_numbers,
        normalize_loudness=normalize_loudness,
        export_chapter_files=export_chapter_files,
        output_dir=out_dir_val,
        max_workers=max_workers,
    )

    initial = JobState(
        job_id=job_id,
        filename=filename,
        title=Path(filename).stem,
        status=JobStatus.QUEUED,
        voice=voice,
        speed=speed,
        output_format=output_format,
        output_dir=out_dir_val,
        request=req,
    )
    cancel_event = threading.Event()
    with _jobs_lock:
        _jobs[job_id] = initial
        _cancel_events[job_id] = cancel_event
    _persist_job(initial)

    _executor.submit(_run_job_worker, job_id, upload_path, req, cancel_event, filename)
    return initial


@app.get("/api/jobs/{job_id}/chapters/{chapter_index}/audio")
def stream_chapter_audio(job_id: str, chapter_index: int) -> FileResponse:
    wav_path = get_jobs_dir() / job_id / "chapters" / f"chapter_{chapter_index:04d}.wav"
    if not wav_path.exists():
        raise HTTPException(status_code=404, detail="Audio deste capitulo ainda nao esta pronto.")
    return FileResponse(path=wav_path, media_type="audio/wav", filename=wav_path.name)


@app.get("/api/jobs/{job_id}/download")
def download_output(job_id: str) -> FileResponse:
    with _jobs_lock:
        state = _jobs.get(job_id)
    if not state or not state.output_file:
        raise HTTPException(status_code=404, detail="Arquivo final nao disponivel.")

    out_path = Path(state.output_file)
    if not out_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo de saida nao encontrado no disco.")

    media_types = {
        ".mp3": "audio/mpeg",
        ".m4b": "audio/mp4",
        ".wav": "audio/wav",
    }
    media_type = media_types.get(out_path.suffix.lower(), "application/octet-stream")
    return FileResponse(path=out_path, media_type=media_type, filename=out_path.name)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
