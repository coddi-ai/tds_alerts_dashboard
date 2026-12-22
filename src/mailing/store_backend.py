"""Alias of ``src/stores/backend.py`` (the storage is shared with the partitioner). This module IS that module."""

import sys

from src.stores import backend as _shared

sys.modules[__name__] = _shared
