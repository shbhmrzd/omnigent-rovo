"""Handshake regressions against a real JSON-RPC subprocess, not a client mock."""

import json
import os
import sys
from pathlib import Path

import pytest
from omnigent.inner.executor import ExecutorError, TurnComplete

from omnigent.community.harness.rovo.inner.rovo_acp import AcpClient, AcpError
from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor

PEER = Path(__file__).parent / "fixtures" / "acp_server.py"


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"protocolVersion": 999},
        {"protocolVersion": 0},
        {"protocolVersion": "1"},
        {"protocolVersion": True},
        {"protocolVersion": 1.0},
        {"protocolVersion": None},
        ["not an object"],
        {"protocolVersion": 1, "agentCapabilities": []},
        {"protocolVersion": 1, "agentCapabilities": None},
        {"protocolVersion": 1, "agentCapabilities": True},
    ],
)
async def test_invalid_handshake_closes_real_subprocess(result):
    client = AcpClient(
        [sys.executable, str(PEER)],
        env={**os.environ, "ROVO_TEST_INITIALIZE_RESULT": json.dumps(result)},
    )
    await client.start()
    try:
        with pytest.raises(AcpError, match="(?i)initializ|protocol|capabilit"):
            await client.initialize()
        assert client._proc.returncode is not None
        assert client.protocol_version is None
        assert client.agent_capabilities == {}
        assert not client._pending
    finally:
        await client.close()


@pytest.mark.parametrize(
    "capabilities",
    [None, {}, {"loadSession": False}, {"loadSession": True, "_meta": {"future": {"v": 2}}}],
)
async def test_negotiated_capabilities_survive_session_creation(capabilities):
    result = {"protocolVersion": 1, "agentInfo": {"name": "fixture", "version": "1"}}
    if capabilities is not None:
        result["agentCapabilities"] = capabilities
    client = AcpClient(
        [sys.executable, str(PEER)],
        env={**os.environ, "ROVO_TEST_INITIALIZE_RESULT": json.dumps(result)},
    )
    await client.start()
    try:
        assert await client.initialize() == result
        assert (await client.session_new(cwd="/tmp"))["sessionId"]
        assert client.protocol_version == 1
        assert client.agent_capabilities == (capabilities or {})
    finally:
        await client.close()
    assert client.protocol_version is None
    assert client.agent_capabilities == {}


async def test_capabilities_are_a_snapshot_of_the_successful_handshake():
    result = {"protocolVersion": 1, "agentCapabilities": {"_meta": {"future": [1, 2]}}}
    client = AcpClient(
        [sys.executable, str(PEER)],
        env={**os.environ, "ROVO_TEST_INITIALIZE_RESULT": json.dumps(result)},
    )
    await client.start()
    try:
        response = await client.initialize()
        response["agentCapabilities"]["_meta"]["future"].append(3)
        assert client.agent_capabilities == {"_meta": {"future": [1, 2]}}
    finally:
        await client.close()


async def test_executor_does_not_create_session_after_incompatible_handshake(tmp_path):
    trace = tmp_path / "trace.jsonl"
    executor = RovoExecutor(
        cwd=str(tmp_path),
        env={
            **os.environ,
            "ROVO_TEST_INITIALIZE_RESULT": '{"protocolVersion": 999}',
            "ROVO_TEST_TRACE_FILE": str(trace),
        },
    )
    executor._command = lambda: [sys.executable, str(PEER)]
    try:
        events = [e async for e in executor.run_turn([{"role": "user", "content": "hi"}], [], "")]
        errors = [e for e in events if isinstance(e, ExecutorError)]
        assert len(errors) == 1, events
        assert "999" in errors[0].message
        assert not any(isinstance(e, TurnComplete) for e in events)
        methods = [
            entry["message"]["method"]
            for line in trace.read_text().splitlines()
            if (entry := json.loads(line))["event"] == "request"
        ]
        assert methods == ["initialize"]
        assert executor._sessions["default"].client is None
    finally:
        await executor.close()
