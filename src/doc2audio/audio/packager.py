"""Concatenacao, pausas, normalizacao loudnorm e empacotamento .mp3 / .m4b / .wav via FFmpeg."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from doc2audio.models import OutputFormat


@dataclass(frozen=True)
class ChapterAudioInfo:
    index: int
    title: str
    wav_path: Path
    duration_seconds: float


def ensure_ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg nao encontrado no PATH. Instale o FFmpeg para exportar .mp3 ou .m4b."
        )
    return ffmpeg


def _apply_micro_fade(samples: np.ndarray, sample_rate: int, fade_ms: float = 8.0) -> np.ndarray:
    """Aplica micro-fade nas bordas para evitar estalos/cliques na concatenacao."""
    fade_samples = min(int(sample_rate * fade_ms / 1000.0), len(samples) // 4)
    if fade_samples <= 1:
        return samples
    out = samples.astype(np.float32, copy=True)
    ramp = np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)
    out[:fade_samples] *= ramp
    out[-fade_samples:] *= ramp[::-1]
    return out


def stitch_wav_segments(
    segments: list[tuple[Path, int]],
    output_wav: Path,
    target_sr: int = 24000,
) -> float:
    """Concatena segmentos WAV inserindo pausas (em ms) e retorna a duracao total em segundos."""
    arrays: list[np.ndarray] = []
    sr = target_sr

    for wav_path, pause_ms in segments:
        data, file_sr = sf.read(str(wav_path), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        sr = file_sr
        arrays.append(_apply_micro_fade(data, sr))
        if pause_ms > 0:
            silence = np.zeros(int(sr * pause_ms / 1000.0), dtype=np.float32)
            arrays.append(silence)

    if not arrays:
        combined = np.zeros(int(sr * 0.5), dtype=np.float32)
    else:
        combined = np.concatenate(arrays)

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output_wav), combined, sr, subtype="PCM_16")
    return float(len(combined) / sr)


def _escape_ffmetadata(value: str) -> str:
    """Escapa caracteres especiais exigidos pelo formato FFMETADATA1."""
    return (
        value.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", " ")
        .strip()
    )


def _write_ffmetadata(
    chapters: list[ChapterAudioInfo],
    title: str,
    author: str,
    metadata_path: Path,
) -> None:
    lines = [
        ";FFMETADATA1",
        f"title={_escape_ffmetadata(title)}",
        f"artist={_escape_ffmetadata(author)}",
        f"album={_escape_ffmetadata(title)}",
        "genre=Audiobook",
        "",
    ]

    cursor_ms = 0
    for ch in chapters:
        dur_ms = max(1, int(round(ch.duration_seconds * 1000)))
        end_ms = cursor_ms + dur_ms
        lines.extend(
            [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={cursor_ms}",
                f"END={end_ms}",
                f"title={_escape_ffmetadata(ch.title)}",
                "",
            ]
        )
        cursor_ms = end_ms

    metadata_path.write_text("\n".join(lines), encoding="utf-8")


def export_single_chapter(
    chapter: ChapterAudioInfo,
    output_path: Path,
    output_format: OutputFormat,
    book_title: str,
    author: str = "Desconhecido",
    normalize_loudness: bool = True,
) -> Path:
    """Exporta um capitulo individual ordenado (em .mp3 ou .wav) na pasta do livro."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_format == OutputFormat.WAV:
        shutil.copy2(chapter.wav_path, output_path)
        return output_path

    ffmpeg = ensure_ffmpeg()
    audio_filters = ["loudnorm=I=-16:TP=-1.5:LRA=11"] if normalize_loudness else []
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(chapter.wav_path),
        "-metadata",
        f"title={chapter.title}",
        "-metadata",
        f"album={book_title}",
        "-metadata",
        f"artist={author}",
        "-metadata",
        f"track={chapter.index}",
    ]
    if audio_filters:
        cmd.extend(["-af", ",".join(audio_filters)])
    cmd.extend(["-c:a", "libmp3lame", "-b:a", "128k", "-ar", "24000", str(output_path)])
    subprocess.run(cmd, check=True, capture_output=True)
    return output_path


def package_audiobook(
    chapters: list[ChapterAudioInfo],
    output_path: Path,
    output_format: OutputFormat,
    title: str,
    author: str = "Desconhecido",
    normalize_loudness: bool = True,
    work_dir: Path | None = None,
) -> Path:
    """Empacota os WAVs de capitulos no formato final (.wav, .mp3 ou .m4b com capitulos)."""
    if not chapters:
        raise ValueError("Nenhum capitulo disponivel para empacotamento.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = work_dir or output_path.parent
    tmp_dir.mkdir(parents=True, exist_ok=True)

    if output_format == OutputFormat.WAV:
        # Concatena diretamente sem precisar de FFmpeg
        segments = [(ch.wav_path, 900) for ch in chapters]
        stitch_wav_segments(segments, output_path)
        return output_path

    ffmpeg = ensure_ffmpeg()

    concat_list = tmp_dir / "chapters_concat.txt"
    concat_lines = []
    for ch in chapters:
        posix_path = ch.wav_path.resolve().as_posix().replace("'", "'\\''")
        concat_lines.append(f"file '{posix_path}'")
    concat_list.write_text("\n".join(concat_lines), encoding="utf-8")

    audio_filters = ["loudnorm=I=-16:TP=-1.5:LRA=11"] if normalize_loudness else []

    if output_format == OutputFormat.MP3:
        cmd = [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-metadata",
            f"title={title}",
            "-metadata",
            f"artist={author}",
        ]
        if audio_filters:
            cmd.extend(["-af", ",".join(audio_filters)])
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "128k", "-ar", "24000", str(output_path)])
        subprocess.run(cmd, check=True, capture_output=True)
        return output_path

    if output_format == OutputFormat.M4B:
        metadata_file = tmp_dir / "ffmetadata.txt"
        _write_ffmetadata(chapters, title=title, author=author, metadata_path=metadata_file)

        cmd = [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-i",
            str(metadata_file),
            "-map",
            "0:a",
            "-map_metadata",
            "1",
        ]
        if audio_filters:
            cmd.extend(["-af", ",".join(audio_filters)])
        cmd.extend(
            [
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-ar",
                "24000",
                "-movflags",
                "+faststart",
                "-f",
                "ipod",
                str(output_path),
            ]
        )
        subprocess.run(cmd, check=True, capture_output=True)
        return output_path

    raise ValueError(f"Formato de saida nao suportado: {output_format}")
