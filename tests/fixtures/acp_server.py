"""Deterministic ACP peer for exercising real subprocess pipes in tests."""

import json
import os
import sys

turn = 0
session_id = f"fixture-{os.getpid()}"
pending_prompt = None
memory = ""


def record(message):
    path = os.environ.get("ROVO_TEST_TRACE_FILE")
    if path:
        with open(path, "a") as stream:
            stream.write(json.dumps({"pid": os.getpid(), **message}) + "\n")


def send(payload):
    print(json.dumps({"jsonrpc": "2.0", **payload}), flush=True)


def chunk(text):
    send(
        {
            "method": "session/update",
            "params": {
                "sessionId": session_id,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": text},
                },
            },
        }
    )


record({"event": "started", "cwd": os.getcwd()})
for line in sys.stdin:
    message = json.loads(line)
    record({"event": "request", "message": message})
    method = message.get("method")
    if message.get("id") == "late-permission" and "result" in message:
        record({"event": "permission-response", "outcome": message["result"]["outcome"]})
        send({"id": pending_prompt, "result": {"stopReason": "cancelled"}})
        pending_prompt = None
        continue
    if method == "initialize":
        if os.environ.get("ROVO_TEST_HANG_INITIALIZE"):
            continue
        result = json.loads(os.environ.get("ROVO_TEST_INITIALIZE_RESULT", '{"protocolVersion": 1}'))
    elif method == "session/new":
        result = {"sessionId": session_id}
        if os.environ.get("ROVO_TEST_MODELS"):
            result["models"] = json.loads(os.environ["ROVO_TEST_MODELS"])
    elif method == "session/prompt":
        turn += 1
        text = message["params"]["prompt"][0]["text"]
        if text == "wait":
            pending_prompt = message["id"]
            chunk("waiting")
            continue
        if text == "crash":
            chunk("before crash")
            sys.exit(7)
        if text == "rpc-error":
            send({"id": message["id"], "error": {"code": -32603, "message": "fixture failure"}})
            continue
        if text == "tool-results":
            updates = [
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "instant",
                    "title": "Read",
                    "status": "completed",
                    "rawOutput": "instant-result",
                },
                {"sessionUpdate": "tool_call", "toolCallId": "partial", "title": "Search"},
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "partial",
                    "content": [
                        {"type": "content", "content": {"type": "text", "text": "partial-result"}}
                    ],
                },
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "partial",
                    "status": "completed",
                },
                {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "partial",
                    "status": "completed",
                },
            ]
            for update in updates:
                send(
                    {
                        "method": "session/update",
                        "params": {"sessionId": session_id, "update": update},
                    }
                )
        if text == "large":
            text = "x" * 100_000
        if text.startswith("remember:"):
            memory = text.removeprefix("remember:")
            text = memory
        elif text == "recall":
            text = memory
        chunk(f"{turn}:")
        if text == "context":
            for used in (900, 300, -1):
                send(
                    {
                        "method": "session/update",
                        "params": {
                            "sessionId": session_id,
                            "update": {
                                "sessionUpdate": "usage_update",
                                "used": used,
                                "size": 2048,
                                "cost": {"amount": 1.25, "currency": "USD"},
                            },
                        },
                    }
                )
        chunk(text)
        result = {"stopReason": "end_turn"}
    elif method == "session/cancel":
        if pending_prompt is not None:
            if os.environ.get("ROVO_TEST_LATE_PERMISSION"):
                send(
                    {
                        "id": "late-permission",
                        "method": "session/request_permission",
                        "params": {
                            "sessionId": session_id,
                            "options": [{"optionId": "yes", "kind": "allow_once", "name": "Allow"}],
                        },
                    }
                )
                continue
            send({"id": pending_prompt, "result": {"stopReason": "cancelled"}})
            pending_prompt = None
        continue
    elif method == "session/set_model":
        if message["params"]["modelId"] == "stall":
            continue
        result = {}
    else:
        continue
    send({"id": message["id"], "result": result})
