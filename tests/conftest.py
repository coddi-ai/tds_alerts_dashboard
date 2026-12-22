"""Shared test setup.

The temporary unit filter (`config/unit_filter.yaml`, `src/data/unit_filter.py`) is switched on in the
shipped config and narrows Capstone to ten units. Most tests build Capstone fixtures with their own unit
names, so every test starts with the filter OFF (a config path that does not exist); the tests of the filter
turn it on with the `unit_filter_config` fixture and a config of their own.
"""

from __future__ import annotations

import pytest

from src.data import unit_filter


@pytest.fixture(autouse=True)
def _unit_filter_off(tmp_path_factory):
    """Assigned directly, not with `monkeypatch`: a test that calls `monkeypatch.undo()` half-way (some do, to
    rebuild something with the original environment) would otherwise bring the shipped config back."""
    original = unit_filter.CONFIG_PATH
    unit_filter.CONFIG_PATH = tmp_path_factory.mktemp("unit_filter_off") / "absent.yaml"
    unit_filter.reset_cache()
    yield
    unit_filter.CONFIG_PATH = original
    unit_filter.reset_cache()


@pytest.fixture(autouse=True)
def _no_dotenv_for_the_neutral_environment(monkeypatch):
    """``src/utils/environment.py`` (mailing Spec 3, change 1.1) must not load the developer's real ``.env`` into a
    test, the same way the mailing tests already keep ``src.mailing.config`` from loading it."""
    from src.utils import environment

    monkeypatch.setattr(environment, "_DOTENV_LOADED", True)


@pytest.fixture(autouse=True)
def _page_view_capture_off(monkeypatch):
    """Page-view capture is ON by default in the app; no test may start recording (and flushing, even at exit)
    to whatever storage `.env` points at. The tests of the capture itself set AUTH_EVENTS_PAGE_VIEWS=1."""
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", "0")


@pytest.fixture(autouse=True)
def _no_real_s3_client_for_the_followup(monkeypatch):
    """No test may build a real boto3 client for the follow-up (it would put test events into a real bucket with the
    developer's credentials). A test that needs S3 passes a stub; one that needs "the real client fails" patches it itself."""
    from src.data import alert_followup_s3, alert_followup_store

    def refuse(region="us-east-1"):
        raise AssertionError("a test tried to create a REAL S3 client for the alert follow-up: pass a stub client")

    monkeypatch.setattr(alert_followup_s3, "default_client", refuse)
    monkeypatch.setattr(alert_followup_store, "_default_s3_client", refuse)


@pytest.fixture(autouse=True)
def _followup_store_off_the_real_data(request, tmp_path_factory, monkeypatch):
    """The mail services log their sends in the follow-up store (``src/data/alert_followup_store.py``). A test of
    a mail must never write those records into the developer's real ``data/alert_followup`` folder (they would
    show up as sent e-mails in the view), so every test but the ones of the follow-up itself - which build their
    own world - writes them to a throw-away folder."""
    if request.module.__name__.rsplit(".", 1)[-1].startswith("test_alert_followup"):
        yield
        return
    from src.data import alert_followup_store

    root = tmp_path_factory.mktemp("alert_followup_off")
    monkeypatch.setattr(alert_followup_store, "client_root", lambda client: root / alert_followup_store.normalize_client(client))
    yield
    alert_followup_store.reset_memory()


@pytest.fixture
def unit_filter_config(tmp_path):
    """Write a unit-filter config for the test and return a callable that (re)writes it.

    ``write(text)`` replaces the file, ``write(None)`` deletes it (the "removed" state). The autouse fixture
    above puts the real path back after the test.
    """
    path = tmp_path / "unit_filter.yaml"
    unit_filter.CONFIG_PATH = path
    unit_filter.reset_cache()

    def write(text: str | None) -> None:
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
            # A rewrite within the same clock tick and size would look unchanged to the mtime check.
            import os

            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    return write


CAPSTONE_APPROVED = ["CA90", "CA82", "CA88", "CA50", "CA53", "CA81", "CA83", "CA86", "CA45", "CA32"]
CAPSTONE_NOTICE = "Está visualizando un subconjunto de su flota. Contáctenos para más información."
CAPSTONE_CONFIG = (
    "enabled: true\n"
    "clients:\n"
    "  capstone:\n"
    "    units: [" + ", ".join(CAPSTONE_APPROVED) + "]\n"
    f'    notice: "{CAPSTONE_NOTICE}"\n'
)
