#!/bin/sh
set -eu
# Read the token from the current user's macOS Keychain.
CREW_BUS_API_TOKEN=$(/usr/bin/security find-generic-password -s crew-bus-claude -a "$(/usr/bin/id -un)" -w)
export CREW_BUS_API_TOKEN
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ -x /opt/homebrew/bin/node ]; then
  node=/opt/homebrew/bin/node
elif [ -x /usr/local/bin/node ]; then
  node=/usr/local/bin/node
else
  node=$(command -v node)
fi
exec "$node" "$root/mcp/dist/index.js"
