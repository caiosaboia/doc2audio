"""Factory de parsers por extensao de arquivo e deteccao automatica de idioma."""

from __future__ import annotations

from pathlib import Path

from langdetect import DetectorFactory, LangDetectException, detect

from doc2audio.models import ParsedDocument
from doc2audio.parsers.epub_parser import parse_epub
from doc2audio.parsers.pdf_parser import parse_pdf
from doc2audio.parsers.text_parser import parse_text_file

DetectorFactory.seed = 42

SUPPORTED_EXTENSIONS = {".pdf", ".epub", ".txt", ".md", ".markdown"}


def detect_document_language(sample_text: str, default: str = "pt-br") -> str:
    """Detecta o idioma dominante do texto e mapeia para codigos do Kokoro."""
    clean = " ".join(sample_text.split())[:4000]
    if len(clean) < 30:
        return default
    try:
        code = detect(clean).lower()
    except LangDetectException:
        return default

    mapping = {
        "pt": "pt-br",
        "en": "en-us",
        "es": "es",
        "fr": "fr-fr",
        "it": "it",
    }
    return mapping.get(code, default)


def parse_document(file_path: str | Path) -> ParsedDocument:
    """Roteia o documento para o parser apropriado conforme a extensao."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Arquivo nao encontrado: {path}")

    ext = path.suffix.lower()
    if ext == ".pdf":
        doc = parse_pdf(path)
    elif ext == ".epub":
        doc = parse_epub(path)
    elif ext in {".txt", ".md", ".markdown"}:
        doc = parse_text_file(path)
    else:
        raise ValueError(
            f"Formato nao suportado: '{ext}'. Formatos aceitos: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    sample = "\n".join(ch.text[:1500] for ch in doc.chapters[:3])
    doc.detected_language = detect_document_language(sample)
    return doc
