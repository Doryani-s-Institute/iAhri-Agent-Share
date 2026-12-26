#!/usr/bin/env python3
"""Standalone unit tests for poe-knowledge/kb/sync_extended.py."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent
KB_DIR = FRAMEWORK_DIR / "poe-knowledge" / "kb"
if str(KB_DIR) not in sys.path:
    sys.path.insert(0, str(KB_DIR))

import sync_base  # noqa: E402
import sync_extended  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    if text:
        text += "\n"
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _insert_entity(
    con: sqlite3.Connection,
    *,
    entity_type: str,
    slug: str,
    name_tw: str,
    name_cn: str,
    name_en: str,
    mods_tw: str = "",
    mods_cn: str = "",
    mods_en: str = "",
    version: str = "1.0.1",
) -> None:
    con.execute(
        """
        INSERT OR REPLACE INTO entities (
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
            entity_type, slug, "",
            name_tw, name_cn, name_en,
            "", "", "",
            "", "", "",
            "", "", "",
            mods_tw, mods_cn, mods_en,
            "", "", "",
            "", "", "",
            version, "", "",
        ),
    )


def _create_base_db(db_path: Path, *, with_extended: bool = False) -> None:
    con = sqlite3.connect(str(db_path))
    try:
        sync_base.init_db(con)
        _insert_entity(
            con,
            entity_type="support",
            slug="Keep_Support",
            name_tw="保留輔助",
            name_cn="保留辅助",
            name_en="Keep Support",
            mods_en="Supported Skills deal 10% more Damage",
        )
        _insert_entity(
            con,
            entity_type="support",
            slug="Removed_Support",
            name_tw="下架輔助",
            name_cn="下架辅助",
            name_en="Removed Support",
            mods_en="Obsolete support mod",
        )
        _insert_entity(
            con,
            entity_type="skill",
            slug="Fireball",
            name_tw="火球",
            name_cn="火球",
            name_en="Fireball",
            mods_en="Throws a fireball",
        )
        _insert_entity(
            con,
            entity_type="unique",
            slug="Moon_Blade",
            name_tw="月刃",
            name_cn="月刃",
            name_en="Moon Blade",
            mods_tw="賦予技能：等級 10 裂月斬",
            mods_cn="赋予技能：等级 10 裂月斩",
            mods_en="Grants Skill: Level 10 Lunar Slash",
        )
        sync_base.rebuild_fts(con)
        con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", ("patch_version", "1.0.1"))
        if with_extended:
            sync_extended.ensure_extended_schema(con)
            con.execute(
                """
                INSERT INTO skill_levels (
                    slug, entity_type, name_tw, name_cn, name_en,
                    gem_level, req_level, mana_cost, damage_pct,
                    spell_min, spell_max, spell_avg, row_json, patch_version
                ) VALUES ('Fireball','skill','火球','火球','Fireball',1,1,5,100,10,20,15,'{}','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO vaal_enchants (
                    category_slug, group_tw, group_cn, group_en,
                    category_tw, category_cn, category_en,
                    level, weight, tags_json, text_tw, text_cn, text_en, url, patch_version
                ) VALUES ('ring','飾品','饰品','Jewellery','戒指','戒指','Ring',1,100,'[]','舊詞','旧词','Old Vaal','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO emotions (
                    slug, name_tw, name_cn, name_en,
                    properties_tw, properties_cn, properties_en,
                    effects_tw, effects_cn, effects_en, icon_url, url, patch_version
                ) VALUES ('emo_old','舊情感','旧情感','Old Emotion','','','','','','','','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO anoints (
                    slug, name_tw, name_cn, name_en, anoint_only,
                    emotion_slugs_json, recipe_tw, recipe_cn, recipe_en,
                    stats_tw, stats_cn, stats_en, url, patch_version
                ) VALUES ('ano_old','舊塗油','旧涂油','Old Anoint',0,'[]','','','','','','','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO bases (
                    slug, name_tw, name_cn, name_en,
                    group_tw, group_cn, group_en,
                    category_slug, category_tw, category_cn, category_en,
                    item_class, req_level, req_str, req_dex, req_int,
                    phys_dps, crit_chance, aps, armour, evasion, energy_shield, block_chance, spirit,
                    implicits_tw, implicits_cn, implicits_en,
                    granted_skills_json, stats_json, url, patch_version
                ) VALUES ('base_old','舊底材','旧底材','Old Base','','','','ring','','','','Ring',1,0,0,0,0,0,0,0,0,0,0,0,'','','','[]','{}','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO endgame_entries (
                    kind, entry_key, category_tw, category_cn, category_en,
                    name_tw, name_cn, name_en,
                    summary_tw, summary_cn, summary_en, extra_json, url, patch_version
                ) VALUES
                    ('boss','old_boss','首領','首领','Boss','舊王','旧王','Old Boss','','','','{}','','1.0.1'),
                    ('catalyst','old_cat','催化劑','催化剂','Catalyst','舊催化','旧催化','Old Catalyst','','','','{}','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO ascendancy_choices (
                    asc_slug, asc_tw, asc_cn, asc_en, node_id,
                    node_tw, node_cn, node_en,
                    choices_tw_json, choices_cn_json, choices_en_json,
                    stats_tw, stats_cn, stats_en, patch_version
                ) VALUES ('asc_old','舊升華','旧升华','Old Asc','1','節點','节点','Node','[]','[]','[]','','','','1.0.1')
                """
            )
            con.execute(
                """
                INSERT INTO class_tree_overrides (
                    class_key, node_id, class_tw, class_cn, class_en,
                    name_tw, name_cn, name_en, is_notable,
                    stats_tw, stats_cn, stats_en, patch_version
                ) VALUES ('warrior','10','戰士','战士','Warrior','舊覆蓋','旧覆盖','Old Override',0,'','','','1.0.1')
                """
            )
        con.commit()
    finally:
        con.close()


def _create_full_foundry(foundry_root: Path, *, empty_all: bool = False) -> Path:
    out = foundry_root / "output"
    out.mkdir(parents=True, exist_ok=True)
    for rel in sync_extended.REQUIRED_FOUNDRY_FILES:
        p = out / rel
        if rel.endswith(".json"):
            _write_json(p, {})
        else:
            _write_jsonl(p, [])
    if empty_all:
        return foundry_root

    _write_jsonl(
        out / "skills" / "poe2_skills.jsonl",
        [
            {
                "slug": "Keep_Support",
                "name": "保留辅助",
                "category": "Support Gem",
                "description": "保留辅助描述",
            },
            {
                "slug": "Lunar_Slash",
                "name": "裂月斩",
                "category": "Skill Gem",
                "description": "释放月光斩击",
                "tags": "攻击, 冰霜",
            },
            {
                "slug": "Fireball",
                "name": "火球",
                "category": "Skill Gem",
                "description": "发射火球",
            },
        ],
    )
    _write_jsonl(
        out / "en" / "skills" / "poe2_skills.jsonl",
        [
            {
                "slug": "Keep_Support",
                "name": "Keep Support",
                "category": "Support Gem",
                "description": "Keep support desc",
            },
            {
                "slug": "Lunar_Slash",
                "name": "Lunar Slash",
                "category": "Skill Gem",
                "description": "Unleash a crescent slash",
                "tags": "Attack, Cold",
                "level_effect": {
                    "headers": ["Level", "Req Lvl", "Mana", "Base Damage"],
                    "rows": [["1", "10", "12", "150%"]],
                },
            },
            {
                "slug": "Fireball",
                "name": "Fireball",
                "category": "Skill Gem",
                "description": "Throws a fireball",
                "recommended_supports": ["Keep Support"],
                "level_effect": {
                    "headers": ["Level", "Req Lvl", "Mana", "Damage"],
                    "rows": [["1", "1", "8", "20 to 40"]],
                },
            },
        ],
    )
    _write_jsonl(
        out / "bases" / "poe2_vaal_enchants.jsonl",
        [{"category_slug": "ring", "group": "饰品", "category": "戒指", "level": 1, "weight": 100, "text": "+10 生命上限"}],
    )
    _write_jsonl(
        out / "en" / "bases" / "poe2_vaal_enchants.jsonl",
        [{"category_slug": "ring", "group": "Jewellery", "category": "Ring", "level": 1, "weight": 100, "text": "+10 to Maximum Life"}],
    )
    _write_jsonl(
        out / "liquid_emotions" / "poe2_emotions.jsonl",
        [{"slug": "emo_new", "name": "稀释的液化绝望", "english_name": "Diluted Liquid Despair", "properties": [], "effects": ["效果"]}],
    )
    _write_jsonl(
        out / "en" / "liquid_emotions" / "poe2_emotions.jsonl",
        [{"slug": "emo_new", "name": "Diluted Liquid Despair", "properties": [], "effects": ["Effect"]}],
    )
    _write_jsonl(
        out / "liquid_emotions" / "poe2_anoints.jsonl",
        [{"slug": "ano_new", "name": "冰霜之力", "english_name": "Cold Power", "recipe_str": "绝望", "stats": ["+10% 冰霜伤害"]}],
    )
    _write_jsonl(
        out / "en" / "liquid_emotions" / "poe2_anoints.jsonl",
        [{"slug": "ano_new", "name": "Cold Power", "recipe_str": "Despair", "stats": ["+10% Cold Damage"]}],
    )
    _write_jsonl(
        out / "bases" / "poe2_bases.jsonl",
        [{"slug": "base_new", "name": "铁戒", "name_en": "Iron Ring", "group": "饰品", "category_slug": "ring", "category": "戒指", "req_level": 1}],
    )
    _write_jsonl(
        out / "en" / "bases" / "poe2_bases.jsonl",
        [{"slug": "base_new", "name": "Iron Ring", "group": "Jewellery", "category_slug": "ring", "category": "Ring", "item_class": "Ring"}],
    )
    _write_jsonl(
        out / "bosses" / "poe2_bosses.jsonl",
        [{"slug": "new_boss", "category": "终局", "name": "新王", "english_name": "New Boss", "drops": []}],
    )
    _write_jsonl(
        out / "en" / "bosses" / "poe2_bosses.jsonl",
        [{"slug": "new_boss", "category": "Endgame", "name": "New Boss", "drops": []}],
    )
    _write_jsonl(
        out / "crafting" / "poe2_catalysts.jsonl",
        [{"slug": "new_cat", "target_tag": "生命", "name": "新催化", "description": "强化生命词缀"}],
    )
    _write_jsonl(
        out / "en" / "crafting" / "poe2_catalysts.jsonl",
        [{"slug": "new_cat", "target_tag": "Life", "name": "New Catalyst", "description": "Enhances Life modifiers"}],
    )
    _write_jsonl(
        out / "ascendancies" / "poe2_ascendancies.jsonl",
        [{"slug": "asc_new", "name": "武器大师", "english_name": "Tactician", "nodes": [{"id": "9", "name": "战团", "choices": [{"name": "分支A", "stats": ["+10 护甲"]}]}]}],
    )
    _write_jsonl(
        out / "en" / "ascendancies" / "poe2_ascendancies.jsonl",
        [{"slug": "asc_new", "name": "Tactician", "nodes": [{"id": "9", "name": "Cohort", "choices": [{"name": "Branch A", "stats": ["+10 Armour"]}]}]}],
    )
    _write_json(
        out / "passive_tree" / "poe2_passive_graph.json",
        {"class_options": [{"key": "warrior", "name": "战士", "overrides": {"10": {"name": "力量", "stats": ["+10 力量"]}}}]},
    )
    _write_json(
        out / "en" / "passive_tree" / "poe2_passive_graph.json",
        {"class_options": [{"key": "warrior", "name": "Warrior", "overrides": {"10": {"name": "Strength", "stats": ["+10 Strength"]}}}]},
    )
    return foundry_root


class SyncExtendedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "poe2_trilingual.db"
        self.versions_path = self.root / "versions.json"
        self.icon_index_path = self.root / "icon-index.json"
        self.archive_dir = self.root / "archive" / "poe2"
        self.gems_icon_dir = self.root / "icons" / "poe2" / "gems"

        _write_json(self.versions_path, {"poe2": {"version": "1.0.1"}})
        _write_json(self.icon_index_path, [])

        self._orig_paths = {
            "DB_PATH": sync_extended.DB_PATH,
            "VERSIONS_PATH": sync_extended.VERSIONS_PATH,
            "ICON_INDEX_PATH": sync_extended.ICON_INDEX_PATH,
            "ARCHIVE_DIR": sync_extended.ARCHIVE_DIR,
            "GEMS_ICON_DIR": sync_extended.GEMS_ICON_DIR,
        }
        sync_extended.DB_PATH = self.db_path
        sync_extended.VERSIONS_PATH = self.versions_path
        sync_extended.ICON_INDEX_PATH = self.icon_index_path
        sync_extended.ARCHIVE_DIR = self.archive_dir
        sync_extended.GEMS_ICON_DIR = self.gems_icon_dir

    def tearDown(self) -> None:
        for attr, val in self._orig_paths.items():
            setattr(sync_extended, attr, val)
        self._tmp.cleanup()

    def _table_names(self) -> set[str]:
        con = sqlite3.connect(str(self.db_path))
        try:
            return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        finally:
            con.close()

    def _support_slugs(self) -> set[str]:
        con = sqlite3.connect(str(self.db_path))
        try:
            return {
                r[0]
                for r in con.execute("SELECT slug FROM entities WHERE entity_type='support'").fetchall()
            }
        finally:
            con.close()

    def test_empty_foundry_dir_fails_without_writing(self) -> None:
        _create_base_db(self.db_path, with_extended=True)
        before_bytes = self.db_path.read_bytes()
        foundry = self.root / "empty_foundry"
        (foundry / "output").mkdir(parents=True)

        with self.assertRaises(FileNotFoundError):
            sync_extended.sync_from_foundry(foundry)

        self.assertEqual(self.db_path.read_bytes(), before_bytes)
        self.assertEqual(self._support_slugs(), {"Keep_Support", "Removed_Support"})
        self.assertFalse(self.archive_dir.exists())

    def test_missing_db_file_fails_without_creating_db(self) -> None:
        foundry = _create_full_foundry(self.root / "foundry")
        self.assertFalse(self.db_path.exists())

        with self.assertRaises(FileNotFoundError):
            sync_extended.sync_from_foundry(foundry)

        self.assertFalse(self.db_path.exists())
        self.assertFalse(self.archive_dir.exists())

    def test_missing_base_tables_fails_without_writing(self) -> None:
        foundry = _create_full_foundry(self.root / "foundry")

        cases = (
            ("empty_db", ""),
            ("missing_entities", "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"),
            ("missing_meta", "CREATE TABLE entities (entity_type TEXT, slug TEXT);"),
            (
                "entities_missing_columns",
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "CREATE TABLE entities (entity_type TEXT, slug TEXT);",
            ),
        )
        for label, ddl in cases:
            with self.subTest(case=label):
                if self.db_path.exists():
                    self.db_path.unlink()
                con = sqlite3.connect(str(self.db_path))
                try:
                    if ddl:
                        con.executescript(ddl)
                    con.commit()
                finally:
                    con.close()
                before_tables = self._table_names()

                with self.assertRaises(ValueError):
                    sync_extended.sync_from_foundry(foundry)

                self.assertEqual(self._table_names(), before_tables)
                self.assertFalse(self.archive_dir.exists())

    def test_missing_required_file_fails_without_writing(self) -> None:
        for missing_rel in ("en/skills/poe2_skills.jsonl", "bases/poe2_bases.jsonl", "passive_tree/poe2_passive_graph.json"):
            with self.subTest(missing=missing_rel):
                if self.db_path.exists():
                    self.db_path.unlink()
                _create_base_db(self.db_path, with_extended=True)
                before_bytes = self.db_path.read_bytes()

                foundry = _create_full_foundry(self.root / f"foundry_missing_{missing_rel.replace('/', '_')}")
                (foundry / "output" / missing_rel).unlink()

                with self.assertRaises(FileNotFoundError):
                    sync_extended.sync_from_foundry(foundry)

                self.assertEqual(self.db_path.read_bytes(), before_bytes)
                self.assertEqual(self._support_slugs(), {"Keep_Support", "Removed_Support"})
                self.assertFalse(self.archive_dir.exists())

    def test_all_empty_files_fails_without_writing(self) -> None:
        _create_base_db(self.db_path, with_extended=True)
        before_bytes = self.db_path.read_bytes()
        foundry = _create_full_foundry(self.root / "foundry_all_empty", empty_all=True)

        with self.assertRaises(ValueError):
            sync_extended.sync_from_foundry(foundry)

        self.assertEqual(self.db_path.read_bytes(), before_bytes)
        self.assertEqual(self._support_slugs(), {"Keep_Support", "Removed_Support"})
        self.assertFalse(self.archive_dir.exists())

    def test_partial_empty_datasets_preserve_existing_tables_and_supports(self) -> None:
        _create_base_db(self.db_path, with_extended=True)
        foundry = _create_full_foundry(self.root / "foundry_partial", empty_all=True)
        out = foundry / "output"

        # Only supply an active skill (no Support category, no level_effect), 1 base, and 1 boss.
        _write_jsonl(
            out / "en" / "skills" / "poe2_skills.jsonl",
            [{"slug": "Fireball", "name": "Fireball", "category": "Skill Gem"}],
        )
        _write_jsonl(
            out / "bases" / "poe2_bases.jsonl",
            [{"slug": "base_new", "name": "铁戒", "name_en": "Iron Ring", "category_slug": "ring"}],
        )
        _write_jsonl(
            out / "bosses" / "poe2_bosses.jsonl",
            [{"slug": "new_boss", "category": "终局", "name": "新王", "english_name": "New Boss", "drops": []}],
        )

        stats = sync_extended.sync_from_foundry(foundry)
        self.assertEqual(stats["removed_supports_archived"], 0)
        self.assertFalse(self.archive_dir.exists())

        con = sqlite3.connect(str(self.db_path))
        try:
            # Existing supports must NOT be wiped when skills_en has no support whitelist
            self.assertEqual(self._support_slugs(), {"Keep_Support", "Removed_Support"})
            # Non-empty datasets updated
            self.assertEqual(
                [r[0] for r in con.execute("SELECT slug FROM bases").fetchall()],
                ["base_new"],
            )
            self.assertEqual(
                [r[0] for r in con.execute("SELECT entry_key FROM endgame_entries WHERE kind='boss'").fetchall()],
                ["new_boss"],
            )
            # Empty datasets preserved existing rows
            self.assertEqual(con.execute("SELECT COUNT(*) FROM skill_levels").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM vaal_enchants").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM emotions").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM anoints").fetchone()[0], 1)
            self.assertEqual(
                [r[0] for r in con.execute("SELECT entry_key FROM endgame_entries WHERE kind='catalyst'").fetchall()],
                ["old_cat"],
            )
            self.assertEqual(con.execute("SELECT COUNT(*) FROM ascendancy_choices").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM class_tree_overrides").fetchone()[0], 1)
        finally:
            con.close()

    def test_icon_index_list_mapping_and_archive_filtering(self) -> None:
        _create_base_db(self.db_path)
        _write_json(
            self.icon_index_path,
            [
                {
                    "game": "poe1",
                    "category": "skill",
                    "id": "Lunar_Slash",
                    "entry": "https://poedb.tw/us/Lunar_Slash",
                    "names": {"zh_TW": "一代誤匹配", "en": "Lunar Slash"},
                },
                {
                    "game": "poe2",
                    "category": "skill",
                    "status": "archived",
                    "id": "Archived_Skill",
                    "entry": "https://poe2db.tw/us/Archived_Skill",
                    "names": {"zh_TW": "已歸檔譯名", "en": "Archived Skill"},
                },
                {
                    "game": "poe2",
                    "category": "skill",
                    "id": "Lunar_Slash",
                    "entry": "https://poe2db.tw/us/Lunar_Slash",
                    "names": {"zh_TW": "裂月重斬", "zh_CN": "裂月斩", "en": "Lunar Slash"},
                },
            ],
        )
        foundry = _create_full_foundry(self.root / "foundry_icon")

        con = sqlite3.connect(str(self.db_path))
        try:
            maps = sync_extended.load_official_tw_maps(con, foundry / "output")
        finally:
            con.close()

        self.assertEqual(maps["en_to_tw_name"].get("lunar slash"), "裂月重斬")
        self.assertEqual(maps["slug_to_tw_name"].get("lunar_slash"), "裂月重斬")
        self.assertNotIn("archived skill", maps["en_to_tw_name"])
        self.assertNotIn("archived_skill", maps["slug_to_tw_name"])

        sync_extended.sync_from_foundry(foundry)
        con = sqlite3.connect(str(self.db_path))
        try:
            row = con.execute(
                "SELECT name_tw FROM entities WHERE entity_type='skill' AND slug='Lunar_Slash'"
            ).fetchone()
            self.assertEqual(row, ("裂月重斬",))
        finally:
            con.close()

    def test_fts_stays_in_sync_after_support_prune_and_granted_skill_insert(self) -> None:
        _create_base_db(self.db_path)
        _write_json(
            self.icon_index_path,
            [
                {
                    "game": "poe2",
                    "category": "skill",
                    "id": "Lunar_Slash",
                    "entry": "https://poe2db.tw/us/Lunar_Slash",
                    "names": {"zh_TW": "裂月斬", "zh_CN": "裂月斩", "en": "Lunar Slash"},
                }
            ],
        )
        foundry = _create_full_foundry(self.root / "foundry_fts")

        # Disable post-hook sync_granted_skill_links to verify sync_extended's own FTS rebuild
        with mock.patch.object(sync_base, "sync_granted_skill_links", return_value={"hosts_updated": 0}):
            stats = sync_extended.sync_from_foundry(foundry)

        self.assertEqual(stats["removed_supports_archived"], 1)
        self.assertEqual(stats["added_granted_skills"], ["裂月斬 (Lunar Slash)"])
        self.assertTrue((self.archive_dir / "1.0.1" / "removed_supports.json").is_file())

        con = sqlite3.connect(str(self.db_path))
        try:
            ent_keys = set(con.execute("SELECT entity_type, slug FROM entities").fetchall())
            fts_keys = set(con.execute("SELECT entity_type, slug FROM entities_fts").fetchall())
            self.assertEqual(fts_keys, ent_keys)
            self.assertNotIn(("support", "Removed_Support"), fts_keys)
            self.assertIn(("skill", "Lunar_Slash"), fts_keys)

            removed_hits = con.execute(
                "SELECT slug FROM entities_fts WHERE entities_fts MATCH '\"Removed\"'"
            ).fetchall()
            self.assertEqual(removed_hits, [])

            added_en_hits = con.execute(
                "SELECT slug FROM entities_fts WHERE entity_type='skill' AND entities_fts MATCH '\"Lunar\"'"
            ).fetchall()
            self.assertEqual(added_en_hits, [("Lunar_Slash",)])

            added_desc_hits = con.execute(
                "SELECT slug FROM entities_fts WHERE entities_fts MATCH '\"crescent\"'"
            ).fetchall()
            self.assertEqual(added_desc_hits, [("Lunar_Slash",)])

            added_tw_hits = con.execute(
                "SELECT slug FROM entities_fts WHERE entity_type='skill' AND entities_fts MATCH '\"裂月斬\"'"
            ).fetchall()
            self.assertEqual(added_tw_hits, [("Lunar_Slash",)])
        finally:
            con.close()

    def test_dry_run_makes_no_db_or_fs_writes(self) -> None:
        _create_base_db(self.db_path, with_extended=False)
        before_bytes = self.db_path.read_bytes()
        before_tables = self._table_names()
        foundry = _create_full_foundry(self.root / "foundry_dry")

        stats = sync_extended.sync_from_foundry(foundry, dry_run=True)

        self.assertEqual(stats["removed_supports_archived"], 1)
        self.assertEqual(len(stats["added_granted_skills"]), 1)
        self.assertEqual(self._table_names(), before_tables)
        self.assertEqual(self.db_path.read_bytes(), before_bytes)
        self.assertFalse(self.archive_dir.exists())
        self.assertFalse(self.gems_icon_dir.exists())


if __name__ == "__main__":
    unittest.main()
