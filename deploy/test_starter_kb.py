#!/usr/bin/env python3
"""
Unit tests for PoE2 trilingual starter KB initialization (`sync_base.py --starter`).
Designed to run standalone in isolated mode:
    python -I -B -X utf8 deploy/test_starter_kb.py
"""
from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
KB_DIR = FRAMEWORK_ROOT / "poe-knowledge" / "kb"
if str(KB_DIR) not in sys.path:
    sys.path.insert(0, str(KB_DIR))

import sync_base  # noqa: E402


def _build_mock_pages() -> dict[tuple[str, str], str]:
    """Build realistic PoE2DB HTML fixtures for all 7 PAGES x 3 languages."""
    pages: dict[tuple[str, str], str] = {}

    # 1. Unique_item (includes regular unique, jewel unique, granted-skill unique, and DNT entry)
    unique_specs = {
        "tw": (
            ("Headhunter", "獵首", "皮革腰帶", "腰帶", "需求 等級 54", "+30 最大生命", "擊殺稀有怪物時獲得其詞綴 60 秒"),
            ("Against_the_Darkness", "力抗黑暗", "時失鑽石", "珠寶", "", "", "範圍內的核心天賦額外賦予 +4% 冰冷抗性"),
            ("Flame_Caller", "烈焰喚者", "法杖", "法杖", "需求 等級 20", "賦予技能: 等級 10 生命殘片", "+15% 法術傷害"),
            ("DNT_Test_Unique", "[DNT] 測試裝備", "腰帶", "腰帶", "", "", "不應收錄"),
        ),
        "cn": (
            ("Headhunter", "猎首", "皮革腰带", "腰带", "需求 等级 54", "+30 最大生命", "击杀稀有怪物时获得其词缀 60 秒"),
            ("Against_the_Darkness", "力抗黑暗", "时失钻石", "珠宝", "", "", "范围内的核心天赋额外赋予 +4% 冰冷抗性"),
            ("Flame_Caller", "烈焰唤者", "法杖", "法杖", "需求 等级 20", "赋予技能: 等级 10 生命残片", "+15% 法术伤害"),
            ("DNT_Test_Unique", "[DNT] 测试装备", "腰带", "腰带", "", "", "不应收录"),
        ),
        "us": (
            ("Headhunter", "Headhunter", "Leather Belt", "Belt", "Requires Level 54", "+30 to maximum Life", "When you Kill a Rare monster, you gain its Modifiers for 60 seconds"),
            ("Against_the_Darkness", "Against the Darkness", "Time-Lost Diamond", "Jewel", "", "", "Notable Passive Skills in Radius also grant +4% to Cold Resistance"),
            ("Flame_Caller", "Flame Caller", "Wand", "Wand", "Requires Level 20", "Grants Skill: Level 10 Life Remnants", "15% increased Spell Damage"),
            ("DNT_Test_Unique", "[DNT] Test Unique", "Belt", "Belt", "", "", "Should be excluded"),
        ),
    }
    for lang, entries in unique_specs.items():
        cards = []
        for slug, name, base, sub_type, req, imp, exp in entries:
            req_html = f'<div class="requirements">{req}</div>' if req else ""
            imp_html = f'<div class="implicitMod">{imp}</div>' if imp else ""
            exp_html = f'<div class="explicitMod">{exp}</div>' if exp else ""
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/u/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="UniqueItem" href="/{lang}/{slug}">'
                f'<span class="uniqueName">{name}</span>'
                f'<span class="uniqueTypeLine">{base}</span></a></div>'
                f'<div>{sub_type}</div>'
                f'{req_html}{imp_html}{exp_html}'
                f'</div></div>'
            )
        pages[(lang, "Unique_item")] = "\n".join(cards)

    # 2. Skill_Gems (includes active skill Fireball, spirit gem Herald_of_Ice for promotion, and DNT gem)
    skill_specs = {
        "tw": (
            ("Fireball", "gem_int", "火球術", "法術, 投射物, 火焰", "發射一顆爆炸火球造成火焰傷害。"),
            ("Herald_of_Ice", "gem_dex", "冰霜之捷", "增益, 冰冷, 範圍", "粉碎冰凍敵人時引發冰霜爆炸。"),
            ("unused_skill", "gem_str", "[UNUSED] 廢棄技能", "攻擊", "不應收錄。"),
        ),
        "cn": (
            ("Fireball", "gem_int", "火球术", "法术, 投射物, 火焰", "发射一颗爆炸火球造成火焰伤害。"),
            ("Herald_of_Ice", "gem_dex", "寒冰之捷", "增益, 冰冷, 范围", "粉碎冰冻敌人时引发寒冰爆炸。"),
            ("unused_skill", "gem_str", "[UNUSED] 废弃技能", "攻击", "不应收录。"),
        ),
        "us": (
            ("Fireball", "gem_int", "Fireball", "Spell, Projectile, Fire", "Unleashes a ball of fire that explodes on impact."),
            ("Herald_of_Ice", "gem_dex", "Herald of Ice", "Buff, Cold, AoE", "Shattering frozen enemies causes an icy explosion."),
            ("unused_skill", "gem_str", "[UNUSED] Old Skill", "Attack", "Should be excluded."),
        ),
    }
    for lang, entries in skill_specs.items():
        cards = []
        for slug, gcls, name, tags, desc in entries:
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/g/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="{gcls}" href="/{lang}/{slug}">{name}</a></div>'
                f'<div class="default">{tags}</div>'
                f'<div>{desc}</div>'
                f'</div></div>'
            )
        pages[(lang, "Skill_Gems")] = (
            f'<div id="SkillGemsGemcutting">\n' + "\n".join(cards) + '\n</div><div id="SkillGems"></div>'
        )

    # 3. Spirit_Gems (Herald_of_Ice overlaps Skill_Gems; Wind_Dancer is Spirit_Gems-only)
    spirit_specs = {
        "tw": (
            ("Herald_of_Ice", "gem_dex", "冰霜之捷", "增益, 冰冷", "精魂保留：擊碎敵人造成冰冷範圍傷害。"),
            ("Wind_Dancer", "gem_dex", "風舞者", "增益, 持續", "累積疾風層數並提高閃避值。"),
        ),
        "cn": (
            ("Herald_of_Ice", "gem_dex", "寒冰之捷", "增益, 冰冷", "精魂保留：击碎敌人造成冰冷范围伤害。"),
            ("Wind_Dancer", "gem_dex", "风舞者", "增益, 持续", "累积疾风层数并提高闪避值。"),
        ),
        "us": (
            ("Herald_of_Ice", "gem_dex", "Herald of Ice", "Buff, Cold", "Spirit Reservation: Shattering enemies deals cold area damage."),
            ("Wind_Dancer", "gem_dex", "Wind Dancer", "Buff, Persistent", "Gains Gale Force stages granting more Evasion Rating."),
        ),
    }
    for lang, entries in spirit_specs.items():
        rows = []
        for slug, gcls, name, tags, desc in entries:
            rows.append(
                f'<tr><td><img src="https://cdn.poe2db.tw/g/{slug.lower()}.png"></td>'
                f'<td><a class="{gcls}" href="/{lang}/{slug}">{name}</a>'
                f'<div class="gem_tags">{tags}</div><div>{desc}</div></td></tr>'
            )
        pages[(lang, "Spirit_Gems")] = (
            '<div id="SpiritGemsGemcutting"><table><tbody>\n'
            + "\n".join(rows)
            + '\n</tbody></table></div><div id="SpiritGems"></div>'
        )

    # 4. Support_Gems
    support_specs = {
        "tw": (("Brutality_Support", "gem_str", "殘暴輔助", "輔助, 物理", "被輔助技能造成更多物理傷害，但無法造成元素傷害。"),),
        "cn": (("Brutality_Support", "gem_str", "残暴辅助", "辅助, 物理", "被辅助技能造成更多物理伤害，但无法造成元素伤害。"),),
        "us": (("Brutality_Support", "gem_str", "Brutality", "Support, Physical", "Supported Skills deal more Physical Damage but cannot deal Elemental Damage."),),
    }
    for lang, entries in support_specs.items():
        cards = []
        for slug, gcls, name, tags, desc in entries:
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/g/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="{gcls}" href="/{lang}/{slug}">{name}</a></div>'
                f'<div class="default">{tags}</div>'
                f'<div>{desc}</div>'
                f'</div></div>'
            )
        pages[(lang, "Support_Gems")] = "\n".join(cards)

    # 5. Keystone
    keystone_specs = {
        "tw": (("Chaos_Inoculation", "異能魔力", "最大生命變為 1，免疫混沌傷害"),),
        "cn": (("Chaos_Inoculation", "异能魔力", "最大生命变为 1，免疫混沌伤害"),),
        "us": (("Chaos_Inoculation", "Chaos Inoculation", "Maximum Life becomes 1, Immune to Chaos Damage"),),
    }
    for lang, entries in keystone_specs.items():
        cards = []
        for slug, name, mod in entries:
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/p/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="PassiveSkills" href="/{lang}/{slug}">{name}</a></div>'
                f'<div class="explicitMod">{mod}</div>'
                f'</div></div>'
            )
        pages[(lang, "Keystone")] = "\n".join(cards)

    # 6. Notable (includes Beef and an overlapping ascendancy slug Sanguimancy to test dedup)
    notable_specs = {
        "tw": (
            ("Beef", "強壯", "+25 力量"),
            ("Sanguimancy", "血之秘術", "賦予技能: 生命殘片"),
        ),
        "cn": (
            ("Beef", "强壮", "+25 力量"),
            ("Sanguimancy", "血之秘术", "赋予技能: 生命残片"),
        ),
        "us": (
            ("Beef", "Beef", "+25 to Strength"),
            ("Sanguimancy", "Sanguimancy", "Grants Skill: Life Remnants"),
        ),
    }
    for lang, entries in notable_specs.items():
        cards = []
        for slug, name, mod in entries:
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/p/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="PassiveSkills" href="/{lang}/{slug}">{name}</a></div>'
                f'<div class="explicitMod">{mod}</div>'
                f'</div></div>'
            )
        pages[(lang, "Notable")] = "\n".join(cards)

    # 7. Ascendancy_class
    asc_specs = {
        "tw": (("Sanguimancy", "血之秘術", "昇華: 血法師", "角色: 女巫", "賦予技能: 生命殘片"),),
        "cn": (("Sanguimancy", "血之秘术", "升华: 血法师", "角色: 女巫", "赋予技能: 生命残片"),),
        "us": (("Sanguimancy", "Sanguimancy", "Ascendancy: Blood Mage", "Class: Witch", "Grants Skill: Life Remnants"),),
    }
    for lang, entries in asc_specs.items():
        cards = []
        for slug, name, prop_asc, prop_cls, mod in entries:
            cards.append(
                f'<div class="d-flex border-top rounded">'
                f'<div class="flex-shrink-0"><img src="https://cdn.poe2db.tw/p/{slug.lower()}.png"></div>'
                f'<div class="flex-grow-1">'
                f'<div><a class="PassiveSkills" href="/{lang}/{slug}">{name}</a></div>'
                f'<div class="property">{prop_asc}</div>'
                f'<div class="property">{prop_cls}</div>'
                f'<div class="explicitMod">{mod}</div>'
                f'</div></div>'
            )
        pages[(lang, "Ascendancy_class")] = "\n".join(cards)

    return pages


MOCK_PAGES = _build_mock_pages()


def _seed_entity(
    conn: sqlite3.Connection,
    entity_type: str,
    slug: str,
    version: str,
    *,
    name_tw: str,
    name_cn: str,
    name_en: str,
    mods_tw: str,
    mods_cn: str,
    mods_en: str,
    detail_json: str = "",
    detail_fetched_at: str = "",
) -> None:
    conn.execute(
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
        ) VALUES (?, ?, '', ?, ?, ?, '', '', '', '', '', '', '', '', '', ?, ?, ?, ?, '', '', '', '', '', ?, ?, '2026-12-20T00:00:00+00:00')
        """,
        (
            entity_type,
            slug,
            name_tw,
            name_cn,
            name_en,
            mods_tw,
            mods_cn,
            mods_en,
            detail_json,
            version,
            detail_fetched_at,
        ),
    )


class TestStarterKB(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="test_starter_kb_")
        self.db_path = Path(self._tmpdir.name) / "poe2_trilingual.db"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _make_fetcher(
        self,
        overrides: dict[tuple[str, str], str | Exception] | None = None,
    ) -> tuple[mock.MagicMock, list[tuple[str, str, float | None, int | None]]]:
        calls: list[tuple[str, str, float | None, int | None]] = []

        def _fake_fetch(lang: str, page_slug: str, retries: int = 2, timeout: float = 25.0) -> str:
            calls.append((lang, page_slug, timeout, retries))
            key = (lang, page_slug)
            if overrides and key in overrides:
                val = overrides[key]
                if isinstance(val, Exception):
                    raise val
                return val
            if key not in MOCK_PAGES:
                raise AssertionError(f"Unexpected page requested: {key}")
            return MOCK_PAGES[key]

        return mock.MagicMock(side_effect=_fake_fetch), calls

    def test_other_writer_changed_version_during_download(self):
        def concurrent_update(**kwargs):
            with contextlib.closing(sqlite3.connect(self.db_path)) as db:
                sync_base.init_db(db)
                db.execute("INSERT INTO meta VALUES ('patch_version','future')")
                db.commit()
            return merge(**kwargs)

        merge = sync_base._merge_validated_starter_rows
        fetcher, _ = self._make_fetcher()
        with mock.patch.object(sync_base, "fetch_page", fetcher), \
                mock.patch.object(sync_base, "_merge_validated_starter_rows", concurrent_update):
            with self.assertRaisesRegex(sync_base.StarterSyncError, "版本已改变"):
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)
        with contextlib.closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='patch_version'").fetchone(), ("future",))
            self.assertEqual(db.execute("SELECT count(*) FROM entities").fetchone(), (0,))

    def test_empty_db_starter_init_and_scope(self) -> None:
        fetcher, calls = self._make_fetcher()
        with (
            mock.patch.object(sync_base, "fetch_page", fetcher),
            mock.patch.object(sync_base, "sync_unique_jewel_pools") as mock_jewels,
            mock.patch.object(sync_base, "sync_skill_details") as mock_details,
            mock.patch.object(sync_base, "sync_granted_skill_links") as mock_granted,
            mock.patch.object(sync_base, "load_local_mods_into_db") as mock_local_mods,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        self.assertEqual(result["mode"], "starter")
        self.assertEqual(result["status"], "merged")
        self.assertFalse(result["skipped"])
        self.assertEqual(set(result["synced_types"]), set(sync_base.PAGES.keys()))

        # Exactly 7 categories x 3 languages = 21 fetches, bounded timeout & retries
        self.assertEqual(len(calls), len(sync_base.PAGES) * len(sync_base.LANGS))
        fetched_pairs = {(lang, slug) for lang, slug, _, _ in calls}
        expected_pairs = {(lang, slug) for slug in sync_base.PAGES.values() for lang in sync_base.LANGS}
        self.assertEqual(fetched_pairs, expected_pairs)
        for _, _, timeout, retries in calls:
            self.assertEqual(timeout, sync_base.STARTER_PAGE_TIMEOUT)
            self.assertEqual(retries, sync_base.STARTER_PAGE_RETRIES)

        # Starter must NOT trigger jewel pools, details, granted-skill mutations, or local_mods rewrite
        mock_jewels.assert_not_called()
        mock_details.assert_not_called()
        mock_granted.assert_not_called()
        mock_local_mods.assert_not_called()

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            counts = dict(conn.execute("SELECT entity_type, COUNT(*) FROM entities GROUP BY entity_type").fetchall())
            for etype in sync_base.PAGES:
                self.assertGreater(counts.get(etype, 0), 0, f"Missing category {etype}")

            # DNT/UNUSED entries filtered
            dnt_rows = conn.execute(
                "SELECT slug FROM entities WHERE slug IN ('DNT_Test_Unique', 'unused_skill')"
            ).fetchall()
            self.assertEqual(dnt_rows, [])

            # Spirit promotion & deduplication work inside staging DB
            skill_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='skill'")}
            spirit_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='spirit'")}
            notable_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='notable'")}
            asc_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='ascendancy'")}
            self.assertEqual(skill_slugs, {"Fireball"})
            self.assertEqual(spirit_slugs, {"Herald_of_Ice", "Wind_Dancer"})
            self.assertEqual(notable_slugs, {"Beef"})
            self.assertEqual(asc_slugs, {"Sanguimancy"})

            # Version and trilingual fields verified
            versions = {r[0] for r in conn.execute("SELECT DISTINCT patch_version FROM entities")}
            self.assertEqual(versions, {"1.0.1"})

            hh = conn.execute("SELECT * FROM entities WHERE entity_type='unique' AND slug='Headhunter'").fetchone()
            self.assertEqual(hh["name_tw"], "獵首")
            self.assertEqual(hh["name_cn"], "猎首")
            self.assertEqual(hh["name_en"], "Headhunter")
            self.assertNotIn(sync_base._GRANTED_SKILL_MARKER, hh["mods_en"])
            self.assertNotIn(sync_base._JEWEL_POOL_MARKER, hh["mods_en"])

            # FTS5 searchable across tw/cn/en and passes integrity check
            conn.execute("INSERT INTO entities_fts(entities_fts) VALUES('integrity-check')")
            entity_cnt = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
            fts_cnt = conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0]
            self.assertEqual(fts_cnt, entity_cnt)
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"Headhunter\"'").fetchone()[0],
                1,
            )
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"異能魔力\"'").fetchone()[0],
                1,
            )
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"残暴辅助\"'").fetchone()[0],
                1,
            )

            # Meta clearly distinguishes starter from formal full sync
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            self.assertEqual(meta.get("patch_version"), "1.0.1")
            self.assertEqual(meta.get("sync_mode"), "starter")
            self.assertTrue(meta.get("starter_synced_at"))
            self.assertNotIn("synced_at", meta)
            self.assertNotIn("jewel_pools_synced_at", meta)
            meta_counts = json.loads(meta["counts_json"])
            for etype in sync_base.PAGES:
                self.assertEqual(meta_counts.get(etype), counts.get(etype))
        finally:
            conn.close()

    def test_repeat_run_skips_network_and_preserves_data(self) -> None:
        fetcher, _ = self._make_fetcher()
        with mock.patch.object(sync_base, "fetch_page", fetcher), contextlib.redirect_stdout(io.StringIO()):
            sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        # Add rich detail_json, local_mods, custom extension table, and custom meta
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                "UPDATE entities SET detail_json = ?, detail_fetched_at = ? WHERE entity_type='unique' AND slug='Headhunter'",
                ('{"custom":"keep"}', "2026-12-25T12:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO local_mods (slot_slug, slot_name_cn, mod_text_cn, patch_version) VALUES ('ring', '戒指', '+50 最大生命', '1.0.1')"
            )
            conn.execute("CREATE TABLE user_ext_notes (id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT INTO user_ext_notes (note) VALUES ('preserve_me')")
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('custom_flag', 'yes')")
            conn.commit()
        finally:
            conn.close()

        no_network = mock.MagicMock(side_effect=AssertionError("Network must be skipped on repeat run"))
        with mock.patch.object(sync_base, "fetch_page", no_network), contextlib.redirect_stdout(io.StringIO()):
            res2 = sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        self.assertTrue(res2["skipped"])
        self.assertEqual(res2["status"], "already_complete")
        no_network.assert_not_called()

        conn = sqlite3.connect(str(self.db_path))
        try:
            detail_row = conn.execute(
                "SELECT detail_json, detail_fetched_at FROM entities WHERE entity_type='unique' AND slug='Headhunter'"
            ).fetchone()
            self.assertEqual(detail_row, ('{"custom":"keep"}', "2026-12-25T12:00:00+00:00"))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM local_mods").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT note FROM user_ext_notes").fetchone()[0], "preserve_me")
            self.assertEqual(
                conn.execute("SELECT value FROM meta WHERE key='custom_flag'").fetchone()[0],
                "yes",
            )
        finally:
            conn.close()

    def test_partial_db_fills_only_missing_and_preserves_details_and_extensions(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            sync_base.init_db(conn)
            _seed_entity(
                conn,
                "unique",
                "Existing_Custom_Unique",
                "1.0.1",
                name_tw="既有暗金",
                name_cn="既有暗金",
                name_en="Existing Custom Unique",
                mods_tw="保留的詞條\n=== [傳奇珠寶獨立詞池 / Unique Jewel Pools] ===",
                mods_cn="保留的词条",
                mods_en="Preserved unique sentinel mod",
                detail_json='{"jewel_pools":{"en":[{"pool_name":"Keep"}]}}',
                detail_fetched_at="2026-12-24T08:00:00+00:00",
            )
            _seed_entity(
                conn,
                "skill",
                "Existing_Custom_Skill",
                "1.0.1",
                name_tw="既有技能",
                name_cn="既有技能",
                name_en="Existing Custom Skill",
                mods_tw="保留的技能詳情",
                mods_cn="保留的技能详情",
                mods_en="Preserved skill sentinel mod",
                detail_json='{"en":{"explicit_mods":["Deals 100 Damage"]}}',
                detail_fetched_at="2026-12-24T08:05:00+00:00",
            )
            conn.execute(
                "INSERT INTO local_mods (slot_slug, slot_name_cn, mod_text_cn, patch_version) VALUES ('amulet', '护身符', '+30 精魂', '1.0.1')"
            )
            conn.execute("CREATE TABLE custom_extension_table (k TEXT PRIMARY KEY, v TEXT)")
            conn.execute("INSERT INTO custom_extension_table (k, v) VALUES ('ext_key', 'ext_value')")
            conn.executemany(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                [
                    ("patch_version", "1.0.1"),
                    ("synced_at", "2026-12-24T08:00:00+00:00"),
                    ("jewel_pools_synced_at", "2026-12-24T08:10:00+00:00"),
                    ("custom_meta", "keep_meta"),
                ],
            )
            sync_base.rebuild_fts(conn)
            conn.commit()
        finally:
            conn.close()

        fetcher, calls = self._make_fetcher()
        with mock.patch.object(sync_base, "fetch_page", fetcher), contextlib.redirect_stdout(io.StringIO()):
            result = sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        expected_missing = ["spirit", "support", "keystone", "notable", "ascendancy"]
        self.assertFalse(result["skipped"])
        self.assertEqual(result["synced_types"], expected_missing)

        # Must only fetch the 5 missing categories (15 pages), never Unique_item or Skill_Gems
        fetched_slugs = {slug for _, slug, _, _ in calls}
        self.assertEqual(len(calls), len(expected_missing) * 3)
        self.assertNotIn("Unique_item", fetched_slugs)
        self.assertNotIn("Skill_Gems", fetched_slugs)

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            # Existing unique & skill categories completely untouched (not overwritten or appended)
            u_rows = conn.execute("SELECT * FROM entities WHERE entity_type='unique'").fetchall()
            self.assertEqual(len(u_rows), 1)
            self.assertEqual(u_rows[0]["slug"], "Existing_Custom_Unique")
            self.assertEqual(u_rows[0]["detail_json"], '{"jewel_pools":{"en":[{"pool_name":"Keep"}]}}')
            self.assertEqual(u_rows[0]["detail_fetched_at"], "2026-12-24T08:00:00+00:00")
            self.assertIn("Preserved unique sentinel mod", u_rows[0]["mods_en"])

            s_rows = conn.execute("SELECT * FROM entities WHERE entity_type='skill'").fetchall()
            self.assertEqual(len(s_rows), 1)
            self.assertEqual(s_rows[0]["slug"], "Existing_Custom_Skill")
            self.assertEqual(s_rows[0]["detail_json"], '{"en":{"explicit_mods":["Deals 100 Damage"]}}')

            # Missing 5 categories now populated
            for etype in expected_missing:
                cnt = conn.execute("SELECT COUNT(*) FROM entities WHERE entity_type=?", (etype,)).fetchone()[0]
                self.assertGreater(cnt, 0, f"Expected {etype} to be populated")

            # Extension tables, local_mods, and formal meta preserved
            self.assertEqual(
                conn.execute("SELECT mod_text_cn FROM local_mods WHERE slot_slug='amulet'").fetchone()[0],
                "+30 精魂",
            )
            self.assertEqual(
                conn.execute("SELECT v FROM custom_extension_table WHERE k='ext_key'").fetchone()[0],
                "ext_value",
            )
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            self.assertEqual(meta["synced_at"], "2026-12-24T08:00:00+00:00")
            self.assertEqual(meta["jewel_pools_synced_at"], "2026-12-24T08:10:00+00:00")
            self.assertEqual(meta["custom_meta"], "keep_meta")
            self.assertTrue(meta.get("starter_synced_at"))

            # FTS covers BOTH preserved rows and newly added rows
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"Preserved unique\"'").fetchone()[0],
                1,
            )
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"Wind Dancer\"'").fetchone()[0],
                1,
            )
        finally:
            conn.close()

        # Repeat run now skips network completely
        no_net = mock.MagicMock(side_effect=AssertionError("Should skip network after partial fill"))
        with mock.patch.object(sync_base, "fetch_page", no_net), contextlib.redirect_stdout(io.StringIO()):
            res_repeat = sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)
        self.assertTrue(res_repeat["skipped"])
        no_net.assert_not_called()

    def test_partial_db_with_existing_spirit_and_ascendancy_avoids_cross_duplicates(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            sync_base.init_db(conn)
            _seed_entity(
                conn,
                "spirit",
                "Herald_of_Ice",
                "1.0.1",
                name_tw="既有冰霜之捷",
                name_cn="既有寒冰之捷",
                name_en="Herald of Ice",
                mods_tw="自訂保留精魂詞條",
                mods_cn="自订保留精魂词条",
                mods_en="Custom preserved spirit mod",
                detail_json='{"keep":"spirit"}',
            )
            _seed_entity(
                conn,
                "ascendancy",
                "Sanguimancy",
                "1.0.1",
                name_tw="既有血之秘術",
                name_cn="既有血之秘术",
                name_en="Sanguimancy",
                mods_tw="自訂保留昇華詞條",
                mods_cn="自订保留升华词条",
                mods_en="Custom preserved ascendancy mod",
                detail_json='{"keep":"asc"}',
            )
            conn.commit()
        finally:
            conn.close()

        fetcher, _ = self._make_fetcher()
        with mock.patch.object(sync_base, "fetch_page", fetcher), contextlib.redirect_stdout(io.StringIO()):
            sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        conn = sqlite3.connect(str(self.db_path))
        try:
            skill_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='skill'")}
            notable_slugs = {r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type='notable'")}
            self.assertEqual(skill_slugs, {"Fireball"})
            self.assertEqual(notable_slugs, {"Beef"})
            self.assertEqual(
                conn.execute("SELECT detail_json FROM entities WHERE entity_type='spirit' AND slug='Herald_of_Ice'").fetchone()[0],
                '{"keep":"spirit"}',
            )
            self.assertEqual(
                conn.execute("SELECT detail_json FROM entities WHERE entity_type='ascendancy' AND slug='Sanguimancy'").fetchone()[0],
                '{"keep":"asc"}',
            )
        finally:
            conn.close()

    def test_old_and_mixed_versions_prompt_manual_sync_without_network(self) -> None:
        scenarios = [
            ("all_old_entities", [("unique", "Headhunter", "1.0.0")], "1.0.0", None),
            ("mixed_entity_versions", [("unique", "Headhunter", "1.0.1"), ("keystone", "Chaos_Inoculation", "1.0.0")], None, None),
            ("stale_meta_version", [("unique", "Headhunter", "1.0.1")], "1.0.0", None),
            ("stale_local_mods_version", [], None, "0.4.0"),
        ]
        for label, entity_seeds, meta_ver, local_mod_ver in scenarios:
            with self.subTest(scenario=label):
                db_file = Path(self._tmpdir.name) / f"mixed_{label}.db"
                conn = sqlite3.connect(str(db_file))
                try:
                    sync_base.init_db(conn)
                    for etype, slug, ver in entity_seeds:
                        _seed_entity(
                            conn,
                            etype,
                            slug,
                            ver,
                            name_tw="測試",
                            name_cn="测试",
                            name_en="Test",
                            mods_tw="詞條",
                            mods_cn="词条",
                            mods_en="Mod",
                        )
                    if meta_ver is not None:
                        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('patch_version', ?)", (meta_ver,))
                    if local_mod_ver is not None:
                        conn.execute(
                            "INSERT INTO local_mods (slot_slug, mod_text_cn, patch_version) VALUES ('belt', '+10 生命', ?)",
                            (local_mod_ver,),
                        )
                    conn.commit()
                finally:
                    conn.close()

                no_net = mock.MagicMock(side_effect=AssertionError("Must not hit network on version mismatch"))
                with mock.patch.object(sync_base, "fetch_page", no_net):
                    with self.assertRaises(sync_base.StarterSyncError) as ctx:
                        sync_base.sync_starter(version_override="1.0.1", db_path=db_file)

                msg = str(ctx.exception)
                self.assertIn("人工", msg)
                self.assertIn("sync_base.py", msg)
                no_net.assert_not_called()

                # Verify DB contents remained untouched
                conn = sqlite3.connect(str(db_file))
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0], len(entity_seeds))
                finally:
                    conn.close()

    def test_network_failure_preserves_existing_data_and_leaves_empty_clean(self) -> None:
        # Subcase A: brand-new DB fails -> DB file is NOT created
        fetcher_a, _ = self._make_fetcher(overrides={("us", "Notable"): TimeoutError("read timed out")})
        with mock.patch.object(sync_base, "fetch_page", fetcher_a), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sync_base.StarterSyncError) as ctx:
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)
        self.assertIn("未修改", str(ctx.exception))
        self.assertFalse(self.db_path.exists())

        # Subcase B: existing partial DB fails -> zero existing data cleared or altered
        conn = sqlite3.connect(str(self.db_path))
        try:
            sync_base.init_db(conn)
            _seed_entity(
                conn,
                "unique",
                "Keep_On_Fail",
                "1.0.1",
                name_tw="失敗保留",
                name_cn="失败保留",
                name_en="Keep On Fail",
                mods_tw="不可清空",
                mods_cn="不可清空",
                mods_en="Must never be cleared",
                detail_json='{"important":true}',
            )
            conn.execute("INSERT INTO local_mods (slot_slug, mod_text_cn, patch_version) VALUES ('ring', '+20 抗性', '1.0.1')")
            conn.execute("CREATE TABLE ext_keep (v TEXT)")
            conn.execute("INSERT INTO ext_keep (v) VALUES ('alive')")
            sync_base.rebuild_fts(conn)
            conn.commit()
        finally:
            conn.close()

        fetcher_b, _ = self._make_fetcher(overrides={("cn", "Support_Gems"): RuntimeError("HTTP 503")})
        with mock.patch.object(sync_base, "fetch_page", fetcher_b), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sync_base.StarterSyncError):
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute("SELECT entity_type, slug, detail_json FROM entities").fetchall()
            self.assertEqual(rows, [("unique", "Keep_On_Fail", '{"important":true}')])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM local_mods").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT v FROM ext_keep").fetchone()[0], "alive")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0], 1)
        finally:
            conn.close()

    def test_validation_failure_empty_or_nonsubstantive_locale_aborts_before_merge(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            sync_base.init_db(conn)
            _seed_entity(
                conn,
                "unique",
                "Guard_Row",
                "1.0.1",
                name_tw="守衛",
                name_cn="守卫",
                name_en="Guard Row",
                mods_tw="保持不變",
                mods_cn="保持不变",
                mods_en="Remain intact",
            )
            sync_base.rebuild_fts(conn)
            conn.commit()
        finally:
            conn.close()

        # Subcase A: CN page returns Cloudflare / empty page while TW & US are valid
        fetcher_empty_cn, _ = self._make_fetcher(
            overrides={("cn", "Keystone"): "<html><body>Just a moment...</body></html>"}
        )
        with mock.patch.object(sync_base, "fetch_page", fetcher_empty_cn), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sync_base.StarterSyncError) as ctx:
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)
        self.assertIn("keystone", str(ctx.exception))
        self.assertIn("cn", str(ctx.exception))

        # Subcase B: TW page returns card with name only and no mods/base/tags
        stub_html = (
            '<div class="d-flex border-top rounded">'
            '<div class="flex-grow-1"><div><a class="PassiveSkills" href="/tw/Chaos_Inoculation">異能魔力</a></div></div>'
            '</div>'
        )
        fetcher_stub_tw, _ = self._make_fetcher(overrides={("tw", "Keystone"): stub_html})
        with mock.patch.object(sync_base, "fetch_page", fetcher_stub_tw), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sync_base.StarterSyncError) as ctx2:
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)
        self.assertIn("keystone", str(ctx2.exception))

        # Target DB still has only the original Guard_Row
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute("SELECT entity_type, slug FROM entities").fetchall()
            self.assertEqual(rows, [("unique", "Guard_Row")])
        finally:
            conn.close()

    def test_merge_transaction_rollback_preserves_existing_db(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            sync_base.init_db(conn)
            _seed_entity(
                conn,
                "unique",
                "Rollback_Guard",
                "1.0.1",
                name_tw="回滾守衛",
                name_cn="回滚守卫",
                name_en="Rollback Guard",
                mods_tw="事務失敗應回滾",
                mods_cn="事务失败应回滚",
                mods_en="Must survive merge rollback",
                detail_json='{"tx":"keep"}',
            )
            conn.execute("CREATE TABLE ext_tx_table (id INTEGER PRIMARY KEY, val TEXT)")
            conn.execute("INSERT INTO ext_tx_table (val) VALUES ('untouched')")
            sync_base.rebuild_fts(conn)
            conn.commit()
        finally:
            conn.close()

        orig_rebuild_fts = sync_base.rebuild_fts
        call_counter = {"n": 0}

        def _flaky_rebuild_fts(c: sqlite3.Connection) -> None:
            call_counter["n"] += 1
            if call_counter["n"] == 1:
                orig_rebuild_fts(c)
                return
            raise sqlite3.OperationalError("simulated merge failure during FTS rebuild")

        fetcher, _ = self._make_fetcher()
        with (
            mock.patch.object(sync_base, "fetch_page", fetcher),
            mock.patch.object(sync_base, "rebuild_fts", side_effect=_flaky_rebuild_fts),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(sync_base.StarterSyncError) as ctx:
                sync_base.sync_starter(version_override="1.0.1", db_path=self.db_path)

        self.assertIn("回滚", str(ctx.exception))
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute("SELECT entity_type, slug, detail_json FROM entities").fetchall()
            self.assertEqual(rows, [("unique", "Rollback_Guard", '{"tx":"keep"}')])
            self.assertEqual(conn.execute("SELECT val FROM ext_tx_table").fetchone()[0], "untouched")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0], 1)
        finally:
            conn.close()

    def test_fetch_page_propagates_starter_timeout_to_urlopen(self) -> None:
        seen_timeouts: list[float] = []

        def _fake_urlopen(req, timeout=None):  # noqa: ANN001, ANN202
            seen_timeouts.append(timeout)
            raise TimeoutError("simulated socket timeout")

        with (
            mock.patch.object(sync_base.urllib.request, "urlopen", side_effect=_fake_urlopen),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(sync_base.StarterSyncError):
                sync_base.sync_starter(
                    version_override="1.0.1",
                    db_path=self.db_path,
                    page_timeout=7.5,
                    page_retries=0,
                )

        self.assertGreater(len(seen_timeouts), 0)
        self.assertTrue(all(t == 7.5 for t in seen_timeouts))
        self.assertFalse(self.db_path.exists())

    def test_cli_starter_success_error_and_flag_conflict(self) -> None:
        fetcher, _ = self._make_fetcher()
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with (
            mock.patch.object(sync_base, "DB_PATH", self.db_path),
            mock.patch.object(sync_base, "fetch_page", fetcher),
            mock.patch.object(sys, "argv", ["sync_base.py", "--starter", "--version", "1.0.1"]),
            contextlib.redirect_stdout(stdout_buf),
            contextlib.redirect_stderr(stderr_buf),
        ):
            sync_base.main()
        self.assertEqual(stderr_buf.getvalue(), "")
        self.assertTrue(self.db_path.exists())

        # Failure path: version mismatch -> non-zero exit + friendly stderr reason
        stderr_err = io.StringIO()
        with (
            mock.patch.object(sync_base, "DB_PATH", self.db_path),
            mock.patch.object(sys, "argv", ["sync_base.py", "--starter", "--version", "1.0.2"]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(stderr_err),
        ):
            with self.assertRaises(SystemExit) as cm:
                sync_base.main()
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("初始化失败", stderr_err.getvalue())
        self.assertIn("人工", stderr_err.getvalue())

        # Conflicting CLI flags -> non-zero exit + friendly stderr reason
        stderr_conflict = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["sync_base.py", "--starter", "--jewel-pools"]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(stderr_conflict),
        ):
            with self.assertRaises(SystemExit) as cm2:
                sync_base.main()
        self.assertEqual(cm2.exception.code, 2)
        self.assertIn("参数冲突", stderr_conflict.getvalue())


if __name__ == "__main__":
    unittest.main()
