import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models as m
from app.routers.external.wnacg import inspect_series
from app.services.external import series, wnacg


def page(number, ids, total=4):
    header = f'<h2>Series</h2><div id="sr_pub" data-order="asc" data-aid="99" data-page="{number}" data-total="{total}" data-per="2"></div>'
    links = ''.join(f'<a data-chid="{i}" href="/photos-slide-aid-{i}-sid-99.html" title="《Book {i}》"></a>' for i in ids)
    return header + links + '<a class="ar_item" href="/photos-index-aid-500.html">Recommended</a>'


class SeriesTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        m.Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = m.ExternalFavoriteSource(id=1, source_type="wnacg", favorites_url="https://www.wnacg.com/",
                                               download_root_path=self.tmp.name)
        self.db.add(self.source)
        self.db.add(m.Media(id=5, media_type="manga", source_site="wnacg", title="Old", progress=17,
                            favorite=True, source_url="https://mirror.invalid/photos-index-aid-7.html"))
        self.db.commit()

    def test_order_and_incomplete_directory(self):
        with patch.object(series.site, "fetch_html", return_value=page(2, [10, 3])) as fetch:
            _, books = series.read_directory("99", "", page(1, [7, 2]))
            self.assertEqual(list(books), ["7", "2", "10", "3"])
            self.assertIn("-page-2.html", fetch.call_args.args[0])
            with self.assertRaises(ValueError):
                series.read_directory("99", "", page(1, [7, 3]))
        self.assertIsNone(series.read_directory("99", "", "<h2>Ordinary book</h2>"))

    def test_preview_confirm_retry_and_preservation(self):
        with patch.object(series.site, "fetch_html", return_value=page(1, [7, 2], 2)):
            preview = inspect_series("99", 1, db=self.db)
            self.assertEqual([v["local"] for v in preview["volumes"]], [True, False])
            self.assertEqual(series.shelf(self.db), [])
            with self.assertRaises(HTTPException):
                inspect_series("99", 1, ["2", "7"], self.db)
            saved = inspect_series("99", 1, ["7", "2"], self.db)
            item = self.db.get(m.ExternalFavoriteItem, saved["item_id"])
            directory = wnacg.prepare_wnacg_download_plan(item, self.source, self.tmp.name)["series"]
        path = Path(self.tmp.name, "manga", "wnacg-2")
        def download(child, *args):
            self.assertEqual(child.external_id, "2")
            path.mkdir(parents=True)
            (path / "source.txt").write_text("Book\n" + child.url)
            (path / "001.jpg").touch()
            return {"path": str(path)}
        with patch.object(wnacg, "prepare_wnacg_download_plan", return_value={"image_urls": ["mock"]}), \
             patch.object(wnacg, "download_wnacg_item", side_effect=download) as fetch:
            for _ in range(2):
                wnacg.import_directory(self.db, item, self.source, self.tmp.name, directory, {"pages_total": 0})
            self.assertEqual(fetch.call_count, 1)
        rows = series.shelf(self.db)[0]["volumes"]
        self.assertEqual([row["position"] for row in rows], [1, 2])
        self.assertEqual((rows[0]["id"], rows[0]["favorite"], rows[0]["progress"]), (5, True, 17))
        self.assertTrue(rows[1]["id"])
        self.assertEqual(self.db.query(m.Media).count(), 2)
        self.assertEqual(self.db.query(m.ExternalFavoriteItem).count(), 1)
