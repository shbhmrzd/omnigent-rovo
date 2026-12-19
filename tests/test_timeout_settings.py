"""Validation should name the setting that needs attention."""

import pytest

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor
from omnigent.community.harness.rovo.inner.rovo_harness import _build_rovo_executor


@pytest.mark.parametrize("value", ["abc", "nan", "inf", "-inf", "0", "-1", " "])
def test_startup_timeout_errors_name_the_setting(value, monkeypatch):
    monkeypatch.setenv("HARNESS_ROVO_STARTUP_TIMEOUT", value)
    with pytest.raises(ValueError, match="HARNESS_ROVO_STARTUP_TIMEOUT.*finite positive"):
        _build_rovo_executor()


@pytest.mark.parametrize(("value", "expected"), [(None, 120), ("", 120), ("1.5", 1.5)])
def test_startup_timeout_compatibility(monkeypatch, value, expected):
    monkeypatch.delenv("HARNESS_ROVO_STARTUP_TIMEOUT", raising=False)
    if value is not None:
        monkeypatch.setenv("HARNESS_ROVO_STARTUP_TIMEOUT", value)
    assert _build_rovo_executor()._startup_timeout == expected


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 0, -1])
def test_direct_constructor_rejects_invalid_prompt_budget(value):
    with pytest.raises(ValueError, match="turn_timeout.*finite positive"):
        RovoExecutor(turn_timeout=value)
