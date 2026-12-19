"""An ACP acknowledgement of cancellation must not look like a success."""

import asyncio
import sys
from pathlib import Path

from omnigent.inner.executor import TextChunk, TurnCancelled, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor


async def test_cancelled_turn_preserves_partial_text_and_reuses_session(tmp_path):
    executor = RovoExecutor(cwd=str(tmp_path), turn_timeout=5)
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    executor._command = lambda: [sys.executable, str(peer)]
    try:
        events = []
        async with asyncio.timeout(10):
            async for event in executor.run_turn([{"role": "user", "content": "wait"}], [], ""):
                events.append(event)
                if isinstance(event, TextChunk):
                    assert await executor.interrupt_session("default")
        assert [type(event) for event in events] == [TextChunk, TurnCancelled]
        assert events[0].text == "waiting"
        messages = [{"role": "user", "content": "hello"}]
        followup = [event async for event in executor.run_turn(messages, [], "")]
        assert isinstance(followup[-1], TurnComplete)
        assert followup[-1].response == "2:hello"
    finally:
        await executor.close()
