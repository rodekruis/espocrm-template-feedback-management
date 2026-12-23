#!/usr/bin/env python3
"""Update extension/ from an EspoCRM Entity Manager export.

Skips test entities (CTEST*) and leftovers of deleted entities. Keeps what the export
never contains but this repo owns: client handlers, Jobs, metadata/app, .htaccess and
the supported EspoCRM versions in manifest.json.

Usage: sync-export.py path/to/custom-x.y.z.zip
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

EXTENSION = Path(__file__).resolve().parents[1] / "extension"
MODULE = "files/custom/Espo/Modules/Custom/"
REPO_OWNED = ("Jobs/", "Resources/metadata/app/")
CUSTOM_ENTITY = re.compile(r"C[A-Z][A-Za-z0-9]*")


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=4) + "\n").encode("utf-8")


def _without(translation: dict, excluded: set[str]) -> dict:
    names = excluded | {f"Create {entity}" for entity in excluded}
    return {
        section: {key: value for key, value in entries.items() if key not in names}
        if isinstance(entries, dict)
        else entries
        for section, entries in translation.items()
    }


def sync(export: Path, extension: Path = EXTENSION) -> list[str]:
    """Return the entities that were left out."""
    with ZipFile(export) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        files = {
            name.removeprefix(MODULE): archive.read(name)
            for name in archive.namelist()
            if name.startswith(MODULE) and not name.endswith("/")
        }
    if not files or any(
        ".." in PurePosixPath(name).parts or "\\" in name for name in files
    ):
        raise ValueError(f"Not a valid export of the Custom module: {export}")

    scopes = {
        PurePosixPath(name).stem
        for name in files
        if name.startswith("Resources/metadata/scopes/")
    }

    def entity(name: str) -> str | None:
        for part in (PurePosixPath(name).stem, PurePosixPath(name).parent.name):
            if CUSTOM_ENTITY.fullmatch(part):
                return part
        return None

    excluded = {
        found
        for name in files
        if (found := entity(name))
        and (found.startswith("CTEST") or found not in scopes)
    }
    kept = {}
    for name, data in files.items():
        if entity(name) in excluded:
            continue
        if name.endswith("/Global.json"):
            data = _json_bytes(_without(json.loads(data), excluded))
        kept[name] = data

    root = extension / MODULE
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_file() and name not in kept and not name.startswith(REPO_OWNED):
            path.unlink()
    for name, data in kept.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    path = extension / "manifest.json"
    current = json.loads(path.read_text(encoding="utf-8"))
    current.update({key: manifest[key] for key in ("version", "releaseDate")})
    path.write_bytes(_json_bytes(current))
    return sorted(excluded)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print("Left out:", ", ".join(sync(Path(sys.argv[1]))) or "nothing")
    print("Now review the diff: this repository is public.")
