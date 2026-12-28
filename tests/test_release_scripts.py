import json
import os
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repository(tmp_path):
    for directory in ("scripts", "templates", "dist"):
        shutil.copytree(ROOT / directory, tmp_path / directory, ignore=shutil.ignore_patterns("__pycache__"))
    for doc in ("README.md", "FOR-US.md", "SECURITY.md", "STREAM.md"):
        shutil.copy2(ROOT / doc, tmp_path / doc)
    return tmp_path


def run_script(repository, script, *args, **env):
    return subprocess.run(
        ["bash", f"scripts/{script}.sh", *args],
        cwd=repository,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_new_template_escapes_name(repository):
    name = r'Audit Design: 12" and a \ Backslash'
    result = run_script(repository, "new-template", "audit-overlay", name)
    assert result.returncode == 0, result.stderr
    manifest = json.loads((repository / "templates/audit-overlay/manifest.json").read_text())
    assert manifest["name"] == name
    assert manifest["id"] == "audit-overlay"
    assert manifest["installType"] == "overlay"
    mac_launcher = repository / "templates/audit-overlay/install.command"
    subprocess.run(["bash", "-n", str(mac_launcher)], check=True)


def test_package_excludes_local_files(repository):
    template = repository / "templates/cozy-cabin-yeti"
    files = (
        "branding.user.json", "branding-override.json", ".env.local", "bridge/server.log",
        "bridge/server.pid", "bridge/.venv/bin/python", "venv/bin/python",
        "overlays/level-live.json", "work/local.txt", "overlays/.env",
    )
    for name in files:
        local = template / name
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text("local test fixture")

    result = run_script(repository, "package", template.name, OBS_PRIVATE_PATTERN_REGEX="")
    assert result.returncode == 0, result.stdout + result.stderr
    dist = repository / "dist"
    with ZipFile(dist / "cozy-cabin-yeti-v1.1.3.zip") as archive:
        assert set(files).isdisjoint(archive.namelist())
        assert {"overlays/orb.html", "bridge/orb-bridge.py"} <= set(archive.namelist())
    assert not list(dist.glob(".package.*"))


def test_package_keeps_previous_archive_on_validation_failure(repository):
    dist = repository / "dist"
    current = {path.name: path.read_bytes() for path in dist.glob("*.zip")}
    readme = (repository / "README.md").read_bytes()
    asset = repository / "templates/cozy-cabin-yeti/assets/notes.txt"
    asset.write_text("audit validation marker")
    result = run_script(
        repository, "package", "cozy-cabin-yeti", OBS_PRIVATE_PATTERN_REGEX="audit validation marker"
    )
    assert result.returncode == 1
    assert "FAIL: personal data in cozy-cabin-yeti-v1.1.3.zip" in result.stdout
    assert {path.name: path.read_bytes() for path in dist.iterdir()} == current
    assert (repository / "README.md").read_bytes() == readme


def test_package_only_prunes_old_versions_of_exact_template_slug(repository):
    template = repository / "templates/cozy-cabin-yeti"
    manifest_path = template / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    old_version = manifest["version"]
    manifest["version"] = "3.0.0"
    manifest_path.write_text(json.dumps(manifest))
    dist = repository / "dist"
    old_release = dist / f"{template.name}-v{old_version}.zip"
    sibling_release = dist / f"{template.name}-v2-v1.0.0.zip"
    contents = old_release.read_bytes()
    sibling_release.write_bytes(contents)

    result = run_script(repository, "package", template.name)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not old_release.exists()
    assert (dist / f"{template.name}-v3.0.0.zip").is_file()
    assert sibling_release.read_bytes() == contents


def test_readme_download_table_preserves_backslashes_in_display_name(repository):
    manifest_path = repository / "templates/cozy-cabin-yeti/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["name"] = r"North\Blue"
    manifest_path.write_text(json.dumps(manifest))

    result = run_script(repository, "generate-readme-downloads")

    assert result.returncode == 0, result.stdout + result.stderr
    assert r"| **North\Blue** |" in (repository / "README.md").read_text()
