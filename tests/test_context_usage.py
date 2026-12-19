"""ACP usage describes current context occupancy, including after compaction."""

from unittest.mock import AsyncMock, patch

import pytest
from omnigent.inner.executor import TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor


@pytest.mark.parametrize(
    "invalid",
    [
        {"size": 2048},
        {"used": 10},
        {"used": -1, "size": 2048},
        {"used": True, "size": 2048},
        {"used": "1", "size": 2048},
        {"used": 1.5, "size": 2048},
        {"used": 1, "size": None},
        {"used": 1, "size": -1},
        {"used": 2**64, "size": 2048},
    ],
)
async def test_invalid_snapshot_cannot_replace_zero_or_create_usage(invalid):
    client = AsyncMock()
    client.session_new.return_value = {"sessionId": "s1"}

    async def prompt(session_id, prompt, *, on_update, timeout):
        if prompt[0]["text"] == "first":
            await on_update({"sessionUpdate": "usage_update", "used": 0, "size": 2048})
        await on_update({"sessionUpdate": "usage_update", **invalid})
        return "end_turn"

    client.session_prompt = prompt
    executor = RovoExecutor()
    try:
        with patch(
            "omnigent.community.harness.rovo.inner.rovo_executor.AcpClient", return_value=client
        ):
            for text, expected in (("first", {"context_tokens": 0}), ("second", None)):
                messages = [{"role": "user", "content": text}]
                events = [e async for e in executor.run_turn(messages, [], "")]
                assert len(events) == 1 and isinstance(events[0], TurnComplete)
                assert events[0].usage == expected
    finally:
        await executor.close()
