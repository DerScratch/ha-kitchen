"""Set the app version and add its changelog entry. Used by the release workflow.

Usage: set_version.py VERSION   (release notes are read from standard input)
"""

import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).parent.parent / "kitchen"
VERSION = r"(\d+)\.(\d+)\.(\d+)"
CHANGELOG_TITLE = "# Changelog\n"


def parse(version: str) -> tuple[int, ...]:
    match = re.fullmatch(VERSION, version)
    if not match:
        raise SystemExit(f"'{version}' is not a version like 1.2.3")
    return tuple(int(part) for part in match.groups())


def set_version(app_dir: Path, version: str, notes: str) -> None:
    config_path = app_dir / "config.yaml"
    config = config_path.read_text()
    match = re.search(rf'^version: "({VERSION})"$', config, re.MULTILINE)
    if not match:
        raise SystemExit(f"No version found in {config_path}")

    current = match[1]
    if parse(version) == parse(current):
        return  # The workflow was run again for the same release.
    if parse(version) < parse(current):
        raise SystemExit(f"{version} is older than the current version {current}")

    config_path.write_text(config[: match.start(1)] + version + config[match.end(1) :])

    changelog_path = app_dir / "CHANGELOG.md"
    entries = changelog_path.read_text().removeprefix(CHANGELOG_TITLE).strip()
    notes = notes.replace("\r\n", "\n").strip() or "No release notes."
    changelog = f"{CHANGELOG_TITLE}\n## {version}\n\n{notes}\n"
    if entries:
        changelog += f"\n{entries}\n"
    changelog_path.write_text(changelog)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    set_version(APP_DIR, sys.argv[1], sys.stdin.read())
