#!/usr/bin/env python3
"""Build the KiCad PCM package archive and the PCM repository files.

Commands:

  validate     Examine the files in package/ for errors.
  package      Make the package archive dist/<name>-<version>.zip.
  repository   Add a package archive to a PCM repository folder. This writes
               packages.json, resources.zip, and repository.json.
  serve        Make a package and a repository, then serve them on
               http://127.0.0.1:<port>/ for a test in KiCad before a release.
  fetch-schemas
               Download the KiCad JSON schemas that "validate --schema-dir" uses.

The tool uses only the Python standard library. "validate --schema-dir" also
uses the jsonschema package to validate against the official KiCad schemas.

Refer to docs/SPEC.md, section 13, and to the "Release" section of README.md.
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import io
import json
import re
import shutil
import struct
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from functools import partial
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = ROOT / "package"
DIST_DIR = ROOT / "dist"

REPOSITORY_NAME = "boardsurvey"
REPOSITORY_SCHEMA = "https://go.kicad.org/pcm/schemas/v1#/definitions/Repository"

# Patterns from the KiCad schemas (pcm.v1.schema.json and api.v1.schema.json).
PCM_IDENTIFIER = re.compile(r"^[a-zA-Z][-a-zA-Z0-9.]{0,98}[a-zA-Z0-9]$")
API_IDENTIFIER = re.compile(r"^[a-zA-Z][-_a-zA-Z0-9.]{0,98}[a-zA-Z0-9]$")
VERSION = re.compile(r"^\d{1,4}(\.\d{1,4}(\.\d{1,6})?)?$")
STATUSES = ("stable", "testing", "development", "deprecated")
URL = re.compile(r"^https?://[^\s/$.?#].[^\s]*$")

# Folders of the archive that KiCad extracts. KiCad ignores other files,
# except metadata.json in the archive root.
ARCHIVE_DIRS = ("plugins", "resources")
EXCLUDED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}

# A fixed time for all archive entries makes the archive reproducible.
ZIP_DATE_TIME = (2000, 1, 1, 0, 0, 0)

PACKAGE_ICON_SIZE = (64, 64)

# KiCad source files of the schemas. The default ref is the oldest supported
# KiCad branch (docs/SPEC.md, GEN-1).
SCHEMA_URL = "https://gitlab.com/kicad/code/kicad/-/raw/{ref}/{path}"
SCHEMA_PATHS = {
    "pcm.v1.schema.json": "kicad/pcm/schemas/pcm.v1.schema.json",
    "api.v1.schema.json": "api/schemas/api.v1.schema.json",
}


class BuildError(Exception):
    pass


# --------------------------------------------------------------------------
# Common helpers
# --------------------------------------------------------------------------


def read_json(path: Path) -> dict:
    try:
        with path.open(encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError as exc:
        raise BuildError(f"{path}: file not found") from exc
    except json.JSONDecodeError as exc:
        raise BuildError(f"{path}: invalid JSON: {exc}") from exc


def json_bytes(data: dict) -> bytes:
    return (json.dumps(data, indent=4, ensure_ascii=False) + "\n").encode("utf-8")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version_key(version: dict) -> tuple:
    numbers = tuple(int(part) for part in version["version"].split("."))
    numbers += (0,) * (3 - len(numbers))
    return (version.get("version_epoch", 0),) + numbers


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as f:
        header = f.read(24)
    if header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise BuildError(f"{path}: not a PNG file")
    return struct.unpack(">II", header[16:24])


def package_version(metadata: dict) -> str:
    return metadata["versions"][0]["version"]


def archive_files(package_dir: Path) -> list[tuple[str, Path]]:
    """Return (archive name, file path) for each file of the package, sorted."""
    files = [("metadata.json", package_dir / "metadata.json")]
    for folder in ARCHIVE_DIRS:
        for path in sorted((package_dir / folder).rglob("*")):
            relative = path.relative_to(package_dir)
            if not path.is_file():
                continue
            if any(part in EXCLUDED_NAMES or part.startswith(".") for part in relative.parts):
                continue
            if path.suffix in EXCLUDED_SUFFIXES:
                continue
            files.append((PurePosixPath(*relative.parts).as_posix(), path))
    return sorted(files)


def write_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Return a reproducible ZIP archive with the given (name, data) entries."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 3  # Unix, so that the permission bits are used.
            archive.writestr(info, data)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------


def validate(package_dir: Path, schema_dir: Path | None = None,
             expect_version: str | None = None) -> list[str]:
    """Return a list of problems. An empty list means that the package is correct."""
    errors: list[str] = []
    metadata_path = package_dir / "metadata.json"
    plugins_dir = package_dir / "plugins"
    plugin_path = plugins_dir / "plugin.json"

    try:
        metadata = read_json(metadata_path)
        plugin = read_json(plugin_path)
    except BuildError as exc:
        return [str(exc)]

    # metadata.json
    for key in ("name", "description", "description_full", "identifier", "type",
                "author", "license", "resources", "versions"):
        if key not in metadata:
            errors.append(f"metadata.json: '{key}' is missing")
    identifier = metadata.get("identifier", "")
    if not PCM_IDENTIFIER.match(identifier):
        errors.append(f"metadata.json: identifier '{identifier}' does not match the PCM pattern")
    if metadata.get("type") != "plugin":
        errors.append("metadata.json: type must be 'plugin'")
    versions = metadata.get("versions", [])
    if len(versions) != 1:
        errors.append("metadata.json: 'versions' must have exactly one entry (the version to build)")
    version = ""
    if versions:
        entry = versions[0]
        version = entry.get("version", "")
        if not VERSION.match(version):
            errors.append(f"metadata.json: version '{version}' must be major[.minor[.patch]]")
        if entry.get("status") not in STATUSES:
            errors.append(f"metadata.json: status must be one of {', '.join(STATUSES)}")
        if "kicad_version" not in entry:
            errors.append("metadata.json: 'kicad_version' is missing")
        if entry.get("runtime") != "ipc":
            errors.append("metadata.json: runtime must be 'ipc' (docs/SPEC.md, GEN-2)")
        for key in ("download_url", "download_sha256", "download_size", "install_size"):
            if key in entry:
                errors.append(f"metadata.json: remove '{key}'; the repository command adds it")
    if expect_version is not None and version != expect_version:
        errors.append(f"metadata.json: version is '{version}', but the release tag "
                      f"needs '{expect_version}'")

    # plugin.json
    for key in ("identifier", "name", "description", "runtime", "actions"):
        if key not in plugin:
            errors.append(f"plugin.json: '{key}' is missing")
    if not API_IDENTIFIER.match(plugin.get("identifier", "")):
        errors.append("plugin.json: identifier does not match the API pattern")
    if plugin.get("runtime", {}).get("type") != "python":
        errors.append("plugin.json: runtime.type must be 'python'")
    actions = plugin.get("actions", [])
    if not actions:
        errors.append("plugin.json: at least one action is necessary")
    for action in actions:
        label = f"plugin.json: action '{action.get('identifier', '?')}'"
        entrypoint = action.get("entrypoint")
        if not entrypoint or not (plugins_dir / entrypoint).is_file():
            errors.append(f"{label}: entrypoint '{entrypoint}' is not a file in plugins/")
        for key in ("icons-light", "icons-dark"):
            for icon in action.get(key, []):
                if not (plugins_dir / icon).is_file():
                    errors.append(f"{label}: icon '{icon}' is not a file in plugins/")

    # requirements.txt: KiCad needs it for a Python plugin.
    requirements = plugins_dir / "requirements.txt"
    if not requirements.is_file():
        errors.append("plugins/requirements.txt is missing; KiCad needs it for a Python plugin")
    else:
        for line in requirements.read_text(encoding="utf-8").splitlines():
            if re.match(r"^\s*wxpython\b", line, re.IGNORECASE):
                errors.append("plugins/requirements.txt: do not list wxPython (docs/SPEC.md, GEN-6)")

    # Package icon
    icon = package_dir / "resources" / "icon.png"
    if not icon.is_file():
        errors.append("resources/icon.png is missing")
    else:
        try:
            size = png_size(icon)
            if size != PACKAGE_ICON_SIZE:
                errors.append(f"resources/icon.png is {size[0]}x{size[1]}; it must be 64x64")
        except BuildError as exc:
            errors.append(str(exc))

    # Version of the Python package
    init = plugins_dir / "boardsurvey" / "__init__.py"
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']',
                      init.read_text(encoding="utf-8") if init.is_file() else "", re.MULTILINE)
    if not match:
        errors.append("plugins/boardsurvey/__init__.py: __version__ is missing")
    elif match.group(1) != version:
        errors.append(f"plugins/boardsurvey/__init__.py: __version__ is '{match.group(1)}', "
                      f"but metadata.json has '{version}'")

    if schema_dir is not None:
        errors += validate_schemas(schema_dir, metadata, plugin)

    return errors


def validate_schemas(schema_dir: Path, metadata: dict, plugin: dict) -> list[str]:
    try:
        import jsonschema
    except ImportError:
        return ["--schema-dir needs the jsonschema package (pip install jsonschema)"]

    errors = []
    for schema_name, document, label in (
        ("pcm.v1.schema.json", metadata, "metadata.json"),
        ("api.v1.schema.json", plugin, "plugin.json"),
    ):
        schema = read_json(schema_dir / schema_name)
        validator = jsonschema.Draft7Validator(schema)
        for error in validator.iter_errors(document):
            where = "/".join(str(p) for p in error.absolute_path) or "(root)"
            errors.append(f"{label}: {where}: {error.message} ({schema_name})")
    return errors


def validate_repository_schema(schema_dir: Path, site_dir: Path) -> list[str]:
    """Validate packages.json and repository.json against the PCM schema."""
    try:
        import jsonschema
    except ImportError:
        return ["--schema-dir needs the jsonschema package (pip install jsonschema)"]

    schema = read_json(schema_dir / "pcm.v1.schema.json")
    errors = []
    for name, definition in (("packages.json", "PackageArray"),
                             ("repository.json", "Repository")):
        sub_schema = dict(schema, **{"$ref": f"#/definitions/{definition}"})
        validator = jsonschema.Draft7Validator(sub_schema)
        for error in validator.iter_errors(read_json(site_dir / name)):
            where = "/".join(str(p) for p in error.absolute_path) or "(root)"
            errors.append(f"{name}: {where}: {error.message}")
    return errors


# --------------------------------------------------------------------------
# package
# --------------------------------------------------------------------------


def build_package(package_dir: Path, out_dir: Path) -> Path:
    errors = validate(package_dir)
    if errors:
        raise BuildError("The package has errors:\n  " + "\n  ".join(errors))

    metadata = read_json(package_dir / "metadata.json")
    entries = [(name, path.read_bytes()) for name, path in archive_files(package_dir)]
    # Remove the "$schema" key. Only editors use it.
    metadata.pop("$schema", None)
    entries = [(n, json_bytes(metadata) if n == "metadata.json" else d) for n, d in entries]

    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{metadata['name']}-{package_version(metadata)}.zip"
    archive.write_bytes(write_zip(entries))
    return archive


# --------------------------------------------------------------------------
# repository
# --------------------------------------------------------------------------


def read_archive(archive_path: Path) -> tuple[dict, dict, bytes | None]:
    """Return (metadata, version entry with download fields, package icon) for an archive."""
    data = archive_path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        try:
            metadata = json.loads(archive.read("metadata.json"))
        except KeyError as exc:
            raise BuildError(f"{archive_path}: metadata.json is not in the archive root") from exc
        install_size = sum(info.file_size for info in archive.infolist()
                           if info.filename.split("/", 1)[0] in ARCHIVE_DIRS)
        try:
            icon = archive.read("resources/icon.png")
        except KeyError:
            icon = None

    version = dict(metadata["versions"][0])
    version.update(
        download_sha256=sha256_of(data),
        download_size=len(data),
        install_size=install_size,
    )
    return metadata, version, icon


def resource_reference(url: str, data: bytes, previous: dict | None, now: int) -> dict:
    """Return a repository.json resource entry. Keep the old time if the data did not change."""
    digest = sha256_of(data)
    if previous and previous.get("sha256") == digest and "update_timestamp" in previous:
        timestamp = previous["update_timestamp"]
    else:
        timestamp = now
    return {
        "url": url,
        "sha256": digest,
        "update_timestamp": timestamp,
        "update_time_utc": datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }


def build_repository(site_dir: Path, archive_path: Path, download_url: str, base_url: str,
                     now: int | None = None, name: str = REPOSITORY_NAME) -> None:
    for url in (download_url, base_url):
        if not URL.match(url):
            raise BuildError(f"'{url}' is not an http or https URL; KiCad downloads only these")
    base_url = base_url.rstrip("/")
    now = int(time.time()) if now is None else now

    metadata, version, icon = read_archive(archive_path)
    version["download_url"] = download_url
    identifier = metadata["identifier"]

    site_dir.mkdir(parents=True, exist_ok=True)
    packages_path = site_dir / "packages.json"
    resources_path = site_dir / "resources.zip"
    repository_path = site_dir / "repository.json"

    # packages.json: keep the old versions and the other packages.
    packages = read_json(packages_path)["packages"] if packages_path.exists() else []
    previous = next((p for p in packages if p.get("identifier") == identifier), None)
    old_versions = [v for v in (previous or {}).get("versions", [])
                    if v.get("version") != version["version"]]
    package = {k: v for k, v in metadata.items() if k != "$schema"}
    package["versions"] = sorted([version] + old_versions, key=version_key, reverse=True)
    packages = [p for p in packages if p.get("identifier") != identifier] + [package]
    packages.sort(key=lambda p: p["identifier"])
    packages_data = json_bytes({"packages": packages})
    packages_path.write_bytes(packages_data)

    # resources.zip: <identifier>/icon.png for each package.
    icons: dict[str, bytes] = {}
    if resources_path.exists():
        with zipfile.ZipFile(resources_path) as old:
            icons = {n: old.read(n) for n in old.namelist() if n.endswith("/icon.png")}
    if icon is not None:
        icons[f"{identifier}/icon.png"] = icon
    resources_data = write_zip(list(icons.items()))
    resources_path.write_bytes(resources_data)

    # repository.json
    old_repository = read_json(repository_path) if repository_path.exists() else {}
    repository = {
        "$schema": REPOSITORY_SCHEMA,
        "name": name,
        "maintainer": metadata.get("maintainer", metadata["author"]),
        "packages": resource_reference(f"{base_url}/packages.json", packages_data,
                                       old_repository.get("packages"), now),
        "resources": resource_reference(f"{base_url}/resources.zip", resources_data,
                                        old_repository.get("resources"), now),
    }
    repository_path.write_bytes(json_bytes(repository))

    (site_dir / "README.md").write_text(
        "# boardsurvey KiCad PCM repository\n\n"
        "The release workflow makes the files in this branch with `tools/build_pcm.py`. "
        "Do not edit them manually.\n\n"
        "To install boardsurvey, add this URL in the KiCad Plugin and Content Manager:\n\n"
        f"    {base_url}/repository.json\n",
        encoding="utf-8",
    )


# --------------------------------------------------------------------------
# serve
# --------------------------------------------------------------------------


def serve(package_dir: Path, site_dir: Path, port: int) -> None:
    if site_dir.exists():
        shutil.rmtree(site_dir)
    archive = build_package(package_dir, site_dir)
    base_url = f"http://127.0.0.1:{port}"
    build_repository(site_dir, archive, f"{base_url}/{archive.name}", base_url)

    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        print(f"Add this URL in the KiCad Plugin and Content Manager:\n\n"
              f"    {base_url}/repository.json\n\nPush Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def fetch_schemas(out_dir: Path, ref: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, path in SCHEMA_PATHS.items():
        url = SCHEMA_URL.format(ref=ref, path=path)
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        json.loads(data)  # Fail now if the download is not JSON.
        (out_dir / name).write_bytes(data)
        print(f"{out_dir / name}  <-  {url}")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--package-dir", type=Path, default=PACKAGE_DIR,
                        help="folder with metadata.json, plugins/ and resources/ (default: %(default)s)")
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("validate", help="examine package/ for errors")
    p.add_argument("--schema-dir", type=Path,
                   help="folder with pcm.v1.schema.json and api.v1.schema.json from KiCad")
    p.add_argument("--expect-version", help="fail if metadata.json has a different version")

    p = commands.add_parser("package", help="make the package archive")
    p.add_argument("--out", type=Path, default=DIST_DIR, help="output folder (default: %(default)s)")

    p = commands.add_parser("repository", help="add a package archive to a PCM repository folder")
    p.add_argument("--package", type=Path, required=True, help="package archive from the package command")
    p.add_argument("--site", type=Path, required=True, help="repository folder (existing files are updated)")
    p.add_argument("--download-url", required=True, help="URL where KiCad downloads the archive")
    p.add_argument("--base-url", required=True, help="URL of the repository folder")
    p.add_argument("--schema-dir", type=Path, help="validate the result against pcm.v1.schema.json")

    p = commands.add_parser("serve", help="serve a test repository on 127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--site", type=Path, default=ROOT / "build" / "pcm-local")

    p = commands.add_parser("fetch-schemas", help="download the KiCad JSON schemas")
    p.add_argument("--out", type=Path, default=ROOT / ".schemas", help="output folder (default: %(default)s)")
    p.add_argument("--ref", default="10.0", help="KiCad git branch or tag (default: %(default)s)")

    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            errors = validate(args.package_dir, args.schema_dir, args.expect_version)
            for error in errors:
                print(f"error: {error}", file=sys.stderr)
            if not errors:
                print("The package is correct.")
            return 1 if errors else 0

        if args.command == "package":
            archive = build_package(args.package_dir, args.out)
            data = archive.read_bytes()
            print(archive)
            print(f"sha256 {sha256_of(data)}  size {len(data)}", file=sys.stderr)
            return 0

        if args.command == "repository":
            build_repository(args.site, args.package, args.download_url, args.base_url)
            if args.schema_dir:
                errors = validate_repository_schema(args.schema_dir, args.site)
                for error in errors:
                    print(f"error: {error}", file=sys.stderr)
                if errors:
                    return 1
            print(f"{args.base_url.rstrip('/')}/repository.json")
            return 0

        if args.command == "serve":
            serve(args.package_dir, args.site, args.port)
            return 0

        if args.command == "fetch-schemas":
            fetch_schemas(args.out, args.ref)
            return 0
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
