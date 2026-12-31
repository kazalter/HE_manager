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

    def test_reader_directory_and_invalidations(self):
        root = self.root / "pages"
        root.mkdir()
        for i in range(1, 11):
            (root / f"{i}.png").write_bytes(bytes([i]))
        first = self.read("pages", 10)
        self.assertTrue(first["reader_order_verified"])
        self.assertFalse(first["ordered"])
        self.assertEqual(self.read("pages", 10, 1, first["revision"]), b"\x0a")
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
        self.assertEqual(self.read("book.cbz", 3, 2, m["revision"]), b"\x09")

    def test_long_book_reader_order(self):
        from app.media_files import manga_image_files
        with zipfile.ZipFile(self.root / "long.cbz", "w") as z:
            for n in range(1050, 0, -1):
                z.writestr(f"{n:04d}.png", str(n).encode())
            z.writestr("mask/extra.png", b"ignored")
        m = self.read("long.cbz", 1050)
        self.assertTrue(m["ordered"] and m["reader_order_verified"])
        names = manga_image_files(self.root / "long.cbz", ".cbz")
        self.assertEqual(m["count"], len(names))
        with patch.object(desk, "locate", return_value=(
            str(self.root), Path("long.cbz"), ".cbz", 1050
        )):
            for i in (0, 511, 512, 1049):
                page = desk.lookup(f"/v1/desk/media/1/pages/{i}/" + m["revision"])
                self.assertEqual(int(page), int(Path(names[i]).stem))
        self.assertFalse(self.read("long.cbz", 1051)["ordered"])

    def test_finder_needs_matching_receipt_and_emitted_order(self):
        import hashlib
        import json
        import sqlite3
        path = self.root / "fixture.cbz"
        db = self.root / "finder.db"
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE work_sources(work_id,provider,external_id)")
            c.execute("INSERT INTO work_sources VALUES(1,'wnacg','12')")
            c.execute("CREATE TABLE jobs(kind,status,payload)")
        with patch.object(desk.g, "MF", db), patch.object(
            desk, "locate", return_value=(str(self.root),Path(path.name),".cbz",3)
        ):
            for order in ((1,2,3), (2,1,3)):
                with zipfile.ZipFile(path,"w") as z:
                    for i in order:
                        z.writestr(f"{i:04d}.jpg", bytes([i]))
                with sqlite3.connect(db) as c:
                    c.execute("DELETE FROM jobs")
                    c.commit()
                    self.assertFalse(desk.manifest("finder_work",1)["reader_order_verified"])
                    payload = dict(work_id=1,provider="wnacg",chapter_id="12",output_path="book",
                        verification=dict(path="book",sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                          byte_size=path.stat().st_size,page_count=3))
                    c.execute("INSERT INTO jobs VALUES('download_chapter','SUCCEEDED',?)",(json.dumps(payload),))
                self.assertEqual(desk.manifest("finder_work",1)["reader_order_verified"],order==(1,2,3))
                with sqlite3.connect(db) as c:
                    c.execute("UPDATE jobs SET payload=json_set(payload,'$.verification.sha256','invalid')")
                self.assertFalse(desk.manifest("finder_work",1)["reader_order_verified"])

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
