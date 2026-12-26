#!/usr/bin/env python3
"""
Standalone mock unit tests for starter/on-demand trilingual detail caching
in poe-knowledge/kb/query_engine.py.

Supports isolated single-file execution:
    python -I -B -X utf8 deploy/test_starter_detail.py

Covers:
1. Search / list / audit / status never trigger network fetches even when detail_json is empty.
2. Local complete trilingual cache hit reuses DB without network access.
3. First detail query fetches trilingual HTML on demand, archives to SQLite, and subsequent calls reuse cache.
4. Pre-seeded fields (e.g. jewel_pool / extra metadata), single-locale cache, empty/null/corrupt/error detail_json
   are never treated as complete cache hits, and extra fields are preserved across fetch & fallback.
5. Invalid fetched payloads (404 / Cloudflare challenge / empty HTML / incomplete locales / HTTP 5xx)
   are rejected and never written to SQLite.
6. Network failures preserve usable old detail and local base data, and never leak sensitive exception details.
7. Offline controls: auto_fetch=False, POE_KB_OFFLINE=1 (including with --refresh), and CLI `detail --offline`.
8. Cache status enum compatibility (`local_hit` / `fetched_and_archived` / `local_fallback (...)`)
   and CLI non-JSON clear Chinese storage hints vs `--json` output.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
POE_KNOWLEDGE_DIR = FRAMEWORK_ROOT / "poe-knowledge"
KB_DIR = POE_KNOWLEDGE_DIR / "kb"

if str(KB_DIR) not in sys.path:
    sys.path.insert(0, str(KB_DIR))

import query_engine  # noqa: E402


BASE_SCHEMA_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE entities (
    entity_type TEXT,
    slug TEXT,
    sub_type TEXT,
    name_tw TEXT,
    name_cn TEXT,
    name_en TEXT,
    base_tw TEXT,
    base_cn TEXT,
    base_en TEXT,
    tags_tw TEXT,
    tags_cn TEXT,
    tags_en TEXT,
    req_tw TEXT,
    req_cn TEXT,
    req_en TEXT,
    mods_tw TEXT,
    mods_cn TEXT,
    mods_en TEXT,
    detail_json TEXT,
    icon_local TEXT,
    icon_url TEXT,
    source_url_tw TEXT,
    source_url_cn TEXT,
    source_url_en TEXT,
    patch_version TEXT,
    detail_fetched_at TEXT,
    updated_at TEXT
);
CREATE TABLE local_mods (
    slot_slug TEXT,
    slot_name_cn TEXT,
    slot_name_en TEXT,
    generation TEXT,
    mod_text_tw TEXT,
    mod_text_cn TEXT,
    mod_text_en TEXT,
    tier_summary TEXT,
    tags TEXT,
    patch_version TEXT
);
"""


def _make_valid_html(
    *,
    title: str,
    description: str,
    explicit_mod: str,
    prop: str = "",
    support_name: str = "",
) -> str:
    prop_html = f'<div class="property">{prop}</div>' if prop else ""
    sup_html = ""
    if support_name:
        sup_html = (
            '<h5>Recommended Support Gems</h5><div><table><tbody>'
            f'<tr><td>1</td><td><a class="gem_blue" href="/tw/Arcane_Tempo">{support_name}</a></td></tr>'
            '</tbody></table></div>'
        )
    return (
        f"<!doctype html><html><head><title>{title}</title></head><body>"
        f'<div class="itemBoxContent">'
        f"{prop_html}"
        f'<div class="secDescrText">{description}</div>'
        f'<div class="explicitMod">{explicit_mod}</div>'
        f"</div></div></div>"
        f"{sup_html}"
        f"</body></html>"
    )


def _complete_trilingual_detail(tag: str = "cached") -> dict[str, dict[str, object]]:
    return {
        "tw": {
            "properties": [f"屬性-{tag}"],
            "requirements": "需求 等級 10",
            "description": f"繁體舊詳情-{tag}",
            "explicit_mods": [f"獲得相當於最大魔力 25% 的額外最大能量護盾 ({tag})"],
            "implicit_mods": [],
            "cultivated_mods": [],
            "quality_mods": [],
            "secondary_quality_mods": [],
            "keyword_effects": [],
            "flavour": "",
            "recommended_supports": [],
        },
        "cn": {
            "properties": [f"属性-{tag}"],
            "requirements": "需求 等级 10",
            "description": f"简体旧详情-{tag}",
            "explicit_mods": [f"获得相当于魔力上限 25% 的额外能量护盾上限 ({tag})"],
            "implicit_mods": [],
            "cultivated_mods": [],
            "quality_mods": [],
            "secondary_quality_mods": [],
            "keyword_effects": [],
            "flavour": "",
            "recommended_supports": [],
        },
        "en": {
            "properties": [f"Prop-{tag}"],
            "requirements": "Requires Level 10",
            "description": f"English cached detail-{tag}",
            "explicit_mods": [f"Gain 25% of Maximum Mana as Extra Maximum Energy Shield ({tag})"],
            "implicit_mods": [],
            "cultivated_mods": [],
            "quality_mods": [],
            "secondary_quality_mods": [],
            "keyword_effects": [],
            "flavour": "",
            "recommended_supports": [],
        },
    }


def _mock_fetch_trilingual(url: str) -> str:
    if "/tw/" in url:
        return _make_valid_html(
            title="永恆凝視 - PoE2DB",
            description="繁體抓取說明",
            explicit_mod="獲得相當於最大魔力 25% 的額外最大能量護盾",
            prop="項鍊",
        )
    if "/cn/" in url:
        return _make_valid_html(
            title="永恒凝视 - PoE2DB",
            description="简体抓取说明",
            explicit_mod="获得相当于魔力上限 25% 的额外能量护盾上限",
            prop="项链",
        )
    if "/us/" in url:
        return _make_valid_html(
            title="The Everlasting Gaze - PoE2DB",
            description="Fetched English description",
            explicit_mod="Gain 25% of Maximum Mana as Extra Maximum Energy Shield",
            prop="Amulet",
        )
    raise AssertionError(f"Unexpected URL requested: {url}")


class StarterDetailCacheTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.knowledge_dir = self.root / "poe-knowledge"
        self.kb_dir = self.knowledge_dir / "kb"
        self.kb_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.kb_dir / "poe2_trilingual.db"
        self.versions_path = self.knowledge_dir / "versions.json"
        self.versions_path.write_text(
            json.dumps({"poe2": {"version": "1.0.1"}}),
            encoding="utf-8",
        )

        self._orig_offline = os.environ.pop("POE_KB_OFFLINE", None)
        self._patches = [
            mock.patch.object(query_engine, "DB_PATH", self.db_path),
            mock.patch.object(query_engine, "KNOWLEDGE_DIR", self.knowledge_dir),
            mock.patch.object(query_engine, "VERSIONS_PATH", self.versions_path),
        ]
        for p in self._patches:
            p.start()

        self._init_db()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        if self._orig_offline is None:
            os.environ.pop("POE_KB_OFFLINE", None)
        else:
            os.environ["POE_KB_OFFLINE"] = self._orig_offline
        self._tmp.cleanup()

    def _init_db(self, version: str = "1.0.1") -> None:
        con = sqlite3.connect(str(self.db_path))
        try:
            con.executescript(BASE_SCHEMA_SQL)
            con.execute("INSERT INTO meta (key, value) VALUES (?, ?)", ("patch_version", version))
            con.execute(
                """
                INSERT INTO local_mods (
                    slot_slug, slot_name_cn, slot_name_en, generation,
                    mod_text_tw, mod_text_cn, mod_text_en, tier_summary, tags, patch_version
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "Amulets", "项链", "Amulets", "Prefix",
                    "+50 最大魔力", "+50 魔力上限", "+50 to maximum Mana",
                    "T1", "mana", version,
                ),
            )
            con.commit()
        finally:
            con.close()

    def _insert_entity(
        self,
        *,
        entity_type: str = "unique",
        slug: str = "The_Everlasting_Gaze",
        sub_type: str = "Amulet",
        name_tw: str = "永恆凝視",
        name_cn: str = "永恒凝视",
        name_en: str = "The Everlasting Gaze",
        mods_tw: str = "獲得相當於最大魔力 25% 的額外最大能量護盾",
        mods_cn: str = "获得相当于魔力上限 25% 的额外能量护盾上限",
        mods_en: str = "Gain 25% of Maximum Mana as Extra Maximum Energy Shield",
        detail_json: str = "",
        detail_fetched_at: str = "",
        patch_version: str = "1.0.1",
        source_url_tw: str = "",
        source_url_cn: str = "",
        source_url_en: str = "",
    ) -> None:
        con = sqlite3.connect(str(self.db_path))
        try:
            con.execute(
                """
                INSERT INTO entities (
                    entity_type, slug, sub_type,
                    name_tw, name_cn, name_en,
                    base_tw, base_cn, base_en,
                    tags_tw, tags_cn, tags_en,
                    req_tw, req_cn, req_en,
                    mods_tw, mods_cn, mods_en,
                    detail_json, icon_local, icon_url,
                    source_url_tw, source_url_cn, source_url_en,
                    patch_version, detail_fetched_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    entity_type, slug, sub_type,
                    name_tw, name_cn, name_en,
                    "青金項鍊", "青金项链", "Azure Amulet",
                    "Amulet", "项链", "Amulet",
                    "Lv 10", "Lv 10", "Lv 10",
                    mods_tw, mods_cn, mods_en,
                    detail_json, "", "",
                    source_url_tw or f"https://poe2db.tw/tw/{slug}",
                    source_url_cn or f"https://poe2db.tw/cn/{slug}",
                    source_url_en or f"https://poe2db.tw/us/{slug}",
                    patch_version, detail_fetched_at, "2026-01-01T00:00:00Z",
                ),
            )
            con.commit()
        finally:
            con.close()

    def _read_entity_row(self, entity_type: str, slug: str) -> sqlite3.Row:
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(
                "SELECT * FROM entities WHERE entity_type=? AND slug=? LIMIT 1",
                (entity_type, slug),
            ).fetchone()
            self.assertIsNotNone(row)
            return row
        finally:
            con.close()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                query_engine.main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_search_and_list_never_batch_fetch_network(self) -> None:
        self._insert_entity(slug="The_Everlasting_Gaze", detail_json="")
        self._insert_entity(
            entity_type="unique",
            slug="Prism_of_Belief",
            sub_type="Jewel",
            name_tw="信仰稜鏡",
            name_cn="信仰棱镜",
            name_en="Prism of Belief",
            detail_json=json.dumps({"jewel_pool": [{"mod": "+1 to Lightning Skills"}]}),
        )
        self._insert_entity(
            entity_type="skill",
            slug="Spark",
            sub_type="Spell",
            name_tw="電球",
            name_cn="电球",
            name_en="Spark",
            mods_tw="發射不可預測的閃電投射物",
            mods_cn="发射不可预测的闪电投射物",
            mods_en="Launches unpredictable Lightning projectiles",
            detail_json="",
        )

        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("must not fetch")) as m_fetch, \
             mock.patch.object(query_engine.urllib.request, "urlopen", side_effect=AssertionError("must not urlopen")) as m_open:
            st = query_engine.get_kb_status()
            self.assertTrue(st["ok"])
            sr = query_engine.search_synergy("魔力", lang="tw")
            self.assertTrue(sr["ok"])
            self.assertGreaterEqual(len(sr["uniques"]), 1)
            lr = query_engine.list_entities(entity_types=["unique", "skill"])
            self.assertTrue(lr["ok"])
            self.assertEqual(lr["returned"], 3)
            ar = query_engine.list_atlas_entities("unique")
            self.assertTrue(ar["ok"])
            self.assertEqual(ar["total"], 2)
            au = query_engine.audit_term("魔力")
            self.assertTrue(au["ok"])

            code_s, out_s, _ = self._run_cli(["search", "魔力", "--json"])
            self.assertEqual(code_s, 0)
            self.assertTrue(json.loads(out_s)["ok"])

            code_l, out_l, _ = self._run_cli(["list", "--type", "unique", "--json"])
            self.assertEqual(code_l, 0)
            self.assertTrue(json.loads(out_l)["ok"])

            m_fetch.assert_not_called()
            m_open.assert_not_called()

    def test_local_hit_reuses_complete_trilingual_cache_without_network(self) -> None:
        self._insert_entity(
            slug="The_Everlasting_Gaze",
            detail_json=json.dumps(_complete_trilingual_detail("v1"), ensure_ascii=False),
            detail_fetched_at="2026-12-25T10:00:00+00:00",
        )

        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("should be local_hit")) as m_fetch:
            res_tw = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="tw")
            self.assertTrue(res_tw["ok"])
            self.assertEqual(res_tw["item"]["cache_status"], "local_hit")
            self.assertTrue(res_tw["item"]["has_detail"])
            self.assertEqual(res_tw["item"]["detail"]["description"], "繁體舊詳情-v1")

            res_cn = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="cn")
            self.assertEqual(res_cn["item"]["cache_status"], "local_hit")
            self.assertEqual(res_cn["item"]["detail"]["description"], "简体旧详情-v1")

            res_en = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="en")
            self.assertEqual(res_en["item"]["cache_status"], "local_hit")
            self.assertEqual(res_en["item"]["detail"]["description"], "English cached detail-v1")

            code, out, err = self._run_cli(["detail", "unique", "The_Everlasting_Gaze", "--lang", "cn"])
            self.assertEqual(code, 0, err)
            self.assertIn("命中本地三语详情缓存", out)
            self.assertIn("local_hit", out)
            self.assertIn("简体旧详情-v1", out)

            m_fetch.assert_not_called()

    def test_first_fetch_archives_and_next_call_reuses_cache(self) -> None:
        self._insert_entity(slug="The_Everlasting_Gaze", detail_json="", detail_fetched_at="")

        with mock.patch.object(query_engine, "_fetch_url", side_effect=_mock_fetch_trilingual) as m_fetch:
            # First query fetches all 3 locales and archives them
            first = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="tw")
            self.assertTrue(first["ok"])
            self.assertEqual(first["item"]["cache_status"], "fetched_and_archived")
            self.assertTrue(first["item"]["has_detail"])
            self.assertEqual(first["item"]["detail"]["description"], "繁體抓取說明")
            self.assertEqual(m_fetch.call_count, 3)

            row = self._read_entity_row("unique", "The_Everlasting_Gaze")
            self.assertTrue(row["detail_fetched_at"])
            stored = json.loads(row["detail_json"])
            self.assertEqual(stored["tw"]["description"], "繁體抓取說明")
            self.assertEqual(stored["cn"]["description"], "简体抓取说明")
            self.assertEqual(stored["en"]["description"], "Fetched English description")

            # Subsequent queries reuse local cache without hitting network again
            second_cn = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="cn")
            self.assertTrue(second_cn["ok"])
            self.assertEqual(second_cn["item"]["cache_status"], "local_hit")
            self.assertEqual(second_cn["item"]["detail"]["description"], "简体抓取说明")

            second_en = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="en")
            self.assertEqual(second_en["item"]["cache_status"], "local_hit")
            self.assertEqual(second_en["item"]["detail"]["description"], "Fetched English description")
            self.assertEqual(m_fetch.call_count, 3)

    def test_cli_non_json_displays_clear_chinese_archive_hints(self) -> None:
        self._insert_entity(slug="The_Everlasting_Gaze", detail_json="", detail_fetched_at="")

        with mock.patch.object(query_engine, "_fetch_url", side_effect=_mock_fetch_trilingual) as m_fetch:
            code1, out1, err1 = self._run_cli(["detail", "unique", "The_Everlasting_Gaze", "--lang", "tw"])
            self.assertEqual(code1, 0, err1)
            self.assertIn("存库状态:", out1)
            self.assertIn("写入本地知识库", out1)
            self.assertIn("fetched_and_archived", out1)
            self.assertIn("繁體抓取說明", out1)
            self.assertEqual(m_fetch.call_count, 3)

            code2, out2, err2 = self._run_cli(["detail", "unique", "The_Everlasting_Gaze", "--lang", "cn"])
            self.assertEqual(code2, 0, err2)
            self.assertIn("存库状态:", out2)
            self.assertIn("命中本地三语详情缓存", out2)
            self.assertIn("local_hit", out2)
            self.assertIn("简体抓取说明", out2)
            self.assertEqual(m_fetch.call_count, 3)

            # --json still outputs valid JSON
            code3, out3, err3 = self._run_cli(["detail", "unique", "The_Everlasting_Gaze", "--json"])
            self.assertEqual(code3, 0, err3)
            parsed = json.loads(out3)
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["item"]["cache_status"], "local_hit")

    def test_preseeded_jewel_pool_and_extra_fields_preserved(self) -> None:
        jewel_pool = [
            {"mod": "Grants +1 to Level of all Lightning Skills", "weight": 100},
            {"mod": "Grants +2 to Level of all Spark Skills", "weight": 50},
        ]
        preseeded = {
            "jewel_pool": jewel_pool,
            "pool_source": "starter_seed",
            "tw": {"jewel_note": "keep-locale-extra"},
        }
        mods_tw = "限制: 1\n=== [傳奇珠寶獨立詞池] ===\n+1 閃電技能等級"
        self._insert_entity(
            entity_type="unique",
            slug="Prism_of_Belief",
            sub_type="Jewel",
            name_tw="信仰稜鏡",
            name_cn="信仰棱镜",
            name_en="Prism of Belief",
            mods_tw=mods_tw,
            detail_json=json.dumps(preseeded, ensure_ascii=False),
        )

        # Pre-seeded extra fields alone must NOT count as a valid cache hit
        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("offline")) as m_off:
            res_off = query_engine.get_entity_detail("unique", "Prism_of_Belief", auto_fetch=False)
            self.assertTrue(res_off["ok"])
            self.assertTrue(res_off["item"]["cache_status"].startswith("local_fallback"))
            self.assertFalse(res_off["item"]["has_detail"])
            m_off.assert_not_called()

        # On-demand fetch completes trilingual detail while preserving jewel_pool and extra fields
        with mock.patch.object(query_engine, "_fetch_url", side_effect=_mock_fetch_trilingual) as m_fetch:
            res_on = query_engine.get_entity_detail("unique", "Prism_of_Belief", lang="tw")
            self.assertTrue(res_on["ok"])
            self.assertEqual(res_on["item"]["cache_status"], "fetched_and_archived")
            self.assertTrue(res_on["item"]["has_detail"])
            self.assertEqual(m_fetch.call_count, 3)

        row = self._read_entity_row("unique", "Prism_of_Belief")
        stored = json.loads(row["detail_json"])
        self.assertEqual(stored["jewel_pool"], jewel_pool)
        self.assertEqual(stored["pool_source"], "starter_seed")
        self.assertEqual(stored["tw"].get("jewel_note"), "keep-locale-extra")
        self.assertEqual(stored["tw"]["description"], "繁體抓取說明")
        self.assertEqual(stored["cn"]["description"], "简体抓取说明")
        self.assertEqual(stored["en"]["description"], "Fetched English description")
        self.assertEqual(row["mods_tw"], mods_tw)

    def test_partial_locale_empty_null_and_corrupt_detail_json_not_cache_hit(self) -> None:
        cases = [
            ("only_tw", json.dumps({"tw": {"description": "只有繁體"}}, ensure_ascii=False)),
            ("missing_cn", json.dumps({"tw": {"description": "繁"}, "en": {"description": "en"}}, ensure_ascii=False)),
            ("empty_obj", "{}"),
            ("json_null", "null"),
            ("empty_locales", json.dumps({"tw": {}, "cn": {}, "en": {}})),
            ("blank_fields", json.dumps({
                "tw": {"description": "   ", "explicit_mods": [""]},
                "cn": {"description": "", "explicit_mods": []},
                "en": None,
            })),
            ("corrupt_json", "{not valid json"),
            ("stored_errors", json.dumps({"tw": {"error": "404"}, "cn": {"error": "404"}, "en": {"error": "404"}})),
        ]
        for idx, (label, raw_json) in enumerate(cases):
            slug = f"Case_Item_{idx}_{label}"
            self._insert_entity(slug=slug, detail_json=raw_json)
            with self.subTest(case=label):
                with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("offline")):
                    off_res = query_engine.get_entity_detail("unique", slug, auto_fetch=False)
                    self.assertTrue(off_res["ok"])
                    self.assertNotEqual(off_res["item"]["cache_status"], "local_hit")
                    self.assertTrue(off_res["item"]["cache_status"].startswith("local_fallback"))
                    self.assertFalse(off_res["item"]["has_detail"])
                    # Error dict must never be exposed as item detail
                    self.assertNotIn("error", off_res["item"]["detail"])
                    if label == "only_tw":
                        self.assertEqual(off_res["item"]["detail"].get("description"), "只有繁體")

                with mock.patch.object(query_engine, "_fetch_url", side_effect=_mock_fetch_trilingual) as m_fetch:
                    on_res = query_engine.get_entity_detail("unique", slug, lang="tw")
                    self.assertTrue(on_res["ok"])
                    self.assertEqual(on_res["item"]["cache_status"], "fetched_and_archived")
                    self.assertEqual(m_fetch.call_count, 3)

                    hit_res = query_engine.get_entity_detail("unique", slug, lang="tw")
                    self.assertEqual(hit_res["item"]["cache_status"], "local_hit")
                    self.assertEqual(m_fetch.call_count, 3)

    def test_reject_error_pages_empty_html_and_incomplete_trilingual(self) -> None:
        initial_extra = json.dumps({"jewel_pool": [{"mod": "keep"}], "tw": {"description": "可用舊詳情"}}, ensure_ascii=False)
        bad_payloads = [
            ("404_page", "<html><head><title>404 Not Found</title></head><body><h1>404 Not Found</h1></body></html>"),
            (
                "cloudflare_challenge",
                "<html><head><title>Just a moment...</title></head>"
                "<body><div id='cf-browser-verification'>Checking your browser</div></body></html>",
            ),
            ("empty_html", "   "),
            ("no_detail_fields", "<html><head><title>PoE2DB</title></head><body><div>Maintenance</div></body></html>"),
            (
                "error_title_with_property_div",
                "<html><head><title>找不到頁面 - PoE2DB</title></head><body><div class='property'>回首頁</div></body></html>",
            ),
        ]

        for idx, (label, bad_html) in enumerate(bad_payloads):
            slug = f"Reject_Item_{idx}_{label}"
            self._insert_entity(slug=slug, detail_json=initial_extra, detail_fetched_at="2026-01-01T00:00:00Z")

            def _mixed_fetch(url: str, _bad: str = bad_html) -> str:
                if "/cn/" in url:
                    return _bad
                return _mock_fetch_trilingual(url)

            with self.subTest(case=label):
                with mock.patch.object(query_engine, "_fetch_url", side_effect=_mixed_fetch):
                    with self.assertRaises(ValueError):
                        query_engine.fetch_and_archive_detail("unique", slug)

                    res = query_engine.get_entity_detail("unique", slug, lang="tw")
                    self.assertTrue(res["ok"])
                    self.assertTrue(res["item"]["cache_status"].startswith("local_fallback"))
                    self.assertEqual(res["item"]["detail"].get("description"), "可用舊詳情")

                row = self._read_entity_row("unique", slug)
                self.assertEqual(row["detail_json"], initial_extra)
                self.assertEqual(row["detail_fetched_at"], "2026-01-01T00:00:00Z")

        # HTTP 503 response via urlopen must also be rejected
        slug_503 = "Reject_HTTP_503"
        self._insert_entity(slug=slug_503, detail_json=initial_extra)

        class _Resp503:
            status = 503

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return b"<html><body>503 Service Unavailable</body></html>"

        with mock.patch.object(query_engine.urllib.request, "urlopen", return_value=_Resp503()):
            res_503 = query_engine.get_entity_detail("unique", slug_503, lang="tw")
            self.assertTrue(res_503["ok"])
            self.assertTrue(res_503["item"]["cache_status"].startswith("local_fallback"))
        self.assertEqual(self._read_entity_row("unique", slug_503)["detail_json"], initial_extra)

    def test_legitimate_forbidden_name_is_not_falsely_rejected(self) -> None:
        self._insert_entity(
            entity_type="skill",
            slug="Forbidden_Rite",
            name_tw="禁忌儀式",
            name_cn="禁忌仪式",
            name_en="Forbidden Rite",
            detail_json="",
        )

        def _fetch_forbidden(url: str) -> str:
            if "/tw/" in url:
                return _make_valid_html(title="禁忌儀式 - PoE2DB", description="繁體說明", explicit_mod="造成混沌傷害")
            if "/cn/" in url:
                return _make_valid_html(title="禁忌仪式 - PoE2DB", description="简体说明", explicit_mod="造成混沌伤害")
            return _make_valid_html(title="Forbidden Rite - PoE2DB", description="English desc", explicit_mod="Deals Chaos Damage")

        with mock.patch.object(query_engine, "_fetch_url", side_effect=_fetch_forbidden):
            res = query_engine.get_entity_detail("skill", "Forbidden_Rite", lang="en")
            self.assertTrue(res["ok"])
            self.assertEqual(res["item"]["cache_status"], "fetched_and_archived")
            self.assertEqual(res["item"]["detail"]["description"], "English desc")

    def test_network_failure_preserves_old_detail_and_sanitizes_sensitive_errors(self) -> None:
        old_data = {
            "jewel_pool": [{"mod": "keep-jewel-pool"}],
            **_complete_trilingual_detail("old_valid"),
        }
        old_json = json.dumps(old_data, ensure_ascii=False)
        self._insert_entity(
            slug="The_Everlasting_Gaze",
            detail_json=old_json,
            detail_fetched_at="2026-12-20T00:00:00Z",
        )

        secret_err = urllib.error.URLError(
            "proxy http://alice:fixture-value@192.0.2.1:8080/v1?token=example-token failed Z:\\example\\private.key"
        )
        with mock.patch.object(query_engine, "_fetch_url", side_effect=secret_err):
            res = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="cn", force_refresh=True)
            self.assertTrue(res["ok"])
            cs = res["item"]["cache_status"]
            self.assertTrue(cs.startswith("local_fallback"))
            self.assertEqual(res["item"]["detail"]["description"], "简体旧详情-old_valid")

            code, out, err = self._run_cli(["detail", "unique", "The_Everlasting_Gaze", "--lang", "cn", "--refresh"])
            self.assertEqual(code, 0, err)
            self.assertIn("存库状态:", out)
            self.assertIn("可用旧详情", out)

            dumped = json.dumps(res, ensure_ascii=False) + "\n" + out + "\n" + err
            for secret in ("fixture-value", "example-token", "192.0.2.1", "alice", "private.key"):
                self.assertNotIn(secret, dumped)

        # Even unexpected exceptions from fetch_and_archive_detail must never leak raw secret strings
        with mock.patch.object(
            query_engine,
            "fetch_and_archive_detail",
            side_effect=RuntimeError("Bearer secret-token-xyz at https://internal.invalid/secret"),
        ):
            res_unexp = query_engine.get_entity_detail("unique", "The_Everlasting_Gaze", lang="tw", force_refresh=True)
            self.assertTrue(res_unexp["ok"])
            self.assertTrue(res_unexp["item"]["cache_status"].startswith("local_fallback"))
            self.assertNotIn("secret-token-xyz", res_unexp["item"]["cache_status"])
            self.assertNotIn("internal.invalid", res_unexp["item"]["cache_status"])
            self.assertEqual(res_unexp["item"]["detail"]["description"], "繁體舊詳情-old_valid")

        row = self._read_entity_row("unique", "The_Everlasting_Gaze")
        self.assertEqual(row["detail_json"], old_json)
        self.assertEqual(row["detail_fetched_at"], "2026-12-20T00:00:00Z")

    def test_stale_patch_version_fallback_preserves_old_detail_without_mutating_db(self) -> None:
        old_json = json.dumps(_complete_trilingual_detail("v1_0_0"), ensure_ascii=False)
        self._insert_entity(
            slug="Legacy_Unique",
            detail_json=old_json,
            detail_fetched_at="2026-11-01T00:00:00Z",
            patch_version="1.0.0",
        )

        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("should stop before HTTP on version mismatch")):
            res = query_engine.get_entity_detail("unique", "Legacy_Unique", lang="tw", auto_fetch=True)
            self.assertTrue(res["ok"])
            self.assertTrue(res["item"]["cache_status"].startswith("local_fallback"))
            self.assertEqual(res["item"]["detail"]["description"], "繁體舊詳情-v1_0_0")

        row = self._read_entity_row("unique", "Legacy_Unique")
        self.assertEqual(row["detail_json"], old_json)
        self.assertEqual(row["patch_version"], "1.0.0")

    def test_offline_env_auto_fetch_false_and_cli_offline_block_refresh(self) -> None:
        cached_json = json.dumps(_complete_trilingual_detail("keep"), ensure_ascii=False)
        self._insert_entity(slug="Cached_Item", detail_json=cached_json, detail_fetched_at="2026-12-25T00:00:00Z")
        self._insert_entity(slug="Empty_Item", detail_json="", detail_fetched_at="")

        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("offline must never fetch")) as m_fetch:
            # 1) auto_fetch=False with missing detail and with force_refresh=True
            r1 = query_engine.get_entity_detail("unique", "Empty_Item", auto_fetch=False)
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["item"]["cache_status"].startswith("local_fallback"))

            r2 = query_engine.get_entity_detail("unique", "Cached_Item", force_refresh=True, auto_fetch=False)
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["item"]["cache_status"].startswith("local_fallback"))
            self.assertEqual(r2["item"]["detail"]["description"], "繁體舊詳情-keep")

            # 2) POE_KB_OFFLINE=1 blocks auto_fetch=True, force_refresh=True, direct fetch, and CLI --refresh
            with mock.patch.dict(os.environ, {"POE_KB_OFFLINE": "1"}):
                r3 = query_engine.get_entity_detail("unique", "Empty_Item", auto_fetch=True)
                self.assertTrue(r3["ok"])
                self.assertTrue(r3["item"]["cache_status"].startswith("local_fallback"))

                r4 = query_engine.get_entity_detail("unique", "Cached_Item", force_refresh=True, auto_fetch=True)
                self.assertTrue(r4["ok"])
                self.assertTrue(r4["item"]["cache_status"].startswith("local_fallback"))
                self.assertEqual(r4["item"]["detail"]["description"], "繁體舊詳情-keep")

                with self.assertRaises(ValueError):
                    query_engine.fetch_and_archive_detail("unique", "Empty_Item")

                code_env, out_env, err_env = self._run_cli(["detail", "unique", "Empty_Item", "--refresh"])
                self.assertEqual(code_env, 0, err_env)
                self.assertIn("离线模式", out_env)
                self.assertIn("local_fallback", out_env)

            # 3) CLI --offline blocks both missing detail and --refresh
            code_off, out_off, err_off = self._run_cli(["detail", "unique", "Empty_Item", "--offline"])
            self.assertEqual(code_off, 0, err_off)
            self.assertIn("存库状态:", out_off)
            self.assertIn("local_fallback", out_off)

            code_off_ref, out_off_ref, err_off_ref = self._run_cli(
                ["detail", "unique", "Cached_Item", "--offline", "--refresh", "--json"]
            )
            self.assertEqual(code_off_ref, 0, err_off_ref)
            payload = json.loads(out_off_ref)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["item"]["cache_status"].startswith("local_fallback"))
            self.assertEqual(payload["item"]["detail"]["description"], "繁體舊詳情-keep")

            m_fetch.assert_not_called()

    def test_unknown_local_entity_does_not_hit_network(self) -> None:
        self._insert_entity(slug="The_Everlasting_Gaze", detail_json="")

        with mock.patch.object(query_engine, "_fetch_url", side_effect=AssertionError("unknown entity must not fetch")) as m_fetch:
            res = query_engine.get_entity_detail("unique", "Does_Not_Exist")
            self.assertFalse(res["ok"])

            with self.assertRaises(ValueError):
                query_engine.fetch_and_archive_detail("unique", "Does_Not_Exist")

            code_txt, _, err_txt = self._run_cli(["detail", "unique", "Does_Not_Exist"])
            self.assertNotEqual(code_txt, 0)
            self.assertIn("未找到", err_txt)

            code_js, out_js, _ = self._run_cli(["detail", "unique", "Does_Not_Exist", "--json"])
            self.assertNotEqual(code_js, 0)
            self.assertFalse(json.loads(out_js)["ok"])

            m_fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
