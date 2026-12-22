"""The sections of an alert's IA message (diagnosis, probable cause, actions, verification) (mailing Spec 3, change 1.2).

Moved out of ``dashboard/components/alerts_tables.py`` so the mails can use it without importing Dash;
``alerts_tables`` imports it back, so the pages are unchanged.
"""

from __future__ import annotations

import ast  # noqa: F401
import json
import re
from functools import lru_cache
from typing import Dict

import pandas as pd

from src.alerts_display.labels import translate_component_label
from src.alerts_display.systems import FEATURE_NAMES_ES
from src.i18n import t  # noqa: F401
from src.utils.logger import get_logger

logger = get_logger("dashboard.components.alerts_tables")


@lru_cache(maxsize=4)
def _signal_pattern(keys: tuple) -> "re.Pattern":
    """One regex matching any signal key as a whole token, longest key first."""
    ordered = sorted(keys, key=len, reverse=True)
    return re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(key) for key in ordered) + r")(?![A-Za-z0-9_])"
    )


def _translate_signal_text(value: object) -> str:
    """Translate canonical Capstone signal keys in client-facing text.

    One pass over the text with a single compiled pattern (it used to run one `re.sub`, with a
    freshly built pattern, per key and per message: ~1 ms per IA message, three times per General
    refresh). The pattern is keyed on the current keys, so a label added to
    ``FEATURE_NAMES_ES`` at runtime is picked up.
    """
    text = "" if value is None else str(value)
    if not FEATURE_NAMES_ES:
        return text
    return _signal_pattern(tuple(FEATURE_NAMES_ES)).sub(
        lambda match: FEATURE_NAMES_ES[match.group(0)], text
    )


def _clean_text(value: object) -> str:
    """Text of a nullable string field; null, NaN and the usual null spellings give ''."""
    if value is None or isinstance(value, (list, tuple, dict)):
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null", "<na>"} else text


def _translate_system(value: object) -> str:
    mapping = {"motor": "Motor", "Motor": "Motor"}
    key = str(value or "").strip()
    return mapping.get(key, key or "Sin sistema")


def _translate_component(value: object) -> str:
    return translate_component_label(value)


def parse_ia_message_sections(mensaje_ia: str) -> Dict[str, str]:
    """
    Separa el mensaje de IA en las secciones útiles para el cliente usando regex.
    
    Args:
        mensaje_ia: Texto completo generado por la IA
        
    Returns:
        dict con diagnóstico, causa probable, acciones y verificación.
        ``verificacion`` es la pregunta de verificación que el generador publica
        en su propio campo (``verification_question`` del JSON estructurado);
        queda vacía cuando el mensaje no la trae y nunca se extrae del texto de
        ``acciones``. El nivel de riesgo no se calcula ni se expone en Alertas.
    """
    sections = {
        'diagnostico': '',
        'causa_probable': '',
        'acciones': '',
        'verificacion': ''
    }
    
    if not mensaje_ia or pd.isna(mensaje_ia):
        return sections

    # Capstone stores the structured IA contract as JSON. Decode it before
    # applying the legacy CDA section regex so the cards show readable
    # diagnosis and recommendation instead of raw JSON fragments.
    try:
        parsed = json.loads(str(mensaje_ia))
        if isinstance(parsed, dict) and any(
            key in parsed for key in ("diagnostic", "recommended_actions", "evidence")
        ):
            sections['diagnostico'] = _translate_signal_text(
                str(parsed.get('diagnostic') or '').strip()
            )
            actions = parsed.get('recommended_actions') or parsed.get('actions') or []
            if isinstance(actions, (list, tuple)):
                sections['acciones'] = _translate_signal_text(
                    '\n'.join(str(item).strip() for item in actions if str(item).strip())
                )
            else:
                sections['acciones'] = _translate_signal_text(str(actions).strip())
            sections['verificacion'] = _translate_signal_text(
                _clean_text(parsed.get('verification_question'))
            )
            sections['causa_probable'] = (
                t("alerts_tables.no_se_infiere_una_causa_probable")
            )
            return sections
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    
    # Patrones para identificar secciones (case insensitive)
    patterns = {
        'diagnostico': r'(?:DIAGNÓSTICO|DIAGNOSTICO)[:\s](.+?)(?=(?:CAUSA|RIESGO|ACCIONES|$))',
        'causa_probable': r'(?:CAUSA PROBABLE|CAUSA)[:\s](.+?)(?=(?:RIESGO|ACCIONES|$))',
        'acciones': r'(?:ACCIONES CLARAS|ACCIONES RECOMENDADAS|ACCIONES)[:\s](.+?)$'
    }
    
    try:
        for key, pattern in patterns.items():
            match = re.search(pattern, mensaje_ia, re.IGNORECASE | re.DOTALL)
            if match:
                text = match.group(1).strip()
                text = re.sub(r'^[:\-\s]+', '', text)
                # Remove "DIRECTO" from diagnostico if present (case sensitive)
                if key == 'diagnostico':
                    text = text.replace('DIRECTO:', '').strip()
                    # Clean up any extra spaces
                    text = re.sub(r'\s+', ' ', text)
                sections[key] = _translate_signal_text(text)
        
        # Fallback: dividir por párrafos si no se encontraron secciones
        if not any([sections['diagnostico'], sections['causa_probable'], sections['acciones']]):
            paragraphs = [p.strip() for p in mensaje_ia.split('\n\n') if p.strip()]
            if len(paragraphs) >= 1:
                sections['diagnostico'] = _translate_signal_text(paragraphs[0])
            if len(paragraphs) >= 2:
                sections['causa_probable'] = _translate_signal_text(paragraphs[1])
            if len(paragraphs) >= 3:
                sections['acciones'] = _translate_signal_text('\n'.join(paragraphs[2:]))
    
    except Exception as e:
        logger.warning(f"Error parseando mensaje IA: {e}")
        sections['diagnostico'] = _translate_signal_text(mensaje_ia)
    
    return sections
