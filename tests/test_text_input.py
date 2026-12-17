"""Unsupported attachments must not be serialized into model prompt text."""

from unittest.mock import AsyncMock, patch

import pytest
from omnigent.inner.executor import ExecutorError

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor, _latest_user_text


@pytest.mark.parametrize("kind", ["input_image", "input_file", "input_audio", "image", "resource"])
async def test_unsupported_content_is_rejected_before_spawning(kind):
    executor = RovoExecutor()
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "input_text", "text": "Inspect"},
                {"type": kind, "data": "SENTINEL" * 10000},
            ],
        }
    ]
    peer = AsyncMock()
    peer.session_new.return_value = {"sessionId": "s1"}
    peer.session_prompt.return_value = "end_turn"
    with patch(
        "omnigent.community.harness.rovo.inner.rovo_executor.AcpClient", return_value=peer
    ) as factory:
        events = [e async for e in executor.run_turn(messages, [], "")]
    assert len(events) == 1 and isinstance(events[0], ExecutorError)
    assert not events[0].retryable
    assert "text" in events[0].message.lower()
    assert "SENTINEL" not in events[0].message
    factory.assert_not_called()


async def test_text_turn_still_works_after_rejected_attachment():
    executor = RovoExecutor()
    peer = AsyncMock()
    peer.session_new.return_value = {"sessionId": "s1"}
    peer.session_prompt.return_value = "end_turn"
    with patch("omnigent.community.harness.rovo.inner.rovo_executor.AcpClient", return_value=peer):
        try:
            _ = [
                e
                async for e in executor.run_turn(
                    [{"role": "user", "content": [{"type": "input_image"}]}], [], ""
                )
            ]
            _ = [e async for e in executor.run_turn([{"role": "user", "content": "hello"}], [], "")]
            assert peer.session_prompt.await_count == 1
            assert peer.session_prompt.call_args.args[1] == [{"type": "text", "text": "hello"}]
        finally:
            await executor.close()


def test_text_blocks_preserve_order_without_json_wrapping():
    assert (
        _latest_user_text(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "first"},
                        {"type": "input_text", "text": "second"},
                    ],
                }
            ]
        )
        == "first\nsecond"
    )
