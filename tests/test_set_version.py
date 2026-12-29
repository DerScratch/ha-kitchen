import pytest

from set_version import set_version


@pytest.fixture
def app_dir(tmp_path):
    (tmp_path / "config.yaml").write_text('name: Kitchen\nversion: "0.1.0"\nslug: kitchen\n')
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n\n## 0.1.0\n\nFirst.\n")
    return tmp_path


def test_sets_version_and_adds_changelog_entry(app_dir):
    set_version(app_dir, "0.10.0", "New\r\nthings\r\n")
    assert (app_dir / "config.yaml").read_text() == (
        'name: Kitchen\nversion: "0.10.0"\nslug: kitchen\n'
    )
    assert (app_dir / "CHANGELOG.md").read_text() == (
        "# Changelog\n\n## 0.10.0\n\nNew\nthings\n\n## 0.1.0\n\nFirst.\n"
    )


def test_same_version_changes_nothing(app_dir):
    before = (app_dir / "CHANGELOG.md").read_text()
    set_version(app_dir, "0.1.0", "Again")
    assert (app_dir / "CHANGELOG.md").read_text() == before


@pytest.mark.parametrize("version", ["0.0.9", "v0.2.0", "0.2", "0.2.0-beta"])
def test_rejects_older_and_malformed_versions(app_dir, version):
    with pytest.raises(SystemExit):
        set_version(app_dir, version, "")
