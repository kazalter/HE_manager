import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import desk_adapter as desk
import desk_topics
import desk_vision
import gateway


class TestVision(unittest.TestCase):
    def test_thumbnail_strips_private_metadata(self):
        data = io.BytesIO()
        with Image.new("RGB", (2000, 500)) as im:
            exif = im.getexif()
            exif[270] = "Private test data"
            im.save(data, "JPEG", exif=exif.tobytes())

        def indexed(kind, mid, index=None, expected=None):
            if index is None:
                return dict(count=2, revision="test")
            self.assertEqual((kind, mid, index, expected), ("media", 1, 1, "test"))
            return data.getvalue()

        out = desk_vision.visual("media", 1, 2, indexed, None, None, desk.MAX_PAGE)
        with Image.open(io.BytesIO(base64.b64decode(out["data"]))) as result:
            self.assertFalse(result.getexif())
            self.assertEqual(result.size, (1440, 360))
        with self.assertRaises(gateway.Reject):
            desk_vision.visual("media", 1, 3, indexed, None, None, desk.MAX_PAGE)

    def test_reject_non_catalog_paths_and_topics(self):
        with self.assertRaises(gateway.Reject):
            desk_topics.scan("unknown", 0, 20)
        with self.assertRaises(gateway.Reject):
            desk_vision.visual("file", 1, 1, None, None, None, desk.MAX_PAGE)

    def test_no_thumb_symlink(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "not-a-cover"
            target.write_bytes(b"x")
            (root / "thumb_1.jpg").symlink_to(target)
            con = sqlite3.connect(root / "he.db")
            con.execute("CREATE TABLE media(id,cover_path,is_missing,duplicate_status)")
            con.execute("INSERT INTO media VALUES(1,'thumb_1.jpg',0,'unique')")
            con.commit()
            con.close()
            with (
                patch.object(gateway, "HF", root / "he.db"),
                patch.dict("os.environ", DESK_HE_THUMBS=tmp),
            ):
                with self.assertRaises(OSError):
                    desk.lookup("/v1/desk/image/he_cover/1/1")
