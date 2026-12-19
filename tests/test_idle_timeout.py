"""Release only inactive subprocesses when the optional idle timer fires."""

import asyncio
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import TextChunk, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor
from omnigent.community.harness.rovo.inner.rovo_harness import _build_rovo_executor


def executor_for(tmp_path, seconds):
    ex = RovoExecutor(cwd=str(tmp_path), idle_timeout=seconds, turn_timeout=8)
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    ex._command = lambda: [sys.executable, str(peer)]
    return ex


async def turn(ex, key="a", instructions="rules"):
    messages = [{"role": "user", "session_id": key, "content": "hello"}]
    events = [e async for e in ex.run_turn(messages, [], instructions)]
    assert isinstance(events[-1], TurnComplete)
    return events[-1].response


async def test_expiry_reaps_process_and_resends_current_instructions(tmp_path):
    ex = executor_for(tmp_path, 0.3)
    try:
        assert await turn(ex) == "1:rules\n\nhello"
        first = ex._sessions["a"]
        proc = first.client._proc
        timer = first.idle_timer
        assert await turn(ex) == "2:hello"
        assert timer.cancelled()
        await asyncio.wait_for(proc.wait(), 5)
        assert "a" not in ex._sessions
        assert await turn(ex, instructions="new") == "1:new\n\nhello"
        assert ex._sessions["a"] is not first
    finally:
        await ex.close()


async def test_busy_turn_survives_another_session_expiring(tmp_path):
    ex = executor_for(tmp_path, 0.3)
    try:
        await turn(ex, "busy", "")
        busy = ex._sessions["busy"]
        stream = ex.run_turn([{"role": "user", "session_id": "busy", "content": "wait"}], [], "")
        async with asyncio.timeout(8):
            assert isinstance(await anext(stream), TextChunk)
            assert busy.idle_timer is None
            await turn(ex, "idle")
            await ex._sessions["idle"].client._proc.wait()
            assert "idle" not in ex._sessions
            assert busy.client.is_running
            assert await ex.interrupt_session("busy")
            async for _event in stream:
                pass
            assert await turn(ex, "busy", "") == "3:hello"
    finally:
        await ex.close()


async def test_explicit_close_cancels_each_timer(tmp_path):
    ex = executor_for(tmp_path, 60)
    try:
        await turn(ex, "a")
        await turn(ex, "b")
        timers = [s.idle_timer for s in ex._sessions.values()]
        await ex.close_session("a")
        assert timers[0].cancelled() and not timers[1].cancelled()
    finally:
        await ex.close()
    assert timers[1].cancelled()
    assert not ex._sessions and not ex._closing


@pytest.mark.parametrize("value", ["-1", "0", "nan", "inf", "bad", ""])
def test_idle_timeout_setting_must_be_positive(monkeypatch, value):
    monkeypatch.setenv("HARNESS_ROVO_IDLE_TIMEOUT", value)
    with pytest.raises(ValueError, match="HARNESS_ROVO_IDLE_TIMEOUT"):
        _build_rovo_executor()


async def test_expiry_is_opt_in(tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_ROVO_IDLE_TIMEOUT", raising=False)
    assert _build_rovo_executor()._idle_timeout is None
    monkeypatch.setenv("HARNESS_ROVO_IDLE_TIMEOUT", "1.5")
    assert _build_rovo_executor()._idle_timeout == 1.5
    ex = executor_for(tmp_path, None)
    try:
        await turn(ex)
        assert ex._sessions["a"].idle_timer is None
    finally:
        await ex.close()
