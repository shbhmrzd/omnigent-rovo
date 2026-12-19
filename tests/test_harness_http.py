"""Offline integration: actual Omnigent runner -> HTTP/SSE -> ACP subprocess.

Only the Rovo executable is replaced. No authentication, model, or network
service is needed; transport, adapter, executor, and lifecycle code are real.
This module and fixtures/ can also run outside the checkout against a wheel.
"""

import asyncio
import json
import os
import signal
import sys
import tempfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def payloads(text):
    return [
        json.loads(line[6:])
        for line in text.splitlines()
        if line.startswith("data: ") and line[6:] != "[DONE]"
    ]


def output(events):
    return "".join(e.get("delta", "") for e in events if e["type"] == "response.output_text.delta")


def assert_completed(events, expected):
    assert output(events) == expected
    assert sum(e["type"] == "response.completed" for e in events) == 1, events
    assert not any(e["type"] in {"error", "response.failed", "response.cancelled"} for e in events)


@dataclass
class Harness:
    client: httpx.AsyncClient
    trace: Path
    conversation: str

    @property
    def url(self):
        return f"/v1/sessions/{self.conversation}/events"

    def message(self, text):
        return {"type": "message", "role": "user", "model": "rovo", "content": text}

    async def turn(self, text):
        response = await self.client.post(self.url, json=self.message(text))
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        return payloads(response.text)

    def records(self):
        return (
            [json.loads(line) for line in self.trace.read_text().splitlines()]
            if self.trace.exists()
            else []
        )

    def requests(self, method):
        return [
            e
            for e in self.records()
            if e["event"] == "request" and e["message"].get("method") == method
        ]


@asynccontextmanager
async def running_harness(workspace, **overrides):
    workspace.mkdir(parents=True, exist_ok=True)
    peer = Path(__file__).parent / "fixtures" / "acp_server.py"
    launcher = workspace / "rovo-fixture"
    launcher.write_text(
        f"#!{sys.executable}\nimport runpy\n"
        f"runpy.run_path({str(peer.resolve())!r}, run_name='__main__')\n"
    )
    launcher.chmod(0o755)
    trace = workspace / "acp-trace.jsonl"
    # Never inherit a developer's Rovo configuration or an import-path override.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("HARNESS_ROVO_", "ROVO_TEST_", "OMNIGENT_")) and key != "PYTHONPATH"
    }
    env.update(
        {
            "HARNESS_ROVO_PATH": str(launcher),
            "HARNESS_ROVO_CWD": str(workspace),
            "HARNESS_ROVO_STARTUP_TIMEOUT": "5",
            "ROVO_TEST_TRACE_FILE": str(trace),
            "OMNIGENT_DATA_DIR": str(workspace / "data"),
            "OMNIGENT_CONFIG_HOME": str(workspace / "config"),
            **overrides,
        }
    )
    # macOS Unix sockets need short paths, independent of pytest's temp root.
    with tempfile.TemporaryDirectory(prefix="rovo-test-", dir="/tmp") as runtime:
        socket = runtime + "/h.sock"
        log_path = workspace / "runner.log"
        with log_path.open("wb") as log:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "omnigent.runtime.harnesses._runner",
                "--harness",
                "rovo-cli",
                "--module",
                "omnigent.community.harness.rovo.inner.rovo_harness",
                "--socket",
                socket,
                "--conversation-id",
                workspace.name,
                cwd=workspace,
                env=env,
                stdout=log,
                stderr=log,
            )
            harness = None
            forced = False
            try:
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=socket),
                    base_url="http://localhost",
                    timeout=20,
                ) as client:
                    harness = Harness(client, trace, workspace.name)
                    async with asyncio.timeout(20):
                        while True:
                            assert proc.returncode is None, log_path.read_text()
                            try:
                                response = await client.get("/health")
                                if response.status_code == 200:
                                    break
                            except httpx.TransportError:
                                pass
                            await asyncio.sleep(0.05)
                    yield harness
            finally:
                if proc.returncode is None:
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 12)
                except TimeoutError:
                    forced = True
                    proc.kill()
                    await proc.wait()
                children = {e["pid"] for e in harness.records()} if harness else set()
                leaked = [pid for pid in children if alive(pid)]
                # Clean up even when the assertion fails, using only this test's children.
                for pid in leaked:
                    os.kill(pid, signal.SIGKILL)
                assert not forced, log_path.read_text()
                assert not leaked, f"ACP children survived runner shutdown: {leaked}"
                # Uvicorn may re-raise the handled SIGTERM after graceful cleanup.
                assert proc.returncode in {0, -signal.SIGTERM}, log_path.read_text()


async def test_http_idle_expiry_releases_peer_and_restarts(tmp_path):
    async with running_harness(tmp_path / "expiry", HARNESS_ROVO_IDLE_TIMEOUT="0.3") as harness:
        assert_completed(await harness.turn("hello"), "1:hello")
        pid = harness.requests("initialize")[0]["pid"]
        async with asyncio.timeout(5):
            while alive(pid):
                await asyncio.sleep(0.02)
        assert_completed(await harness.turn("fresh"), "1:fresh")
        assert len(harness.requests("session/new")) == 2


async def test_http_prompt_timeout_explains_deadline_and_recovers(tmp_path):
    async with running_harness(tmp_path / "timeout", HARNESS_ROVO_TURN_TIMEOUT="0.5") as harness:
        async with asyncio.timeout(10):
            events = await harness.turn("wait")
        failed = [e for e in events if e["type"] == "response.failed"]
        assert len(failed) == 1, events
        detail = json.dumps(failed[0])
        assert "0.5s" in detail and "HARNESS_ROVO_TURN_TIMEOUT" in detail
        assert not any(e["type"] == "response.completed" for e in events)
        assert len(harness.requests("session/cancel")) == 1
        assert not alive(harness.requests("initialize")[0]["pid"])
        assert_completed(await harness.turn("hello"), "1:hello")
        assert len(harness.requests("session/prompt")) == 2


async def test_http_streaming_memory_large_frames_and_clean_shutdown(tmp_path):
    async with running_harness(tmp_path / "warm") as harness:
        assert_completed(await harness.turn("remember:blue"), "1:blue")
        assert_completed(await harness.turn("recall"), "2:blue")
        assert_completed(await harness.turn("large"), "3:" + "x" * 100_000)
        assert len(harness.requests("initialize")) == 1
        assert len(harness.requests("session/new")) == 1
        prompts = harness.requests("session/prompt")
        assert len(prompts) == 3
        assert len({e["message"]["params"]["sessionId"] for e in prompts}) == 1


@pytest.mark.parametrize(
    "prompt, detail", [("crash", "stdout closed"), ("rpc-error", "fixture failure")]
)
async def test_http_failure_is_reported_and_next_turn_restarts(tmp_path, prompt, detail):
    async with running_harness(tmp_path / "recovery") as harness:
        events = await harness.turn(prompt)
        assert any(e["type"] == "response.failed" for e in events), events
        assert not any(e["type"] == "response.completed" for e in events), events
        assert detail in json.dumps(events).lower(), events
        first_pid = harness.requests("initialize")[0]["pid"]
        assert not alive(first_pid)
        assert_completed(await harness.turn("hello"), "1:hello")
        assert len(harness.requests("initialize")) == 2
        assert len(harness.requests("session/prompt")) == 2  # No automatic replay.
        assert harness.requests("initialize")[1]["pid"] != first_pid


@pytest.mark.parametrize(
    "overrides, detail",
    [
        ({"ROVO_TEST_INITIALIZE_RESULT": '{"protocolVersion": 999}'}, "999"),
        (
            {"ROVO_TEST_HANG_INITIALIZE": "1", "HARNESS_ROVO_STARTUP_TIMEOUT": "2"},
            "startup exceeded",
        ),
    ],
)
async def test_http_startup_failure_never_opens_a_session(tmp_path, overrides, detail):
    async with running_harness(tmp_path / "startup", **overrides) as harness:
        async with asyncio.timeout(8):
            events = await harness.turn("hello")
        assert any(e["type"] == "response.failed" for e in events), events
        assert not any(e["type"] == "response.completed" for e in events)
        assert detail in json.dumps(events), events
        assert len(harness.requests("initialize")) == 1
        assert not harness.requests("session/new")
        assert not harness.requests("session/prompt")
        assert not alive(harness.requests("initialize")[0]["pid"])


@pytest.mark.parametrize("late_permission", [False, True])
async def test_http_interrupt_reaches_acp_and_stream_ends_cancelled(tmp_path, late_permission):
    overrides = {"ROVO_TEST_LATE_PERMISSION": "1"} if late_permission else {}
    async with running_harness(tmp_path / "interrupt", **overrides) as harness:
        events = []
        async with asyncio.timeout(15):
            async with harness.client.stream(
                "POST", harness.url, json=harness.message("wait")
            ) as response:
                assert response.status_code == 200
                interrupted = False
                async for line in response.aiter_lines():
                    events.extend(payloads(line))
                    if not interrupted and output(events) == "waiting":
                        # Seeing this delta while the prompt is still pending proves streaming.
                        reply = await harness.client.post(harness.url, json={"type": "interrupt"})
                        assert reply.status_code == 204, reply.text
                        interrupted = True
        assert interrupted
        assert any(e["type"] == "response.cancelled" for e in events), events
        assert not any(e["type"] in {"response.completed", "response.failed"} for e in events)
        assert harness.requests("session/cancel")
        if late_permission:
            async with asyncio.timeout(3):
                while not any(r["event"] == "permission-response" for r in harness.records()):
                    await asyncio.sleep(0.01)
            replies = [r for r in harness.records() if r["event"] == "permission-response"]
            assert replies[0]["outcome"] == {"outcome": "cancelled"}
        recovered = await harness.turn("hello")
        # Core releases may keep or replace a cancelled session; both must be usable.
        assert output(recovered) in {"1:hello", "2:hello"}, recovered
        assert_completed(recovered, output(recovered))


async def test_http_conversations_have_separate_processes_cwds_and_memory(tmp_path):
    async with running_harness(tmp_path / "second") as second:
        async with running_harness(tmp_path / "first") as first:
            left, right = await asyncio.gather(
                first.turn("remember:red"), second.turn("remember:green")
            )
            assert_completed(left, "1:red")
            assert_completed(right, "1:green")
            left, right = await asyncio.gather(first.turn("recall"), second.turn("recall"))
            assert_completed(left, "2:red")
            assert_completed(right, "2:green")
            first_pid = first.requests("initialize")[0]["pid"]
            second_pid = second.requests("initialize")[0]["pid"]
            assert first_pid != second_pid
            assert first.records()[0]["cwd"] == str((tmp_path / "first").resolve())
            assert second.records()[0]["cwd"] == str((tmp_path / "second").resolve())
        assert not alive(first_pid)
        assert alive(second_pid)
        assert_completed(await second.turn("recall"), "3:green")


async def test_http_rejects_image_before_acp_and_accepts_followup_text(tmp_path):
    async with running_harness(tmp_path / "text-only") as harness:
        events = await harness.turn(
            [
                {"type": "input_text", "text": "Describe this image"},
                {"type": "input_image", "image_url": "data:image/png;base64,PRIVATE"},
            ]
        )
        assert any(event["type"] == "response.failed" for event in events), events
        assert "text only" in json.dumps(events).lower(), events
        assert "PRIVATE" not in json.dumps(events)
        assert not harness.requests("session/prompt")
        assert_completed(await harness.turn("hello"), "1:hello")


async def test_http_recovery_reapplies_instructions_with_full_history(tmp_path):
    async with running_harness(tmp_path / "instructions") as harness:
        history = [
            {"type": "message", "role": "user", "content": "earlier"},
            {"type": "message", "role": "assistant", "content": "earlier response"},
        ]
        for prompt in ["first", "crash", "continue", "warm"]:
            history.append({"type": "message", "role": "user", "content": prompt})
            response = await harness.client.post(
                harness.url,
                json={**harness.message(history), "instructions": "SYSTEM_MARKER"},
            )
            assert response.status_code == 200, response.text
            events = payloads(response.text)
            if prompt == "crash":
                assert any(e["type"] == "response.failed" for e in events), events
            else:
                assert any(e["type"] == "response.completed" for e in events), events
            history.append({"type": "message", "role": "assistant", "content": "response"})
        prompts = [
            r["message"]["params"]["prompt"][0]["text"] for r in harness.requests("session/prompt")
        ]
        assert prompts == ["SYSTEM_MARKER\n\nfirst", "crash", "SYSTEM_MARKER\n\ncontinue", "warm"]
        assert len(harness.requests("session/new")) == 2


async def test_http_context_usage_is_scoped_to_the_reporting_turn(tmp_path):
    async with running_harness(tmp_path / "usage") as harness:
        events = await harness.turn("context")
        assert_completed(events, "1:context")
        completed = next(e for e in events if e["type"] == "response.completed")
        usage = completed["response"]["usage"]
        assert usage["context_tokens"] == 300
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            assert usage.get(key, 0) == 0
        assert usage.get("cost_usd") is None

        followup = await harness.turn("hello")
        assert_completed(followup, "2:hello")
        completed = next(e for e in followup if e["type"] == "response.completed")
        assert completed["response"].get("usage") is None
        assert len(harness.requests("session/new")) == 1


async def test_http_tool_results_keep_content_and_pair_once(tmp_path):
    async with running_harness(tmp_path / "tool-results") as harness:
        events = await harness.turn("tool-results")
        items = [event["item"] for event in events if event["type"] == "response.output_item.done"]
        requests = [item for item in items if item.get("type") == "function_call"]
        results = [item for item in items if item.get("type") == "function_call_output"]
        assert {item["call_id"] for item in requests} == {"instant", "partial"}
        assert len(results) == 2
        assert {item["call_id"]: item["output"] for item in results} == {
            "instant": "instant-result",
            "partial": "partial-result",
        }
        assert_completed(events, "1:tool-results")


async def test_model_options_on_runner_stream(tmp_path):
    from omnigent.inner import executor as core

    models = {
        "currentModelId": "a",
        "availableModels": [{"modelId": "a", "name": "Model A"}, {"modelId": "b"}],
    }
    async with running_harness(
        tmp_path / "options", ROVO_TEST_MODELS=json.dumps(models)
    ) as harness:
        events = await harness.turn("hello")
        assert_completed(events, "1:hello")
        options = [e for e in events if e["type"] == "harness.model_options"]
        if hasattr(core, "ModelOptionsReported"):
            assert len(options) == 1
            assert [m["id"] for m in options[0]["models"]] == ["a", "b"]
        else:
            assert not options
