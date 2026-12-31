"""Shared fixtures for CANSLIM Screener tests"""

import os
import sys

import pytest

# Add scripts directory to path so modules can be imported
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
# Add calculators subdirectory
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "calculators"))
# Add tests directory to path so helpers can be imported
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def _no_yfinance(monkeypatch):
    """Keep FMP-failure tests hermetic: the fork's yfinance fallback would answer them live."""
    monkeypatch.setitem(sys.modules, "yfinance", None)
    for mod in list(sys.modules.values()):
        if not str(getattr(mod, "__file__", "")).endswith("fmp_client.py"):
            continue
        for name, value in (("_YF_AVAILABLE", False), ("_yf", None), ("_yf_hist_cache", {})):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, value)
