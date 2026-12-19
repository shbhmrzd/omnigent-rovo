"""Transport evals use real pipes and the actual Omnigent event classes."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from omnigent.inner.executor import ExecutorConfig, ExecutorError, TextChunk, TurnComplete

from omnigent.community.harness.rovo.inner import rovo_executor
from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor


async def test_real_subprocess_streaming_and_warm_session_reuse(tmp_path):
    executor = RovoExecutor(cwd=str(tmp_path), turn_timeout=5)
    executor._command = lambda: [
        sys.executable,
        str(Path(__file__).parent / "fixtures" / "acp_server.py"),
    ]
    try:
        for turn, text in enumerate(["hello", "large"], 1):
            events = [
                event
                async for event in executor.run_turn(
                    [{"role": "user", "content": text, "session_id": "conversation"}],
                    [],
                    "",
                )
            ]
            assert not [e for e in events if isinstance(e, ExecutorError)], events
            expected = f"{turn}:" + ("x" * 100_000 if text == "large" else text)
            assert "".join(e.text for e in events if isinstance(e, TextChunk)) == expected
            assert isinstance(events[-1], TurnComplete)
            assert events[-1].response == expected
            assert len(executor._sessions) == 1
    finally:
        proc = (
            executor._sessions["conversation"].client._proc
            if executor._sessions["conversation"].client
            else None
        )
        await executor.close()
        if proc is not None:
            assert proc.returncode is not None


async def test_prepare_launch_only_for_new_processes(tmp_path):
    trace = tmp_path / "first.jsonl"
    env = {"ROVO_TEST_TRACE_FILE": str(trace)}
    executor = RovoExecutor(cwd=str(tmp_path), env=env, turn_timeout=5)
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    executor._command = Mock(return_value=[sys.executable, str(peer)])

    async def turn(key, model):
        messages = [{"role": "user", "session_id": key, "content": "hello"}]
        events = [
            e
            async for e in executor.run_turn(
                messages, [], "instructions", ExecutorConfig(model=model)
            )
        ]
        assert isinstance(events[-1], TurnComplete), events
        return events[-1].response

    try:
        with patch.object(
            rovo_executor, "_RovoSession", wraps=rovo_executor._RovoSession
        ) as states:
            assert await turn("one", "first") == "1:instructions\n\nhello"
            assert await turn("one", "second") == "2:hello"
            assert states.call_count == executor._command.call_count == 1
            records = [
                json.loads(line).get("message", {}) for line in trace.read_text().splitlines()
            ]
            assert [
                r["params"]["modelId"] for r in records if r.get("method") == "session/set_model"
            ] == ["first", "second"]
            assert "ROVO_UPGRADE_MODE" not in env

            proc = executor._sessions["one"].client._proc
            proc.terminate()
            await proc.wait()
            env["ROVO_UPGRADE_MODE"] = "manual"
            env["ROVO_TEST_TRACE_FILE"] = str(tmp_path / "restart.jsonl")
            assert await turn("one", "second") == "1:instructions\n\nhello"
            assert executor._sessions["one"].client._env["ROVO_UPGRADE_MODE"] == "manual"
            assert (tmp_path / "restart.jsonl").exists()
            assert states.call_count == 1
            assert await turn("two", "first") == "1:instructions\n\nhello"
            assert states.call_count == 2
            assert executor._command.call_count == 3
    finally:
        await executor.close()
