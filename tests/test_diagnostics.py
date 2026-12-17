"""Real pipe regressions for bounded stderr and actionable frame errors."""

import asyncio
import sys

import pytest

from omnigent.community.harness.rovo.inner.rovo_acp import AcpClient, AcpError


@pytest.mark.parametrize("newline", [False, True])
async def test_stderr_beyond_frame_limit_keeps_draining(newline):
    code = """
import sys, json
request=json.loads(sys.stdin.readline())
for _ in range(140):
    sys.stderr.write('é' * 65536 + ('\\n' if NEWLINE else ''))
sys.stderr.write('\\nRECENT_DIAGNOSTIC\\n')
sys.stderr.flush()
print(json.dumps({'id':request['id'], 'result':{'protocolVersion':1}}), flush=True)
""".replace("NEWLINE", repr(newline))
    client = AcpClient([sys.executable, "-c", code])
    await client.start()
    try:
        await asyncio.wait_for(client.initialize(), 4)
        await asyncio.wait_for(client._stderr_task, 2)
        tail = client.stderr_tail
        assert len(tail.encode()) <= 16 * 1024
        assert "truncated" in tail
        assert "RECENT_DIAGNOSTIC" in tail
    finally:
        await client.close()
    assert client._proc.returncode is not None
    assert not client._pending


async def test_oversized_stdout_reports_the_frame_limit():
    code = "import sys;sys.stdin.readline();print('x' * (8 * 1024 * 1024 + 1), flush=True)"
    client = AcpClient([sys.executable, "-c", code])
    await client.start()
    try:
        with pytest.raises(AcpError, match="frame.*8388608"):
            await asyncio.wait_for(client.initialize(), 3)
    finally:
        await client.close()
    assert client._proc.returncode is not None
    assert not client._pending
