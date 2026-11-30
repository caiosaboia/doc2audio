"""Modelos de dados Pydantic para documentos, capitulos, chunks e jobs."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class OutputFormat(str, Enum):
    MP3 = "mp3"
    M4B = "m4b"
    WAV = "wav"


class JobStatus(str, Enum):
    QUEUED = "queued"
    PARSING = "parsing"
    SYNTHESIZING = "synthesizing"
    PACKAGING = "packaging"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class Chapter(BaseModel):
    index: int
    title: str
    text: str


class ParsedDocument(BaseModel):
    title: str
    author: str = "Desconhecido"
    source_path: str
    source_format: str
    detected_language: str = "pt-br"
    chapters: list[Chapter] = Field(default_factory=list)
    cover_image_path: Optional[str] = None


class ConversionRequest(BaseModel):
    voice: str = "pf_dora"
    language: Optional[str] = None  # None = deteccao automatica
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    output_format: OutputFormat = OutputFormat.MP3
    engine: str = "kokoro-onnx"
    max_chunk_chars: int = Field(default=420, ge=120, le=1200)
    normalize_numbers: bool = True
    normalize_loudness: bool = True
    output_dir: Optional[str] = None
    export_chapter_files: bool = True
    max_workers: Optional[int] = Field(default=None, ge=1, le=16)


class ChapterProgress(BaseModel):
    index: int
    title: str
    total_chunks: int = 0
    completed_chunks: int = 0
    audio_ready: bool = False
    duration_seconds: float = 0.0


class JobState(BaseModel):
    job_id: str
    filename: str
    title: str = ""
    author: str = "Desconhecido"
    status: JobStatus = JobStatus.QUEUED
    detected_language: str = "pt-br"
    voice: str = "pf_dora"
    speed: float = 1.0
    output_format: OutputFormat = OutputFormat.MP3
    total_chapters: int = 0
    total_chunks: int = 0
    completed_chunks: int = 0
    progress_percent: float = 0.0
    chapters: list[ChapterProgress] = Field(default_factory=list)
    output_dir: Optional[str] = None
    output_file: Optional[str] = None
    chapter_files: list[str] = Field(default_factory=list)
    request: Optional[ConversionRequest] = None
    duration_seconds: float = 0.0
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
