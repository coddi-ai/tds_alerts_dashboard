"""Mailing Spec 2: the mail of one alert (EMIN). Rendering only: the evidence is passed in, nothing is read or sent."""

import html as html_module
import re

import pandas as pd
import pytest

from src.mailing import per_alert_engine, per_alert_mail as mail
from src.mailing.per_alert_context import TRIGGER_EVENT, TRIGGER_MIXED, TRIGGER_OIL, trigger_kind


def plain(html: str) -> str:
    text = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text.replace("&nbsp;", " "))
    return re.sub(r"\s+", " ", html_module.unescape(text)).strip()


def context(**overrides):
    base = {
        "client": "emin", "alert_id": "F-1", "unit": "CT-245", "system": "Sistema de Motor", "component": None,
        "trigger_type": "Telemetria", "trigger_kind": TRIGGER_EVENT, "severity": "high",
        "observation_time_utc": "2026-12-15T13:30:00+00:00", "creation_time_utc": "2026-12-15T16:00:00+00:00",
        "diagnosis": {"diagnostico": "La temperatura subió.", "causa_probable": "Filtro obstruido.\nBomba gastada."},
        "causes": {"trigger_var_labels": "Temperatura de refrigerante", "dominio": "Térmico", "grupo_evento": "Motor"},
        "deep_link": "https://dash.example/alertas?alert=F-1", "oil_reference": None,
    }
    base.update(overrides)
    return base


def events(empty=False, recent=42.5, previous=30.0, chip="up"):
    days = list(pd.date_range("2026-12-02", "2026-12-15", freq="D"))
    n = len(days)
    zeros = [0] * n
    return mail.EventEvidence(days=days, low=zeros if empty else [1] * n, medium=zeros if empty else [0] * (n - 1) + [3],
                              high=zeros if empty else [0] * (n - 1) + [2], recent=recent, previous=previous,
                              chip=chip, empty=empty)


def oil(limit=15.0, values=(4.0, 6.0, 18.5)):
    dates = pd.date_range("2026-09-01", periods=len(values), freq="30D")
    return mail.OilEvidence(found=True, compartment="motor", oil_hours=250, status="Alerta", anomaly="Hierro alto",
                            sample_date=dates[-1], analyte="Hierro", symbol="Fe", unit="ppm", limit=limit,
                            samples=[{"date": d, "value": v} for d, v in zip(dates, values)])


def build(ctx=None, **kwargs):
    kwargs.setdefault("load_evidence", False)
    return mail.build_mail(ctx or context(), **kwargs)


def test_trigger_kind_reads_the_published_trigger_type():
    assert trigger_kind("Telemetria") == TRIGGER_EVENT and trigger_kind("Telemetría") == TRIGGER_EVENT
    assert trigger_kind("Mixto") == TRIGGER_MIXED and trigger_kind("Tribología") == TRIGGER_OIL
    assert trigger_kind(None) == TRIGGER_EVENT and trigger_kind("raro") == TRIGGER_EVENT


def test_subject_with_and_without_system():
    assert build(events=events()).subject == "EMIN · Nueva alerta · CT-245 (Sistema de Motor)"
    assert build(context(system=None), events=events()).subject == "EMIN · Nueva alerta · CT-245"


def test_headline_does_not_repeat_the_word_sistema():
    assert mail.headline_text("CT-245", "Sistema de Motor") == "CT-245 generó una alerta en el sistema de Motor"
    assert mail.headline_text("CT-245", "Frenos") == "CT-245 generó una alerta en el sistema Frenos"
    assert mail.headline_text("CT-245", None) == "CT-245 generó una alerta"


def test_event_mail_content():
    content = build(events=events())
    text = plain(content.html)
    for expected in (
        "Temperatura de refrigerante · 15-12-2026 10:30. Le pedimos revisar la unidad.",   # preview, Santiago time
        "NUEVA ALERTA · EMIN", "CT-245 generó una alerta en el sistema de Motor",
        "Detectada el 15-12-2026 a las 13:00 (hora de Santiago)",
        "Unidad CT-245", "Severidad Alta", "Sistema Sistema de Motor", "Evento Temperatura de refrigerante",
        "Observada 15-12-2026 10:30", "Detectada 15-12-2026 13:00",
        "Qué ocurrió La temperatura subió.", "Posibles causas Filtro obstruido. Bomba gastada.",
        "fueron redactados por IA", "Dominio Térmico", "Grupo de evento Motor",
        "Eventos por día · últimos 14 días", "Alerta · 15-12", "42,5 %", "30,0 %", "Sube ↑",
        "Ver la alerta en el dashboard", "Se envía un correo por alerta, dentro de las 24 horas",
    ):
        assert expected in text, expected
    assert 'href="https://dash.example/alertas?alert=F-1"' in content.html
    assert 'href="mailto:tds@coddi.ai"' in content.html
    assert "Muestra de aceite" not in text and "Límite" not in text
    assert content.meta["events"] == "chart" and content.meta["oil"] is None and content.meta["trigger_kind"] == "event"


def test_severity_row_only_with_a_severity():
    assert "Severidad" in plain(build(events=events()).html)
    assert "Media" in plain(build(context(severity="medium"), events=events()).html)
    text = plain(build(context(severity=None), events=events()).html)
    assert "Severidad" not in text


def test_the_alert_day_column_carries_the_total_and_the_scale_is_round():
    chart = mail.event_chart(events())
    last = chart["columns"][-1]
    assert last["alert"] and last["bold"] and last["total"] == 6 and last["label"] == "15-12"
    assert chart["top"] == mail.nice_top(6) and chart["top"] >= 6
    assert all(c["space"] + sum(s["height"] for s in c["segments"]) == chart["height"] for c in chart["columns"])


def test_no_events_and_no_data_are_stated():
    assert "Sin eventos en los últimos 14 días" in plain(build(events=events(empty=True)).html)
    text = plain(build(events=None).html)
    assert "Eventos por día · últimos 14 días" in text and "No disponible" in text


def test_nothing_to_compare_shows_a_dash():
    text = plain(build(events=events(recent=None, previous=None, chip=None)).html)
    assert "— de los eventos" in text or text.count("—") >= 2


def test_mixed_alert_shows_both_evidences():
    content = build(context(trigger_kind=TRIGGER_MIXED), events=events(), oil=oil())
    text = plain(content.html)
    assert "Eventos por día · últimos 14 días" in text
    assert "Hierro (Fe) en aceite de motor · últimas 3 muestras" in text
    assert "Límite 15 ppm" in text and "18,5 ppm" in text and "la última muestra lo supera." in text
    assert "Compartimento Motor" in text and "Horas de aceite 250 h" in text and "Estado de la muestra Alerta" in text
    assert content.meta["oil"] == "chart"
    assert len(mail.oil_chart(oil())["columns"]) == mail.OIL_SAMPLES   # padded to four slots


def test_oil_alert_uses_the_sample_date_and_the_anomaly():
    text = plain(build(context(trigger_kind=TRIGGER_OIL), oil=oil(values=(18.5,))).html)
    assert "Evento Hierro alto" in text and "Observada Muestra del 01-09-2026" in text
    assert "Hierro (Fe) en aceite de motor · última muestra" in text
    assert "Eventos por día" not in text


def test_oil_without_a_limit_says_so():
    text = plain(build(context(trigger_kind=TRIGGER_OIL), oil=oil(limit=None)).html)
    assert "Límite no disponible para este componente" in text and "Cada barra es una muestra de laboratorio." in text


def test_oil_sample_not_found_is_unavailable():
    content = build(context(trigger_kind=TRIGGER_OIL), oil=mail.OilEvidence(found=False))
    assert "Muestra de aceite No disponible" in plain(content.html) and content.meta["oil"] == "unavailable"


def test_missing_diagnosis_drops_the_ai_note():
    text = plain(build(context(diagnosis={}), events=events()).html)
    assert "Qué ocurrió No disponible" in text and "Posibles causas No disponible" in text
    assert "redactados por IA" not in text


def test_missing_detection_time_reads_unavailable_and_drops_the_subtitle():
    text = plain(build(context(creation_time_utc=None), events=events()).html)
    assert "Detectada No disponible" in text and "Detectada el" not in text


def test_alert_text_is_escaped():
    evil = '<script>alert(1)</script>'
    content = build(context(unit="<b>U</b>", diagnosis={"diagnostico": evil, "causa_probable": evil},
                            causes={"trigger_var_labels": evil}), events=events())
    assert "<script>" not in content.html and "&lt;script&gt;" in content.html and "<b>U</b>" not in content.html


def test_email_is_email_safe_html():
    html = build(context(trigger_kind=TRIGGER_MIXED), events=events(), oil=oil()).html
    for forbidden in ("display:flex", "display:grid", "<svg", "<script", "<link", "@import", "<style", "<img",
                      "javascript:", "src="):
        assert forbidden not in html, forbidden


def test_shadow_mode_keeps_the_rendered_mail_in_the_context(monkeypatch):
    monkeypatch.setattr(mail, "event_evidence", lambda *a, **k: events())
    ctx = context()
    per_alert_engine.render_shadow_mail(ctx)
    assert ctx["shadow_mail"]["subject"] == "EMIN · Nueva alerta · CT-245 (Sistema de Motor)"
    assert "CT-245" in ctx["shadow_mail"]["html"] and ctx["shadow_mail"]["meta"]["alert_id"] == "F-1"
    assert "@" not in ctx["shadow_mail"]["subject"]


def test_a_shadow_rendering_failure_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(mail, "build_mail", boom)
    ctx = context()
    per_alert_engine.render_shadow_mail(ctx)
    assert "shadow_mail" not in ctx


def test_events_that_stop_before_the_alert_day_are_flagged_not_drawn_as_zero():
    data = events()
    data.data_until = pd.Timestamp("2026-12-09")
    assert "Los eventos registrados llegan hasta el 09-12-2026" in plain(build(events=data).html)
    data.data_until = pd.Timestamp("2026-12-15")
    assert "Los eventos registrados llegan hasta" not in plain(build(events=data).html)


def test_the_footer_names_the_client_of_the_alert():
    text = plain(build(context(client="capstone", severity=None), events=events()).html)
    assert "activado para Capstone." in text and "activado para EMIN" not in text


def test_the_limit_line_is_at_the_same_height_in_every_column_and_never_splits_the_label():
    chart = mail.oil_chart(oil(limit=2.5, values=(2.2, 2.0, 2.3, 2.7)))
    for column in chart["columns"]:
        heights = [b["height"] for b in column["bands"]]
        line_at = sum(heights[[b["line"] for b in column["bands"]].index(True):])
        assert line_at == mail._px(2.5, mail.nice_top(2.7))
        labels = [b for b in column["bands"] if b["label"]]
        assert len(labels) == (1 if column["value"] else 0)
        assert all(b["height"] >= 16 for b in labels)
