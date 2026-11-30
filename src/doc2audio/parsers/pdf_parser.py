"""Parser de arquivos PDF usando PyMuPDF com remocao heuristica de cabecalhos e rodapes."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pymupdf

from doc2audio.models import Chapter, ParsedDocument


_PAGE_NUM_RE = re.compile(r"^\s*[-–—]?\s*(?:p[aá]g(?:ina)?\.?\s*)?\d+\s*(?:/\s*\d+)?\s*[-–—]?\s*$", re.IGNORECASE)


def _strip_running_headers_footers(pages_lines: list[list[str]]) -> list[str]:
    """Remove linhas que se repetem no topo ou rodape de multiplas paginas."""
    num_pages = len(pages_lines)
    if num_pages < 3:
        cleaned = []
        for lines in pages_lines:
            filtered = [ln for ln in lines if not _PAGE_NUM_RE.match(ln)]
            cleaned.append("\n".join(filtered))
        return cleaned

    edge_counter: Counter[str] = Counter()
    for lines in pages_lines:
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if not non_empty:
            continue
        candidates = set(non_empty[:2] + non_empty[-2:])
        for c in candidates:
            if len(c) <= 100:
                edge_counter[c] += 1

    threshold = max(3, int(num_pages * 0.35))
    boilerplate = {text for text, count in edge_counter.items() if count >= threshold}

    cleaned_pages: list[str] = []
    for lines in pages_lines:
        kept: list[str] = []
        for idx, raw_line in enumerate(lines):
            stripped = raw_line.strip()
            if not stripped:
                kept.append("")
                continue
            if _PAGE_NUM_RE.match(stripped):
                continue
            is_edge = idx < 3 or idx >= len(lines) - 3
            if is_edge and stripped in boilerplate:
                continue
            kept.append(raw_line)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def _extract_chapters_from_toc(doc: pymupdf.Document, cleaned_pages: list[str]) -> list[Chapter]:
    """Usa o sumario (TOC) do PDF para agrupar paginas em capitulos quando disponivel."""
    toc = doc.get_toc(simple=True)
    # Usa entradas de nivel 1 (ou menor nivel disponivel)
    if not toc:
        return []

    min_level = min(entry[0] for entry in toc)
    top_entries = [entry for entry in toc if entry[0] == min_level and entry[2] >= 1]
    if len(top_entries) < 2:
        return []

    chapters: list[Chapter] = []
    total_pages = len(cleaned_pages)

    for i, (_, title, start_page) in enumerate(top_entries):
        start_idx = max(0, start_page - 1)
        if i + 1 < len(top_entries):
            end_idx = max(start_idx + 1, top_entries[i + 1][2] - 1)
        else:
            end_idx = total_pages

        body = "\n\n".join(cleaned_pages[start_idx:end_idx]).strip()
        if body:
            chapters.append(
                Chapter(
                    index=len(chapters) + 1,
                    title=title.strip() or f"Capitulo {len(chapters) + 1}",
                    text=body,
                )
            )
    return chapters


def parse_pdf(path: Path) -> ParsedDocument:
    """Extrai texto estruturado de PDF removendo ruido de cabecalhos, rodapes e paginacao."""
    with pymupdf.open(path) as doc:
        meta = doc.metadata or {}
        title = (meta.get("title") or "").strip() or path.stem
        author = (meta.get("author") or "").strip() or "Desconhecido"

        pages_lines: list[list[str]] = []
        for page in doc:
            raw_text = page.get_text("text", sort=True)
            pages_lines.append(raw_text.splitlines())

        cleaned_pages = _strip_running_headers_footers(pages_lines)
        chapters = _extract_chapters_from_toc(doc, cleaned_pages)

        if not chapters:
            # Agrupa em blocos de ate 15 paginas para documentos longos sem TOC
            pages_per_section = 15
            if len(cleaned_pages) <= pages_per_section:
                full_text = "\n\n".join(cleaned_pages).strip()
                if full_text:
                    chapters = [Chapter(index=1, title=title, text=full_text)]
            else:
                for start in range(0, len(cleaned_pages), pages_per_section):
                    end = min(start + pages_per_section, len(cleaned_pages))
                    body = "\n\n".join(cleaned_pages[start:end]).strip()
                    if body:
                        chapters.append(
                            Chapter(
                                index=len(chapters) + 1,
                                title=f"Secao {len(chapters) + 1} (Paginas {start + 1}-{end})",
                                text=body,
                            )
                        )

    if not chapters:
        raise ValueError(
            "Nao foi possivel extrair texto legivel do PDF. O arquivo pode estar escaneado apenas como imagem."
        )

    return ParsedDocument(
        title=title,
        author=author,
        source_path=str(path.resolve()),
        source_format="pdf",
        chapters=chapters,
    )
