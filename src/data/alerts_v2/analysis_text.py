"""The two boxes of "Análisis inteligente": Diagnóstico and Comprobaciones recomendadas.

A V2 analysis is one text with fixed headers (``Alerta:``, ``Fuente:``, ``Severidad:``,
``Análisis:``, ``Hechos observados y evidencia:``, ``Contexto de decisión:``,
``Comprobaciones recomendadas:``, ``Limitaciones:``, ``Acción:``). There is no probable cause and
no verification question in it, so only two parts are read:

* **Diagnóstico**: the text under ``Análisis:``;
* **Comprobaciones recomendadas**: the bullets under ``Comprobaciones recomendadas:``.

A text without those headers (the CDA template, some live texts) goes whole into Diagnóstico and
has no checks. The text is shown as delivered: nothing is rewritten, rounded or completed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, List, Optional

import pandas as pd


@dataclass(frozen=True)
class ParsedAnalysis:
    diagnosis: Optional[str] = None
    checks: List[str] = field(default_factory=list)


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in plain if not unicodedata.combining(char))


# The nine headers, folded (case and accents ignored), in the order the text carries them.
_HEADERS = (
    "alerta", "fuente", "severidad", "analisis", "hechos observados y evidencia",
    "contexto de decision", "comprobaciones recomendadas", "limitaciones", "accion",
)
_HEADER_LINE = re.compile(r"^\s*([^:\n]{3,40}?)\s*:\s*(.*)$")
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+(.*)$")


def _header_of(line: str):
    """``(folded header, rest of the line)`` when ``line`` opens one of the nine sections."""
    match = _HEADER_LINE.match(line)
    if not match:
        return None
    name = _fold(match.group(1)).strip()
    # "Severidad: Media | Prioridad: P3" shares its line with a second pair: only the first counts.
    return (name, match.group(2)) if name in _HEADERS else None


def _sections(text: str) -> dict:
    """``{folded header: [lines]}`` of a text; the first line of a section is what follows its colon."""
    sections: dict = {}
    current = None
    for line in text.splitlines():
        header = _header_of(line)
        if header is not None:
            current = header[0]
            sections.setdefault(current, [])
            if header[1].strip():
                sections[current].append(header[1].strip())
        elif current is not None:
            sections[current].append(line.rstrip())
    return sections


def _bullets(lines: List[str]) -> List[str]:
    """The bullets of a section. A line that is not a bullet continues the previous one; text before
    the first bullet is kept as a bullet of its own so nothing delivered is dropped."""
    items: List[str] = []
    for line in lines:
        if not line.strip():
            continue
        match = _BULLET.match(line)
        if match:
            items.append(match.group(1).strip())
        elif items:
            items[-1] = f"{items[-1]} {line.strip()}"
        else:
            items.append(line.strip())
    return [item for item in items if item]


def parse_analysis(text: Any) -> ParsedAnalysis:
    """Split an analysis text into its two displayed parts (see the module docstring)."""
    if text is None or (not isinstance(text, (list, tuple)) and pd.isna(text)):
        return ParsedAnalysis()
    value = str(text).strip()
    if not value:
        return ParsedAnalysis()
    sections = _sections(value)
    analysis = sections.get("analisis")
    checks = sections.get("comprobaciones recomendadas")
    if analysis is None and checks is None:
        return ParsedAnalysis(diagnosis=value)
    diagnosis = "\n".join(line for line in (analysis or []) if line.strip()).strip() or None
    if diagnosis is None and analysis is None:
        diagnosis = value
    return ParsedAnalysis(diagnosis=diagnosis, checks=_bullets(checks or []))
