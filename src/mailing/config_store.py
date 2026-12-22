"""The mailing config store (mailing Spec 2, change 2): recipients and editable settings, versioned and audited.

Key layout (``store_backend``), per environment:

    mailing/{environment}/config/current.json                 the version in force
    mailing/{environment}/config/versions/{000001}.json       every version ever saved (kept)
    mailing/{environment}/config/audit/{utc}_{000001}.json    who, when, old value, new value, effective from

Content: per service and client, the editable settings of plan §10.2 (weekly summary ``enabled`` / ``weekday`` /
``time`` / ``require_alerts``; per-alert ``enabled`` and added criteria; fleet ``enabled`` and the weekday and time of
probe, critical and evolution), the technical settings (grace window, retry waits, within bounds) and the recipient
lists ``weekly_summary/{client}``, ``per_alert/{client}``, ``fleet_critical/{client}``, ``fleet_evolution/{client}``.
Each contact: name, e-mail, group (``client`` / ``coddi_technical`` / ``coddi_management``), ``enabled``, and
``locked`` / ``optional`` for the Coddi technical contacts (as today's registry).

Fixed items (time zone, weekly period, 24-hour limit, gate rule, production-only, templates, transport) are NOT here.

Where the mails read their configuration: ``MAILING_CONFIG_SOURCE`` = ``code`` (default: today's constants, through
:func:`build_seed`, read live on every call) | ``store`` (this store, read at every scheduler tick; when it cannot be
read, the last good version is used for at most 24 hours, then the services stop and it is logged). A production
process refuses to read the configuration from a local file (only from S3).

Privacy: the object holds e-mail addresses. It lives outside the mirrored prefix, and nothing here logs its body.
"""

from __future__ import annotations

import copy
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.utils.logger import get_logger

from . import config, store_backend
from .store_backend import StoreUnavailable

logger = get_logger(__name__)

SCHEMA = "mailing-config.v1"
SOURCE_CODE, SOURCE_STORE = "code", "store"

SERVICE_WEEKLY = "weekly_summary"
SERVICE_PER_ALERT = "per_alert"
SERVICE_FLEET = "fleet"
FLEET_KINDS = ("probe", "critical", "evolution")
LIST_FLEET_CRITICAL = "fleet_critical"
LIST_FLEET_EVOLUTION = "fleet_evolution"
LIST_SERVICES = (SERVICE_WEEKLY, SERVICE_PER_ALERT, LIST_FLEET_CRITICAL, LIST_FLEET_EVOLUTION)

GROUP_CLIENT, GROUP_TECHNICAL, GROUP_MANAGEMENT = config.GROUP_CLIENT, config.GROUP_TECHNICAL, config.GROUP_MANAGEMENT
GROUPS = (GROUP_CLIENT, GROUP_TECHNICAL, GROUP_MANAGEMENT)

GRACE_BOUNDS = (5, 60)            # minutes
RETRY_COUNT_BOUNDS = (0, 5)
RETRY_WAIT_BOUNDS = (5.0, 900.0)  # seconds
LAST_GOOD_FOR = timedelta(hours=24)

# CDA: present, disabled, until the owner gives recipients, day, time and the empty-week rule (D-4; F-03).
# CDA (mailing Spec 1, change 1.2 and O-3 defaults): present but disabled, Wednesday 08:30, an empty week is not sent, and
# no recipients until the owner provides them (an enabled mail with no enabled recipient is refused by `validate`).
CDA_SEED = {"enabled": False, "weekday": "wednesday", "time": "08:30", "require_alerts": True}

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ConfigError(ValueError):
    """The configuration does not pass validation. ``problems`` lists every reason."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class ConfigConflict(RuntimeError):
    """The configuration changed since it was read (a concurrent edit): reload and redo the change."""


class ConfigUnavailable(RuntimeError):
    """No usable configuration (store unreachable and no last good version younger than 24 hours)."""


# --------------------------------------------------------------------------- seed (today's constants)


def known_clients() -> List[str]:
    clients = set(config.MAILING_SCHEDULES) | {"cda"} | set(config.HIGH_SEVERITY_ALERT_CLIENTS) | set(config.FLEET_HISTORY_CLIENTS)
    return sorted(clients)


def _seed_contacts(client: str, technical_only: bool) -> List[dict]:
    """Today's resolution as a list: every registry contact, ``enabled`` = in today's scheduled send."""
    contacts = []
    for entry in config.MAILING_RECIPIENTS.get(client, []):
        contacts.append({"name": entry["name"], "email": entry["email"], "group": GROUP_CLIENT,
                         "enabled": bool(entry.get("send_email")) and not technical_only})
    for entry in config.CODDI_RECIPIENTS.get("technical", []):
        contact = {"name": entry["name"], "email": entry["email"], "group": GROUP_TECHNICAL, "enabled": True,
                   "locked": not bool(entry.get("optional", False))}
        if entry.get("optional"):
            contact["optional"] = True
        contacts.append(contact)
    for entry in config.CODDI_RECIPIENTS.get("management", []):
        contacts.append({"name": entry["name"], "email": entry["email"], "group": GROUP_MANAGEMENT,
                         "enabled": bool(entry.get("send_email")) and not technical_only})
    return contacts


def build_seed(environment: Optional[str] = None) -> dict:
    """The first configuration version, generated from today's code constants (plan §11.3). Read live: it follows
    whatever the constants say at call time."""
    weekly = {}
    for client in known_clients():
        schedule = config.MAILING_SCHEDULES.get(client)
        if schedule:
            weekly[client] = {"enabled": True, "weekday": schedule["weekday"], "time": schedule["time"],
                              "require_alerts": client in config.MAILING_REQUIRE_ALERTS}
        elif client == "cda":
            weekly[client] = dict(CDA_SEED)
    per_alert = {client: {"enabled": True, "added_criteria": []} for client in sorted(config.HIGH_SEVERITY_ALERT_CLIENTS)}
    fleet = {}
    for client in sorted(config.FLEET_HISTORY_CLIENTS):
        fleet[client] = {"enabled": True,
                         **{kind: dict(config.FLEET_HISTORY_SCHEDULES[kind]) for kind in FLEET_KINDS}}
    recipients: Dict[str, List[dict]] = {}
    for client in weekly:
        technical_only = client in config.SCHEDULED_TECHNICAL_ONLY_CLIENTS
        # CDA has no audience yet (Spec 1, change 6.2): its list starts empty.
        recipients[f"{SERVICE_WEEKLY}/{client}"] = [] if client == "cda" else _seed_contacts(client, technical_only)
    for client in per_alert:  # today: the client's weekly-summary audience
        recipients[f"{SERVICE_PER_ALERT}/{client}"] = copy.deepcopy(recipients.get(f"{SERVICE_WEEKLY}/{client}") or
                                                                   _seed_contacts(client, client in config.SCHEDULED_TECHNICAL_ONLY_CLIENTS))
    for client in fleet:
        base = recipients.get(f"{SERVICE_WEEKLY}/{client}") or _seed_contacts(client, client in config.SCHEDULED_TECHNICAL_ONLY_CLIENTS)
        recipients[f"{LIST_FLEET_CRITICAL}/{client}"] = copy.deepcopy(base)
        recipients[f"{LIST_FLEET_EVOLUTION}/{client}"] = copy.deepcopy(base)
    return {
        "schema": SCHEMA,
        "environment": environment or store_backend.environment(),
        "version": 1,
        "services": {SERVICE_WEEKLY: {"clients": weekly}, SERVICE_PER_ALERT: {"clients": per_alert},
                     SERVICE_FLEET: {"clients": fleet}},
        "technical": {"grace_minutes": config.DEFAULT_SCHEDULER_GRACE_MINUTES,
                      "retry_delays": list(config.DEFAULT_RETRY_DELAYS)},
        "recipients": recipients,
    }


# --------------------------------------------------------------------------- validation


def _check_schedule(where: str, entry: Any, problems: List[str]) -> None:
    if not isinstance(entry, dict):
        problems.append(f"{where}: one schedule (an object) is expected")
        return
    weekday, at = entry.get("weekday"), entry.get("time")
    if not isinstance(weekday, str) or weekday.lower() not in config.WEEKDAYS:
        problems.append(f"{where}: weekday must be one of {', '.join(config.WEEKDAYS)} (got {weekday!r})")
    if not isinstance(at, str) or not _TIME.match(at):
        problems.append(f"{where}: time must be HH:MM (got {at!r})")


def validate(doc: dict) -> List[str]:
    """Every problem of a configuration document (empty list = valid)."""
    problems: List[str] = []
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return [f"schema must be {SCHEMA!r}"]
    known = set(known_clients())
    services = doc.get("services") or {}
    recipients = doc.get("recipients") or {}
    if not isinstance(recipients, dict):
        problems.append("recipients must be an object")
        recipients = {}

    def enabled_contacts(list_name: str) -> List[dict]:
        return [c for c in recipients.get(list_name) or [] if isinstance(c, dict) and c.get("enabled")]

    weekly = ((services.get(SERVICE_WEEKLY) or {}).get("clients"))
    if not isinstance(weekly, dict):
        problems.append("services.weekly_summary.clients must be an object (one schedule per client)")
        weekly = {}
    for client, entry in weekly.items():
        where = f"weekly_summary/{client}"
        if client not in known:
            problems.append(f"{where}: unknown client")
            continue
        _check_schedule(where, entry, problems)
        if isinstance(entry, dict):
            for flag in ("enabled", "require_alerts"):
                if not isinstance(entry.get(flag), bool):
                    problems.append(f"{where}: {flag} must be true or false")
            if entry.get("enabled") and not enabled_contacts(where):
                problems.append(f"{where}: an enabled mail needs at least one enabled recipient")

    per_alert = ((services.get(SERVICE_PER_ALERT) or {}).get("clients")) or {}
    for client, entry in per_alert.items():
        where = f"per_alert/{client}"
        if client not in known:
            problems.append(f"{where}: unknown client")
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("enabled"), bool):
            problems.append(f"{where}: enabled must be true or false")
            continue
        if not isinstance(entry.get("added_criteria", []), list):
            problems.append(f"{where}: added_criteria must be a list")
        if entry.get("enabled") and not enabled_contacts(where):
            problems.append(f"{where}: an enabled mail needs at least one enabled recipient")

    fleet = ((services.get(SERVICE_FLEET) or {}).get("clients")) or {}
    for client, entry in fleet.items():
        where = f"fleet/{client}"
        if client not in known:
            problems.append(f"{where}: unknown client")
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("enabled"), bool):
            problems.append(f"{where}: enabled must be true or false")
            continue
        for kind in FLEET_KINDS:
            _check_schedule(f"{where}/{kind}", entry.get(kind), problems)
        if entry.get("enabled"):
            for list_service in (LIST_FLEET_CRITICAL, LIST_FLEET_EVOLUTION):
                if not enabled_contacts(f"{list_service}/{client}"):
                    problems.append(f"{list_service}/{client}: an enabled mail needs at least one enabled recipient")

    technical = doc.get("technical") or {}
    grace = technical.get("grace_minutes")
    if not isinstance(grace, int) or isinstance(grace, bool) or not GRACE_BOUNDS[0] <= grace <= GRACE_BOUNDS[1]:
        problems.append(f"technical.grace_minutes must be an integer from {GRACE_BOUNDS[0]} to {GRACE_BOUNDS[1]}")
    waits = technical.get("retry_delays")
    if (not isinstance(waits, list) or not RETRY_COUNT_BOUNDS[0] <= len(waits) <= RETRY_COUNT_BOUNDS[1]
            or not all(isinstance(w, (int, float)) and not isinstance(w, bool)
                       and RETRY_WAIT_BOUNDS[0] <= w <= RETRY_WAIT_BOUNDS[1] for w in waits)):
        problems.append(f"technical.retry_delays must be up to {RETRY_COUNT_BOUNDS[1]} waits of "
                        f"{RETRY_WAIT_BOUNDS[0]:.0f} to {RETRY_WAIT_BOUNDS[1]:.0f} seconds")

    for list_name, contacts in recipients.items():
        service, _, client = list_name.partition("/")
        if service not in LIST_SERVICES or client not in known:
            problems.append(f"recipients {list_name!r}: unknown list (service/client)")
            continue
        if not isinstance(contacts, list):
            problems.append(f"recipients {list_name}: a list of contacts is expected")
            continue
        seen = set()
        for position, contact in enumerate(contacts, 1):
            where = f"recipients {list_name} #{position}"
            if not isinstance(contact, dict):
                problems.append(f"{where}: a contact object is expected")
                continue
            email = str(contact.get("email") or "").strip()
            if not _EMAIL.match(email):
                problems.append(f"{where}: not an e-mail address")
            key = email.lower()
            if key in seen:
                problems.append(f"{where}: duplicate e-mail (case-insensitive)")
            seen.add(key)
            if not str(contact.get("name") or "").strip():
                problems.append(f"{where}: a name is required")
            if contact.get("group") not in GROUPS:
                problems.append(f"{where}: group must be one of {', '.join(GROUPS)}")
            if not isinstance(contact.get("enabled"), bool):
                problems.append(f"{where}: enabled must be true or false")
    return problems


def check(doc: dict) -> None:
    problems = validate(doc)
    if problems:
        raise ConfigError(problems)


# --------------------------------------------------------------------------- the store


def source() -> str:
    value = (config.get_env("MAILING_CONFIG_SOURCE", SOURCE_CODE) or SOURCE_CODE).lower()
    return SOURCE_STORE if value == SOURCE_STORE else SOURCE_CODE


def _prefix(environment: Optional[str] = None) -> str:
    return f"mailing/{environment or store_backend.environment()}/config/"


def current_key(environment: Optional[str] = None) -> str:
    return _prefix(environment) + "current.json"


def _backend():
    backend = store_backend.get_backend()
    if config.is_production() and isinstance(backend, store_backend.FileBackend):
        raise StoreUnavailable("a production process does not read or write the mailing configuration from a local "
                               "file: set MAILING_STORE_BACKEND=s3")
    return backend


def read_current(backend=None) -> Optional[Tuple[dict, str]]:
    """``(document, version tag)`` of the version in force, or None when the store was never seeded."""
    return (backend or _backend()).get(current_key())


def initialize(actor: str, doc: Optional[dict] = None, backend=None) -> bool:
    """Seed the store (``doc`` defaults to :func:`build_seed`). False when it already holds a configuration."""
    backend = backend or _backend()
    doc = copy.deepcopy(doc or build_seed())
    doc["environment"] = store_backend.environment()
    doc["version"] = 1
    stamp = datetime.now(timezone.utc).isoformat()
    doc.update(updated_at=stamp, updated_by=actor)
    check(doc)
    if not backend.create(current_key(), doc):
        return False
    backend.put(_prefix() + "versions/000001.json", doc)
    backend.put(_prefix() + f"audit/{_stamp_key(stamp)}_000001.json",
                {"at": stamp, "actor": actor, "version": 1, "changes": [{"path": "(all)", "old": None, "new": "seed"}],
                 "effective_from": "every slot not yet claimed"})
    return True


def _stamp_key(stamp: str) -> str:
    return re.sub(r"[^0-9T]", "", stamp)[:20]


def _flatten(value: Any, path: str = "") -> Dict[str, Any]:
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key in sorted(value):
            out.update(_flatten(value[key], f"{path}.{key}" if path else str(key)))
        return out
    return {path: value}


def diff(old: dict, new: dict) -> List[dict]:
    """Changed paths (recipient lists compared whole). Metadata fields are left out."""
    skip = {"version", "updated_at", "updated_by", "environment"}
    old_flat = _flatten({k: v for k, v in old.items() if k not in skip})
    new_flat = _flatten({k: v for k, v in new.items() if k not in skip})
    changes = []
    for path in sorted(set(old_flat) | set(new_flat)):
        if old_flat.get(path) != new_flat.get(path):
            changes.append({"path": path, "old": old_flat.get(path), "new": new_flat.get(path)})
    return changes


def save(doc: dict, expected_version: int, actor: str, backend=None) -> dict:
    """Save a new version. ``expected_version`` is the version the editor read: a concurrent change is refused
    (:class:`ConfigConflict`). Writes the version, swaps ``current.json`` with ``If-Match`` and writes the audit entry.
    Applies to every slot not yet claimed when it is saved (a claimed or sent slot is never affected)."""
    backend = backend or _backend()
    found = backend.get(current_key())
    if found is None:
        raise ConfigConflict("the configuration store is not seeded")
    current, tag = found
    if int(current.get("version", 0)) != int(expected_version):
        raise ConfigConflict(f"the configuration changed (version {current.get('version')} is in force, "
                             f"{expected_version} was edited): reload and redo the change")
    new = copy.deepcopy(doc)
    new["schema"] = SCHEMA
    new["environment"] = store_backend.environment()
    new["version"] = int(current["version"]) + 1
    stamp = datetime.now(timezone.utc).isoformat()
    new.update(updated_at=stamp, updated_by=actor)
    check(new)
    changes = diff(current, new)
    if not changes:
        return current
    version_key = _prefix() + f"versions/{new['version']:06d}.json"
    if not backend.create(version_key, new):
        raise ConfigConflict("another change was saved at the same moment: reload and redo the change")
    if not backend.replace(current_key(), new, tag):
        raise ConfigConflict("the configuration changed while saving: reload and redo the change")
    backend.put(_prefix() + f"audit/{_stamp_key(stamp)}_{new['version']:06d}.json",
                {"at": stamp, "actor": actor, "version": new["version"], "changes": changes,
                 "effective_from": f"every slot not yet claimed at {stamp}"})
    logger.info("mailing config: version %s saved by %s (%d change(s))", new["version"], actor, len(changes))
    _CACHE.remember(new)
    return new


def audit_entries(limit: int = 200, backend=None) -> List[dict]:
    backend = backend or _backend()
    keys = backend.list(_prefix() + "audit/")[-limit:]
    entries = []
    for key in reversed(keys):
        item = backend.get(key)
        if item:
            entries.append(item[0])
    return entries


# --------------------------------------------------------------------------- what the mails read


@dataclass
class _Cache:
    doc: Optional[dict] = None
    at: Optional[datetime] = None
    lock: threading.Lock = threading.Lock()

    def remember(self, doc: dict) -> None:
        with self.lock:
            self.doc, self.at = copy.deepcopy(doc), datetime.now(timezone.utc)

    def get(self, now: datetime) -> Optional[dict]:
        with self.lock:
            if self.doc is not None and self.at is not None and now - self.at <= LAST_GOOD_FOR:
                return copy.deepcopy(self.doc)
            return None

    def clear(self) -> None:
        with self.lock:
            self.doc = self.at = None


_CACHE = _Cache()


def effective(now: Optional[datetime] = None) -> dict:
    """The configuration the mails use right now. Raises :class:`ConfigUnavailable` when there is none."""
    if source() == SOURCE_CODE:
        return build_seed()
    now = now or datetime.now(timezone.utc)
    try:
        found = read_current()
        if found is None:
            raise StoreUnavailable("the configuration store is not seeded (run scripts/mailing_store.py seed-config)")
        doc = found[0]
        problems = validate(doc)
        if problems:
            raise StoreUnavailable(f"the stored configuration is not valid: {problems[0]}")
        _CACHE.remember(doc)
        return doc
    except StoreUnavailable as exc:
        last = _CACHE.get(now)
        if last is not None:
            logger.warning("mailing config: store unreachable (%s); using the last good version %s",
                           exc, last.get("version"))
            return last
        logger.error("mailing config: store unreachable and no last good version younger than 24 hours: the "
                     "mail services are STOPPED until it can be read (%s)", exc)
        raise ConfigUnavailable(str(exc)) from exc


def _try_effective() -> Optional[dict]:
    try:
        return effective()
    except ConfigUnavailable:
        return None


# Accessors. In ``code`` mode they return exactly today's values (constants and environment overrides).

def weekly_schedules(doc: Optional[dict] = None, include_disabled: bool = False) -> Dict[str, dict]:
    """Weekly schedules ``client -> {frequency, weekday, time}`` (enabled only, unless ``include_disabled``); empty
    when no configuration is usable."""
    if doc is None and source() == SOURCE_CODE:
        found = {client: dict(schedule) for client, schedule in config.MAILING_SCHEDULES.items()}
        if include_disabled and "cda" not in found:  # CDA is seeded present but disabled (Spec 1, change 1.2)
            found["cda"] = {"frequency": "weekly", "weekday": CDA_SEED["weekday"], "time": CDA_SEED["time"]}
        return found
    doc = doc or _try_effective()
    if not doc:
        return {}
    clients = doc["services"][SERVICE_WEEKLY]["clients"]
    return {client: {"frequency": "weekly", "weekday": entry["weekday"].lower(), "time": entry["time"]}
            for client, entry in clients.items() if include_disabled or entry.get("enabled")}


def weekly_schedule(client: str, include_disabled: bool = False) -> Optional[dict]:
    return weekly_schedules(include_disabled=include_disabled).get(config.normalize_client(client))


def require_alerts(client: str) -> bool:
    key = config.normalize_client(client)
    if source() == SOURCE_CODE:
        if key == "cda" and key not in config.MAILING_SCHEDULES:
            return bool(CDA_SEED["require_alerts"])
        return key in config.MAILING_REQUIRE_ALERTS
    doc = _try_effective()
    entry = ((doc or {}).get("services", {}).get(SERVICE_WEEKLY, {}).get("clients", {})).get(key) or {}
    return bool(entry.get("require_alerts"))


def contacts(list_name: str, doc: Optional[dict] = None) -> Optional[List[dict]]:
    """The contacts of a recipient list from the store, or None in ``code`` mode (callers use today's resolution)."""
    if doc is None and source() == SOURCE_CODE:
        return None
    doc = doc or _try_effective()
    if not doc:
        return []
    return copy.deepcopy(doc.get("recipients", {}).get(list_name, []))


def enabled_emails(list_name: str) -> Optional[List[str]]:
    found = contacts(list_name)
    if found is None:
        return None
    return [c["email"] for c in found if c.get("enabled")]


def per_alert_clients() -> List[str]:
    if source() == SOURCE_CODE:
        return sorted(config.HIGH_SEVERITY_ALERT_CLIENTS)
    doc = _try_effective()
    clients = ((doc or {}).get("services", {}).get(SERVICE_PER_ALERT, {}).get("clients", {}))
    return sorted(client for client, entry in clients.items() if entry.get("enabled"))


def fleet_clients() -> List[str]:
    if source() == SOURCE_CODE:
        return sorted(config.FLEET_HISTORY_CLIENTS)
    doc = _try_effective()
    clients = ((doc or {}).get("services", {}).get(SERVICE_FLEET, {}).get("clients", {}))
    return sorted(client for client, entry in clients.items() if entry.get("enabled"))


def fleet_schedule(client: str, kind: str) -> Optional[dict]:
    """``{weekday, time}`` of a fleet slot (``probe`` / ``critical`` / ``evolution``)."""
    if source() == SOURCE_CODE:
        return dict(config.FLEET_HISTORY_SCHEDULES[kind])
    doc = _try_effective()
    entry = ((doc or {}).get("services", {}).get(SERVICE_FLEET, {}).get("clients", {})).get(config.normalize_client(client))
    if not entry or kind not in entry:
        return None
    return {"weekday": entry[kind]["weekday"].lower(), "time": entry[kind]["time"]}


def grace_minutes() -> int:
    if source() == SOURCE_CODE:
        return config.get_scheduler_grace_minutes()
    doc = _try_effective()
    return int((doc or {}).get("technical", {}).get("grace_minutes", config.DEFAULT_SCHEDULER_GRACE_MINUTES))


def retry_delays() -> Tuple[float, ...]:
    if source() == SOURCE_CODE:
        return config.get_retry_delays()
    doc = _try_effective()
    return tuple(float(w) for w in (doc or {}).get("technical", {}).get("retry_delays", config.DEFAULT_RETRY_DELAYS))


def reset_cache() -> None:
    """Tests."""
    _CACHE.clear()


def describe_sources() -> Dict[str, str]:
    return {"config": source()}


def iter_lists(doc: dict) -> Iterable[Tuple[str, List[dict]]]:
    return sorted((doc.get("recipients") or {}).items())
