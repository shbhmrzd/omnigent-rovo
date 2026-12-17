"""Peer that asks for permission after cancellation, then on the next turn."""

import json
import sys
import time

turn = 0
pending = None


def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def permission():
    send(
        {
            "id": f"permission-{turn}",
            "method": "session/request_permission",
            "params": {
                "sessionId": "s1",
                "toolCall": {"toolCallId": "t1"},
                "options": [{"optionId": "yes", "kind": "allow_once", "name": "Allow once"}],
            },
        }
    )


for line in sys.stdin:
    request = json.loads(line)
    method = request.get("method")
    if method == "initialize":
        send({"id": request["id"], "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"id": request["id"], "result": {"sessionId": "s1"}})
    elif method == "session/prompt":
        turn += 1
        pending = request["id"]
        if turn == 1:
            send(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "s1",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"text": "waiting"},
                        },
                    },
                }
            )
        else:
            permission()
    elif method == "session/cancel":
        if len(sys.argv) > 2:
            time.sleep(float(sys.argv[2]))
        permission()
    elif str(request.get("id", "")).startswith("permission-"):
        with open(sys.argv[1], "a") as stream:
            stream.write(json.dumps(request) + "\n")
        send({"id": pending, "result": {"stopReason": "cancelled" if turn == 1 else "end_turn"}})
