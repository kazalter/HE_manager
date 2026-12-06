import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.services.bd2_viewer import character_catalog, preview_file


class Bd2CatalogTests(TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name) / "library"
        self.root.mkdir()
        (self.root / "preview" / "guest").mkdir(parents=True)
        (self.root / "preview" / "cutscene").mkdir()

    def write_fixture(self, relative_path, value):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
        return path

    def test_a_guest_is_available_when_every_pose_and_atlas_page_is_installed(self):
        self.write_fixture("preview/index.json", json.dumps({"0002": {"datingIds": ["illust_dating1"]}}))
        self.write_fixture("preview/guest/illust_dating1.json", json.dumps({
            "schemaVersion": 1,
            "sceneId": "illust_dating1",
            "scene": {"skeleton": "illust_dating1_1", "groups": [{}, {"skeleton": "illust_dating1_2"}], "points": []},
        }))
        for pose in ("illust_dating1_1", "illust_dating1_2"):
            self.write_fixture(f"preview/guest/{pose}/{pose}.skel", "skeleton")
            self.write_fixture(f"preview/guest/{pose}/{pose}.atlas", "one.png\nsize:64,64\nregion\nbounds:0,0,16,16\n")
        self.write_fixture("preview/guest/illust_dating1_1/one.png", "image")
        self.assertEqual(character_catalog(str(self.root), []), [])
        self.write_fixture("preview/guest/illust_dating1_2/one.png", "image")
        guest = character_catalog(str(self.root), [])[0]["guests"][0]
        self.assertEqual(set(guest["poses"]), {"illust_dating1_1", "illust_dating1_2"})
        self.assertTrue(all(pose["runtime"] == "4.2" for pose in guest["poses"].values()))

    def test_preview_paths_are_limited_to_the_supported_layout(self):
        file = self.write_fixture("preview/cutscene/000201.json", "{}")
        self.assertEqual(preview_file(str(self.root), "cutscene/000201.json"), file)
        self.assertIsNone(preview_file(str(self.root), "guest/../cutscene/000201.json"))
        digest = "a" * 64
        sound = self.write_fixture(f"preview/guest-audio/{digest}.ogg", "OggS")
        self.assertEqual(preview_file(str(self.root), f"guest-audio/{digest}.ogg"), sound)
        self.write_fixture("preview/guest-audio/unknown.ogg", "OggS")
        self.assertIsNone(preview_file(str(self.root), "guest-audio/unknown.ogg"))
        self.assertIsNone(preview_file(str(self.root), "index.json"))
        self.assertIsNone(preview_file(str(self.root), "release/catalog.json"))

    def test_preview_path_rejects_a_link_outside_the_library(self):
        external_file = self.root.parent / "external.json"
        external_file.write_text("{}", encoding="utf-8")
        try:
            (self.root / "preview/cutscene/000202.json").symlink_to(external_file)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symbolic links require Developer Mode")
            raise
        self.assertIsNone(preview_file(str(self.root), "cutscene/000202.json"))

    def test_legacy_standing_and_cutscene_use_the_same_costume(self):
        self.write_fixture("CharInfo(Dropped).json", json.dumps([{
            "charId": "0002", "charName": "Example", "costumes": [
                {"costumeId": "000201", "costumeName": "Costume", "spine": "char000201",
                 "cutscene": "cutscene_char000291"},
            ],
        }]))
        def asset(kind, name):
            return {
                "id": f"{kind}:{name}", "kind": kind, "asset_id": name, "title": name,
                "skeleton_url": f"/{name}.skel", "atlas_url": f"/{name}.atlas",
            }
        [character] = character_catalog(str(self.root), [
            asset("char", "char000201"), asset("cutscene", "cutscene_char000291"),
        ])
        [costume] = character["costumes"]
        self.assertEqual(costume["id"], "000201")
        self.assertEqual(costume["standing"]["id"], "char:char000201")
        self.assertEqual(costume["cutscene"]["id"], "cutscene:cutscene_char000291")

    def test_an_old_costume_id_from_another_character_is_not_a_duplicate(self):
        self.write_fixture("preview/index.json", json.dumps({
            "0002": {"englishName": "Example", "costumeIdAliases": {"001001": "000201"}},
        }))
        [character] = character_catalog(str(self.root), [{
            "id": "char:char001001", "asset_id": "char001001", "kind": "char", "title": "Old entry",
            "skeleton_url": "/old.skel", "atlas_url": "/old.atlas",
        }])
        self.assertEqual(character["id"], "0002")
        self.assertEqual(character["costumes"][0]["id"], "000201")
        self.assertEqual(character["costumes"][0]["standing"]["id"], "char:char001001")


    def test_imported_models_replace_legacy_only_after_the_atlas_is_complete(self):
        self.write_fixture("preview/index.json", json.dumps({
            "0650": {"chineseName": "角色", "costumeIdAliases": {"103501": "065001"}},
        }))
        self.write_fixture("preview/release/catalog.json", json.dumps({
            "schemaVersion": 1, "models": {
                "103501": {"standing": {
                    "revision": "1234567890abcdef", "runtime": "4.2", "label": "Example: Costume",
                    "category": "character", "skeleton": "char.skel", "atlas": "char.atlas",
                }},
            },
        }))
        legacy = [{
            "id": "char:char065001", "asset_id": "char065001", "kind": "char", "title": "Legacy",
            "skeleton_url": "/old.skel", "atlas_url": "/old.atlas",
        }]
        directory = "preview/release/standing/103501/1234567890abcdef"
        self.write_fixture(f"{directory}/char.skel", "skeleton")
        self.write_fixture(f"{directory}/char.atlas", "one.png\nsize:64,64\nregion\nbounds:0,0,16,16\n")
        [character] = character_catalog(str(self.root), legacy)
        self.assertEqual(character["costumes"][0]["standing"]["runtime"], "4.1")

        self.write_fixture(f"{directory}/one.png", "image")
        [character] = character_catalog(str(self.root), legacy)
        self.assertEqual(character["id"], "0650")
        [costume] = character["costumes"]
        self.assertEqual(costume["id"], "065001")
        self.assertEqual(costume["name"], "Costume")
        self.assertEqual(costume["standing"]["runtime"], "4.2")
        self.assertTrue(costume["standing"]["skeleton_url"].endswith("/1234567890abcdef/char.skel"))
