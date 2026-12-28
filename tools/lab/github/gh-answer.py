"""Runs in the page's VM as root. Stores an answer of hook=github, a JSON object on stdin, and
installs the `gh` that prints it. That `gh` has no login and no network: it knows only the commands
that the hook ran on the host.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

ANSWERS = Path("/srv/lab-gh-answers")
GH = Path("/usr/local/bin/gh")
SHIM = f"""#!/bin/sh
answer={ANSWERS}/$(printf '%s\\0' "$@" | sha256sum | cut -c1-64)
if ! [ -d "$answer" ]; then
  echo "hook=github ran no such command: gh $*" >&2
  exit 127
fi
cat "$answer/err" >&2
cat "$answer/out"
exit "$(cat "$answer/code")"
"""

# The page's accounts read the answers.
os.umask(0o022)
answer = json.load(sys.stdin)
key = hashlib.sha256("".join(f"{word}\0" for word in answer["words"]).encode()).hexdigest()
directory = ANSWERS / key
directory.mkdir(parents=True, exist_ok=True)
for name in ("out", "err", "code"):
    (directory / name).write_text(str(answer[name]))

GH.write_text(SHIM)
GH.chmod(0o755)
