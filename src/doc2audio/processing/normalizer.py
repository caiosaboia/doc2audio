"""Normalizacao deterministica de texto para leitura natural em TTS (PT-BR e multilingue)."""

from __future__ import annotations

import re

from num2words import num2words


_ABBREV_PT: dict[str, str] = {
    r"\bSr\.": "Senhor",
    r"\bSra\.": "Senhora",
    r"\bDr\.": "Doutor",
    r"\bDra\.": "Doutora",
    r"\bProf\.": "Professor",
    r"\bProfa\.": "Professora",
    r"\bp[aá]g\.": "pagina",
    r"\bp[aá]gs\.": "paginas",
    r"\bcap\.": "capitulo",
    r"\bvol\.": "volume",
    r"\bfig\.": "figura",
    r"\btab\.": "tabela",
    r"\betc\.": "etcetera",
    r"\bex\.": "exemplo",
    r"\bobs\.": "observacao",
    r"\baprox\.": "aproximadamente",
    r"\bmin\.": "minutos",
    r"\bseg\.": "segundos",
}

_ABBREV_EN: dict[str, str] = {
    r"\bMr\.": "Mister",
    r"\bMrs\.": "Missus",
    r"\bMs\.": "Ms",
    r"\bDr\.": "Doctor",
    r"\bProf\.": "Professor",
    r"\bvs\.": "versus",
    r"\betc\.": "et cetera",
    r"\be\.g\.": "for example",
    r"\bi\.e\.": "that is",
}

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HYPHEN_BREAK_RE = re.compile(r"([A-Za-zÀ-ÿ]+)-\s*\n\s*([A-Za-zÀ-ÿ]+)")
_SINGLE_NEWLINE_RE = re.compile(r"(?<!\n)\n(?!\n)")
_CURRENCY_BRL_RE = re.compile(r"R\$\s*(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?)")
_PERCENT_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
_INT_NUMBER_RE = re.compile(r"\b(\d{1,9})\b")


def _num2words_lang(lang_code: str) -> str:
    low = lang_code.lower()
    if low.startswith("pt"):
        return "pt_BR"
    if low.startswith("es"):
        return "es"
    if low.startswith("fr"):
        return "fr"
    if low.startswith("it"):
        return "it"
    return "en"


def _expand_brl(match: re.Match[str], n2w_lang: str) -> str:
    raw = match.group(1).replace(".", "").replace(",", ".")
    try:
        val = float(raw)
        if n2w_lang == "pt_BR":
            reais = int(val)
            centavos = round((val - reais) * 100)
            reais_txt = num2words(reais, lang="pt_BR")
            unit = "real" if reais == 1 else "reais"
            if centavos > 0:
                cent_txt = num2words(centavos, lang="pt_BR")
                c_unit = "centavo" if centavos == 1 else "centavos"
                return f"{reais_txt} {unit} e {cent_txt} {c_unit}"
            return f"{reais_txt} {unit}"
        return f"{num2words(val, lang=n2w_lang)} reais"
    except Exception:
        return match.group(0)


def _expand_percent(match: re.Match[str], n2w_lang: str) -> str:
    raw = match.group(1).replace(",", ".")
    try:
        val = float(raw) if "." in raw else int(raw)
        spoken = num2words(val, lang=n2w_lang)
        suffix = "por cento" if n2w_lang == "pt_BR" else "percent"
        return f"{spoken} {suffix}"
    except Exception:
        return match.group(0)


def _expand_int(match: re.Match[str], n2w_lang: str) -> str:
    raw = match.group(1)
    try:
        val = int(raw)
        if val > 999_999_999:
            return raw
        return num2words(val, lang=n2w_lang)
    except Exception:
        return raw


def normalize_text_for_tts(
    text: str,
    lang_code: str = "pt-br",
    normalize_numbers: bool = True,
) -> str:
    """Limpa e normaliza texto extraido para leitura natural sem artefatos de layout."""
    # Normaliza quebras de linha Windows/Mac
    s = text.replace("\r\n", "\n").replace("\r", "\n")

    # Deshifenizacao de palavras quebradas entre linhas em PDFs
    s = _HYPHEN_BREAK_RE.sub(r"\1\2", s)

    # Junta quebras de linha simples dentro do mesmo paragrafo
    s = _SINGLE_NEWLINE_RE.sub(" ", s)

    # Remove URLs longas substituindo por pausa/indicador curto
    s = _URL_RE.sub("", s)

    # Normaliza aspas e travessoes tipograficos
    s = (
        s.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u00a0", " ")
        .replace("\u200b", "")
    )

    # Expande abreviacoes comuns para evitar pausas erradas de ponto final
    abbrevs = _ABBREV_PT if lang_code.lower().startswith("pt") else _ABBREV_EN
    for pattern, replacement in abbrevs.items():
        s = re.sub(pattern, replacement, s)

    if normalize_numbers:
        n2w_lang = _num2words_lang(lang_code)
        s = _CURRENCY_BRL_RE.sub(lambda m: _expand_brl(m, n2w_lang), s)
        s = _PERCENT_RE.sub(lambda m: _expand_percent(m, n2w_lang), s)
        s = _INT_NUMBER_RE.sub(lambda m: _expand_int(m, n2w_lang), s)

    # Limpa espacos duplicados preservando quebras de paragrafo (\n\n)
    paragraphs = []
    for para in re.split(r"\n{2,}", s):
        cleaned = re.sub(r"[ \t]+", " ", para).strip()
        if cleaned:
            paragraphs.append(cleaned)

    return "\n\n".join(paragraphs)
