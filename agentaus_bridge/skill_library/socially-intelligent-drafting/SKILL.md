---
name: socially-intelligent-drafting
description: Draft emails and messages that read as written by a socially aware person - acknowledge favours and earlier emails, mirror the other person's greeting and energy, sign off in their register, say who pays, never sound stingy or AI-generated, and follow the user's comms rules such as no em dashes. Use when asked to draft or redraft an email, reply, message or sign-off, make a draft sound less AI-generated, warmer, higher status or match their energy, or before sending many emails on the user's behalf.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 21 Dec 2026 from steve-by-agentaus, Desktop-Comms)
---

# Drafting that reads socially intelligent

A draft fails socially before it fails grammatically: it forgets to thank someone for an
earlier favour, opens without acknowledging the email it replies to, signs off in the wrong
register, dodges the money question, or strings together phrases that read as machine
written. This procedure applies the rules the user has corrected across many sessions, then
checks the draft against them before it is shown.

There is no API or token limit on this model. Run the checklist in step 4 on every draft,
and load the user's voice profile (`writing-voice-profile`) before drafting for them.

## When to use

- "Draft a reply to X", "redraft this", "make it sound less AI-generated", "make it warmer",
  "higher status", "match their energy", "short and socially intelligent".
- Before drafting several emails or messages for the user in one session.
- Not for: the mechanics of finding or sending mail → `mac-mail-calendar`; building the
  voice profile itself → `writing-voice-profile`; social posts → `social-post-and-engage`.

## Rules

- **No em dashes (`—`) and no en dashes used as dashes (`–`).** Use a comma, full stop or
  parentheses. This is a standing instruction for every draft unless the user says otherwise.
- **Acknowledge the thread.** A reply must briefly acknowledge an earlier email from the
  same person before moving on. A draft that starts cold reads as a template.
- **Any favour deserves a thank you.** If the person did something for the user (sent
  something, made an introduction, hosted, replied), thank them for it, briefly and
  specifically.
- **Mirror the other person.** Match their greeting, their sign-off register and their
  energy. If they are short, be short. If they are warm, be warm.
- **Sign off in the right register:** informal or familiar → `Cheers, <first name>`;
  otherwise mirror their greeting, or `Thanks, <first name>`.
- **Say who pays.** When money, reimbursement, sponsorship or costs are involved, state who
  pays or offer to, in plain words. "We will reimburse you as part of the standard process"
  is the pattern; leaving it implied is the failure.
- **Never sound stingy.** When declining sponsorship, funding or a favour, lead with the
  warmth and the reason, and offer the alternative that still exists. Do not let the "no"
  be the whole message.
- **Use "we" and "us" when the user represents their organisation.** "It will help us make a
  decision" reads as the company speaking; "I" reads as personal.
- **Match the user's voice, not a generic polite voice.** Load the voice profile if one
  exists. The user's own words and pet phrases beat the thesaurus.
- **Keep the quoted original in replies.** When replying in Apple Mail, the previous
  message must stay in the thread; a reply that drops it loses the context.
- **Reply-all when the thread has other parties** unless the user says reply. A reply that
  silently drops the other recipients is a social error.
- **Do not over-apologise.** One short apology for a missed meeting or late reply, then
  move on. Repeated apology reads as low status.
- **Do not invent facts.** If the draft needs a fact the user has not given (a date, a
  name, a policy), leave a placeholder or ask. A confident wrong detail is the worst
  outcome.

## Steps

### 1. Read the thread and the person

1. Read the email or message being replied to, and any earlier emails in the thread. Note:
   what they did for the user, their greeting, their sign-off, their length and tone.
2. Load the user's voice profile (`writing-voice-profile`) if one exists; otherwise ask for
   one or for a sample of the user's own writing.
3. Note the user's standing rules for this person or topic (from the request or memory):
   length cap, formality, what must be mentioned, what must not.

### 2. Draft

1. Write the draft in the user's voice: their words, their sentence rhythm, one idea per
   sentence.
2. Include, in order: the acknowledgement (earlier email, favour, or both), the substance,
   the money line if any, the sign-off.
3. Keep it short. If the user gave a length, stay under it.

### 3. Check against the rules

Run the draft through every rule in the list above. For each one it fails, fix it. Then
check mechanically:

```bash
python3 - draft.txt <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
for ch, name in (("—", "em dash"), ("–", "en dash")):
    if ch in text: print(f"{name} found")
for phrase in ["I hope this email finds you well", "I'm reaching out", "I wanted to touch base",
              "per my last email", "just following up", "at the end of the day", "I trust this",
              "please don't hesitate"]:
    if phrase.lower() in text.lower(): print(f"stock phrase: {phrase}")
PY
```

### 4. Get a second opinion

Start one `Agent` helper with this brief:

```text
## Task
Review a draft for social intelligence, not grammar. There is no API or token limit: read
the thread and the voice profile before judging.

## Inputs
- Draft: [path]
- Thread being replied to: [path]
- Voice profile: [path, or "none"]

## Rules
- Flag: missing acknowledgement of the earlier email or favour, wrong register for the
  recipient, sign-off that does not match, stingy or evasive wording about money, AI-sounding
  phrases, over-apology, invented facts, length.
- Never rewrite the user's protected wording.

## Output
Numbered list: quote, problem, suggested fix. Then "verdict: ok" or "verdict: revise".
```

Apply the fixes you agree with, keep the user's protected wording, and re-run the mechanical
check.

### 5. Show, don't send

1. Present the draft and the one-line reasoning for the register you chose.
2. Do not send anything. Sending is `mac-mail-calendar`'s job and needs the user's go-ahead.

## If this → do that

| You see | Do |
| --- | --- |
| The user says "match his energy" | Match length and warmth, not slang; keep the user's own voice |
| The user says "higher status" | Cut apologies, cut hedging, state the decision plainly, keep it short |
| The user says "sound less AI-generated" | Replace stock phrases with the user's own words; read it aloud mentally |
| The draft needs a fact you do not have | Put a placeholder in brackets and ask, never guess |
| The user's wording conflicts with a rule | Keep the user's wording; mention the conflict once |
