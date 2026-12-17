---
name: macos-app-build-install
description: Build a Tauri/Rust or Xcode macOS app, sign it with one stable identity so privacy grants survive rebuilds, install it to /Applications, relaunch it, and prove the running process is the new build. Use when asked to build, install, open, relaunch, sign or ship a Mac app, when the user still sees the old UI after a rebuild, or when the app keeps asking for Full Disk Access or folder permission.
license: Apache-2.0
metadata:
  source: written here from the user's past sessions building and installing desktop apps on macOS
  adapted-for: agentaus
compatibility: macOS with Xcode command line tools; Tauri apps need Node and a Rust toolchain in ~/.cargo/bin
---

# Build, sign, install and prove a macOS app

"Installed" is not "the user sees the new build". Three things went wrong before: the old
process kept running so the user saw the old UI; the frontend `dist` was stale so the
"new" bundle held old code; and ad-hoc signing changed the code hash every build, so macOS
asked for Full Disk Access again each time. This procedure ends with evidence that the
running process is the build you just made.

## When to use

- "Build and install the app", "open the new version", "ship it to /Applications".
- "I still see the old UI", "my change is not in the app".
- "It keeps asking for Full Disk Access / folder access / Accessibility after every build".
- Not for: iOS apps, notarised public releases through Apple's notary service (ask the
  user; that needs their Developer ID account).

## Steps

### 1. Prepare the shell

1. `export PATH="$HOME/.cargo/bin:$PATH"` in every `Bash` call that builds Rust: the tool's
   shell is not a login shell and has no cargo on `PATH` otherwise.
2. Find the bundle identifier and product name:
   - Tauri: `identifier` and `productName` in `src-tauri/tauri.conf.json` (v2) or
     `tauri.bundle.identifier` (v1).
   - Xcode: `xcodebuild -showBuildSettings -scheme <scheme> | grep -E 'PRODUCT_BUNDLE_IDENTIFIER|PRODUCT_NAME'`.
3. Check the frontend gets rebuilt: Tauri's `build.beforeBuildCommand` must build the
   frontend (`npm run build` or similar). If it is empty, run the frontend build yourself
   first.

### 2. Build in the background, with a log

1. Tauri: run with `Bash`, `run_in_background: true`:

   ```bash
   export PATH="$HOME/.cargo/bin:$PATH"
   cd <repo> && npx tauri build --bundles app > /tmp/<app>-build.log 2>&1; echo "BUILD EXIT $?" >> /tmp/<app>-build.log
   ```

2. Xcode: `xcodebuild -scheme <scheme> -configuration Release -derivedDataPath build build > /tmp/<app>-build.log 2>&1`.
3. While it runs, do not start a second build. When it finishes, read the tail of the log:
   `tail -40 /tmp/<app>-build.log`. Not `BUILD EXIT 0` → read the first `error` in the log
   (`grep -n -m5 'error' /tmp/<app>-build.log`), fix, rebuild.
4. Note the bundle path: Tauri `src-tauri/target/release/bundle/macos/<Product>.app`;
   Xcode `build/Build/Products/Release/<Product>.app`.
5. Note the new frontend asset name, the proof that the bundle holds new code:
   `ls -t dist/assets/index-*.js | head -1` (or the framework's output folder). The hash in
   the name changes when the code changes.

### 3. Install, sign, relaunch and verify (one script)

```bash
<skill dir>/scripts/install-and-verify.sh \
  --sign "<identity name>" --keychain <keychain path> \
  --expect "index-AbC123.js" \
  <path/to/Product.app> <bundle id>
```

The script, in order: checks the bundle's `CFBundleIdentifier`; quits the running app
(`osascript -e 'tell application id "<bundle id>" to quit'`) and polls `pgrep` until it is
gone, never killing it; copies with `ditto` to `/Applications/<Product>.app` through a
temporary name; re-signs with your identity and a fixed `--identifier`; checks that
`codesign -dr -` names a certificate, not a `cdhash`; checks each `--expect` string is inside
the installed bundle; opens the app; checks with `ps -o lstart` that the new process started
after the install and runs from `/Applications`.

- Every line starts `OK`, `WARN` or `FAIL`. Exit 1 means at least one `FAIL`.
- Without a signing identity yet, leave out `--sign`/`--keychain` and read the `WARN`; then
  do step 4 once.
- `--dry-run` shows what it would do; `--no-launch` installs only.

### 4. One stable signing identity (once per machine)

Ad-hoc signing (`codesign -s -`, and Tauri's default without an identity) makes the
designated requirement a `cdhash`, which changes with every build, so macOS treats every
build as a new app and asks for privacy permissions again.

1. Ask the user before creating an identity: it adds a keychain to their search list.
2. Preview: `<skill dir>/scripts/make-signing-identity.sh --dry-run "Local Dev Signing"`.
3. Create: the same command without `--dry-run`. It makes a self-signed code-signing
   certificate in a dedicated keychain (`~/Library/Keychains/<slug>-signing.keychain-db`),
   saves that keychain's generated password to `~/.config/<slug>-signing/keychain-password`
   (mode 0600, never printed), lets `codesign` use the key without a dialog, and adds the
   keychain to the search list.
4. Never put the identity in the login keychain: `codesign` then waits on a password
   dialog the build cannot answer, and the build hangs.
5. Before each signing in a new login session, unlock it:
   `security unlock-keychain -p "$(cat ~/.config/<slug>-signing/keychain-password)" <keychain>`.
6. Use the same identity name and the same `--identifier` (the bundle id) for every build.
   Tauri can sign at build time with `bundle.macOS.signingIdentity` in `tauri.conf.json`;
   the script's `--sign` re-signs the installed copy either way.
7. Check: `codesign -dr - /Applications/<Product>.app` prints
   `designated => identifier "<bundle id>" and certificate leaf = H"..."`. The first grant
   after switching identity is asked once more; after that, rebuilds keep it.

### 5. Permission errors

1. Open the right pane for the user instead of describing it:

   | The app needs | Open |
   | --- | --- |
   | Full Disk Access | `open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_AllFiles"` |
   | Files and Folders | `open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_FilesAndFolders"` |
   | Accessibility | `open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Accessibility"` |
   | Automation (AppleScript control) | `open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Automation"` |
   | Screen Recording | `open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_ScreenCapture"` |

2. Tell the user which app entry to switch on (`/Applications/<Product>.app`, not the copy
   in the build folder), then relaunch with step 3's script.
3. Never run `tccutil reset` without the user's OK: it removes grants they gave.

## If this → do that

| Situation | Do |
| --- | --- |
| `cargo: command not found` or `rustc` missing in the build log | Add `export PATH="$HOME/.cargo/bin:$PATH"` to that same `Bash` call |
| The user still sees the old UI | Run step 3 again and read its lines: an `lstart` before the install means the old process kept running; a missing `--expect` string means a stale `dist` - rebuild the frontend, then the app |
| `WARN designated requirement is a cdhash` | Do step 4 once, then re-run step 3 with `--sign` |
| `codesign` hangs or says `errSecInternalComponent` | The keychain is locked or the key's partition list lacks `codesign`; unlock it (step 4.5). Never sign from the login keychain |
| `FAIL ... still running` | The app ignored quit (unsaved work or a hung process). Ask the user to quit it; do not `kill -9` without their OK |
| A background daemon or login item keeps running the old binary | It may only notice a new build when the path changes. See `references/daemons-and-slots.md` |
| The app runs but cannot read a folder | Step 5; the grant belongs to the signed identity, so check step 4.7 first |
| The build log is thousands of lines | Read the tail and the first `error`, not the whole log |

## Using Doc Hub

There is no API or token limit on this model: query `agentaus_doc_hub` whenever it saves
reading files one by one.

- Scope `code`: "where is the bundle identifier set", "what does beforeBuildCommand run",
  "which code asks for Full Disk Access". Read the cited `path:line` before editing.
- After a failed build, save the error section (not the whole log) as
  `~/.agentaus-bridge/doc-hub/pages/builds/<app>-<UTC date>.md` (mode 0600) with the
  command, exit status and the first errors, so later turns can search "what broke the
  last build". Never save keychain passwords or tokens.
- If the tool says a dataset is not ready, use `Read`, `Grep` and the log file directly.

## Done when

- The build log ends `BUILD EXIT 0` (or `** BUILD SUCCEEDED **` for Xcode).
- `install-and-verify.sh` printed no `FAIL`, including the `lstart`-after-install check and
  every `--expect` string.
- `codesign -dr -` on the installed app names a certificate, or you told the user why not.
- You told the user what you verified, quoting the script's `OK` lines.

## References

- `scripts/install-and-verify.sh` - quit, install, sign, launch and verify; `--help` lists options.
- `scripts/make-signing-identity.sh` - self-signed identity in a dedicated keychain; run with `--dry-run` first.
- `references/daemons-and-slots.md` - background helpers that cache a binary by path, and the two-slot install. Open it when a daemon, login item or launch agent runs an old build.
