"""Interface de linha de comando (CLI) do doc2audio usando Typer e Rich."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from doc2audio.config import KOKORO_VOICES
from doc2audio.models import ConversionRequest, JobState, OutputFormat
from doc2audio.pipeline import ConversionPipeline

app = typer.Typer(
    name="doc2audio",
    help="Converte arquivos PDF, EPUB, TXT e Markdown em audio/audiobook localmente.",
    add_completion=False,
)
console = Console()


@app.command("voices")
def list_voices() -> None:
    """Lista todas as vozes disponiveis no motor Kokoro-82M."""
    table = Table(title="Vozes Disponiveis (Kokoro-82M v1.0)")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Nome", style="white")
    table.add_column("Idioma", style="green")
    table.add_column("Codigo", style="yellow")
    table.add_column("Genero", style="magenta")

    for v in KOKORO_VOICES:
        table.add_row(v.id, v.name, v.language, v.lang_code, v.gender)
    console.print(table)


@app.command("convert")
def convert_file(
    input_file: Path = typer.Argument(..., exists=True, readable=True, help="Arquivo PDF, EPUB, TXT ou MD."),
    output: Optional[Path] = typer.Option(None, "-o", "--output", help="Caminho do arquivo de audio de saida."),
    fmt: OutputFormat = typer.Option(OutputFormat.MP3, "-f", "--format", help="Formato de saida: mp3, m4b ou wav."),
    voice: str = typer.Option("pf_dora", "-v", "--voice", help="ID da voz (use 'auto' para escolher pelo idioma)."),
    language: Optional[str] = typer.Option(None, "-l", "--lang", help="Codigo de idioma (ex: pt-br, en-us, es)."),
    speed: float = typer.Option(1.0, "-s", "--speed", min=0.5, max=2.0, help="Velocidade da narracao (0.5 a 2.0)."),
    no_loudnorm: bool = typer.Option(False, "--no-loudnorm", help="Desativa normalizacao de volume FFmpeg."),
    workers: Optional[int] = typer.Option(None, "-w", "--workers", min=1, max=16, help="Capitulos em paralelo (padrao: automatico)."),
) -> None:
    """Converte um documento diretamente em audio (.mp3, .m4b ou .wav)."""
    req = ConversionRequest(
        voice=voice,
        language=language,
        speed=speed,
        output_format=fmt,
        normalize_loudness=not no_loudnorm,
        max_workers=workers,
    )

    job_id = uuid.uuid4().hex[:8]
    out_path = output or input_file.with_suffix(f".{fmt.value}")
    pipeline = ConversionPipeline()

    with Progress(
        SpinnerColumn(),
        TextColumn("[bold cyan]{task.description}"),
        BarColumn(),
        TextColumn("{task.percentage:>5.1f}%"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task(f"Processando {input_file.name}", total=100.0)

        def _on_progress(state: JobState) -> None:
            desc = f"[{state.status.value}] {state.completed_chunks}/{state.total_chunks} trechos"
            progress.update(task_id, completed=state.progress_percent, description=desc)

        state = pipeline.run(
            input_path=input_file,
            request=req,
            output_path=out_path,
            job_id=job_id,
            on_progress=_on_progress,
        )

    console.print(f"\n[bold green]Concluido![/bold green] Arquivo salvo em: {state.output_file}")
    console.print(
        f"Idioma detectado: {state.detected_language} | Voz: {state.voice} | "
        f"Capitulos: {state.total_chapters} | Duracao: {state.duration_seconds:.1f}s"
    )


@app.command("serve")
def serve_web(
    host: str = typer.Option("127.0.0.1", "--host", help="Endereco de bind do servidor."),
    port: int = typer.Option(8000, "--port", help="Porta HTTP do servidor."),
) -> None:
    """Inicia a interface Web local (FastAPI + Player embutido)."""
    console.print(f"[bold cyan]doc2audio Web UI[/bold cyan] iniciando em http://{host}:{port}")
    uvicorn.run("doc2audio.web.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
