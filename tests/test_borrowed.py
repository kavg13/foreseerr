"""Tests for taste matching, drip-feed, cancelled shows and MyAnimeList merging."""
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "t.db"))

from app import config, db, sources, taste, watch, web  # noqa: E402


def setUpModule():
    config.DRY_RUN = True


def add(key, kind="anime", status="backlog", tvdb=None, info=None, title=None):
    db.upsert_seen(key, kind, title or key, [], "2027-04", 100, info or {}, tvdb, status)
    db.set_fields(key, status=status, tvdb_id=tvdb)


PROFILE = {"at": 0,
           "anime": {"total": 100, "genres": {"action": 80, "fantasy": 60, "comedy": 20, "romance": 5},
                     "studios": {"mappa": 40, "gohands": 10}, "tvdb": {555: "Jujutsu Kaisen"}},
           "tv": {"total": 0, "genres": {}, "studios": {}, "tvdb": {}}}


class Taste(unittest.TestCase):
    def test_canon(self):
        self.assertEqual(taste.canon(["Animation", "Action & Adventure", "Sci-Fi & Fantasy", "Anime"]),
                         {"action", "adventure", "sci-fi", "fantasy"})

    def item(self, genres, studio="", tvdb=None, rels=None, kind="anime"):
        return {"kind": kind, "tvdb_id": tvdb, "info": {"genres": genres, "studio": studio, "relations": rels or []}}

    def test_good_fit_scores_high(self):
        hi = taste.score(self.item(["Action", "Fantasy"], "MAPPA"), PROFILE)["score"]
        lo = taste.score(self.item(["Romance", "Slice of Life"], "Unknown"), PROFILE)["score"]
        self.assertGreater(hi, 90)
        self.assertLess(lo, 20)

    def test_watched_earlier_season(self):
        m = taste.score(self.item(["Romance"], tvdb=555), PROFILE)
        self.assertGreaterEqual(m["score"], 97)
        self.assertIn("Jujutsu Kaisen", m["why"])

    def test_prequel_via_relation(self):
        watch._map = {42: 555}
        m = taste.score(self.item(["Romance"], rels=[{"type": "PREQUEL", "anilist_id": 42, "titles": []}]), PROFILE)
        self.assertGreaterEqual(m["score"], 97)

    def test_single_genre_is_not_perfect(self):
        one = taste.score(self.item(["Fantasy"]), PROFILE)["score"]
        three = taste.score(self.item(["Action", "Fantasy", "Comedy"]), PROFILE)["score"]
        self.assertLess(one, 75)
        self.assertGreater(three, one)

    def test_no_history_for_kind(self):
        self.assertIsNone(taste.score(self.item(["Drama"], kind="tv"), PROFILE))


class Drip(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")

    def test_list_serves_batch_in_order(self):
        for i in range(15):
            add(f"anilist:{i}", status="listed", tvdb=1000 + i)
            db.set_fields(f"anilist:{i}", listed_at=100 + i)
        with mock.patch.object(config, "DRIP_BATCH", 10):
            got = [x["tvdbId"] for x in web.sonarr_list("anime")]
            self.assertEqual(got, list(range(1000, 1010)))
            self.assertEqual(web.sonarr_list("tv"), [])

    def test_drip_syncs_only_when_due(self):
        add("anilist:1", status="listed", tvdb=1)
        db.kv_set("synced_at", 0)
        with mock.patch.object(watch.sonarr, "sync_lists") as s:
            watch.drip()
            s.assert_called_once()


class Cancelled(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")
        db.conn().execute("DELETE FROM requests")

    def test_cancelled_anilist_show(self):
        add("anilist:7", status="approved")
        add("anilist:8", status="approved")
        db.request_put("anilist:7", 3, "friend", "held")
        with mock.patch.object(sources, "anilist_status", return_value={7: "CANCELLED", 8: "RELEASING"}), \
             mock.patch("app.notify.tell") as tell:
            watch.check_cancelled(seen=set())
        self.assertEqual(db.get("anilist:7")["status"], "cancelled")
        self.assertEqual(db.get("anilist:8")["status"], "approved")
        self.assertEqual(db.request_get("anilist:7", 3)["status"], "cancelled")
        tell.assert_called_once()

    def test_seen_shows_not_checked(self):
        add("anilist:9", status="backlog")
        with mock.patch.object(sources, "anilist_status", return_value={}) as st:
            watch.check_cancelled(seen={"anilist:9"})
        st.assert_not_called()


class BadTvdb(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")
        db.kv_set("bad_tvdb", "[]")

    def test_stale_listed_with_removed_id_goes_back(self):
        add("anilist:20", status="listed", tvdb=464933, title="Teenage Mercenary")
        db.set_fields("anilist:20", listed_at=0)
        lib = watch.sonarr.Library([])
        with mock.patch.object(watch.sonarr, "library", return_value=lib), \
             mock.patch.object(watch.sonarr, "tvdb_exists", return_value=False), \
             mock.patch.object(watch, "refresh_mapping"), \
             mock.patch("app.userreq.process_held"):
            watch.match()
        it = db.get("anilist:20")
        self.assertEqual(it["status"], "approved")
        self.assertIsNone(it["tvdb_id"])
        self.assertIn(464933, watch.bad_tvdb())

    def test_approve_checks_id(self):
        add("anilist:21", status="backlog", tvdb=999)
        with mock.patch.object(watch.sonarr, "tvdb_exists", return_value=False):
            watch.approve("anilist:21")
        self.assertEqual(db.get("anilist:21")["status"], "approved")
        self.assertIsNone(watch.good(999))


class MalMap(unittest.TestCase):
    def test_mal_key_uses_mal_map(self):
        watch._mal_map[5114] = 85249
        watch._mal_tmdb[5114] = (31911, 1)
        self.assertEqual(watch.mapped_tvdb({"key": "mal:5114"}), 85249)
        self.assertEqual(watch.mapped_tmdb({"key": "mal:5114"}), (31911, 1))

    def test_mal_source_fails_quietly(self):
        with mock.patch.object(config, "MAL_CLIENT_ID", ""), \
             mock.patch.object(sources.net, "get", side_effect=TimeoutError("down")):
            self.assertEqual(list(sources.mal_upcoming()), [])


if __name__ == "__main__":
    unittest.main()


class Labels(unittest.TestCase):
    def test_anilist(self):
        from app import labels
        m = {"genres": ["Action", "Ecchi", "Mahou Shoujo"], "countryOfOrigin": "CN", "source": "WEB_NOVEL",
             "tags": [{"name": "Isekai", "rank": 90, "isMediaSpoiler": False},
                      {"name": "Seinen", "rank": 80, "isMediaSpoiler": False},
                      {"name": "Harem", "rank": 30, "isMediaSpoiler": False},
                      {"name": "Time Loop", "rank": 95, "isMediaSpoiler": True}]}
        got = [(l["t"], l["c"]) for l in labels.from_anilist(m)]
        self.assertEqual(got, [("Seinen", "demo"), ("Isekai", "premise"), ("Magical Girl", "premise"),
                               ("Ecchi", "vibe"), ("Donghua", "origin"), ("Web novel", "source")])

    def test_mal_names(self):
        from app import labels
        got = {l["t"] for l in labels.derive(["Shounen", "Idols (Female)", "CGDCT", "Girls Love", "Gourmet"])}
        self.assertEqual(got, {"Shōnen", "Idol", "Cute Girls Doing Cute Things", "Yuri / GL", "Cooking"})


class Titles(unittest.TestCase):
    def test_suffix(self):
        from app import titles
        self.assertEqual(titles.suffix("Tensei Shitara Ken Deshita 3rd Season"), " Season 3")
        self.assertEqual(titles.suffix("Kimi to Boku no Saigo no Senjou Season III"), " Season 3")
        self.assertEqual(titles.suffix("One Punch Man Season 3 Part 2"), " Season 3 Part 2")
        self.assertEqual(titles.suffix("Kono Subarashii Sekai ni Shukufuku wo! 4"), " Season 4")
        self.assertEqual(titles.suffix("Kagurabachi"), "")
        self.assertEqual(titles.suffix("[Oshi no Ko] Final Season"), " Final Season")
        self.assertEqual(titles._with_suffix("JUJUTSU KAISEN", "Jujutsu Kaisen: Shimetsu Kaiyuu - Kouhen"),
                         "JUJUTSU KAISEN: Shimetsu Kaiyuu - Kouhen")
        self.assertEqual(titles._with_suffix("Mushoku Tensei: Jobless Reincarnation",
                                             "Mushoku Tensei III: Isekai Ittara Honki Dasu Part 2"),
                         "Mushoku Tensei: Jobless Reincarnation Season 3 Part 2")

    def test_english_from_tmdb(self):
        from app import titles, seerr
        it = {"key": "anilist:77", "kind": "anime", "title": "Tensei Shitara Ken Deshita 3rd Season",
              "alt_titles": [], "tvdb_id": None, "info": {"has_en": False}}
        watch._tmdb[77] = (999, 3)
        with mock.patch.object(seerr, "tv", return_value={"name": "Reincarnated as a Sword"}):
            self.assertEqual(titles.english(it), ("Reincarnated as a Sword Season 3", "TMDB"))

    def test_keeps_anilist_english(self):
        from app import titles
        self.assertIsNone(titles.english({"key": "anilist:1", "kind": "anime", "info": {"has_en": True}}))

    def test_display_and_aka(self):
        from app import titles
        db.conn().execute("DELETE FROM items")
        add("anilist:78", title="Tensei Shitara Ken Deshita 3rd Season")
        db.set_fields("anilist:78", alt_titles='["転生したら剣でした 3"]')
        titles._store("anilist:78", "Reincarnated as a Sword Season 3", "TMDB")
        web._EN["at"] = 0
        it = db.get("anilist:78")
        self.assertEqual(web.display_title(it), "Reincarnated as a Sword Season 3")
        self.assertEqual(web.aka(it), ["Tensei Shitara Ken Deshita 3rd Season", "転生したら剣でした 3"])

    def test_every_label_described(self):
        from app import labels
        names = {v[0] for v in labels._ALIASES.values()} | {v[0] for v in labels._COUNTRY.values()} | set(labels._SOURCE.values())
        self.assertEqual([n for n in names if not labels.describe(n)], [])
