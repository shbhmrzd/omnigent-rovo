"""Late permission responses must respect the cancelled turn."""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from omnigent.community.harness.rovo.inner.rovo_acp import AcpClient, _auto_allow_permission


@pytest.mark.parametrize("timeout", [False, True])
async def test_late_permission_cancelled_and_next_turn_can_allow(tmp_path, timeout):
    trace = tmp_path / "permissions.jsonl"
    peer = Path(__file__).parent / "fixtures" / "permission_server.py"
    client = AcpClient([sys.executable, str(peer), str(trace)])
    await client.start()
    task = None
    try:
        await client.initialize()
        await client.session_new(cwd=str(tmp_path))
        started = asyncio.Event()

        async def update(_):
            started.set()

        task = asyncio.create_task(
            client.session_prompt("s1", [], on_update=update, timeout=0.1 if timeout else 3)
        )
        await asyncio.wait_for(started.wait(), 2)
        if timeout:
            with pytest.raises(TimeoutError):
                await task
        else:
            await client.session_cancel("s1")
            assert await task == "cancelled"
        async with asyncio.timeout(2):
            while not trace.exists():
                await asyncio.sleep(0.01)
        first = json.loads(trace.read_text().splitlines()[0])
        assert first["id"] == "permission-1"
        assert first["result"]["outcome"] == {"outcome": "cancelled"}
        assert await client.session_prompt("s1", [], on_update=AsyncMock(), timeout=2) == "end_turn"
        second = json.loads(trace.read_text().splitlines()[1])
        assert second["result"]["outcome"] == {"outcome": "selected", "optionId": "yes"}
        assert not client._pending
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await client.close()


@pytest.mark.parametrize("options", [None, [], [{"kind": "allow_once"}]])
def test_missing_option_ids_never_produce_invalid_selection(options):
    assert _auto_allow_permission({"options": options}) == {"outcome": {"outcome": "cancelled"}}


async def test_cancellation_during_custom_permission_handler_wins():
    entered = asyncio.Event()
    release = asyncio.Event()

    async def handler(method, params):
        entered.set()
        await release.wait()
        return {"outcome": {"outcome": "selected", "optionId": "yes"}}

    client = AcpClient(["unused"], request_handler=handler)
    client._write = AsyncMock()
    task = asyncio.create_task(
        client._handle_server_request(42, "session/request_permission", {"sessionId": "s1"})
    )
    await entered.wait()
    await client.session_cancel("s1")
    release.set()
    await task
    assert client._write.call_args.args[0] == {
        "jsonrpc": "2.0",
        "id": 42,
        "result": {"outcome": {"outcome": "cancelled"}},
    }
