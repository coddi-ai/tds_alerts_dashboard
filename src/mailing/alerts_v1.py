"""The alerts the e-mails read: always the V1 partitions (mailing Spec 1, change 4).

The weekly summary, the high-severity mail and the "were alerts generated?" check read the alerts through the
dashboard loaders (``src/data/loaders.py``). Those loaders follow the Alerts V2 switch (``config/alerts_v2.yaml``),
so switching the page to V2 would silently change what every mail says: other counts, other ids, other fields. The
mails were validated on V1, and whether they move to V2 is an open decision (D-14). Until it is taken, every alert
read of a mail goes through this module, which reads V1 whatever the switch says and, when the switch would have
sent the client to V2, logs the warning ``alert mails read V1 while V2 is enabled``.

Nothing else changes: same loaders, same normalization, same unit filter, same frames.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pandas as pd

from src.utils.logger import get_logger

logger = get_logger(__name__)

V2_WARNING = "alert mails read V1 while V2 is enabled"


def _v2_switch_on(client: str) -> bool:
    from src.data import loaders

    try:
        return loaders.alerts_v2_switch_on(client)
    except Exception:  # noqa: BLE001 - an unreadable switch only loses the warning, never the read
        logger.debug("alert mails: could not read the Alerts V2 switch (client=%s)", client, exc_info=True)
        return False


@contextmanager
def reading_v1(client: str, purpose: str) -> Iterator[None]:
    """Every alert read inside this block reads V1. Logs the warning when the switch would have read V2."""
    from src.data import loaders

    if _v2_switch_on(client):
        logger.warning("%s (client=%s, %s)", V2_WARNING, client, purpose)
    with loaders.v1_alerts_only():
        yield


def load_alerts_for_scope(client: str, *, purpose: str, **kwargs) -> pd.DataFrame:
    """`loaders.load_alerts_for_scope`, reading V1."""
    from src.data import loaders

    with reading_v1(client, purpose):
        return loaders.load_alerts_for_scope(client, **kwargs)


def client_has_alert_partitions(client: str) -> bool:
    """`loaders.client_has_alert_partitions`, reading V1 (no warning: it always follows a read that logged it)."""
    from src.data import loaders

    with loaders.v1_alerts_only():
        return loaders.client_has_alert_partitions(client)


def latest_alert_timestamp(client: str):
    """`loaders.latest_alert_timestamp`, reading V1 (no warning: a diagnostic aid of a build that logged it)."""
    from src.data import loaders

    with loaders.v1_alerts_only():
        return loaders.latest_alert_timestamp(client)
