#!/usr/bin/env python3
"""Build the separate packages in packages/ from the entities in extension/.

Each packages/<name>/ holds a manifest.json and a package.json (entities to include,
links to drop). packages/scripts/ is shared by every package. The ZIPs are reproducible:
unchanged input gives identical bytes.

Usage: build-packages.py [name ...]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "packages"
SCRIPTS = PACKAGES / "scripts"
EXTENSION = ROOT / "extension"
RESOURCES = Path("files/custom/Espo/Modules/Custom/Resources")
HANDLERS = Path("files/client/custom/src/handlers/select-related")
LANGUAGE = "en_US"
METADATA_TYPES = (
    "entityDefs",
    "clientDefs",
    "logicDefs",
    "formula",
    "scopes",
    "recordDefs",
    "aclDefs",
)
REQUIRED_METADATA = {"entityDefs", "clientDefs", "scopes"}
LIFECYCLE_SCRIPTS = {
    "BeforeInstall.php",
    "AfterInstall.php",
    "BeforeUninstall.php",
    "AfterUninstall.php",
    "Retention.php",
}
_CUSTOM_ENTITY = re.compile(r"C[A-Z][A-Za-z0-9]*")
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def _controller(module: str, entity: str) -> bytes:
    return (
        f"<?php\n\nnamespace Espo\\Modules\\{module}\\Controllers;\n\n"
        f"class {entity} extends \\Espo\\Core\\Templates\\Controllers\\Base\n{{\n}}\n"
    ).encode()


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _text(path: Path) -> bytes:
    """Same bytes on Windows and Linux checkouts, so the ZIP stays reproducible."""
    _check_path(path)
    return path.read_bytes().replace(b"\r\n", b"\n")


def _check_path(path: Path) -> None:
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink():
            raise ValueError(f"Symlinks are not allowed: {ancestor}")


def _files(root: Path) -> list[Path]:
    _check_path(root)
    if not root.is_dir():
        raise FileNotFoundError(root)
    result = []
    for path in sorted(root.rglob("*")):
        _check_path(path)
        if path.is_file():
            result.append(path)
        elif not path.is_dir():
            raise ValueError(f"Not a regular file or directory: {path}")
    return result


def _references(value: Any, names: set[str]) -> bool:
    if isinstance(value, str):
        return value in names
    if isinstance(value, list):
        return any(_references(item, names) for item in value)
    if isinstance(value, dict):
        return any(
            key in names
            or (
                key in {"name", "attribute", "field", "link"}
                and isinstance(item, str)
                and item in names
            )
            or (isinstance(item, (list, dict)) and _references(item, names))
            for key, item in value.items()
        )
    return False


def _clean(value: Any, removed: set[str], dependent: set[str]) -> Any:
    """Drop ``removed`` entries; null panel visibility rules that read ``dependent``."""
    if isinstance(value, list):
        return [
            _clean(item, removed, dependent)
            for item in value
            if not (
                (isinstance(item, str) and item in removed)
                or (
                    isinstance(item, dict)
                    and (
                        item.get("name") in removed
                        or item.get("attribute") in removed
                        or item.get("field") in removed
                    )
                )
            )
        ]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in removed:
                continue
            if key == "dynamicLogicVisible" and _references(item, dependent):
                result[key] = None
                continue
            cleaned = _clean(item, removed, dependent)
            if key == "rows" and isinstance(cleaned, list):
                cleaned = [row for row in cleaned if row != []]
            result[key] = cleaned
        return result
    return value


def _clean_dynamic(value: Any, removed: set[str]) -> Any:
    if not isinstance(value, dict):
        return value
    result = {}
    for group, entries in value.items():
        if not isinstance(entries, dict):
            result[group] = entries
            continue
        cleaned = {}
        for name, rules in entries.items():
            if name in removed:
                continue
            if isinstance(rules, dict):
                rules = {
                    action: rule
                    for action, rule in rules.items()
                    if not _references(rule, removed)
                }
            if rules:
                cleaned[name] = rules
        result[group] = cleaned
    return result


def _attributes(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {
            item
            for key, item in value.items()
            if key in {"attribute", "field"} and isinstance(item, str)
        } | set().union(*(_attributes(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_attributes(item) for item in value), set())
    return set()


def _validate_references(metadata: dict[str, Any], layouts: dict[str, Any]) -> None:
    entity = metadata["entityDefs"]
    fields = entity.get("fields", {})
    links = entity.get("links", {})
    attributes = set(fields) | {"id", "deleted"}
    panels = set(links) | {"stream", "default"}
    client = metadata["clientDefs"]
    for section in ("relationshipPanels", "sidePanels", "bottomPanels"):
        entries = client.get(section, {})
        if isinstance(entries, dict):
            panels.update(entries)
            for entries_by_mode in entries.values():
                if isinstance(entries_by_mode, list):
                    panels.update(
                        item["name"]
                        for item in entries_by_mode
                        if isinstance(item, dict) and isinstance(item.get("name"), str)
                    )
    for name in set(links) | set(fields):
        kind = fields.get(name, {}).get("type") or links.get(name, {}).get("type")
        if kind in {"linkMultiple", "hasMany", "manyMany"}:
            attributes.update(name + suffix for suffix in ("Ids", "Names", "Columns"))
        elif kind in {"link", "linkParent", "belongsTo", "belongsToParent", "hasOne"}:
            attributes.update(name + suffix for suffix in ("Id", "Name"))
            if kind in {"linkParent", "belongsToParent"}:
                attributes.add(name + "Type")

    def check(name: str, available: set[str], context: str) -> None:
        if name not in available:
            raise ValueError(f"Unknown reference {name!r} in {context}")

    def cells(value: Any, context: str, available: set[str]) -> None:
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    check(item, available, context)
                else:
                    cells(item, context, available)
        elif isinstance(value, dict):
            if "rows" in value:
                cells(value["rows"], context, attributes)
            elif "name" in value:
                check(value["name"], available, context)

    for name, layout in layouts.items():
        if name.startswith("sidePanels") or name.startswith("bottomPanels"):
            available = panels
            if isinstance(layout, dict):
                for panel in layout:
                    if panel != "_delimiter_":
                        check(panel, available, name)
        else:
            available = (
                set(links) | {"stream"} if name == "relationships" else attributes
            )
        cells(layout, name, available)
        for attribute in _attributes(layout):
            check(attribute, attributes, name)
    for category in ("clientDefs", "logicDefs"):
        dynamic = metadata.get(category, {}).get("dynamicLogic", {})
        for name in dynamic.get("fields", {}):
            check(name, attributes, f"{category}.dynamicLogic.fields")
        for name in dynamic.get("panels", {}):
            check(name, panels, f"{category}.dynamicLogic.panels")
        for attribute in _attributes(metadata.get(category, {})):
            check(attribute, attributes, f"{category}.dynamicLogic")
    for name in metadata.get("logicDefs", {}).get("fields", {}):
        check(name, attributes, "logicDefs.fields")


def _package_config(package: Path) -> dict[str, Any]:
    _check_path(package / "package.json")
    config = _read_json(package / "package.json")
    if not isinstance(config, dict):
        raise ValueError("package.json must contain an object")
    if not _IDENTIFIER.fullmatch(str(config.get("module"))):
        raise ValueError("package.json requires a module name")
    if not re.fullmatch(r"[a-z0-9-]+\.zip", str(config.get("output"))):
        raise ValueError("package.json requires an output ZIP file name")
    if not re.fullmatch(r"data/[a-z0-9-]+\.json", str(config.get("retention"))):
        raise ValueError("package.json requires a data/*.json retention path")
    entities = config.get("entities")
    if not isinstance(entities, dict) or not entities:
        raise ValueError("package.json requires entities")
    for entity, settings in entities.items():
        if not _CUSTOM_ENTITY.fullmatch(entity) or not isinstance(settings, dict):
            raise ValueError(f"Invalid entity in package.json: {entity!r}")
        if not all(isinstance(link, str) for link in settings.get("removedLinks", [])):
            raise ValueError(f"removedLinks of {entity} must be strings")
        for items in settings.get("removedLayoutItems", {}).values():
            if not all(isinstance(item, str) for item in items):
                raise ValueError(f"removedLayoutItems of {entity} must be strings")
    client = config.get("client")
    if client is not None and not (
        isinstance(client, dict)
        and re.fullmatch(
            r"client/custom/src/[a-z0-9/-]+[a-z0-9]", str(client.get("directory"))
        )
        and isinstance(client.get("prefix"), str)
        and client["prefix"].startswith("custom:")
        and client["prefix"].endswith("/")
        and isinstance(client.get("handlers"), dict)
        and client["handlers"]
        and all(
            re.fullmatch(r"[A-Za-z0-9-]+", str(name))
            for pair in client["handlers"].items()
            for name in pair
        )
    ):
        raise ValueError(
            "package.json client needs a client/custom/src directory, prefix and handlers"
        )
    return config


def _entity_payload(
    source: Path, entity: str, settings: dict[str, Any], module: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    links_removed = set(settings.get("removedLinks", []))
    removed = links_removed | {
        link + suffix for link in links_removed for suffix in ("Ids", "Names")
    }
    metadata = {}
    for category in METADATA_TYPES:
        path = source / "metadata" / category / f"{entity}.json"
        if category in REQUIRED_METADATA or path.exists():
            metadata[category] = _read_json(path)
    layouts = {
        path.stem: _read_json(path)
        for path in _files(source / "layouts" / entity)
        if path.suffix == ".json"
    }
    if not layouts:
        raise ValueError(f"No {entity} layouts found")
    removed_panels = set()
    for category in ("clientDefs", "logicDefs"):
        dynamic = metadata.get(category, {}).get("dynamicLogic", {})
        for name, rules in dynamic.get("panels", {}).items():
            if _references(rules, removed):
                removed_panels.add(name)
    original = metadata
    metadata = {category: dict(value) for category, value in original.items()}
    for category in ("entityDefs", "clientDefs", "logicDefs"):
        for section in ("fields", "links"):
            entries = metadata.get(category, {}).get(section)
            if isinstance(entries, dict):
                metadata[category][section] = {
                    name: definition
                    for name, definition in entries.items()
                    if name not in removed
                }
    client = metadata["clientDefs"]
    for section in ("bottomPanels", "sidePanels", "relationshipPanels"):
        if section in client:
            client[section] = _clean(client[section], removed | removed_panels, removed)
    raw_client = original["clientDefs"]
    if "filterList" in raw_client:
        client["filterList"] = [
            item for item in raw_client["filterList"] if not _references(item, removed)
        ]
    for category in ("clientDefs", "logicDefs"):
        if "dynamicLogic" in metadata.get(category, {}):
            metadata[category]["dynamicLogic"] = _clean_dynamic(
                original[category]["dynamicLogic"],
                removed,
            )
            panels = metadata[category]["dynamicLogic"].get("panels")
            if isinstance(panels, dict):
                metadata[category]["dynamicLogic"]["panels"] = {
                    name: rules
                    for name, rules in panels.items()
                    if name not in removed_panels
                }
    if "fields" in original.get("logicDefs", {}):
        metadata["logicDefs"]["fields"] = _clean_dynamic(
            {"fields": original["logicDefs"]["fields"]}, removed
        )["fields"]
    if metadata["scopes"].get("module") == "Custom":
        metadata["scopes"]["module"] = module
    layout_items = settings.get("removedLayoutItems", {})
    layouts = {
        name: _clean(
            value,
            removed
            | (
                removed_panels
                if name == "relationships"
                or name.startswith(("sidePanels", "bottomPanels"))
                else set()
            )
            | set(layout_items.get(name, [])),
            removed,
        )
        for name, value in layouts.items()
    }
    _validate_references(metadata, layouts)
    return metadata, layouts


def _validate_links(metadata: dict[str, dict[str, Any]]) -> None:
    """Every kept link must stay inside the package or point at a core entity."""
    for entity, categories in metadata.items():
        for name, link in categories["entityDefs"].get("links", {}).items():
            target = link.get("entity")
            if not isinstance(target, str):
                continue
            if target in metadata:
                foreign = link.get("foreign")
                if foreign and foreign not in metadata[target]["entityDefs"].get(
                    "links", {}
                ):
                    raise ValueError(
                        f"{entity}.{name} needs missing link {target}.{foreign}"
                    )
            elif _CUSTOM_ENTITY.fullmatch(target):
                raise ValueError(
                    f"{entity}.{name} depends on {target}, which is not packaged"
                )


def _global_translation(path: Path, entities: set[str]) -> dict[str, Any]:
    """Keep only this package's labels, so installing it renames nothing else."""
    allowed = entities | {f"Create {entity}" for entity in entities}
    result = {}
    for section, entries in _read_json(path).items():
        if isinstance(entries, dict):
            kept = {key: value for key, value in entries.items() if key in allowed}
            if kept:
                result[section] = kept
    return result


def _handler(path: Path, prefix: str, name: str) -> bytes:
    """Rename the module: each package owns its handlers, so removal is safe."""
    original = f"custom:handlers/select-related/{path.stem}'".encode()
    data = _text(path)
    if data.count(original) != 1:
        raise ValueError(f"Handler does not define its own module name: {path}")
    return data.replace(original, f"{prefix}{name}'".encode())


def _payload(
    package: Path, extension: Path, scripts_root: Path
) -> tuple[dict[str, bytes], str]:
    source = extension / RESOURCES
    _files(source)
    config = _package_config(package)
    manifest = _text(package / "manifest.json")
    manifest_data = json.loads(manifest)
    if not isinstance(manifest_data, dict):
        raise ValueError("manifest.json must contain an object")
    for key in ("name", "version"):
        if (
            not isinstance(manifest_data.get(key), str)
            or not manifest_data[key].strip()
        ):
            raise ValueError(f"manifest.json requires a nonempty {key!r} string")
    module = config["module"]
    prefix = f"files/custom/Espo/Modules/{module}"
    entities = config["entities"]
    built = {
        entity: _entity_payload(source, entity, settings, module)
        for entity, settings in entities.items()
    }
    _validate_links({entity: metadata for entity, (metadata, _) in built.items()})
    payload = {
        "manifest.json": manifest,
        f"{prefix}/Resources/module.json": _json_bytes({"order": 20}),
    }
    for entity, (metadata, layouts) in built.items():
        payload[f"{prefix}/Controllers/{entity}.php"] = _controller(module, entity)
        for category, value in metadata.items():
            payload[f"{prefix}/Resources/metadata/{category}/{entity}.json"] = (
                _json_bytes(value)
            )
        for name, value in layouts.items():
            payload[f"{prefix}/Resources/layouts/{entity}/{name}.json"] = _json_bytes(
                value
            )
    translations = source / "i18n" / LANGUAGE
    for entity in entities:
        payload[f"{prefix}/Resources/i18n/{LANGUAGE}/{entity}.json"] = _json_bytes(
            _read_json(translations / f"{entity}.json")
        )
    payload[f"{prefix}/Resources/i18n/{LANGUAGE}/Global.json"] = _json_bytes(
        _global_translation(translations / "Global.json", set(entities))
    )
    paths = [f"custom/Espo/Modules/{module}"]
    client = config.get("client")
    if client:
        paths.append(client["directory"])
        for name, original in client["handlers"].items():
            payload[f"files/{client['directory']}/{name}.js"] = _handler(
                extension / HANDLERS / f"{original}.js", client["prefix"], name
            )
    scripts = _files(scripts_root)
    if {path.relative_to(scripts_root).as_posix() for path in scripts} != (
        LIFECYCLE_SCRIPTS
    ):
        raise ValueError("The complete lifecycle scripts are required")
    for path in scripts:
        payload[f"scripts/{path.relative_to(scripts_root).as_posix()}"] = _text(path)
    lifecycle = {
        "name": manifest_data["name"],
        "module": module,
        "entities": list(entities),
        "retention": config["retention"],
        "paths": paths,
    }
    if client:
        lifecycle["client"] = {key: client[key] for key in ("directory", "prefix")}
    payload["scripts/qfa-package.json"] = _json_bytes(lifecycle)
    for name in payload:
        parts = PurePosixPath(name).parts
        if any(
            part in {"", ".", ".."} or "\\" in part or ":" in part for part in parts
        ):
            raise ValueError(f"Unsafe ZIP path: {name}")
    return payload, config["output"]


def _version(archive: Path) -> str:
    with ZipFile(archive) as existing:
        return json.loads(existing.read("manifest.json"))["version"]


def build_package(
    package: Path,
    output: Path | None = None,
    *,
    extension: Path = EXTENSION,
    scripts: Path = SCRIPTS,
) -> Path:
    """Refuses to replace a ZIP of the same version that has different content."""
    payload, name = _payload(package, extension, scripts)
    output = output or PACKAGES / name
    _check_path(output)
    for inputs in (package, extension, scripts):
        if output.resolve().is_relative_to(inputs.resolve()):
            raise ValueError("Output must be outside the package inputs")
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_STORED) as archive:
        for entry, data in sorted(payload.items()):
            info = ZipInfo(entry, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    if output.exists():
        if output.read_bytes() == buffer.getvalue():
            return output
        version = json.loads(payload["manifest.json"])["version"]
        if _version(output) == version:
            raise ValueError(
                f"{output.name} changed but is still version {version}; "
                f"raise the version in {package.name}/manifest.json"
            )
    staging = output.with_name(f".{output.name}.{uuid4().hex}.part")
    try:
        staging.write_bytes(buffer.getvalue())
        os.replace(staging, output)
    finally:
        staging.unlink(missing_ok=True)
    return output


def main(argv: list[str] | None = None) -> int:
    available = sorted(path.parent.name for path in PACKAGES.glob("*/package.json"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", metavar="name", help=", ".join(available))
    names = parser.parse_args(argv).names or available
    if unknown := set(names) - set(available):
        parser.error(f"unknown package: {', '.join(sorted(unknown))}")
    failed = False
    for name in names:
        try:
            print(build_package(PACKAGES / name).relative_to(ROOT).as_posix())
        except (OSError, ValueError) as error:
            print(f"::error::{name}: {error}")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
