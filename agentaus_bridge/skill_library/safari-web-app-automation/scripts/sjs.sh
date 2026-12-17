#!/bin/bash
# sjs.sh - run JavaScript in a Safari tab the user is already signed into, without bringing
# Safari to the front. Prints the result as JSON (non-ASCII kept as is).
#
# Usage:
#   sjs.sh [--raw] <url-substring> <file.js> [<args-json> | @<args.json>]
#       Run file.js in the first tab whose URL contains <url-substring>.
#       file.js is a function BODY: it must `return` a JSON-able value or a Promise of one.
#       `ARGS` inside it is the parsed args JSON (null when none given).
#       --raw prints a string result as plain text instead of a JSON string.
#   sjs.sh --list                 One line per tab: window id, tab index, URL, title (tab-separated)
#   sjs.sh --open <url>           Open <url> in a new background tab at the end of the front
#                                 window (the current tab stays current); wait for it to load
#   sjs.sh --close <exact-url>    Close the last tab whose URL is exactly <exact-url> (your own tab)
#   sjs.sh --wrap <file.js> [args]  Print the wrapped JavaScript and run nothing (for node --check)
#
# Environment: SJS_TIMEOUT seconds per call and for a Promise to settle (default 60).
# Exit status: 0 ok, 1 the page's JavaScript threw, 2 usage, 3 no matching tab or Safari not
# running, 4 AppleScript error (a -1712 timeout usually means a "Leave Page" dialog or other
# modal is open in that tab), 5 a Promise did not settle within SJS_TIMEOUT.
# Needs Safari > Settings > Advanced > Show features for web developers, then
# Develop > Allow JavaScript from Apple Events (the user turns it on, not you).

if [ $# -eq 0 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
  [ $# -eq 0 ] && exit 2 || exit 0
fi

exec python3 - "$@" <<'PY'
import json, os, subprocess, sys, tempfile, time, uuid

OSA = os.environ.get("SJS_OSASCRIPT") or "osascript"
TIMEOUT = int(os.environ.get("SJS_TIMEOUT") or "60")

RUN_AS = r'''on run argv
	set needle to item 1 of argv
	set jsPath to item 2 of argv
	set secs to (item 3 of argv) as integer
	set js to read (POSIX file jsPath) as «class utf8»
	set wid to missing value
	set ti to 0
	tell application "Safari"
		repeat with w in windows
			try
				set n to count of tabs of w
			on error
				set n to 0
			end try
			repeat with i from 1 to n
				try
					if (URL of tab i of w) contains needle then
						set wid to id of w
						set ti to i
						exit repeat
					end if
				end try
			end repeat
			if wid is not missing value then exit repeat
		end repeat
		if wid is missing value then return "__SJS_NO_TAB__"
		with timeout of secs seconds
			set r to do JavaScript js in tab ti of window id wid
		end timeout
	end tell
	if r is missing value then return "__SJS_MISSING_VALUE__"
	return r
end run
'''

LIST_AS = r'''on run argv
	set sep to character id 9
	set out to ""
	tell application "Safari"
		repeat with w in windows
			try
				set wid to id of w
				set n to count of tabs of w
				repeat with i from 1 to n
					set u to ""
					set t to ""
					try
						set u to (URL of tab i of w) as text
					end try
					try
						set t to (name of tab i of w) as text
					end try
					set out to out & wid & sep & i & sep & u & sep & t & linefeed
				end repeat
			end try
		end repeat
	end tell
	return out
end run
'''

OPEN_AS = r'''on run argv
	set u to item 1 of argv
	set secs to (item 2 of argv) as integer
	tell application "Safari"
		if (count of windows) is 0 then return "__SJS_NO_WINDOW__"
		set w to front window
		set newTab to make new tab at end of tabs of w with properties {URL:u}
		set waited to 0
		repeat while waited < secs * 2
			delay 0.5
			set waited to waited + 1
			try
				if (do JavaScript "document.readyState" in newTab) is "complete" then exit repeat
			end try
		end repeat
		return (URL of newTab) as text
	end tell
end run
'''

CLOSE_AS = r'''on run argv
	set u to item 1 of argv
	set wid to missing value
	set ti to 0
	tell application "Safari"
		repeat with w in windows
			try
				set n to count of tabs of w
				repeat with i from 1 to n
					try
						if ((URL of tab i of w) as text) is u then
							set wid to id of w
							set ti to i
						end if
					end try
				end repeat
			end try
		end repeat
		if wid is missing value then return "__SJS_NO_TAB__"
		close tab ti of window id wid
	end tell
	return "closed"
end run
'''

WRAP = '''(function () {
  var ARGS = %(args)s;
  var KEY = %(key)s;
  try {
    var r = (function (ARGS) {
%(body)s
    })(ARGS);
    if (r && typeof r.then === "function") {
      window[KEY] = { state: "pending" };
      r.then(function (v) { window[KEY] = { state: "done", value: v === undefined ? null : v }; },
             function (e) { window[KEY] = { state: "error", error: String((e && (e.message || e.stack)) || e) }; });
      return JSON.stringify({ pending: KEY });
    }
    return JSON.stringify({ ok: true, value: r === undefined ? null : r });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
  }
})()
'''

POLL = '''(function () {
  var KEY = %(key)s;
  var s = window[KEY];
  if (!s) return JSON.stringify({ ok: false, error: "the result slot is gone: the page navigated or reloaded while waiting" });
  if (s.state === "pending") return JSON.stringify({ pending: KEY });
  try { delete window[KEY]; } catch (e) { window[KEY] = undefined; }
  try {
    return JSON.stringify(s.state === "done" ? { ok: true, value: s.value } : { ok: false, error: s.error });
  } catch (e) {
    return JSON.stringify({ ok: false, error: "the result is not JSON-able: " + String(e && e.message || e) });
  }
})()
'''


def die(message, code):
    print(message, file=sys.stderr)
    sys.exit(code)


def osa(script, *args, timeout=TIMEOUT):
    try:
        proc = subprocess.run([OSA, "-", *args], input=script, capture_output=True,
                              text=True, timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        die("sjs: osascript hung. A modal dialog (\"Leave Page\", alert, print, file chooser) "
            "is probably open in Safari; ask the user to dismiss it.", 4)
    if proc.returncode != 0:
        err = proc.stderr.strip()
        hint = ""
        if "-1712" in err:
            hint = (" | -1712 = AppleEvent timed out: a \"Leave Page\" / \"Are you sure\" dialog "
                    "or another modal is open in that tab, and every later call will time out "
                    "until it is dismissed. Ask the user, or check the tab's sheet with System Events.")
        elif "Allow JavaScript" in err or "JavaScript from Apple Events" in err:
            hint = (" | Ask the user to turn on Develop > Allow JavaScript from Apple Events "
                    "in Safari (a browser setting: never change it yourself).")
        die(f"sjs: AppleScript error: {err}{hint}", 4)
    return proc.stdout.rstrip("\n")


def safari_running():
    if os.environ.get("SJS_OSASCRIPT"):
        return True  # tests use a fake osascript
    return subprocess.run(["pgrep", "-x", "Safari"], capture_output=True).returncode == 0


def load_args(spec):
    if spec is None:
        return None
    if spec.startswith("@"):
        with open(spec[1:], encoding="utf-8") as handle:
            spec = handle.read()
    try:
        return json.loads(spec)
    except ValueError as exc:
        die(f"sjs: the args are not valid JSON: {exc}", 2)


def wrap(js_file, args):
    with open(js_file, encoding="utf-8") as handle:
        body = handle.read()
    key = "__sjs_" + uuid.uuid4().hex[:12]
    return WRAP % {"args": json.dumps(args), "key": json.dumps(key), "body": body}


def run_js(needle, source):
    fd, path = tempfile.mkstemp(prefix="sjs-", suffix=".js")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(source)
        out = osa(RUN_AS, needle, path, str(TIMEOUT))
    finally:
        os.unlink(path)
    if out == "__SJS_NO_TAB__":
        die(f"sjs: no Safari tab's URL contains {needle!r}. Run `sjs.sh --list`.", 3)
    if out == "__SJS_MISSING_VALUE__":
        die("sjs: Safari returned nothing: the script has a syntax error (check it with "
            "`sjs.sh --wrap file.js > /tmp/w.js && node --check /tmp/w.js`) or the page blocked it.", 1)
    try:
        return json.loads(out)
    except ValueError:
        die(f"sjs: unexpected reply from Safari: {out[:300]}", 4)


def emit(reply, raw):
    if not reply.get("ok"):
        print(json.dumps({"error": reply.get("error")}, ensure_ascii=False))
        sys.exit(1)
    value = reply.get("value")
    if raw and isinstance(value, str):
        sys.stdout.write(value if value.endswith("\n") else value + "\n")
    else:
        print(json.dumps(value, ensure_ascii=False))
    sys.exit(0)


def main(argv):
    raw = False
    if argv and argv[0] == "--raw":
        raw, argv = True, argv[1:]
    if not argv:
        die("usage: sjs.sh [--raw] <url-substring> <file.js> [<args-json> | @<args.json>]", 2)
    cmd = argv[0]
    if cmd == "--wrap":
        if len(argv) < 2:
            die("usage: sjs.sh --wrap <file.js> [args]", 2)
        sys.stdout.write(wrap(argv[1], load_args(argv[2] if len(argv) > 2 else None)))
        return
    if not safari_running():
        die("sjs: Safari is not running. Do not launch it yourself (`open -a Safari` brings it "
            "to the front); ask the user.", 3)
    if cmd == "--list":
        for line in osa(LIST_AS).splitlines():
            print(line.replace("missing value", ""))
        return
    if cmd == "--open":
        if len(argv) != 2:
            die("usage: sjs.sh --open <url>", 2)
        out = osa(OPEN_AS, argv[1], str(TIMEOUT))
        if out == "__SJS_NO_WINDOW__":
            die("sjs: Safari has no window open; ask the user to open one.", 3)
        print(out)
        return
    if cmd == "--close":
        if len(argv) != 2:
            die("usage: sjs.sh --close <exact-url>", 2)
        out = osa(CLOSE_AS, argv[1])
        if out == "__SJS_NO_TAB__":
            die(f"sjs: no tab has exactly the URL {argv[1]!r}", 3)
        print(out)
        return
    if cmd.startswith("--") or len(argv) < 2 or len(argv) > 3:
        die("usage: sjs.sh [--raw] <url-substring> <file.js> [<args-json> | @<args.json>]", 2)
    needle, js_file = argv[0], argv[1]
    if not os.path.isfile(js_file):
        die(f"sjs: no such file: {js_file}", 2)
    reply = run_js(needle, wrap(js_file, load_args(argv[2] if len(argv) > 2 else None)))
    deadline = time.time() + TIMEOUT
    while "pending" in reply:
        if time.time() > deadline:
            die(f"sjs: the Promise did not settle within {TIMEOUT}s (raise SJS_TIMEOUT, or "
                f"split the work into smaller calls)", 5)
        time.sleep(0.5)
        reply = run_js(needle, POLL % {"key": json.dumps(reply["pending"])})
    emit(reply, raw)


main(sys.argv[1:])
PY
