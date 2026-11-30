"""Parser de arquivos EPUB usando EbookLib + BeautifulSoup4 preservando capitulos."""

from __future__ import annotations

from pathlib import Path

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from doc2audio.models import Chapter, ParsedDocument


def _clean_html_to_text(html_bytes: bytes) -> tuple[str, str]:
    """Extrai titulo provavel e texto limpo em paragrafos de um documento HTML interno do EPUB."""
    soup = BeautifulSoup(html_bytes, "html.parser")

    for tag in soup(["script", "style", "nav", "aside", "sup"]):
        tag.decompose()

    heading = soup.find(["h1", "h2", "h3", "title"])
    heading_text = heading.get_text(" ", strip=True) if heading else ""

    blocks: list[str] = []
    for elem in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote"]):
        txt = elem.get_text(" ", strip=True)
        if txt:
            blocks.append(txt)

    if not blocks:
        raw = soup.get_text("\n", strip=True)
        return heading_text, raw

    return heading_text, "\n\n".join(blocks)


def parse_epub(path: Path) -> ParsedDocument:
    """Extrai metadados e capitulos ordenados de um arquivo EPUB."""
    book = epub.read_epub(str(path), options={"ignore_ncx": True})

    title_meta = book.get_metadata("DC", "title")
    title = title_meta[0][0].strip() if title_meta and title_meta[0][0] else path.stem

    author_meta = book.get_metadata("DC", "creator")
    author = author_meta[0][0].strip() if author_meta and author_meta[0][0] else "Desconhecido"

    chapters: list[Chapter] = []

    # Respeita a ordem do spine do EPUB
    spine_ids = [item_id for item_id, _ in book.spine]
    items_by_id = {item.get_id(): item for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)}

    ordered_items = [items_by_id[i] for i in spine_ids if i in items_by_id]
    if not ordered_items:
        ordered_items = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))

    for item in ordered_items:
        heading, text = _clean_html_to_text(item.get_content())
        if len(text.strip()) < 25:
            continue
        chapter_title = heading if heading and len(heading) <= 120 else f"Capitulo {len(chapters) + 1}"
        chapters.append(
            Chapter(
                index=len(chapters) + 1,
                title=chapter_title,
                text=text.strip(),
            )
        )

    if not chapters:
        raise ValueError("Nao foi possivel extrair capitulos com texto legivel deste EPUB.")

    return ParsedDocument(
        title=title,
        author=author,
        source_path=str(path.resolve()),
        source_format="epub",
        chapters=chapters,
    )
