import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import sync_mechanics_wiki as wiki


class WikiRefreshTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.index = self.root / "poe2" / "wiki-index.json"
        self.article = self.root / "poe2" / "wiki" / "damage.txt"
        self.article.parent.mkdir(parents=True)
        self.article.write_bytes(b"Last known revision")
        self.old = {"topic": "Damage", "id": "damage", "path": "poe2/wiki/damage.txt", "revision": 1,
                    "sha256": sha256(self.article.read_bytes()).hexdigest()}
        self.index.write_text(json.dumps({"retrieved": "2026-11-29", "articles": [self.old]}), encoding="utf-8")

    def fake_api(self, session, host, **params):
        if params.get("meta") == "siteinfo":
            return {"query": {"general": {"sitename": "Path of Exile 2 Wiki"}, "rightsinfo": {"url": "https://example.org/license"}}}
        if params["titles"] == "Damage":
            title = "Damage"
        else:
            return {"query": {"pages": [{"title": "Damage", "revisions": [{}]}, {"title": "Hit"}, self.page("Armour")]}}
        return {"query": {"pages": [self.page(title)]}}

    @staticmethod
    def page(title):
        return {"title": title, "revisions": [{"revid": 2, "timestamp": "2026-12-01T00:00:00Z",
                                                "slots": {"main": {"content": f"{title} reference text. " * 12}}}]}

    def test_malformed_topic_retains_verified_previous_revision(self):
        with patch.object(wiki, "api", side_effect=self.fake_api):
            result = wiki.download_game("poe2", {"general": ["Damage", "Hit", "Armour"]}, self.root)
        old, fresh = result["articles"]
        self.assertEqual((old["revision"], old["stale"], old["retrieved"]), (1, True, "2026-11-29"))
        self.assertEqual((fresh["revision"], fresh["retrieved"]), (2, result["attempted"]))
        self.assertNotIn("stale", fresh)
        self.assertEqual(result["retrieved"], "2026-11-29")
        retained, missing = result["unavailable"]
        self.assertTrue(retained["retained"])
        self.assertEqual(missing["topic"], "Hit")
        self.assertEqual(self.article.read_bytes(), b"Last known revision")

    def test_index_replace_failure_restores_article_bytes(self):
        original_index = self.index.read_bytes()
        write_atomically = wiki.write_atomically

        def reject_index(path, content):
            if path == self.index:
                raise OSError("Index is locked")
            write_atomically(path, content)

        with (patch.object(wiki, "api", side_effect=self.fake_api),
              patch.object(wiki, "write_atomically", side_effect=reject_index),
              self.assertRaisesRegex(OSError, "Index is locked")):
            wiki.download_game("poe2", {"general": ["Damage"]}, self.root)
        self.assertEqual(self.index.read_bytes(), original_index)
        self.assertEqual(self.article.read_bytes(), b"Last known revision")


if __name__ == "__main__":
    unittest.main()
