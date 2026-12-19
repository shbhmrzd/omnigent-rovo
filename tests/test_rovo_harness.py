"""Tests for ``omnigent.community.harness.rovo.inner.rovo_harness``."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from omnigent.inner.executor import ExecutorError

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor
from omnigent.community.harness.rovo.inner.rovo_harness import (
    _build_rovo_executor,
    create_app,
)


class TestBuildRovoExecutor:
    def test_defaults_with_no_env(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            ex = _build_rovo_executor()
        assert isinstance(ex, RovoExecutor)
        assert ex._cwd is None
        assert ex._model_override is None
        assert ex._acli_path is None
        assert ex._config_file is None
        assert ex._site_url is None

    def test_reads_env_vars(self) -> None:
        env = {
            "HARNESS_ROVO_MODEL": "Claude 4",
            "HARNESS_ROVO_CWD": "/workspace",
            "HARNESS_ROVO_ACLI_PATH": "/bin/acli",
            "HARNESS_ROVO_CONFIG_FILE": "/etc/rovo.yml",
            "HARNESS_ROVO_SITE_URL": "https://mysite.atlassian.net",
        }
        with patch.dict(os.environ, env, clear=True):
            ex = _build_rovo_executor()
        assert ex._model_override == "Claude 4"
        assert ex._cwd == "/workspace"
        assert ex._acli_path == "/bin/acli"
        assert ex._config_file == "/etc/rovo.yml"
        assert ex._site_url == "https://mysite.atlassian.net"

    def test_empty_string_env_vars_treated_as_none(self) -> None:
        env = {
            "HARNESS_ROVO_MODEL": "",
            "HARNESS_ROVO_CWD": "",
        }
        with patch.dict(os.environ, env, clear=True):
            ex = _build_rovo_executor()
        assert ex._model_override is None
        assert ex._cwd is None


@pytest.mark.parametrize(("value", "expected"), [(None, 600), ("1.25", 1.25)])
def test_turn_timeout_configuration(monkeypatch, value, expected):
    monkeypatch.delenv("HARNESS_ROVO_TURN_TIMEOUT", raising=False)
    if value is not None:
        monkeypatch.setenv("HARNESS_ROVO_TURN_TIMEOUT", value)
    assert _build_rovo_executor()._turn_timeout == expected


@pytest.mark.parametrize("value", ["invalid", "", "0", "-1", "nan", "inf"])
def test_turn_timeout_rejects_invalid_values(monkeypatch, value):
    monkeypatch.setenv("HARNESS_ROVO_TURN_TIMEOUT", value)
    with pytest.raises(ValueError, match="HARNESS_ROVO_TURN_TIMEOUT"):
        _build_rovo_executor()


async def test_configured_prompt_timeout_cancels_peer(tmp_path, monkeypatch):
    trace = tmp_path / "trace.jsonl"
    monkeypatch.setenv("HARNESS_ROVO_CWD", str(tmp_path))
    monkeypatch.setenv("HARNESS_ROVO_STARTUP_TIMEOUT", "5")
    monkeypatch.setenv("HARNESS_ROVO_TURN_TIMEOUT", "0.2")
    monkeypatch.setenv("ROVO_TEST_TRACE_FILE", str(trace))
    executor = _build_rovo_executor()
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    executor._command = lambda: [sys.executable, str(peer)]
    try:
        async with asyncio.timeout(5):
            events = [
                e async for e in executor.run_turn([{"role": "user", "content": "wait"}], [], "")
            ]
        assert isinstance(events[-1], ExecutorError)
        assert "0.2s" in events[-1].message
        assert "HARNESS_ROVO_TURN_TIMEOUT" in events[-1].message
        messages = [json.loads(line).get("message", {}) for line in trace.read_text().splitlines()]
        assert any(m.get("method") == "session/cancel" for m in messages)
    finally:
        await executor.close()


class TestCreateApp:
    def test_returns_app(self) -> None:
        app = create_app()
        from fastapi import FastAPI

        assert isinstance(app, FastAPI)
