#!/usr/bin/env python3
"""
PoE2 三语全量底座同步脚本（第一层：大版本全量同步）
从 poe2db.tw/{tw,cn,us} 拉取全量暗金、技能/精魂/辅助宝石、核心天赋、显著天赋、升华天赋，
关联本地 poe-knowledge/icon-index.json 图标与 poe-knowledge/mods/ 词缀，
构建统一三语 SQLite + FTS5 知识库：poe-knowledge/kb/poe2_trilingual.db。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import html as html_lib
import inspect
import json
import re
import sqlite3
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KB_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = KB_DIR.parent
WORKSPACE_ROOT = KNOWLEDGE_DIR.parent
DB_PATH = KB_DIR / "poe2_trilingual.db"
VERSIONS_PATH = KNOWLEDGE_DIR / "versions.json"
ICON_INDEX_PATH = KNOWLEDGE_DIR / "icon-index.json"
MODS_INDEX_PATH = KNOWLEDGE_DIR / "mods" / "index.json"

LANGS = ("tw", "cn", "us")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

PAGES = {
    "unique": "Unique_item",
    "skill": "Skill_Gems",
    "spirit": "Spirit_Gems",
    "support": "Support_Gems",
    "keystone": "Keystone",
    "notable": "Notable",
    "ascendancy": "Ascendancy_class",
}


def load_active_version() -> str:
    try:
        data = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
        return str((data.get("poe2") or {}).get("version") or "1.0.0")
    except Exception:
        return "1.0.0"


def clean_html_text(fragment: str) -> str:
    if not fragment:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    s = re.sub(r"</(?:div|p|li|tr)>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in s.split("\n")]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def fetch_page(lang: str, page_slug: str, retries: int = 2, timeout: float = 25.0) -> str:
    url = f"https://poe2db.tw/{lang}/{page_slug}"
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"抓取失败 {url}: {last_err}")


def extract_slug_from_href(href: str) -> str:
    if not href:
        return ""
    href = html_lib.unescape(href).strip()
    href = re.sub(r"^https?://[^/]+", "", href)
    href = re.sub(r"^/(?:tw|cn|us)/", "", href)
    href = href.split("?")[0].split("#")[0].strip("/")
    return urllib.parse.unquote(href)


def split_flex_cards(page_html: str) -> list[str]:
    marker = '<div class="d-flex border-top rounded">'
    parts = page_html.split(marker)
    if len(parts) <= 1:
        return []
    cards: list[str] = []
    for chunk in parts[1:]:
        # Trim strictly at next column/section boundary (keep closing </div> of the card itself)
        end_idx = len(chunk)
        for stop in ('<div class="col">', '<div class="card ', '</tbody>', '</table>'):
            pos = chunk.find(stop)
            if 0 < pos < end_idx:
                end_idx = pos
        cards.append(chunk[:end_idx])
    return cards


def complete_cultivated_locales(items, details):
    """Fill missing localized variants only with corroborated, same-patch detail rows."""
    languages = ("tw", "cn", "en")
    if not isinstance(details, dict) or not all(isinstance(details.get(k), dict) for k in languages):
        return
    pools = [details[lang].get("cultivated_mods") for lang in languages]
    if not all(isinstance(p, list) and p and all(isinstance(v, str) and v.strip() for v in p) for p in pools):
        return
    if len({len(p) for p in pools}) != 1 or not any("Cultivated" in i.get("tags", "") for i in items):
        return
    headers = ("[瓦爾栽培 / Cultivated 變體詞池]", "[瓦尔栽培 / Cultivated 变体词池]", "[Vaal Cultivated Variant Pool]")
    marker = "=== [賦予技能詳情 / Granted Skill Details] ==="
    for item, pool, header, tag in zip(items, pools, headers, ("瓦爾栽培, Cultivated", "瓦尔栽培, Cultivated", "Cultivated")):
        if not item or "Cultivated" in item.get("tags", ""):
            continue
        body, sep, tail = item.get("mods", "").partition(marker)
        if header not in body:
            body = "\n".join([body.rstrip(), header, *pool]).strip() + ("\n" if sep else "")
        item["mods"] = body + sep + tail
        item["tags"] = (item.get("tags", "") + ", " + tag).strip(", ")


def parse_uniques(page_html: str, lang: str = "tw") -> dict[str, dict[str, Any]]:
    cult_header = {
        "tw": "[瓦爾栽培 / Cultivated 變體詞池]",
        "cn": "[瓦尔栽培 / Cultivated 变体词池]",
        "us": "[Vaal Cultivated Variant Pool]",
    }.get(lang, "[Cultivated Variant Pool]")

    items: dict[str, dict[str, Any]] = {}
    for card in split_flex_cards(page_html):
        m_link = re.search(r'<a[^>]*class="[^"]*UniqueItem[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)
        if not m_link:
            continue
        slug = extract_slug_from_href(m_link.group(1))
        if not slug:
            continue
        m_name = re.search(r'<span class="uniqueName">(.*?)</span>', card, re.S)
        m_base = re.search(r'<span class="uniqueTypeLine">(.*?)</span>', card, re.S)
        name = clean_html_text(m_name.group(1)) if m_name else clean_html_text(m_link.group(2))
        base = clean_html_text(m_base.group(1)) if m_base else ""

        m_img = re.search(r'<img[^>]*src="([^"]+)"', card)
        icon_url = html_lib.unescape(m_img.group(1)) if m_img else ""

        # Category div right after the title div
        m_cat = re.search(r'</a></div>\s*<div>([^<]+)</div>', card)
        sub_type = clean_html_text(m_cat.group(1)) if m_cat else ""

        m_req = re.search(r'<div class="requirements">(.*?)</div>', card, re.S)
        req_text = clean_html_text(m_req.group(1)) if m_req else ""

        mods: list[str] = []
        for cls in ("implicitMod", "explicitMod", "enchantMod", "fracturedMod", "desecratedMod"):
            for m_mod in re.finditer(rf'<div class="{cls}"[^>]*>(.*?)</div>', card, re.S):
                txt = clean_html_text(m_mod.group(1))
                if txt and txt not in mods:
                    mods.append(txt)
        # Also parse Vaal Cultivated / mutatedMod blocks (<div class="poe2 mutatedMod"><div>...</div></div>)
        for m_mut in re.finditer(r'<div class="[^"]*mutatedMod[^"]*"[^>]*>\s*<div>(.*?)</div>', card, re.S):
            txt = clean_html_text(m_mut.group(1))
            if txt and txt not in mods:
                mods.append(txt)

        if slug not in items:
            items[slug] = {
                "slug": slug,
                "name": name,
                "base": base,
                "sub_type": sub_type,
                "tags": sub_type,
                "req": req_text,
                "mods": "\n".join(mods),
                "icon_url": icon_url,
            }
        else:
            # Merge 2nd card (Vaal Cultivated / variant pool) instead of overwriting!
            existing = items[slug]
            existing_lines = [ln.strip() for ln in existing["mods"].split("\n") if ln.strip()]
            new_only = [m for m in mods if m not in existing_lines]
            if new_only:
                merged = existing["mods"].rstrip()
                if merged:
                    merged += f"\n{cult_header}\n" + "\n".join(new_only)
                else:
                    merged = f"{cult_header}\n" + "\n".join(new_only)
                existing["mods"] = merged
                tag_add = "瓦爾栽培, Cultivated" if lang == "tw" else ("瓦尔栽培, Cultivated" if lang == "cn" else "Cultivated")
                if "Cultivated" not in existing["tags"]:
                    existing["tags"] = f"{existing['tags']}, {tag_add}".strip(", ")
            # Backfill base/req/sub_type if the 1st card happened to be the variant card
            if not existing["base"] and base:
                existing["base"] = base
            if not existing["req"] and req_text:
                existing["req"] = req_text
            if not existing["sub_type"] and sub_type:
                existing["sub_type"] = sub_type
    return items


GEM_LINK_CLASS_RE = r"(?:gem_[a-z]+|gemitem)"
DNT_SLUG_RE = re.compile(r"(?:^|[_-])(?:dnt|unused)(?:$|[_-])", re.I)
DNT_NAME_RE = re.compile(r"\[(?:dnt|unused)[^\]]*\]", re.I)


def is_dnt_or_unused(slug: str, name: str = "") -> bool:
    s = (slug or "").strip()
    n = (name or "").strip()
    return bool(DNT_SLUG_RE.search(s) or DNT_NAME_RE.search(n))


def extract_gemcutting_slugs(page_html: str, pane_id: str, stop_id: str) -> set[str]:
    m_pane = re.search(rf'id="{re.escape(pane_id)}".*?(?=id="{re.escape(stop_id)}"|$)', page_html, re.S)
    if not m_pane:
        return set()
    slugs = {
        extract_slug_from_href(h)
        for h in re.findall(rf'<a[^>]*class="{GEM_LINK_CLASS_RE}"[^>]*href="([^"]+)"', m_pane.group(0))
    }
    return {s for s in slugs if s and not is_dnt_or_unused(s)}


def parse_gems_cards(page_html: str) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for card in split_flex_cards(page_html):
        m_link = re.search(rf'<a[^>]*class="({GEM_LINK_CLASS_RE})"[^>]*href="([^"]+)"[^>]*>([^<]+(?:<[^>]+>[^<]*)*?)</a>', card, re.S)
        # Prefer the text link inside flex-grow-1
        grow_idx = card.find('flex-grow-1')
        body = card[grow_idx:] if grow_idx >= 0 else card
        m_title = re.search(rf'<a[^>]*class="({GEM_LINK_CLASS_RE})"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', body, re.S)
        if not m_title:
            m_title = m_link
        if not m_title:
            continue
        gem_color = m_title.group(1)
        slug = extract_slug_from_href(m_title.group(2))
        name = clean_html_text(m_title.group(3))
        if not slug or not name:
            continue

        m_img = re.search(r'<img[^>]*src="([^"]+)"', card)
        icon_url = html_lib.unescape(m_img.group(1)) if m_img else ""

        m_tags = re.search(r'<div class="default">(.*?)</div>', body, re.S)
        tags_text = clean_html_text(m_tags.group(1)) if m_tags else ""

        # Description is everything after the tags div (or title div)
        desc_src = body[m_tags.end():] if m_tags else body[m_title.end():]
        desc_text = clean_html_text(desc_src)

        if slug not in items or len(desc_text) > len(items[slug]["mods"]):
            items[slug] = {
                "slug": slug,
                "name": name,
                "base": "",
                "sub_type": gem_color,
                "tags": tags_text,
                "req": "",
                "mods": desc_text,
                "icon_url": icon_url,
            }
    return items


def parse_spirit_table(page_html: str) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for m_tr in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", page_html, re.S):
        tr = m_tr.group(1)
        m_img = re.search(r'<img[^>]*src="([^"]+)"', tr)
        icon_url = html_lib.unescape(m_img.group(1)) if m_img else ""
        m_tags = re.search(r'<div class="gem_tags[^"]*">(.*?)</div>', tr, re.S)
        tags_text = clean_html_text(m_tags.group(1)) if m_tags else ""

        for m_title in re.finditer(rf'<a[^>]*class="({GEM_LINK_CLASS_RE})"[^>]*href="([^"]+)"[^>]*>([^<]+)</a>', tr):
            gem_color = m_title.group(1)
            slug = extract_slug_from_href(m_title.group(2))
            name = clean_html_text(m_title.group(3))
            if not slug or not name:
                continue
            rest = tr[m_tags.end():] if m_tags else tr[m_title.end():]
            desc_text = clean_html_text(rest)
            if slug not in items or len(desc_text) > len(items[slug]["mods"]):
                items[slug] = {
                    "slug": slug,
                    "name": name,
                    "base": "",
                    "sub_type": gem_color,
                    "tags": tags_text,
                    "req": "",
                    "mods": desc_text,
                    "icon_url": icon_url,
                }
    return items


def parse_passives(page_html: str, is_ascendancy: bool = False) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for card in split_flex_cards(page_html):
        if "PassiveSkills" not in card and "passive-icon-container" not in card:
            continue
        m_title = re.search(r'<a[^>]*class="PassiveSkills"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', card, re.S)
        if not m_title:
            continue
        slug = extract_slug_from_href(m_title.group(1))
        name = clean_html_text(m_title.group(2))
        if not slug or not name:
            continue

        m_img = re.search(r'<img[^>]*src="([^"]+)"', card)
        icon_url = html_lib.unescape(m_img.group(1)) if m_img else ""

        asc_name = ""
        cls_name = ""
        if is_ascendancy:
            props = re.findall(r'<div class="property">(.*?)</div>', card, re.S)
            for p in props:
                ptxt = clean_html_text(p)
                if ":" in ptxt:
                    k, v = ptxt.split(":", 1)
                    k_l = k.strip().lower()
                    if k_l in ("昇華", "升华", "ascendancy"):
                        asc_name = v.strip()
                    elif k_l in ("角色", "class", "character"):
                        cls_name = v.strip()

        mods: list[str] = []
        for m_mod in re.finditer(r'<div class="(?:implicitMod|explicitMod|stat)"[^>]*>(.*?)</div>', card, re.S):
            txt = clean_html_text(m_mod.group(1))
            if txt:
                mods.append(txt)

        if not mods:
            # Fallback: text after title div
            after = card[m_title.end():]
            after = re.sub(r'<div class="property">.*?</div>', "", after, flags=re.S)
            txt = clean_html_text(after)
            if txt:
                mods.append(txt)

        base_str = f"{asc_name} ({cls_name})" if (asc_name and cls_name) else (asc_name or cls_name)
        items[slug] = {
            "slug": slug,
            "name": name,
            "base": base_str,
            "sub_type": asc_name or ("ascendancy" if is_ascendancy else ""),
            "tags": ", ".join([x for x in (asc_name, cls_name) if x]),
            "req": "",
            "mods": "\n".join(mods),
            "icon_url": icon_url,
        }
    return items


def load_local_icon_map() -> dict[str, str]:
    """Map normalized slug -> relative local icon path under poe-knowledge/."""
    icon_map: dict[str, str] = {}
    if not ICON_INDEX_PATH.exists():
        return icon_map
    try:
        entries = json.loads(ICON_INDEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return icon_map
    for e in entries:
        if e.get("game") != "poe2":
            continue
        if e.get("status") == "archived":
            continue
        rel = str(e.get("path") or "").replace("\\", "/").lstrip("/")
        if not rel:
            continue
        # Check entry URL slug
        entry_url = str(e.get("entry") or "")
        slug = extract_slug_from_href(entry_url)
        if slug:
            icon_map[slug.lower()] = f"poe-knowledge/{rel}"
        eid = str(e.get("id") or "").strip().lower()
        if eid:
            icon_map[eid] = f"poe-knowledge/{rel}"
            icon_map[eid.replace("-", "_")] = f"poe-knowledge/{rel}"
        for name_val in (e.get("names") or {}).values():
            if name_val:
                icon_map[str(name_val).strip().lower()] = f"poe-knowledge/{rel}"
    return icon_map


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS entities (
            entity_type TEXT NOT NULL,
            slug TEXT NOT NULL,
            sub_type TEXT DEFAULT '',
            name_tw TEXT DEFAULT '',
            name_cn TEXT DEFAULT '',
            name_en TEXT DEFAULT '',
            base_tw TEXT DEFAULT '',
            base_cn TEXT DEFAULT '',
            base_en TEXT DEFAULT '',
            tags_tw TEXT DEFAULT '',
            tags_cn TEXT DEFAULT '',
            tags_en TEXT DEFAULT '',
            req_tw TEXT DEFAULT '',
            req_cn TEXT DEFAULT '',
            req_en TEXT DEFAULT '',
            mods_tw TEXT DEFAULT '',
            mods_cn TEXT DEFAULT '',
            mods_en TEXT DEFAULT '',
            detail_json TEXT DEFAULT '',
            icon_local TEXT DEFAULT '',
            icon_url TEXT DEFAULT '',
            source_url_tw TEXT DEFAULT '',
            source_url_cn TEXT DEFAULT '',
            source_url_en TEXT DEFAULT '',
            patch_version TEXT DEFAULT '',
            detail_fetched_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            PRIMARY KEY (entity_type, slug)
        );

        CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type);
        CREATE INDEX IF NOT EXISTS idx_entities_slug ON entities(slug);
        CREATE INDEX IF NOT EXISTS idx_entities_version ON entities(patch_version);

        CREATE TABLE IF NOT EXISTS local_mods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_slug TEXT NOT NULL,
            slot_name_cn TEXT DEFAULT '',
            slot_name_en TEXT DEFAULT '',
            mod_group TEXT DEFAULT '',
            generation TEXT DEFAULT '',
            mod_text_tw TEXT DEFAULT '',
            mod_text_cn TEXT DEFAULT '',
            mod_text_en TEXT DEFAULT '',
            tier_summary TEXT DEFAULT '',
            tags TEXT DEFAULT '',
            patch_version TEXT DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_local_mods_slot ON local_mods(slot_slug);
        """
    )


def rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS entities_fts")
    conn.execute(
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
    conn.execute(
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


def load_local_mods_into_db(conn: sqlite3.Connection, version: str) -> int:
    """Index existing poe-knowledge/mods/poe2/*.json into local_mods table."""
    conn.execute("DELETE FROM local_mods")
    mods_dir = KNOWLEDGE_DIR / "mods" / "poe2"
    if not mods_dir.exists():
        return 0
    rows_to_insert: list[tuple[Any, ...]] = []
    for jf in sorted(mods_dir.glob("*.json")):
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        slot_slug = jf.stem
        slot_cn = str(data.get("name_zh") or data.get("label") or data.get("title") or slot_slug)
        slot_en = str(data.get("name_en") or slot_slug)
        # Support both pools/groups structure or flat mods list
        pools = data.get("pools") or data.get("sections") or []
        if isinstance(pools, dict):
            pools = [{"name": k, "mods": v} for k, v in pools.items()]
        if not pools and isinstance(data.get("mods"), list):
            pools = [{"name": "mods", "mods": data["mods"]}]
        for pool in pools:
            gen = str(pool.get("name") or pool.get("type") or "")
            mod_list = pool.get("mods") or pool.get("items") or pool.get("entries") or []
            if not isinstance(mod_list, list):
                continue
            for m in mod_list:
                if not isinstance(m, dict):
                    continue
                txt_cn = str(m.get("text_zh") or m.get("zh") or m.get("name_zh") or m.get("stat_zh") or m.get("text") or "")
                txt_tw = str(m.get("text_tw") or m.get("zh_TW") or txt_cn)
                txt_en = str(m.get("text_en") or m.get("en") or m.get("stat_en") or "")
                if not (txt_cn or txt_en):
                    continue
                grp = str(m.get("group") or m.get("mod_group") or m.get("group_key") or "")
                tags = m.get("tags") or ""
                if isinstance(tags, list):
                    tags = ", ".join(str(t) for t in tags)
                tiers = m.get("tiers") or []
                tier_sum = f"T1-T{len(tiers)}" if isinstance(tiers, list) and tiers else str(m.get("tier") or "")
                rows_to_insert.append((
                    slot_slug, slot_cn, slot_en, grp, gen,
                    txt_tw, txt_cn, txt_en, tier_sum, str(tags), version,
                ))
    if rows_to_insert:
        conn.executemany(
            """
            INSERT INTO local_mods (
                slot_slug, slot_name_cn, slot_name_en, mod_group, generation,
                mod_text_tw, mod_text_cn, mod_text_en, tier_summary, tags, patch_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows_to_insert,
        )
    return len(rows_to_insert)


def _append_source_tag(tags: str, label: str) -> str:
    parts = [p.strip() for p in (tags or "").split(",") if p.strip()]
    if label not in parts:
        parts.append(label)
    return ", ".join(parts)


def _compute_db_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for etype, cnt in conn.execute("SELECT entity_type, COUNT(*) FROM entities GROUP BY entity_type ORDER BY entity_type"):
        counts[str(etype)] = int(cnt)
    counts["local_mods"] = int(conn.execute("SELECT COUNT(*) FROM local_mods").fetchone()[0])
    return counts


def refresh_local_links(version_override: str | None = None) -> dict[str, int]:
    """Re-index local_mods and icon_local in existing DB without re-fetching PoE2DB pages."""
    version = version_override or load_active_version()
    icon_map = load_local_icon_map()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    init_db(conn)
    updated_icons = 0
    for row in conn.execute("SELECT entity_type, slug, name_tw, name_cn, name_en, icon_local FROM entities"):
        new_icon = (
            icon_map.get(str(row["slug"]).lower())
            or icon_map.get(str(row["name_en"] or "").lower())
            or icon_map.get(str(row["name_tw"] or "").lower())
            or icon_map.get(str(row["name_cn"] or "").lower())
            or ""
        )
        if new_icon != (row["icon_local"] or ""):
            conn.execute(
                "UPDATE entities SET icon_local = ? WHERE entity_type = ? AND slug = ?",
                (new_icon, row["entity_type"], row["slug"]),
            )
            updated_icons += 1
    mod_count = load_local_mods_into_db(conn, version)
    sanitized_jewels = sanitize_unique_jewel_pools(conn)
    if sanitized_jewels or not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='entities_fts'").fetchone():
        rebuild_fts(conn)
    counts = _compute_db_counts(conn)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        ("counts_json", json.dumps(counts, ensure_ascii=False)),
    )
    conn.commit()
    conn.close()
    print(f"[sync_base] 本地索引刷新完成：更新图标关联 {updated_icons} 条，local_mods={mod_count}，净化重复天赋池珠宝={sanitized_jewels}", flush=True)
    return counts


def sync_all(selected_types: list[str] | None = None, version_override: str | None = None) -> dict[str, int]:
    version = version_override or load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    icon_map = load_local_icon_map()
    target_types = selected_types or list(PAGES.keys())
    is_full_sync = selected_types is None

    # Fetch all (entity_type, lang) pages concurrently
    jobs: list[tuple[str, str, str]] = [
        (etype, lang, PAGES[etype]) for etype in target_types for lang in LANGS
    ]
    raw_pages: dict[tuple[str, str], str] = {}
    t0 = time.time()
    print(f"[sync_base] PoE2 版本 {version}，准备拉取 {len(jobs)} 个三语全量页面…", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(fetch_page, lang, page_slug): (etype, lang)
            for etype, lang, page_slug in jobs
        }
        for fut in concurrent.futures.as_completed(future_map):
            etype, lang = future_map[fut]
            raw_pages[(etype, lang)] = fut.result()
            print(f"  ✓ {etype}/{lang} ({len(raw_pages[(etype, lang)]) // 1024} KB)", flush=True)

    # Extract official Gemcutting slug sets (active skills + spirit gems) so we can tag Gemcutting vs Granted
    gemcutting_skill_slugs: set[str] = set()
    gemcutting_spirit_slugs: set[str] = set()
    if ("skill", "us") in raw_pages:
        gemcutting_skill_slugs = extract_gemcutting_slugs(raw_pages[("skill", "us")], "SkillGemsGemcutting", "SkillGems")
    if ("spirit", "us") in raw_pages:
        gemcutting_spirit_slugs = extract_gemcutting_slugs(raw_pages[("spirit", "us")], "SpiritGemsGemcutting", "SpiritGems")
    gemcutting_all = gemcutting_skill_slugs | gemcutting_spirit_slugs

    conn = sqlite3.connect(str(DB_PATH))
    init_db(conn)

    # Preserve existing detail_json & detail_fetched_at if patch_version matches
    existing_details: dict[tuple[str, str], tuple[str, str]] = {}
    for row in conn.execute(
        "SELECT entity_type, slug, detail_json, detail_fetched_at FROM entities WHERE patch_version = ? AND detail_json != ''",
        (version,),
    ):
        existing_details[(row[0], row[1])] = (row[2], row[3])

    parsed_by_lang_cache: dict[str, set[str]] = {}
    spirit_parsed_langs: dict[str, dict[str, dict[str, Any]]] = {}
    excluded_dnt: list[dict[str, str]] = []

    def _build_row(etype: str, slug: str, d_tw: dict[str, Any], d_cn: dict[str, Any], d_en: dict[str, Any]) -> tuple[Any, ...]:
        det_json, det_at = existing_details.get((etype, slug), ("", ""))
        if etype == "unique" and det_json:
            try:
                cached_detail = json.loads(det_json)
            except json.JSONDecodeError:
                cached_detail = None
            complete_cultivated_locales((d_tw, d_cn, d_en), cached_detail)
        name_tw = d_tw.get("name") or d_cn.get("name") or d_en.get("name") or slug
        name_cn = d_cn.get("name") or d_tw.get("name") or d_en.get("name") or slug
        name_en = d_en.get("name") or slug.replace("_", " ")

        tags_tw = d_tw.get("tags", "")
        tags_cn = d_cn.get("tags", "")
        tags_en = d_en.get("tags", "")
        if etype in ("skill", "spirit") and gemcutting_all:
            is_gc = slug in gemcutting_all
            tags_tw = _append_source_tag(tags_tw, "寶石切割" if is_gc else "裝備/昇華賦予")
            tags_cn = _append_source_tag(tags_cn, "宝石切割" if is_gc else "装备/升华赋予")
            tags_en = _append_source_tag(tags_en, "Gemcutting" if is_gc else "Granted")

        icon_local = (
            icon_map.get(slug.lower())
            or icon_map.get(name_en.lower())
            or icon_map.get(name_tw.lower())
            or icon_map.get(name_cn.lower())
            or ""
        )
        icon_url = d_tw.get("icon_url") or d_en.get("icon_url") or d_cn.get("icon_url") or ""
        sub_type = d_tw.get("sub_type") or d_en.get("sub_type") or d_cn.get("sub_type") or ""
        return (
            etype,
            slug,
            sub_type,
            name_tw,
            name_cn,
            name_en,
            d_tw.get("base", ""),
            d_cn.get("base", ""),
            d_en.get("base", ""),
            tags_tw,
            tags_cn,
            tags_en,
            d_tw.get("req", ""),
            d_cn.get("req", ""),
            d_en.get("req", ""),
            d_tw.get("mods", ""),
            d_cn.get("mods", ""),
            d_en.get("mods", ""),
            det_json,
            icon_local,
            icon_url,
            f"https://poe2db.tw/tw/{urllib.parse.quote(slug)}",
            f"https://poe2db.tw/cn/{urllib.parse.quote(slug)}",
            f"https://poe2db.tw/us/{urllib.parse.quote(slug)}",
            version,
            det_at,
            now_iso,
        )

    for etype in target_types:
        parsed_by_lang: dict[str, dict[str, dict[str, Any]]] = {}
        for lang in LANGS:
            page_html = raw_pages[(etype, lang)]
            if etype == "unique":
                parsed_by_lang[lang] = parse_uniques(page_html, lang=lang)
            elif etype == "spirit":
                parsed_by_lang[lang] = parse_spirit_table(page_html)
            elif etype in ("skill", "support"):
                parsed_by_lang[lang] = parse_gems_cards(page_html)
            elif etype in ("keystone", "notable"):
                parsed_by_lang[lang] = parse_passives(page_html, is_ascendancy=False)
            elif etype == "ascendancy":
                parsed_by_lang[lang] = parse_passives(page_html, is_ascendancy=True)

        all_slugs = sorted(
            set(parsed_by_lang["tw"].keys())
            | set(parsed_by_lang["cn"].keys())
            | set(parsed_by_lang["us"].keys())
        )
        if etype == "spirit":
            extra_slugs = {
                extract_slug_from_href(h)
                for h in re.findall(rf'<a[^>]*class="{GEM_LINK_CLASS_RE}"[^>]*href="([^"]+)"', raw_pages[("spirit", "us")])
            }
            spirit_slugs_clean = {s for s in (set(all_slugs) | extra_slugs) if s and not is_dnt_or_unused(s)}
            parsed_by_lang_cache["spirit"] = spirit_slugs_clean
            spirit_parsed_langs = parsed_by_lang
            if "skill" in target_types:
                continue

        conn.execute("DELETE FROM entities WHERE entity_type = ?", (etype,))

        rows: list[tuple[Any, ...]] = []
        for slug in all_slugs:
            d_tw = parsed_by_lang["tw"].get(slug) or {}
            d_cn = parsed_by_lang["cn"].get(slug) or {}
            d_en = parsed_by_lang["us"].get(slug) or {}
            name_en = d_en.get("name") or slug.replace("_", " ")
            name_tw = d_tw.get("name") or d_cn.get("name") or name_en
            if is_dnt_or_unused(slug, name_en) or is_dnt_or_unused(slug, name_tw):
                excluded_dnt.append({"entity_type": etype, "slug": slug, "name_en": name_en, "name_tw": name_tw})
                continue
            rows.append(_build_row(etype, slug, d_tw, d_cn, d_en))

        conn.executemany(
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
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    # Promote spirit gems from Skill_Gems using Spirit_Gems slug set (clean card descriptions, zero duplicate rows)
    if "spirit" in target_types:
        spirit_slugs = set(parsed_by_lang_cache.get("spirit", set()))
        if "skill" in target_types and spirit_slugs:
            conn.execute("DELETE FROM entities WHERE entity_type = 'spirit'")
            placeholders = ",".join("?" for _ in spirit_slugs)
            conn.execute(
                f"UPDATE entities SET entity_type = 'spirit' WHERE entity_type = 'skill' AND slug IN ({placeholders})",
                tuple(spirit_slugs),
            )
            # Insert any spirit gems that were only on Spirit_Gems and not in Skill_Gems cards
            existing_spirit = {
                r[0] for r in conn.execute("SELECT slug FROM entities WHERE entity_type = 'spirit'")
            }
            missing_spirit = sorted(spirit_slugs - existing_spirit)
            if missing_spirit:
                extra_rows = []
                for slug in missing_spirit:
                    d_tw = spirit_parsed_langs.get("tw", {}).get(slug) or {}
                    d_cn = spirit_parsed_langs.get("cn", {}).get(slug) or {}
                    d_en = spirit_parsed_langs.get("us", {}).get(slug) or {}
                    extra_rows.append(_build_row("spirit", slug, d_tw, d_cn, d_en))
                conn.executemany(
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
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    extra_rows,
                )
        elif spirit_slugs:
            # Partial --only spirit sync: remove duplicates from skill table
            placeholders = ",".join("?" for _ in spirit_slugs)
            conn.execute(
                f"DELETE FROM entities WHERE entity_type = 'skill' AND slug IN ({placeholders})",
                tuple(spirit_slugs),
            )

    # Remove ascendancy nodes from notable to avoid duplicate passive entries
    if "notable" in target_types or "ascendancy" in target_types:
        conn.execute(
            "DELETE FROM entities WHERE entity_type = 'notable' AND slug IN (SELECT slug FROM entities WHERE entity_type = 'ascendancy')"
        )

    # On full sync, purge any stale rows left over from older versions
    if is_full_sync:
        conn.execute("DELETE FROM entities WHERE patch_version != ?", (version,))

    load_local_mods_into_db(conn, version)
    counts = _compute_db_counts(conn)

    rebuild_fts(conn)
    conn.executemany(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        [
            ("patch_version", version),
            ("synced_at", now_iso),
            ("sync_mode", "full" if is_full_sync else "partial"),
            ("counts_json", json.dumps(counts, ensure_ascii=False)),
            ("excluded_dnt_json", json.dumps(excluded_dnt, ensure_ascii=False)),
        ],
    )
    conn.commit()
    conn.close()

    # Automatically sync unique jewel sub-pools (Timeless notables, Affinities, Desecrated/Radius pools)
    # whenever unique items are synced, so FTS5 and workbench searches never miss unique jewel pools.
    if "unique" in target_types:
        try:
            sync_unique_jewel_pools(version_override=version)
        except Exception as exc:
            print(f"[sync_base] 警告：传奇珠宝独立词池同步失败（可稍后用 --jewel-pools 重试）：{exc}", flush=True)

    # Automatically materialize granted-skill descriptions & tags into host uniques/ascendancies
    # so SQL, FTS5, workbench, and query_engine searches never miss equipment-granted skills.
    if any(t in target_types for t in ("unique", "ascendancy", "skill", "spirit")):
        try:
            sync_granted_skill_links(version_override=version)
        except Exception as exc:
            print(f"[sync_base] 警告：装备/升华赋予技能联结失败（可稍后用 --link-granted 重试）：{exc}", flush=True)

    elapsed = time.time() - t0
    print(f"[sync_base] 同步完成 ({elapsed:.1f}s) -> {DB_PATH} (过滤 DNT/UNUSED {len(excluded_dnt)} 条)")
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    return counts


_JEWEL_POOL_MARKER = "=== [傳奇珠寶獨立詞池 / Unique Jewel Pools] ==="
_JEWEL_POOL_SKIP_HEADERS = (
    "community wiki",
    "trade search",
    "version history",
    "changelog",
    "瓦爾寶珠",
    "瓦尔宝珠",
    "vaal orb",
    "已汙染",
    "已污染",
    "corrupted",
)


def parse_unique_jewel_pools(page_html: str) -> list[dict[str, Any]]:
    """
    通用解析 PoE2DB 传奇珠宝详情页上的全部独立词池（支持卡片型与表格型 tab-pane）：
    - 永恒珠宝（不朽恨意 / 英雄悲劇）的征服替换核心、基石、亵渎词池、深渊核心
    - 蒼白君主的號令（Pale Sovereign's Demand）全部 Lesser/Moderate/Greater Affinities 词池
    - 水井之心（Heart of the Well）专属亵渎前后缀词池
    - 力抗黑暗（Against the Darkness）范围随机词池
    - 未来版本新增的任何带独立词池 tab 的传奇珠宝
    """
    pools: list[dict[str, Any]] = []
    # Split by tab-pane divs while keeping opening tag so we can skip the active main item popup tab
    pane_iter = list(re.finditer(r'<div[^>]*class="tab-pane([^"]*)"[^>]*>', page_html))
    if not pane_iter:
        return pools

    for idx, m in enumerate(pane_iter):
        cls_extra = m.group(1) or ""
        # Skip the first active tab (main item popup card itself)
        if "show active" in cls_extra:
            continue
        start = m.end()
        end = pane_iter[idx + 1].start() if idx + 1 < len(pane_iter) else len(page_html)
        pane = page_html[start:end]

        mh = re.search(r'<h[45][^>]*class="card-header"[^>]*>(.*?)</h[45]>', pane, flags=re.S)
        hdr = clean_html_text(mh.group(1)) if mh else ""
        hdr_low = hdr.lower()
        if not hdr or any(skip in hdr_low for skip in _JEWEL_POOL_SKIP_HEADERS):
            continue

        entries: list[str] = []
        # 1. Card-list pools (d-flex border-top rounded: Timeless notables, Abyss passives, Affinities Mods)
        cards = split_flex_cards(pane)
        if cards:
            for card in cards:
                # Extract clean lines inside flex-grow-1 (skip icon alt noise)
                mg = re.search(r'<div class="flex-grow-1[^"]*"[^>]*>(.*)', card, flags=re.S)
                body_frag = mg.group(1) if mg else card
                # Replace inline spans cleanly without breaking words
                lines = [ln.strip() for ln in clean_html_text(body_frag).split("\n") if ln.strip()]
                if not lines:
                    continue
                # Collapse into a concise searchable line: "Title: mod1; mod2 ..."
                title = lines[0]
                rest = [ln for ln in lines[1:] if ln not in ("市集/Trade", "Trade")]
                entry = f"{title}: {' ; '.join(rest)}" if rest else title
                if entry not in entries:
                    entries.append(entry)
        else:
            # 2. Table pools (Heart of the Well, Against the Darkness, Undying Hate Desecrated/Alternate)
            tb = re.search(r'<tbody[^>]*>(.*?)</tbody>', pane, flags=re.S)
            if tb:
                for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', tb.group(1), flags=re.S):
                    tds = []
                    for td in re.findall(r'<td[^>]*>(.*?)</td>', tr, flags=re.S):
                        t = " ".join(clean_html_text(td).split())
                        if t:
                            tds.append(t)
                    if not tds:
                        continue
                    # Drop trailing pure internal code columns if redundant, keep human-readable columns
                    entry = " | ".join(tds)
                    if entry not in entries:
                        entries.append(entry)

        if entries:
            pools.append({"pool_name": hdr, "count": len(entries), "entries": entries})
    return pools


def _format_jewel_pools_text(pools: list[dict[str, Any]]) -> str:
    if not pools:
        return ""
    lines = [_JEWEL_POOL_MARKER]
    for p in pools:
        pname = p.get("pool_name") or "Pool"
        lines.append(f"[{pname}]")
        for ent in p.get("entries") or []:
            lines.append(f"• {ent}")
    return "\n".join(lines)


def _strip_previous_jewel_pool_block(mods_text: str) -> str:
    if not mods_text:
        return ""
    idx = mods_text.find(_JEWEL_POOL_MARKER)
    if idx != -1:
        return mods_text[:idx].rstrip()
    return mods_text.rstrip()


def _load_tree_passive_names(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Load existing regular passive-tree keystone/notable names by language."""
    names: dict[str, set[str]] = {"tw": set(), "cn": set(), "en": set()}
    for r in conn.execute("SELECT name_tw, name_cn, name_en FROM entities WHERE entity_type IN ('keystone', 'notable')"):
        if r[0]:
            names["tw"].add(str(r[0]).strip().lower())
        if r[1]:
            names["cn"].add(str(r[1]).strip().lower())
        if r[2]:
            names["en"].add(str(r[2]).strip().lower())
    return names


def _filter_redundant_tree_passive_pools(
    pools: list[dict[str, Any]],
    tree_names: set[str],
) -> list[dict[str, Any]]:
    """
    Drop jewel pool tabs whose entries are just copies of regular passive-tree
    keystones/notables (e.g. Flesh Crucible listing all 38 allocatable keystones),
    so regular tree passives never pollute unique-item mods/FTS5.
    """
    if not pools or not tree_names:
        return pools
    kept: list[dict[str, Any]] = []
    for p in pools:
        entries = p.get("entries") or []
        if len(entries) >= 3:
            matched = 0
            for e in entries:
                head = (str(e).split(":", 1)[0] if ":" in str(e) else str(e)).strip().lower()
                if head in tree_names:
                    matched += 1
            if matched * 2 >= len(entries):
                continue
        kept.append(p)
    return kept


def sanitize_unique_jewel_pools(conn: sqlite3.Connection) -> int:
    """Idempotently strip regular tree-passive pool tabs from all unique jewels in DB."""
    tree_names = _load_tree_passive_names(conn)
    rows = conn.execute(
        "SELECT slug, mods_tw, mods_cn, mods_en, detail_json FROM entities WHERE entity_type = 'unique' AND detail_json LIKE '%jewel_pools%'"
    ).fetchall()
    changed = 0
    for r in rows:
        slug, mods_tw, mods_cn, mods_en, dj = r[0], r[1] or "", r[2] or "", r[3] or "", r[4] or ""
        try:
            det = json.loads(dj) if dj else {}
        except Exception:
            continue
        jp = det.get("jewel_pools")
        if not isinstance(jp, dict):
            continue
        new_jp: dict[str, list[dict[str, Any]]] = {}
        any_trimmed = False
        for lk in ("tw", "cn", "en"):
            orig_list = jp.get(lk) or []
            filt = _filter_redundant_tree_passive_pools(orig_list, tree_names.get(lk) or set())
            if len(filt) != len(orig_list):
                any_trimmed = True
            new_jp[lk] = filt
        if not any_trimmed:
            continue
        det["jewel_pools"] = new_jp

        def _rebuild(orig: str, plist: list[dict[str, Any]]) -> str:
            base = _strip_previous_jewel_pool_block(orig)
            blk = _format_jewel_pools_text(plist)
            return f"{base}\n{blk}" if (base and blk) else (base or blk)

        conn.execute(
            "UPDATE entities SET mods_tw = ?, mods_cn = ?, mods_en = ?, detail_json = ? WHERE entity_type = 'unique' AND slug = ?",
            (
                _rebuild(mods_tw, new_jp["tw"]),
                _rebuild(mods_cn, new_jp["cn"] or new_jp["tw"]),
                _rebuild(mods_en, new_jp["en"]),
                json.dumps(det, ensure_ascii=False),
                slug,
            ),
        )
        changed += 1
    return changed


def sync_unique_jewel_pools(max_workers: int = 8, version_override: str | None = None) -> dict[str, Any]:
    """并发抓取所有传奇珠宝的三语详情页独立词池（征服替换天赋、親和詞綴、專屬褻瀆/範圍詞池）并合入 mods + FTS5。"""
    version = version_override or load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT slug, name_tw, name_en, mods_tw, mods_cn, mods_en, detail_json
        FROM entities
        WHERE entity_type = 'unique'
          AND (
              sub_type IN ('珠寶', '珠宝', 'Jewel')
              OR base_en IN ('Diamond', 'Ruby', 'Emerald', 'Sapphire', 'Timeless Jewel',
                             'Time-Lost Diamond', 'Time-Lost Ruby', 'Time-Lost Emerald', 'Time-Lost Sapphire')
          )
        ORDER BY slug
        """
    ).fetchall()
    conn.close()

    total = len(rows)
    print(f"[sync_unique_jewel_pools] 扫描到 {total} 颗传奇珠宝，开始并发抓取三语独立词池 (version={version})…", flush=True)
    t0 = time.time()

    def _fetch_one(r: sqlite3.Row) -> tuple[str, dict[str, list[dict[str, Any]]]]:
        slug = r["slug"]
        out: dict[str, list[dict[str, Any]]] = {}
        for lk, url_lang in (("tw", "tw"), ("cn", "cn"), ("en", "us")):
            try:
                page_html = fetch_page(url_lang, urllib.parse.quote(slug))
                out[lk] = parse_unique_jewel_pools(page_html)
            except Exception as exc:
                print(f"  ! 抓取失败 {slug} ({url_lang}): {exc}", flush=True)
                out[lk] = []
        return slug, out

    fetched: dict[str, dict[str, list[dict[str, Any]]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_fetch_one, r) for r in rows]
        for fut in concurrent.futures.as_completed(futs):
            slug, out = fut.result()
            fetched[slug] = out

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    tree_names = _load_tree_passive_names(conn)
    updated = 0
    total_pool_entries = 0
    summary: dict[str, int] = {}

    for r in rows:
        slug = r["slug"]
        pools_by_lang = fetched.get(slug) or {}
        tw_pools = _filter_redundant_tree_passive_pools(pools_by_lang.get("tw") or [], tree_names["tw"])
        cn_pools = _filter_redundant_tree_passive_pools(pools_by_lang.get("cn") or [], tree_names["cn"])
        en_pools = _filter_redundant_tree_passive_pools(pools_by_lang.get("en") or [], tree_names["en"])
        if not (tw_pools or cn_pools or en_pools):
            continue

        entry_cnt = sum(p.get("count", 0) for p in (tw_pools or en_pools))
        total_pool_entries += entry_cnt
        summary[f"{r['name_tw']} ({r['name_en']})"] = entry_cnt

        def _merge(orig: str, pools_list: list[dict[str, Any]]) -> str:
            base = _strip_previous_jewel_pool_block(orig or "")
            block = _format_jewel_pools_text(pools_list)
            if not block:
                return base
            return f"{base}\n{block}" if base else block

        new_tw = _merge(r["mods_tw"], tw_pools)
        new_cn = _merge(r["mods_cn"], cn_pools or tw_pools)
        new_en = _merge(r["mods_en"], en_pools)

        try:
            det = json.loads(r["detail_json"] or "{}") if r["detail_json"] else {}
            if not isinstance(det, dict):
                det = {}
        except Exception:
            det = {}
        det["jewel_pools"] = {"tw": tw_pools, "cn": cn_pools, "en": en_pools}

        conn.execute(
            """
            UPDATE entities
            SET mods_tw = ?, mods_cn = ?, mods_en = ?,
                detail_json = ?, detail_fetched_at = ?, updated_at = ?
            WHERE entity_type = 'unique' AND slug = ?
            """,
            (new_tw, new_cn, new_en, json.dumps(det, ensure_ascii=False), now_iso, now_iso, slug),
        )
        updated += 1

    rebuild_fts(conn)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        ("jewel_pools_synced_at", now_iso),
    )
    conn.commit()
    conn.close()
    elapsed = time.time() - t0
    print(f"[sync_unique_jewel_pools] 完成：更新 {updated}/{total} 颗含独立词池的传奇珠宝，共收录 {total_pool_entries} 条词池记录并重建 FTS5 ({elapsed:.1f}s)", flush=True)
    for k, v in sorted(summary.items()):
        print(f"  ✓ {k}: {v} 条词池记录", flush=True)
    return {"total_jewels": total, "updated_with_pools": updated, "total_entries": total_pool_entries, "summary": summary}


def sync_skill_details(
    max_workers: int = 12,
    version_override: str | None = None,
    entity_types: tuple[str, ...] = ("skill", "spirit"),
    slugs: list[str] | None = None,
) -> dict[str, int]:
    """并发补齐主动技能、精魂与辅助宝石的三语详情页数值词条（explicit_mods/quality_mods/secondary_quality_mods/recommended_supports）。"""
    import query_engine as qe  # reuse detail parser

    version = version_override or load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    placeholders = ",".join("?" for _ in entity_types)
    params: list[Any] = [*entity_types, version]
    sql = f"SELECT entity_type, slug, mods_tw, mods_cn, mods_en FROM entities WHERE entity_type IN ({placeholders}) AND patch_version = ?"
    if slugs:
        slug_ph = ",".join("?" for _ in slugs)
        sql += f" AND slug IN ({slug_ph})"
        params.extend(slugs)
    sql += " ORDER BY entity_type, slug"
    rows = conn.execute(sql, params).fetchall()
    conn.close()

    total = len(rows)
    print(f"[sync_skill_details] 准备并发补齐 {total} 颗技能/辅助的三语数值词条 (types={entity_types}, version={version}, workers={max_workers})…", flush=True)
    t0 = time.time()

    def _fetch_one(r: sqlite3.Row) -> tuple[str, str, dict[str, Any]]:
        etype = r["entity_type"]
        slug = r["slug"]
        parsed: dict[str, Any] = {}
        for lk, url_lang in (("tw", "tw"), ("cn", "cn"), ("en", "us")):
            url = f"https://poe2db.tw/{url_lang}/{urllib.parse.quote(slug)}"
            try:
                html_txt = qe._fetch_url(url)
                parsed[lk] = qe._parse_detail_html(html_txt)
            except Exception as exc:
                parsed[lk] = {"error": str(exc)}
        return etype, slug, parsed

    results: list[tuple[str, str, dict[str, Any]]] = []
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_fetch_one, r) for r in rows]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
            done += 1
            if done % 60 == 0 or done == total:
                print(f"  ✓ 进度 {done}/{total} ({time.time() - t0:.1f}s)", flush=True)

    # Merge explicit_mods + quality_mods back into mods_tw / mods_cn / mods_en and save detail_json
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    updated = 0
    for etype, slug, parsed in results:
        row = conn.execute(
            "SELECT mods_tw, mods_cn, mods_en FROM entities WHERE entity_type=? AND slug=?",
            (etype, slug),
        ).fetchone()
        if not row:
            continue

        def _merge_mods(orig: str, det: dict[str, Any], lang: str) -> str:
            base_lines = [ln.strip() for ln in (orig or "").split("\n") if ln.strip()]
            extra: list[str] = []
            for k in ("description",):
                v = (det.get(k) or "").strip()
                if v and v not in base_lines and v not in extra:
                    extra.append(v)
            for k in ("implicit_mods", "explicit_mods"):
                for ln in (det.get(k) or []):
                    ln_s = ln.strip()
                    if ln_s and ln_s not in base_lines and ln_s not in extra:
                        extra.append(ln_s)
            q_prefix = {"tw": "[品質] ", "cn": "[品质] ", "en": "[Quality] "}[lang]
            sq_prefix = {"tw": "[次要品質] ", "cn": "[次要品质] ", "en": "[Secondary Quality] "}[lang]
            for ln in (det.get("quality_mods") or []):
                ln_s = ln.strip()
                tagged = q_prefix + ln_s if ln_s else ""
                if tagged and tagged not in base_lines and tagged not in extra:
                    extra.append(tagged)
            for ln in (det.get("secondary_quality_mods") or []):
                ln_s = ln.strip()
                tagged = sq_prefix + ln_s if ln_s else ""
                if tagged and tagged not in base_lines and tagged not in extra:
                    extra.append(tagged)
            kw_prefix = {"tw": "[狀態] ", "cn": "[状态] ", "en": "[Buff] "}[lang]
            for ln in (det.get("keyword_effects") or []):
                ln_s = ln.strip()
                tagged = kw_prefix + ln_s if ln_s else ""
                if tagged and tagged not in base_lines and tagged not in extra:
                    extra.append(tagged)
            return "\n".join(base_lines + extra)

        new_tw = _merge_mods(row["mods_tw"], parsed.get("tw") or {}, "tw")
        new_cn = _merge_mods(row["mods_cn"], parsed.get("cn") or {}, "cn")
        new_en = _merge_mods(row["mods_en"], parsed.get("en") or {}, "en")
        conn.execute(
            """
            UPDATE entities
            SET mods_tw = ?, mods_cn = ?, mods_en = ?,
                detail_json = ?, patch_version = ?, detail_fetched_at = ?, updated_at = ?
            WHERE entity_type = ? AND slug = ?
            """,
            (new_tw, new_cn, new_en, json.dumps(parsed, ensure_ascii=False), version, now_iso, now_iso, etype, slug),
        )
        updated += 1

    rebuild_fts(conn)
    conn.commit()
    conn.close()
    if any(et in ("skill", "spirit") for et in entity_types):
        sync_granted_skill_links(version_override=version)
    elapsed = time.time() - t0
    print(f"[sync_skill_details] 完成：更新 {updated}/{total} 颗技能详情并重建 FTS5 ({elapsed:.1f}s)", flush=True)
    return {"total": total, "updated": updated}


_GRANTED_SKILL_MARKER = "=== [賦予技能詳情 / Granted Skill Details] ==="
_GRANTED_SKILL_RE = re.compile(r"^\s*Grants Skill:\s*(?:Level\s*\d+\s*)?(.+?)\s*$", re.I | re.M)


def sync_granted_skill_links(version_override: str | None = None, max_shared_hosts: int = 6) -> dict[str, Any]:
    """将所有专属装备/升华赋予技能的三语标签与核心描述幂等合入宿主实体的 mods_{tw,cn,en}、detail_json 与 FTS5。"""
    t0 = time.time()
    version = version_override or load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row

    # 1. Build skill lookup by English name (case-insensitive)
    skill_rows = conn.execute(
        """
        SELECT slug, entity_type, name_tw, name_cn, name_en, tags_tw, tags_cn, tags_en, mods_tw, mods_cn, mods_en
        FROM entities
        WHERE entity_type IN ('skill', 'spirit') AND patch_version = ?
        """,
        (version,),
    ).fetchall()
    skill_by_en: dict[str, sqlite3.Row] = {}
    for sr in skill_rows:
        en_key = str(sr["name_en"] or "").strip().lower()
        if en_key and en_key not in skill_by_en:
            skill_by_en[en_key] = sr

    # 2. Scan all unique & ascendancy hosts that grant skills
    host_rows = conn.execute(
        """
        SELECT entity_type, slug, name_tw, name_en, mods_tw, mods_cn, mods_en, detail_json
        FROM entities
        WHERE entity_type IN ('unique', 'ascendancy') AND patch_version = ? AND mods_en LIKE '%Grants Skill:%'
        """,
        (version,),
    ).fetchall()

    # Count how many hosts share each granted skill so generic base actions (Raise Shield / Parry) don't bloat 20 shields
    skill_host_count: dict[str, int] = {}
    host_skills_map: list[tuple[sqlite3.Row, list[str]]] = []
    for hr in host_rows:
        base_en = (hr["mods_en"] or "").split(_GRANTED_SKILL_MARKER)[0]
        sk_names: list[str] = []
        seen_sk: set[str] = set()
        for m in _GRANTED_SKILL_RE.finditer(base_en):
            raw_sk = m.group(1).strip()
            key = raw_sk.lower()
            if key and key not in seen_sk and key in skill_by_en:
                seen_sk.add(key)
                sk_names.append(key)
                skill_host_count[key] = skill_host_count.get(key, 0) + 1
        if sk_names:
            host_skills_map.append((hr, sk_names))

    def _clean_skill_lines(raw_mods: str, max_lines: int = 8) -> list[str]:
        out: list[str] = []
        for ln in (raw_mods or "").splitlines():
            s = ln.strip()
            if not s or re.match(r"^[a-z0-9_ ]+\[\-?\d+\]$", s):
                continue
            out.append(s)
            if len(out) >= max_lines:
                break
        return out

    updated = 0
    linked_pairs = 0
    for hr, sk_keys in host_skills_map:
        exclusive_keys = [k for k in sk_keys if skill_host_count.get(k, 0) <= max_shared_hosts]
        if not exclusive_keys:
            continue

        blocks_tw: list[str] = [_GRANTED_SKILL_MARKER]
        blocks_cn: list[str] = [_GRANTED_SKILL_MARKER]
        blocks_en: list[str] = [_GRANTED_SKILL_MARKER]
        structured: list[dict[str, Any]] = []

        for k in exclusive_keys:
            sr = skill_by_en[k]
            linked_pairs += 1
            tw_lines = _clean_skill_lines(sr["mods_tw"] or "")
            cn_lines = _clean_skill_lines(sr["mods_cn"] or "")
            en_lines = _clean_skill_lines(sr["mods_en"] or "")
            blocks_tw.append(f"[賦予技能: {sr['name_tw']} ({sr['tags_tw']})] " + " | ".join(tw_lines))
            blocks_cn.append(f"[赋予技能: {sr['name_cn'] or sr['name_tw']} ({sr['tags_cn'] or sr['tags_tw']})] " + " | ".join(cn_lines or tw_lines))
            blocks_en.append(f"[Granted Skill: {sr['name_en']} ({sr['tags_en']})] " + " | ".join(en_lines))
            structured.append({
                "slug": sr["slug"],
                "name_tw": sr["name_tw"],
                "name_cn": sr["name_cn"],
                "name_en": sr["name_en"],
                "tags_en": sr["tags_en"],
                "summary_en": " | ".join(en_lines[:3]),
            })

        def _merge(old_text: str, append_lines: list[str]) -> str:
            base = (old_text or "").split(_GRANTED_SKILL_MARKER)[0].rstrip()
            return (base + "\n" + "\n".join(append_lines)).strip()

        new_tw = _merge(hr["mods_tw"] or "", blocks_tw)
        new_cn = _merge(hr["mods_cn"] or "", blocks_cn)
        new_en = _merge(hr["mods_en"] or "", blocks_en)

        try:
            detail_obj = json.loads(hr["detail_json"] or "{}")
            if not isinstance(detail_obj, dict):
                detail_obj = {}
        except Exception:
            detail_obj = {}
        detail_obj["granted_skills"] = structured

        conn.execute(
            """
            UPDATE entities
            SET mods_tw = ?, mods_cn = ?, mods_en = ?, detail_json = ?, updated_at = ?
            WHERE entity_type = ? AND slug = ?
            """,
            (new_tw, new_cn, new_en, json.dumps(detail_obj, ensure_ascii=False), now_iso, hr["entity_type"], hr["slug"]),
        )
        updated += 1

    rebuild_fts(conn)
    conn.commit()
    conn.close()
    elapsed = time.time() - t0
    print(f"[sync_granted_skill_links] 完成：联结 {updated} 件宿主装备/升华（共 {linked_pairs} 条专属赋予技能）并重建 FTS5 ({elapsed:.2f}s)", flush=True)
    return {"hosts_updated": updated, "linked_pairs": linked_pairs, "elapsed": round(elapsed, 2)}


STARTER_PAGE_TIMEOUT = 15.0
STARTER_PAGE_RETRIES = 1

_ENTITY_COLUMNS = (
    "entity_type",
    "slug",
    "sub_type",
    "name_tw",
    "name_cn",
    "name_en",
    "base_tw",
    "base_cn",
    "base_en",
    "tags_tw",
    "tags_cn",
    "tags_en",
    "req_tw",
    "req_cn",
    "req_en",
    "mods_tw",
    "mods_cn",
    "mods_en",
    "detail_json",
    "icon_local",
    "icon_url",
    "source_url_tw",
    "source_url_cn",
    "source_url_en",
    "patch_version",
    "detail_fetched_at",
    "updated_at",
)


class StarterSyncError(RuntimeError):
    """Raised when --starter initialization cannot safely proceed or fails validation."""


def _call_fetch_page(lang: str, page_slug: str, timeout: float, retries: int) -> str:
    """Invoke fetch_page with starter timeout/retry limits while staying compatible with 2-arg mocks."""
    fn = fetch_page
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(lang, page_slug, retries=retries, timeout=timeout)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {}
    if has_var_kw or "retries" in params:
        kwargs["retries"] = retries
    if has_var_kw or "timeout" in params:
        kwargs["timeout"] = timeout
    return fn(lang, page_slug, **kwargs)


def _inspect_existing_db_for_starter(db_path: Path, version: str) -> dict[str, Any]:
    """Read-only inspection of target DB before any network download."""
    existing_counts = {etype: 0 for etype in PAGES}
    info: dict[str, Any] = {
        "db_exists": False,
        "existing_counts": existing_counts,
        "missing_types": list(PAGES.keys()),
        "existing_spirit_slugs": set(),
        "existing_ascendancy_slugs": set(),
        "has_fts": False,
        "fts_count": 0,
        "total_entities": 0,
        "has_formal_synced_at": False,
    }
    if not db_path.exists():
        return info

    info["db_exists"] = True
    if db_path.stat().st_size == 0:
        return info
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.DatabaseError as exc:
        raise StarterSyncError(
            f"无法打开现有知识库 {db_path}（{exc}），请先人工排查或备份后重新执行正式全量同步。"
        ) from exc

    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
        }
        mismatches: list[str] = []

        if "meta" in tables:
            meta_rows = {
                str(k): str(v)
                for k, v in conn.execute("SELECT key, value FROM meta")
            }
            meta_ver = (meta_rows.get("patch_version") or "").strip()
            if meta_ver and meta_ver != version:
                mismatches.append(f"meta.patch_version={meta_ver}")
            info["has_formal_synced_at"] = bool((meta_rows.get("synced_at") or "").strip())

        if "entities" in tables:
            for etype, row_ver, cnt in conn.execute(
                "SELECT entity_type, COALESCE(patch_version, ''), COUNT(*) FROM entities GROUP BY entity_type, COALESCE(patch_version, '')"
            ):
                etype_s = str(etype)
                ver_s = str(row_ver).strip()
                cnt_i = int(cnt)
                info["total_entities"] += cnt_i
                if etype_s in PAGES:
                    if ver_s != version:
                        mismatches.append(f"entities[{etype_s}]={ver_s or '<空>'}({cnt_i}条)")
                    else:
                        existing_counts[etype_s] += cnt_i
                elif ver_s and ver_s != version:
                    mismatches.append(f"entities[{etype_s}]={ver_s}({cnt_i}条)")

            if existing_counts["spirit"] > 0:
                info["existing_spirit_slugs"] = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT slug FROM entities WHERE entity_type = 'spirit' AND patch_version = ?",
                        (version,),
                    )
                }
            if existing_counts["ascendancy"] > 0:
                info["existing_ascendancy_slugs"] = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT slug FROM entities WHERE entity_type = 'ascendancy' AND patch_version = ?",
                        (version,),
                    )
                }

        if "local_mods" in tables:
            old_mod_vers = [
                str(r[0]).strip()
                for r in conn.execute(
                    "SELECT DISTINCT patch_version FROM local_mods WHERE COALESCE(patch_version, '') != '' AND patch_version != ?",
                    (version,),
                )
            ]
            if old_mod_vers:
                mismatches.append(f"local_mods={','.join(sorted(old_mod_vers))}")

        if mismatches:
            raise StarterSyncError(
                f"检测到现有知识库包含非当前版本（目标版本 {version}）或混合旧版本数据："
                f"{'、'.join(mismatches)}。为防止覆盖或混入跨版本数据，--starter 已中止；"
                f"请人工核对后执行正式全量同步（python poe-knowledge/kb/sync_base.py）。"
            )

        if "entities_fts" in tables:
            info["has_fts"] = True
            info["fts_count"] = int(conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0])

        info["missing_types"] = [etype for etype in PAGES if existing_counts[etype] == 0]
        return info
    except sqlite3.DatabaseError as exc:
        raise StarterSyncError(
            f"读取现有知识库结构失败（{exc}），请人工排查或备份后重新执行正式全量同步。"
        ) from exc
    finally:
        conn.close()


def _parse_starter_category(etype: str, raw_pages: dict[tuple[str, str], str]) -> dict[str, dict[str, dict[str, Any]]]:
    parsed_by_lang: dict[str, dict[str, dict[str, Any]]] = {}
    for lang in LANGS:
        page_html = raw_pages[(etype, lang)]
        if etype == "unique":
            parsed_by_lang[lang] = parse_uniques(page_html, lang=lang)
        elif etype == "spirit":
            parsed_by_lang[lang] = parse_spirit_table(page_html)
        elif etype in ("skill", "support"):
            parsed_by_lang[lang] = parse_gems_cards(page_html)
        elif etype in ("keystone", "notable"):
            parsed_by_lang[lang] = parse_passives(page_html, is_ascendancy=False)
        elif etype == "ascendancy":
            parsed_by_lang[lang] = parse_passives(page_html, is_ascendancy=True)
        else:
            parsed_by_lang[lang] = {}
    return parsed_by_lang


def _count_substantive_parsed(entries: dict[str, dict[str, Any]]) -> int:
    count = 0
    for slug, item in entries.items():
        name = str(item.get("name") or "").strip()
        if not name or is_dnt_or_unused(slug, name):
            continue
        has_body = bool(
            str(item.get("mods") or "").strip()
            or str(item.get("base") or "").strip()
            or str(item.get("tags") or "").strip()
        )
        if has_body:
            count += 1
    return count


def _pick_fts_probe(row: sqlite3.Row) -> str:
    for col in ("name_en", "name_tw", "name_cn", "mods_en", "mods_tw", "mods_cn", "base_en", "tags_en"):
        val = str(row[col] or "").strip()
        if not val:
            continue
        for line in val.splitlines():
            clean_line = line.strip()
            if len(clean_line) < 3:
                continue
            for token in re.findall(r"[^\s\"']{3,}", clean_line):
                return token[:16]
            return clean_line[:16]
    return ""


def _validate_staged_starter_db(
    stage_conn: sqlite3.Connection,
    version: str,
    target_types: list[str],
    parse_stats: dict[tuple[str, str], int],
) -> dict[str, int]:
    """Validate version, per-category substantive trilingual content, and FTS5 in the isolated temp DB."""
    stage_conn.row_factory = sqlite3.Row

    meta_ver_row = stage_conn.execute("SELECT value FROM meta WHERE key = 'patch_version'").fetchone()
    if not meta_ver_row or str(meta_ver_row[0]).strip() != version:
        raise StarterSyncError(f"临时库版本校验失败：期望 {version}，实际 {meta_ver_row[0] if meta_ver_row else '<缺失>'}。")

    bad_ver_cnt = int(
        stage_conn.execute("SELECT COUNT(*) FROM entities WHERE COALESCE(patch_version, '') != ?", (version,)).fetchone()[0]
    )
    if bad_ver_cnt > 0:
        raise StarterSyncError(f"临时库存在 {bad_ver_cnt} 条与目标版本 {version} 不一致的记录，已中止合并。")

    unexpected_types = [
        str(r[0])
        for r in stage_conn.execute("SELECT DISTINCT entity_type FROM entities")
        if str(r[0]) not in target_types
    ]
    if unexpected_types:
        raise StarterSyncError(f"临时库包含非预期类别 {unexpected_types}，已中止合并。")

    staged_counts: dict[str, int] = {}
    for etype in target_types:
        for lang in LANGS:
            parsed_cnt = parse_stats.get((etype, lang), 0)
            if parsed_cnt <= 0:
                raise StarterSyncError(
                    f"三语数据校验失败：类别 {etype} 的 {lang} 页面未解析出实质条目（可能抓取失败或页面结构变动），已中止合并且原库未修改。"
                )

        total_cnt = int(
            stage_conn.execute("SELECT COUNT(*) FROM entities WHERE entity_type = ?", (etype,)).fetchone()[0]
        )
        if total_cnt <= 0:
            raise StarterSyncError(f"临时库校验失败：类别 {etype} 写入条数为 0，已中止合并且原库未修改。")

        trilingual_cnt = int(
            stage_conn.execute(
                """
                SELECT COUNT(*) FROM entities
                WHERE entity_type = ?
                  AND TRIM(COALESCE(name_tw, '')) != ''
                  AND TRIM(COALESCE(name_cn, '')) != ''
                  AND TRIM(COALESCE(name_en, '')) != ''
                  AND (TRIM(COALESCE(mods_tw, '')) != '' OR TRIM(COALESCE(base_tw, '')) != '' OR TRIM(COALESCE(tags_tw, '')) != '')
                  AND (TRIM(COALESCE(mods_cn, '')) != '' OR TRIM(COALESCE(base_cn, '')) != '' OR TRIM(COALESCE(tags_cn, '')) != '')
                  AND (TRIM(COALESCE(mods_en, '')) != '' OR TRIM(COALESCE(base_en, '')) != '' OR TRIM(COALESCE(tags_en, '')) != '')
                """,
                (etype,),
            ).fetchone()[0]
        )
        if trilingual_cnt <= 0:
            raise StarterSyncError(
                f"三语完整性校验失败：类别 {etype} 缺少同时包含繁/简/英实质内容的条目，已中止合并且原库未修改。"
            )
        staged_counts[etype] = total_cnt

    # Validate FTS5 table existence, row count parity, internal integrity, and sample searchability
    fts_tbl = stage_conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entities_fts'"
    ).fetchone()
    if not fts_tbl:
        raise StarterSyncError("临时库 FTS5 校验失败：缺少 entities_fts 虚拟表，已中止合并。")

    entity_total = int(stage_conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0])
    fts_total = int(stage_conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0])
    if entity_total <= 0 or fts_total != entity_total:
        raise StarterSyncError(
            f"临时库 FTS5 校验失败：实体数 {entity_total} 与 FTS 索引数 {fts_total} 不一致，已中止合并。"
        )

    try:
        stage_conn.execute("INSERT INTO entities_fts(entities_fts) VALUES('integrity-check')")
    except sqlite3.DatabaseError as exc:
        raise StarterSyncError(f"临时库 FTS5 完整性自检失败：{exc}，已中止合并。") from exc

    for etype in target_types:
        sample_rows = stage_conn.execute(
            """
            SELECT name_en, name_tw, name_cn, mods_en, mods_tw, mods_cn, base_en, tags_en
            FROM entities
            WHERE entity_type = ?
            LIMIT 10
            """,
            (etype,),
        ).fetchall()
        probe = ""
        for sr in sample_rows:
            probe = _pick_fts_probe(sr)
            if probe:
                break
        if not probe:
            raise StarterSyncError(f"临时库 FTS5 校验失败：类别 {etype} 无法提取有效检索词，已中止合并。")
        quoted_probe = '"' + probe.replace('"', '""') + '"'
        hit_cnt = int(
            stage_conn.execute(
                "SELECT COUNT(*) FROM entities_fts WHERE entity_type = ? AND entities_fts MATCH ?",
                (etype, quoted_probe),
            ).fetchone()[0]
        )
        if hit_cnt <= 0:
            raise StarterSyncError(
                f"临时库 FTS5 检索校验失败：类别 {etype} 检索样例 {probe!r} 命中 0 条，已中止合并。"
            )

    return staged_counts


def _merge_validated_starter_rows(
    db_path: Path,
    version: str,
    target_types: list[str],
    staged_rows_by_type: dict[str, list[tuple[Any, ...]]],
    now_iso: str,
    has_formal_synced_at: bool,
) -> tuple[list[str], dict[str, int]]:
    """Transactionally merge only missing categories into target DB without touching existing categories/details/extensions."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    target_conn = sqlite3.connect(str(db_path), isolation_level=None)
    in_tx = False
    try:
        init_db(target_conn)
        target_conn.execute("BEGIN IMMEDIATE")
        in_tx = True
        # The network step can take time. Recheck under the write lock.
        if target_conn.execute(
            "SELECT 1 FROM entities WHERE coalesce(patch_version, '') <> ? LIMIT 1", (version,)
        ).fetchone() or target_conn.execute(
            "SELECT 1 FROM meta WHERE key='patch_version' AND value <> ?", (version,)
        ).fetchone():
            raise StarterSyncError("下载期间库版本已改变，取消合并。")

        cols_sql = ", ".join(_ENTITY_COLUMNS)
        placeholders_sql = ", ".join("?" for _ in _ENTITY_COLUMNS)
        insert_sql = f"INSERT INTO entities ({cols_sql}) VALUES ({placeholders_sql})"

        merged_types: list[str] = []
        for etype in target_types:
            existing_cnt = int(
                target_conn.execute("SELECT COUNT(*) FROM entities WHERE entity_type = ?", (etype,)).fetchone()[0]
            )
            if existing_cnt > 0:
                continue
            rows = staged_rows_by_type.get(etype) or []
            if not rows:
                continue
            target_conn.executemany(insert_sql, rows)
            merged_types.append(etype)

        rebuild_fts(target_conn)
        target_conn.execute("INSERT INTO entities_fts(entities_fts) VALUES('integrity-check')")

        entity_total = int(target_conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0])
        fts_total = int(target_conn.execute("SELECT COUNT(*) FROM entities_fts").fetchone()[0])
        if fts_total != entity_total:
            raise StarterSyncError(f"合并后 FTS5 校验失败：实体数 {entity_total} 与 FTS 索引数 {fts_total} 不一致。")

        counts = _compute_db_counts(target_conn)

        prev_starter_types: list[str] = []
        prev_row = target_conn.execute(
            "SELECT value FROM meta WHERE key = 'starter_synced_types_json'"
        ).fetchone()
        if prev_row and prev_row[0]:
            try:
                loaded = json.loads(prev_row[0])
                if isinstance(loaded, list):
                    prev_starter_types = [str(x) for x in loaded]
            except json.JSONDecodeError:
                prev_starter_types = []
        combined_starter_types = [
            t for t in PAGES if t in set(prev_starter_types) | set(merged_types)
        ]

        meta_updates: list[tuple[str, str]] = [
            ("patch_version", version),
            ("counts_json", json.dumps(counts, ensure_ascii=False)),
            ("starter_synced_at", now_iso),
            ("starter_synced_types_json", json.dumps(combined_starter_types, ensure_ascii=False)),
        ]
        if not has_formal_synced_at:
            meta_updates.append(("sync_mode", "starter"))

        target_conn.executemany(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            meta_updates,
        )

        target_conn.execute("COMMIT")
        in_tx = False
        return merged_types, counts
    except Exception as exc:
        if in_tx:
            try:
                target_conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        if isinstance(exc, StarterSyncError):
            raise
        raise StarterSyncError(f"事务合并到目标知识库失败，已回滚且原库未修改：{exc}") from exc
    finally:
        try:
            target_conn.close()
        except sqlite3.Error:
            pass


def sync_starter(
    version_override: str | None = None,
    db_path: Path | str | None = None,
    page_timeout: float = STARTER_PAGE_TIMEOUT,
    page_retries: int = STARTER_PAGE_RETRIES,
) -> dict[str, Any]:
    """
    安全初始化/补齐 PoE2 7 类三语基础索引（--starter）：
    - 仅拉取 PAGES 中缺失类别的三语索引页（最多 7x3=21 页），不触发珠宝池、技能/辅助详情、赋予技能联结、local_mods 重写或图标下载；
    - 已有全部当前版本 7 类基础索引时直接跳过网络；
    - 检测到旧版本或混合版本时立即中止并提示人工执行正式全量同步；
    - 在隔离临时 SQLite 库中完成同步、版本校验、每类实质三语数据校验与 FTS5 校验后，再事务合并缺失类别。
    """
    target_db = Path(db_path) if db_path is not None else DB_PATH
    version = (version_override or load_active_version()).strip()
    if not version:
        raise StarterSyncError("未解析到有效的 PoE2 版本号，请检查 poe-knowledge/versions.json 或使用 --version 指定。")
    if page_timeout <= 0:
        raise StarterSyncError(f"单页超时时间必须大于 0，当前值：{page_timeout}。")

    t0 = time.time()
    inspection = _inspect_existing_db_for_starter(target_db, version)
    missing_types: list[str] = inspection["missing_types"]

    if not missing_types:
        # Ensure FTS exists if somehow absent, without modifying entities/meta/extension tables or touching network
        if inspection["total_entities"] > 0 and (
            not inspection["has_fts"] or inspection["fts_count"] != inspection["total_entities"]
        ):
            conn = sqlite3.connect(str(target_db), isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                rebuild_fts(conn)
                conn.execute("INSERT INTO entities_fts(entities_fts) VALUES('integrity-check')")
                conn.execute("COMMIT")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise StarterSyncError(f"现有库 FTS5 修复失败：{exc}") from exc
            finally:
                conn.close()

        print(
            f"[sync_base --starter] 现有库已具备版本 {version} 的全部 7 类基础索引，跳过网络同步 -> {target_db}",
            flush=True,
        )
        return {
            "mode": "starter",
            "status": "already_complete",
            "skipped": True,
            "version": version,
            "db_path": str(target_db),
            "synced_types": [],
            "existing_counts": dict(inspection["existing_counts"]),
        }

    jobs: list[tuple[str, str, str]] = [
        (etype, lang, PAGES[etype]) for etype in missing_types for lang in LANGS
    ]
    print(
        f"[sync_base --starter] PoE2 版本 {version}，准备拉取 {len(missing_types)} 类缺失的基础三语索引"
        f"（{', '.join(missing_types)}，共 {len(jobs)} 页，单页超时 {page_timeout:.0f}s，不下载详情/珠宝词池/图标）…",
        flush=True,
    )

    raw_pages: dict[tuple[str, str], str] = {}
    fetch_errors: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(_call_fetch_page, lang, page_slug, page_timeout, page_retries): (etype, lang, page_slug)
            for etype, lang, page_slug in jobs
        }
        for fut in concurrent.futures.as_completed(future_map):
            etype, lang, page_slug = future_map[fut]
            try:
                html_text = fut.result()
            except Exception as exc:
                fetch_errors.append(f"{etype}/{lang} ({page_slug}): {exc}")
                for other in future_map:
                    other.cancel()
            else:
                raw_pages[(etype, lang)] = html_text
                print(f"  ✓ [starter] {etype}/{lang} ({len(html_text) // 1024} KB)", flush=True)

    if fetch_errors:
        raise StarterSyncError(
            "拉取基础三语索引失败，已中止初始化且未修改任何已有数据：" + "；".join(fetch_errors[:3])
        )

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    icon_map = load_local_icon_map()

    gemcutting_skill_slugs: set[str] = set()
    gemcutting_spirit_slugs: set[str] = set()
    if ("skill", "us") in raw_pages:
        gemcutting_skill_slugs = extract_gemcutting_slugs(raw_pages[("skill", "us")], "SkillGemsGemcutting", "SkillGems")
    if ("spirit", "us") in raw_pages:
        gemcutting_spirit_slugs = extract_gemcutting_slugs(raw_pages[("spirit", "us")], "SpiritGemsGemcutting", "SpiritGems")
    gemcutting_all = gemcutting_skill_slugs | gemcutting_spirit_slugs

    def _build_starter_row(
        etype: str,
        slug: str,
        d_tw: dict[str, Any],
        d_cn: dict[str, Any],
        d_en: dict[str, Any],
    ) -> tuple[Any, ...]:
        name_tw = d_tw.get("name") or d_cn.get("name") or d_en.get("name") or slug
        name_cn = d_cn.get("name") or d_tw.get("name") or d_en.get("name") or slug
        name_en = d_en.get("name") or slug.replace("_", " ")

        tags_tw = d_tw.get("tags", "")
        tags_cn = d_cn.get("tags", "")
        tags_en = d_en.get("tags", "")
        if etype in ("skill", "spirit") and gemcutting_all:
            is_gc = slug in gemcutting_all
            tags_tw = _append_source_tag(tags_tw, "寶石切割" if is_gc else "裝備/昇華賦予")
            tags_cn = _append_source_tag(tags_cn, "宝石切割" if is_gc else "装备/升华赋予")
            tags_en = _append_source_tag(tags_en, "Gemcutting" if is_gc else "Granted")

        icon_local = (
            icon_map.get(slug.lower())
            or icon_map.get(name_en.lower())
            or icon_map.get(name_tw.lower())
            or icon_map.get(name_cn.lower())
            or ""
        )
        icon_url = d_tw.get("icon_url") or d_en.get("icon_url") or d_cn.get("icon_url") or ""
        sub_type = d_tw.get("sub_type") or d_en.get("sub_type") or d_cn.get("sub_type") or ""
        return (
            etype,
            slug,
            sub_type,
            name_tw,
            name_cn,
            name_en,
            d_tw.get("base", ""),
            d_cn.get("base", ""),
            d_en.get("base", ""),
            tags_tw,
            tags_cn,
            tags_en,
            d_tw.get("req", ""),
            d_cn.get("req", ""),
            d_en.get("req", ""),
            d_tw.get("mods", ""),
            d_cn.get("mods", ""),
            d_en.get("mods", ""),
            "",
            icon_local,
            icon_url,
            f"https://poe2db.tw/tw/{urllib.parse.quote(slug)}",
            f"https://poe2db.tw/cn/{urllib.parse.quote(slug)}",
            f"https://poe2db.tw/us/{urllib.parse.quote(slug)}",
            version,
            "",
            now_iso,
        )

    existing_spirit_slugs: set[str] = set(inspection["existing_spirit_slugs"])
    existing_ascendancy_slugs: set[str] = set(inspection["existing_ascendancy_slugs"])

    with tempfile.TemporaryDirectory(prefix="poe2_starter_kb_") as tmpdir:
        stage_db_path = Path(tmpdir) / "starter_stage.db"
        stage_conn = sqlite3.connect(str(stage_db_path))
        try:
            init_db(stage_conn)
            parse_stats: dict[tuple[str, str], int] = {}
            spirit_slugs_clean: set[str] = set()
            spirit_parsed_langs: dict[str, dict[str, dict[str, Any]]] = {}

            cols_sql = ", ".join(_ENTITY_COLUMNS)
            placeholders_sql = ", ".join("?" for _ in _ENTITY_COLUMNS)
            insert_sql = f"INSERT OR REPLACE INTO entities ({cols_sql}) VALUES ({placeholders_sql})"

            for etype in missing_types:
                parsed_by_lang = _parse_starter_category(etype, raw_pages)
                for lang in LANGS:
                    parse_stats[(etype, lang)] = _count_substantive_parsed(parsed_by_lang[lang])

                all_slugs = sorted(
                    set(parsed_by_lang["tw"].keys())
                    | set(parsed_by_lang["cn"].keys())
                    | set(parsed_by_lang["us"].keys())
                )
                if etype == "spirit":
                    extra_slugs = {
                        extract_slug_from_href(h)
                        for h in re.findall(
                            rf'<a[^>]*class="{GEM_LINK_CLASS_RE}"[^>]*href="([^"]+)"',
                            raw_pages[("spirit", "us")],
                        )
                    }
                    spirit_slugs_clean = {s for s in (set(all_slugs) | extra_slugs) if s and not is_dnt_or_unused(s)}
                    spirit_parsed_langs = parsed_by_lang
                    if "skill" in missing_types:
                        continue

                rows: list[tuple[Any, ...]] = []
                for slug in all_slugs:
                    if etype == "skill" and slug in existing_spirit_slugs:
                        continue
                    if etype == "notable" and slug in existing_ascendancy_slugs:
                        continue
                    d_tw = parsed_by_lang["tw"].get(slug) or {}
                    d_cn = parsed_by_lang["cn"].get(slug) or {}
                    d_en = parsed_by_lang["us"].get(slug) or {}
                    name_en = d_en.get("name") or slug.replace("_", " ")
                    name_tw = d_tw.get("name") or d_cn.get("name") or name_en
                    if is_dnt_or_unused(slug, name_en) or is_dnt_or_unused(slug, name_tw):
                        continue
                    rows.append(_build_starter_row(etype, slug, d_tw, d_cn, d_en))

                stage_conn.executemany(insert_sql, rows)

            if "spirit" in missing_types and "skill" in missing_types and spirit_slugs_clean:
                placeholders = ",".join("?" for _ in spirit_slugs_clean)
                stage_conn.execute(
                    f"UPDATE entities SET entity_type = 'spirit' WHERE entity_type = 'skill' AND slug IN ({placeholders})",
                    tuple(spirit_slugs_clean),
                )
                existing_staged_spirit = {
                    str(r[0]) for r in stage_conn.execute("SELECT slug FROM entities WHERE entity_type = 'spirit'")
                }
                missing_spirit = sorted(spirit_slugs_clean - existing_staged_spirit)
                if missing_spirit:
                    extra_rows = []
                    for slug in missing_spirit:
                        d_tw = spirit_parsed_langs.get("tw", {}).get(slug) or {}
                        d_cn = spirit_parsed_langs.get("cn", {}).get(slug) or {}
                        d_en = spirit_parsed_langs.get("us", {}).get(slug) or {}
                        extra_rows.append(_build_starter_row("spirit", slug, d_tw, d_cn, d_en))
                    stage_conn.executemany(insert_sql, extra_rows)

            if "notable" in missing_types and "ascendancy" in missing_types:
                stage_conn.execute(
                    "DELETE FROM entities WHERE entity_type = 'notable' AND slug IN (SELECT slug FROM entities WHERE entity_type = 'ascendancy')"
                )

            rebuild_fts(stage_conn)
            stage_conn.executemany(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                [
                    ("patch_version", version),
                    ("sync_mode", "starter"),
                    ("starter_synced_at", now_iso),
                ],
            )
            stage_conn.commit()

            staged_counts = _validate_staged_starter_db(stage_conn, version, missing_types, parse_stats)

            staged_rows_by_type: dict[str, list[tuple[Any, ...]]] = {}
            select_sql = f"SELECT {cols_sql} FROM entities WHERE entity_type = ? ORDER BY slug"
            for etype in missing_types:
                staged_rows_by_type[etype] = [
                    tuple(r) for r in stage_conn.execute(select_sql, (etype,)).fetchall()
                ]
        finally:
            try:
                if stage_conn.in_transaction:
                    stage_conn.rollback()
                stage_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                stage_conn.execute("PRAGMA journal_mode = DELETE")
            except sqlite3.Error:
                pass
            stage_conn.close()

    merged_types, final_counts = _merge_validated_starter_rows(
        db_path=target_db,
        version=version,
        target_types=missing_types,
        staged_rows_by_type=staged_rows_by_type,
        now_iso=now_iso,
        has_formal_synced_at=inspection["has_formal_synced_at"],
    )

    elapsed = time.time() - t0
    print(
        f"[sync_base --starter] 基础三语索引初始化完成 ({elapsed:.1f}s) -> {target_db} "
        f"(补齐类别：{', '.join(merged_types)}；未执行详情/珠宝词池/图标下载)",
        flush=True,
    )
    print(json.dumps(final_counts, ensure_ascii=False, indent=2), flush=True)
    return {
        "mode": "starter",
        "status": "merged",
        "skipped": False,
        "version": version,
        "db_path": str(target_db),
        "synced_types": merged_types,
        "staged_counts": staged_counts,
        "counts": final_counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="同步 PoE2 三语全量底座（繁/简/英）到 SQLite+FTS5")
    parser.add_argument(
        "--starter",
        action="store_true",
        help="安全初始化/补齐 7 类三语基础索引（不下载珠宝词池/详情/图标，不覆盖已有非空类别与扩展表）",
    )
    parser.add_argument("--only", nargs="*", choices=list(PAGES.keys()), help="仅同步指定类别")
    parser.add_argument("--version", default=None, help="显式指定版本号（默认读取 poe-knowledge/versions.json）")
    parser.add_argument("--skill-details", action="store_true", help="并发补齐全部主动/精魂技能的三语完整数值词条与品质效果")
    parser.add_argument("--support-details", action="store_true", help="并发补齐全部辅助宝石的三语完整数值词条")
    parser.add_argument("--slugs", nargs="*", default=None, help="配合 --skill-details / --support-details 仅定向同步指定 slug")
    parser.add_argument("--jewel-pools", action="store_true", help="并发补齐全部传奇珠宝的三语独立词池（征服替换天赋/亲和/亵渎/范围词池）")
    parser.add_argument("--link-granted", action="store_true", help="将所有专属装备/升华赋予技能的三语描述与标签实体化合入宿主并重建 FTS5")
    parser.add_argument("--refresh-local-only", action="store_true", help="仅重刷 local_mods 与 icon_local 索引，不重新联网抓页面")
    args = parser.parse_args()
    if args.starter:
        conflicting = [
            flag
            for flag, enabled in (
                ("--only", bool(args.only)),
                ("--skill-details", args.skill_details),
                ("--support-details", args.support_details),
                ("--slugs", bool(args.slugs)),
                ("--jewel-pools", args.jewel_pools),
                ("--link-granted", args.link_granted),
                ("--refresh-local-only", args.refresh_local_only),
            )
            if enabled
        ]
        if conflicting:
            print(
                f"[sync_base --starter] 参数冲突：--starter 仅用于安全初始化/补齐 7 类基础索引，不可与 {' / '.join(conflicting)} 同时使用。",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(2)
        try:
            sync_starter(version_override=args.version)
        except Exception as exc:
            print(f"[sync_base --starter] 初始化失败：{exc}", file=sys.stderr, flush=True)
            sys.exit(1)
    elif args.refresh_local_only:
        refresh_local_links(version_override=args.version)
    elif args.skill_details:
        sync_skill_details(version_override=args.version, entity_types=("skill", "spirit"), slugs=args.slugs)
    elif args.support_details:
        sync_skill_details(version_override=args.version, entity_types=("support",), slugs=args.slugs)
    elif args.jewel_pools:
        sync_unique_jewel_pools(version_override=args.version)
    elif args.link_granted:
        sync_granted_skill_links(version_override=args.version)
    else:
        sync_all(args.only, version_override=args.version)


if __name__ == "__main__":
    main()
