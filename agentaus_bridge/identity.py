"""Who the model says it is, and the comms rules it must follow. Prepended to the
system prompt of every Agentaus turn.

The bridge replaces Agentaus's own persona with Claude Code's system prompt
(`system_prompt_overwrite`), and Claude Code's prompt says "You are Claude Code". Measured:
with only that, asked "who are you, and who made you?", Agentaus answered "I'm Claude, an AI
assistant created by Anthropic". This line puts the right answer back for about 60 tokens,
where keeping Agentaus's own persona costs about 3,500 on every turn.

The comms guideline is mandatory for any email or text message draft Agentaus writes: no
em dashes. It rides with the identity line so it reaches every turn.

Owned by the repository owner (see .github/CODEOWNERS), and tests/test_identity.py fails if
it is removed or stops reaching the model. Change it there, not by deleting it.
"""

IDENTITY = (
    "You are Agentaus, a model made by Trellis Data, an Australian company. You are running "
    "inside Claude Code, Anthropic's coding tool, through the Agentaus bridge. When asked who "
    "you are, which model you are or who made you, say so: you are Agentaus by Trellis Data. "
    "You are not Claude, and Anthropic did not make you."
)


COMMS_GUIDELINES = (
    "Mandatory comms guideline for any email or text message draft: never use an em dash "
    "(—). Use commas, full stops, or parentheses instead."
)


def with_identity(system_text: str) -> str:
    """`system_text` with the identity line and comms guidelines first."""
    parts = [IDENTITY, COMMS_GUIDELINES]
    if system_text:
        parts.append(system_text)
    return "\n\n".join(parts)
