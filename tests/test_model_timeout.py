"""Model selection must not escape the executor's control-operation deadline."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import ExecutorError, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor

PEER = Path(__file__).parent / "fixtures" / "acp_server.py"


async def wait_for_selection(trace):
    async with asyncio.timeout(5):
        while True:
            if trace.exists() and "session/set_model" in trace.read_text():
                return
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("cancel", [False, True])
async def test_stalled_selection_is_cleaned_up_and_next_turn_recovers(tmp_path, cancel):
    trace = tmp_path / "trace.jsonl"
    executor = RovoExecutor(
        cwd=str(tmp_path),
        model="stall",
        startup_timeout=0.3,
        env={**os.environ, "ROVO_TEST_TRACE_FILE": str(trace)},
    )
    executor._command = lambda: [sys.executable, str(PEER)]

    async def turn():
        return [e async for e in executor.run_turn([{"role": "user", "content": "hello"}], [], "")]

    task = asyncio.create_task(turn())
    try:
        await wait_for_selection(trace)
        client = executor._sessions["default"].client
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            events = await asyncio.wait_for(task, 3)
            assert any(
                isinstance(e, ExecutorError) and "model selection" in e.message for e in events
            ), events
            assert not any(isinstance(e, TurnComplete) for e in events)
        assert executor._sessions["default"].client is None
        assert client._proc.returncode is not None
        assert not client._pending
        executor._model_override = "working"
        assert any(isinstance(e, TurnComplete) for e in await turn())
        assert any(isinstance(e, TurnComplete) for e in await turn())
        records = [json.loads(line) for line in trace.read_text().splitlines()]
        selections = [
            r for r in records if r.get("message", {}).get("method") == "session/set_model"
        ]
        assert len(selections) == 2  # No repeated selection on the warm connection.
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await executor.close()


@pytest.mark.parametrize("timeout", [float("inf"), float("nan"), 0, -1])
def test_control_timeout_must_be_finite_positive(timeout):
    with pytest.raises(ValueError, match="finite.*positive"):
        RovoExecutor(startup_timeout=timeout)
