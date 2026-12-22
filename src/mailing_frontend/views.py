"""What the mailing management frontend shows and changes (mailing Spec 3, change 4), without Flask.

* :func:`overview_rows`  one row per service x client: enabled, schedule, next send, last outcome and its reason.
* :func:`edit_recipients` / :func:`edit_settings`  build the new configuration from a form and save it through the
  config store (validation, ``If-Match`` against the version the admin read, audit entry naming the admin).

Nothing here logs an e-mail address.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from src.mailing import config, config_store, periods, state_store, store_migration

OUTCOME_LABELS = {"sent": "Enviado", "gated": "Detenido por el control", "failed": "Falló", "unknown": "Resultado desconocido",
                  "claimed": "En curso", "none": "Sin envíos registrados"}
FLEET_KIND_LABELS = {"critical": "Problemas críticos", "evolution": "Evolución", "probe": "Sonda de disponibilidad"}
SERVICE_LABELS = {"weekly_summary": "Resumen semanal", "per_alert": "Correo por alerta", "fleet": "Flota (EMIN)"}
FIXED_SETTINGS = (
    ("Zona horaria", "America/Santiago"),
    ("Periodo del resumen semanal", "La última semana completa de lunes a domingo"),
    ("Límite del correo por alerta", "24 horas desde la creación, siempre primero"),
    ("Regla del control del particionador", "La corrida más reciente antes del envío, por cliente"),
    ("Envío solo desde producción", "Sí"),
    ("Plantillas y textos", "En el código"),
    ("Transporte", "Lambda de correo (configuración del despliegue)"),
)


@dataclass
class OverviewRow:
    service: str
    service_label: str
    client: str
    enabled: bool
    schedule: str
    next_send: Optional[str]
    last_outcome: str = "none"
    last_reason: Optional[str] = None
    last_at: Optional[str] = None
    detail: Dict[str, str] = field(default_factory=dict)

    @property
    def outcome_label(self) -> str:
        return OUTCOME_LABELS.get(self.last_outcome, self.last_outcome)


# --------------------------------------------------------------------------- schedule helpers


def next_weekly(weekday: str, at: str, now: datetime) -> datetime:
    """The next moment ``weekday`` ``at`` (Santiago) strictly after ``now``."""
    local = now.astimezone(periods.chile_tz())
    target = config.WEEKDAYS.index(weekday.lower())
    hour, minute = (int(part) for part in at.split(":"))
    for offset in range(0, 8):
        day = local.date() + timedelta(days=offset)
        if day.weekday() != target:
            continue
        moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=periods.chile_tz())
        if moment > local:
            return moment
    day = local.date() + timedelta(days=7)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=periods.chile_tz())


def _format(moment: Optional[datetime]) -> Optional[str]:
    if moment is None:
        return None
    names = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    return f"{names[moment.weekday()]} {moment.strftime('%d-%m-%Y %H:%M')}"


def _weekday_es(weekday: str) -> str:
    names = dict(zip(config.WEEKDAYS, ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")))
    return names.get(weekday.lower(), weekday)


# --------------------------------------------------------------------------- last outcomes


def _normalize_outcome(service: str, record: dict) -> tuple:
    status = str(record.get("status") or "")
    detail = record.get("detail") or record.get("reason")
    if status in ("ok", "sent", "activated"):
        return "sent", detail
    if status == "gated" or (status == "failed" and detail and ("partitioner dependency" in detail or "no alerts" in detail)):
        return "gated", detail
    if status in ("unknown",):
        return "unknown", detail
    if status in ("running", "sending", "claimed"):
        return "claimed", detail
    if status == "failed":
        return "failed", detail
    return status or "none", detail


def _records() -> List[dict]:
    """Every slot record, from where reads come (the state store, or the files)."""
    found: List[dict] = []
    if state_store.store_decides():
        from src.mailing import store_backend

        backend = store_backend.get_backend()
        for key in state_store.list_claims():
            item = backend.get(key)
            if item:
                found.append(item[0])
        return found
    for _key, record, _source in store_migration.legacy_records():
        if record and "slot_key" in record:
            found.append(record)
    return found


def last_outcomes() -> Dict[tuple, dict]:
    """``(service, client) -> newest record`` (fleet kinds stay apart: ``fleet_critical`` ...)."""
    newest: Dict[tuple, dict] = {}
    for record in _records():
        service = record.get("service")
        if service == "high_severity_check":
            service = "per_alert"
        elif service in ("high_severity_activation", "weekly_summary_erratum"):
            continue
        client = record.get("client")
        stamp = str(record.get("finished_at") or record.get("claimed_at") or "")
        key = (service, client)
        if key not in newest or stamp > str(newest[key].get("finished_at") or newest[key].get("claimed_at") or ""):
            newest[key] = record
    return newest


# --------------------------------------------------------------------------- overview


def overview_rows(now: Optional[datetime] = None, doc: Optional[dict] = None) -> List[OverviewRow]:
    now = now or periods.now_local()
    doc = doc or config_store.effective()
    outcomes = last_outcomes()
    rows: List[OverviewRow] = []

    def finish(row: OverviewRow, key: tuple) -> OverviewRow:
        record = outcomes.get(key)
        if record:
            row.last_outcome, row.last_reason = _normalize_outcome(key[0], record)
            row.last_at = str(record.get("finished_at") or record.get("claimed_at") or "") or None
        return row

    for client, entry in sorted(doc["services"]["weekly_summary"]["clients"].items()):
        schedule = f"{_weekday_es(entry['weekday'])} {entry['time']}"
        nxt = _format(next_weekly(entry["weekday"], entry["time"], now)) if entry["enabled"] else None
        rows.append(finish(OverviewRow("weekly_summary", SERVICE_LABELS["weekly_summary"], client, entry["enabled"],
                                       schedule, nxt), ("weekly_summary", client)))
    from src.data import partition_scheduler

    slots = partition_scheduler.load_settings().times
    for client, entry in sorted(doc["services"]["per_alert"]["clients"].items()):
        checks = [(datetime.combine(now.date(), slot) + timedelta(minutes=config.HIGH_SEVERITY_CHECK_OFFSET_MINUTES)).time()
                  for slot in slots]
        schedule = "después de cada corrida del particionador (" + ", ".join(c.strftime("%H:%M") for c in checks) + ")"
        nxt = None
        if entry["enabled"]:
            local = now.astimezone(periods.chile_tz())
            upcoming = [datetime.combine(local.date() + timedelta(days=d), c, tzinfo=periods.chile_tz())
                        for d in (0, 1) for c in checks]
            nxt = _format(min(m for m in upcoming if m > local))
        rows.append(finish(OverviewRow("per_alert", SERVICE_LABELS["per_alert"], client, entry["enabled"], schedule, nxt),
                           ("per_alert", client)))
    for client, entry in sorted(doc["services"]["fleet"]["clients"].items()):
        for kind in ("probe", "critical", "evolution"):
            slot = entry[kind]
            nxt = _format(next_weekly(slot["weekday"], slot["time"], now)) if entry["enabled"] else None
            row = OverviewRow("fleet", f"{SERVICE_LABELS['fleet']} · {FLEET_KIND_LABELS[kind]}", client, entry["enabled"],
                              f"{_weekday_es(slot['weekday'])} {slot['time']}", nxt)
            rows.append(finish(row, (f"fleet_{kind}", client)))
    return rows


# --------------------------------------------------------------------------- edits


class EditError(ValueError):
    pass


def current_or_seed() -> tuple:
    """``(document, version)`` to edit: the stored version, or None when the store is not seeded."""
    found = config_store.read_current()
    if not found:
        return None, None
    return found[0], int(found[0].get("version", 0))


def edit_recipients(list_name: str, action: str, form: Dict[str, str], expected_version: int, actor: str) -> dict:
    """``action``: ``add`` / ``rename`` / ``disable`` / ``enable`` / ``remove``. Returns the saved document."""
    doc, _ = current_or_seed()
    if doc is None:
        raise EditError("La configuración no está inicializada.")
    new = copy.deepcopy(doc)
    contacts = new.setdefault("recipients", {}).setdefault(list_name, [])
    email = str(form.get("email") or "").strip()
    match = [c for c in contacts if c.get("email", "").lower() == email.lower()]
    if action == "add":
        group = form.get("group") or config.GROUP_CLIENT
        contact = {"name": str(form.get("name") or "").strip(), "email": email, "group": group, "enabled": True}
        if group == config.GROUP_TECHNICAL:
            contact["locked"] = False
        contacts.append(contact)
    elif not match:
        raise EditError("El contacto no está en la lista.")
    elif action == "rename":
        match[0]["name"] = str(form.get("name") or "").strip()
    elif action in ("disable", "enable"):
        match[0]["enabled"] = action == "enable"
    elif action == "remove":
        contacts.remove(match[0])
    else:
        raise EditError("Acción desconocida.")
    return config_store.save(new, expected_version, actor)


def _bool(form: Dict[str, str], name: str) -> bool:
    return str(form.get(name, "")).lower() in ("1", "true", "on", "yes", "si", "sí")


def edit_settings(form: Dict[str, str], expected_version: int, actor: str) -> dict:
    """Form fields: ``weekly.{client}.{enabled|weekday|time|require_alerts}``, ``per_alert.{client}.enabled``,
    ``fleet.{client}.enabled``, ``fleet.{client}.{kind}.{weekday|time}``, ``technical.grace_minutes``,
    ``technical.retry_delays`` (comma separated seconds)."""
    doc, _ = current_or_seed()
    if doc is None:
        raise EditError("La configuración no está inicializada.")
    new = copy.deepcopy(doc)
    for client, entry in new["services"]["weekly_summary"]["clients"].items():
        prefix = f"weekly.{client}."
        if prefix + "weekday" in form:
            entry["enabled"] = _bool(form, prefix + "enabled")
            entry["require_alerts"] = _bool(form, prefix + "require_alerts")
            entry["weekday"] = form[prefix + "weekday"].strip().lower()
            entry["time"] = form[prefix + "time"].strip()
    for client, entry in new["services"]["per_alert"]["clients"].items():
        if f"per_alert.{client}.present" in form:
            entry["enabled"] = _bool(form, f"per_alert.{client}.enabled")
    for client, entry in new["services"]["fleet"]["clients"].items():
        if f"fleet.{client}.present" in form:
            entry["enabled"] = _bool(form, f"fleet.{client}.enabled")
            for kind in ("probe", "critical", "evolution"):
                entry[kind] = {"weekday": form[f"fleet.{client}.{kind}.weekday"].strip().lower(),
                               "time": form[f"fleet.{client}.{kind}.time"].strip()}
    if "technical.grace_minutes" in form:
        try:
            new["technical"]["grace_minutes"] = int(form["technical.grace_minutes"])
            raw = str(form.get("technical.retry_delays") or "").strip()
            new["technical"]["retry_delays"] = [float(part) for part in raw.split(",") if part.strip()]
        except ValueError as exc:
            raise EditError("Los valores técnicos deben ser números.") from exc
    return config_store.save(new, expected_version, actor)


def allowed_manual_recipients(client: str) -> List[dict]:
    """Contacts a manual send may target. Outside production, Coddi contacts only (decision D-6)."""
    from src.mailing import recipients

    contacts = [r.to_dict() for r in recipients.list_recipients(client)]
    if not config.is_production():
        contacts = [c for c in contacts if c["group"] != config.GROUP_CLIENT]
    return contacts


def today() -> date:
    return periods.today_local()
