"""Run with: python3 -m unittest discover tests"""

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("build-packages")
exporter = load("sync-export")

ENTITIES = {
    "insight": {"CInsight"},
    "coding-framework": {"CCodingLevel1", "CCodingLevel2", "CCodingLevel3"},
    "community-meeting": {"CCommunityMeetingData"},
    "admin-levels": {"CAdminlevel1", "CAdminLevel2", "CAdminLevel3"},
}
METADATA = "files/custom/Espo/Modules/Custom/Resources/metadata/"


class TemporaryDirectoryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name).resolve()


class PackageTest(TemporaryDirectoryTest):
    def build(self, name, **options):
        return builder.build_package(
            builder.PACKAGES / name, self.tmp / f"{name}.zip", **options
        )

    def editable(self, name):
        package = self.tmp / "package" / name
        shutil.copytree(builder.PACKAGES / name, package)
        return package

    def test_each_package_is_standalone(self):
        self.assertEqual(
            {path.parent.name for path in builder.PACKAGES.glob("*/package.json")},
            set(ENTITIES),
        )
        for name, entities in ENTITIES.items():
            with self.subTest(name), ZipFile(self.build(name)) as archive:
                files = archive.namelist()
                metadata = {
                    PurePosixPath(file).stem for file in files if "/metadata/" in file
                }
                self.assertEqual(metadata, entities)
                languages = {
                    file.split("/i18n/")[1].split("/")[0]
                    for file in files
                    if "/i18n/" in file
                }
                self.assertEqual(languages, {"en_US"})
                for file in files:
                    if "/entityDefs/" not in file:
                        continue
                    for link in json.loads(archive.read(file))["links"].values():
                        target = link.get("entity", "")
                        if builder._CUSTOM_ENTITY.fullmatch(target):
                            self.assertIn(target, entities)

    def test_packages_never_share_client_handlers(self):
        handlers = []
        for name in ENTITIES:
            with ZipFile(self.build(name)) as archive:
                for file in archive.namelist():
                    if file.endswith(".js"):
                        module = file.removeprefix("files/client/custom/src/")
                        module = module.removesuffix(".js")
                        self.assertIn(
                            f"'custom:{module}'", archive.read(file).decode()
                        )
                        handlers.append(file)
        self.assertEqual(len(handlers), 4)
        self.assertEqual(len(set(handlers)), 4)
        self.assertFalse([file for file in handlers if "select-related" in file])

    def test_unchanged_package_gives_identical_zip(self):
        first = self.build("insight").read_bytes()
        (self.tmp / "insight.zip").unlink()
        self.assertEqual(self.build("insight").read_bytes(), first)

    def test_changed_package_needs_a_new_version(self):
        output = self.build("insight")
        before = output.read_bytes()
        package = self.editable("insight")
        manifest = json.loads((package / "manifest.json").read_text("utf-8"))
        manifest["description"] = "Changed"
        (package / "manifest.json").write_text(json.dumps(manifest), "utf-8")
        with self.assertRaisesRegex(ValueError, "raise the version"):
            builder.build_package(package, output)
        self.assertEqual(output.read_bytes(), before)
        manifest["version"] = "99.0.0"
        (package / "manifest.json").write_text(json.dumps(manifest), "utf-8")
        builder.build_package(package, output)
        self.assertNotEqual(output.read_bytes(), before)

    def test_link_to_entity_outside_the_package_fails(self):
        package = self.editable("insight")
        config = json.loads((package / "package.json").read_text("utf-8"))
        config["entities"]["CInsight"]["removedLinks"].remove("feedbackDatas")
        (package / "package.json").write_text(json.dumps(config), "utf-8")
        with self.assertRaisesRegex(ValueError, "not packaged"):
            builder.build_package(package, self.tmp / "insight.zip")

    def test_incomplete_lifecycle_scripts_fail(self):
        scripts = self.tmp / "scripts"
        shutil.copytree(builder.SCRIPTS, scripts)
        (scripts / "BeforeUninstall.php").unlink()
        with self.assertRaisesRegex(ValueError, "complete lifecycle"):
            self.build("insight", scripts=scripts)

    def run_php(self, test, script):
        with ZipFile(self.build("coding-framework")) as archive:
            for file in archive.namelist():
                if file.startswith("scripts/"):
                    archive.extract(file, self.tmp)
        subprocess.run(
            ["php", ROOT / "tests" / test, self.tmp / "scripts" / script], check=True
        )

    @unittest.skipUnless(shutil.which("php") and os.name != "nt", "needs PHP on Linux")
    def test_retention_keeps_and_restores_data(self):
        self.run_php("test_retention.php", "Retention.php")

    @unittest.skipUnless(shutil.which("php"), "needs PHP")
    def test_uninstall_is_refused_while_in_use(self):
        self.run_php("test_uninstall_guard.php", "BeforeUninstall.php")


class SyncExportTest(TemporaryDirectoryTest):
    def test_drops_test_entities_and_keeps_repo_files(self):
        extension = self.tmp / "extension"
        module = extension / exporter.MODULE
        owned = [
            extension / "files/client/custom/src/handlers/a.js",
            module / "Jobs/Job.php",
            module / "Resources/metadata/app/scheduledJobs.json",
        ]
        stale = module / "Resources/metadata/scopes/CGone.json"
        for path in (*owned, stale):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}", "utf-8")
        (extension / "manifest.json").write_text(
            json.dumps({"version": "1.0.0", "acceptableVersions": [">=9"]}), "utf-8"
        )
        export = self.tmp / "export.zip"
        labels = {"scopeNames": {"CKept": "Kept", "CTESTThing": "Test"}}
        with ZipFile(export, "w") as archive:
            for name, value in {
                "manifest.json": {
                    "version": "1.1.0",
                    "releaseDate": "2026-01-01",
                    "acceptableVersions": [">=10"],
                },
                METADATA + "scopes/CKept.json": {},
                METADATA + "scopes/CTESTThing.json": {},
                METADATA + "aclDefs/COrphan.json": {},
                METADATA.replace("metadata", "layouts") + "CTESTThing/list.json": [],
                METADATA.replace("metadata", "i18n/en_US") + "Global.json": labels,
            }.items():
                archive.writestr(name, json.dumps(value))

        self.assertEqual(exporter.sync(export, extension), ["COrphan", "CTESTThing"])

        self.assertTrue(all(path.exists() for path in owned))
        self.assertFalse(stale.exists())
        self.assertTrue((module / "Resources/metadata/scopes/CKept.json").exists())
        self.assertFalse(
            [p for p in module.rglob("*") if "CTEST" in str(p) and p.is_file()]
        )
        labels = json.loads(
            (module / "Resources/i18n/en_US/Global.json").read_text("utf-8")
        )
        self.assertEqual(labels, {"scopeNames": {"CKept": "Kept"}})
        manifest = json.loads((extension / "manifest.json").read_text("utf-8"))
        self.assertEqual(manifest["version"], "1.1.0")
        self.assertEqual(manifest["acceptableVersions"], [">=9"])


if __name__ == "__main__":
    unittest.main()
