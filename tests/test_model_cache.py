"""Model metadata belongs to one ACP connection, not the conversation forever."""

import json
import os
import sys
from pathlib import Path

from omnigent.community.harness.rovo.inner.rovo_executor import _RovoSession

PEER = Path(__file__).parent / "fixtures" / "acp_server.py"


async def test_replacement_without_models_receives_explicit_selection(tmp_path):
    trace = tmp_path / "trace.jsonl"
    env = {**os.environ, "ROVO_TEST_TRACE_FILE": str(trace)}
    models = {"currentModelId": "chosen", "availableModels": [{"modelId": "chosen"}]}
    session = _RovoSession()
    try:
        await session.ensure(
            command=lambda: [sys.executable, str(PEER)],
            env={**env, "ROVO_TEST_MODELS": json.dumps(models)},
            cwd=str(tmp_path),
        )
        await session.set_model("chosen")
        await session.close()
        assert session.current_model_id is None
        assert session.available_models == []
        assert session.cwd is None
        await session.close()
        session.stderr_tail = "old startup error"
        await session.ensure(
            command=lambda: [sys.executable, str(PEER)], env=env, cwd=str(tmp_path)
        )
        assert session.stderr_tail == ""
        await session.set_model("chosen")
        await session.set_model("chosen")
        requests = [json.loads(line).get("message", {}) for line in trace.read_text().splitlines()]
        selections = [r for r in requests if r.get("method") == "session/set_model"]
        assert len(selections) == 1
        assert selections[0]["params"]["modelId"] == "chosen"
    finally:
        await session.close()
