"""Moved to ``src/alerts_display/rows.py`` (mailing Spec 3, change 1.2): the alert row preparation shared by the
Alertas page and the mails. This module IS that module (``sys.modules`` alias): imports and monkeypatches keep working.
"""

import sys

from src.alerts_display import rows as _shared

sys.modules[__name__] = _shared
