---
name: chrome-cdp-dom
description: On macOS, read and drive a web page in the user's already-logged-in Chrome by attaching to it over the Chrome DevTools Protocol (CDP) - no OCR, no fresh login, no bot-triggering automation. Its `page_map.py` script prints a compact numbered map of the page (headings, visible controls with unique CSS selectors and positions, forms, main text) and saves the full sanitised page to Doc Hub for later search. Use when a page sits behind a login the user already has (banking, portals, admin consoles), when repeated automated logins are being blocked, or when you need to know exactly where elements are and what they contain before clicking.
license: Apache-2.0
metadata:
  adapted-for: agentaus
---

# Read and drive the user's logged-in Chrome via CDP (DOM/CSS, not OCR)

## When to use

- The user is already logged in to a site in their Chrome, and you need to read the page,
  find elements, or click through a flow (e.g. banking, a portal, an admin console).
- Repeated automated logins (Playwright/headless) are being blocked or flagged as a bot.
- You need precise element positions, computed styles, or the real DOM - not a guess from a
  screenshot. OCR is a last resort, never the first tool.
- The user asks you to "read the HTML and CSS of the page" to figure out where things are.

## Rules

- **Never log in again if the user is already logged in.** Driving their real session at a
  human pace is the whole point. A fresh automated login is what triggers bot blocks.
- **Read the DOM, not the screen.** Use CDP to evaluate JavaScript in the live page:
  `document.querySelector`, `getComputedStyle`, `getBoundingClientRect`, `innerText`.
- **Map the page; never dump it.** Run `page_map.py` (step 3) instead of printing
  `outerHTML`, `innerHTML` or `document.body.innerText` whole. A raw dump floods your
  context; the map is at most ~4,000 characters and names a selector for every control.
- **Human pace.** Between actions, wait 1-3 seconds. Do not fire rapid-fire clicks or
  navigations. If a page shows a challenge or "verify it's you", stop and tell the user.
- **Read-only until told otherwise.** Exploring (mapping the page, reading positions and
  options) is safe.
  Do not click submit/purchase/transfer buttons until the user explicitly asks.
- **Never click** a prompt that saves a password, signs in, grants permissions, installs
  anything, or confirms a payment. Stop and ask the user.
- **A sign-in page means the user is not logged in there.** Stop and tell them.

## Steps

### 1. Launch Chrome with the debugging port (once)

Chrome must be started with `--remote-debugging-port` to expose CDP. Restarting Chrome
preserves the user's profile, tabs and logins (Chrome restores tabs on relaunch):

```bash
osascript -e 'tell application "Google Chrome" to quit'
sleep 3
nohup "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 >/dev/null 2>&1 &
sleep 6
curl -s http://localhost:9222/json/version
```

If the port is not listening after a few seconds, wait and retry - Chrome can be slow to
bind. Verify with `lsof -iTCP:9222 -sTCP:LISTEN`.

### 2. List the open tabs

```bash
curl -s http://localhost:9222/json | python3 -m json.tool
```

Each tab has an `id` (the WebSocket target) and a `url`. Find the one for the site you need.

### 3. Map the page with `page_map.py` (default first step)

Run this right after listing tabs, and again after every click or navigation. The script
is `scripts/page_map.py`, next to this file (`<skill-dir>` below is the base directory shown
when this skill loaded); it needs only `python3` (standard library).

```bash
python3 <skill-dir>/scripts/page_map.py --port 9222 --tab "<tab id or url substring>"
```

1. Read the map on stdout. It holds:
   - the title, URL, viewport size and scroll position;
   - headings (`h1`-`h3`);
   - visible interactive elements, numbered in document order, each with its tag, label,
     a unique CSS selector in backticks, and its rect `@x,y wxh` in viewport coordinates,
     plus `disabled`, `checked`/`unchecked` and `off-screen` flags;
   - forms with field names, types and labels (never values);
   - the main text blocks, trimmed.
2. Act on an element by its selector: `document.querySelector('<selector>')`.
3. The last line names the file the full page was saved to (see step 4). Add `--no-save`
   when you only need the map again, for example right after a small in-page change.

Options:

- `--tab`: a tab `id` from `/json`, or a substring of its URL or title. Without it, the
  first ordinary web page tab is mapped.
- `--find "<text>"`: show only the elements, headings, form fields and text blocks that
  contain the text (any case), with their selectors and their numbers from the full map.
- `--no-save`: print the map only.

Use `--find` to locate a control instead of reading a long map:

- If you need the "Transfer" button -> `page_map.py --tab bank --find transfer --no-save`.
- If the map ends with `... N more elements` -> narrow it with `--find`, not a dump.

Exit status: `0` map printed, `2` nothing listening on the port (go back to step 1),
`3` no tab matches `--tab`, `4` CDP or page error, `5` map printed but the save failed.
Each error is one line on stderr.

### 4. Questions about the full page: Doc Hub, later

Unless `--no-save` is given, `page_map.py` writes the whole page to
`~/.agentaus-bridge/doc-hub/pages/<host>/<UTC timestamp>-<slug>.md` (or under
`$AGENTAUS_DOC_HUB_DIR/pages`). The file holds the URL and time, every element with its
selector, the sanitised HTML (script bodies, field values and inline `on*` handlers
removed) and the page's readable stylesheet text. The bridge syncs that folder into Doc Hub.

- Search saved pages with the `agentaus_doc_hub` tool, scope `pages`, for questions about
  a page captured earlier: "what did the statements page list", "which CSS rule styles the
  nav".
- **Doc Hub ingest takes many minutes, so a page you just captured is not searchable
  yet.** For the current page, use `page_map.py --find` or one targeted `Runtime.evaluate`
  (step 5), never a whole-page dump.
- Do not open the saved file whole in your context either; it is the dump the map spares
  you.

### 5. Targeted JavaScript in the live page

For anything the map does not answer, evaluate one narrow expression. CDP's WebSocket
endpoint runs JS in the page. With Python + `websocket-client` (or `pychrome`,
`websockets`):

```python
import json, websocket

TAB_ID = "<tab id from /json>"
ws = websocket.create_connection(f"ws://localhost:9222/devtools/page/{TAB_ID}")

def evaluate(expr):
    ws.send(json.dumps({
        "id": 1, "method": "Runtime.evaluate",
        "params": {"expression": expr, "returnByValue": True}
    }))
    return json.loads(ws.recv())["result"]["result"].get("value")

# One element, by the selector the map gave you
print(evaluate("document.querySelector('#signin').getBoundingClientRect().toJSON()"))
print(evaluate("getComputedStyle(document.querySelector('#signin')).backgroundColor"))

# One container's text, not the whole body
print(evaluate("document.querySelector('#statements').innerText.slice(0, 2000)"))
```

- **Computed style of a specific element:** `getComputedStyle(document.querySelector('#id'))`
  and the properties you need (`backgroundColor`, `color`, `display`, `position`).
- **Element geometry:** `document.querySelector('#id').getBoundingClientRect()` gives exact
  pixel coordinates for clicking.
- **Structure of one region:** the relevant container's `outerHTML`, sliced
  (`.slice(0, 3000)`), never `document.documentElement.outerHTML`.
- **Hidden vs visible:** an element with `display:none`, `visibility:hidden`, `opacity:0`,
  or a zero-size rect is not what the user sees. The map already leaves these out.
- **Not in the map:** elements inside shadow roots and iframes. Reach them through the
  host element's `shadowRoot` or the frame's own target in `/json`.

### 6. Click and interact at human pace

Use CDP to dispatch real input events (or `element.click()` for simple cases), then wait:

```python
# Click the element by the selector page_map.py printed for it
evaluate("""(() => {
  const el = document.querySelector('#my-investments');
  if (el) el.click();
  return el ? 'clicked' : 'not found';
})()""")
time.sleep(2)   # human pace
```

After every navigation or click, run `page_map.py` again (step 3) before acting. Expect a
challenge or prompt after any step; if one appears, stop and tell the user.

### 7. If CDP is unavailable

- If the port will not bind, or the user cannot restart Chrome, fall back to AppleScript
  accessibility queries (see the `browser-download` skill) or ask the user to read what is
  on screen.
- OCR of a screenshot is the last resort, for when the DOM is genuinely inaccessible
  (canvas-rendered content, virtual keypads with randomised images).

## Notes

- CDP gives you the **real** page: exact text, real hrefs, computed colours, precise
  coordinates. This is strictly better than OCR for understanding a page.
- The user's session cookies and login are untouched - you are only reading and clicking in
  their existing tab.
- For sites with randomised virtual keypads (e.g. ING), the DOM often exposes the mapping
  (e.g. `data-val` attributes, or a component property like `a11yButtons`). Read the
  component's own source (`element.methodName.toString()`) to learn how input actually
  works before clicking blindly.
