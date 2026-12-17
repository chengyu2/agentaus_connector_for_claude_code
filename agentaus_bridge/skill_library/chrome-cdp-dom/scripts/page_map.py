#!/usr/bin/env python3
"""Print a compact map of a Chrome tab, and save the full page for Agentaus Doc Hub.

Attaches to a tab of a Chrome started with --remote-debugging-port, runs one
Runtime.evaluate that collects the page's title, URL, headings, visible interactive
elements (each with a unique CSS selector and its rect), forms (field names, types and
labels - never values) and main text, then:

- prints a Markdown map of at most ~4,000 characters to stdout, elements numbered in
  document order, so an agent sees where things are without a raw HTML dump;
- unless --no-save, writes the full page (every element, sanitised HTML, stylesheet text)
  to <doc hub dir>/pages/<host>/<UTC timestamp>-<slug>.md, where the bridge syncs it into
  a Doc Hub dataset. The last stdout line names that file.

Usage:
    python3 page_map.py [--port 9222] [--tab <id or url substring>] [--find "<text>"] [--no-save]

Standard library only: it runs under whatever python3 is on the machine (3.9 or later).
The WebSocket client below is the minimum CDP needs: one connection, text frames only.

Exit status: 0 = map printed, 2 = nothing listening on the port, 3 = no matching tab,
4 = CDP or page error, 5 = the map printed but the page could not be saved.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import html
import json
import os
import re
import socket
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

MAP_CAP = 4000
LABEL_MAX = 60
DEFAULT_DOC_HUB_DIR = os.path.join("~", ".agentaus-bridge", "doc-hub")
INTERNAL_SCHEMES = ("devtools:", "chrome:", "chrome-extension:", "chrome-untrusted:")


class PageMapError(Exception):
    """A failure that ends the run with one line and a non-zero exit status."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------------------
# What runs in the page
# --------------------------------------------------------------------------------------
#
# One expression, returning one JSON string. It reads; it changes nothing on the page.
# Field values are never read: labels come from <label>, aria-*, placeholder, title, name.

COLLECT_JS = r"""
(() => {
  const MAX_ELEMENTS = 1500, MAX_BLOCKS = 600, MAX_HTML = 2000000, MAX_CSS = 1000000;
  const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
  const count = sel => { try { return document.querySelectorAll(sel).length; } catch (e) { return -1; } };
  const quote = v => '"' + String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
    .replace(/\n/g, '\\a ') + '"';
  const visible = el => {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    if (el.checkVisibility && !el.checkVisibility({opacityProperty: true, visibilityProperty: true}))
      return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' && cs.visibility !== 'collapse'
      && parseFloat(cs.opacity || '1') !== 0;
  };
  const candidates = el => {
    const tag = el.tagName.toLowerCase(), out = [];
    if (el.id) out.push('#' + CSS.escape(el.id));
    const testid = el.getAttribute('data-testid');
    if (testid) out.push('[data-testid=' + quote(testid) + ']');
    const name = el.getAttribute('name');
    if (name) out.push(tag + '[name=' + quote(name) + ']');
    const aria = el.getAttribute('aria-label');
    if (aria) out.push(tag + '[aria-label=' + quote(aria) + ']');
    return out.map(s => [s, count(s)]);
  };
  const segment = el => {
    const tag = el.tagName.toLowerCase(), parent = el.parentElement;
    if (!parent) return tag;
    const same = [...parent.children].filter(c => c.tagName === el.tagName);
    return same.length > 1 ? tag + ':nth-of-type(' + (same.indexOf(el) + 1) + ')' : tag;
  };
  const path = el => {
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1) {
      if (node !== el && node.id && count('#' + CSS.escape(node.id)) === 1) {
        parts.unshift('#' + CSS.escape(node.id));
        break;
      }
      parts.unshift(segment(node));
      const sel = parts.join(' > ');
      if (count(sel) === 1) return sel;
      node = node.parentElement;
    }
    return parts.join(' > ');
  };
  const BUTTON_INPUTS = ['submit', 'button', 'reset', 'image'];
  const byIds = ids => clean(String(ids || '').split(/\s+/).map(id => {
    const n = id && document.getElementById(id); return n ? n.innerText : '';
  }).join(' '));
  const labelOf = el => {
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    const field = tag === 'select' || tag === 'textarea'
      || (tag === 'input' && !BUTTON_INPUTS.includes(type));
    let t = '';
    if (field) {
      t = (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label')
        || byIds(el.getAttribute('aria-labelledby')) || el.getAttribute('placeholder')
        || el.getAttribute('title') || el.getAttribute('name') || '';
    } else if (tag === 'input') {
      // A button input's value attribute is its caption, not something the user typed.
      t = el.getAttribute('aria-label') || el.getAttribute('value') || el.getAttribute('alt') || type;
    } else {
      t = el.getAttribute('aria-label') || byIds(el.getAttribute('aria-labelledby'))
        || el.innerText || el.getAttribute('title')
        || ((el.querySelector('img[alt]') || {}).alt) || '';
    }
    return clean(t).slice(0, 200);
  };
  const vw = innerWidth, vh = innerHeight;
  const describe = el => {
    const r = el.getBoundingClientRect(), tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    let checked = null;
    if (tag === 'input' && (type === 'checkbox' || type === 'radio')) checked = !!el.checked;
    else if (el.hasAttribute('aria-checked')) checked = el.getAttribute('aria-checked') === 'true';
    else if (el.hasAttribute('aria-selected')) checked = el.getAttribute('aria-selected') === 'true';
    return {
      tag, type, role: el.getAttribute('role') || '', label: labelOf(el),
      href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 300) : '',
      candidates: candidates(el), path: path(el),
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
      disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true'), checked,
      in_view: r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw
    };
  };
  const INTERACTIVE = 'a, button, input, select, textarea, [role=button], [role=link], '
    + '[role=tab], [role=menuitem], [onclick]';
  const all = [...document.querySelectorAll(INTERACTIVE)].filter(visible);
  const elements = all.slice(0, MAX_ELEMENTS).map(describe);
  const headings = [...document.querySelectorAll('h1, h2, h3')].filter(visible).slice(0, 100)
    .map(h => ({level: Number(h.tagName[1]), text: clean(h.innerText).slice(0, 200)}))
    .filter(h => h.text);
  const FIELD_TAGS = ['input', 'select', 'textarea', 'button'];
  const forms = [...document.forms].slice(0, 30).map(f => ({
    candidates: candidates(f), path: path(f),
    method: (f.getAttribute('method') || 'get').toUpperCase(),
    action: (f.getAttribute('action') || '').slice(0, 300),
    fields: [...f.elements].filter(e => FIELD_TAGS.includes(e.tagName.toLowerCase())).slice(0, 100)
      .map(e => ({
        tag: e.tagName.toLowerCase(),
        type: e.tagName.toLowerCase() === 'input' ? (e.getAttribute('type') || 'text').toLowerCase()
          : (e.getAttribute('type') || '').toLowerCase(),
        name: e.getAttribute('name') || '', label: labelOf(e)
      }))
  }));
  const root = document.querySelector('main, [role=main]') || document.body;
  const blocks = [];
  for (const line of String((root && root.innerText) || '').split('\n')) {
    const text = clean(line);
    if (text && text !== blocks[blocks.length - 1]) blocks.push(text.slice(0, 500));
    if (blocks.length >= MAX_BLOCKS) break;
  }
  const doctype = document.doctype ? '<!DOCTYPE ' + document.doctype.name + '>\n' : '';
  const fullHtml = doctype + document.documentElement.outerHTML;
  const sheets = [], skipped = [];
  let cssLength = 0;
  for (const sheet of [...document.styleSheets]) {
    let text;
    try { text = [...sheet.cssRules].map(r => r.cssText).join('\n'); }
    catch (e) { skipped.push(sheet.href || '(inline)'); continue; }
    if (cssLength + text.length > MAX_CSS) { skipped.push((sheet.href || '(inline)') + ' (size cap)'); continue; }
    cssLength += text.length;
    sheets.push({href: sheet.href || '', text});
  }
  return JSON.stringify({
    title: document.title, url: location.href,
    viewport: {w: vw, h: vh, scroll_x: Math.round(scrollX), scroll_y: Math.round(scrollY)},
    headings, elements, element_total: all.length, forms,
    text_root: root ? root.tagName.toLowerCase() : '', blocks,
    html: fullHtml.slice(0, MAX_HTML), html_truncated: fullHtml.length > MAX_HTML,
    stylesheets: sheets, stylesheets_skipped: skipped
  });
})()
"""


# --------------------------------------------------------------------------------------
# A minimal WebSocket client (RFC 6455), enough for CDP
# --------------------------------------------------------------------------------------

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket:
    """One client connection: masked text frames out, text frames (and pings) in."""

    def __init__(self, host: str, port: int, path: str, timeout: float = 60.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = bytearray()
        key = base64.b64encode(os.urandom(16)).decode()
        # No Origin header: Chrome refuses origins it was not told to allow, and a
        # client without one is a local tool, which is what this is.
        request = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                   f"Sec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, _, rest = bytes(self.buf).partition(b"\r\n\r\n")
        self.buf = bytearray(rest)
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise PageMapError(f"page_map: Chrome refused the WebSocket upgrade: "
                               f"{status.decode(errors='replace')}", 4)
        expected = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest())
        if expected.lower() not in head.lower():
            raise PageMapError("page_map: bad WebSocket handshake from Chrome", 4)

    def _fill(self) -> None:
        chunk = self.sock.recv(1 << 16)
        if not chunk:
            raise PageMapError("page_map: Chrome closed the DevTools connection", 4)
        self.buf.extend(chunk)

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < (1 << 16):
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        mask = os.urandom(4)
        header.extend(mask)
        self.sock.sendall(bytes(header) + _mask(payload, mask))

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self) -> str:
        parts = []
        while True:
            b0, b1 = self._read(2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = _mask(payload, mask)
            if opcode == 0x8:
                raise PageMapError("page_map: Chrome closed the DevTools connection", 4)
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x0):
                parts.append(payload)
                if fin:
                    return b"".join(parts).decode("utf-8", errors="replace")
                continue
            raise PageMapError(f"page_map: unexpected WebSocket frame type {opcode}", 4)

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        self.sock.close()


def _mask(payload: bytes, mask: bytes) -> bytes:
    if not payload:
        return b""
    whole = (mask * (len(payload) // 4 + 1))[:len(payload)]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(whole, "big")).to_bytes(len(payload), "big")


# --------------------------------------------------------------------------------------
# Chrome: tabs and evaluation
# --------------------------------------------------------------------------------------

def list_tabs(host: str, port: int) -> list:
    url = f"http://{host}:{port}/json/list"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            targets = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, ConnectionError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise PageMapError(
            f"page_map: nothing is answering on {host}:{port} ({reason}); start Chrome with "
            f"--remote-debugging-port={port} first (SKILL.md step 1)", 2)
    except ValueError:
        raise PageMapError(f"page_map: {host}:{port} answered, but not with Chrome's tab list", 2)
    return [t for t in targets if t.get("type") == "page"]


def choose_tab(tabs: list, wanted: str | None) -> dict:
    """The tab whose id is `wanted`, else the first whose URL (or title) contains it.

    With nothing wanted, the first ordinary web page, falling back to any page."""
    if not tabs:
        raise PageMapError("page_map: Chrome has no open page tabs", 3)
    if wanted:
        for tab in tabs:
            if tab.get("id") == wanted:
                return tab
        needle = wanted.lower()
        for field in ("url", "title"):
            for tab in tabs:
                if needle in (tab.get(field) or "").lower():
                    return tab
        urls = ", ".join((t.get("url") or "")[:60] for t in tabs[:8])
        raise PageMapError(f"page_map: no tab matches {wanted!r}; open tabs: {urls}", 3)
    for tab in tabs:
        if not (tab.get("url") or "").startswith(INTERNAL_SCHEMES):
            return tab
    return tabs[0]


def evaluate(host: str, port: int, tab: dict, expression: str, timeout: float = 60.0):
    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        raise PageMapError("page_map: that tab is already attached to another DevTools client "
                           "(close DevTools on it and retry)", 4)
    path = urllib.parse.urlsplit(ws_url).path
    try:
        ws = WebSocket(host, port, path, timeout)
    except (OSError, socket.timeout) as exc:
        raise PageMapError(f"page_map: cannot open the DevTools connection to the tab: {exc}", 4)
    try:
        ws.send_text(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": expression, "returnByValue": True, "awaitPromise": False}}))
        while True:
            message = json.loads(ws.recv_text())
            if message.get("id") == 1:
                break
    except (OSError, socket.timeout) as exc:
        raise PageMapError(f"page_map: the DevTools connection failed: {exc}", 4)
    finally:
        ws.close()
    if "error" in message:
        raise PageMapError(f"page_map: Chrome rejected the evaluation: "
                           f"{message['error'].get('message', message['error'])}", 4)
    result = message.get("result", {})
    if "exceptionDetails" in result:
        details = result["exceptionDetails"]
        text = (details.get("exception") or {}).get("description") or details.get("text", "")
        raise PageMapError(f"page_map: the page threw: {text.splitlines()[0] if text else details}", 4)
    return result.get("result", {}).get("value")


# --------------------------------------------------------------------------------------
# The pure parts: selectors, the map, --find, sanitising, the saved page
# --------------------------------------------------------------------------------------

def choose_selector(candidates, path: str) -> str:
    """The first candidate that matched exactly one element, else the nth-of-type path.

    `candidates` is [[selector, match count], ...] in preference order: #id,
    [data-testid], [name], [aria-label]."""
    for selector, matches in candidates or []:
        if matches == 1:
            return selector
    if path:
        return path
    return candidates[0][0] if candidates else ""


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def element_line(number: int, element: dict, full: bool = False) -> str:
    tag = element.get("tag", "")
    kind = f"{tag}[{element['type']}]" if tag == "input" and element.get("type") else tag
    if element.get("role") and element["role"] != tag:
        kind += f" role={element['role']}"
    label = _clip(element.get("label", ""), 200 if full else LABEL_MAX)
    selector = element.get("selector") or choose_selector(element.get("candidates"),
                                                          element.get("path", ""))
    line = (f"{number}. {kind} \"{label}\" `{selector}` "
            f"@{element.get('x', 0)},{element.get('y', 0)} "
            f"{element.get('w', 0)}x{element.get('h', 0)}")
    flags = []
    if element.get("disabled"):
        flags.append("disabled")
    if element.get("checked") is True:
        flags.append("checked")
    elif element.get("checked") is False:
        flags.append("unchecked")
    if element.get("in_view") is False:
        flags.append("off-screen")
    if flags:
        line += " " + " ".join(flags)
    if full and element.get("href"):
        line += f" href={element['href']}"
    return line


def form_line(number: int, form: dict, full: bool = False) -> str:
    selector = choose_selector(form.get("candidates"), form.get("path", ""))
    fields = []
    for field in form.get("fields", []):
        if not full and field.get("type") == "hidden":
            continue
        kind = field.get("type") or field.get("tag", "")
        name = field.get("name") or "-"
        fields.append(f"{name} [{kind}] \"{_clip(field.get('label', ''), 40)}\"")
    action = _clip(form.get("action", ""), 80) or "(this page)"
    return (f"{number}. `{selector}` {form.get('method', 'GET')} {action}: "
            + (", ".join(fields) if fields else "(no fields)"))


def _matches(needle: str, *values) -> bool:
    return any(needle in str(v or "").lower() for v in values)


def snippet(text: str, needle: str, width: int = 160) -> str:
    """`text` clipped to about `width` characters around the first match of `needle`."""
    text = " ".join(str(text).split())
    if len(text) <= width:
        return text
    at = text.lower().find(needle.lower()) if needle else -1
    start = max(0, min(at - width // 3, len(text) - width)) if at >= 0 else 0
    out = text[start:start + width]
    return ("…" if start else "") + out + ("…" if start + width < len(text) else "")


def _take(lines: list, budget: float) -> list:
    out, used = [], 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        out.append(line)
        used += len(line) + 1
    return out


def _size(lines: list) -> int:
    return sum(len(line) + 1 for line in lines)


def prepare(page: dict) -> dict:
    """`page` with each element's chosen selector filled in."""
    for element in page.get("elements", []):
        element["selector"] = choose_selector(element.get("candidates"), element.get("path", ""))
    return page


def render_map(page: dict, find: str | None = None, cap: int = MAP_CAP) -> str:
    """The compact Markdown map, at most `cap` characters.

    Elements are numbered in document order; with `find`, only matching elements, headings
    and text blocks are shown, keeping their numbers from the full map."""
    prepare(page)
    needle = (find or "").lower().strip()
    elements = list(enumerate(page.get("elements", []), 1))
    headings = page.get("headings", [])
    blocks = page.get("blocks", [])
    forms = list(enumerate(page.get("forms", []), 1))
    if needle:
        elements = [(n, e) for n, e in elements
                    if _matches(needle, e.get("label"), e.get("selector"), e.get("href"),
                                *[c[0] for c in e.get("candidates") or []])]
        headings = [h for h in headings if _matches(needle, h.get("text"))]
        blocks = [b for b in blocks if _matches(needle, b)]
        forms = [(n, f) for n, f in forms
                 if any(_matches(needle, x.get("name"), x.get("label")) for x in f.get("fields", []))]

    title = _clip(page.get("title") or "(untitled)", 120)
    head = [f"# Matches for \"{_clip(find, 60)}\" on: {title}" if needle else f"# Page map: {title}",
            f"URL: {_clip(page.get('url', ''), 200)}"]
    view = page.get("viewport") or {}
    if view and not needle:
        head.append(f"Viewport {view.get('w')}x{view.get('h')}, scrolled to "
                    f"{view.get('scroll_x', 0)},{view.get('scroll_y', 0)}. Element rects are "
                    f"viewport coordinates.")

    heading_lines = [f"- h{h.get('level')} {_clip(h.get('text', ''), 100)}" for h in headings]
    element_lines = [element_line(n, e) for n, e in elements]
    form_lines = [form_line(n, f) for n, f in forms]
    text_lines = [f"- {snippet(b, needle) if needle else _clip(b, 160)}" for b in blocks]

    # Elements are what an agent acts on, so they get whatever the others leave; headings
    # and forms get a share each, and text keeps a reserve and then takes the rest.
    available = cap - _size(head) - 400
    shown_headings = _take(heading_lines, available * 0.12)
    shown_forms = _take(form_lines, available * 0.15)
    reserve = min(_size(text_lines), available * 0.2)
    shown_elements = _take(element_lines, available - _size(shown_headings)
                           - _size(shown_forms) - reserve)
    shown_text = _take(text_lines, available - _size(shown_headings) - _size(shown_forms)
                       - _size(shown_elements))

    out = list(head)
    total = page.get("element_total", len(page.get("elements", [])))

    def section(title_line, shown, lines, what):
        if not lines:
            return
        out.extend(["", title_line])
        out.extend(shown)
        if len(shown) < len(lines):
            more = f"- ... {len(lines) - len(shown)} more {what}"
            out.append(more + (": narrow with --find" if not needle else ""))

    section("## Headings", shown_headings, heading_lines, "headings")
    if needle:
        section(f"## Elements ({len(element_lines)} of {total} match)", shown_elements,
                element_lines, "elements")
    else:
        section(f"## Elements ({total} visible)", shown_elements, element_lines, "elements")
    section("## Forms (field names, never values)", shown_forms, form_lines, "forms")
    section(f"## Text ({page.get('text_root') or 'body'})" if not needle else "## Text",
            shown_text, text_lines, "text blocks")
    if needle and not (element_lines or heading_lines or form_lines or text_lines):
        out.extend(["", f"Nothing on this page matches \"{_clip(find, 60)}\"."])
    text = "\n".join(out)
    if len(text) > cap:
        text = text[:text.rfind("\n", 0, cap)]
    return text


class _Sanitiser(HTMLParser):
    """Re-emits HTML without script bodies, field values or inline event handlers."""

    # A button input's value is its caption; every other input's value is the user's.
    CAPTION_INPUTS = {"submit", "button", "reset", "image"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []
        self.skip = None  # "script" or "textarea" while inside one

    def _attrs(self, tag, attrs):
        input_type = ""
        if tag == "input":
            input_type = next((str(v or "").lower() for k, v in attrs if k == "type"), "text")
        kept = []
        for name, value in attrs:
            lower = name.lower()
            if lower.startswith("on"):
                continue
            if lower == "value" and tag == "input" and input_type not in self.CAPTION_INPUTS:
                continue
            if lower == "value" and tag in ("textarea", "select"):
                continue
            if lower == "selected" and tag == "option":
                continue
            if lower == "checked" and tag == "input":
                continue
            if lower == "srcdoc":
                continue
            if lower in ("href", "src", "action", "formaction") and \
                    str(value or "").strip().lower().startswith("javascript:"):
                value = "javascript:"
            kept.append(name if value is None else f'{name}="{html.escape(value, quote=True)}"')
        return "".join(" " + a for a in kept)

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")
        if tag in ("script", "textarea"):
            self.skip = tag

    def handle_startendtag(self, tag, attrs):
        if self.skip:
            return
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}/>")

    def handle_endtag(self, tag):
        if self.skip == tag:
            self.skip = None
        elif self.skip:
            return
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)

    def handle_entityref(self, name):
        if not self.skip:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self.skip:
            self.out.append(f"&#{name};")

    def handle_comment(self, data):
        if not self.skip:
            self.out.append(f"<!--{data}-->")

    def handle_decl(self, decl):
        self.out.append(f"<!{decl}>")

    def handle_pi(self, data):
        self.out.append(f"<?{data}>")

    def unknown_decl(self, data):
        self.out.append(f"<![{data}]>")


def sanitise_html(markup: str) -> str:
    """`markup` with <script> contents, <textarea> contents, input values, selected and
    checked state, srcdoc and inline on* event-handler attributes removed."""
    parser = _Sanitiser()
    parser.feed(markup or "")
    parser.close()
    return "".join(parser.out)


def fence(content: str, info: str = "") -> str:
    """`content` in a code fence longer than any backtick run inside it."""
    longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{content}\n{ticks}"


def slugify(*texts: str, limit: int = 60) -> str:
    """The first of `texts` that has letters or digits, as a short-dashed-slug."""
    for text in texts:
        slug = "-".join(re.findall(r"[a-z0-9]+", (text or "").lower()))[:limit].strip("-")
        if slug:
            return slug
    return "page"


def page_path(page: dict, directory: str, now: datetime.datetime) -> str:
    parts = urllib.parse.urlsplit(page.get("url", ""))
    host = parts.hostname or ("local-file" if parts.scheme == "file" else parts.scheme or "unknown")
    host = re.sub(r"[^a-z0-9.-]", "-", host.lower()).strip(".-") or "unknown"
    slug = slugify(page.get("title", ""), parts.path)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    return os.path.join(directory, "pages", host, f"{stamp}-{slug}.md")


def page_document(page: dict, now: datetime.datetime) -> str:
    """The full page as Markdown: URL and time, every element, then HTML and CSS."""
    prepare(page)
    lines = [f"# {page.get('title') or '(untitled)'}", "",
             f"- URL: {page.get('url', '')}",
             f"- Captured: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
             "- Source: Chrome tab, captured by the chrome-cdp-dom skill's `page_map.py`",
             "- Field values, script bodies and inline event handlers were removed.", ""]
    if page.get("headings"):
        lines.append("## Headings")
        lines.extend(f"- h{h.get('level')} {h.get('text', '')}" for h in page["headings"])
        lines.append("")
    total = page.get("element_total", len(page.get("elements", [])))
    lines.append(f"## Elements ({len(page.get('elements', []))} of {total} visible)")
    lines.extend(element_line(n, e, full=True) for n, e in enumerate(page.get("elements", []), 1))
    lines.append("")
    if page.get("forms"):
        lines.append("## Forms (field names, never values)")
        lines.extend(form_line(n, f, full=True) for n, f in enumerate(page["forms"], 1))
        lines.append("")
    if page.get("blocks"):
        lines.append(f"## Text ({page.get('text_root') or 'body'})")
        lines.extend(page["blocks"])
        lines.append("")
    lines.append("## HTML (sanitised" + (", truncated" if page.get("html_truncated") else "") + ")")
    lines.append(fence(sanitise_html(page.get("html", "")), "html"))
    lines.append("")
    lines.append("## Stylesheets")
    sheets = page.get("stylesheets") or []
    if sheets:
        css = "\n\n".join(f"/* {s.get('href') or 'inline <style>'} */\n{s.get('text', '')}"
                          for s in sheets)
        lines.append(fence(css, "css"))
    else:
        lines.append("(none readable)")
    if page.get("stylesheets_skipped"):
        lines.append("")
        lines.append("Skipped (cross-origin or over the size cap): "
                     + ", ".join(page["stylesheets_skipped"]))
    return "\n".join(lines) + "\n"


def save_page(page: dict, directory: str, now: datetime.datetime | None = None) -> str:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    path = page_path(page, directory, now)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    base, n = path[:-3], 2
    while os.path.exists(path):
        path = f"{base}-{n}.md"
        n += 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(page_document(page, now))
    return path


def doc_hub_dir() -> str:
    return os.path.expanduser(os.environ.get("AGENTAUS_DOC_HUB_DIR") or DEFAULT_DOC_HUB_DIR)


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Print a compact map of a Chrome tab and save the full page for Doc Hub.")
    parser.add_argument("--port", type=int, default=9222, help="Chrome's remote debugging port")
    parser.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    parser.add_argument("--tab", help="tab id, or a substring of its URL or title")
    parser.add_argument("--find", help="show only elements and text matching this (any case)")
    parser.add_argument("--no-save", action="store_true", help="do not save the full page")
    args = parser.parse_args(argv)
    try:
        tab = choose_tab(list_tabs(args.host, args.port), args.tab)
        raw = evaluate(args.host, args.port, tab, COLLECT_JS)
        if not isinstance(raw, str):
            raise PageMapError("page_map: the page returned nothing (is it still loading?)", 4)
        page = json.loads(raw)
    except PageMapError as exc:
        print(str(exc), file=sys.stderr)
        return exc.status
    print(render_map(page, args.find))
    if args.no_save:
        return 0
    try:
        path = save_page(page, doc_hub_dir())
    except OSError as exc:
        print(f"page_map: the map is above, but the full page could not be saved: {exc}",
              file=sys.stderr)
        return 5
    print(f"\nFull page saved for Doc Hub (searchable only after ingest, not now): {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
