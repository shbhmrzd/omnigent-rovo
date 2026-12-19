"""The launched process and session/new must agree on one absolute path."""

import json
import os
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import ExecutorError, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor

PEER = Path(__file__).resolve().parent / "fixtures" / "acp_server.py"


@pytest.mark.parametrize("kind", ["relative", "absolute", "default", "missing"])
async def test_workspace_matches_session_new(tmp_path, monkeypatch, kind):
    monkeypatch.chdir(tmp_path)
    parent = Path.cwd()
    workspace = parent / "project files"
    workspace.mkdir()
    cwd = {
        "default": None,
        "relative": "./project files",
        "absolute": str(workspace),
        "missing": "missing",
    }[kind]
    trace = tmp_path / "workspace.jsonl"
    executor = RovoExecutor(cwd=cwd, env={**os.environ, "ROVO_TEST_TRACE_FILE": str(trace)})
    executor._command = lambda: [sys.executable, str(PEER)]
    try:
        messages = [{"role": "user", "content": "hello"}]
        events = [event async for event in executor.run_turn(messages, [], "")]
        assert Path.cwd() == parent
        if kind == "missing":
            assert isinstance(events[-1], ExecutorError)
            assert not trace.exists()
            return
        assert isinstance(events[-1], TurnComplete)
        records = [json.loads(line) for line in trace.read_text().splitlines()]
        session = next(
            r["message"] for r in records if r.get("message", {}).get("method") == "session/new"
        )
        expected = parent if kind == "default" else workspace
        assert Path(session["params"]["cwd"]) == expected
        assert Path(records[0]["cwd"]) == expected
    finally:
        await executor.close()
