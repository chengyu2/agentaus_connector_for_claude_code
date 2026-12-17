#!/usr/bin/env bash
# Install a built macOS .app bundle, optionally re-sign it, relaunch it, and prove the
# running process is the new build.
#
# Usage:
#   install-and-verify.sh [options] <path/to/Built.app> <bundle-id>
#
# Options:
#   --dest DIR          install folder (default /Applications)
#   --sign IDENTITY     re-sign the installed copy with this code-signing identity
#   --keychain PATH     keychain that holds IDENTITY (passed to codesign --keychain)
#   --expect TEXT       a string that must occur in the installed bundle, such as the new
#                       frontend asset name index-AbC123.js; repeatable
#   --timeout SEC       seconds to wait for the old process to quit and the new one to start (default 30)
#   --no-launch         install (and sign) only; do not open the app
#   --dry-run           check inputs and print what would change; change nothing
#
# Steps: check the bundle and its CFBundleIdentifier -> quit any running copy (AppleScript
# quit, then poll pgrep; never kill) -> copy with ditto via a temporary name -> optional
# codesign -> check the designated requirement names a certificate, not a cdhash -> check
# --expect strings -> open -> check the new process started after the install and runs from
# the installed path.
#
# Output lines start with OK, WARN, FAIL or DRY-RUN. Exit 0 = no FAIL; 1 = a FAIL; 2 = usage.

set -u

dest_dir=/Applications
identity=""
keychain=""
timeout=30
launch=1
dry=0
expects=()

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }
fail() { echo "FAIL $*"; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dest) dest_dir=${2:?--dest needs a folder}; shift 2 ;;
    --sign) identity=${2:?--sign needs an identity}; shift 2 ;;
    --keychain) keychain=${2:?--keychain needs a path}; shift 2 ;;
    --expect) expects+=("${2:?--expect needs text}"); shift 2 ;;
    --timeout) timeout=${2:?--timeout needs seconds}; shift 2 ;;
    --no-launch) launch=0; shift ;;
    --dry-run) dry=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) break ;;
  esac
done

[ $# -eq 2 ] || { usage >&2; exit 2; }
bundle=${1%/}
bundle_id=$2

[ "$(uname -s)" = Darwin ] || fail "this script needs macOS"
[ -d "$bundle" ] || fail "no bundle at $bundle"
plist="$bundle/Contents/Info.plist"
[ -f "$plist" ] || fail "$bundle has no Contents/Info.plist - is it a built .app?"

plist_get() { /usr/libexec/PlistBuddy -c "Print :$1" "$2" 2>/dev/null; }
found_id=$(plist_get CFBundleIdentifier "$plist")
[ "$found_id" = "$bundle_id" ] || fail "bundle identifier is '$found_id', expected '$bundle_id'"
exe=$(plist_get CFBundleExecutable "$plist")
[ -n "$exe" ] || fail "Info.plist has no CFBundleExecutable"
[ -x "$bundle/Contents/MacOS/$exe" ] || fail "executable $bundle/Contents/MacOS/$exe is missing or not executable"
echo "OK   bundle $bundle ($bundle_id, executable $exe)"

app_name=$(basename "$bundle")
dest_app="$dest_dir/$app_name"

running_pids() { pgrep -x "$exe" 2>/dev/null || true; }

# 1. Quit any running copy, wherever it runs from: an old process is why users see an old UI.
pids=$(running_pids)
if [ -n "$pids" ]; then
  if [ "$dry" -eq 1 ]; then
    echo "DRY-RUN would quit running $exe (pid $(echo $pids))"
  else
    osascript -e "tell application id \"$bundle_id\" to quit" >/dev/null 2>&1 || true
    waited=0
    while [ -n "$(running_pids)" ] && [ "$waited" -lt "$timeout" ]; do
      sleep 1; waited=$((waited + 1))
    done
    left=$(running_pids)
    [ -z "$left" ] || fail "$exe is still running (pid $(echo $left)) after ${timeout}s; ask the user before force-quitting"
    echo "OK   old process quit after ${waited}s"
  fi
else
  echo "OK   no running copy of $exe"
fi

# 2. Install with ditto through a temporary name, so a failed copy never leaves half an app.
same=0
if [ -d "$dest_app" ] && [ "$(cd "$bundle" && pwd -P)" = "$(cd "$dest_app" && pwd -P)" ]; then
  same=1
fi
if [ "$same" -eq 1 ]; then
  echo "OK   bundle is already at $dest_app; not copying"
elif [ "$dry" -eq 1 ]; then
  echo "DRY-RUN would copy $bundle to $dest_app with ditto (replacing any existing copy)"
else
  [ -d "$dest_dir" ] || fail "install folder $dest_dir does not exist"
  tmp="$dest_dir/.${app_name}.installing.$$"
  old="$dest_dir/.${app_name}.old.$$"
  rm -rf "$tmp"
  ditto "$bundle" "$tmp" || { rm -rf "$tmp"; fail "ditto failed copying to $tmp"; }
  if [ -e "$dest_app" ]; then
    mv "$dest_app" "$old" || { rm -rf "$tmp"; fail "could not move the old $dest_app aside"; }
  fi
  if ! mv "$tmp" "$dest_app"; then
    [ -e "$old" ] && mv "$old" "$dest_app"
    fail "could not move the new copy into $dest_app"
  fi
  rm -rf "$old"
  echo "OK   installed $dest_app"
fi
installed_at=$(date +%s)
check_app=$dest_app
[ "$dry" -eq 1 ] && [ ! -d "$check_app" ] && check_app=$bundle   # nothing installed yet: inspect the source

# 3. Optional re-sign with one stable identity and a fixed identifier.
if [ -n "$identity" ]; then
  if [ "$dry" -eq 1 ]; then
    echo "DRY-RUN would run: codesign --force --sign \"$identity\"${keychain:+ --keychain \"$keychain\"} --identifier $bundle_id \"$dest_app\""
  else
    args=(--force --sign "$identity" --identifier "$bundle_id")
    [ -n "$keychain" ] && args+=(--keychain "$keychain")
    codesign "${args[@]}" "$check_app" || fail "codesign failed; is the keychain unlocked and in the search list?"
    echo "OK   signed with '$identity'"
  fi
fi

# 4. The designated requirement decides whether privacy grants survive the next build.
req=$(codesign -dr - "$check_app" 2>&1)
case "$req" in
  *"not signed at all"*)
    echo "WARN $check_app is not signed: macOS will ask for privacy permissions again after every build" ;;
  *cdhash*)
    echo "WARN designated requirement is a cdhash (ad-hoc signature): it changes every build, so macOS asks again. Sign with a stable identity (make-signing-identity.sh)" ;;
  *certificate*)
    echo "OK   designated requirement names a certificate: $(printf '%s\n' "$req" | sed -n 's/^designated => //p' | head -1)" ;;
  *)
    echo "WARN could not read a designated requirement: $(printf '%s' "$req" | head -1)" ;;
esac

# 5. The new build's markers must be inside the installed bundle.
status=0
for text in ${expects[@]+"${expects[@]}"}; do
  if grep -rqF -- "$text" "$check_app" 2>/dev/null; then
    echo "OK   found '$text' in $check_app"
  else
    echo "FAIL '$text' is not in $check_app - the bundle is stale (rebuild the frontend, then the app)"
    status=1
  fi
done

# 6. Launch and prove the running process is the new one.
if [ "$launch" -eq 0 ]; then
  echo "OK   --no-launch: not opening the app"
  exit "$status"
fi
if [ "$dry" -eq 1 ]; then
  echo "DRY-RUN would open $dest_app and check the new process started after the install"
  exit "$status"
fi
open "$dest_app" || fail "open $dest_app failed"
pid=""
waited=0
while [ -z "$pid" ] && [ "$waited" -lt "$timeout" ]; do
  sleep 1; waited=$((waited + 1))
  pid=$(pgrep -nx "$exe" 2>/dev/null || true)
done
[ -n "$pid" ] || fail "$exe did not start within ${timeout}s"
lstart=$(LC_ALL=C ps -o lstart= -p "$pid" | tr -s ' ' | sed 's/^ //')
started=$(LC_ALL=C date -j -f "%a %b %d %T %Y" "$lstart" +%s 2>/dev/null || echo 0)
if [ "$started" -ge "$((installed_at - 1))" ]; then
  echo "OK   pid $pid started $lstart, after the install"
else
  echo "FAIL pid $pid started $lstart, before the install - an old process is still serving"
  status=1
fi
path=$(ps -o comm= -p "$pid")
case "$path" in
  "$dest_app"/*) echo "OK   running from $path" ;;
  *) echo "WARN pid $pid runs $path, not the installed copy under $dest_app" ;;
esac
exit "$status"
