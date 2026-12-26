"""Unit tests for tools/stash_search.py."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import stash_search

SCRIPT_PATH = _TOOLS_DIR / "stash_search.py"


class StashSearchTests(unittest.TestCase):
    def _run_main(self, payload: object) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = stash_search.main([str(path)])
        return code, json.loads(buf.getvalue())

    def test_all_any_none_and_line_case_insensitive_matching(self) -> None:
        spec = {
            "all": ["+50 to maximum Life", "Rarity: Rare"],
            "any": ["Fire Resistance", "Cold Resistance"],
            "none": ["Corrupted"],
            "positive": [
                "Rarity: RARE\nFate Hold\n--------\n+50 TO MAXIMUM LIFE\n+32% to fire resistance",
            ],
            "negative": [
                "Rarity: Rare\n+50 to maximum Life\n+32% to Fire Resistance\nCorrupted",
                "Rarity: Rare\n+50 to maximum Life\nFire\nResistance",
            ],
        }
        code, res = self._run_main(spec)
        expected = r'"\+50 to maximum Life" "Rarity: Rare" "(Cold|Fire) Resistance" "!Corrupted"'
        self.assertEqual(code, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["query"], expected)
        self.assertEqual(res["length"], len(expected))
        self.assertFalse(res["validation"]["client_tested"])
        self.assertEqual(res["validation"]["positive"]["failed_indices"], [])
        self.assertEqual(res["validation"]["negative"]["failed_indices"], [])

    def test_literal_metacharacter_escaping_and_apostrophe(self) -> None:
        spec = {
            "all": [r"Kaom's [1.5]+ (a|b)*?^$\{2}"],
            "positive": [r"Item: kaom's [1.5]+ (a|b)*?^$\{2}"],
            "negative": ["Item: Kaom's 1X5 a", r"Item: Kaom's [1X5]+ (a|b)*?^$\{2}"],
        }
        code, res = self._run_main(spec)
        self.assertEqual(code, 0)
        self.assertEqual(res["query"], '"' + r"Kaom's \[1\.5\]\+ \(a\|b\)\*\?\^\$\\\{2\}" + '"')
        self.assertTrue(res["ok"])

    def test_chinese_traditional_and_simplified_raw_no_translation(self) -> None:
        trad = "稀有度: 稀有\n噬魂之戒\n--------\n+85 最大生命\n增加 (15-20)% 物理傷害\n+30% 火焰抗性"
        simp = "稀有度: 稀有\n噬魂之戒\n--------\n+85 最大生命\n增加 (15-20)% 物理伤害\n+30% 火焰抗性"
        code, res = self._run_main({
            "all": ["+85 最大生命", "增加 (15-20)% 物理傷害"],
            "any": ["火焰抗性", "冰冷抗性"],
            "none": ["已汙染"],
            "positive": [trad],
            "negative": [simp, trad + "\n已汙染"],
        })
        self.assertEqual(code, 0)
        self.assertEqual(res["query"], r'"\+85 最大生命" "增加 \(15-20\)% 物理傷害" "(冰冷|火焰)抗性" "!已汙染"')

        code2, res2 = self._run_main({"all": ["物理伤害"], "positive": [simp], "negative": [trad]})
        self.assertEqual(code2, 0)
        self.assertTrue(res2["ok"])

    def test_limit_boundary_single_any_and_sample_failures(self) -> None:
        code, res = self._run_main({"any": ["Fire"], "limit": 6, "positive": ["+10% Fire Resistance"]})
        self.assertEqual(code, 0)
        self.assertEqual(res["query"], '"Fire"')
        self.assertTrue(res["validation"]["within_limit"])

        code_over, res_over = self._run_main({"any": ["Fire"], "limit": 5, "positive": ["+10% Fire Resistance"]})
        self.assertNotEqual(code_over, 0)
        self.assertFalse(res_over["ok"])
        self.assertFalse(res_over["validation"]["within_limit"])

        code_fail, res_fail = self._run_main({"all": ["Life"], "positive": ["+20 Mana"], "negative": ["+20 Life"]})
        self.assertNotEqual(code_fail, 0)
        self.assertEqual(res_fail["validation"]["positive"]["failed_indices"], [0])
        self.assertEqual(res_fail["validation"]["negative"]["failed_indices"], [0])

    def test_reject_ambiguous_terms_and_allow_non_leading_bang(self) -> None:
        bad_terms = ["", "   ", 'has"quote', "!leading", "line\nbreak", "tab\there", "null\x00char", "zw\u200bsp"]
        for term in bad_terms:
            with self.subTest(term=term):
                code, res = self._run_main({"all": [term]})
                self.assertNotEqual(code, 0)
                self.assertFalse(res["ok"])

        for field in ("any", "none"):
            code, res = self._run_main({field: ["!bad"]})
            self.assertNotEqual(code, 0)
            self.assertFalse(res["ok"])

        code_ok, res_ok = self._run_main({"all": ["Alert!"], "positive": ["Alert!"]})
        self.assertEqual(code_ok, 0)
        self.assertEqual(res_ok["query"], '"Alert!"')

    def test_invalid_inputs_and_cli_subprocess(self) -> None:
        bad_specs = ({}, [], {"all": "Life"}, {"all": [123]}, {"all": ["Life"], "limit": 0}, {"all": ["Life"], "limit": True})
        for bad_spec in bad_specs:
            with self.subTest(bad_spec=bad_spec):
                code, res = self._run_main(bad_spec)
                self.assertNotEqual(code, 0)
                self.assertFalse(res["ok"])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code_missing = stash_search.main([])
        self.assertNotEqual(code_missing, 0)
        self.assertFalse(json.loads(buf.getvalue())["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{invalid", encoding="utf-8")
            proc_bad = subprocess.run(
                [sys.executable, "-B", "-E", str(SCRIPT_PATH), str(bad_json)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertNotEqual(proc_bad.returncode, 0)
            self.assertFalse(json.loads(proc_bad.stdout)["ok"])

            ok_json = Path(tmp) / "ok.json"
            ok_json.write_text(
                json.dumps({"all": ["最大生命"], "positive": ["+60 最大生命"]}, ensure_ascii=False),
                encoding="utf-8",
            )
            proc_ok = subprocess.run(
                [sys.executable, "-B", "-E", str(SCRIPT_PATH), str(ok_json)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc_ok.returncode, 0)
            parsed = json.loads(proc_ok.stdout)
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["query"], '"最大生命"')


if __name__ == "__main__":
    unittest.main()
