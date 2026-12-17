"""Causal SQLite query budget for large Windows descendant graphs."""

from __future__ import annotations

from contextlib import closing
import os
import sqlite3
import unittest
import uuid

import test_thread_database_cache as cache_fixture


NOW = 2_000_000_000_000
OLD = NOW - 1_801_000


@unittest.skipUnless(os.name == "nt" and cache_fixture.POWERSHELL.exists(), "Windows SQLite batch")
class DescendantBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.worker = cache_fixture.ThreadDatabaseCacheTests(methodName="runTest")
        self.worker.setUp()
        self.addCleanup(self.worker.doCleanups)
        self.parent = str(uuid.uuid4())
        self.latest_queries = 0
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("ALTER TABLE threads ADD COLUMN updated_at_ms")
            db.execute("ALTER TABLE threads ADD COLUMN recency_at")
            db.commit()

    def add_children(self, total: int, *, closed: bool = False) -> list[str]:
        ids = [str(uuid.uuid4()) for _ in range(total)]
        edges = []
        rows = []
        for i, child in enumerate(ids):
            # Mix direct children and grandchildren; do not model descendants
            # as a flat set of only immediate edges.
            parent = self.parent if i % 2 == 0 else ids[i - 1]
            edges.append((parent, child, "closed" if closed else "open"))
            missing = self.worker.home / "sessions" / f"absent-{child}.jsonl"
            rows.append((child, str(missing), OLD))
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.executemany("INSERT INTO thread_spawn_edges VALUES(?,?,?)", edges)
            db.executemany("INSERT INTO threads VALUES(?,?,'subagent','vscode',?,NULL)", rows)
            db.commit()
        return ids

    def probe(self, *, count: int, now: int = NOW, exact_queries: int | None = 2) -> dict:
        result = self.worker.ask("children", thread=self.parent, now=str(now))
        self.assertTrue(result["info"]["ok"], result)
        self.assertEqual(result["info"]["busy"], count > 0, result)
        self.assertEqual(result["info"]["count"], count, result)
        self.assertEqual(result["recursion"], 0, result)
        queries = result["queries"] - self.latest_queries
        self.latest_queries = result["queries"]
        if exact_queries is not None:
            # Count actual native SQLite invocations, not wall-clock timing:
            # exactly one schema read and one joined graph/metadata read.
            self.assertEqual(queries, exact_queries, result)
        return result

    def test_large_indexed_graph_has_constant_sqlite_reads_and_rearms_immediately(self) -> None:
        ids = self.add_children(130)
        self.assertEqual(self.probe(count=0)["unknown_since"], {})
        target = ids[-1]
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("UPDATE threads SET recency_at=? WHERE id=?", ((NOW + 1000) // 1000, target))
            db.commit()
        self.assertEqual(self.probe(count=1, now=NOW + 1000)["unknown_since"], {})
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("UPDATE threads SET recency_at=? WHERE id=?", ("not a timestamp", target))
            db.commit()
        self.assertEqual(self.probe(count=1, now=NOW + 1100)["unknown_since"], {target: NOW + 1100})
        self.assertEqual(self.probe(count=0, now=NOW + 1_801_101)["unknown_since"], {target: NOW + 1100})
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("UPDATE threads SET recency_at=NULL WHERE id=?", (target,))
            db.commit()
        self.assertEqual(self.probe(count=0)["unknown_since"], {})

    def test_row_cap_does_not_drop_unseen_active_children(self) -> None:
        # A query cap is not a no-work proof: a graph larger than the batch
        # ceiling must go through the full compatibility path.
        self.add_children(4098, closed=True)
        child = self.add_children(1)[0]
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("UPDATE threads SET updated_at_ms=? WHERE id=?", (NOW, child))
            db.commit()
        result = self.probe(count=1, exact_queries=None)
        self.assertGreater(result["queries"], 2, result)
        self.assertEqual(result["unknown_since"], {})

    def test_partial_thread_schema_does_not_release_active_graph(self) -> None:
        self.add_children(2)
        with closing(sqlite3.connect(self.worker.database)) as db:
            db.execute("ALTER TABLE threads DROP COLUMN source")
            db.commit()
        result = self.worker.ask("children", thread=self.parent, now=str(NOW))
        self.assertFalse(result["info"]["ok"], result)
        self.assertGreater(result["queries"], 2, result)


if __name__ == "__main__":
    unittest.main()
