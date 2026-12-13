import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.assistant import sql_reader


class AssistantSQLTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "unit.db"
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE media (id INTEGER PRIMARY KEY, title TEXT, password_hash TEXT);
            INSERT INTO media VALUES (1,'first','secret'),(2,'second','secret');
            CREATE TABLE admin_sessions(token_hash TEXT);
            INSERT INTO admin_sessions VALUES ('private');
            CREATE TABLE works(id INTEGER PRIMARY KEY);
        """)

    def test_schema_join_window_and_json(self):
        schema = sql_reader.query(self.path, "")
        self.assertIn("media", dict(schema["rows"]))
        self.assertNotIn("works", dict(schema["rows"]))
        result = sql_reader.query(self.path, """
            WITH numbered AS (SELECT id, row_number() OVER (ORDER BY id) AS n FROM media)
            SELECT title, n FROM numbered JOIN media USING(id)
            WHERE id IN (SELECT value FROM json_each('[1,2]')) ORDER BY n
        """)
        self.assertEqual(result["rows"], [["first", 1], ["second", 2]], result)

    def test_no_write_admin_fields_cross_db_or_multi_statement(self):
        for sql in (
            "UPDATE media SET title='changed'",
            "WITH data AS (SELECT 1) DELETE FROM media RETURNING id",
            "SELECT 1; DELETE FROM media",
            "SELECT password_hash FROM media",
            "SELECT count(*) FROM admin_sessions",
            "WITH x AS (SELECT * FROM admin_sessions) SELECT * FROM x",
            "SELECT count(*) FROM works",
            "SELECT name FROM sqlite_master",
            "SELECT * FROM pragma_table_info('admin_sessions')",
            "PRAGMA query_only=OFF",
            "ATTACH DATABASE ':memory:' AS extra",
            "SELECT load_extension('disabled')",
        ):
            with self.subTest(sql=sql):
                result = sql_reader.query(self.path, sql)
                self.assertTrue(result["error"], result)
                self.assertFalse(result["rows"])
        self.assertEqual(sql_reader.query(self.path, "SELECT title FROM media ORDER BY id")["rows"],
                         [["first"], ["second"]])

    def test_large_results_have_continuation_and_aggregation_is_complete(self):
        sql = """WITH RECURSIVE series(x) AS (
            VALUES(1) UNION ALL SELECT x+1 FROM series WHERE x<501) """
        first = sql_reader.query(self.path, sql + "SELECT x FROM series ORDER BY x")
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["rows"]), 200)
        tail = sql_reader.query(self.path, sql + "SELECT x FROM series ORDER BY x LIMIT 200 OFFSET 400")
        self.assertFalse(tail["has_more"])
        self.assertEqual(tail["rows"][-1], [501])
        self.assertEqual(sql_reader.query(self.path, sql + "SELECT COUNT(*) FROM series")["rows"], [[501]])
