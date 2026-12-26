#!/usr/bin/env python3
"""
PoE2 三语知识库扩展同步器（1.0.1+ 补全与清洗）

职责：
1. 清理本地 entities 中 1.0.1 已下架/不可获取的辅助宝石，并归档至
   poe-knowledge/archive/poe2/<ver>/removed_supports.json（不丢历史审计线索）。
2. 补全遗漏的装备授予技能（如裂月、悔恨、未生巫妖 5 技）及其本地图标。
3. 为全量技能/精魂/辅助补充 1-40 级数值成长表（skill_levels）与推荐辅助/反向关联。
4. 扩展并导入 1.0.1 三语离线数据集：
   - vaal_enchants（瓦尔宝珠腐化附魔池）
   - emotions / anoints（液化情感与涂油配方）
   - bases（全量装备底材与可排序数值列）
   - endgame_entries（Boss / 怪物词缀 / 怪物成长 / 灵体 / 异界天赋 / 催化剂 / 剧情永久奖励 / 引路石 / 游戏常数）
   - ascendancy_choices（升华分支与武器大师三战团可选效果）
   - class_tree_overrides（12 职业专属出门天赋覆盖 overridePairs）
5. 优先对齐本地官方繁中真源（entities、icon-index.json、raw_tree_tw_1.0.json），
   再以规则词表兜底，保证繁/简/英三语完整收录并同步 FTS5 索引。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sqlite3
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KB_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = KB_DIR.parent
DB_PATH = KB_DIR / "poe2_trilingual.db"
VERSIONS_PATH = KNOWLEDGE_DIR / "versions.json"
ICON_INDEX_PATH = KNOWLEDGE_DIR / "icon-index.json"
ARCHIVE_DIR = KNOWLEDGE_DIR / "archive" / "poe2"
GEMS_ICON_DIR = KNOWLEDGE_DIR / "icons" / "poe2" / "gems"

# 高频 PoE2 简 -> 繁 官方术语映射（用于无直接繁中对照项时的兜底；仅保留繁简不同项）
_CN_TO_TW_PHRASES = (
    ("能量护盾", "能量護盾"),
    ("生命上限", "最大生命"),
    ("魔力上限", "最大魔力"),
    ("暴击几率", "暴擊機率"),
    ("暴击率", "暴擊率"),
    ("暴击伤害", "暴擊傷害"),
    ("法术伤害", "法術傷害"),
    ("攻击伤害", "攻擊傷害"),
    ("元素伤害", "元素傷害"),
    ("物理伤害", "物理傷害"),
    ("火焰伤害", "火焰傷害"),
    ("冰霜伤害", "冰霜傷害"),
    ("闪电伤害", "閃電傷害"),
    ("混沌伤害", "混沌傷害"),
    ("异常状态", "異常狀態"),
    ("召唤生物", "召喚物"),
    ("效果区域", "範圍效果"),
    ("引路石", "換界石"),
    ("裂隙", "裂痕"),
    ("咒符", "護符"),
    ("稀释的液化", "稀釋的液化"),
    ("浓缩的液化", "濃縮的液化"),
    ("强效的液化", "強效的液化"),
    ("瓦尔宝珠", "瓦爾寶珠"),
    ("技能等级", "技能等級"),
    ("攻击速度", "攻擊速度"),
    ("施法速度", "施法速度"),
    ("移动速度", "移動速度"),
    ("冷却回复速度", "冷卻回復速度"),
    ("持续时间", "持續時間"),
    ("单手武器", "單手武器"),
    ("双手武器", "雙手武器"),
    ("头盔", "頭盔"),
    ("护甲", "護甲"),
    ("饰品", "飾品"),
    ("项链", "項鍊"),
    ("腰带", "腰帶"),
    ("珠宝", "珠寶"),
    ("药剂", "藥劑"),
    ("长杖", "長杖"),
    ("节杖", "細杖"),
    ("权杖", "權杖"),
    ("战弩", "十字弓"),
    ("战矛", "長鋒"),
    ("连枷", "連枷"),
    ("轻盾", "輕盾"),
    ("圆盾", "圓盾"),
    ("纹章盾", "紋章盾"),
    ("催化剂", "催化劑"),
    ("遗物", "聖物"),
    ("石板", "碑牌"),
    ("基石天赋", "核心天賦"),
    ("显著天赋", "顯著天賦"),
    ("升华天赋", "昇華天賦"),
    ("永久奖励", "永久獎勵"),
    ("核心游戏常数", "核心遊戲常數"),
    ("前缀", "前綴"),
    ("后缀", "後綴"),
    ("装备自带", "裝備賦予"),
    ("技能宝石", "技能寶石"),
    ("辅助宝石", "輔助寶石"),
    ("精神/增益宝石", "精魂寶石"),
    ("武器大师", "武器大師"),
    ("仪式行者", "儀式行者"),
    ("绝望", "絕望"),
    ("憎恶", "憎惡"),
    ("获得", "獲得"),
    ("发射", "發射"),
    ("弹药", "彈藥"),
    ("随后", "隨後"),
    ("终局", "終局"),
    ("恶劣", "惡劣"),
    ("绝缘", "絕緣"),
    ("净化", "淨化"),
    ("敏锐", "敏銳"),
    ("乌旗", "烏旗"),
    ("雪峰", "雪峰"),
    ("恶名", "惡名"),
    ("信念", "信念"),
    ("邪恶", "邪惡"),
    ("恶念", "惡念"),
    ("涤荡", "滌盪"),
    ("喷发", "噴發"),
    ("一个", "一個"),
    ("个", "個"),
)


REQUIRED_BASE_TABLES: dict[str, set[str]] = {
    "entities": {
        "entity_type", "slug", "sub_type",
        "name_tw", "name_cn", "name_en",
        "base_tw", "base_cn", "base_en",
        "tags_tw", "tags_cn", "tags_en",
        "req_tw", "req_cn", "req_en",
        "mods_tw", "mods_cn", "mods_en",
        "detail_json", "icon_local", "icon_url",
        "source_url_tw", "source_url_cn", "source_url_en",
        "patch_version", "detail_fetched_at", "updated_at",
    },
    "meta": {"key", "value"},
}

REQUIRED_FOUNDRY_FILES: tuple[str, ...] = (
    "skills/poe2_skills.jsonl",
    "en/skills/poe2_skills.jsonl",
    "bases/poe2_vaal_enchants.jsonl",
    "en/bases/poe2_vaal_enchants.jsonl",
    "liquid_emotions/poe2_emotions.jsonl",
    "en/liquid_emotions/poe2_emotions.jsonl",
    "liquid_emotions/poe2_anoints.jsonl",
    "en/liquid_emotions/poe2_anoints.jsonl",
    "bases/poe2_bases.jsonl",
    "en/bases/poe2_bases.jsonl",
    "bosses/poe2_bosses.jsonl",
    "en/bosses/poe2_bosses.jsonl",
    "monsters/poe2_monster_mods.jsonl",
    "en/monsters/poe2_monster_mods.jsonl",
    "monsters/poe2_monster_stats.jsonl",
    "monsters/poe2_spectres.jsonl",
    "en/monsters/poe2_spectres.jsonl",
    "atlas/poe2_atlas_tree.jsonl",
    "en/atlas/poe2_atlas_tree.jsonl",
    "crafting/poe2_catalysts.jsonl",
    "en/crafting/poe2_catalysts.jsonl",
    "quests/poe2_quest_rewards.jsonl",
    "en/quests/poe2_quest_rewards.jsonl",
    "waystones/poe2_waystones.jsonl",
    "en/waystones/poe2_waystones.jsonl",
    "constants/poe2_game_constants.jsonl",
    "en/constants/poe2_game_constants.jsonl",
    "ascendancies/poe2_ascendancies.jsonl",
    "en/ascendancies/poe2_ascendancies.jsonl",
    "passive_tree/poe2_passive_graph.json",
    "en/passive_tree/poe2_passive_graph.json",
)


def _extract_slug_from_href(href: str) -> str:
    if not href:
        return ""
    s = html.unescape(href).strip()
    s = re.sub(r"^https?://[^/]+", "", s)
    s = re.sub(r"^/(?:tw|cn|us)/", "", s)
    s = s.split("?")[0].split("#")[0].strip("/")
    return urllib.parse.unquote(s)


def _read_json_dict(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON 对象格式无效: {path}")
    return data


def _validate_foundry_inputs(foundry_out: Path) -> None:
    if not foundry_out.is_dir():
        raise FileNotFoundError(f"找不到 foundry output 目录: {foundry_out}")
    missing = [rel for rel in REQUIRED_FOUNDRY_FILES if not (foundry_out / rel).is_file()]
    if missing:
        raise FileNotFoundError(
            f"foundry output 缺少必需输入文件 ({len(missing)}): {', '.join(missing)}"
        )


def _validate_base_db(con: sqlite3.Connection) -> None:
    tables = {
        str(row[0])
        for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    missing_tables = sorted(t for t in REQUIRED_BASE_TABLES if t not in tables)
    if missing_tables:
        raise ValueError(f"底座数据库缺少必需表: {', '.join(missing_tables)}")
    for table, req_cols in REQUIRED_BASE_TABLES.items():
        cols = {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
        missing_cols = sorted(req_cols - cols)
        if missing_cols:
            raise ValueError(f"底座表 {table} 缺少必需列: {', '.join(missing_cols)}")


    if not con.execute("SELECT 1 FROM entities LIMIT 1").fetchone():
        raise ValueError("NEEDS_SYNC: 先同步三语底座，再导入扩展。")


def _rebuild_entities_fts(con: sqlite3.Connection) -> None:
    con.execute("DROP TABLE IF EXISTS entities_fts")
    con.execute(
        """
        CREATE VIRTUAL TABLE entities_fts USING fts5(
            entity_type UNINDEXED,
            slug UNINDEXED,
            name_tw, name_cn, name_en,
            base_tw, base_cn, base_en,
            tags_tw, tags_cn, tags_en,
            mods_tw, mods_cn, mods_en,
            tokenize='trigram'
        )
        """
    )
    con.execute(
        """
        INSERT INTO entities_fts (
            entity_type, slug,
            name_tw, name_cn, name_en,
            base_tw, base_cn, base_en,
            tags_tw, tags_cn, tags_en,
            mods_tw, mods_cn, mods_en
        )
        SELECT
            entity_type, slug,
            name_tw, name_cn, name_en,
            base_tw, base_cn, base_en,
            tags_tw, tags_cn, tags_en,
            mods_tw, mods_cn, mods_en
        FROM entities
        """
    )


def load_active_version() -> str:
    try:
        data = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
        return str((data.get("poe2") or {}).get("version") or "1.0.1")
    except Exception:
        return "1.0.1"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line_no, ln in enumerate(f, 1):
            ln = ln.strip()
            if ln:
                obj = json.loads(ln)
                if not isinstance(obj, dict):
                    raise ValueError(f"JSONL 第 {line_no} 行必须是对象: {path}")
                rows.append(obj)
    return rows


def build_s2t_converter(foundry_out: Path) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """基于 foundry 的 t2s_chars / t2s_phrases 构造无歧义简->繁兜底转换表。"""
    char_map: dict[str, str] = {}
    t2s_path = foundry_out / "passive_tree" / "t2s_chars.json"
    if t2s_path.exists():
        raw = json.loads(t2s_path.read_text(encoding="utf-8"))
        # 仅保留一对一且高频无歧义的反向映射，避开多对一歧义字（如 后/後、发/發/髮、干/乾/幹）
        ambiguous = {"后", "发", "干", "面", "里", "台", "钟", "系", "只", "复", "松", "历", "斗", "谷", "划", "伙", "游", "回", "准", "表", "才", "丑", "出", "刮", "卷", "制", "咸", "向", "困", "坛", "尝", "征", "御", "折", "据", "板", "梁", "淀", "曲", "余", "赞", "丰", "云", "艺", "仆", "克", "别", "冲", "净"}
        seen_s: dict[str, list[str]] = {}
        for t_ch, s_ch in raw.items():
            if len(t_ch) == 1 and len(s_ch) == 1 and t_ch != s_ch:
                seen_s.setdefault(s_ch, []).append(t_ch)
        for s_ch, t_list in seen_s.items():
            if len(t_list) == 1 and s_ch not in ambiguous:
                char_map[s_ch] = t_list[0]
    phrases = list(_CN_TO_TW_PHRASES)
    return char_map, phrases


def cn_to_tw_fallback(text: str, s2t_table: dict[int, str], phrases: list[tuple[str, str]]) -> str:
    if not text:
        return ""
    s = text
    for cn_p, tw_p in phrases:
        if cn_p in s:
            s = s.replace(cn_p, tw_p)
    return s.translate(s2t_table)


def load_official_tw_maps(con: sqlite3.Connection, foundry_out: Path) -> dict[str, Any]:
    """汇总所有官方繁中真源（entities、icon-index.json、raw_tree_tw_1.0.json）。"""
    cur = con.cursor()
    en_to_tw_name: dict[str, str] = {}
    slug_to_tw_name: dict[str, str] = {}
    slug_to_tw_mods: dict[str, str] = {}

    for slug, name_tw, name_en, mods_tw in cur.execute(
        "SELECT slug, name_tw, name_en, mods_tw FROM entities"
    ).fetchall():
        if name_tw:
            if slug:
                slug_to_tw_name[slug.lower()] = name_tw
            if name_en:
                en_to_tw_name[name_en.strip().lower()] = name_tw
        if mods_tw and slug:
            slug_to_tw_mods[slug.lower()] = mods_tw

    # icon-index.json 官方繁中名称表（支持现行列表结构与旧版字典结构）
    if ICON_INDEX_PATH.exists():
        try:
            idx = json.loads(ICON_INDEX_PATH.read_text(encoding="utf-8"))
            if isinstance(idx, list):
                for it in idx:
                    if not isinstance(it, dict):
                        continue
                    if it.get("game") != "poe2" or it.get("status") == "archived":
                        continue
                    names = it.get("names") if isinstance(it.get("names"), dict) else {}
                    tw = str(
                        names.get("zh_TW") or names.get("tw") or it.get("tw") or it.get("name_tw") or ""
                    ).strip()
                    en = str(
                        names.get("en") or it.get("en") or it.get("name_en") or ""
                    ).strip()
                    if not tw:
                        continue
                    if en:
                        en_to_tw_name.setdefault(en.lower(), tw)
                    entry_slug = _extract_slug_from_href(str(it.get("entry") or ""))
                    if entry_slug:
                        slug_to_tw_name.setdefault(entry_slug.lower(), tw)
                    item_id = str(it.get("id") or "").strip()
                    if item_id:
                        slug_to_tw_name.setdefault(item_id.lower(), tw)
            elif isinstance(idx, dict):
                items = idx.get("poe2", {})
                if isinstance(items, dict):
                    for _cat, entries in items.items():
                        if isinstance(entries, list):
                            for it in entries:
                                if not isinstance(it, dict):
                                    continue
                                names = it.get("names") if isinstance(it.get("names"), dict) else {}
                                tw = str(
                                    names.get("zh_TW") or names.get("tw") or it.get("tw") or it.get("name_tw") or ""
                                ).strip()
                                en = str(
                                    names.get("en") or it.get("en") or it.get("name_en") or ""
                                ).strip()
                                if tw and en:
                                    en_to_tw_name.setdefault(en.lower(), tw)
        except (OSError, json.JSONDecodeError):
            pass

    # raw_tree_tw_1.0.json 官方 1.0 繁中天赋树（按 node_id 索引）
    tree_tw_nodes: dict[str, dict[str, Any]] = {}
    tree_tw_path = foundry_out / "passive_tree" / "raw_tree_tw_1.0.json"
    if tree_tw_path.exists():
        raw_tw = json.loads(tree_tw_path.read_text(encoding="utf-8"))
        for nid, nd in (raw_tw.get("nodes") or {}).items():
            if isinstance(nd, dict):
                tree_tw_nodes[str(nid)] = {
                    "name": nd.get("name") or "",
                    "stats": nd.get("stats") or [],
                }
        # skillOverrides 中的繁中节点
        for nid, nd in (raw_tw.get("skillOverrides") or {}).items():
            if isinstance(nd, dict):
                tree_tw_nodes[f"override:{nid}"] = {
                    "name": nd.get("name") or "",
                    "stats": nd.get("stats") or [],
                }

    return {
        "en_to_tw_name": en_to_tw_name,
        "slug_to_tw_name": slug_to_tw_name,
        "slug_to_tw_mods": slug_to_tw_mods,
        "tree_tw_nodes": tree_tw_nodes,
    }


def ensure_extended_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS vaal_enchants (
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
        CREATE INDEX IF NOT EXISTS idx_vaal_cat ON vaal_enchants(category_slug);

        CREATE TABLE IF NOT EXISTS emotions (
            slug TEXT PRIMARY KEY,
            name_tw TEXT, name_cn TEXT, name_en TEXT,
            properties_tw TEXT, properties_cn TEXT, properties_en TEXT,
            effects_tw TEXT, effects_cn TEXT, effects_en TEXT,
            icon_url TEXT,
            url TEXT,
            patch_version TEXT
        );

        CREATE TABLE IF NOT EXISTS anoints (
            slug TEXT PRIMARY KEY,
            name_tw TEXT, name_cn TEXT, name_en TEXT,
            anoint_only INTEGER DEFAULT 0,
            emotion_slugs_json TEXT,
            recipe_tw TEXT, recipe_cn TEXT, recipe_en TEXT,
            stats_tw TEXT, stats_cn TEXT, stats_en TEXT,
            url TEXT,
            patch_version TEXT
        );

        CREATE TABLE IF NOT EXISTS bases (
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
        CREATE INDEX IF NOT EXISTS idx_bases_cat ON bases(category_slug);

        CREATE TABLE IF NOT EXISTS skill_levels (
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
        CREATE INDEX IF NOT EXISTS idx_skill_levels_lvl ON skill_levels(gem_level);

        CREATE TABLE IF NOT EXISTS endgame_entries (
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
        CREATE INDEX IF NOT EXISTS idx_endgame_kind ON endgame_entries(kind);

        CREATE TABLE IF NOT EXISTS ascendancy_choices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asc_slug TEXT NOT NULL,
            asc_tw TEXT, asc_cn TEXT, asc_en TEXT,
            node_id TEXT,
            node_tw TEXT, node_cn TEXT, node_en TEXT,
            choices_tw_json TEXT, choices_cn_json TEXT, choices_en_json TEXT,
            stats_tw TEXT, stats_cn TEXT, stats_en TEXT,
            patch_version TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_asc_choices_slug ON ascendancy_choices(asc_slug);

        CREATE TABLE IF NOT EXISTS class_tree_overrides (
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
    )


def _num(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    m = re.search(r"-?\d+(?:\.\d+)?", str(val).replace(",", ""))
    return float(m.group(0)) if m else 0.0


def _parse_base_metrics(base_en: dict[str, Any]) -> dict[str, float]:
    stats = base_en.get("stats") or {}
    props = " | ".join(base_en.get("properties") or [])
    phys_dps = 0.0
    crit = 0.0
    aps = 0.0
    armour = 0
    evasion = 0
    es = 0
    block = 0
    spirit = 0

    # Parse from stats dict first
    for k, v in stats.items():
        kl = str(k).lower()
        if "physical damage" in kl:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(v))]
            if len(nums) >= 2:
                avg = (nums[0] + nums[1]) / 2.0
                phys_dps = avg  # will multiply by aps below
        elif "attacks per second" in kl:
            aps = _num(v)
        elif "critical" in kl and "chance" in kl:
            crit = _num(v)
        elif kl == "armour":
            armour = int(_num(v))
        elif kl == "evasion rating" or kl == "evasion":
            evasion = int(_num(v))
        elif kl == "energy shield":
            es = int(_num(v))
        elif "block" in kl:
            block = int(_num(v))
        elif kl == "spirit":
            spirit = int(_num(v))

    # Fallback parse from properties list
    if aps == 0.0:
        m = re.search(r"Attacks per Second:\s*([\d.]+)", props, re.I)
        if m:
            aps = float(m.group(1))
    if phys_dps == 0.0:
        m = re.search(r"Physical Damage:\s*(\d+)\s*[-–—]\s*(\d+)", props, re.I)
        if m:
            phys_dps = (float(m.group(1)) + float(m.group(2))) / 2.0
    if phys_dps > 0 and aps > 0:
        phys_dps = round(phys_dps * aps, 2)
    else:
        phys_dps = round(phys_dps, 2)

    if crit == 0.0:
        m = re.search(r"Critical Hit Chance:\s*([\d.]+)%", props, re.I)
        if m:
            crit = float(m.group(1))
    if armour == 0:
        m = re.search(r"Armour:\s*(\d+)", props, re.I)
        if m:
            armour = int(m.group(1))
    if evasion == 0:
        m = re.search(r"Evasion Rating:\s*(\d+)", props, re.I)
        if m:
            evasion = int(m.group(1))
    if es == 0:
        m = re.search(r"Energy Shield:\s*(\d+)", props, re.I)
        if m:
            es = int(m.group(1))
    if block == 0:
        m = re.search(r"Block chance:\s*(\d+)%", props, re.I)
        if m:
            block = int(m.group(1))
    if spirit == 0:
        m = re.search(r"Spirit:\s*(\d+)", props, re.I)
        if m:
            spirit = int(m.group(1))

    return {
        "phys_dps": phys_dps,
        "crit_chance": crit,
        "aps": aps,
        "armour": armour,
        "evasion": evasion,
        "energy_shield": es,
        "block_chance": block,
        "spirit": spirit,
    }


def _parse_level_row(headers: list[str], row: list[Any]) -> dict[str, Any]:
    gem_level = 0
    req_level = 0
    mana_cost = 0.0
    damage_pct = 0.0
    spell_min = 0.0
    spell_max = 0.0
    row_dict: dict[str, Any] = {}

    for h, val in zip(headers, row):
        hl = str(h).strip().lower()
        sv = str(val).strip()
        row_dict[str(h)] = sv
        if hl in ("level", "lvl", "gem level", "等级"):
            gem_level = int(_num(sv))
        elif "req" in hl and ("lvl" in hl or "level" in hl or "等级" in hl):
            req_level = int(_num(sv))
        elif "mana" in hl or "魔力" in hl:
            if mana_cost == 0.0:
                mana_cost = _num(sv)
        elif hl in ("base damage", "attack damage", "damage effectiveness", "攻击伤害", "基础伤害") or ("base damage" in hl):
            m = re.search(r"(\d+(?:\.\d+)?)%", sv)
            if m:
                damage_pct = max(damage_pct, float(m.group(1)))
        elif "damage" in hl or "伤害" in hl:
            # Spell flat damage like "31, 585" or "123 to 456" or "123–456"
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:,|to|–|—|-|至)\s*(\d+(?:\.\d+)?)", sv, re.I)
            if m:
                lo, hi = float(m.group(1)), float(m.group(2))
                if (lo + hi) / 2.0 > (spell_min + spell_max) / 2.0:
                    spell_min, spell_max = lo, hi
            else:
                m_pct = re.search(r"(\d+(?:\.\d+)?)%", sv)
                if m_pct and "effectiveness" in hl:
                    damage_pct = max(damage_pct, float(m_pct.group(1)))

    return {
        "gem_level": gem_level,
        "req_level": req_level,
        "mana_cost": mana_cost,
        "damage_pct": damage_pct,
        "spell_min": spell_min,
        "spell_max": spell_max,
        "spell_avg": round((spell_min + spell_max) / 2.0, 2),
        "row_dict": row_dict,
    }


def sync_from_foundry(foundry_dir: Path, dry_run: bool = False) -> dict[str, Any]:
    foundry_out = foundry_dir / "output"
    _validate_foundry_inputs(foundry_out)
    if not DB_PATH.is_file():
        raise FileNotFoundError(f"找不到底座数据库: {DB_PATH}")

    version = load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 预先解析全部外部输入，任何缺损/格式错误均在写库前失败退出
    char_map, phrases = build_s2t_converter(foundry_out)
    s2t_table = str.maketrans(char_map)

    skills_cn = read_jsonl(foundry_out / "skills" / "poe2_skills.jsonl")
    skills_en = read_jsonl(foundry_out / "en" / "skills" / "poe2_skills.jsonl")
    vaal_cn = read_jsonl(foundry_out / "bases" / "poe2_vaal_enchants.jsonl")
    vaal_en = read_jsonl(foundry_out / "en" / "bases" / "poe2_vaal_enchants.jsonl")
    emo_cn = read_jsonl(foundry_out / "liquid_emotions" / "poe2_emotions.jsonl")
    emo_en_list = read_jsonl(foundry_out / "en" / "liquid_emotions" / "poe2_emotions.jsonl")
    ano_cn = read_jsonl(foundry_out / "liquid_emotions" / "poe2_anoints.jsonl")
    ano_en_list = read_jsonl(foundry_out / "en" / "liquid_emotions" / "poe2_anoints.jsonl")
    bases_cn = read_jsonl(foundry_out / "bases" / "poe2_bases.jsonl")
    bases_en_list = read_jsonl(foundry_out / "en" / "bases" / "poe2_bases.jsonl")
    boss_cn = read_jsonl(foundry_out / "bosses" / "poe2_bosses.jsonl")
    boss_en_list = read_jsonl(foundry_out / "en" / "bosses" / "poe2_bosses.jsonl")
    mm_cn = read_jsonl(foundry_out / "monsters" / "poe2_monster_mods.jsonl")
    mm_en = read_jsonl(foundry_out / "en" / "monsters" / "poe2_monster_mods.jsonl")
    ms_cn = read_jsonl(foundry_out / "monsters" / "poe2_monster_stats.jsonl")
    sp_cn = read_jsonl(foundry_out / "monsters" / "poe2_spectres.jsonl")
    sp_en_list = read_jsonl(foundry_out / "en" / "monsters" / "poe2_spectres.jsonl")
    at_cn = read_jsonl(foundry_out / "atlas" / "poe2_atlas_tree.jsonl")
    at_en_list = read_jsonl(foundry_out / "en" / "atlas" / "poe2_atlas_tree.jsonl")
    cat_cn = read_jsonl(foundry_out / "crafting" / "poe2_catalysts.jsonl")
    cat_en_list = read_jsonl(foundry_out / "en" / "crafting" / "poe2_catalysts.jsonl")
    q_cn = read_jsonl(foundry_out / "quests" / "poe2_quest_rewards.jsonl")
    q_en_list = read_jsonl(foundry_out / "en" / "quests" / "poe2_quest_rewards.jsonl")
    ws_cn = read_jsonl(foundry_out / "waystones" / "poe2_waystones.jsonl")
    ws_en = read_jsonl(foundry_out / "en" / "waystones" / "poe2_waystones.jsonl")
    gc_cn = read_jsonl(foundry_out / "constants" / "poe2_game_constants.jsonl")
    gc_en = read_jsonl(foundry_out / "en" / "constants" / "poe2_game_constants.jsonl")
    asc_cn = read_jsonl(foundry_out / "ascendancies" / "poe2_ascendancies.jsonl")
    asc_en_list = read_jsonl(foundry_out / "en" / "ascendancies" / "poe2_ascendancies.jsonl")
    g_cn = _read_json_dict(foundry_out / "passive_tree" / "poe2_passive_graph.json")
    g_en = _read_json_dict(foundry_out / "en" / "passive_tree" / "poe2_passive_graph.json")

    total_input_records = (
        len(skills_cn) + len(skills_en) + len(vaal_cn) + len(emo_cn) + len(ano_cn)
        + len(bases_cn) + len(boss_cn) + len(mm_cn) + len(ms_cn) + len(sp_cn)
        + len(at_cn) + len(cat_cn) + len(q_cn) + len(ws_cn) + len(gc_cn)
        + len(asc_cn) + len(g_cn.get("class_options") or [])
    )
    if total_input_records == 0:
        raise ValueError(f"foundry output 输入数据全部为空: {foundry_out}")

    con = sqlite3.connect(str(DB_PATH))
    try:
        _validate_base_db(con)

        tw_maps = load_official_tw_maps(con, foundry_out)
        en_to_tw = tw_maps["en_to_tw_name"]
        slug_to_tw = tw_maps["slug_to_tw_name"]
        slug_to_tw_mods = tw_maps["slug_to_tw_mods"]
        tree_tw_nodes = tw_maps["tree_tw_nodes"]

        def to_tw(cn_text: str, en_name: str = "", slug: str = "") -> str:
            if slug and slug.lower() in slug_to_tw:
                return slug_to_tw[slug.lower()]
            if en_name and en_name.strip().lower() in en_to_tw:
                return en_to_tw[en_name.strip().lower()]
            return cn_to_tw_fallback(cn_text, s2t_table, phrases)

        def to_tw_text(cn_text: str) -> str:
            return cn_to_tw_fallback(cn_text, s2t_table, phrases)

        stats: dict[str, Any] = {"version": version}
        cur = con.cursor()

        # ------------------------------------------------------------------
        # 1. 清理 1.0.1 已下架辅助宝石并归档 + 补全遗漏的装备授予技能
        # ------------------------------------------------------------------
        en_by_slug = {s.get("slug", ""): s for s in skills_en}
        en_by_name = {(s.get("name") or "").strip().lower(): s for s in skills_en}
        cn_by_slug = {s.get("slug", ""): s for s in skills_cn}

        active_support_names = {
            (s.get("name") or "").strip().lower()
            for s in skills_en
            if "Support" in str(s.get("category") or "") and (s.get("name") or "").strip()
        }

        local_supports = cur.execute(
            "SELECT slug, name_tw, name_cn, name_en, sub_type, mods_tw, mods_cn, mods_en FROM entities WHERE entity_type='support'"
        ).fetchall()
        removed_supports: list[dict[str, Any]] = []
        if active_support_names:
            for row in local_supports:
                slug, n_tw, n_cn, n_en, sub_type, m_tw, m_cn, m_en = row
                if (n_en or "").strip().lower() not in active_support_names:
                    removed_supports.append(
                        {
                            "slug": slug,
                            "name_tw": n_tw,
                            "name_cn": n_cn,
                            "name_en": n_en,
                            "sub_type": sub_type,
                            "mods_tw": m_tw,
                            "mods_cn": m_cn,
                            "mods_en": m_en,
                            "reason": f"Not in PoE2 {version} obtainable Support_Gems + Lineage_Supports whitelist",
                        }
                    )
        stats["removed_supports_archived"] = len(removed_supports)

        # 补全遗漏的装备授予技能（按 name_en 匹配）
        existing_skill_names = {
            (r[0] or "").strip().lower()
            for r in cur.execute(
                "SELECT name_en FROM entities WHERE entity_type IN ('skill','spirit','support')"
            ).fetchall()
        }
        added_granted_skills: list[str] = []
        added_entity_rows: list[tuple[Any, ...]] = []
        added_skill_meta: list[tuple[str, str, str, str, str, str]] = []
        pending_icon_copies: list[tuple[Path, Path]] = []
        for s_en in skills_en:
            en_name = (s_en.get("name") or "").strip()
            slug = (s_en.get("slug") or "").strip()
            if not en_name or not slug or en_name.lower() in existing_skill_names:
                continue
            s_cn = cn_by_slug.get(slug) or {}
            cat = str(s_en.get("category") or "")
            etype = "support" if "Support" in cat else ("spirit" if "Spirit" in cat else "skill")
            name_cn = s_cn.get("name") or en_name
            name_tw = to_tw(name_cn, en_name=en_name, slug=slug)
            mods_en = "\n".join(
                [s_en.get("description") or ""] + (s_en.get("explicit_mods") or [])
            ).strip()
            mods_cn = "\n".join(
                [s_cn.get("description") or ""] + (s_cn.get("explicit_mods") or [])
            ).strip()
            mods_tw = to_tw_text(mods_cn)
            tags_en = s_en.get("tags") or ""
            tags_cn = s_cn.get("tags") or ""
            tags_tw = to_tw_text(tags_cn)
            req_en = s_en.get("requirements") or ""
            req_cn = s_cn.get("requirements") or ""
            req_tw = to_tw_text(req_cn)

            icon_local = ""
            icon_file = s_en.get("icon_file") or s_cn.get("icon_file") or ""
            if icon_file:
                src_icon = foundry_out / "skills" / icon_file
                if src_icon.exists():
                    dst_name = Path(icon_file).name
                    dst_icon = GEMS_ICON_DIR / dst_name
                    if not dst_icon.exists():
                        pending_icon_copies.append((src_icon, dst_icon))
                    icon_local = f"poe-knowledge/icons/poe2/gems/{dst_name}"

            detail_obj = {
                "source_tab": s_en.get("source") or "Unique Modifier",
                "from_sources": s_en.get("from_sources") or [],
                "recommended_supports": s_en.get("recommended_supports") or [],
                "supported_by": s_en.get("supported_by") or [],
                "level_effect": s_en.get("level_effect") or {},
            }
            detail_json_str = json.dumps(detail_obj, ensure_ascii=False)
            added_entity_rows.append(
                (
                    etype, slug, "gemitem",
                    name_tw, name_cn, en_name,
                    "", "", "",
                    tags_tw, tags_cn, tags_en,
                    req_tw, req_cn, req_en,
                    mods_tw, mods_cn, mods_en,
                    detail_json_str,
                    icon_local,
                    s_en.get("icon_url") or "",
                    f"https://poe2db.tw/tw/{slug}",
                    f"https://poe2db.tw/cn/{slug}",
                    f"https://poe2db.tw/us/{slug}",
                    version, now_iso, now_iso,
                )
            )
            added_skill_meta.append((etype, slug, name_tw, name_cn, en_name, detail_json_str))
            added_granted_skills.append(f"{name_tw} ({en_name})")
            existing_skill_names.add(en_name.lower())
        stats["added_granted_skills"] = added_granted_skills

        # ------------------------------------------------------------------
        # 2. 暂存全量技能 1-40 级数值成长表（skill_levels）与 detail_json 回填
        # ------------------------------------------------------------------
        removed_support_slugs = {x["slug"] for x in removed_supports}
        local_skill_rows = [
            row
            for row in cur.execute(
                "SELECT entity_type, slug, name_tw, name_cn, name_en, detail_json FROM entities WHERE entity_type IN ('skill','spirit','support')"
            ).fetchall()
            if not (row[0] == "support" and row[1] in removed_support_slugs)
        ] + added_skill_meta

        skill_level_rows: list[tuple[Any, ...]] = []
        detail_updates: list[tuple[str, str, str, str]] = []
        for etype, slug, n_tw, n_cn, n_en, d_json in local_skill_rows:
            s_en = en_by_slug.get(slug) or en_by_name.get((n_en or "").strip().lower())
            if not s_en:
                continue
            lvl_eff = s_en.get("level_effect") or {}
            headers = lvl_eff.get("headers") or []
            rows = lvl_eff.get("rows") or []
            if headers and rows:
                for r in rows:
                    parsed = _parse_level_row(headers, r)
                    if parsed["gem_level"] <= 0:
                        continue
                    skill_level_rows.append(
                        (
                            slug, etype, n_tw, n_cn, n_en,
                            parsed["gem_level"], parsed["req_level"], parsed["mana_cost"],
                            parsed["damage_pct"], parsed["spell_min"], parsed["spell_max"],
                            parsed["spell_avg"], json.dumps(parsed["row_dict"], ensure_ascii=False),
                            version,
                        )
                    )

            try:
                d_obj = json.loads(d_json) if d_json else {}
            except Exception:
                d_obj = {}
            changed = False
            for k in ("recommended_supports", "supported_by", "supported_gems", "from_sources", "drop_source", "alternate_qualities", "secondary_quality_mods"):
                val = s_en.get(k)
                if val and not d_obj.get(k):
                    d_obj[k] = val
                    changed = True
            if changed:
                detail_updates.append((json.dumps(d_obj, ensure_ascii=False), now_iso, etype, slug))

        stats["skill_levels_rows"] = len(skill_level_rows)
        stats["skills_detail_enriched"] = len(detail_updates)

        # ------------------------------------------------------------------
        # 3. 瓦尔宝珠腐化附魔池（vaal_enchants）
        # ------------------------------------------------------------------
        vaal_rows: list[tuple[Any, ...]] = []
        for idx, vc in enumerate(vaal_cn):
            ve = vaal_en[idx] if idx < len(vaal_en) else {}
            vaal_rows.append(
                (
                    vc.get("category_slug") or ve.get("category_slug") or "",
                    to_tw_text(vc.get("group") or ""), vc.get("group") or "", ve.get("group") or "",
                    to_tw_text(vc.get("category") or ""), vc.get("category") or "", ve.get("category") or "",
                    int(_num(vc.get("level"))), _num(vc.get("weight")),
                    json.dumps(ve.get("tags") or vc.get("tags") or [], ensure_ascii=False),
                    to_tw_text(vc.get("text") or ""), vc.get("text") or "", ve.get("text") or "",
                    ve.get("url") or vc.get("url") or "", version,
                )
            )
        stats["vaal_enchants"] = len(vaal_rows)

        # ------------------------------------------------------------------
        # 4. 液化情感（emotions）与涂油配方（anoints）
        # ------------------------------------------------------------------
        emo_en = {x.get("slug", ""): x for x in emo_en_list}
        emotion_rows: list[tuple[Any, ...]] = []
        for ec in emo_cn:
            slug = ec.get("slug") or ""
            ee = emo_en.get(slug) or {}
            en_name = ee.get("name") or ec.get("english_name") or slug
            tw_name = to_tw(ec.get("name") or "", en_name=en_name, slug=slug)
            emotion_rows.append(
                (
                    slug, tw_name, ec.get("name") or "", en_name,
                    to_tw_text("\n".join(ec.get("properties") or [])),
                    "\n".join(ec.get("properties") or []),
                    "\n".join(ee.get("properties") or []),
                    to_tw_text("\n".join(ec.get("effects") or [])),
                    "\n".join(ec.get("effects") or []),
                    "\n".join(ee.get("effects") or []),
                    ec.get("icon_url") or "", ee.get("url") or ec.get("url") or "", version,
                )
            )
        stats["emotions"] = len(emotion_rows)

        ano_en = {x.get("slug", ""): x for x in ano_en_list}
        anoint_rows: list[tuple[Any, ...]] = []
        for ac in ano_cn:
            slug = ac.get("slug") or ""
            ae = ano_en.get(slug) or {}
            en_name = ae.get("name") or ac.get("english_name") or slug
            tw_name = to_tw(ac.get("name") or "", en_name=en_name, slug=slug)
            tw_stats = slug_to_tw_mods.get(slug.lower()) or to_tw_text("\n".join(ac.get("stats") or []))
            anoint_rows.append(
                (
                    slug, tw_name, ac.get("name") or "", en_name,
                    1 if ac.get("anoint_only") else 0,
                    json.dumps(ac.get("emotion_slugs") or [], ensure_ascii=False),
                    to_tw_text(ac.get("recipe_str") or ""),
                    ac.get("recipe_str") or "",
                    ae.get("recipe_str") or "",
                    tw_stats,
                    "\n".join(ac.get("stats") or []),
                    "\n".join(ae.get("stats") or []),
                    ae.get("url") or ac.get("url") or "", version,
                )
            )
        stats["anoints"] = len(anoint_rows)

        # ------------------------------------------------------------------
        # 5. 全量装备底材数值表（bases）
        # ------------------------------------------------------------------
        bases_en = {x.get("slug", ""): x for x in bases_en_list}
        base_rows: list[tuple[Any, ...]] = []
        for bc in bases_cn:
            slug = bc.get("slug") or ""
            be = bases_en.get(slug) or {}
            en_name = be.get("name") or bc.get("name_en") or slug
            tw_name = to_tw(bc.get("name") or "", en_name=en_name, slug=slug)
            metrics = _parse_base_metrics(be or bc)
            base_rows.append(
                (
                    slug, tw_name, bc.get("name") or "", en_name,
                    to_tw_text(bc.get("group") or ""), bc.get("group") or "", be.get("group") or "",
                    bc.get("category_slug") or be.get("category_slug") or "",
                    to_tw_text(bc.get("category") or ""), bc.get("category") or "", be.get("category") or "",
                    be.get("item_class") or bc.get("item_class") or "",
                    int(_num(bc.get("req_level"))), int(_num(bc.get("req_str"))),
                    int(_num(bc.get("req_dex"))), int(_num(bc.get("req_int"))),
                    metrics["phys_dps"], metrics["crit_chance"], metrics["aps"],
                    metrics["armour"], metrics["evasion"], metrics["energy_shield"],
                    metrics["block_chance"], metrics["spirit"],
                    to_tw_text("\n".join(bc.get("implicits") or [])),
                    "\n".join(bc.get("implicits") or []),
                    "\n".join(be.get("implicits") or []),
                    json.dumps(be.get("granted_skills") or bc.get("granted_skills") or [], ensure_ascii=False),
                    json.dumps(be.get("stats") or bc.get("stats") or {}, ensure_ascii=False),
                    be.get("url") or bc.get("url") or "", version,
                )
            )
        stats["bases"] = len(base_rows)

        # ------------------------------------------------------------------
        # 6. 终局百科套件（endgame_entries，按 kind 分别替换，避免部分导入清空其他类别）
        # ------------------------------------------------------------------
        endgame_rows_by_kind: dict[str, list[tuple[Any, ...]]] = {}
        endgame_counts: dict[str, int] = {}

        def stage_endgame(kind: str, key: str, cat_cn: str, cat_en: str, name_cn: str, name_en: str, sum_cn: str, sum_en: str, extra: dict[str, Any], url: str) -> None:
            endgame_counts[kind] = endgame_counts.get(kind, 0) + 1
            endgame_rows_by_kind.setdefault(kind, []).append(
                (
                    kind, key,
                    to_tw_text(cat_cn), cat_cn, cat_en,
                    to_tw(name_cn, en_name=name_en, slug=key), name_cn, name_en,
                    to_tw_text(sum_cn), sum_cn, sum_en,
                    json.dumps(extra, ensure_ascii=False), url, version,
                )
            )

        # 6.1 Bosses
        boss_en = {x.get("slug", ""): x for x in boss_en_list}
        for bc in boss_cn:
            k = bc.get("slug") or ""
            be = boss_en.get(k) or {}
            drops_cn = ", ".join(d.get("name", "") if isinstance(d, dict) else str(d) for d in (bc.get("drops") or []))
            drops_en = ", ".join(d.get("name", "") if isinstance(d, dict) else str(d) for d in (be.get("drops") or []))
            stage_endgame("boss", k, bc.get("category") or "", be.get("category") or "", bc.get("name") or "", be.get("name") or bc.get("english_name") or k, drops_cn, drops_en, {"drops_cn": bc.get("drops") or [], "drops_en": be.get("drops") or []}, be.get("url") or bc.get("url") or "")

        # 6.2 Monster mods
        for idx, mc in enumerate(mm_cn):
            me = mm_en[idx] if idx < len(mm_en) else {}
            stage_endgame("monster_mod", f"mm_{idx}", mc.get("mod_type") or "", me.get("mod_type") or "", mc.get("name") or "", me.get("name") or "", mc.get("text") or "", me.get("text") or "", {"level": mc.get("level")}, me.get("url") or mc.get("url") or "")

        # 6.3 Monster stats (1-100)
        for ms in ms_cn:
            lv = str(ms.get("level") or "")
            s_txt = f"Lv{lv} Life={ms.get('life')} Dmg={ms.get('damage')} Armour={ms.get('armour')} Eva={ms.get('evasion')} Acc={ms.get('accuracy')} XP={ms.get('xp')}"
            stage_endgame("monster_stat", f"lv_{lv}", "怪物成长", "Monster Stats", f"等级 {lv}", f"Level {lv}", s_txt, s_txt, ms, ms.get("url") or "")

        # 6.4 Spectres
        sp_en = {x.get("slug", ""): x for x in sp_en_list}
        for sc in sp_cn:
            k = sc.get("slug") or ""
            se = sp_en.get(k) or {}
            s_cn = f"伤害:{sc.get('damage_pct')}% 生命:{sc.get('life_pct')}% 灵体精魂:{sc.get('spectre_spirit') or '-'} 驯兽精魂:{sc.get('tame_spirit') or '-'}"
            s_en = f"Dmg:{se.get('damage_pct', sc.get('damage_pct'))}% Life:{se.get('life_pct', sc.get('life_pct'))}% SpectreSpirit:{se.get('spectre_spirit') or '-'} TameSpirit:{se.get('tame_spirit') or '-'}"
            stage_endgame("spectre", k, "灵体", "Spectre", sc.get("name") or "", se.get("name") or k, s_cn, s_en, sc, se.get("url") or sc.get("url") or "")

        # 6.5 Atlas tree
        at_en = {str(x.get("id", "")): x for x in at_en_list}
        for ac in at_cn:
            k = str(ac.get("id") or "")
            ae = at_en.get(k) or {}
            stage_endgame("atlas_passive", k, ac.get("node_type") or "", ae.get("node_type") or "", ac.get("name") or "", ae.get("name") or "", "\n".join(ac.get("stats") or []), "\n".join(ae.get("stats") or []), {"id": k}, ae.get("url") or ac.get("url") or "")

        # 6.6 Catalysts
        cat_en = {x.get("slug", ""): x for x in cat_en_list}
        for cc in cat_cn:
            k = cc.get("slug") or ""
            ce = cat_en.get(k) or {}
            stage_endgame("catalyst", k, cc.get("target_tag") or "", ce.get("target_tag") or "", cc.get("name") or "", ce.get("name") or k, cc.get("description") or "", ce.get("description") or "", cc, ce.get("url") or cc.get("url") or "")

        # 6.7 Quest rewards
        q_en = {x.get("slug", ""): x for x in q_en_list}
        for qc in q_cn:
            k = qc.get("slug") or ""
            qe = q_en.get(k) or {}
            stage_endgame("quest_reward", k, qc.get("category") or "", qe.get("category") or "", qc.get("name") or "", qe.get("name") or k, "\n".join(qc.get("rewards") or []), "\n".join(qe.get("rewards") or []), {"act": qc.get("act"), "location": qc.get("location")}, qe.get("url") or qc.get("url") or "")

        # 6.8 Waystones
        for idx, wc in enumerate(ws_cn):
            we = ws_en[idx] if idx < len(ws_en) else {}
            stage_endgame("waystone", f"ws_{idx}", wc.get("section") or "", we.get("section") or "", wc.get("name") or wc.get("affix_type") or "", we.get("name") or we.get("affix_type") or "", wc.get("text") or "", we.get("text") or "", {"affix_type": wc.get("affix_type"), "level": wc.get("level")}, we.get("url") or wc.get("url") or "")

        # 6.9 Game constants
        for idx, cc in enumerate(gc_cn):
            ce = gc_en[idx] if idx < len(gc_en) else {}
            code = cc.get("code") or ce.get("code") or f"const_{idx}"
            grp = cc.get("group") or ce.get("group") or ""
            val_cn = str(cc.get("value") or "")
            val_en = str(ce.get("value") or val_cn)
            stage_endgame("game_constant", f"{grp}.{code}", cc.get("category") or "", ce.get("category") or "", code, code, f"{grp}.{code} = {val_cn}", f"{grp}.{code} = {val_en}", {"group": grp, "code": code, "value": val_en}, ce.get("url") or cc.get("url") or "")

        stats["endgame_entries"] = endgame_counts

        # ------------------------------------------------------------------
        # 7. 升华分支与武器大师三战团可选效果（ascendancy_choices）
        # ------------------------------------------------------------------
        asc_en = {x.get("slug", ""): x for x in asc_en_list}
        asc_choice_rows: list[tuple[Any, ...]] = []
        for ac in asc_cn:
            slug = ac.get("slug") or ""
            ae = asc_en.get(slug) or {}
            en_nodes = {str(n.get("id")): n for n in (ae.get("nodes") or [])}
            asc_en_name = ae.get("name") or ac.get("english_name") or slug
            asc_tw_name = to_tw(ac.get("name") or "", en_name=asc_en_name, slug=slug)
            for nc in (ac.get("nodes") or []):
                choices_cn = nc.get("choices") or []
                if not choices_cn:
                    continue
                nid = str(nc.get("id") or "")
                ne = en_nodes.get(nid) or {}
                tw_nd = tree_tw_nodes.get(nid) or {}
                node_en = ne.get("english_name") or nc.get("english_name") or ne.get("name") or ""
                node_tw = tw_nd.get("name") or to_tw(nc.get("name") or "", en_name=node_en)
                choices_en = ne.get("choices") or choices_cn
                choices_tw = [
                    {
                        "name": to_tw(c.get("name") or "", en_name=ce.get("name") or "") if isinstance(c, dict) else to_tw_text(str(c)),
                        "stats": [to_tw_text(st) for st in (c.get("stats") or [])] if isinstance(c, dict) else [],
                    }
                    for c, ce in zip(choices_cn, choices_en if len(choices_en) == len(choices_cn) else choices_cn)
                ]
                asc_choice_rows.append(
                    (
                        slug, asc_tw_name, ac.get("name") or "", asc_en_name, nid,
                        node_tw, nc.get("name") or "", node_en,
                        json.dumps(choices_tw, ensure_ascii=False),
                        json.dumps(choices_cn, ensure_ascii=False),
                        json.dumps(choices_en, ensure_ascii=False),
                        "\n".join(tw_nd.get("stats") or [to_tw_text(x) for x in (nc.get("stats") or [])]),
                        "\n".join(nc.get("stats") or []),
                        "\n".join(ne.get("stats") or []),
                        version,
                    )
                )
        stats["ascendancy_choices"] = len(asc_choice_rows)

        # ------------------------------------------------------------------
        # 8. 12 职业专属出门天赋覆盖（class_tree_overrides）
        # ------------------------------------------------------------------
        en_opts = {o.get("key"): o for o in (g_en.get("class_options") or [])}
        override_rows: list[tuple[Any, ...]] = []
        for opt_cn in (g_cn.get("class_options") or []):
            ckey = str(opt_cn.get("key") or "")
            opt_en = en_opts.get(ckey) or {}
            ov_cn = opt_cn.get("overrides") or {}
            ov_en = opt_en.get("overrides") or {}
            cls_cn = opt_cn.get("name") or ckey
            cls_en = opt_en.get("name") or ckey
            cls_tw = to_tw_text(cls_cn)
            for nid, nd_cn in ov_cn.items():
                nd_en = ov_en.get(nid) or {}
                tw_nd = tree_tw_nodes.get(f"override:{nid}") or tree_tw_nodes.get(str(nid)) or {}
                name_en = nd_en.get("name") or nd_cn.get("english_name") or ""
                name_tw = tw_nd.get("name") or to_tw(nd_cn.get("name") or "", en_name=name_en)
                stats_tw = "\n".join(tw_nd.get("stats") or [to_tw_text(x) for x in (nd_cn.get("stats") or [])])
                override_rows.append(
                    (
                        ckey, str(nid), cls_tw, cls_cn, cls_en,
                        name_tw, nd_cn.get("name") or "", name_en,
                        1 if nd_cn.get("is_notable") else 0,
                        stats_tw,
                        "\n".join(nd_cn.get("stats") or []),
                        "\n".join(nd_en.get("stats") or []),
                        version,
                    )
                )
        stats["class_tree_overrides"] = len(override_rows)

        # ------------------------------------------------------------------
        # 9. 事务化落库、重建 entities_fts 索引 & 更新 meta
        # ------------------------------------------------------------------
        if not dry_run:
            ensure_extended_schema(con)
            try:
                if removed_supports:
                    cur.executemany(
                        "DELETE FROM entities WHERE entity_type='support' AND slug=?",
                        [(x["slug"],) for x in removed_supports],
                    )
                if added_entity_rows:
                    cur.executemany(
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
                        added_entity_rows,
                    )
                if skill_level_rows:
                    cur.execute("DELETE FROM skill_levels")
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO skill_levels (
                            slug, entity_type, name_tw, name_cn, name_en,
                            gem_level, req_level, mana_cost, damage_pct,
                            spell_min, spell_max, spell_avg, row_json, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        skill_level_rows,
                    )
                if detail_updates:
                    cur.executemany(
                        "UPDATE entities SET detail_json=?, updated_at=? WHERE entity_type=? AND slug=?",
                        detail_updates,
                    )
                if vaal_rows:
                    cur.execute("DELETE FROM vaal_enchants")
                    cur.executemany(
                        """
                        INSERT INTO vaal_enchants (
                            category_slug, group_tw, group_cn, group_en,
                            category_tw, category_cn, category_en,
                            level, weight, tags_json, text_tw, text_cn, text_en, url, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        vaal_rows,
                    )
                if emotion_rows:
                    cur.execute("DELETE FROM emotions")
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO emotions (
                            slug, name_tw, name_cn, name_en,
                            properties_tw, properties_cn, properties_en,
                            effects_tw, effects_cn, effects_en,
                            icon_url, url, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        emotion_rows,
                    )
                if anoint_rows:
                    cur.execute("DELETE FROM anoints")
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO anoints (
                            slug, name_tw, name_cn, name_en, anoint_only,
                            emotion_slugs_json, recipe_tw, recipe_cn, recipe_en,
                            stats_tw, stats_cn, stats_en, url, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        anoint_rows,
                    )
                if base_rows:
                    cur.execute("DELETE FROM bases")
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO bases (
                            slug, name_tw, name_cn, name_en,
                            group_tw, group_cn, group_en,
                            category_slug, category_tw, category_cn, category_en,
                            item_class, req_level, req_str, req_dex, req_int,
                            phys_dps, crit_chance, aps, armour, evasion, energy_shield, block_chance, spirit,
                            implicits_tw, implicits_cn, implicits_en,
                            granted_skills_json, stats_json, url, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        base_rows,
                    )
                for kind, rows in endgame_rows_by_kind.items():
                    if not rows:
                        continue
                    cur.execute("DELETE FROM endgame_entries WHERE kind = ?", (kind,))
                    cur.executemany(
                        """
                        INSERT INTO endgame_entries (
                            kind, entry_key, category_tw, category_cn, category_en,
                            name_tw, name_cn, name_en,
                            summary_tw, summary_cn, summary_en,
                            extra_json, url, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        rows,
                    )
                if asc_choice_rows:
                    cur.execute("DELETE FROM ascendancy_choices")
                    cur.executemany(
                        """
                        INSERT INTO ascendancy_choices (
                            asc_slug, asc_tw, asc_cn, asc_en, node_id,
                            node_tw, node_cn, node_en,
                            choices_tw_json, choices_cn_json, choices_en_json,
                            stats_tw, stats_cn, stats_en, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        asc_choice_rows,
                    )
                if override_rows:
                    cur.execute("DELETE FROM class_tree_overrides")
                    cur.executemany(
                        """
                        INSERT OR REPLACE INTO class_tree_overrides (
                            class_key, node_id, class_tw, class_cn, class_en,
                            name_tw, name_cn, name_en, is_notable,
                            stats_tw, stats_cn, stats_en, patch_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        override_rows,
                    )

                _rebuild_entities_fts(con)

                arch_file = ARCHIVE_DIR / version / "removed_supports.json"
                archived_total = len(removed_supports)
                if archived_total == 0 and arch_file.exists():
                    try:
                        archived_total = int(json.loads(arch_file.read_text(encoding="utf-8")).get("count") or 0)
                    except Exception:
                        archived_total = 0
                meta_updates = {
                    "extended_version": version,
                    "extended_synced_at": now_iso,
                    "removed_supports_archived": str(archived_total),
                }
                for k, v in meta_updates.items():
                    cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k, v))
                con.commit()
            except Exception:
                con.rollback()
                raise

            if removed_supports:
                arch_dir = ARCHIVE_DIR / version
                arch_dir.mkdir(parents=True, exist_ok=True)
                arch_file = arch_dir / "removed_supports.json"
                arch_file.write_text(
                    json.dumps(
                        {
                            "version": version,
                            "archived_at": now_iso,
                            "count": len(removed_supports),
                            "items": removed_supports,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            if pending_icon_copies:
                GEMS_ICON_DIR.mkdir(parents=True, exist_ok=True)
                for src_icon, dst_icon in pending_icon_copies:
                    if not dst_icon.exists():
                        shutil.copy2(src_icon, dst_icon)
    finally:
        con.close()

    # 自动联结新增装备授予技能到宿主暗金（避免 POE-23 出现 unlinked granted-skill hosts）
    if not dry_run:
        try:
            import sys as _sys
            if str(KB_DIR) not in _sys.path:
                _sys.path.insert(0, str(KB_DIR))
            import sync_base  # noqa: E402
            prev_db_path = sync_base.DB_PATH
            sync_base.DB_PATH = DB_PATH
            try:
                stats["granted_links"] = sync_base.sync_granted_skill_links(version_override=version)
            finally:
                sync_base.DB_PATH = prev_db_path
        except Exception as exc:
            stats["granted_links_error"] = str(exc)

    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description="PoE2 三语知识库扩展同步（1.0.1 数据集 + 下架辅助清洗 + 授予技能补齐）")
    ap.add_argument("--from-foundry", required=True, help="poe2-foundry 仓库根目录路径")
    ap.add_argument("--dry-run", action="store_true", help="仅预检统计，不写入数据库")
    args = ap.parse_args()
    res = sync_from_foundry(Path(args.from_foundry), dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
