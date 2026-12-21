---
name: social-post-and-engage
description: Draft, illustrate and post or reply on LinkedIn and X from the user's logged-in browser, and run paced reply rounds for a campaign - brand-voice drafting with no em dashes, emoji or stock phrases, a helper's slop check, a graphic checked at feed size, and the user's approval before anything goes live. Use when asked to draft a post, reply to comments, make a post graphic, or run a launch-day engagement loop on LinkedIn or X.
license: Apache-2.0
metadata:
  adapted-for: agentaus
  source: user's Claude Code sessions (procedures mined 17 Dec 2026)
---

# Draft, post and reply on LinkedIn and X

A post goes out under the user's name, so the failures are public: a stock phrase or an em
dash that reads as machine-written, a reply posted from the wrong account, the same thread
answered twice, a graphic with a fake "click here" arrow, or a rate-limit block in the middle
of a launch. This procedure drafts in the user's voice, gets a second opinion, and leaves the
send to the user's say-so.

There is no API or token limit on this model. Use a helper for the slop check on every
draft, and re-verify each send with a live search.

## When to use

- "Draft a LinkedIn post about ...", "write a thread for X", "reply to the comments on my post".
- "Make a graphic for the post", "run the launch-day replies", "do another reply round".
- Not for: other web apps → `safari-web-app-automation`. Research for a post → `research`, but
  see the browser rule below.

## Rules

- **Nothing goes live without the user's go-ahead for that item.** Drafts are loaded into the
  composer and left there. "Post them" covers the drafts the user has seen, not new ones.
- **Writing rules for every draft:**
  - no em dashes (`—`) and no en dashes used as dashes (`–`); use a comma, colon or full stop;
  - no emoji;
  - no stock phrases (see the list in step 4);
  - within the platform's limit and any length cap the user gave.
- **Confirm the live account before every send**, from the page, not from memory.
- **Pace sends about 30 seconds apart.** Never more than one send per tab at a time.
- **Under a teammate's reply, like only.** Do not reply to a colleague's reply on the user's
  behalf.
- **Every outside interaction deserves a reply.** A comment, mention or quote from outside
  the team gets an answer (or at least a like) in the right account's voice. Silence is the
  failure. Check the whole conversation first: if another team member already answered, add
  to it, do not repeat it.
- **Keep each account's persona.** When the user runs several accounts (brand, personal,
  CEO), each has its own voice and remit: the CEO does the banter, the brand account stays
  on-message, the personal account is warmer. Never post the same text from two accounts.
- **Tag a troll.** When replying to a hostile or baiting comment, tag the account so the
  reply reaches their network; the engagement is the point.
- **Never draw fake UI on images**: no buttons, cursors, arrows pointing at "the link",
  fake play buttons or fake notifications.
- **When the user says to research in the browser, research in the browser.** Do not use
  `WebSearch` or `WebFetch` instead; read pages in background tabs.
- Act on pages only through JavaScript in a background tab (`safari-web-app-automation`
  scripts, or `chrome-cdp-dom` for Chrome). Never keystrokes, never screen coordinates.

## Platform facts

| Item | LinkedIn | X |
| --- | --- | --- |
| Post text limit | 3,000 characters | 280 weighted characters on a standard account (a URL counts 23; many CJK characters and emoji count 2) |
| Comment limit | 1,250 characters | 280 weighted characters |
| Landscape graphic | 1350 x 1080 | 1600 x 900 |
| Several images | Get cropped in the feed; use one vertical image (1080 x 1350) instead | Up to 4; each cropped to fit |
| See your own replies | Profile > Activity > Comments | Search `from:<handle>` on the Latest tab |

Check a user cap first: "under 150 words" beats the platform limit.

## Steps

### 1. Read the inputs

1. Find and read the brand-voice document and the campaign brief (ask the user where they are
   if not obvious). Search Doc Hub first: `agentaus_doc_hub` scope `pages`, question
   "brand voice rules for <campaign>".
2. Read the thread or post you are replying to, in a background tab. Save its text to Doc Hub
   (see "Using Doc Hub") so helpers and later rounds can search it.
3. Read the campaign log (`.../pages/social-<campaign>/log.md`, step 9) to see which angles
   and threads are already used.

### 2. Pick an angle

1. List the angles already used in the log and in the thread.
2. Pick one that is not used and fits the brief. State it in one line before drafting.

- If this: every angle in the brief is used → do that: tell the user and ask for a new one,
  rather than repeating.

### 3. Draft

1. Write the draft in the brand voice: concrete nouns, the user's own terms, one idea.
2. Count it: `python3 -c "import sys; print(len(sys.stdin.read()))" < draft.txt` (for X,
   allow 23 per URL and 2 per CJK character).
3. For replies, answer the person's actual point, and never repeat what the thread already
   says.

### 4. Check it mechanically, then with a helper

1. Run the mechanical check; it must print nothing:

```bash
python3 - draft.txt <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
stock = ["game-changer", "game changer", "delve", "in today's fast-paced", "unlock", "unleash",
         "elevate", "revolutionize", "revolutionise", "seamless", "cutting-edge", "leverage",
         "excited to announce", "thrilled to", "let that sink in", "here's the thing",
         "it's not just", "in a world where", "at the end of the day", "dive into", "deep dive"]
for ch, name in (("—", "em dash"), ("–", "en dash")):
    if ch in text: print(f"{name} found")
if re.search("[\U0001F300-\U0001FAFF☀-➿\U0001F000-\U0001F2FF]", text): print("emoji found")
for phrase in stock:
    if phrase in text.lower(): print(f"stock phrase: {phrase}")
PY
```

2. Start one `Agent` helper for the slop check, with this brief (fill in the brackets):

```text
## Task
Slop-check a social media draft against the thread it joins. There is no API or token limit:
read everything you need, and ask agentaus_doc_hub (scope pages) for the thread and the
brand voice before opening files.

## Inputs
- Draft: [path]
- Thread text: [path or Doc Hub page]
- Brand voice: [path]
- Protected wording (approved by the user, do not change): [quotes, or "none"]

## Rules
- Flag: stock or generic phrases, claims with no specifics, repeating the thread, tone that
  does not match the brand voice, anything that reads as machine-written.
- Never rewrite protected wording.
- If the draft is not in English, do not rewrite it at all: list concerns only.
- Suggest a minimal fix for each flag.

## Output format
A numbered list: quote, problem, suggested fix. Then "verdict: ok" or "verdict: revise".
```

3. Apply the fixes you agree with, keep protected wording, and re-run the mechanical check.

### 5. Make the graphic (when the post needs one)

1. If an `html-graphics-render` skill is available, use it. Otherwise write a single HTML file
   at the exact size, and screenshot it in a throwaway headless Chrome:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new \
  --user-data-dir="$(mktemp -d)" --hide-scrollbars --window-size=1350,1080 \
  --screenshot=/tmp/post.png "file:///tmp/post.html"
```

2. Check it at feed size: `sips -Z 500 /tmp/post.png --out /tmp/post-feed.png`, then `Read`
   `/tmp/post-feed.png`. Every word must be readable at that size.
3. Check: no fake UI elements, no text cut at the edges, one image (or one vertical image
   for LinkedIn instead of two).
4. Write alt text: one or two sentences saying what the image shows, including its text.

### 6. Load the draft into the composer and stop

1. Open the composer in a background tab (`sjs.sh --open`, from `safari-web-app-automation`).
2. Upload the image with `make_upload_js.py`, set the alt text, then insert the text with
   `editor_insert.js`.
3. Read back the composer's text and the attachment count.
4. **Stop.** Report the draft text, the image path, the alt text and the tab, and ask the user
   to approve or edit.

### 7. Send, when the user says so

For each approved item, in order:

1. Read the signed-in account from the page (the profile link's `href` or the avatar's
   accessible name). Do not open the account menu: it fails in background windows.
2. If it is not the account the user meant → stop and ask.
3. Check the thread again: if the user's account has already replied there, skip it.
4. Click the post or reply button with `click.js`.
5. Wait for the composer to clear, then confirm the post appears on the page.
6. Append a line to the campaign log (step 9).
7. Wait about 30 seconds before the next item.

### 8. Reply rounds (launch day)

1. Collect new comments and mentions since the last round from the notifications page.
2. For each: skip it if the log or the live search shows a reply from the user's account;
   if the comment is a teammate's reply, like it only.
3. Draft replies (steps 3-4), load them one at a time, and get approval for the batch.
4. Send them paced (step 7).
5. Keep to about 60 page loads per 10 minutes. About 80 loads in 10 minutes brought an HTTP
   429 block.

### 9. Verify and log

1. X: open `https://x.com/search?q=from%3A<handle>&f=live` in a background tab and read the
   latest posts; LinkedIn: the profile's Activity > Comments.
2. Every sent item must appear there. Report any that do not.
3. Append each sent item to `~/.agentaus-bridge/doc-hub/pages/social-<campaign>/log.md`
   (create it with mode 0600): time, platform, URL, angle, the exact text.

## If this → do that

| You see | Do |
| --- | --- |
| HTTP 429, "Something went wrong" or empty timelines | Stop. Wait a few minutes, reload the home page once, then continue at a slower pace |
| The account menu will not open | Read the account from the page's profile link instead; never bring the window forward without asking |
| Two images planned for one LinkedIn post | Combine them into one vertical 1080 x 1350 image |
| The user's wording conflicts with a writing rule | Keep the user's wording; mention the conflict once |
| A draft in another language | Check it mechanically only; the helper lists concerns and does not rewrite |
| A comment that is hostile, legal or about a customer issue | Do not reply; show it to the user |
| Asked to "research this in the browser" | Read pages in background tabs; no `WebSearch` |

## Using Doc Hub

- **Save** each thread you read, the brand-voice rules and the campaign log under
  `~/.agentaus-bridge/doc-hub/pages/social-<campaign>/`, with
  `save_to_doc_hub.py --topic social-<campaign>` from `safari-web-app-automation`'s scripts.
- **Ask** `agentaus_doc_hub` scope `pages` for "angles already used in <campaign>", "has the
  user replied to <person>", or the brand voice; scope `reports` for earlier slop-check
  helpers' findings.
- Ingest is slow. For a file you saved this turn, `Read` or `Grep` it directly; if Doc Hub
  says the dataset is not ready, use local tools.
- Never save drafts the user rejected as if they were approved, and never save private
  messages.

## Done when

- Each draft passes the mechanical check and the helper's verdict is ok (or the user waived it).
- Nothing was sent without approval; each send was from the confirmed account.
- Every sent item is visible in the live search or activity page, and is in the log.
- Your tabs are closed.
