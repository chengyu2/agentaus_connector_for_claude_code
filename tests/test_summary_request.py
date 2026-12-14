"""Claude Code's conversation-summary (compaction) request is answered with text, never
re-asked into a tool call (2026-12-14: the stall check forced `tool_choice: required`
on a 14.8k-char summary and Claude Code reported "summarization produced empty response")."""
from agentaus_bridge.conversation_text import is_summary_request
from agentaus_bridge.helper_calls import _checks_apply
from agentaus_bridge.stall_check import _worth_checking

TOOLS = [{"name": "Bash", "input_schema": {"type": "object"}}]
SUMMARY_USER = ("Your task is to create a detailed summary of the conversation so far, paying "
                "close attention to the user's explicit requests and your previous actions.")


def _body(system="You are Claude Code.", last="Fix the bug in app.py", tools=TOOLS):
    return {"system": system, "tools": tools,
            "messages": [{"role": "user", "content": "start"},
                         {"role": "assistant", "content": "ok"},
                         {"role": "user", "content": [{"type": "text", "text": last}]}]}


def test_detects_claude_code_summary_prompt():
    assert is_summary_request(_body(last=SUMMARY_USER))
    assert is_summary_request(_body(system=[{"type": "text", "text":
        "You are a helpful AI assistant tasked with summarizing conversations."}]))
    assert is_summary_request(_body(last="CRITICAL: Respond with TEXT ONLY. Do NOT call any tools."))


def test_ordinary_turns_are_not_summary_requests():
    assert not is_summary_request(_body())
    assert not is_summary_request(_body(last="Please summarise app.py for me"))
    assert not is_summary_request({"messages": []})


def test_no_rewriting_passes_on_a_summary():
    assert _checks_apply(_body()) is True
    assert _checks_apply(_body(last=SUMMARY_USER)) is False


def test_summary_is_never_judged_stalled():
    announcing = "I will now read the file and then update the tests."
    assert _worth_checking(_body(), announcing, tools_offered=True, called_a_tool=False)
    assert not _worth_checking(_body(last=SUMMARY_USER), announcing,
                               tools_offered=True, called_a_tool=False)
