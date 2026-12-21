---
name: hiring-pipeline
description: Run a people hiring workflow end to end - collect resumes from email attachments, match candidates to their work (GitHub projects, portfolios, code review), score them on a consistent rubric, shortlist, and draft offer, decline and follow-up emails with the right register for each outcome. Use when asked to review applicants, shortlist candidates, score interns or hires, draft offer or rejection emails, schedule interviews, or follow up with universities or referees.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 21 Dec 2026 from Desktop-Comms intern hiring)
---

# Hiring pipeline: from resumes to offers

Hiring goes wrong in ways that are expensive and public: candidates scored on different
rubrics, a late commit held against someone who was travelling, an offer email that forgets
the earlier conversation, a decline that reads as a template, or a follow-up that never
happens. This procedure keeps one rubric for everyone, records the reasoning per candidate,
and drafts every email in the right register.

There is no API or token limit on this model. Use helpers to read resumes and repos in
parallel, and get a second opinion on every offer and decline draft.

## When to use

- "Review the applicants", "shortlist the interns", "score the candidates", "who should we take".
- "Draft the offer email", "let them know they weren't selected", "follow up with the university".
- "Match the candidates to their GitHub projects", "check their code review".
- Not for: ranking code submissions or take-home tasks → `applicant-pipeline`. The mechanics
  of finding and sending the emails → `mac-mail-calendar`. Drafting the emails well →
  `socially-intelligent-drafting`.

## Rules

- **One rubric for everyone.** Decide the criteria and weights before reading any candidate,
  and apply them identically. A candidate judged on a different standard is a lawsuit waiting.
- **Context before judgement.** A late commit, a missing project or a quiet week may have a
  reason (travelling, joined late, other commitments). Note the reason when it is known;
  do not invent one when it is not.
- **Score the work, not the noise.** Contribution to a shared project counts: commits,
  code review, documentation, responsiveness. A candidate who reviewed others' code well is
  contributing.
- **Record the reasoning per candidate.** Keep a table: candidate, evidence read, score per
  criterion, the decision, the one-line reason. The user will be asked to justify it.
- **Every candidate gets an outcome email.** Shortlisted, offered, declined, or held: nobody
  is left in silence. The user decides the wording; the skill supplies the register.
- **Offers are warm and specific.** Name the project or work the candidate did, say what
  they will do, and state the practical details (hours, location, who to contact).
- **Declines are kind and final.** Thank them, name something real they did, and do not
  leave a false door open unless the user wants one ("future opportunities" only if true).
- **Follow up until it closes.** If a university or referee must confirm something, chase it
  until there is an answer. A dropped follow-up is a dropped candidate.
- **Do not invent facts about a candidate.** If the resume or repo does not say it, it is
  not known. Ask the user or leave a placeholder.
- **Draft, then show.** No offer, decline or follow-up goes out without the user's approval
  of the exact text and the recipient list.

## Steps

### 1. Collect the candidates

1. Find the resumes and applications: email attachments (use `mac-mail-calendar`), a shared
   spreadsheet, or a folder. List every candidate with their source.
2. For each candidate, note: name, contact, what they applied for, and what they submitted.
3. If a candidate's work is in a repo or portfolio, record the URL and whether it is public
   or private.

### 2. Read the work

1. For each candidate with a repo: read the README, the commit history, and the code review
   they did, not just the code they wrote. Use helpers in parallel, one per candidate.
2. For each candidate without a repo: read their resume and any project description they
   sent. Note what is missing rather than guessing.
3. Save a short note per candidate to Doc Hub (`agentaus_doc_hub`, scope `pages`) so later
   turns and helpers can search it.

### 3. Score

1. Score every candidate on the same rubric (for example: technical work, collaboration,
   communication, fit). Use the same scale for everyone.
2. Record the score and the evidence behind it in a table.
3. Rank, then apply context: adjust only where the user has given a reason, and say so.

### 4. Decide with the user

1. Present the ranked table and the recommendation, with the one-line reason per candidate.
2. Ask the user to confirm: who gets an offer, who is shortlisted, who is declined, who is
   held, and who gets a follow-up.

### 5. Draft the emails

1. Draft each email with `socially-intelligent-drafting`: acknowledge the earlier
   conversation, name something real, state the practical details, sign off in the right
   register.
2. Offers: the project or work, the practical details (hours, location, start), who to
   contact, and the warm close.
3. Declines: thanks, something real they did, the decision, and only the alternatives the
   user has actually offered.
4. Follow-ups: the specific question, the deadline, and who is waiting on it.
5. Show every draft and the recipient list. Send nothing without approval.

### 6. Close the loop

1. After the user approves, send with `mac-mail-calendar` (or leave drafts for the user).
2. Track the outcomes: who accepted, who declined, who needs a follow-up, and chase the
   follow-ups until they close.
3. Update the spreadsheet or tracker with the final decisions.

## If this → do that

| You see | Do |
| --- | --- |
| A candidate with a late or missing commit | Check the reason (travelling, joined late) before scoring; note it, do not guess |
| A candidate who did code review but little code | Count the review as contribution; say so in the reasoning |
| The user says "use us, not I" | Draft as the organisation speaking ("we", "our") |
| A decline needs a reason | Give the real reason in kind words, or ask the user what to say |
| The user says "schedule send" | Draft now, schedule the send, and say when it goes out |
