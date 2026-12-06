from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from app.services.bd2_release import ImportCancelled, import_release
from app.services.bd2_viewer import character_catalog


class ViewerImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "library"
        self.root.mkdir()
        self.cache = Path(temporary.name) / "cache"
        self.fetched = []
        self.files = {}
        self.revision = "a" * 16
        self.owner = "067592"
        self.atlas = "skin.atlas"
        self.texture = "skin.png"
        self.release = {
            "schemaVersion": 1, "releaseId": "fixture-release", "revision": self.revision,
            "sources": {name: self.revision for name in (
                "standing-previews", "character-version-options",
            )},
            "items": [{"id": self.owner, "status": "updated"}],
        }
        self.record("data/content-release.json", self.release)
        self.record("data/standing-previews.json", {
            "revision": self.revision, "items": [
                {"id": self.owner, "kind": "character", "label": "Luvencia: Fixture", "catalogUrl": "data/standing-original.json"},
            ],
        })
        self.record("data/character-version-options.json", {
            "revision": self.revision, "items": [{
                "id": self.owner,
                "standing": {
                    "original": {"catalogUrl": "data/standing-original.json", "animations": {"idle": "idle"}},
                    "onestore": {"catalogUrl": "data/standing-onestore.json"},
                    "r18": {"catalogUrl": "data/standing-r18.json", "animations": {"idle": "idle_v3", "motion": "motion_v3"}},
                },
                "ultimate": {
                    "original": [{"variant": "cutscene", "catalogUrl": "data/ultimate-original.json"}],
                    "r18": [
                        {"variant": "loop", "catalogUrl": "data/ultimate-loop.json"},
                        {"variant": "cutscene", "catalogUrl": "data/ultimate-r18.json"},
                    ],
                },
            }],
        })
        self.make_model("standing-r18")
        self.make_model("ultimate-r18", cutscene=True)

    def record(self, path, data):
        body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        self.files[path] = body
        return {"url": path, "sha256": sha256(body).hexdigest(), "bytes": len(body)}

    def make_model(self, key, cutscene=False):
        component = {"kind": "spine", "id": "main", "mediaId": "standing"}
        media = {
            "version": "4.2.43",
            "skeleton": self.record(f"assets/{key}/skin.skel", b"test skeleton"),
            "atlas": self.record(f"assets/{key}/{self.atlas}",
                                 b"skin.png\nsize: 16,16\nregion\nbounds:0,0,2,2\n"),
            "pages": {self.texture: self.record(f"assets/{key}/{self.texture}", b"test texture")},
        }
        timeline = {"durationSeconds": 1, "spineTracks": []}
        if cutscene:
            timeline["spineTracks"].append({
                "targetComponentId": "main", "trackIndex": 0,
                "clips": [{"animation": "A_cut_v3", "start": 0, "duration": 1, "clipIn": 0, "speed": 1, "loop": False}],
            })
        scene = self.record(f"data/{key}.scene.json", {
            "nodes": [{"components": [component]}], "media": {"standing": media}, "timeline": timeline,
        })
        self.record(f"data/{key}.json", {"items": [{"options": [
            {"sceneUrl": scene["url"], "sceneSha256": scene["sha256"]},
        ]}]})

    def fetch_fixture(self, url, target, check_cancelled, byte_range=None, max_bytes=None):
        check_cancelled()
        path = unquote(urlsplit(url).path.lstrip("/"))
        self.fetched.append(path)
        body = self.files[path]
        if byte_range:
            start, end = byte_range
            body = body[start:end + 1]
        target.write_bytes(body)
        return 206 if byte_range else 200

    def import_fixture(self, catalog=None, **kwargs):
        with patch("app.services.bd2_release.fetch", side_effect=self.fetch_fixture):
            return import_release(self.root, self.cache, catalog=catalog, workers=2, **kwargs)

    def test_r18_skin_and_full_skill_import_and_skip_on_repeat(self):
        result = self.import_fixture()
        self.assertEqual((result["new_costumes"], result["updated_costumes"], result["r18_models"]), (1, 0, 2))
        self.assertNotIn("data/standing-onestore.json", self.fetched)
        self.assertNotIn("data/ultimate-loop.json", self.fetched)
        catalog = character_catalog(str(self.root), [])
        skin = catalog[0]["costumes"][0]
        self.assertEqual(skin["standing"]["animation_aliases"], {"idle": "idle_v3", "motion": "motion_v3"})
        self.assertEqual(skin["cutscene"]["edition"], "r18")
        timeline_url = skin["cutscene"]["timeline_url"].removeprefix("/bd2/spine/preview/")
        timeline = json.loads((self.root / "preview" / timeline_url).read_text())
        self.assertEqual(timeline["tracks"][0]["clips"][0]["name"], "A_cut_v3")
        self.fetched.clear()
        repeated = self.import_fixture({"characters": catalog})
        self.assertEqual(repeated["models_imported"], 0)
        self.assertFalse(any(path.startswith("assets/") for path in self.fetched))

    def test_corrupt_download_leaves_other_verified_models_visible(self):
        # The standing and cutscene originally share a skeleton hash. Use a unique
        # cutscene checksum so the verified standing file cannot satisfy it.
        payload = json.loads(self.files["data/ultimate-r18.scene.json"])
        replacement = self.record("assets/ultimate-r18/private.skel", b"new verified binary")
        payload["media"]["standing"]["skeleton"] = replacement
        scene = self.record("data/ultimate-r18.scene.json", payload)
        self.record("data/ultimate-r18.json", {"items": [{"options": [
            {"sceneUrl": scene["url"], "sceneSha256": scene["sha256"]},
        ]}]})
        self.files[replacement["url"]] = b"corrupt"
        result = self.import_fixture()
        self.assertEqual(result["failed_models"], 1)
        self.assertEqual(result["models_imported"], 1)
        self.assertIsNone(character_catalog(str(self.root), [])[0]["costumes"][0]["cutscene"])

    def test_cancelled_job_does_not_publish_a_catalog(self):
        def cancel():
            raise ImportCancelled()

        with self.assertRaises(ImportCancelled):
            self.import_fixture(check_cancelled=cancel)
        self.assertFalse((self.root / "preview" / "release" / "catalog.json").exists())

    def test_unconfirmed_standing_is_skipped_while_skill_still_imports(self):
        path = "data/character-version-options.json"
        versions = json.loads(self.files[path])
        del versions["items"][0]["standing"]["r18"]
        self.record(path, versions)
        result = self.import_fixture()
        self.assertEqual(result["models_imported"], 1)
        self.assertNotIn("data/standing-original.json", self.fetched)
        self.assertIsNone(character_catalog(str(self.root), [])[0]["costumes"][0]["standing"])

    def test_migration_reuses_and_retires_verified_standing_revision(self):
        self.import_fixture()
        library = self.root / "preview" / "release"
        catalog_file = library / "catalog.json"
        catalog = json.loads(catalog_file.read_text())
        prior = catalog["models"][self.owner]["standing"]
        old_revision = "4" * 16
        folder = library / "standing" / self.owner / old_revision
        folder.parent.joinpath(prior["revision"]).rename(folder)
        prior["revision"] = old_revision
        prior["edition"] = "original"
        catalog_file.write_text(json.dumps(catalog))

        self.fetched.clear()
        result = self.import_fixture(existing_standing_only=True)
        self.assertEqual(result["r18_models"], 1)
        self.assertFalse(any(path.startswith("assets/") for path in self.fetched))
        self.assertFalse(folder.exists())
        self.assertTrue(catalog_file.is_file())

    def test_migration_reuses_matching_files_from_legacy_standing(self):
        legacy = self.root / "spine" / "char" / f"char{self.owner}"
        legacy.mkdir(parents=True)
        for name in (self.atlas, self.texture, "skin.skel"):
            (legacy / name).write_bytes(self.files[f"assets/standing-r18/{name}"])
        catalog = {"characters": [{"id": "0675", "costumes": [{
            "id": self.owner, "standing": {"skeleton_url": f"/bd2/spine/char/char{self.owner}/skin.skel"},
        }]}]}
        result = self.import_fixture(catalog, existing_standing_only=True)
        self.assertEqual(result["r18_models"], 1)
        self.assertFalse(any(path.startswith("assets/") for path in self.fetched))

    def test_regular_import_skips_an_existing_shared_standing_outside_the_release(self):
        path = "data/character-version-options.json"
        versions = json.loads(self.files[path])
        views = versions["items"][0]["standing"]
        views["r18"] = views["original"]
        self.record(path, versions)
        self.release["items"] = []
        self.record("data/content-release.json", self.release)
        catalog = {"characters": [{"id": "0675", "costumes": [{
            "id": self.owner, "standing": {"skeleton_url": "/legacy-model.skel"},
        }]}]}
        result = self.import_fixture(catalog)
        self.assertEqual(result["models_imported"], 1)
        self.assertNotIn("data/standing-original.json", self.fetched)

    def test_skill_import_skips_original_only_and_keeps_existing_version(self):
        self.import_fixture()
        current = {"characters": character_catalog(str(self.root), [])}
        path = "data/character-version-options.json"
        versions = json.loads(self.files[path])
        del versions["items"][0]["ultimate"]["r18"]
        self.record(path, versions)
        (self.cache / path).unlink()
        self.fetched.clear()
        result = self.import_fixture(current)
        self.assertEqual(result["models_imported"], 0)
        self.assertNotIn("data/ultimate-original.json", self.fetched)
        self.assertEqual(character_catalog(str(self.root), []), current["characters"])

    def test_shared_skill_publishes_once(self):
        path = "data/character-version-options.json"
        versions = json.loads(self.files[path])
        ultimate = versions["items"][0]["ultimate"]
        ultimate["original"] = [ultimate["r18"][-1]]
        self.record(path, versions)
        result = self.import_fixture()
        self.assertEqual(result["r18_models"], 1)
        catalog = character_catalog(str(self.root), [])
        self.assertEqual(catalog[0]["costumes"][0]["cutscene"]["edition"], "shared")
        self.assertEqual(self.import_fixture({"characters": catalog})["models_imported"], 0)
        self.assertEqual(len(list((self.root / "preview" / "release" / "cutscene" / self.owner).iterdir())), 1)

    def test_skill_retirement_keeps_existing_files_until_replacement_is_verified(self):
        self.import_fixture()
        library = self.root / "preview" / "release"
        catalog_file = library / "catalog.json"
        manifest = json.loads(catalog_file.read_text())
        model = manifest["models"][self.owner]["cutscene"]
        old = library / "cutscene" / self.owner / ("4" * 16)
        old.with_name(model["revision"]).rename(old)
        model["revision"] = old.name
        model["edition"] = "original"
        catalog_file.write_text(json.dumps(manifest))
        existing = {"characters": character_catalog(str(self.root), [])}

        altered = json.loads(self.files["data/ultimate-r18.scene.json"])
        payload = self.record("assets/ultimate-r18/new.skel", b"replacement")
        altered["media"]["standing"]["skeleton"] = payload
        scene = self.record("data/ultimate-r18.scene.json", altered)
        self.record("data/ultimate-r18.json", {"items": [{"options": [{
            "sceneUrl": scene["url"], "sceneSha256": scene["sha256"],
        }]}]})
        (self.cache / "data" / "ultimate-r18.json").unlink()
        self.files[payload["url"]] = b"broken"
        self.assertEqual(self.import_fixture(existing)["failed_models"], 1)
        self.assertTrue((old / "timeline.json").is_file())
        self.assertEqual(character_catalog(str(self.root), []), existing["characters"])

        self.files[payload["url"]] = b"replacement"
        self.assertEqual(self.import_fixture(existing)["r18_models"], 1)
        self.assertFalse(old.exists())

    def test_replaced_legacy_skill_retires_only_the_model_files(self):
        asset_id = f"cutscene_char{self.owner}"
        directory = self.root / "spine" / "cutscenes" / asset_id
        directory.mkdir(parents=True)
        skeleton = directory / f"{asset_id}.skel"
        skeleton.write_bytes(b"legacy skeleton")
        extra = directory / "notes.txt"
        extra.write_text("local notes")
        catalog = {"characters": [{"id": "0675", "costumes": [{
            "id": self.owner, "cutscene": {"skeleton_url": f"/bd2/spine/cutscene/{asset_id}/{skeleton.name}"},
        }]}]}

        self.assertEqual(self.import_fixture(catalog)["r18_models"], 2)
        self.assertFalse(skeleton.exists())
        self.assertTrue(extra.is_file())
