"""
Eligibility criteria of the per-alert mail engine (mailing Spec 4 change 2).

An alert is eligible when every criterion of an ordered list passes. The list always starts with the three fixed
criteria, in this order, and only then the client's added ones:

    1  max_age                24 hours from the creation time (change 1). Not configurable in any way.
    2  not_already_mailed     the ledger has no entry that rules the alert out.
    3  unit_visible_for_mail  the unit may be named in a mail of this client (``config/unit_filter.yaml``).
    4+ added criteria         from the client's settings, in the configured order.

:func:`build_chain` is the only way to obtain a list, and it always puts the fixed criteria first: the settings can add
criteria, never remove, reorder or replace the fixed ones. Evaluation stops at the first criterion that fails; every
result up to that one (with its reason) is what the ledger records.

Adding a criterion
    * another instance of an existing type (e.g. a second ``severity_in``): configuration only;
    * a new type: a class here with ``validate`` and ``evaluate``, registered in :data:`ADDED_TYPES`, plus its schema
      entry (the keys :meth:`validate` accepts). Its ``required_columns`` are checked against the data in every check:
      a client whose alerts lack one gets nothing evaluated and an error logged.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Type

import pandas as pd

from .per_alert_config import MAX_AGE, ClientSettings, ConfigError, CriterionSpec


@dataclass(frozen=True)
class Candidate:
    """What a criterion may look at: the alert's identity, its creation time and its published row."""

    alert_id: str
    unit: str
    creation_time: Optional[datetime]   # aware UTC; None = unknown (never eligible)
    creation_basis: str                 # "first_seen_at" or "created_at"
    row: Optional[pd.Series] = None     # the published alert row (V1), when it was read


@dataclass(frozen=True)
class Verdict:
    criterion: str
    passed: bool
    reason: str

    def as_dict(self) -> dict:
        return {"criterion": self.criterion, "passed": self.passed, "reason": self.reason}


def fold(value) -> str:
    """Case-, accent- and surrounding-space-insensitive form of a text (``" ALTA "`` and ``"álta"`` fold alike)."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return ""
    text = unicodedata.normalize("NFKD", str(value).strip().casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def age_of(creation_time: Optional[datetime], check_time: datetime) -> Optional[timedelta]:
    """``check_time - creation_time`` (both aware; compared in UTC, so a daylight-saving change plays no part)."""
    if creation_time is None:
        return None
    return check_time - creation_time


def within_max_age(creation_time: Optional[datetime], check_time: datetime) -> bool:
    age = age_of(creation_time, check_time)
    return age is not None and age <= MAX_AGE


# ---------------------------------------------------------------------------
# Fixed criteria
# ---------------------------------------------------------------------------

class Criterion:
    name = ""
    fixed = False
    required_columns: Tuple[str, ...] = ()

    def evaluate(self, candidate: Candidate) -> Verdict:  # pragma: no cover - interface
        raise NotImplementedError


class MaxAge(Criterion):
    """Age at the check's start (UTC) at most 24 hours. The limit is the module constant, not a parameter."""

    name = "max_age"
    fixed = True

    def __init__(self, check_time: datetime):
        if check_time.tzinfo is None:
            raise ValueError("the check time must be timezone-aware")
        self.check_time = check_time

    def evaluate(self, candidate: Candidate) -> Verdict:
        age = age_of(candidate.creation_time, self.check_time)
        if age is None:
            return Verdict(self.name, False, "no creation time (pre-existing alert)")
        hours = age.total_seconds() / 3600
        if age <= MAX_AGE:
            return Verdict(self.name, True, f"age {hours:.2f} h <= 24 h ({candidate.creation_basis})")
        return Verdict(self.name, False, f"age {hours:.2f} h > 24 h ({candidate.creation_basis})")


class NotAlreadyMailed(Criterion):
    """The ledger decides: ``lookup(alert_id)`` returns the entry's state or None. Only no entry, ``failed`` (retried
    while the age allows) and ``excluded`` (re-evaluated) pass."""

    name = "not_already_mailed"
    fixed = True
    REEVALUATED = ("failed", "excluded")

    def __init__(self, lookup: Callable[[str], Optional[str]]):
        self.lookup = lookup

    def evaluate(self, candidate: Candidate) -> Verdict:
        state = self.lookup(candidate.alert_id)
        if state is None:
            return Verdict(self.name, True, "no ledger entry")
        if state in self.REEVALUATED:
            return Verdict(self.name, True, f"ledger state {state}: evaluated again")
        return Verdict(self.name, False, f"ledger state {state}")


class UnitVisibleForMail(Criterion):
    """The unit may appear in a mail of the client (the unit filter, ``for_mail=True``, as the weekly summary)."""

    name = "unit_visible_for_mail"
    fixed = True

    def __init__(self, client: str, visible: Optional[Callable[[str, str], bool]] = None):
        self.client = client
        self.visible = visible or _unit_visible

    def evaluate(self, candidate: Candidate) -> Verdict:
        if self.visible(self.client, candidate.unit):
            return Verdict(self.name, True, "unit visible for mail")
        return Verdict(self.name, False, f"unit {candidate.unit!r} is not visible for mail (config/unit_filter.yaml)")


def _unit_visible(client: str, unit: str) -> bool:
    from src.data import unit_filter

    return unit_filter.is_unit_visible(client, unit, for_mail=True)


# ---------------------------------------------------------------------------
# Added criteria
# ---------------------------------------------------------------------------

class SeverityIn(Criterion):
    """``severity`` (as published) is one of ``values``, ignoring case, accents and surrounding spaces."""

    name = "severity_in"
    required_columns = ("severity",)
    SCHEMA_KEYS = {"values"}

    def __init__(self, spec: CriterionSpec):
        self.values = tuple(fold(value) for value in spec.param("values", ()))

    @classmethod
    def validate(cls, params: dict, position: int) -> None:
        unknown = sorted(set(params) - cls.SCHEMA_KEYS)
        if unknown:
            raise ConfigError(f"criterion #{position} (severity_in): unknown key(s) {unknown}")
        values = params.get("values")
        if not isinstance(values, list) or not values or not all(isinstance(v, str) and fold(v) for v in values):
            raise ConfigError(f"criterion #{position} (severity_in): 'values' must be a non-empty list of texts")

    def evaluate(self, candidate: Candidate) -> Verdict:
        raw = None if candidate.row is None else candidate.row.get("severity")
        value = fold(raw)
        if value and value in self.values:
            return Verdict(self.name, True, f"severity {raw!r} in {list(self.values)}")
        return Verdict(self.name, False, f"severity {raw!r} not in {list(self.values)}")


ADDED_TYPES: Dict[str, Type[Criterion]] = {"severity_in": SeverityIn}


def validate_added(kind: str, params: dict, position: int) -> None:
    """Schema check of one added criterion (called while the settings are loaded)."""
    if kind not in ADDED_TYPES:
        raise ConfigError(f"criterion #{position}: unknown type {kind!r} (available: {sorted(ADDED_TYPES)})")
    ADDED_TYPES[kind].validate(params, position)


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

def build_chain(
    settings: ClientSettings,
    check_time: datetime,
    ledger_lookup: Callable[[str], Optional[str]],
    unit_visible: Optional[Callable[[str, str], bool]] = None,
) -> List[Criterion]:
    """The ordered list: the three fixed criteria, then the client's added ones. Nothing in ``settings`` can change the
    first three (the settings cannot even name them: ``per_alert_config`` refuses that)."""
    chain: List[Criterion] = [
        MaxAge(check_time),
        NotAlreadyMailed(ledger_lookup),
        UnitVisibleForMail(settings.client, unit_visible),
    ]
    for spec in settings.criteria:
        if spec.type not in ADDED_TYPES:  # load already refused it; a hand-built settings object must not slip through
            raise ConfigError(f"unknown criterion type {spec.type!r}")
        chain.append(ADDED_TYPES[spec.type](spec))
    return chain


def required_columns(chain: Sequence[Criterion]) -> Tuple[str, ...]:
    return tuple(sorted({column for criterion in chain for column in criterion.required_columns}))


def evaluate(chain: Sequence[Criterion], candidate: Candidate) -> Tuple[bool, List[Verdict]]:
    """``(eligible, verdicts)``: stops at the first failure; the verdicts are every result computed."""
    verdicts: List[Verdict] = []
    for criterion in chain:
        verdict = criterion.evaluate(candidate)
        verdicts.append(verdict)
        if not verdict.passed:
            return False, verdicts
    return True, verdicts
