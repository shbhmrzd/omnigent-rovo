"""ACP tool events may finish immediately or carry output in content blocks."""

import pytest
from omnigent.inner.executor import ToolCallComplete, ToolCallRequest, ToolCallStatus

from omnigent.community.harness.rovo.inner.rovo_executor import _translate_update


@pytest.mark.parametrize(
    "status, expected", [("completed", ToolCallStatus.SUCCESS), ("failed", ToolCallStatus.ERROR)]
)
def test_initial_terminal_tool_call_emits_one_request_and_completion(status, expected):
    state = {}
    update = {
        "sessionUpdate": "tool_call",
        "toolCallId": "t1",
        "title": "Read file",
        "status": status,
        "rawOutput": "result",
    }
    events = _translate_update(update, state)
    assert [type(e) for e in events] == [ToolCallRequest, ToolCallComplete]
    assert events[1].status == expected
    assert events[1].result == "result"
    assert events[0].metadata["call_id"] == events[1].metadata["call_id"] == "t1"
    assert _translate_update(update, state) == []


def test_partial_content_survives_interleaved_status_only_completion():
    state = {}
    for call_id in ["first", "second"]:
        _translate_update(
            {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": call_id}, state
        )
        _translate_update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call_id,
                "content": [
                    {"type": "content", "content": {"type": "text", "text": f"result-{call_id}"}}
                ],
            },
            state,
        )
    for call_id in ["second", "first"]:
        update = {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": "completed"}
        events = _translate_update(update, state)
        assert len(events) == 1 and events[0].result == f"result-{call_id}"
        assert events[0].metadata["call_id"] == call_id
        assert _translate_update(update, state) == []


@pytest.mark.parametrize("value", [False, 0, "", {"files": 2}])
def test_raw_output_takes_precedence_and_null_update_retains_it(value):
    state = {}
    _translate_update(
        {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Read", "rawOutput": value},
        state,
    )
    events = _translate_update(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t1",
            "status": "completed",
            "rawOutput": None,
            "content": [{"type": "content", "content": {"type": "text", "text": "fallback"}}],
        },
        state,
    )
    assert events[0].result == value
