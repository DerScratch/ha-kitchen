"""Print the version or the notes from RELEASE.md. Used by the release workflow.

Usage: read_release.py version|notes FILE
"""

import re
import sys
from pathlib import Path


def read_release(text: str) -> tuple[str, str]:
    title, _, notes = text.replace("\r\n", "\n").partition("\n")
    match = re.fullmatch(r"# (\d+\.\d+\.\d+)", title.rstrip())
    if not match:
        raise SystemExit(f"The first line must look like '# 1.2.3', not '{title}'")
    if not notes.strip():
        raise SystemExit(f"Release {match[1]} has no notes")
    return match[1], notes.strip()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("version", "notes"):
        raise SystemExit(__doc__)
    version, notes = read_release(Path(sys.argv[2]).read_text())
    print(version if sys.argv[1] == "version" else notes)
