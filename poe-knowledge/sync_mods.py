"""Fetch, normalize, classify availability, and version-archive PoE1 & PoE2 item modifiers.

Run from workspace root:
    ./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_mods.py
    ./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_mods.py --poe2-version 1.0.0
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from sync_storage import write_atomically
from versioning import (
    load_manifest,
    load_versions,
    sanitize_version,
    save_manifest,
    save_versions,
)

ROOT = Path(__file__).resolve().parent
MODS_ROOT = ROOT / "mods"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
)

GAMES = {
    "poe1": {"host": "poedb.tw", "locale": "cn"},
    "poe2": {"host": "poe2db.tw", "locale": "tw"},
}

# Item classes present in PoE2DB client datamining but not yet released/playable in the given version.
UNRELEASED_IN_VERSION: dict[str, dict[str, set[str]]] = {
    "poe2": {
        "0.5.5h": {
            "Claws", "Daggers", "One_Hand_Swords", "Two_Hand_Swords",
            "One_Hand_Axes", "Two_Hand_Axes", "Flails", "Traps",
        },
        "1.0": {
            "Claws", "One_Hand_Axes", "Two_Hand_Axes", "Flails",
        },
        "1.0.0": {
            "Claws", "One_Hand_Axes", "Two_Hand_Axes", "Flails",
        },
    },
}


def _get_unreleased_classes(game: str, version: str) -> set[str]:
    table = UNRELEASED_IN_VERSION.get(game, {})
    if version in table:
        return table[version]
    major_minor = ".".join(version.split(".")[:2])
    return table.get(major_minor, set())

# Non-equipment endgame/heist/relic/tablet slugs excluded by default (use --include-misc to include).
NON_EQUIPMENT_KEYWORDS = (
    "Idol", "Contracts", "Blueprints", "Obsidian_Sharpening_Stone",
    "Precise_Arrowhead", "Burst_Band", "Master_Lockpick", "Steel_Bracers",
    "Thaumaturgical_", "Thaumetic_", "Grandmaster_Keyring", "Silkweave_Sole",
    "Regicide_Disguise_Kit", "Foliate_Brooch", "_Relic", "_Tablet",
)

GEN_TYPE_MAP = {
    "1": "prefix",
    "2": "suffix",
    "3": "implicit_or_unique",
    "5": "corrupted",
    "10": "eldritch_implicit",
    "11": "eldritch_implicit",
    "21": "scourge_upside",
    "22": "scourge_downside",
    "24": "scourge_upside",
    "25": "scourge_downside",
    "28": "searing_implicit",
    "29": "eater_implicit",
}

BASE_PROFILES: dict[tuple[str, str], list[dict[str, Any]]] = {
    ("poe2", "Wands"): [
        {
            "id": "generic",
            "label": "通用法杖（完整词池）",
            "bases": "調和法杖 / 虹吸法杖 / 刺鼻法杖 / 單挑法杖 / 扭曲法杖 / 暴虐法杖 / 致命法杖 / 符文尖叉",
            "exclude_tags": [],
            "note": "无元素排除标签，可骰出全部火/冰/电/物理/混沌与通用法术词缀。",
        },
        {
            "id": "chaos",
            "label": "混沌底子（凋零 / 原始）",
            "bases": "凋零法杖 (Withered Wand) / 原始法杖 (Primordial Wand)",
            "exclude_tags": ["no_fire_spell_mods", "no_cold_spell_mods", "no_lightning_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽火/冰/电/物理法术词缀，仅保留混沌与通用法术词缀。",
        },
        {
            "id": "physical",
            "label": "物理底子（骸骨 / 奉獻）",
            "bases": "骸骨法杖 (Bone Wand) / 奉獻法杖 (Offering Wand)",
            "exclude_tags": ["no_fire_spell_mods", "no_cold_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods"],
            "note": "屏蔽火/冰/电/混沌法术词缀，仅保留物理与通用法术词缀。",
        },
        {
            "id": "fire",
            "label": "火焰底子（失衡）",
            "bases": "失衡法杖 (Volatile Wand)",
            "exclude_tags": ["no_cold_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽冰/电/混沌/物理法术词缀，仅保留火焰与通用法术词缀。",
        },
        {
            "id": "cold",
            "label": "冰冷底子（冰冷）",
            "bases": "冰冷法杖 (Frigid Wand)",
            "exclude_tags": ["no_fire_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽火/电/混沌/物理法术词缀，仅保留冰冷与通用法术词缀。",
        },
        {
            "id": "lightning",
            "label": "閃電底子（電能）",
            "bases": "電能法杖 (Galvanic Wand)",
            "exclude_tags": ["no_fire_spell_mods", "no_cold_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽火/冰/混沌/物理法术词缀，仅保留閃電与通用法术词缀。",
        },
    ],
    ("poe2", "Staves"): [
        {
            "id": "generic",
            "label": "通用長杖（完整词池）",
            "bases": "鳴響長杖 / 咆哮長杖 / 神化長杖 / 棲羽長杖 / 貪婪長杖 / 映像長杖 / 永凍長杖",
            "exclude_tags": [],
            "note": "无元素排除标签，可骰出全部火/冰/电/物理/混沌与通用法术词缀。",
        },
        {
            "id": "fire",
            "label": "火焰底子（灰燼 / 炎植）",
            "bases": "灰燼長杖 (Ashen Staff) / 炎植長杖 (Pyrophyte Staff)",
            "exclude_tags": ["no_cold_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽冰/电/混沌/物理法术词缀，仅保留火焰与通用法术词缀。",
        },
        {
            "id": "cold",
            "label": "冰冷底子（極寒）",
            "bases": "極寒長杖 (Gelid Staff)",
            "exclude_tags": ["no_fire_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽火/电/混沌/物理法术词缀，仅保留冰冷与通用法术词缀。",
        },
        {
            "id": "lightning",
            "label": "閃電底子（電流 / 麻木）",
            "bases": "電流長杖 (Voltaic Staff) / 麻木長杖 (Paralysing Staff)",
            "exclude_tags": ["no_fire_spell_mods", "no_cold_spell_mods", "no_chaos_spell_mods", "no_physical_spell_mods"],
            "note": "屏蔽火/冰/混沌/物理法术词缀，仅保留閃電与通用法术词缀。",
        },
        {
            "id": "physical",
            "label": "物理底子（死神）",
            "bases": "死神長杖 (Reaping Staff)",
            "exclude_tags": ["no_fire_spell_mods", "no_cold_spell_mods", "no_lightning_spell_mods", "no_chaos_spell_mods"],
            "note": "屏蔽火/冰/电/混沌法术词缀，仅保留物理与通用法术词缀。",
        },
    ],
}

SPECIAL_BASE_NOTES: dict[tuple[str, str], dict[str, Any]] = {
    ("poe2", "Rings"): {
        "title": "特殊基底词缀上限与品质速查（词池相同，槽位/品质上限不同）",
        "items": [
            {"slots": "4前 / 2後", "bases": "幽暗戒指 (Dusk Ring)", "note": "+1 前綴 / -1 後綴"},
            {"slots": "2前 / 4後", "bases": "黃昏戒指 (Gloam Ring)", "note": "-1 前綴 / +1 後綴"},
            {"slots": "5前 / 1後", "bases": "半影戒指 (Penumbra Ring)", "note": "+2 前綴 / -2 後綴"},
            {"slots": "1前 / 5後", "bases": "黑暗戒指 (Tenebrous Ring)", "note": "-2 前綴 / +2 後綴"},
            {"slots": "3前 / 3後", "bases": "裂痕戒指 / 精製裂痕戒指 (Breach Ring)", "note": "最大品質上限 +20% / +25%"},
        ],
    },
    ("poe2", "Amulets"): {
        "title": "特殊基底词缀上限速查（词池相同，前后缀槽位上限不同）",
        "items": [
            {"slots": "4前 / 2後", "bases": "幽暗項鍊 (Dusk Amulet)", "note": "+1 前綴 / -1 後綴"},
            {"slots": "2前 / 4後", "bases": "黃昏項鍊 (Gloam Amulet)", "note": "-1 前綴 / +1 後綴"},
            {"slots": "5前 / 1後", "bases": "半影項鍊 (Penumbra Amulet)", "note": "+2 前綴 / -2 後綴"},
            {"slots": "1前 / 5後", "bases": "黑暗項鍊 (Tenebrous Amulet)", "note": "-2 前綴 / +2 後綴"},
            {"slots": "3前 / 2後", "bases": "歪曲護身符 / 惡兆護身符 (Distorted / Portent)", "note": "-1 後綴"},
            {"slots": "2前 / 3後", "bases": "扭曲項鍊 / 悼亡護身符 (Twisted / Lament)", "note": "-1 前綴"},
            {"slots": "2前 / 2後", "bases": "虛無護身符 (Absent Amulet)", "note": "-1 前綴 / -1 後綴"},
        ],
    },
}

# Pool availability classification (strictly separating PoE1 vs PoE2 & obtainable vs legacy/special).
POOL_META: dict[str, dict[str, str]] = {
    "normal": {"label": "常规自然词池", "availability": "obtainable_natural", "scope": "both"},
    "essence": {"label": "精髓/精华", "availability": "obtainable_crafting", "scope": "both"},
    "perfect_essence": {"label": "完美精髓/合金", "availability": "obtainable_crafting", "scope": "poe2"},
    "desecrated": {"label": "褻瀆詞綴", "availability": "obtainable_crafting", "scope": "poe2"},
    "socketable": {"label": "增幅/符文", "availability": "obtainable_crafting", "scope": "poe2"},
    "bonded": {"label": "命定詞綴", "availability": "obtainable_crafting", "scope": "poe2"},
    "liquid": {"label": "液態情感", "availability": "obtainable_crafting", "scope": "poe2"},
    "chronomancy": {"label": "符文解锁(乌特雷德)", "availability": "obtainable_crafting", "scope": "poe2"},
    "marksman": {"label": "符文解锁(克洛爾)", "availability": "obtainable_crafting", "scope": "poe2"},
    "decay": {"label": "符文解锁(卡特拉)", "availability": "obtainable_crafting", "scope": "poe2"},
    "soul": {"label": "符文解锁(梅德偉)", "availability": "obtainable_crafting", "scope": "poe2"},
    "destruction": {"label": "符文解锁(索魯德)", "availability": "obtainable_crafting", "scope": "poe2"},
    "berserking": {"label": "符文解锁(沃拉娜)", "availability": "obtainable_crafting", "scope": "poe2"},
    "corruption_upgrade": {"label": "奉獻寶珠/腐化升级", "availability": "obtainable_corrupted", "scope": "poe2"},
    "master": {"label": "工艺工作台", "availability": "obtainable_crafting", "scope": "poe1"},
    "delve": {"label": "地心化石", "availability": "obtainable_crafting", "scope": "poe1"},
    "veiled": {"label": "隐匿/密教揭露", "availability": "obtainable_crafting", "scope": "poe1"},
    "shaper": {"label": "塑界者势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "elder": {"label": "裂界者势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "crusader": {"label": "圣战者势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "redeemer": {"label": "救赎者势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "hunter": {"label": "狩猎者势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "warlord": {"label": "督军势力", "availability": "obtainable_influenced", "scope": "poe1"},
    "searing": {"label": "焚界者基底", "availability": "obtainable_influenced", "scope": "poe1"},
    "eater": {"label": "灭界者基底", "availability": "obtainable_influenced", "scope": "poe1"},
    "synthesis": {"label": "虚空忆境", "availability": "obtainable_influenced", "scope": "poe1"},
    "synthesis_corrupted": {"label": "虚空忆境(已腐化)", "availability": "obtainable_corrupted", "scope": "poe1"},
    "corrupted": {"label": "腐化隐式", "availability": "obtainable_corrupted", "scope": "both"},
    "enchant": {"label": "附魔", "availability": "obtainable_corrupted", "scope": "both"},
    "incursion": {"label": "穿越神庙掉落", "availability": "league_or_drop_only", "scope": "poe1"},
    "bestiary": {"label": "猎魔工艺", "availability": "league_or_drop_only", "scope": "poe1"},
    "warbands": {"label": "军团掉落", "availability": "legacy_or_league_specific", "scope": "poe1"},
    "sentinel": {"label": "重组器限定", "availability": "legacy_or_league_specific", "scope": "poe1"},
    "haunted": {"label": "纠缠词缀", "availability": "legacy_or_league_specific", "scope": "poe1"},
    "scourgeup": {"label": "异度天灾(有利)", "availability": "legacy_or_league_specific", "scope": "poe1"},
    "scourgedown": {"label": "异度天灾(有害)", "availability": "legacy_or_league_specific", "scope": "poe1"},
    "infamous": {"label": "恶名掉落限定", "availability": "league_or_drop_only", "scope": "poe1"},
    "breach_otherworldly": {"label": "裂隙/异界树", "availability": "league_or_drop_only", "scope": "poe1"},
    "breach_minion": {"label": "裂隙/召唤", "availability": "league_or_drop_only", "scope": "poe1"},
    "breach_caster": {"label": "裂隙/施法", "availability": "league_or_drop_only", "scope": "poe1"},
    "rotmother": {"label": "腐母金币限定", "availability": "league_or_drop_only", "scope": "poe1"},
    "graft_corrupted": {"label": "不稳定植入体", "availability": "league_or_drop_only", "scope": "poe1"},
}

MODS_VIEW_RE = re.compile(r"new\s+ModsView\s*\(\s*(\{.*?\})\s*\);", re.S)
TAG_RE = re.compile(r"<[^>]+>")
NUM_RANGE_RE = re.compile(r"\(\s*[+-]?\d+(?:\.\d+)?\s*[—–-]\s*[+-]?\d+(?:\.\d+)?\s*\)")
NUM_SINGLE_RE = re.compile(r"\d+(?:\.\d+)?")


def mod_text_template(text: str) -> str:
    t = NUM_RANGE_RE.sub("#", text or "")
    t = NUM_SINGLE_RE.sub("#", t)
    return re.sub(r"\s+", " ", t).strip()


def resolve_slot(gen_id: str, pool_key: str) -> str:
    if gen_id in GEN_TYPE_MAP:
        return GEN_TYPE_MAP[gen_id]
    if gen_id == "0" or not gen_id:
        if pool_key in ("socketable", "bonded", "enchant", "corrupted", "corruption_upgrade", "liquid"):
            return pool_key
        return "special"
    return f"type_{gen_id}"


def assign_groups_and_tiers(normalized_list: list[dict[str, Any]]) -> None:
    """Group mods by (slot, family, normalized_text_template) and assign T1..Tn within each distinct affix."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for mod in normalized_list:
        fam_key = ",".join(mod.get("families") or [])
        tmpl = mod_text_template(mod.get("text") or mod.get("name") or "")
        group_key = f"{fam_key}::{tmpl}" if fam_key else tmpl
        mod["group_key"] = group_key
        grouped[(mod["slot"], group_key)].append(mod)
    for group_mods in grouped.values():
        group_mods.sort(key=lambda x: (-x["ilvl"], -x["weight"], x["name"]))
        for idx, mod in enumerate(group_mods, 1):
            mod["tier"] = f"T{idx}"


def fetch_text(url: str) -> str:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=25) as resp:
                return resp.read().decode("utf-8", "replace")
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    raise RuntimeError(f"Failed to fetch {url}")


def strip_html(raw: Any) -> str:
    if raw is None:
        return ""
    text = TAG_RE.sub("", str(raw))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def infer_item_group(slug: str) -> str:
    if any(k in slug for k in NON_EQUIPMENT_KEYWORDS):
        return "endgame_misc"
    if any(k in slug for k in ("Jewel", "Ruby", "Emerald", "Sapphire", "Diamond")):
        return "jewel"
    if any(k in slug for k in ("Flask", "Charm", "Tinctures")):
        return "flask_charm"
    if any(k in slug for k in ("Amulet", "Ring", "Belt", "Trinket")):
        return "accessory"
    if any(k in slug for k in ("Body_Armours", "Helmets", "Gloves", "Boots", "Shields", "Bucklers", "Foci", "Quivers", "Runic_", "Bone_Spirit_Shield")):
        return "armour_offhand"
    return "weapon"


def list_item_classes(game: str, include_misc: bool = False) -> list[tuple[str, str, str]]:
    cfg = GAMES[game]
    url = f"https://{cfg['host']}/{cfg['locale']}/Modifiers"
    body = fetch_text(url)
    pairs = re.findall(r'href="(?:/(?:cn|tw|us)/)?([A-Za-z0-9_]+)#ModifiersCalc"[^>]*>([^<]+)<', body)
    seen: dict[str, tuple[str, str]] = {}
    for slug, label in pairs:
        if slug in seen:
            continue
        grp = infer_item_group(slug)
        if not include_misc and grp == "endgame_misc":
            continue
        seen[slug] = (html.unescape(label).strip(), grp)
    return [(slug, label, grp) for slug, (label, grp) in seen.items()]


def _parse_int(val: Any) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return 0


def normalize_item_class(
    game: str,
    version: str,
    slug: str,
    label: str,
    item_group: str,
) -> dict[str, Any]:
    cfg = GAMES[game]
    url = f"https://{cfg['host']}/{cfg['locale']}/{slug}"
    body = fetch_text(url)
    m = MODS_VIEW_RE.search(body)
    if not m:
        raise ValueError(f"ModsView JSON not found on {url}")
    raw = json.loads(m.group(1))

    pools_out: dict[str, list[dict[str, Any]]] = {}
    pool_counts: dict[str, dict[str, int]] = {}
    total_mods = 0
    obtainable_mods = 0
    zero_weight_normal = 0

    unreleased_set = _get_unreleased_classes(game, version)
    is_unreleased_class = slug in unreleased_set

    for pool_key, items in raw.items():
        if pool_key in ("baseitem", "config", "gen", "opt") or not isinstance(items, list) or not items:
            continue
        pmeta = POOL_META.get(pool_key, {"label": pool_key, "availability": "special_or_unknown", "scope": game})
        normalized_list: list[dict[str, Any]] = []
        pool_obtainable = 0
        all_normal_zero = pool_key == "normal" and all(_parse_int(e.get("DropChance", 0)) == 0 for e in items if isinstance(e, dict))

        for entry in items:
            if not isinstance(entry, dict):
                continue
            gen_id = str(entry.get("ModGenerationTypeID", ""))
            slot = resolve_slot(gen_id, pool_key)
            ilvl = _parse_int(entry.get("Level", 0))
            weight = _parse_int(entry.get("DropChance", 0))
            families = [str(f) for f in (entry.get("ModFamilyList") or []) if f]
            tags = [str(t) for t in (entry.get("fossil_no") or []) if t]
            exclude_tags = sorted({str(t) for t in (entry.get("spawn_no") or []) if str(t).startswith("no_")})
            text = strip_html(entry.get("str") or entry.get("StatsStr") or "")
            if game == "poe2" and slug == "Amulets" and pool_key == "bloodmark" and text == "賦予技能：":
                text = "賦予技能：咒符之力"
            name = strip_html(entry.get("Name") or "")
            if not text and name:
                text = f"[{name} 占位词条]"

            if is_unreleased_class:
                availability = "unreleased_in_version"
                obtainable = False
            elif pool_key == "normal":
                if weight > 0:
                    availability = "obtainable_natural"
                    obtainable = True
                elif item_group == "flask_charm" and all_normal_zero:
                    availability = "obtainable_natural_unweighted"
                    obtainable = True
                else:
                    availability = "unobtainable_zero_weight"
                    obtainable = False
                    zero_weight_normal += 1
            else:
                availability = pmeta["availability"]
                obtainable = availability not in ("legacy_or_league_specific", "unobtainable_zero_weight")

            if obtainable:
                pool_obtainable += 1
                obtainable_mods += 1
            total_mods += 1

            mod_rec: dict[str, Any] = {
                "name": name,
                "slot": slot,
                "ilvl": ilvl,
                "weight": weight,
                "families": families,
                "tags": tags,
                "text": text,
                "availability": availability,
                "obtainable": obtainable,
            }
            if exclude_tags:
                mod_rec["exclude_tags"] = exclude_tags
            normalized_list.append(mod_rec)

        assign_groups_and_tiers(normalized_list)

        pools_out[pool_key] = normalized_list
        pool_counts[pool_key] = {
            "label": pmeta["label"],
            "availability": "unreleased_in_version" if is_unreleased_class else pmeta["availability"],
            "total": len(normalized_list),
            "obtainable": pool_obtainable,
        }

    normal_obtainable = pool_counts.get("normal", {}).get("obtainable", 0)
    if is_unreleased_class:
        class_availability = "unreleased_in_version"
    elif normal_obtainable > 0:
        class_availability = "active"
    elif total_mods > 0:
        class_availability = "special_or_unreleased"
    else:
        class_availability = "empty_or_unreleased"

    result: dict[str, Any] = {
        "game": game,
        "version": version,
        "item_class": slug,
        "label": label,
        "item_group": item_group,
        "class_availability": class_availability,
        "source": f"{url}#ModifiersCalc",
        "retrieved": dt.date.today().isoformat(),
        "counts": {
            "total_mods": total_mods,
            "obtainable_mods": obtainable_mods,
            "normal_obtainable": normal_obtainable,
            "zero_weight_normal": zero_weight_normal,
            "pools": len(pools_out),
        },
        "pool_summary": pool_counts,
        "pools": pools_out,
    }
    if (game, slug) in BASE_PROFILES:
        result["base_profiles"] = BASE_PROFILES[(game, slug)]
    if (game, slug) in SPECIAL_BASE_NOTES:
        result["special_bases"] = SPECIAL_BASE_NOTES[(game, slug)]
    return result


def archive_old_mods_if_needed(
    game: str,
    old_version: str,
    new_version: str,
    prev_classes: dict[str, dict[str, Any]],
    curr_classes: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if not prev_classes:
        return None
    added = sorted(set(curr_classes) - set(prev_classes))
    removed = sorted(set(prev_classes) - set(curr_classes))
    changed = sorted(
        k for k in set(curr_classes) & set(prev_classes)
        if prev_classes[k].get("sha256") != curr_classes[k].get("sha256")
    )
    if old_version == new_version and not (added or removed or changed):
        return None

    old_dir = sanitize_version(old_version)
    new_dir = sanitize_version(new_version)
    diff_rel = f"archive/{game}/{old_dir}/diff-mods-{old_dir}-to-{new_dir}.json"
    report = {
        "kind": "mods",
        "game": game,
        "from_version": old_version,
        "to_version": new_version,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "counts": {
            "previous_classes": len(prev_classes),
            "current_classes": len(curr_classes),
            "added_classes": len(added),
            "removed_classes": len(removed),
            "changed_classes": len(changed),
        },
        "added_classes": added,
        "removed_classes": removed,
        "changed_classes": [
            {
                "item_class": k,
                "prev_total": prev_classes[k].get("total_mods", 0),
                "curr_total": curr_classes[k].get("total_mods", 0),
                "prev_obtainable": prev_classes[k].get("obtainable_mods", 0),
                "curr_obtainable": curr_classes[k].get("obtainable_mods", 0),
            }
            for k in changed
        ],
    }
    write_atomically(ROOT / diff_rel, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    # Copy removed or changed previous class JSON files into archive/<game>/<old_version>/mods/
    for k in removed + changed:
        old_path = ROOT / prev_classes[k]["path"]
        if old_path.is_file():
            arch_target = ROOT / f"archive/{game}/{old_dir}/mods/{k}.json"
            if not arch_target.is_file():
                write_atomically(arch_target, old_path.read_bytes())

    manifest = load_manifest(ROOT)
    rec = {
        "kind": "mods",
        "game": game,
        "from_version": old_version,
        "to_version": new_version,
        "date": dt.date.today().isoformat(),
        "diff": diff_rel,
        "counts": report["counts"],
    }
    archives = [
        item for item in manifest.get("archives", [])
        if not (
            item.get("kind") == "mods"
            and item.get("game") == game
            and item.get("from_version") == old_version
            and item.get("to_version") == new_version
            and item.get("date") == rec["date"]
        )
    ]
    archives.append(rec)
    manifest["archives"] = archives
    save_manifest(manifest, ROOT)
    return rec


def reprocess_local_mods(existing_index: dict[str, Any], games: list[str]) -> int:
    """Re-normalize slots, group_key, tiers, empty texts, and base_profiles offline for all local mod JSONs."""
    slot_fix_map = {
        "type_24": "scourge_upside",
        "type_25": "scourge_downside",
        "type_28": "searing_implicit",
        "type_29": "eater_implicit",
    }
    updated_files = 0
    for game in games:
        gdata = existing_index.get("games", {}).get(game)
        if not gdata:
            continue
        for row in gdata.get("classes", []):
            p = ROOT / row["path"]
            if not p.is_file():
                continue
            payload = json.loads(p.read_text(encoding="utf-8"))
            slug = payload.get("item_class") or row["item_class"]
            for pk, mlist in (payload.get("pools") or {}).items():
                for m in mlist:
                    sl = m.get("slot") or ""
                    if sl in slot_fix_map:
                        m["slot"] = slot_fix_map[sl]
                    elif sl == "type_0" or not sl:
                        m["slot"] = resolve_slot("0", pk)
                    if not (m.get("text") or "").strip() and m.get("name"):
                        m["text"] = f"[{m['name']} 占位词条]"
                assign_groups_and_tiers(mlist)
            if (game, slug) in BASE_PROFILES:
                payload["base_profiles"] = BASE_PROFILES[(game, slug)]
                row["has_base_profiles"] = True
            else:
                payload.pop("base_profiles", None)
                row.pop("has_base_profiles", None)
            if (game, slug) in SPECIAL_BASE_NOTES:
                payload["special_bases"] = SPECIAL_BASE_NOTES[(game, slug)]
                row["has_special_bases"] = True
            else:
                payload.pop("special_bases", None)
                row.pop("has_special_bases", None)
            encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            write_atomically(p, encoded)
            row["bytes"] = len(encoded)
            row["sha256"] = hashlib.sha256(encoded).hexdigest()
            updated_files += 1
    existing_index["updated"] = dt.date.today().isoformat()
    write_atomically(MODS_ROOT / "index.json", (json.dumps(existing_index, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(f"Reprocessed {updated_files} local modifier class files offline.", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", nargs="+", choices=("poe1", "poe2"), default=["poe1", "poe2"])
    parser.add_argument("--poe1-version", help="Override target PoE1 version (default from versions.json)")
    parser.add_argument("--poe2-version", help="Override target PoE2 version (default from versions.json)")
    parser.add_argument("--include-misc", action="store_true", help="Also fetch non-equipment relics/tablets/heist gear")
    parser.add_argument("--only-classes", nargs="+", help="Only fetch and update specific item_class slugs (keeps others from index)")
    parser.add_argument("--reprocess-local", action="store_true", help="Recompute slots, group_key, tiers, and base_profiles offline")
    parser.add_argument("--verify-local", action="store_true", help="Verify local mods JSON files against mods/index.json")
    args = parser.parse_args()

    index_path = MODS_ROOT / "index.json"
    existing_index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"games": {}}

    if args.reprocess_local:
        return reprocess_local_mods(existing_index, args.games)

    if args.verify_local:
        failures = []
        total = 0
        checked_mods = 0
        for g, gdata in existing_index.get("games", {}).items():
            for row in gdata.get("classes", []):
                total += 1
                p = ROOT / row["path"]
                if not p.is_file():
                    failures.append(f"{row['path']}: missing")
                    continue
                raw = p.read_bytes()
                if hashlib.sha256(raw).hexdigest() != row.get("sha256"):
                    failures.append(f"{row['path']}: sha256 mismatch")
                    continue
                payload = json.loads(raw.decode("utf-8"))
                slug = payload.get("item_class") or row["item_class"]
                for pk, mlist in (payload.get("pools") or {}).items():
                    by_gk: dict[tuple[str, str], set[str]] = defaultdict(set)
                    for m in mlist:
                        checked_mods += 1
                        sl = m.get("slot") or ""
                        if sl.startswith("type_") or sl == "other" or not sl:
                            failures.append(f"{row['path']} [{pk}]: unmapped slot '{sl}'")
                            break
                        txt = (m.get("text") or "").strip()
                        if not txt:
                            failures.append(f"{row['path']} [{pk}]: empty mod text")
                            break
                        gk = m.get("group_key")
                        if not gk:
                            failures.append(f"{row['path']} [{pk}]: missing group_key")
                            break
                        by_gk[(sl, gk)].add(mod_text_template(txt))
                    for (sl, gk), tmpls in by_gk.items():
                        if len(tmpls) > 1:
                            failures.append(f"{row['path']} [{pk}/{sl}]: group_key collision on {gk}")
                            break
                if (g, slug) in BASE_PROFILES:
                    bps = payload.get("base_profiles") or []
                    if len(bps) != len(BASE_PROFILES[(g, slug)]):
                        failures.append(f"{row['path']}: base_profiles count mismatch")
                    has_ex = any(
                        m.get("exclude_tags")
                        for mlist in (payload.get("pools") or {}).values()
                        for m in mlist
                    )
                    if not has_ex:
                        failures.append(f"{row['path']}: missing exclude_tags for base_profiles class")
        if not total or not checked_mods:
            print("NEEDS_SYNC: no local modifier data")
            return 2
        for f in failures[:20]:
            print(f)
        print(f"Verified {total - len(failures)}/{total} local modifier class files ({checked_mods} mods, integrity OK={not failures})")
        return 1 if failures else 0

    versions = load_versions(ROOT)
    old_versions = {g: versions.get(g, {}).get("version", "") for g in ("poe1", "poe2")}
    new_versions = {
        "poe1": args.poe1_version or old_versions.get("poe1", "3.30"),
        "poe2": args.poe2_version or old_versions.get("poe2", "1.0.0"),
    }

    failures: list[str] = []
    for game in args.games:
        ver = new_versions[game]
        classes = list_item_classes(game, include_misc=args.include_misc)
        only_set = set(args.only_classes or [])
        if only_set:
            classes = [c for c in classes if c[0] in only_set]
        print(f"[{game} v{ver}] Discovered {len(classes)} equipment modifier classes", flush=True)

        prev_rows = {
            r["item_class"]: r
            for r in existing_index.get("games", {}).get(game, {}).get("classes", [])
        }
        curr_rows: dict[str, dict[str, Any]] = dict(prev_rows) if only_set else {}

        def _fetch_one(spec: tuple[str, str, str]) -> tuple[str, dict[str, Any] | None, str]:
            slug, label, grp = spec
            try:
                payload = normalize_item_class(game, ver, slug, label, grp)
                return slug, payload, ""
            except Exception as exc:
                return slug, None, str(exc)

        with ThreadPoolExecutor(max_workers=6) as pool:
            for done, (slug, payload, err) in enumerate(pool.map(_fetch_one, classes), 1):
                if err or payload is None:
                    failures.append(f"{game}/{slug}: {err}")
                    print(f"  [ERR] {game}/{slug}: {err}", flush=True)
                    if slug in prev_rows:
                        curr_rows[slug] = prev_rows[slug]
                    continue
                rel_path = f"mods/{game}/{slug}.json"
                encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                write_atomically(ROOT / rel_path, encoded)
                c = payload["counts"]
                curr_rows[slug] = {
                    "item_class": slug,
                    "label": payload["label"],
                    "item_group": payload["item_group"],
                    "class_availability": payload["class_availability"],
                    "path": rel_path,
                    "source": payload["source"],
                    "version": ver,
                    "retrieved": payload["retrieved"],
                    "total_mods": c["total_mods"],
                    "obtainable_mods": c["obtainable_mods"],
                    "normal_obtainable": c["normal_obtainable"],
                    "zero_weight_normal": c["zero_weight_normal"],
                    "pools": payload["pool_summary"],
                    "bytes": len(encoded),
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                }
                if payload.get("base_profiles"):
                    curr_rows[slug]["has_base_profiles"] = True
                if done % 15 == 0 or done == len(classes):
                    print(f"  [{game}] {done}/{len(classes)} classes processed", flush=True)

        # Keep previously known classes that disappeared upstream as archived instead of deleting.
        for slug, prev in prev_rows.items():
            if slug not in curr_rows:
                curr_rows[slug] = {**prev, "class_availability": "archived_removed", "removed_in": ver}

        arch_rec = archive_old_mods_if_needed(game, old_versions.get(game) or ver, ver, prev_rows, curr_rows)
        if arch_rec:
            print(f"  [{game}] Mods archive diff saved: {arch_rec['diff']}", flush=True)

        sorted_classes = sorted(curr_rows.values(), key=lambda x: (x["item_group"], x["item_class"]))
        existing_index.setdefault("games", {})[game] = {
            "version": ver,
            "league": versions.get(game, {}).get("league", ""),
            "updated": dt.date.today().isoformat(),
            "class_count": len(sorted_classes),
            "active_class_count": sum(1 for c in sorted_classes if c["class_availability"] == "active"),
            "total_mods": sum(c["total_mods"] for c in sorted_classes),
            "obtainable_mods": sum(c["obtainable_mods"] for c in sorted_classes),
            "zero_weight_normal": sum(c["zero_weight_normal"] for c in sorted_classes),
            "classes": sorted_classes,
        }
        versions.setdefault(game, {})["version"] = ver
        versions[game]["updated"] = dt.date.today().isoformat()

    existing_index["updated"] = dt.date.today().isoformat()
    write_atomically(index_path, (json.dumps(existing_index, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    save_versions(versions, ROOT)

    for g in args.games:
        gd = existing_index["games"][g]
        print(
            f"Summary {g} v{gd['version']}: classes={gd['class_count']} "
            f"(active={gd['active_class_count']}), total_mods={gd['total_mods']}, "
            f"obtainable={gd['obtainable_mods']}, zero_weight_normal={gd['zero_weight_normal']}",
            flush=True,
        )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
