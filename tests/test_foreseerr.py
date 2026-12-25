"""Offline tests for sign-in, requests and the web API."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "t.db"))
os.environ["DRY_RUN"] = "false"
os.environ["LIST_KEY"] = "sekrit"
os.environ["WEB_PORT"] = "8797"
os.environ["ALLOWED_HOSTS"] = "127.0.0.1:8797"

from app import auth, config, db, notify, seerr, userreq, web  # noqa: E402

def setUpModule():
    config.DRY_RUN = False


config.LIST_KEY = "sekrit"
config.WEB_PORT = 8797
config.ALLOWED_HOSTS = ["127.0.0.1:8797"]

USERS = [
    {"id": 1, "plexId": 111, "displayName": "admin", "permissions": 2, "email": "k@x"},
    {"id": 7, "plexId": 777, "displayName": "friend", "permissions": 32, "email": "f@x"},
]


def add_item(key, title="Show", kind="anime", status="backlog", tvdb=None, info=None):
    db.upsert_seen(key, kind, title, [], "2027-04", 5000, info or {}, tvdb, status)
    db.set_fields(key, status=status, tvdb_id=tvdb)


class Seasons(unittest.TestCase):
    def test_up_to_target(self):
        d = {"seasons": [{"seasonNumber": 0}, {"seasonNumber": 1}, {"seasonNumber": 2}],
             "mediaInfo": {"seasons": [{"seasonNumber": 1, "status": 5}]}}
        self.assertEqual(userreq._seasons(d, 2)[0], [2])

    def test_target_not_listed_yet(self):
        d = {"seasons": [{"seasonNumber": 1}]}
        self.assertIsNone(userreq._seasons(d, 3)[0])

    def test_all_when_unknown(self):
        d = {"seasons": [{"seasonNumber": 1}, {"seasonNumber": 2}]}
        self.assertEqual(userreq._seasons(d, None)[0], [1, 2])


class Filing(unittest.TestCase):
    def setUp(self):
        db.conn().execute("DELETE FROM items")
        db.conn().execute("DELETE FROM requests")
        self.told = []
        self.p = [mock.patch.object(notify, "tell", side_effect=lambda *a, **k: self.told.append(a)),
                  mock.patch.object(seerr, "users", return_value=USERS)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def _file(self, resolve, tv=None, create=None):
        with mock.patch.object(userreq, "resolve", return_value=resolve), \
             mock.patch.object(seerr, "tv", return_value=tv or {}), \
             mock.patch.object(seerr, "create_request", return_value=create or {}) as cr:
            row = db.request_put("anilist:1", 7, "friend", "held")
            out = userreq.file_one(row)
        return out, cr

    def test_held_without_tmdb(self):
        add_item("anilist:1")
        out, cr = self._file((None, None, None))
        self.assertEqual(out["status"], "held")
        self.assertIn("TMDB", out["message"])
        cr.assert_not_called()

    def test_files_under_user(self):
        add_item("anilist:1", tvdb=5)
        tv = {"externalIds": {"tvdbId": 5}, "seasons": [{"seasonNumber": 1}]}
        out, cr = self._file((5, 99, None), tv, {"id": 321, "status": 1})
        cr.assert_called_once_with(99, [1], 7)
        self.assertEqual(out["status"], "filed")
        self.assertEqual(out["seerr_request_id"], 321)
        self.assertIn("approval", out["message"])
        self.assertTrue(self.told)

    def test_already_on_its_way(self):
        add_item("anilist:1", tvdb=5)
        tv = {"externalIds": {"tvdbId": 5}, "seasons": [{"seasonNumber": 1}],
              "mediaInfo": {"seasons": [{"seasonNumber": 1, "status": 3}]}}
        out, cr = self._file((5, 99, None), tv)
        self.assertEqual(out["status"], "onitsway")
        cr.assert_not_called()

    def test_waits_for_tvdb_link(self):
        add_item("anilist:1")
        out, _ = self._file((None, 99, None), {"externalIds": {}})
        self.assertEqual(out["status"], "held")

    def test_cancel_only_while_held(self):
        add_item("anilist:2")
        db.request_put("anilist:2", 7, "friend", "held")
        self.assertTrue(userreq.cancel("anilist:2", 7))
        db.request_put("anilist:2", 7, "friend", "filed")
        self.assertFalse(userreq.cancel("anilist:2", 7))

    def test_cannot_request_show_in_library(self):
        add_item("anilist:3", status="covered")
        row, err = userreq.request("anilist:3", 7, "friend")
        self.assertIsNone(row)
        self.assertTrue(err)


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = web.serve()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        db.conn().execute("DELETE FROM items")
        db.conn().execute("DELETE FROM requests")
        self.p = mock.patch.object(seerr, "users", return_value=USERS)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def _req(self, path, body=None, cookie=None, ctype="application/json", origin=None):
        h = {}
        if body is not None:
            h["Content-Type"] = ctype
        if cookie:
            h["Cookie"] = f"{auth.COOKIE}={cookie}"
        if origin:
            h["Origin"] = origin
        r = urllib.request.Request(f"http://127.0.0.1:8797{path}", headers=h,
                                   data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(r) as f:
                return f.status, f.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def _session(self, seerr_id):
        u = next(x for x in USERS if x["id"] == seerr_id)
        return auth.new_session(u, {"thumb": None})

    def test_needs_sign_in(self):
        self.assertEqual(self._req("/api/items")[0], 401)
        self.assertEqual(self._req("/action", {"op": "approve", "key": "x"})[0], 401)
        self.assertEqual(self._req("/")[0], 200)  # page shell shows the sign-in screen

    def test_list_needs_key(self):
        self.assertEqual(self._req("/sonarr/anime.json")[0], 403)
        self.assertEqual(self._req("/sonarr/anime.json?k=sekrit")[0], 200)

    def test_friend_cannot_admin(self):
        add_item("anilist:5")
        tok = self._session(7)
        self.assertEqual(self._req("/action", {"op": "approve", "key": "anilist:5"}, tok)[0], 403)
        self.assertEqual(db.get("anilist:5")["status"], "backlog")

    def test_friend_view_hides_covered_and_reasons(self):
        add_item("anilist:6", status="covered")
        add_item("anilist:7")
        db.set_fields("anilist:7", reason="found on the first run")
        st, body = self._req("/api/items", cookie=self._session(7))
        items = json.loads(body)["items"]
        self.assertEqual([i["key"] for i in items], ["anilist:7"])
        self.assertNotIn("reason", items[0])

    def test_admin_sees_requesters(self):
        add_item("anilist:8")
        db.request_put("anilist:8", 7, "friend", "held", "waiting")
        items = json.loads(self._req("/api/items", cookie=self._session(1))[1])["items"]
        self.assertEqual(items[0]["requests"][0]["name"], "friend")

    def test_csrf(self):
        tok = self._session(1)
        add_item("anilist:9")
        self.assertEqual(self._req("/action", {"op": "skip", "key": "anilist:9"}, tok,
                                   origin="https://evil.example")[0], 403)
        self.assertEqual(self._req("/action", {"op": "skip", "key": "anilist:9"}, tok,
                                   ctype="application/x-www-form-urlencoded")[0], 415)
        self.assertEqual(db.get("anilist:9")["status"], "backlog")

    def test_request_flow_via_api(self):
        add_item("anilist:10")
        tok = self._session(7)
        with mock.patch.object(userreq, "file_one", return_value=None):
            st, body = self._req("/action", {"op": "request", "key": "anilist:10"}, tok)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["item"]["mine"]["status"], "held")

    def test_removed_user_loses_access(self):
        tok = self._session(7)
        with mock.patch.object(seerr, "users", return_value=USERS[:1]):
            self.assertEqual(self._req("/api/items", cookie=tok)[0], 401)

    def test_logout(self):
        tok = self._session(7)
        self._req("/auth/logout", {}, tok)
        self.assertEqual(self._req("/api/items", cookie=tok)[0], 401)


if __name__ == "__main__":
    unittest.main()
