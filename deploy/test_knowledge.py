import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knowledge


def options(**kw):
    return SimpleNamespace(**dict(dict(Offline=False, SkipStarter=False, Icons=False,
                                       Knowledge=False, Wiki=False, Foundry=None), **kw))


class Coverage(unittest.TestCase):
    def test_starter_failure_does_not_block_other_sources(self):
        calls = []

        def run(name, *args):
            calls.append((name, *args))
            if "--starter" in args and ("mechanics" in args or "sync_base" in name):
                raise subprocess.CalledProcessError(1, name)

        self.assertEqual(knowledge.install(run, options()), ["PoE2", "mechanics"])
        self.assertIn(("kb/sync_base.py", "--refresh-local-only"), calls)
        self.assertIn(("sync_mechanics_wiki.py", "--section", "crafting", "--starter"), calls)
        self.assertFalse(any("icons" in cmd[0] or "mods" in cmd[0] for cmd in calls))

    def test_offline_and_skip(self):
        for mode in (options(Offline=True), options(SkipStarter=True)):
            run = Mock()
            self.assertEqual(knowledge.install(run, mode), [])
            run.assert_called_once_with("kb/sync_base.py", "--refresh-local-only")

    def test_wiki_is_an_explicit_full_request(self):
        run = Mock()
        knowledge.install(run, options(Wiki=True, SkipStarter=True))
        self.assertEqual([c.args for c in run.call_args_list if "wiki" in c.args[0]], [
            ("sync_mechanics_wiki.py", "--section", "mechanics"),
            ("sync_mechanics_wiki.py", "--section", "crafting")])
        run.side_effect = subprocess.CalledProcessError(1, "wiki")
        with self.assertRaises(subprocess.CalledProcessError):
            knowledge.install(run, options(Wiki=True))

    def test_report_uses_disk_not_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "versions.json").write_text('{"poe2":{"version":"test"}}')
            (root / "kb").mkdir()
            with closing(sqlite3.connect(root / "kb/poe2_trilingual.db")) as db:
                db.executescript("""
                    CREATE TABLE entities(entity_type, patch_version, detail_fetched_at, detail_json);
                    CREATE TABLE local_mods(patch_version);
                    INSERT INTO entities VALUES ('unique', 'old', '2020', '{}');
                """)
                db.executemany("INSERT INTO entities VALUES (?, 'test', '', '')",
                               [(key,) for key in knowledge.TYPES])
                db.commit()
            for section, topics in knowledge.TOPICS.items():
                all_topics = {}
                for game in ("poe1", "poe2"):
                    folder = root / section / game
                    (folder / "wiki").mkdir(parents=True)
                    rows = []
                    for i, topic in enumerate(topics):
                        name = f"{game}/wiki/{i}.txt"
                        (root / section / name).write_bytes(b"valid")
                        rows.append(dict(topic=topic, path=name, sha256=hashlib.sha256(b"valid").hexdigest()))
                    (folder / "wiki-index.json").write_text(json.dumps(dict(articles=rows)))
                    all_topics[game] = {"group": [*topics, "optional"]}
                (root / section / "wiki-topics.json").write_text(json.dumps(all_topics))
            again = Mock()
            knowledge.install(again, options(Offline=True), root)
            again.assert_not_called()
            result = knowledge.report(root, root, options(Offline=True), [])
            self.assertTrue(result["starter_ready"])
            self.assertEqual(result["entities"]["unique"], 1)
            self.assertEqual(result["wiki"]["poe2/crafting"]["missing"], ["optional"])
            self.assertEqual(result, json.loads((root / "knowledge-status.json").read_text(encoding="utf8")))
            (root / "mechanics/poe1/wiki/0.txt").write_bytes(b"changed")
            self.assertFalse(knowledge.inspect(root, options(), [])["starter_ready"])


if __name__ == "__main__":
    unittest.main()
