#!/usr/bin/env python3
"""
Standalone synthetic unit tests for empty/uninitialized/partial PoE2 KB handling
in poe-knowledge/kb/query_engine.py and portal_server.py.

Covers:
1. Missing DB file (never auto-creates an empty sqlite file on query).
2. Empty 0-table SQLite DB file.
3. Empty schema (tables exist with 0 rows, never treated as healthy or faked).
4. Base-only DB (base queries succeed; extended queries return NEEDS_SYNC with sync_extended hint).
5. Populated extended tables (happy path for all extended commands).
6. Filesystem-dependent commands (classes / any-set-triggers) missing vs present.
7. Real SQL errors (corrupt DB / missing column on non-empty table) are NOT swallowed.
8. CLI exit codes (non-zero on NEEDS_SYNC, 0 on healthy) and clean JSON/text output.
9. Web endpoints via portal_server.PortalHandler never leak tracebacks or raw sqlite no such table errors.
"""
from __future__ import annotations

import contextlib
import email
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
POE_KNOWLEDGE_DIR = FRAMEWORK_ROOT / "poe-knowledge"
KB_DIR = POE_KNOWLEDGE_DIR / "kb"

for _p in (str(KB_DIR), str(POE_KNOWLEDGE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import query_engine  # noqa: E402
import portal_server  # noqa: E402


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

EXTENDED_SCHEMA_SQL = """
CREATE TABLE vaal_enchants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_slug TEXT NOT NULL,
    group_tw TEXT, group_cn TEXT, group_en TEXT,
    category_tw TEXT, category_cn TEXT, category_en TEXT,
    level INTEGER,
    weight REAL,
    tags_json TEXT,
    text_tw TEXT, text_cn TEXT, text_en TEXT,
    url TEXT,
    patch_version TEXT
);
CREATE TABLE emotions (
    slug TEXT PRIMARY KEY,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    properties_tw TEXT, properties_cn TEXT, properties_en TEXT,
    effects_tw TEXT, effects_cn TEXT, effects_en TEXT,
    icon_url TEXT,
    url TEXT,
    patch_version TEXT
);
CREATE TABLE anoints (
    slug TEXT PRIMARY KEY,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    anoint_only INTEGER DEFAULT 0,
    emotion_slugs_json TEXT,
    recipe_tw TEXT, recipe_cn TEXT, recipe_en TEXT,
    stats_tw TEXT, stats_cn TEXT, stats_en TEXT,
    url TEXT,
    patch_version TEXT
);
CREATE TABLE bases (
    slug TEXT PRIMARY KEY,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    group_tw TEXT, group_cn TEXT, group_en TEXT,
    category_slug TEXT,
    category_tw TEXT, category_cn TEXT, category_en TEXT,
    item_class TEXT,
    req_level INTEGER DEFAULT 0,
    req_str INTEGER DEFAULT 0,
    req_dex INTEGER DEFAULT 0,
    req_int INTEGER DEFAULT 0,
    phys_dps REAL DEFAULT 0,
    crit_chance REAL DEFAULT 0,
    aps REAL DEFAULT 0,
    armour INTEGER DEFAULT 0,
    evasion INTEGER DEFAULT 0,
    energy_shield INTEGER DEFAULT 0,
    block_chance INTEGER DEFAULT 0,
    spirit INTEGER DEFAULT 0,
    implicits_tw TEXT, implicits_cn TEXT, implicits_en TEXT,
    granted_skills_json TEXT,
    stats_json TEXT,
    url TEXT,
    patch_version TEXT
);
CREATE TABLE skill_levels (
    slug TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    gem_level INTEGER NOT NULL,
    req_level INTEGER DEFAULT 0,
    mana_cost REAL DEFAULT 0,
    damage_pct REAL DEFAULT 0,
    spell_min REAL DEFAULT 0,
    spell_max REAL DEFAULT 0,
    spell_avg REAL DEFAULT 0,
    row_json TEXT,
    patch_version TEXT,
    PRIMARY KEY (slug, gem_level)
);
CREATE TABLE endgame_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    category_tw TEXT, category_cn TEXT, category_en TEXT,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    summary_tw TEXT, summary_cn TEXT, summary_en TEXT,
    extra_json TEXT,
    url TEXT,
    patch_version TEXT
);
CREATE TABLE ascendancy_choices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asc_slug TEXT NOT NULL,
    asc_tw TEXT, asc_cn TEXT, asc_en TEXT,
    node_id TEXT,
    node_tw TEXT, node_cn TEXT, node_en TEXT,
    choices_tw_json TEXT, choices_cn_json TEXT, choices_en_json TEXT,
    stats_tw TEXT, stats_cn TEXT, stats_en TEXT,
    patch_version TEXT
);
CREATE TABLE class_tree_overrides (
    class_key TEXT NOT NULL,
    node_id TEXT NOT NULL,
    class_tw TEXT, class_cn TEXT, class_en TEXT,
    name_tw TEXT, name_cn TEXT, name_en TEXT,
    is_notable INTEGER DEFAULT 0,
    stats_tw TEXT, stats_cn TEXT, stats_en TEXT,
    patch_version TEXT,
    PRIMARY KEY (class_key, node_id)
);
"""


class _DummyServer:
    allowed_hosts = {"127.0.0.1:8765", "localhost:8765"}
    allowed_origins = {"http://127.0.0.1:8765", "http://localhost:8765"}
    session_token = "synthetic-test-token"


def _invoke_portal_endpoint(
    method: str,
    path: str,
    body_obj: dict | None = None,
) -> tuple[int, str, dict]:
    raw_body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8") if body_obj is not None else b""
    hdr_lines = ["Host: 127.0.0.1:8765"]
    if method == "POST":
        hdr_lines.append("Content-Type: application/json")
        hdr_lines.append(f"Content-Length: {len(raw_body)}")
    handler = object.__new__(portal_server.PortalHandler)
    handler.server = _DummyServer()
    handler.command = method
    handler.path = path
    handler.request_version = "HTTP/1.1"
    handler.requestline = f"{method} {path} HTTP/1.1"
    handler.client_address = ("127.0.0.1", 54321)
    handler.close_connection = True
    handler.wfile = io.BytesIO()
    handler.rfile = io.BytesIO(raw_body)
    handler.headers = email.message_from_string("\r\n".join(hdr_lines) + "\r\n\r\n")
    handler.log_message = lambda *args, **kwargs: None

    if method == "GET":
        handler.do_GET()
    elif method == "POST":
        handler.do_POST()
    else:
        raise ValueError(f"Unsupported method: {method}")

    raw_resp = handler.wfile.getvalue().decode("utf-8")
    head, body_text = raw_resp.split("\r\n\r\n", 1)
    status_code = int(head.splitlines()[0].split()[1])
    payload = json.loads(body_text)
    return status_code, raw_resp, payload


class EmptyKBTestCase(unittest.TestCase):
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

        self._patches = [
            mock.patch.object(query_engine, "DB_PATH", self.db_path),
            mock.patch.object(query_engine, "KNOWLEDGE_DIR", self.knowledge_dir),
            mock.patch.object(query_engine, "VERSIONS_PATH", self.versions_path),
            mock.patch.object(portal_server, "kb_engine", query_engine),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _create_empty_sqlite(self) -> None:
        con = sqlite3.connect(str(self.db_path))
        con.close()

    def _create_base_db(self, *, populate: bool = True, version: str = "1.0.1") -> None:
        con = sqlite3.connect(str(self.db_path))
        try:
            con.executescript(BASE_SCHEMA_SQL)
            con.execute("INSERT INTO meta (key, value) VALUES (?, ?)", ("patch_version", version))
            con.execute("INSERT INTO meta (key, value) VALUES (?, ?)", ("counts_json", '{"unique": 99}'))
            if populate:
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
                        "unique", "everlasting_gaze", "Amulet",
                        "永恆凝視", "永恒凝视", "The Everlasting Gaze",
                        "青金項鍊", "青金项链", "Azure Amulet",
                        "Amulet", "项链", "Amulet",
                        "Lv 10", "Lv 10", "Lv 10",
                        "獲得相當於最大魔力 25% 的額外最大能量護盾",
                        "获得相当于魔力上限 25% 的额外能量护盾上限",
                        "Gain 25% of Maximum Mana as Extra Maximum Energy Shield",
                        json.dumps({"tw": {"description": "Synthetic detail"}}),
                        "", "",
                        "https://poe2db.tw/tw/The_Everlasting_Gaze",
                        "https://poe2db.tw/cn/The_Everlasting_Gaze",
                        "https://poe2db.tw/us/The_Everlasting_Gaze",
                        version, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z",
                    ),
                )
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

    def _add_extended_tables(self, *, populate: bool = True, version: str = "1.0.1") -> None:
        con = sqlite3.connect(str(self.db_path))
        try:
            con.executescript(EXTENDED_SCHEMA_SQL)
            if populate:
                con.execute(
                    """
                    INSERT INTO vaal_enchants (
                        category_slug, group_tw, group_cn, group_en,
                        category_tw, category_cn, category_en,
                        level, weight, tags_json, text_tw, text_cn, text_en, url, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "Bows", "武器", "武器", "Weapons",
                        "弓", "弓", "Bows",
                        1, 1000.0, '["attack"]',
                        "附加 10 至 20 點閃電傷害", "附加 10 至 20 点闪电伤害", "Adds 10 to 20 Lightning Damage",
                        "https://poe2db.tw/us/Bows", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO emotions (
                        slug, name_tw, name_cn, name_en,
                        properties_tw, properties_cn, properties_en,
                        effects_tw, effects_cn, effects_en, icon_url, url, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    ("Ire", "憤怒", "愤怒", "Distilled Ire", "", "", "", "", "", "", "", "", version),
                )
                con.execute(
                    """
                    INSERT INTO anoints (
                        slug, name_tw, name_cn, name_en, anoint_only,
                        emotion_slugs_json, recipe_tw, recipe_cn, recipe_en,
                        stats_tw, stats_cn, stats_en, url, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "wild_storm", "狂暴風暴", "狂暴风暴", "Wild Storm", 1,
                        '["Ire","Ire","Ire"]', "憤怒 + 憤怒 + 憤怒", "愤怒 + 愤怒 + 愤怒", "Ire + Ire + Ire",
                        "閃電傷害提高 15%", "闪电伤害提高 15%", "15% increased Lightning Damage",
                        "https://poe2db.tw/us/Wild_Storm", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO bases (
                        slug, name_tw, name_cn, name_en,
                        group_tw, group_cn, group_en,
                        category_slug, category_tw, category_cn, category_en,
                        item_class, req_level, phys_dps, crit_chance, aps,
                        armour, evasion, energy_shield, block_chance, spirit,
                        implicits_tw, implicits_cn, implicits_en,
                        granted_skills_json, stats_json, url, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "dualstring_bow", "雙弦弓", "双弦弓", "Dualstring Bow",
                        "武器", "武器", "Weapons",
                        "Bows", "弓", "弓", "Bows",
                        "Bow", 28, 85.5, 5.0, 1.2,
                        0, 0, 0, 0, 0,
                        "額外發射 1 支箭矢", "额外发射 1 支箭矢", "Bow Attacks fire an additional Arrow",
                        "[]", "{}", "https://poe2db.tw/us/Dualstring_Bow", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO skill_levels (
                        slug, entity_type, name_tw, name_cn, name_en,
                        gem_level, req_level, mana_cost, damage_pct,
                        spell_min, spell_max, spell_avg, row_json, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "spark", "skill", "電球", "电球", "Spark",
                        20, 90, 42.0, 180.0, 100.0, 300.0, 200.0, "{}", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO endgame_entries (
                        kind, entry_key, category_tw, category_cn, category_en,
                        name_tw, name_cn, name_en, summary_tw, summary_cn, summary_en,
                        extra_json, url, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "boss", "arbiter", "終局", "终局", "Pinnacle",
                        "灰燼仲裁者", "灰烬仲裁者", "The Arbiter of Ash",
                        "掉落測試", "掉落测试", "Drop test", "{}", "", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO ascendancy_choices (
                        asc_slug, asc_tw, asc_cn, asc_en, node_id,
                        node_tw, node_cn, node_en,
                        choices_tw_json, choices_cn_json, choices_en_json,
                        stats_tw, stats_cn, stats_en, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "tactician", "戰術家", "战术家", "Tactician", "1001",
                        "戰團選擇", "战团选择", "Warband Choice",
                        '[{"name":"A","stats":["+10 精魂"]}]',
                        '[{"name":"A","stats":["+10 精魂"]}]',
                        '[{"name":"A","stats":["+10 Spirit"]}]',
                        "", "", "", version,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO class_tree_overrides (
                        class_key, node_id, class_tw, class_cn, class_en,
                        name_tw, name_cn, name_en, is_notable,
                        stats_tw, stats_cn, stats_en, patch_version
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "Sorceress", "2001", "魔法使", "魔巫", "Sorceress",
                        "魔力湧流", "魔力涌流", "Mana Surge", 1,
                        "魔力回復率提高 20%", "魔力回复率提高 20%", "20% increased Mana Regeneration Rate",
                        version,
                    ),
                )
            con.commit()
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

    def _assert_needs_sync(self, res: dict, *, expected_tables: list[str] | None = None, expected_empty: list[str] | None = None) -> None:
        self.assertFalse(res.get("ok"))
        self.assertFalse(res.get("ready"))
        self.assertEqual(res.get("status"), "NEEDS_SYNC")
        self.assertEqual(res.get("error_code"), "NEEDS_SYNC")
        self.assertTrue(res.get("hint"))
        self.assertIn("NEEDS_SYNC", res.get("error", ""))
        self.assertNotIn("no such table", res.get("error", "").lower())
        if expected_tables is not None:
            for tbl in expected_tables:
                self.assertIn(tbl, res.get("missing_tables", []))
        if expected_empty is not None:
            for tbl in expected_empty:
                self.assertIn(tbl, res.get("empty_tables", []))

    def test_missing_db_returns_needs_sync_and_does_not_create_file(self) -> None:
        self.assertFalse(self.db_path.exists())

        st = query_engine.get_kb_status()
        self._assert_needs_sync(st, expected_tables=["meta", "entities", "local_mods"])
        self.assertFalse(st["db_exists"])
        self.assertEqual(st["counts"], {})

        for fn_res, req_tbls in (
            (query_engine.search_synergy("mana"), ["entities", "local_mods"]),
            (query_engine.search_synergy(""), ["entities", "local_mods"]),
            (query_engine.list_atlas_entities("unique"), ["entities"]),
            (query_engine.get_entity_detail("unique", "everlasting_gaze", auto_fetch=False), ["entities"]),
            (query_engine.list_entities(), ["entities"]),
            (query_engine.audit_term("mana"), ["entities", "local_mods"]),
            (query_engine.match_entities_longest("永恆凝視"), ["entities"]),
            (query_engine.query_vaal_enchants("fire"), ["vaal_enchants"]),
            (query_engine.query_anoints("storm"), ["anoints"]),
            (query_engine.query_bases("bow"), ["bases"]),
            (query_engine.rank_skills_by_level(20), ["skill_levels"]),
            (query_engine.query_endgame("boss"), ["endgame_entries"]),
            (query_engine.query_ascendancy_choices("tactician"), ["ascendancy_choices"]),
            (query_engine.query_class_overrides("Sorceress"), ["class_tree_overrides"]),
        ):
            self._assert_needs_sync(fn_res, expected_tables=req_tbls)

        # ai_build_synthesis should stop at NEEDS_SYNC without attempting external HTTP
        with mock.patch.object(query_engine.urllib.request, "urlopen") as mock_open:
            ai_res = query_engine.ai_build_synthesis("mana", "http://127.0.0.1:9999/v1", "k", "m")
            self._assert_needs_sync(ai_res, expected_tables=["entities", "local_mods"])
            mock_open.assert_not_called()

        # Crucially, querying a missing DB (including audit) must NOT create a 0-byte sqlite file
        self.assertFalse(self.db_path.exists())

    def test_empty_sqlite_file_zero_tables(self) -> None:
        self._create_empty_sqlite()

        st = query_engine.get_kb_status()
        self._assert_needs_sync(st, expected_tables=["meta", "entities", "local_mods"])
        self.assertTrue(st["db_exists"])
        self.assertEqual(st["counts"], {})

        sr = query_engine.search_synergy("魔力")
        self._assert_needs_sync(sr, expected_tables=["entities", "local_mods"])
        self.assertEqual(sr["uniques"], [])

        vr = query_engine.query_vaal_enchants()
        self._assert_needs_sync(vr, expected_tables=["vaal_enchants"])
        self.assertIn("poe-knowledge/kb/sync_extended.py --from-foundry <foundry_dir>", vr["sync_commands"])

    def test_empty_schema_zero_rows_not_treated_as_healthy(self) -> None:
        self._create_base_db(populate=False)
        self._add_extended_tables(populate=False)

        st = query_engine.get_kb_status()
        self._assert_needs_sync(st, expected_empty=["entities"])
        # Must NOT fabricate counts from stale meta.counts_json
        self.assertEqual(st["counts"], {})
        self.assertFalse(st["extended_ready"])
        self.assertIn("vaal_enchants", st["empty_extended_tables"])

        self._assert_needs_sync(query_engine.search_synergy("mana"), expected_empty=["entities"])
        self._assert_needs_sync(query_engine.list_entities(), expected_empty=["entities"])
        self._assert_needs_sync(query_engine.audit_term("mana"), expected_empty=["entities"])
        self._assert_needs_sync(query_engine.query_vaal_enchants(), expected_empty=["vaal_enchants"])
        self._assert_needs_sync(query_engine.query_bases(), expected_empty=["bases"])

    def test_base_populated_without_extended_tables(self) -> None:
        self._create_base_db(populate=True)

        st = query_engine.get_kb_status()
        self.assertTrue(st["ok"])
        self.assertTrue(st["ready"])
        self.assertEqual(st["status"], "OK")
        self.assertFalse(st["extended_ready"])
        self.assertEqual(st["counts"].get("unique"), 1)
        self.assertEqual(set(st["missing_extended_tables"]), set(query_engine.EXTENDED_TABLES))
        self.assertIn("sync_extended.py", st["extended_hint"])

        # Base queries succeed
        sr = query_engine.search_synergy("魔力")
        self.assertTrue(sr["ok"])
        self.assertEqual(len(sr["uniques"]), 1)

        lr = query_engine.list_entities(entity_types=["unique"])
        self.assertTrue(lr["ok"])
        self.assertEqual(lr["returned"], 1)

        ar = query_engine.list_atlas_entities("unique")
        self.assertTrue(ar["ok"])
        self.assertEqual(ar["total"], 1)

        dr = query_engine.get_entity_detail("unique", "everlasting_gaze", auto_fetch=False)
        self.assertTrue(dr["ok"])
        self.assertEqual(dr["item"]["slug"], "everlasting_gaze")

        aud = query_engine.audit_term("魔力")
        self.assertTrue(aud["ok"])
        self.assertIn("unique", aud["entities_by_type"])

        mr = query_engine.match_entities_longest("搭配永恆凝視使用")
        self.assertTrue(mr["ok"])
        self.assertEqual(mr["count"], 1)

        # All 7 extended queries report NEEDS_SYNC with exact missing table + sync_extended hint
        for res, tbl in (
            (query_engine.query_vaal_enchants(), "vaal_enchants"),
            (query_engine.query_anoints(), "anoints"),
            (query_engine.query_bases(), "bases"),
            (query_engine.rank_skills_by_level(), "skill_levels"),
            (query_engine.query_endgame(), "endgame_entries"),
            (query_engine.query_ascendancy_choices(), "ascendancy_choices"),
            (query_engine.query_class_overrides(), "class_tree_overrides"),
        ):
            self._assert_needs_sync(res, expected_tables=[tbl])
            self.assertIn("poe-knowledge/kb/sync_extended.py --from-foundry <foundry_dir>", res["sync_commands"])

    def test_populated_extended_tables_succeed(self) -> None:
        self._create_base_db(populate=True)
        self._add_extended_tables(populate=True)

        st = query_engine.get_kb_status()
        self.assertTrue(st["ok"])
        self.assertTrue(st["ready"])
        self.assertTrue(st["extended_ready"])
        self.assertEqual(st["missing_extended_tables"], [])
        self.assertEqual(st["empty_extended_tables"], [])

        self.assertEqual(query_engine.query_vaal_enchants(category="Bows")["count"], 1)
        self.assertEqual(query_engine.query_anoints(anoint_only=True)["count"], 1)
        self.assertEqual(query_engine.query_bases(category="Bows")["count"], 1)
        self.assertEqual(query_engine.rank_skills_by_level(level=20, metric="damage_pct")["count"], 1)
        self.assertEqual(query_engine.query_endgame(kind="boss")["count"], 1)
        self.assertEqual(query_engine.query_ascendancy_choices("tactician")["count"], 1)
        self.assertEqual(query_engine.query_class_overrides("Sorceress")["count"], 1)

    def test_filesystem_commands_missing_and_present(self) -> None:
        cls_missing = query_engine.list_item_classes()
        self._assert_needs_sync(cls_missing)
        self.assertIn("poe-knowledge/mods/poe2/*.json", cls_missing["missing_dependencies"])

        trig_missing = query_engine.list_any_set_triggers()
        self._assert_needs_sync(trig_missing)
        self.assertTrue(trig_missing["missing_dependencies"])

        # Add minimal synthetic files
        mods_dir = self.knowledge_dir / "mods" / "poe2"
        mods_dir.mkdir(parents=True, exist_ok=True)
        (mods_dir / "Bows.json").write_text(
            json.dumps({
                "item_class": "Bows",
                "label": "弓",
                "item_group": "weapon",
                "class_availability": "active",
                "pools": {"bloodmark": []},
            }),
            encoding="utf-8",
        )
        cls_ok = query_engine.list_item_classes()
        self.assertTrue(cls_ok["ok"])
        self.assertEqual(cls_ok["total"], 1)

        skills_dir = self.root / "tools" / "poe-kit" / "pob-bridge" / "engines" / "PoE2" / "Data" / "Skills"
        skills_dir.mkdir(parents=True, exist_ok=True)
        (skills_dir / "other.lua").write_text(
            'skills["TestTrigger"] = {\n'
            '  name = "Test Trigger",\n'
            '  fromItem = true, -- Metadata/Items/Weapons/TwoHandWeapons/Bows/Bow1\n'
            '  constantStats = { { "triggerable_in_any_set", 1 } },\n'
            '}\n',
            encoding="utf-8",
        )
        trig_ok = query_engine.list_any_set_triggers()
        self.assertTrue(trig_ok["ok"])
        self.assertEqual(trig_ok["total"], 1)

    def test_real_sql_errors_are_not_swallowed(self) -> None:
        # 1) Corrupt non-SQLite file must raise sqlite3.DatabaseError
        self.db_path.write_bytes(b"NOT A VALID SQLITE DATABASE FILE")
        with self.assertRaises(sqlite3.DatabaseError):
            query_engine.get_kb_status()
        with self.assertRaises(sqlite3.DatabaseError):
            query_engine.search_synergy("mana")

        # 2) Valid SQLite DB where table exists & has a row, but schema is broken (missing column)
        self.db_path.unlink()
        con = sqlite3.connect(str(self.db_path))
        try:
            con.executescript(
                """
                CREATE TABLE entities (entity_type TEXT, slug TEXT);
                INSERT INTO entities VALUES ('unique', 'broken');
                CREATE TABLE local_mods (slot_slug TEXT);
                CREATE TABLE vaal_enchants (id INTEGER PRIMARY KEY);
                INSERT INTO vaal_enchants VALUES (1);
                """
            )
            con.commit()
        finally:
            con.close()

        with self.assertRaises(sqlite3.OperationalError) as ctx_search:
            query_engine.search_synergy("mana")
        self.assertIn("no such column", str(ctx_search.exception).lower())

        with self.assertRaises(sqlite3.OperationalError) as ctx_vaal:
            query_engine.query_vaal_enchants(category="Bows")
        self.assertIn("no such column", str(ctx_vaal.exception).lower())

    def test_cli_exit_codes_across_commands(self) -> None:
        self._create_empty_sqlite()

        cli_cases = [
            ["status"],
            ["classes", "--json"],
            ["classes"],
            ["any-set-triggers", "--json"],
            ["any-set-triggers"],
            ["audit", "mana", "--json"],
            ["audit", "mana"],
            ["search", "mana", "--json"],
            ["search", "mana"],
            ["list", "--json"],
            ["list"],
            ["detail", "unique", "everlasting_gaze", "--json"],
            ["vaal", "--json"],
            ["vaal"],
            ["anoint", "--json"],
            ["anoint"],
            ["bases", "--json"],
            ["bases"],
            ["rank-skills", "--json"],
            ["rank-skills"],
            ["endgame", "--json"],
            ["endgame"],
            ["ascendancy-choices", "--json"],
            ["ascendancy-choices"],
            ["class-overrides", "--json"],
            ["class-overrides"],
            ["match-entities", "永恆凝視", "--json"],
        ]

        for argv in cli_cases:
            code, out, err = self._run_cli(argv)
            combined = out + err
            self.assertNotEqual(code, 0, f"Expected non-zero exit code for {argv}")
            self.assertIn("NEEDS_SYNC", combined, f"Expected NEEDS_SYNC for {argv}")
            self.assertNotIn("Traceback", combined, f"Traceback leaked for {argv}")
            self.assertNotIn("no such table", combined.lower(), f"Raw sqlite error leaked for {argv}")
            if "--json" in argv or argv[0] in ("status", "detail", "match-entities"):
                parsed = json.loads(out)
                self.assertEqual(parsed.get("status"), "NEEDS_SYNC")
                self.assertFalse(parsed.get("ok"))

        # Base-only DB: base CLI commands succeed (exit 0); extended commands exit non-zero
        self.db_path.unlink()
        self._create_base_db(populate=True)

        for ok_argv in (
            ["status"],
            ["search", "魔力", "--json"],
            ["list", "--type", "unique", "--json"],
            ["detail", "unique", "everlasting_gaze", "--json"],
            ["audit", "魔力", "--json"],
            ["match-entities", "永恆凝視", "--json"],
        ):
            code, out, err = self._run_cli(ok_argv)
            self.assertEqual(code, 0, f"Expected exit 0 for {ok_argv}, stderr={err}")
            parsed = json.loads(out)
            self.assertTrue(parsed.get("ok"), f"Expected ok=True for {ok_argv}")

        for ext_argv in (
            ["vaal", "--json"],
            ["anoint", "--json"],
            ["bases", "--json"],
            ["rank-skills", "--json"],
            ["endgame", "--json"],
            ["ascendancy-choices", "--json"],
            ["class-overrides", "--json"],
        ):
            code, out, err = self._run_cli(ext_argv)
            self.assertNotEqual(code, 0, f"Expected non-zero exit for missing extended table: {ext_argv}")
            parsed = json.loads(out)
            self.assertEqual(parsed.get("status"), "NEEDS_SYNC")
            self.assertIn("poe-knowledge/kb/sync_extended.py --from-foundry <foundry_dir>", parsed.get("sync_commands", []))

    def test_web_portal_endpoints_never_leak_traceback(self) -> None:
        self._create_empty_sqlite()

        for path in (
            "/api/kb/status",
            "/api/kb/search?q=mana",
            "/api/kb/list?type=unique",
            "/api/kb/detail?type=unique&slug=everlasting_gaze",
        ):
            code, raw_resp, payload = _invoke_portal_endpoint("GET", path)
            self.assertEqual(code, 200, f"Unexpected HTTP {code} for {path}: {raw_resp}")
            self.assertNotIn("Traceback", raw_resp)
            self.assertNotIn("no such table", raw_resp.lower())
            self._assert_needs_sync(payload)

        with mock.patch.object(query_engine.urllib.request, "urlopen") as mock_open:
            code, raw_resp, payload = _invoke_portal_endpoint(
                "POST",
                "/api/kb/ai_build",
                body_obj={"query": "mana", "api_base": "http://127.0.0.1:9999/v1", "api_key": "k", "model": "m"},
            )
            self.assertEqual(code, 400)
            self.assertNotIn("Traceback", raw_resp)
            self.assertNotIn("no such table", raw_resp.lower())
            self._assert_needs_sync(payload)
            mock_open.assert_not_called()

        # Real SQL error on broken non-empty table returns JSON 500 without Python traceback
        self.db_path.unlink()
        con = sqlite3.connect(str(self.db_path))
        try:
            con.executescript(
                """
                CREATE TABLE entities (entity_type TEXT, slug TEXT);
                INSERT INTO entities VALUES ('unique', 'broken');
                CREATE TABLE local_mods (slot_slug TEXT);
                """
            )
            con.commit()
        finally:
            con.close()

        code, raw_resp, payload = _invoke_portal_endpoint("GET", "/api/kb/search?q=mana")
        self.assertEqual(code, 500)
        self.assertFalse(payload.get("ok"))
        self.assertNotIn("Traceback", raw_resp)
        self.assertIn("no such column", payload.get("error", "").lower())


if __name__ == "__main__":
    unittest.main()
