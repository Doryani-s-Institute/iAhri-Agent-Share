"""Offline unit tests for starter wiki downloads in sync_mechanics_wiki.py."""

from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
POE_KNOWLEDGE_DIR = FRAMEWORK_ROOT / "poe-knowledge"
if str(POE_KNOWLEDGE_DIR) not in sys.path:
    sys.path.insert(0, str(POE_KNOWLEDGE_DIR))

import sync_mechanics_wiki as wiki_sync


SITE_TITLES = {
    "www.poewiki.net": "Path of Exile Wiki",
    "www.poe2wiki.net": "Path of Exile 2 Wiki",
}
LICENSE_URL = "https://creativecommons.org/licenses/by-nc-sa/3.0/"


def make_wikitext(title):
    return (
        f"'''{title}''' is a core Path of Exile game mechanic documented in this "
        f"test fixture with enough text to satisfy the minimum article length check."
    )


def build_article_file(root, game, topic, category, *, body=None, stale=False, retrieved="2026-12-01", revid=100):
    slug = "".join(ch if ch.isalnum() else "-" for ch in topic.lower()).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    relative = f"{game}/wiki/{slug}.txt"
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    text = body if body is not None else (
        f"# {topic}\n\nGame: {game}\n"
        f"Source: https://{wiki_sync.HOSTS[game]}/w/index.php?title={topic}&oldid={revid}\n"
        f"Contributors: https://{wiki_sync.HOSTS[game]}/w/index.php?title={topic}&action=history\n"
        f"Revision timestamp (UTC): 2026-12-01T00:00:00Z\n"
        f"License: {LICENSE_URL}\n"
        f"Format: MediaWiki wikitext with templates unexpanded.\n"
        f"Game patch: unspecified by the archive. Check the article and patch notes before use.\n\n"
        f"{make_wikitext(topic)}\n"
    )
    content = text.encode("utf-8")
    path.write_bytes(content)
    entry = {
        "id": slug,
        "category": category,
        "topic": topic,
        "title": topic,
        "path": relative,
        "source": f"https://{wiki_sync.HOSTS[game]}/w/index.php?title={topic}&oldid={revid}",
        "history": f"https://{wiki_sync.HOSTS[game]}/w/index.php?title={topic}&action=history",
        "revision": revid,
        "format": "wikitext",
        "revision_timestamp": "2026-12-01T00:00:00Z",
        "sha256": sha256(content).hexdigest(),
        "retrieved": retrieved,
    }
    if stale:
        entry["stale"] = True
    return path, entry


def make_mock_api(calls, *, missing_titles=None, fail_titles=None, short_titles=None, siteinfo_error=None):
    missing_titles = set(missing_titles or ())
    fail_titles = dict(fail_titles or {})
    short_titles = set(short_titles or ())

    def fake_api(_session, host, **params):
        calls.append((host, dict(params)))
        if params.get("meta") == "siteinfo":
            if siteinfo_error is not None:
                if callable(siteinfo_error):
                    siteinfo_error(host)
                else:
                    raise siteinfo_error
            return {
                "query": {
                    "general": {"sitename": SITE_TITLES[host]},
                    "rightsinfo": {"url": LICENSE_URL},
                }
            }
        titles = params["titles"].split("|")
        for title in titles:
            if title in fail_titles:
                raise fail_titles[title]
        pages = []
        for idx, title in enumerate(titles, start=1):
            if title in missing_titles:
                pages.append({"title": title, "missing": True})
                continue
            body = "too short" if title in short_titles else make_wikitext(title)
            pages.append({
                "title": title,
                "revisions": [{
                    "revid": 500 + idx,
                    "timestamp": "2026-12-26T00:00:00Z",
                    "slots": {"main": {"content": body}},
                }],
            })
        return {"query": {"pages": pages}}

    return fake_api


class StarterWikiTests(unittest.TestCase):
    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory()
        self.temp_knowledge = Path(self._tempdir.name)
        for section in ("mechanics", "crafting"):
            target_dir = self.temp_knowledge / section
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(
                POE_KNOWLEDGE_DIR / section / "wiki-topics.json",
                target_dir / "wiki-topics.json",
            )

    def tearDown(self):
        self._tempdir.cleanup()

    def _read_index(self, section, game):
        return json.loads((self.temp_knowledge / section / game / "wiki-index.json").read_text(encoding="utf-8"))

    def _write_index(self, section, game, payload):
        path = self.temp_knowledge / section / game / "wiki-index.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def test_select_starter_topics_matches_registered_topics_for_both_games(self):
        mechanics_topics = json.loads(
            (self.temp_knowledge / "mechanics" / "wiki-topics.json").read_text(encoding="utf-8")
        )
        crafting_topics = json.loads(
            (self.temp_knowledge / "crafting" / "wiki-topics.json").read_text(encoding="utf-8")
        )

        for game in ("poe1", "poe2"):
            self.assertEqual(
                wiki_sync.select_starter_topics("mechanics", mechanics_topics[game]),
                {"damage": ["Damage"], "defence": ["Armour"], "skills": ["Skill gem"]},
            )
            self.assertEqual(
                wiki_sync.select_starter_topics("crafting", crafting_topics[game]),
                {"crafting": ["Chaos Orb", "Essence"]},
            )

        with self.assertRaises(ValueError):
            wiki_sync.select_starter_topics("mechanics", {"damage": ["Damage"], "defence": ["Armour"]})

    def test_starter_fresh_download_both_games_and_repeat_uses_no_network(self):
        calls = []
        fake_api = make_mock_api(calls)

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()) as mock_session, \
                patch.object(wiki_sync, "api", side_effect=fake_api):
            code = wiki_sync.main(["--starter"])

        self.assertEqual(code, 0)
        self.assertEqual(mock_session.call_count, 2)
        for game in ("poe1", "poe2"):
            index = self._read_index("mechanics", game)
            self.assertEqual([row["topic"] for row in index["articles"]], ["Damage", "Armour", "Skill gem"])
            self.assertEqual(index["unavailable"], [])
            self.assertIsNotNone(index["retrieved"])
            for row in index["articles"]:
                article_path = self.temp_knowledge / "mechanics" / row["path"]
                self.assertTrue(article_path.is_file())
                self.assertEqual(sha256(article_path.read_bytes()).hexdigest(), row["sha256"])

        before_bytes = {
            game: (self.temp_knowledge / "mechanics" / game / "wiki-index.json").read_bytes()
            for game in ("poe1", "poe2")
        }

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", side_effect=AssertionError("must not create session")), \
                patch.object(wiki_sync, "api", side_effect=AssertionError("must not call api")):
            repeat_code = wiki_sync.main(["--starter"])

        self.assertEqual(repeat_code, 0)
        for game in ("poe1", "poe2"):
            self.assertEqual(
                (self.temp_knowledge / "mechanics" / game / "wiki-index.json").read_bytes(),
                before_bytes[game],
            )

    def test_starter_works_with_section_crafting_and_single_game(self):
        calls = []
        fake_api = make_mock_api(calls)

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api):
            code = wiki_sync.main(["poe2", "--section", "crafting", "--starter"])

        self.assertEqual(code, 0)
        self.assertFalse((self.temp_knowledge / "crafting" / "poe1" / "wiki-index.json").exists())
        index = self._read_index("crafting", "poe2")
        self.assertEqual([row["topic"] for row in index["articles"]], ["Chaos Orb", "Essence"])
        self.assertEqual(index["unavailable"], [])

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", side_effect=AssertionError("repeat must not use network")), \
                patch.object(wiki_sync, "api", side_effect=AssertionError("repeat must not call api")):
            repeat_code = wiki_sync.main(["poe2", "--section", "crafting", "--starter"])
        self.assertEqual(repeat_code, 0)

    def test_existing_full_index_preserved_and_no_network_when_starter_valid(self):
        root = self.temp_knowledge / "mechanics"
        entries = []
        extra_paths = []
        for topic, category in (
            ("Damage", "damage"),
            ("Hit", "damage"),
            ("Armour", "defence"),
            ("Evasion", "defence"),
            ("Skill gem", "skills"),
            ("Support gem", "skills"),
        ):
            path, entry = build_article_file(root, "poe1", topic, category)
            entries.append(entry)
            if topic not in ("Damage", "Armour", "Skill gem"):
                extra_paths.append((path, path.read_bytes()))

        index_path = self._write_index("mechanics", "poe1", {
            "game": "poe1",
            "site": "Path of Exile Wiki",
            "license": LICENSE_URL,
            "retrieved": "2026-12-01",
            "attempted": "2026-12-01",
            "patch": "3.30",
            "articles": entries,
            "unavailable": [{"topic": "Breach", "category": "items-and-endgame", "reason": "missing revision"}],
        })
        original_index_bytes = index_path.read_bytes()

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", side_effect=AssertionError("must not use network")), \
                patch.object(wiki_sync, "api", side_effect=AssertionError("must not call api")):
            code = wiki_sync.main(["poe1", "--starter"])

        self.assertEqual(code, 0)
        self.assertEqual(index_path.read_bytes(), original_index_bytes)
        for path, original_bytes in extra_paths:
            self.assertEqual(path.read_bytes(), original_bytes)

    def test_existing_full_index_only_fetches_missing_or_invalid_starter_without_dropping_articles(self):
        root = self.temp_knowledge / "mechanics"
        damage_path, damage_entry = build_article_file(root, "poe1", "Damage", "damage")
        hit_path, hit_entry = build_article_file(root, "poe1", "Hit", "damage")
        armour_path, armour_entry = build_article_file(root, "poe1", "Armour", "defence")
        evasion_path, evasion_entry = build_article_file(root, "poe1", "Evasion", "defence")

        # Corrupt Armour on disk so its sha256 no longer matches the index; leave Skill gem missing.
        armour_path.write_text("corrupted local content", encoding="utf-8")
        hit_bytes = hit_path.read_bytes()
        evasion_bytes = evasion_path.read_bytes()
        damage_bytes = damage_path.read_bytes()

        self._write_index("mechanics", "poe1", {
            "game": "poe1",
            "site": "Path of Exile Wiki",
            "license": LICENSE_URL,
            "retrieved": "2026-12-01",
            "attempted": "2026-12-01",
            "patch": "3.30",
            "articles": [damage_entry, hit_entry, armour_entry, evasion_entry],
            "unavailable": [{"topic": "Breach", "category": "items-and-endgame", "reason": "missing revision"}],
        })

        calls = []
        fake_api = make_mock_api(calls)
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api):
            code = wiki_sync.main(["poe1", "--starter"])

        self.assertEqual(code, 0)
        requested_titles = [
            title
            for _, params in calls
            if "titles" in params
            for title in params["titles"].split("|")
        ]
        self.assertEqual(requested_titles, ["Armour", "Skill gem"])

        updated = self._read_index("mechanics", "poe1")
        self.assertEqual(
            [row["topic"] for row in updated["articles"]],
            ["Damage", "Hit", "Armour", "Evasion", "Skill gem"],
        )
        self.assertEqual(updated["retrieved"], "2026-12-01")
        self.assertEqual(updated["patch"], "3.30")
        self.assertEqual(
            updated["unavailable"],
            [{"topic": "Breach", "category": "items-and-endgame", "reason": "missing revision"}],
        )
        self.assertEqual(damage_path.read_bytes(), damage_bytes)
        self.assertEqual(hit_path.read_bytes(), hit_bytes)
        self.assertEqual(evasion_path.read_bytes(), evasion_bytes)

        # Follow-up run should now make zero network requests.
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", side_effect=AssertionError("must not use network")), \
                patch.object(wiki_sync, "api", side_effect=AssertionError("must not call api")):
            repeat_code = wiki_sync.main(["poe1", "--starter"])
        self.assertEqual(repeat_code, 0)

    def test_partial_failure_retains_stale_old_page_and_reports_nonzero(self):
        root = self.temp_knowledge / "mechanics"
        damage_path, damage_entry = build_article_file(root, "poe1", "Damage", "damage")
        hit_path, hit_entry = build_article_file(root, "poe1", "Hit", "damage")
        armour_path, armour_entry = build_article_file(root, "poe1", "Armour", "defence", stale=True)
        old_armour_bytes = armour_path.read_bytes()

        self._write_index("mechanics", "poe1", {
            "game": "poe1",
            "site": "Path of Exile Wiki",
            "license": LICENSE_URL,
            "retrieved": "2026-12-01",
            "attempted": "2026-12-02",
            "patch": "3.30",
            "articles": [damage_entry, hit_entry, armour_entry],
            "unavailable": [{"topic": "Armour", "category": "defence", "reason": "previous timeout", "retained": True}],
        })

        calls = []
        fake_api = make_mock_api(calls, fail_titles={"Armour": requests.ConnectionError("upstream reset")})
        stdout = io.StringIO()
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api), \
                redirect_stdout(stdout):
            code = wiki_sync.main(["poe1", "--starter"])

        self.assertNotEqual(code, 0)
        output = stdout.getvalue()
        self.assertIn("partial failure", output.lower())
        self.assertIn("Armour", output)
        self.assertEqual(armour_path.read_bytes(), old_armour_bytes)
        self.assertTrue(damage_path.is_file())
        self.assertTrue(hit_path.is_file())

        updated = self._read_index("mechanics", "poe1")
        by_topic = {row["topic"]: row for row in updated["articles"]}
        self.assertEqual(set(by_topic), {"Damage", "Hit", "Armour", "Skill gem"})
        self.assertTrue(by_topic["Armour"].get("stale"))
        self.assertEqual(by_topic["Armour"]["sha256"], armour_entry["sha256"])
        self.assertEqual(len(updated["unavailable"]), 1)
        self.assertEqual(updated["unavailable"][0]["topic"], "Armour")
        self.assertTrue(updated["unavailable"][0].get("retained"))

        # Retry once Armour is reachable: only Armour should be requested.
        retry_calls = []
        retry_api = make_mock_api(retry_calls)
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=retry_api):
            retry_code = wiki_sync.main(["poe1", "--starter"])

        self.assertEqual(retry_code, 0)
        retry_titles = [
            title
            for _, params in retry_calls
            if "titles" in params
            for title in params["titles"].split("|")
        ]
        self.assertEqual(retry_titles, ["Armour"])
        repaired = self._read_index("mechanics", "poe1")
        repaired_by_topic = {row["topic"]: row for row in repaired["articles"]}
        self.assertFalse(repaired_by_topic["Armour"].get("stale", False))
        self.assertEqual(repaired["unavailable"], [])
        self.assertIn("Hit", repaired_by_topic)

    def test_partial_failure_does_not_delete_corrupted_file_and_siteinfo_error_preserves_index(self):
        root = self.temp_knowledge / "mechanics"
        _, damage_entry = build_article_file(root, "poe2", "Damage", "damage")
        armour_path, armour_entry = build_article_file(root, "poe2", "Armour", "defence")
        _, skill_entry = build_article_file(root, "poe2", "Skill gem", "skills")
        hit_path, hit_entry = build_article_file(root, "poe2", "Hit", "damage")
        armour_path.write_text("local modified draft", encoding="utf-8")

        self._write_index("mechanics", "poe2", {
            "game": "poe2",
            "site": "Path of Exile 2 Wiki",
            "license": LICENSE_URL,
            "retrieved": "2026-12-01",
            "attempted": "2026-12-01",
            "patch": None,
            "articles": [damage_entry, armour_entry, skill_entry, hit_entry],
            "unavailable": [],
        })

        calls = []
        fake_api = make_mock_api(calls, short_titles={"Armour"})
        stdout = io.StringIO()
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api), \
                redirect_stdout(stdout):
            code = wiki_sync.main(["poe2", "--starter"])

        self.assertNotEqual(code, 0)
        self.assertIn("partial failure", stdout.getvalue().lower())
        self.assertEqual(armour_path.read_text(encoding="utf-8"), "local modified draft")
        self.assertTrue(hit_path.is_file())
        updated = self._read_index("mechanics", "poe2")
        self.assertEqual([row["topic"] for row in updated["articles"]], ["Damage", "Skill gem", "Hit"])
        self.assertEqual(updated["unavailable"][0]["topic"], "Armour")

        # Siteinfo failure leaves existing index byte-for-byte untouched.
        index_path = self.temp_knowledge / "mechanics" / "poe2" / "wiki-index.json"
        before_siteinfo_fail = index_path.read_bytes()
        siteinfo_api = make_mock_api([], siteinfo_error=requests.Timeout("siteinfo timeout"))
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=siteinfo_api):
            fail_code = wiki_sync.main(["poe2", "--starter"])

        self.assertNotEqual(fail_code, 0)
        self.assertEqual(index_path.read_bytes(), before_siteinfo_fail)

    def test_starter_both_games_one_succeeds_one_fails_exits_nonzero(self):
        calls = []

        def fail_poe2_siteinfo(host):
            if host == wiki_sync.HOSTS["poe2"]:
                raise requests.ConnectionError("poe2 unreachable")

        fake_api = make_mock_api(calls, siteinfo_error=fail_poe2_siteinfo)
        stdout = io.StringIO()
        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api), \
                redirect_stdout(stdout):
            code = wiki_sync.main(["--section", "crafting", "--starter"])

        self.assertNotEqual(code, 0)
        self.assertIn("partial failure", stdout.getvalue().lower())
        self.assertIn("poe2", stdout.getvalue())
        poe1_index = self._read_index("crafting", "poe1")
        self.assertEqual([row["topic"] for row in poe1_index["articles"]], ["Chaos Orb", "Essence"])
        self.assertFalse((self.temp_knowledge / "crafting" / "poe2" / "wiki-index.json").exists())

    def test_full_mode_compatibility_and_three_arg_download_game(self):
        root = self.temp_knowledge / "crafting"
        _, chaos_entry = build_article_file(root, "poe1", "Chaos Orb", "crafting")
        self._write_index("crafting", "poe1", {
            "game": "poe1",
            "site": "Path of Exile Wiki",
            "license": LICENSE_URL,
            "retrieved": "2026-12-01",
            "attempted": "2026-12-01",
            "patch": None,
            "articles": [chaos_entry],
            "unavailable": [],
        })

        # Direct 3-argument call download_game(game, topics, root) keeps full refresh behavior.
        calls = []
        fake_api = make_mock_api(calls)
        with patch.object(wiki_sync, "session_for_wiki", return_value=object()), \
                patch.object(wiki_sync, "api", side_effect=fake_api):
            result = wiki_sync.download_game("poe1", {"crafting": ["Chaos Orb", "Essence"]}, root)

        self.assertEqual([row["topic"] for row in result["articles"]], ["Chaos Orb", "Essence"])
        self.assertEqual(result["unavailable"], [])
        requested_titles = [
            title
            for _, params in calls
            if "titles" in params
            for title in params["titles"].split("|")
        ]
        self.assertEqual(requested_titles, ["Chaos Orb", "Essence"])

        # main() without --starter must remain compatible with strict 3-arg download_game mocks.
        seen_args = []

        def strict_three_arg_download(game, topics, target_root):
            seen_args.append((game, topics, target_root))
            return {"unavailable": []}

        with patch.object(wiki_sync, "KNOWLEDGE", self.temp_knowledge), \
                patch.object(wiki_sync, "download_game", side_effect=strict_three_arg_download):
            code = wiki_sync.main(["poe1", "--section", "crafting"])

        self.assertEqual(code, 0)
        self.assertEqual(len(seen_args), 1)
        self.assertEqual(seen_args[0][0], "poe1")
        self.assertEqual(seen_args[0][2], self.temp_knowledge / "crafting")
        self.assertIn("Chaos Orb", seen_args[0][1]["crafting"])
        self.assertIn("Divine Orb", seen_args[0][1]["crafting"])


if __name__ == "__main__":
    unittest.main()
