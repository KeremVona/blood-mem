#!/bin/sh
# Proves the capability boundaries that `blood check` does not. Run it in the toolchain image, from the repository root.
#   1. No package is granted network or process access.
#   2. Nothing in `domain` needs any capability. (`caps: []` alone does not stop a function asking its caller for one.)
#   3. The read tools and the read-only loop never name a write service.
set -eu
fail() { echo "FAIL: $1" >&2; exit 1; }

grants=$(cat workspace.blood src/*/package.blood)
for cap in Net Process Tty Scheduler Random Db; do
    if echo "$grants" | grep -E "caps:|test_caps:|Grant" | grep -qE "\.$cap\b"; then fail "a package is granted .$cap"; fi
done
for pkg in src/*/package.blood; do
    grep -qE "^    caps: \[" "$pkg" || fail "$pkg does not limit its caps"
done
if grep -rnE "\b(ffi|allow_ffi|allow_callbacks|Unsafe|std\.os\.Libc)\b" src --include=*.blood; then fail "FFI or unsafe code"; fi

# A private helper that needed something would pass that need up to its public caller, so public signatures are enough.
sigs() { blood map "$1" --sig --all; }
domain=$(sigs 'domain.*')
echo "$domain" | grep -q "fn domain.check(" || fail "could not read the domain signatures"
if echo "$domain" | grep "needs {"; then fail "domain needs a capability"; fi
if grep -nE "needs \{" $(ls src/domain/*.blood | grep -v _tests); then fail "domain needs a capability"; fi

server=$(sigs 'server.*')
line=$(echo "$server" | grep "fn server.read_tool(") || fail "read_tool not found"
[ "${line##* needs }" = "{ domain.ReadOnlyMemoryStore }" ] || fail "$line"
line=$(echo "$server" | grep "fn server.serve_read_only(") || fail "serve_read_only not found"
if echo "$line" | grep -qE "ReadWrite|Clock|Fs"; then fail "$line"; fi

echo "ok: no network or process access, a pure domain, and read tools that cannot write"
