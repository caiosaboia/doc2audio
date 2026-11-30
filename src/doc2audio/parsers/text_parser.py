"""Parser de arquivos TXT e Markdown com deteccao automatica de secoes e capitulos."""

from __future__ import annotations

import re
from pathlib import Path

from doc2audio.models import Chapter, ParsedDocument


_MD_HEADING_RE = re.compile(r"^(#{1,2})\s+(.+?)\s*$")
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:cap[ií]tulo|chapter|parte|part|se[cç][aã]o|section)\s+[0-9ivxlcdm]+(?:\s*[:\-–—.]\s*.*)?$",
    re.IGNORECASE,
)


def _strip_markdown_syntax(text: str) -> str:
    """Remove marcacoes visuais de Markdown preservando o texto falado."""
    # Remove blocos de codigo cercados por ``` anunciando brevemente
    text = re.sub(r"```[\w+-]*\n.*?```", "\n[Bloco de codigo omitido na narracao.]\n", text, flags=re.DOTALL)
    # Links [texto](url) -> texto
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Imagens ![alt](url) -> alt
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    # Negrito / italico / codigo inline
    text = re.sub(r"[`*_~]+", "", text)
    # Blockquotes
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    # Linhas horizontais
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    return text


def parse_text_file(path: Path) -> ParsedDocument:
    """Le TXT ou Markdown dividindo automaticamente por cabecalhos quando presentes."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    is_md = path.suffix.lower() in {".md", ".markdown"}

    lines = raw.splitlines()
    chapters: list[Chapter] = []
    current_title = path.stem
    current_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        md_match = _MD_HEADING_RE.match(stripped) if is_md else None
        ch_match = _CHAPTER_HEADING_RE.match(stripped)

        if md_match or ch_match:
            body = "\n".join(current_lines).strip()
            if body:
                cleaned_body = _strip_markdown_syntax(body) if is_md else body
                chapters.append(
                    Chapter(
                        index=len(chapters) + 1,
                        title=current_title,
                        text=cleaned_body.strip(),
                    )
                )
            current_title = md_match.group(2).strip() if md_match else stripped
            current_lines = []
        else:
            current_lines.append(line)

    tail = "\n".join(current_lines).strip()
    if tail:
        cleaned_tail = _strip_markdown_syntax(tail) if is_md else tail
        chapters.append(
            Chapter(
                index=len(chapters) + 1,
                title=current_title,
                text=cleaned_tail.strip(),
            )
        )

    if not chapters:
        raise ValueError("O arquivo de texto esta vazio.")

    doc_title = chapters[0].title if len(chapters) == 1 else path.stem
    return ParsedDocument(
        title=doc_title,
        author="Desconhecido",
        source_path=str(path.resolve()),
        source_format="markdown" if is_md else "txt",
        chapters=chapters,
    )
