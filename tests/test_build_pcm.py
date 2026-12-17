"""Tests for tools/build_pcm.py (docs/SPEC.md, section 13)."""

import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

import build_pcm

SCHEMA_DIR = os.environ.get("KICAD_SCHEMA_DIR")
needs_schemas = pytest.mark.skipif(not SCHEMA_DIR, reason="set KICAD_SCHEMA_DIR to the KiCad schema folder")

BASE_URL = "https://example.invalid/pcm"


@pytest.fixture
def package_dir(tmp_path):
    copy = tmp_path / "package"
    shutil.copytree(build_pcm.PACKAGE_DIR, copy,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return copy


def set_version(package_dir: Path, version: str) -> None:
    path = package_dir / "metadata.json"
    metadata = json.loads(path.read_text())
    metadata["versions"][0]["version"] = version
    path.write_text(json.dumps(metadata))
    init = package_dir / "plugins" / "boardsurvey" / "__init__.py"
    init.write_text(f'__version__ = "{version}"\n')


def test_repository_package_is_valid():
    assert build_pcm.validate(build_pcm.PACKAGE_DIR) == []


@needs_schemas
def test_repository_package_matches_kicad_schemas():
    assert build_pcm.validate(build_pcm.PACKAGE_DIR, Path(SCHEMA_DIR)) == []


def test_validate_detects_version_mismatch(package_dir):
    (package_dir / "plugins" / "boardsurvey" / "__init__.py").write_text('__version__ = "9.9.9"\n')
    errors = build_pcm.validate(package_dir)
    assert any("__version__" in e for e in errors)


def test_validate_detects_wrong_tag(package_dir):
    errors = build_pcm.validate(package_dir, expect_version="99.0.0")
    assert any("release tag" in e for e in errors)


def test_validate_rejects_wxpython_requirement(package_dir):
    with (package_dir / "plugins" / "requirements.txt").open("a") as f:
        f.write("wxPython>=4.2\n")
    assert any("wxPython" in e for e in build_pcm.validate(package_dir))


def test_validate_detects_missing_icon(package_dir):
    (package_dir / "plugins" / "icons" / "boardsurvey-dark-24.png").unlink()
    assert any("boardsurvey-dark-24.png" in e for e in build_pcm.validate(package_dir))


def test_package_layout(package_dir, tmp_path):
    archive = build_pcm.build_package(package_dir, tmp_path / "dist")
    assert archive.name.startswith("boardsurvey-") and archive.name.endswith(".zip")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        metadata = json.loads(z.read("metadata.json"))
    assert "metadata.json" in names
    assert "plugins/plugin.json" in names
    assert "plugins/main.py" in names
    assert "plugins/requirements.txt" in names
    assert "plugins/boardsurvey/__init__.py" in names
    assert "resources/icon.png" in names
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
    # Every entry except metadata.json must be in a folder that KiCad extracts.
    assert all(n == "metadata.json" or n.split("/")[0] in ("plugins", "resources") for n in names)
    assert "$schema" not in metadata
    assert len(metadata["versions"]) == 1


def test_package_is_reproducible(package_dir, tmp_path):
    first = build_pcm.build_package(package_dir, tmp_path / "a").read_bytes()
    second = build_pcm.build_package(package_dir, tmp_path / "b").read_bytes()
    assert first == second


def test_repository_files(package_dir, tmp_path):
    archive = build_pcm.build_package(package_dir, tmp_path / "dist")
    site = tmp_path / "site"
    build_pcm.build_repository(site, archive, f"{BASE_URL}/{archive.name}", BASE_URL + "/", now=1_800_000_000)

    repository = json.loads((site / "repository.json").read_text())
    packages_data = (site / "packages.json").read_bytes()
    resources_data = (site / "resources.zip").read_bytes()

    assert repository["packages"]["url"] == f"{BASE_URL}/packages.json"
    assert repository["packages"]["sha256"] == hashlib.sha256(packages_data).hexdigest()
    assert repository["resources"]["sha256"] == hashlib.sha256(resources_data).hexdigest()
    assert repository["packages"]["update_timestamp"] == 1_800_000_000
    assert repository["packages"]["update_time_utc"] == "2027-01-15 08:00:00"

    (package,) = json.loads(packages_data)["packages"]
    (version,) = package["versions"]
    data = archive.read_bytes()
    assert version["download_url"] == f"{BASE_URL}/{archive.name}"
    assert version["download_sha256"] == hashlib.sha256(data).hexdigest()
    assert version["download_size"] == len(data)
    assert version["install_size"] > 0
    assert version["runtime"] == "ipc"

    with zipfile.ZipFile(site / "resources.zip") as z:
        assert z.namelist() == [f"{package['identifier']}/icon.png"]


def test_repository_keeps_old_versions(package_dir, tmp_path):
    site = tmp_path / "site"
    first = build_pcm.build_package(package_dir, tmp_path / "dist")
    build_pcm.build_repository(site, first, f"{BASE_URL}/{first.name}", BASE_URL, now=1_800_000_000)
    first_repository = json.loads((site / "repository.json").read_text())

    old_version = json.loads((package_dir / "metadata.json").read_text())["versions"][0]["version"]
    set_version(package_dir, "99.0.0")
    second = build_pcm.build_package(package_dir, tmp_path / "dist")
    build_pcm.build_repository(site, second, f"{BASE_URL}/{second.name}", BASE_URL, now=1_800_000_100)

    repository = json.loads((site / "repository.json").read_text())
    (package,) = json.loads((site / "packages.json").read_text())["packages"]
    assert [v["version"] for v in package["versions"]] == ["99.0.0", old_version]
    # KiCad downloads packages.json again only when its timestamp changes.
    assert repository["packages"]["update_timestamp"] == 1_800_000_100
    # The icon did not change, so the resources timestamp stays the same.
    assert repository["resources"] == first_repository["resources"]


def test_repository_replaces_same_version(package_dir, tmp_path):
    site = tmp_path / "site"
    archive = build_pcm.build_package(package_dir, tmp_path / "dist")
    build_pcm.build_repository(site, archive, f"{BASE_URL}/one.zip", BASE_URL, now=1)
    build_pcm.build_repository(site, archive, f"{BASE_URL}/two.zip", BASE_URL, now=2)
    (package,) = json.loads((site / "packages.json").read_text())["packages"]
    assert [v["download_url"] for v in package["versions"]] == [f"{BASE_URL}/two.zip"]


def test_repository_rejects_file_urls(package_dir, tmp_path):
    archive = build_pcm.build_package(package_dir, tmp_path / "dist")
    with pytest.raises(build_pcm.BuildError, match="http or https"):
        build_pcm.build_repository(tmp_path / "site", archive, archive.as_uri(), BASE_URL)


@needs_schemas
def test_repository_files_match_kicad_schema(package_dir, tmp_path):
    archive = build_pcm.build_package(package_dir, tmp_path / "dist")
    site = tmp_path / "site"
    build_pcm.build_repository(site, archive, f"{BASE_URL}/{archive.name}", BASE_URL)
    assert build_pcm.validate_repository_schema(Path(SCHEMA_DIR), site) == []
