---
name: chrome-cdp-dom
description: On macOS, read and drive a web page in the user's already-logged-in Chrome by attaching to it over the Chrome DevTools Protocol (CDP) and reading the live DOM, CSS and element geometry directly - no OCR, no fresh login, no bot-triggering automation. Use when a page sits behind a login the user already has (banking, portals, admin consoles), when repeated automated logins are being blocked, or when you need to know exactly where elements are and what they contain before clicking.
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
- **Human pace.** Between actions, wait 1-3 seconds. Do not fire rapid-fire clicks or
  navigations. If a page shows a challenge or "verify it's you", stop and tell the user.
- **Read-only until told otherwise.** Exploring (dumping DOM, positions, options) is safe.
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

### 3. Evaluate JavaScript in the live page

CDP's WebSocket endpoint lets you run arbitrary JS in the page. With Python + `websocket-client`
(or `pychrome`, `websockets`):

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

# Page title and URL
print(evaluate("document.title"))
print(evaluate("location.href"))

# Visible text (what a human sees)
print(evaluate("document.body.innerText"))

# All clickable elements with positions and computed styles
print(evaluate("""JSON.stringify(
  [...document.querySelectorAll('a, button, input[type=submit], [role=button]')]
    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .map(e => {
      const r = e.getBoundingClientRect();
      const cs = getComputedStyle(e);
      return {
        tag: e.tagName, id: e.id, cls: e.className,
        text: (e.innerText || e.value || '').trim().slice(0, 80),
        href: e.href || '',
        x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
        bg: cs.backgroundColor, color: cs.color, display: cs.display
      };
    })
)"""))
```

### 4. Read the DOM and CSS to understand the page

- **Structure:** `document.querySelector('main').outerHTML.slice(0, 5000)` or the relevant
  container's `innerHTML`.
- **Computed style of a specific element:** `getComputedStyle(document.querySelector('#id')).cssText`
  or individual properties (`backgroundColor`, `color`, `display`, `position`).
- **Element geometry:** `document.querySelector('#id').getBoundingClientRect()` gives exact
  pixel coordinates for clicking.
- **Form controls:** enumerate `input, select, [role=radio], [role=checkbox], label` with
  their `type`, `name`, `value`, `checked`, `disabled` and visibility.
- **Hidden vs visible:** an element with `display:none`, `visibility:hidden`, `opacity:0`,
  or a zero-size rect is not what the user sees. Filter on the rect and computed style.

### 5. Click and interact at human pace

Use CDP to dispatch real input events (or `element.click()` for simple cases), then wait:

```python
# Click the element whose text you found
evaluate("""(() => {
  const el = [...document.querySelectorAll('a, button')]
    .find(e => (e.innerText || '').includes('My investments'));
  if (el) el.click();
  return el ? 'clicked' : 'not found';
})()""")
time.sleep(2)   # human pace
```

After every navigation or click, re-read the DOM (step 3-4) before acting again. Expect a
challenge or prompt after any step; if one appears, stop and tell the user.

### 6. If CDP is unavailable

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
