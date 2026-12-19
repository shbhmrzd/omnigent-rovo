"""Report the agent's own model list only on versions supporting picker events."""

import json
import os
import sys
from pathlib import Path

from omnigent.inner import executor as core

from omnigent.community.harness.rovo.inner.rovo_executor import RovoExecutor

from .test_harness_http import assert_completed, running_harness

MODELS = {
    "currentModelId": "a",
    "availableModels": [
        {"modelId": "a", "name": "Model A"},
        {"modelId": "b"},
        {"modelId": "a", "name": "duplicate"},
        {},
        None,
        {"modelId": 2},
        {"modelId": " "},
        {"modelId": False},
    ],
}


async def test_model_options_track_peer_and_original_default(tmp_path):
    env = {**os.environ, "ROVO_TEST_MODELS": json.dumps(MODELS)}
    ex = RovoExecutor(cwd=str(tmp_path), env=env, model="b")
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    ex._command = lambda: [sys.executable, str(peer)]

    async def turn():
        messages = [{"role": "user", "content": "hello"}]
        events = [e async for e in ex.run_turn(messages, [], "")]
        assert isinstance(events[-1], core.TurnComplete)
        return [e.models for e in events if type(e).__name__ == "ModelOptionsReported"]

    try:
        options = await turn()
        state = ex._sessions["default"]
        assert state.current_model_id == "b"
        assert state.available_models == ["a", "b"]
        expected = [
            {"id": "a", "displayName": "Model A", "isDefault": True},
            {"id": "b", "displayName": "b", "isDefault": False},
        ]
        assert options == ([expected] if hasattr(core, "ModelOptionsReported") else [])
        assert await turn() == []
        proc = state.client._proc
        proc.terminate()
        await proc.wait()
        del env["ROVO_TEST_MODELS"]
        assert await turn() == []
        assert state.available_models == []
    finally:
        await ex.close()


async def test_model_options_on_runner_stream(tmp_path):
    async with running_harness(
        tmp_path / "options", ROVO_TEST_MODELS=json.dumps(MODELS)
    ) as harness:
        events = await harness.turn("hello")
        assert_completed(events, "1:hello")
        options = [e for e in events if e["type"] == "harness.model_options"]
        if hasattr(core, "ModelOptionsReported"):
            assert len(options) == 1
            assert [m["id"] for m in options[0]["models"]] == ["a", "b"]
        else:
            assert not options
