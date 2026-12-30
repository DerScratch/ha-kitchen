import re
from pathlib import Path

import pytest

from read_release import read_release
from set_version import parse

ROOT = Path(__file__).parent.parent


def test_reads_version_and_notes():
    assert read_release("# 1.2.3\r\n\r\n- One\r\n- Two\r\n") == ("1.2.3", "- One\n- Two")


@pytest.mark.parametrize(
    "text", ["", "- One\n", "# v1.2.3\n\n- One\n", "# 1.2\n\n- One\n", "# 1.2.3\n\n"]
)
def test_rejects_malformed_releases(text):
    with pytest.raises(SystemExit):
        read_release(text)


def test_release_file_can_be_published():
    """Merging RELEASE.md publishes it, so mistakes must show up in the pull request."""
    version, _ = read_release((ROOT / "RELEASE.md").read_text())
    config = (ROOT / "kitchen" / "config.yaml").read_text()
    current = re.search(r'^version: "(.+)"$', config, re.MULTILINE)[1]
    assert parse(version) >= parse(current)
