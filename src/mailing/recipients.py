"""
Recipient resolution: who may receive an email, per client.

The registry (config.MAILING_RECIPIENTS + config.CODDI_RECIPIENTS) is the allowed set of a
manual send in EVERY environment (01.1). The environment only changes the default selection.

| Group              | Manual: selectable | Default selection                     | Scheduled          |
|--------------------|--------------------|---------------------------------------|--------------------|
| Cliente            | yes                | production: `send_email`; else none   | `send_email`       |
| Coddi · Técnico    | locked, always in* | always                                | always (all)       |
| Coddi · Gerencia   | yes                | production: `send_email`; else none   | `send_email`       |

* A Técnico contact flagged `optional` in the registry (Warren) is not locked: the admin can
uncheck it for a manual send. It is still selected by default and always in the scheduled send.

Scheduled recipients are identical in every environment. A client listed in
`config.SCHEDULED_TECHNICAL_ONLY_CLIENTS` (Emin, while it is in test) gets only Técnico.

Config store (mailing Spec 2, change 2; ``MAILING_CONFIG_SOURCE=store``): each mailing has its own list
(``weekly_summary/{client}``, ``per_alert/{client}``, ``fleet_critical/{client}``, ``fleet_evolution/{client}``). The
scheduled send goes to the list's ``enabled`` contacts; the manual send may pick any contact of the client's weekly list
(Técnico contacts marked ``locked`` stay locked), and its default selection is the ``enabled`` contacts.
"""

from dataclasses import asdict, dataclass
from typing import Iterable, List, Optional

from . import config

GROUP_LABELS = {
    config.GROUP_CLIENT: "Cliente",
    config.GROUP_TECHNICAL: "Coddi · Técnico",
    config.GROUP_MANAGEMENT: "Coddi · Gerencia",
}

LOCKED_REASON = "Siempre incluido"

SERVICE_WEEKLY = "weekly_summary"
SERVICE_PER_ALERT = "per_alert"
SERVICE_FLEET_CRITICAL = "fleet_critical"
SERVICE_FLEET_EVOLUTION = "fleet_evolution"


def fleet_list(kind: str) -> str:
    """The recipient list of a fleet mail kind (``fleet_critical`` / ``fleet_evolution``, or ``critical`` / ``evolution``)."""
    return SERVICE_FLEET_EVOLUTION if "evolution" in kind else SERVICE_FLEET_CRITICAL


@dataclass(frozen=True)
class Recipient:
    name: str
    email: str
    group: str
    send_email: bool
    selected_by_default: bool
    locked: bool = False
    disabled: bool = False
    disabled_reason: Optional[str] = None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["group_label"] = GROUP_LABELS[self.group]
        return data


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _from_registry(entries: Iterable[dict], group: str, production: bool) -> List[Recipient]:
    result: List[Recipient] = []
    for entry in entries:
        send = bool(entry.get("send_email", False))
        if group == config.GROUP_TECHNICAL:
            # Selected by default in every environment, whatever `send_email` says. Locked (always
            # included, disabled on the screen) unless the registry marks the contact `optional`.
            locked = not bool(entry.get("optional", False))
            result.append(Recipient(
                name=entry["name"], email=entry["email"], group=group, send_email=True,
                selected_by_default=True, locked=locked, disabled=locked,
                disabled_reason=LOCKED_REASON if locked else None,
            ))
        else:
            # Selectable in every environment; production pre-selects the `send_email` ones.
            result.append(Recipient(
                name=entry["name"], email=entry["email"], group=group, send_email=send,
                selected_by_default=production and send,
            ))
    return result


def _from_store(contact: dict) -> Recipient:
    group = contact.get("group")
    enabled = bool(contact.get("enabled"))
    if group == config.GROUP_TECHNICAL:
        locked = bool(contact.get("locked", not contact.get("optional", False)))
        return Recipient(name=contact["name"], email=contact["email"], group=group, send_email=enabled,
                         selected_by_default=enabled, locked=locked, disabled=locked,
                         disabled_reason=LOCKED_REASON if locked else None)
    return Recipient(name=contact["name"], email=contact["email"], group=group, send_email=enabled,
                     selected_by_default=enabled)


def list_recipients(client: str, production: Optional[bool] = None) -> List[Recipient]:
    """Every registry contact for the client, grouped Cliente / Técnico / Gerencia.

    `production` only changes `selected_by_default`; nothing is disabled by the environment.
    """
    production = config.is_production() if production is None else production
    client = config.normalize_client(client)
    from . import config_store

    stored = config_store.contacts(f"{SERVICE_WEEKLY}/{client}")
    if stored is not None:
        return [_from_store(contact) for contact in stored]
    result: List[Recipient] = []
    result += _from_registry(config.MAILING_RECIPIENTS.get(client, []), config.GROUP_CLIENT, production)
    result += _from_registry(config.CODDI_RECIPIENTS.get("technical", []), config.GROUP_TECHNICAL, production)
    result += _from_registry(config.CODDI_RECIPIENTS.get("management", []), config.GROUP_MANAGEMENT, production)
    return result


def technical_emails(client: str = "", production: Optional[bool] = None) -> List[str]:
    return [r.email for r in list_recipients(client, production) if r.group == config.GROUP_TECHNICAL]


def locked_technical_emails(client: str = "", production: Optional[bool] = None) -> List[str]:
    """The Técnico contacts a manual send can never leave out."""
    return [r.email for r in list_recipients(client, production) if r.locked]


def allowed_emails(client: str, production: Optional[bool] = None) -> List[str]:
    """Emails a manual send may target: the whole registry of the client, in any environment."""
    return [r.email for r in list_recipients(client, production)]


def scheduled_emails(client: str, service: str = SERVICE_WEEKLY) -> List[str]:
    """Emails of a scheduled send, identical in every environment: all Técnico plus the
    client and Gerencia contacts flagged `send_email`.

    A client in `config.SCHEDULED_TECHNICAL_ONLY_CLIENTS` (Emin, while it is in test) gets only
    the Técnico contacts. With the config store, the ``enabled`` contacts of the list ``{service}/{client}``.
    """
    from . import config_store

    stored = config_store.enabled_emails(f"{service}/{config.normalize_client(client)}")
    if stored is not None:
        return dedupe(stored)
    technical_only = config.normalize_client(client) in config.SCHEDULED_TECHNICAL_ONLY_CLIENTS
    emails: List[str] = []
    for r in list_recipients(client):
        if r.group == config.GROUP_TECHNICAL or (r.send_email and not technical_only):
            emails.append(r.email)
    return dedupe(emails)


def dedupe(emails: Iterable[str]) -> List[str]:
    """Drop repeated addresses (case-insensitive), keeping first spelling and order."""
    seen = set()
    unique: List[str] = []
    for email in emails:
        key = normalize_email(email)
        if key and key not in seen:
            seen.add(key)
            unique.append(email.strip())
    return unique


def resolve_manual_selection(client: str, selected: Iterable[str], production: Optional[bool] = None):
    """Validate a manual selection against the registry of the client (server-side).

    Returns `(final_emails, rejected)`. `final_emails` always contains the locked Coddi Técnico
    contacts (added when missing). `rejected` lists every submitted email outside the allowed set; the
    caller must refuse the whole send when it is not empty.
    """
    allowed = list_recipients(client, production)
    canonical = {normalize_email(r.email): r.email for r in allowed}
    rejected: List[str] = []
    picked: List[str] = []
    for raw in selected or []:
        key = normalize_email(str(raw))
        if not key:
            continue
        if key in canonical:
            picked.append(canonical[key])
        else:
            rejected.append(str(raw).strip())
    picked += [r.email for r in allowed if r.locked]  # optional Técnico contacts only when selected
    return dedupe(picked), rejected
