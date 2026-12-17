#!/usr/bin/env bash
# Create a self-signed code-signing identity in its own keychain, so a locally built macOS
# app keeps the same designated requirement across rebuilds and its privacy grants (Full
# Disk Access, Files and Folders, Accessibility) survive.
#
# Usage:
#   make-signing-identity.sh [--dry-run] [--keychain PATH] [--days N] <identity name>
#
#   <identity name>   certificate common name, e.g. "Local Dev Signing"; codesign --sign uses it
#   --keychain PATH   default ~/Library/Keychains/<slug>-signing.keychain-db
#   --days N          certificate lifetime (default 3650)
#   --dry-run         print every command (passwords masked) and create nothing
#
# Why a dedicated keychain: signing from the login keychain makes codesign wait on a
# password dialog that a non-interactive build can never answer. A dedicated keychain with
# a generated password, unlocked by the build and with codesign on the key's partition list,
# signs without prompts.
#
# Creates: the keychain; its password in ~/.config/<slug>-signing/keychain-password (mode 0600,
# never printed); the keychain added to the user's search list (existing entries kept).
# Refuses to run if the keychain already exists. Never touches the login keychain, and does
# not mark the certificate as trusted (that needs an admin prompt and is not needed to sign).
#
# Afterwards, sign with:
#   security unlock-keychain -p "$(cat ~/.config/<slug>-signing/keychain-password)" <keychain>
#   codesign --force --keychain <keychain> --sign "<identity name>" --identifier <bundle id> <App>.app
#
# Exit 0 = created (or dry run printed); 1 = failed; 2 = usage.

set -u

dry=0
keychain=""
days=3650

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry=1; shift ;;
    --keychain) keychain=${2:?--keychain needs a path}; shift 2 ;;
    --days) days=${2:?--days needs a number}; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) break ;;
  esac
done
[ $# -eq 1 ] && [ -n "$1" ] || { usage >&2; exit 2; }
name=$1
case "$name" in
  *[\"\\/]*) echo "identity name must not contain quotes, backslashes or slashes" >&2; exit 2 ;;
esac
case "$days" in ''|*[!0-9]*) echo "--days must be a whole number" >&2; exit 2 ;; esac

slug=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | sed 's/^-//; s/-$//')
[ -n "$slug" ] || slug=local
slug=${slug%-signing}
keychain=${keychain:-"$HOME/Library/Keychains/${slug}-signing.keychain-db"}
secret_dir="$HOME/.config/${slug}-signing"
secret_file="$secret_dir/keychain-password"

run() {   # run a command, or print it in a dry run; MASK hides a secret in the printed form
  if [ "$dry" -eq 1 ]; then
    local shown="$*" stars='****'
    [ -n "${MASK:-}" ] && shown=${shown//"$MASK"/$stars}
    echo "DRY-RUN $shown"
  else
    "$@"
  fi
}

if [ "$dry" -eq 0 ]; then
  [ "$(uname -s)" = Darwin ] || { echo "FAIL this script needs macOS" >&2; exit 1; }
  for tool in security openssl codesign; do
    command -v "$tool" >/dev/null || { echo "FAIL $tool not found" >&2; exit 1; }
  done
fi
if [ -e "$keychain" ]; then
  echo "FAIL $keychain already exists. Use it, or pass --keychain with a new path." >&2
  exit 1
fi

if [ "$dry" -eq 1 ]; then
  kc_pass="DRYRUNPASS"; p12_pass="DRYRUNP12"; work="<temporary folder>"
else
  kc_pass=$(openssl rand -hex 24) || exit 1
  p12_pass=$(openssl rand -hex 16) || exit 1
  work=$(mktemp -d) || exit 1
  trap 'rm -rf "$work"' EXIT
  chmod 700 "$work"
fi

# 1. Key and self-signed certificate with the code-signing extended key usage.
if [ "$dry" -eq 1 ]; then
  echo "DRY-RUN write $work/openssl.cnf (CN=$name, keyUsage=digitalSignature, extendedKeyUsage=codeSigning)"
else
  cat > "$work/openssl.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = $name
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
EOF
fi
run openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days "$days" \
  -config "$work/openssl.cnf" -keyout "$work/key.pem" -out "$work/cert.pem" || exit 1

legacy=""
if [ "$dry" -eq 0 ] && openssl version | grep -q '^OpenSSL 3'; then
  legacy="-legacy"   # macOS's importer cannot read OpenSSL 3's default PKCS#12 encryption
fi
MASK=$p12_pass run openssl pkcs12 -export $legacy -inkey "$work/key.pem" -in "$work/cert.pem" \
  -name "$name" -out "$work/identity.p12" -passout "pass:$p12_pass" || exit 1

# 2. The dedicated keychain, its password saved for later unlocks.
run mkdir -p "$secret_dir" && run chmod 700 "$secret_dir"
if [ "$dry" -eq 1 ]; then
  echo "DRY-RUN save the keychain password to $secret_file (mode 0600)"
else
  ( umask 077; printf '%s\n' "$kc_pass" > "$secret_file" ) || exit 1
fi
MASK=$kc_pass run security create-keychain -p "$kc_pass" "$keychain" || exit 1
run security set-keychain-settings "$keychain" || exit 1          # no auto-lock timeout
MASK=$kc_pass run security unlock-keychain -p "$kc_pass" "$keychain" || exit 1

# 3. Import the identity, allow codesign to use the key without a dialog.
MASK=$p12_pass run security import "$work/identity.p12" -k "$keychain" -P "$p12_pass" -T /usr/bin/codesign || exit 1
if [ "$dry" -eq 1 ]; then
  MASK=$kc_pass run security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$kc_pass" "$keychain"
else
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$kc_pass" "$keychain" >/dev/null || exit 1
fi

# 4. Add the keychain to the user's search list, keeping every existing entry.
if [ "$dry" -eq 1 ]; then
  echo "DRY-RUN security list-keychains -d user -s <existing keychains> $keychain"
else
  existing=()
  while IFS= read -r line; do
    line=${line#"${line%%[![:space:]]*}"}; line=${line#\"}; line=${line%\"}
    [ -n "$line" ] && existing+=("$line")
  done < <(security list-keychains -d user)
  security list-keychains -d user -s ${existing[@]+"${existing[@]}"} "$keychain" || exit 1
fi

# 5. Show the result.
if [ "$dry" -eq 1 ]; then
  echo "DRY-RUN security find-identity -p codesigning $keychain"
  echo "DRY-RUN done: nothing was created"
else
  security find-identity -p codesigning "$keychain"
  echo "OK   identity '$name' in $keychain"
  echo "OK   keychain password saved to $secret_file (mode 0600)"
  echo "Sign with: codesign --force --keychain \"$keychain\" --sign \"$name\" --identifier <bundle id> <App>.app"
fi
