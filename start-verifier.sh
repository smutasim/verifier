#!/bin/sh
# Open the Verifier board (Linux, macOS). Keep the terminal open while you use it; close it to stop.
cd "$(dirname "$0")" || exit 1
VHOME="${VERIFIER_HOME:-$HOME/.verifier}"
for c in "$VHOME/env/bin/python" python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    "$c" app/server.py --open
    status=$?
    if [ "$status" -ne 0 ]; then
      printf '\nVerifier could not start. The message above says why. Press Enter to close.'
      read -r _
    fi
    exit "$status"
  fi
done
echo "Verifier needs Python 3.9 or newer, and none was found."
echo "Install it from https://www.python.org/downloads/ (or your package manager), then start Verifier again."
printf 'Press Enter to close.'
read -r _
exit 1
