"""Tests for movies: classification, matching to Radarr, lists, requests and taste."""
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "t.db"))

from app import config, db, radarr, seerr, sonarr, taste, userreq, watch, web  # noqa: E402


_saved = {}


def setUpModule():
    config.DRY_RUN = True
    _saved["key"] = config.RADARR_API_KEY
    config.RADARR_API_KEY = "x"
    _saved["kids"] = config.RADARR_KIDS_ROOT
    config.RADARR_KIDS_ROOT = "/kids"
    config.MOVIES = True


def tearDownModule():
    config.RADARR_API_KEY = _saved["key"]
    config.RADARR_KIDS_ROOT = _saved["kids"]


RLIB = radarr.Library([
    {"tmdbId": 100, "title": "Dune: Part Two", "year": 2024, "collection": {"tmdbId": 726871}},
    {"tmdbId": 200, "title": "Ghost Cat Anzu", "originalTitle": "Bakeneko Anzu-chan", "year": 2024},
])
SLIB = sonarr.Library([{"tvdbId": 555, "title": "Chainsaw Man"}])


def movie(key="tmdbmovie:1", title="New Movie", tmdb=None, pop=50, date="2027-05-01", **info):
    return {"key": key, "kind": "movie", "title": title, "alt_titles": [], "start_date": date,
            "popularity": pop, "tmdb_id": tmdb, "info": {"genres": [], **info}}


def add(key, status, tmdb=None, title=None, **info):
    db.upsert_seen(key, "movie", title or key, [], "2027-05", 50, info, None, status, tmdb)
    db.set_fields(key, status=status, tmdb_id=tmdb)


class Classify(unittest.TestCase):
    def c(self, item):
        return watch.classify_new(item, SLIB, RLIB)

    def test_in_radarr_by_tmdb(self):
        self.assertEqual(self.c(movie(tmdb=100))[0], "covered")

    def test_in_radarr_by_title_and_year(self):
        self.assertEqual(self.c(movie(title="Ghost Cat Anzu", date="2024-07-19"))[0], "covered")

    def test_remake_with_other_year_is_new(self):
        self.assertEqual(self.c(movie(title="Ghost Cat Anzu", date="2031-01-01"))[0], "new")

    def test_collection_sequel_auto_approved(self):
        st, why = self.c(movie(title="Dune: Messiah", collection=726871))
        self.assertEqual(st, "approved")
        self.assertIn("Dune: Part Two", why)

    def test_anime_movie_of_show_in_sonarr_gets_dm(self):
        watch._map = {9: 555}
        st, why = self.c(movie(key="anilist:77", pop=10, anime=True,
                               relations=[{"type": "PARENT", "anilist_id": 9, "titles": []}]))
        self.assertEqual(st, "new")
        self.assertIn("Chainsaw Man", why)

    def test_unpopular_movie_is_quiet(self):
        self.assertEqual(self.c(movie(pop=config.MOVIE_MIN_POPULARITY_DM - 1))[0], "quiet")


class Match(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")

    def test_approve_tmdb_movie_lists_it_right_away(self):
        add("tmdbmovie:5", "pending", tmdb=5)
        with mock.patch.object(radarr, "sync_lists") as sync:
            watch.approve("tmdbmovie:5")
        self.assertEqual(db.get("tmdbmovie:5")["status"], "listed")
        sync.assert_called_once()

    def test_anime_movie_matched_by_lookup_then_added(self):
        add("anilist:88", "approved", title="Some Anime Movie", anime=True)
        with mock.patch.object(radarr, "library", return_value=RLIB), \
             mock.patch.object(sonarr, "library", return_value=SLIB), \
             mock.patch.object(radarr, "find_tmdb", return_value=(300, "Some Anime Movie")), \
             mock.patch.object(watch, "refresh_mapping"):
            watch.match()
            self.assertEqual(db.get("anilist:88")["status"], "listed")
            self.assertEqual(db.get("anilist:88")["tmdb_id"], 300)
            lib2 = radarr.Library([{"tmdbId": 300, "title": "Some Anime Movie", "year": 2027}])
            with mock.patch.object(radarr, "library", return_value=lib2):
                watch.match()
        self.assertEqual(db.get("anilist:88")["status"], "added")

    def test_movies_ignored_when_radarr_off(self):
        add("tmdbmovie:6", "approved", tmdb=6)
        with mock.patch.object(config, "RADARR_API_KEY", ""), \
             mock.patch.object(sonarr, "library", return_value=SLIB), \
             mock.patch.object(watch, "refresh_mapping"):
            watch.match()
        self.assertEqual(db.get("tmdbmovie:6")["status"], "approved")


class Lists(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")

    def test_family_goes_to_kids_list(self):
        add("tmdbmovie:7", "listed", tmdb=7, genres=["Family", "Animation"])
        add("tmdbmovie:8", "listed", tmdb=8, genres=["Action"])
        add("anilist:9", "listed", tmdb=9, genres=["Family"], anime=True)
        self.assertEqual([m["id"] for m in web.radarr_list("kids")], [7])
        self.assertEqual(sorted(m["id"] for m in web.radarr_list("movies")), [8, 9])

    def test_movies_not_on_sonarr_lists(self):
        add("tmdbmovie:10", "listed", tmdb=10)
        self.assertEqual(web.sonarr_list("tv"), [])


class Requests(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")
        db.conn().execute("DELETE FROM requests")

    def test_movie_request_files_as_movie(self):
        add("tmdbmovie:11", "quiet", tmdb=11)
        row = db.request_put("tmdbmovie:11", 4, "friend", "held")
        with mock.patch.object(config, "DRY_RUN", False), \
             mock.patch.object(seerr, "movie", return_value={"mediaInfo": None}), \
             mock.patch.object(seerr, "create_request", return_value={"id": 99, "status": 2}) as cr, \
             mock.patch("app.notify.tell"):
            r = userreq.file_one(row)
        cr.assert_called_once_with(11, None, 4, media="movie")
        self.assertEqual(r["status"], "filed")

    def test_movie_already_available(self):
        add("tmdbmovie:12", "quiet", tmdb=12)
        row = db.request_put("tmdbmovie:12", 4, "friend", "held")
        with mock.patch.object(seerr, "movie", return_value={"mediaInfo": {"status": 5}}), \
             mock.patch("app.notify.tell"):
            r = userreq.file_one(row)
        self.assertEqual(r["status"], "onitsway")


class Taste(unittest.TestCase):
    PROFILE = {"at": 0, "anime": {"total": 0, "genres": {}, "studios": {}, "tvdb": {}},
               "tv": {"total": 0, "genres": {}, "studios": {}, "tvdb": {}},
               "movie": {"total": 50, "genres": {"action": 40, "sci-fi": 30}, "studios": {}, "tvdb": {}}}

    def test_movie_scored_against_movie_plays(self):
        m = taste.score({"kind": "movie", "info": {"genres": ["Action", "Science Fiction"]}}, self.PROFILE)
        self.assertGreater(m["score"], 80)

    def test_anime_movie_falls_back_to_movie_plays(self):
        m = taste.score({"kind": "movie", "info": {"genres": ["Action"], "anime": True}}, self.PROFILE)
        self.assertIsNotNone(m)


if __name__ == "__main__":
    unittest.main()
