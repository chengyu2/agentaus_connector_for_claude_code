# Session review: what the Claude sessions taught us

Reviewed 21 Dec 2026: the Claude-model sessions in `~/.claude/projects/` (54 sessions,
~32,800 Claude assistant turns) against the skills in `agentaus_bridge/skill_library/`.
The sessions were the user's real work on the Agentaus bridge, GovBot, Steve by Agentaus,
Comms (launch campaign, model card, hiring) and Influenca. The skills below were mined
from them; each is backed by the session that produced it.

## New skills (written from these sessions)

| Skill | Session evidence | What it encodes |
| --- | --- | --- |
| `socially-intelligent-drafting` | `steve-by-agentaus/256200d7` (drafting rules: "any favour deserves a thank you", "say who pays", sign-off register, "match his energy"); `Desktop-Comms/296b1630` ("use us, not I", "make it sound less AI-generated", "short, warm, socially intelligent"); `Desktop-Comms/2d81e324` (reply-all, quoted original, no em dashes) | The user's standing comms rules, corrected across sessions, as a checklist: acknowledge the thread, thank for favours, mirror greeting and energy, sign off in register, say who pays, never sound stingy, no em dashes, use "we" for the organisation |
| `hiring-pipeline` | `Desktop-Comms/296b1630` (intern hiring end to end: resumes from email attachments, match candidates to GitHub projects, "still judge the late commit, Brian joined late, Oli was travelling", rank and email 1-7, offer/decline/follow-up registers, "use us, not I") | People hiring as a repeatable workflow: one rubric for everyone, context before judgement, score the work not the noise, every candidate gets an outcome, offers warm and specific, declines kind and final, follow up until it closes |
| `model-fingerprinting` | `Desktop-Comms/1530037b` (fingerprint agentaus.com.au vs rnd-02 with lmfpd: 406 from the streaming header, per-server concurrency cap of 6, "default high reasoning effort" changing the result, "production changed since 27 Nov" vs detector update, mean ± SD tables) | Fingerprinting an endpoint against a reference bank: match the user's parameters (reasoning effort), smoke test first, cap concurrency through a local proxy, label partial results, re-score with both detector versions to separate deployment change from detector change |

## Refinements to existing skills

| Skill | Change | Session evidence |
| --- | --- | --- |
| `mac-mail-calendar` | Added rules: reply-all when the thread has other parties; keep the quoted original in replies; AppleScript cannot schedule a send (save the draft and use `launchd-services` instead, never claim scheduled) | `Desktop-Comms/2d81e324` ("you should reply all instead of just reply her", "the previous message from Jeanette is missing"); `Desktop-Comms/296b1630` ("Schedule send for tonight at 7pm not immediate send") |
| `social-post-and-engage` | Added rules: every outside interaction deserves a reply; keep each account's persona (CEO does the banter, brand stays on-message); tag a troll; check the whole conversation before replying so a teammate's answer is not repeated | `Desktop-Comms/6baf5c74` (launch day: "any interaction from outside TD account deserves a reply", "Always tag a troll", "Cheng does the banter, MG leaves it out", "if another trellis data people answered, just add to it, dont repeat") |

## What was already covered

The sessions also showed workflows the library already handles, so no new skill was
written for them: video editing (`video-editing`), model A/B evals (`model-evaluation`),
browser automation (`safari-web-app-automation`, `chrome-cdp-dom`), graphics
(`html-graphics-render`), voice profiling (`writing-voice-profile`), long-running jobs
(`long-running-jobs`), and the bridge's own diagnosis (`bridge-diagnose`).

## Notes

- Session transcripts contain API keys and personal data. The skills quote the rules, not
  the secrets; the review note cites session IDs only.
- The `socially-intelligent-drafting` description was kept under the 230-character routing
  limit so the bridge's routing line is not cut.
- The three new skills validate PASS with `skill-authoring/scripts/validate_skill.py`.
