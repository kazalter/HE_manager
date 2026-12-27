import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import desk_adapter as desk


class TestReader(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def read(self, name, count, *args):
        rel = Path(name)
        with patch.object(
            desk,
            "locate",
            return_value=(str(self.root), rel, rel.suffix or ".dir", count),
        ):
            return desk.manifest("media", 1, *args)

    def test_natural_directory_and_invalidations(self):
        root = self.root / "pages"
        root.mkdir()
        for i in range(1, 11):
            (root / f"{i}.png").write_bytes(bytes([i]))
        first = self.read("pages", 10)
        self.assertTrue(first["ordered"])
        self.assertEqual(self.read("pages", 10, 1, first["revision"]), b"\x02")
        (root / "3.png").unlink()
        self.assertFalse(self.read("pages", 10)["ordered"])
        with self.assertRaises(desk.Reject):
            self.read("pages", 10, 1, first["revision"])
        (root / "3.png").symlink_to(root / "2.png")
        with self.assertRaises(desk.Reject):
            self.read("pages", 10)

    def test_cbz(self):
        with zipfile.ZipFile(self.root / "book.cbz", "w") as z:
            for n in (10, 9, 8):
                z.writestr(f"{n}.jpg", bytes([n]))
        m = self.read("book.cbz", 3)
        self.assertEqual(self.read("book.cbz", 3, 2, m["revision"]), b"\x0a")

    def test_corrupt_scope(self):
        for filename, data in [
            ("../bad.jpg", b"bad"),
            ("2.jpg", bytes(200_000)),
            ("01.jpg", b"dupe"),
        ]:
            with zipfile.ZipFile(
                self.root / "book.cbz", "w", zipfile.ZIP_DEFLATED
            ) as z:
                z.writestr("1.jpg", b"1")
                z.writestr(filename, data)
            with self.assertRaises(desk.Reject):
                self.read("book.cbz", 2)

    def test_path_is_not_an_api(self):
        with self.assertRaises(desk.Reject):
            desk.lookup("/v1/desk/media/1/pages/../../a")


if __name__ == "__main__":
    unittest.main()
