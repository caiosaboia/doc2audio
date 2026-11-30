"""Chunking semantico hierarquico (paragrafo -> sentenca -> clausula) para TTS neural."""

from __future__ import annotations

import re
from dataclasses import dataclass


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[,;:])\s+")


@dataclass(frozen=True)
class TextChunk:
    text: str
    pause_after_ms: int = 220


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    """Divide uma sentenca muito longa em clausulas ou palavras respeitando max_chars."""
    if len(sentence) <= max_chars:
        return [sentence]

    clauses = _CLAUSE_SPLIT_RE.split(sentence)
    parts: list[str] = []
    current = ""
    for clause in clauses:
        if len(clause) > max_chars:
            if current:
                parts.append(current)
                current = ""
            # Fallback por palavras
            words = clause.split()
            buf = ""
            for w in words:
                candidate = f"{buf} {w}".strip()
                if len(candidate) <= max_chars:
                    buf = candidate
                else:
                    if buf:
                        parts.append(buf)
                    buf = w
            if buf:
                parts.append(buf)
        else:
            candidate = f"{current} {clause}".strip()
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    parts.append(current)
                current = clause
    if current:
        parts.append(current)
    return parts


def chunk_text_semantic(text: str, max_chars: int = 420) -> list[TextChunk]:
    """Divide texto em chunks naturais com pausas diferenciadas entre sentencas e paragrafos."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[TextChunk] = []

    for para in paragraphs:
        sentences = _SENTENCE_SPLIT_RE.split(para)
        para_chunks: list[str] = []
        current = ""

        for raw_sentence in sentences:
            sentence = raw_sentence.strip()
            if not sentence:
                continue
            for piece in _split_long_sentence(sentence, max_chars):
                candidate = f"{current} {piece}".strip()
                if len(candidate) <= max_chars:
                    current = candidate
                else:
                    if current:
                        para_chunks.append(current)
                    current = piece

        if current:
            para_chunks.append(current)

        for idx, ch_text in enumerate(para_chunks):
            is_last_in_para = idx == len(para_chunks) - 1
            chunks.append(
                TextChunk(
                    text=ch_text,
                    pause_after_ms=550 if is_last_in_para else 220,
                )
            )

    return chunks
