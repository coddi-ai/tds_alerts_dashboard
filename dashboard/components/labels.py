"""Moved to ``src/alerts_display/labels.py`` (mailing Spec 3, change 1.2): shared by the pages and the mails.

This module IS that module (``sys.modules`` alias), so every existing import, attribute and monkeypatch keeps working.
"""

import sys

from src.alerts_display import labels as _shared

sys.modules[__name__] = _shared
