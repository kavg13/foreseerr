import unittest

from app import config, web


class ListKey(unittest.TestCase):
    def setUp(self):
        self._k = config.LIST_KEY

    def tearDown(self):
        config.LIST_KEY = self._k

    def test_no_key_configured_means_lists_off(self):
        config.LIST_KEY = ""
        self.assertFalse(web._list_key_ok({}))
        self.assertFalse(web._list_key_ok({"k": [""]}))

    def test_key_must_match(self):
        config.LIST_KEY = "s3cret"
        self.assertTrue(web._list_key_ok({"k": ["s3cret"]}))
        self.assertFalse(web._list_key_ok({"k": ["s3cre"]}))
        self.assertFalse(web._list_key_ok({}))


class Links(unittest.TestCase):
    def test_only_http_links(self):
        self.assertEqual(web._web_url("https://anilist.co/anime/1"), "https://anilist.co/anime/1")
        self.assertEqual(web._web_url("HTTP://x.y/z"), "HTTP://x.y/z")
        for bad in ("javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "//evil", "", None, 5):
            self.assertIsNone(web._web_url(bad), bad)


if __name__ == "__main__":
    unittest.main()
