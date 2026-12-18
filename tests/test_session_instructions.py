"""Instruction lifetime follows the ACP session, including crash recovery."""

import json
import os
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import ExecutorError, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor

PEER = Path(__file__).parent / "fixtures" / "acp_server.py"


@pytest.mark.parametrize("failure", ["crash", "rpc-error"])
async def test_recovery_reapplies_instructions_with_history(tmp_path, failure):
    trace = tmp_path / "trace.jsonl"
    executor = RovoExecutor(
        cwd=str(tmp_path), env={**os.environ, "ROVO_TEST_TRACE_FILE": str(trace)}
    )
    executor._command = lambda: [sys.executable, str(PEER)]
    history = [
        {"role": "user", "content": "prior conversation"},
        {"role": "assistant", "content": "prior response"},
    ]
    try:
        for prompt in ["first", failure, "continue", "warm"]:
            history.append({"role": "user", "content": prompt})
            events = [e async for e in executor.run_turn(history, [], "SYSTEM_MARKER")]
            assert any(isinstance(e, ExecutorError) for e in events) == (prompt == failure)
            history.append({"role": "assistant", "content": "response"})
        requests = [json.loads(line).get("message", {}) for line in trace.read_text().splitlines()]
        prompts = [
            r["params"]["prompt"][0]["text"]
            for r in requests
            if r.get("method") == "session/prompt"
        ]
        assert prompts == ["SYSTEM_MARKER\n\nfirst", failure, "SYSTEM_MARKER\n\ncontinue", "warm"]
        assert sum(r.get("method") == "session/new" for r in requests) == 2
    finally:
        await executor.close()


async def test_next_turn_recovers_after_idle_peer_exits(tmp_path):
    trace = tmp_path / "trace.jsonl"
    executor = RovoExecutor(
        cwd=str(tmp_path), env={**os.environ, "ROVO_TEST_TRACE_FILE": str(trace)}
    )
    executor._command = lambda: [sys.executable, str(PEER)]
    history = []

    async def send(text):
        history.append({"role": "user", "content": text})
        events = [e async for e in executor.run_turn(history, [], "SYSTEM_MARKER")]
        assert isinstance(events[-1], TurnComplete), events
        history.append({"role": "assistant", "content": events[-1].response})

    try:
        await send("first")
        proc = executor._sessions["default"].client._proc
        proc.terminate()
        await proc.wait()
        await send("second")
        await send("third")
        requests = [json.loads(line).get("message", {}) for line in trace.read_text().splitlines()]
        assert sum(r.get("method") == "session/new" for r in requests) == 2
        assert [
            r["params"]["prompt"][0]["text"]
            for r in requests
            if r.get("method") == "session/prompt"
        ] == ["SYSTEM_MARKER\n\nfirst", "SYSTEM_MARKER\n\nsecond", "third"]
    finally:
        await executor.close()
