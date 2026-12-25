"""Offline tests: python -m unittest discover -s tests"""
import os
import tempfile
import unittest
from unittest import mock

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["DRY_RUN"] = "true"

from app import config, db, sonarr, watch  # noqa: E402


def setUpModule():
    config.DRY_RUN = True


def item(key, title, kind="anime", pop=5000, rels=None, tvdb=None, start="2027-01-05", alts=None):
    return {"key": key, "kind": kind, "title": title, "alt_titles": alts or [], "start_date": start,
            "popularity": pop, "tvdb_id": tvdb, "info": {"relations": rels or []}}


LIB = sonarr.Library([
    {"tvdbId": 100, "title": "Frieren: Beyond Journey's End",
     "alternateTitles": [{"title": "Sousou no Frieren"}]},
    {"tvdbId": 200, "title": "MARRIAGETOXIN", "alternateTitles": []},
])


class Classify(unittest.TestCase):
    def setUp(self):
        watch._map = {11: 200}

    def test_in_sonarr_by_tvdb(self):
        self.assertEqual(watch.classify_new(item("a:1", "x", tvdb=100), LIB)[0], "covered")

    def test_in_sonarr_by_title(self):
        self.assertEqual(watch.classify_new(item("a:2", "Sousou no Frieren"), LIB)[0], "covered")

    def test_sequel_auto_approved(self):
        rel = [{"type": "PREQUEL", "anilist_id": 11, "titles": ["MARRIAGETOXIN"]}]
        st, why = watch.classify_new(item("a:3", "MARRIAGETOXIN Season 2", rels=rel), LIB)
        self.assertEqual(st, "approved")
        self.assertIn("MARRIAGETOXIN", why)

    def test_sequel_by_title_only(self):
        rel = [{"type": "PREQUEL", "anilist_id": 999, "titles": ["Sousou no Frieren"]}]
        self.assertEqual(watch.classify_new(item("a:4", "Frieren 3", rels=rel), LIB)[0], "approved")

    def test_spinoff_is_not_sequel(self):
        rel = [{"type": "SPIN_OFF", "anilist_id": 11, "titles": ["MARRIAGETOXIN"]}]
        self.assertEqual(watch.classify_new(item("a:5", "Toxin Gaiden", rels=rel), LIB)[0], "new")

    def test_unpopular_is_quiet(self):
        self.assertEqual(watch.classify_new(item("a:6", "Obscure", pop=10), LIB)[0], "quiet")

    def test_tv_never_quiet(self):
        self.assertEqual(watch.classify_new(item("t:1", "Show", kind="tv", pop=10), LIB)[0], "new")


class Match(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")
        watch._map = {}

    def _add(self, it, status):
        db.upsert_seen(it["key"], it["kind"], it["title"], it["alt_titles"], it["start_date"],
                       it["popularity"], it["info"], it["tvdb_id"], status)

    def test_approved_gets_listed_then_added(self):
        self._add(item("anilist:1", "Kagurabachi"), "approved")
        with mock.patch.object(sonarr, "library", return_value=LIB), \
             mock.patch.object(sonarr, "find_tvdb", return_value=(555, "Kagurabachi")), \
             mock.patch.object(watch, "refresh_mapping"):
            self.assertEqual(watch.match(), 1)
            self.assertEqual(db.get("anilist:1")["status"], "listed")
            lib2 = sonarr.Library([{"tvdbId": 555, "title": "Kagurabachi"}])
            with mock.patch.object(sonarr, "library", return_value=lib2):
                watch.match()
        self.assertEqual(db.get("anilist:1")["status"], "added")

    def test_pending_found_in_sonarr_is_covered(self):
        self._add(item("anilist:2", "X", tvdb=100), "pending")
        with mock.patch.object(sonarr, "library", return_value=LIB), \
             mock.patch.object(watch, "refresh_mapping"):
            watch.match()
        self.assertEqual(db.get("anilist:2")["status"], "covered")

    def test_unmatched_old_approval_expires(self):
        self._add(item("anilist:3", "Gone", start="2020-01-01"), "approved")
        with mock.patch.object(sonarr, "library", return_value=LIB), \
             mock.patch.object(sonarr, "find_tvdb", return_value=None), \
             mock.patch.object(watch, "refresh_mapping"):
            watch.match()
        self.assertEqual(db.get("anilist:3")["status"], "expired")

    def test_skip_and_approve_with_known_tvdb(self):
        self._add(item("anilist:4", "A", tvdb=777), "pending")
        self._add(item("anilist:5", "B"), "pending")
        watch.approve("anilist:4")
        watch.skip("anilist:5")
        self.assertEqual(db.get("anilist:4")["status"], "listed")
        self.assertEqual(db.get("anilist:5")["status"], "skipped")


class Undo(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")

    def _add(self, key, status, tvdb=None):
        it = item(key, key, tvdb=tvdb)
        db.upsert_seen(key, "anime", key, [], None, 1, {}, tvdb, status)

    def test_undo_skip_from_backlog(self):
        self._add("a:1", "backlog")
        watch.skip("a:1")
        self.assertEqual(watch.undo("a:1"), "backlog")
        self.assertEqual(db.get("a:1")["status"], "backlog")

    def test_undo_dm_decision_goes_undecided(self):
        self._add("a:2", "pending")
        watch.skip("a:2")
        self.assertEqual(watch.undo("a:2"), "undecided")

    def test_undo_listed(self):
        self._add("a:3", "quiet", tvdb=42)
        watch.approve("a:3")
        self.assertEqual(db.get("a:3")["status"], "listed")
        self.assertEqual(watch.undo("a:3"), "quiet")

    def test_undo_auto_approved_sequel(self):
        self._add("a:4", "approved")  # auto-approved: no previous status
        self.assertEqual(watch.undo("a:4"), "undecided")

    def test_cannot_undo_added(self):
        self._add("a:5", "added")
        self.assertIsNone(watch.undo("a:5"))
        self.assertEqual(db.get("a:5")["status"], "added")

    def test_double_click_keeps_prev(self):
        self._add("a:6", "backlog")
        watch.skip("a:6")
        watch.skip("a:6")
        self.assertEqual(watch.undo("a:6"), "backlog")


class Lookup(unittest.TestCase):
    def test_key_rejects_nicknames(self):
        self.assertEqual(sonarr.key("キミ戦 3"), "")
        self.assertEqual(sonarr.key("=3"), "")
        self.assertEqual(sonarr.key("葬送のフリーレン"), "")
        self.assertEqual(sonarr.key("Kagurabachi"), "kagurabachi")

    def _lookup(self, results):
        return mock.patch.object(sonarr, "lookup", return_value=results)

    def test_no_match_on_stripped_native_title(self):
        res = [{"tvdbId": 270982, "title": "=3", "year": 2009, "status": "ended"}]
        with self._lookup(res):
            self.assertIsNone(sonarr.find_tvdb(["Our Last Crusade III", "キミ戦 3"]))

    def test_unknown_year_needs_upcoming(self):
        old = [{"tvdbId": 1, "title": "Akira", "year": 1988, "status": "ended"}]
        new = [{"tvdbId": 2, "title": "Akira", "year": 0, "status": "upcoming"}]
        with self._lookup(old):
            self.assertIsNone(sonarr.find_tvdb(["Akira"]))
        with self._lookup(new):
            self.assertEqual(sonarr.find_tvdb(["Akira"])[0], 2)

    def test_year_window(self):
        res = [{"tvdbId": 3, "title": "Baywatch", "year": 1989, "status": "ended"},
               {"tvdbId": 4, "title": "Baywatch", "year": 2027, "status": "upcoming"}]
        with self._lookup(res):
            self.assertEqual(sonarr.find_tvdb(["Baywatch"], 2027)[0], 4)


class Norm(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(sonarr.norm("Hirayasumi (2027)"), "hirayasumi")
        self.assertEqual(sonarr.norm("Spice & Wolf"), sonarr.norm("spice and wolf"))


if __name__ == "__main__":
    unittest.main()
