"""Restrictive settings apply only to permission requests received over ACP."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import TextChunk, TurnCancelled, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_harness import _build_rovo_executor


@pytest.mark.parametrize(
    ("mode", "allowed"), [(None, True), ("auto", True), ("once", True), ("deny", False)]
)
async def test_permission_policy_and_cancel(tmp_path, monkeypatch, mode, allowed):
    monkeypatch.delenv("HARNESS_ROVO_PERMISSION_MODE", raising=False)
    if mode:
        monkeypatch.setenv("HARNESS_ROVO_PERMISSION_MODE", mode)
    trace = tmp_path / "permissions"
    executor = _build_rovo_executor()
    peer = Path(__file__).parent / "fixtures" / "permission_server.py"
    executor._command = lambda: [sys.executable, str(peer), str(trace)]
    messages = [{"role": "user", "content": "hello"}]
    try:
        async with asyncio.timeout(8):
            async for event in executor.run_turn(messages, [], ""):
                if isinstance(event, TextChunk):
                    await executor.interrupt_session("default")
            assert isinstance(event, TurnCancelled)
            follow = [e async for e in executor.run_turn(messages, [], "")]
            assert isinstance(follow[-1], TurnComplete)
        first, second = [
            json.loads(line)["result"]["outcome"] for line in trace.read_text().splitlines()
        ]
        assert first == {"outcome": "cancelled"}
        assert second == (
            {"outcome": "selected", "optionId": "yes"} if allowed else {"outcome": "cancelled"}
        )
    finally:
        await executor.close()


@pytest.mark.parametrize("mode", ["once", "deny"])
@pytest.mark.parametrize(
    "options",
    [
        [],
        None,
        [{"kind": "allow_always", "optionId": "persistent"}],
        [{"kind": "allow_once", "optionId": 5}],
        [{"kind": "allow_once"}],
        [None],
    ],
)
def test_restrictive_modes_do_not_guess(mode, options):
    from omnigent.community.harness.rovo.inner.rovo_acp import permission_response

    assert permission_response({"options": options}, mode) == {"outcome": {"outcome": "cancelled"}}


def test_deny_selects_only_explicit_reject_once():
    from omnigent.community.harness.rovo.inner.rovo_acp import permission_response

    options = [{"kind": "allow_once", "optionId": "yes"}, {"kind": "reject_once", "optionId": "no"}]
    assert permission_response({"options": options}, "deny")["outcome"]["optionId"] == "no"


@pytest.mark.parametrize("value", ["", "invalid", "always"])
def test_invalid_permission_mode_is_rejected(value, monkeypatch):
    monkeypatch.setenv("HARNESS_ROVO_PERMISSION_MODE", value)
    with pytest.raises(ValueError, match="HARNESS_ROVO_PERMISSION_MODE"):
        _build_rovo_executor()
