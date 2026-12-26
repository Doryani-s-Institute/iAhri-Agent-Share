"""Download, verify, archive, and index icons from the PoE1 and PoE2 databases."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
from io import BytesIO
import json
import re
import struct
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

try:
    from PIL import Image
except ImportError:
    Image = None

from sync_storage import write_atomically
from versioning import (
    archive_icon_bytes,
    diff_icon_sets,
    load_versions,
    record_archived_icon_version,
    save_versions,
    write_version_snapshot,
)

ROOT = Path(__file__).resolve().parent
GAMES = {"poe1": "poedb.tw", "poe2": "poe2db.tw"}
IMAGE_FORMATS = {".webp": "WEBP", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF"}
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
)

EXTENDED_PAGES = {
    "poe1": [
        ("Gem", "skill", "gem"),
        ("Unique_item", "unique", "unique"),
        ("Ascendancy_class", "passive", "ascendancy"),
        ("Keystone", "passive", "keystone"),
        # Base items (PoE1)
        ("One_Hand_Swords", "base", "weapons"),
        ("Thrusting_One_Hand_Swords", "base", "weapons"),
        ("Two_Hand_Swords", "base", "weapons"),
        ("One_Hand_Axes", "base", "weapons"),
        ("Two_Hand_Axes", "base", "weapons"),
        ("One_Hand_Maces", "base", "weapons"),
        ("Two_Hand_Maces", "base", "weapons"),
        ("Sceptres", "base", "weapons"),
        ("Claws", "base", "weapons"),
        ("Daggers", "base", "weapons"),
        ("Rune_Daggers", "base", "weapons"),
        ("Wands", "base", "weapons"),
        ("Bows", "base", "weapons"),
        ("Staves", "base", "weapons"),
        ("Warstaves", "base", "weapons"),
        ("Body_Armours", "base", "body-armours"),
        ("Helmets", "base", "helmets"),
        ("Gloves", "base", "gloves"),
        ("Boots", "base", "boots"),
        ("Shields", "base", "shields"),
        ("Quivers", "base", "quivers"),
        ("Amulets", "base", "amulets"),
        ("Rings", "base", "rings"),
        ("Belts", "base", "belts"),
        ("Trinkets", "base", "trinkets"),
        ("Life_Flasks", "base", "flasks"),
        ("Mana_Flasks", "base", "flasks"),
        ("Utility_Flasks", "base", "flasks"),
        ("Jewels", "base", "jewels"),
        ("Abyss_Jewels", "base", "jewels"),
        ("Cluster_Jewel", "base", "jewels"),
    ],
    "poe2": [
        ("Spirit_Gems", "skill", "spirit"),
        ("Skill_Gems", "skill", "active"),
        ("Support_Gems", "skill", "support"),
        ("Unique_item", "unique", "unique"),
        ("Ascendancy_class", "passive", "ascendancy"),
        ("Keystone", "passive", "keystone"),
        # Base items (PoE2)
        ("One_Hand_Swords", "base", "weapons"),
        ("Two_Hand_Swords", "base", "weapons"),
        ("One_Hand_Axes", "base", "weapons"),
        ("Two_Hand_Axes", "base", "weapons"),
        ("One_Hand_Maces", "base", "weapons"),
        ("Two_Hand_Maces", "base", "weapons"),
        ("Sceptres", "base", "weapons"),
        ("Claws", "base", "weapons"),
        ("Daggers", "base", "weapons"),
        ("Wands", "base", "weapons"),
        ("Bows", "base", "weapons"),
        ("Crossbows", "base", "weapons"),
        ("Staves", "base", "weapons"),
        ("Quarterstaves", "base", "weapons"),
        ("Spears", "base", "weapons"),
        ("Flails", "base", "weapons"),
        ("Talismans", "base", "weapons"),
        ("Body_Armours", "base", "body-armours"),
        ("Helmets", "base", "helmets"),
        ("Gloves", "base", "gloves"),
        ("Boots", "base", "boots"),
        ("Shields", "base", "shields"),
        ("Bucklers", "base", "bucklers"),
        ("Foci", "base", "foci"),
        ("Quivers", "base", "quivers"),
        ("Amulets", "base", "amulets"),
        ("Rings", "base", "rings"),
        ("Belts", "base", "belts"),
        ("Life_Flasks", "base", "flasks"),
        ("Mana_Flasks", "base", "flasks"),
        ("Charms", "base", "charms"),
        ("Jewels", "base", "jewels"),
    ],
}

# Match both Flex-card layout (including <span class="uniqueName">) and Table-row layout on PoEDB / PoE2DB.
CARD_PAIR_RE = re.compile(
    r'<a\b[^>]*href="(?:/(?:us|cn|tw)/)?([^"#?]+)"[^>]*>\s*'
    r'<img\b[^>]*src="(https://cdn\.poe2?db\.tw/image/[^"]+\.webp)"[^>]*>\s*</a>'
    r'(?:\s*</div>\s*</div>\s*<div class="flex-grow-1 ms-2">\s*(?:<div>)?|\s*</div>\s*<div class="flex-grow-1 ms-2">\s*(?:<div>)?|\s*</td>\s*<td>|\s*<td>)\s*'
    r'<a\b[^>]*class="([^"]*)"[^>]*href="(?:/(?:us|cn|tw)/)?([^"#?]+)"[^>]*>'
    r'(?:<span[^>]*class="uniqueName"[^>]*>([^<]+)</span>|([^<]+))',
    re.S | re.I,
)
LABEL_LINK_RE = re.compile(
    r'<a\b[^>]*class="(?:gem_\w+|UniqueItem|item_unique|PassiveSkills|item_gem|whiteitem(?:\s+[^"]*)?)"[^>]*'
    r'href="(?:/(?:us|cn|tw)/)?([^"#?]+)"[^>]*>'
    r'(?:<span[^>]*class="uniqueName"[^>]*>([^<]+)</span>|([^<]+))',
    re.I,
)


def fetch(url, referer=None):
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers.update({"Referer": referer, "Accept": "image/webp,image/*,*/*;q=0.8"})
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def _infer_unique_group(asset_path: str) -> str:
    low = asset_path.lower()
    for part, grp in (
        ("/weapons/", "weapons"),
        ("/armours/bodyarmours/", "body-armours"),
        ("/armours/boots/", "boots"),
        ("/armours/gloves/", "gloves"),
        ("/armours/helmets/", "helmets"),
        ("/armours/shields/", "shields"),
        ("/armours/", "armours"),
        ("/amulets/", "amulets"),
        ("/rings/", "rings"),
        ("/belts/", "belts"),
        ("/flasks/", "flasks"),
        ("/jewels/", "jewels"),
        ("/quivers/", "quivers"),
        ("/maps/", "maps"),
    ):
        if part in low:
            return grp
    return "gear"


def _infer_poe1_gem_group(slug: str, asset_path: str) -> str:
    low_slug = slug.lower()
    low_path = asset_path.lower()
    if "support" in low_slug or "/support/" in low_path:
        return "support"
    if low_slug.startswith("vaal_") or "vaal" in PurePosixPath(low_path).stem:
        return "vaal"
    return "active"


def _register_entry(entries, taken, *, game, category, group, slug, url, source, host, label_maps, alt_fallback=""):
    asset = urlsplit(url)
    if asset.hostname != f"cdn.{host}" or not asset.path.endswith(".webp"):
        return
    asset_path = asset.path.lower()
    # Never pull navigation bar minimap / league icons into extended categories.
    if "/minimap/" in asset_path or "/uiimages/" in asset_path:
        return
    key = asset_path
    clean_slug = html.unescape(slug).strip().lstrip("/")
    localized_names = {
        lang: labels[clean_slug]
        for lang, labels in label_maps.items()
        if clean_slug in labels and labels[clean_slug]
    }
    if key in entries:
        row = entries[key]
        if source not in row["sources"]:
            row["sources"].append(source)
        if localized_names:
            row["names"] = {**row.get("names", {}), **localized_names}
        if "entry" not in row and clean_slug:
            row["entry"] = f"https://{host}/us/{clean_slug}"
        return

    filename = PurePosixPath(asset.path).name
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.webp", filename):
        return
    path = f"icons/{game}/{category}/{group}/{filename}"
    if path.lower() in taken:
        basename = PurePosixPath(filename).stem
        suffix = hashlib.sha256(key.encode()).hexdigest()[:10]
        path = f"icons/{game}/{category}/{group}/{basename}-{suffix}.webp"
    taken.add(path.lower())
    row = {
        "game": game,
        "category": category,
        "group": group,
        "id": clean_slug or alt_fallback or PurePosixPath(filename).stem,
        "path": path,
        "url": url,
        "sources": [source],
    }
    if clean_slug:
        row["entry"] = f"https://{host}/us/{clean_slug}"
    if localized_names:
        row["names"] = localized_names
    entries[key] = row


def extract(game, host, include_extended=True, version=""):
    entries = {}
    taken = set()
    locales = {"zh_CN": "cn", "en": "us"}
    if game == "poe2":
        locales["zh_TW"] = "tw"
    item_class = r"(?:item_currency StackableCurrency|whiteitem [A-Za-z0-9]+)"
    name_pattern = rf'<a class="{item_class}"[^>]* href="([^"]+)"[^>]*>(?:<img[^>]*>)?([^<]+)</a>'
    names = {}
    pages = {}
    for language, locale in locales.items():
        names[language] = {}
        for page in ("Stackable_Currency", "Currency_Exchange"):
            localized = fetch(f"https://{host}/{locale}/{page}").decode("utf-8")
            if locale == "us":
                pages[page] = localized
            names[language].update({
                html.unescape(slug): html.unescape(label.strip())
                for slug, label in re.findall(name_pattern, localized)
            })
        if not names[language]:
            raise ValueError(f"No localized exchange names for {game}/{locale}")

    directories = ["MinimapIcons", "Atlas", "League", "Currency", "Currency_Tab", "Currency_Exchange", "Stackable_Currency"]
    if game == "poe2":
        directories.append("Map_Boss")
    else:
        directories.append("Atlas_of_Worlds")

    for page in directories:
        source = f"https://{host}/us/{page}"
        markup = pages[page] if page in pages else fetch(source).decode("utf-8")
        before = len(entries)
        exchange = {}
        if page in ("Currency_Exchange", "Stackable_Currency"):
            for section in re.split(r"<h5(?: class=\"card-header\")?>", markup)[1:]:
                heading = html.unescape(section.partition("</h5>")[0]).strip()
                if heading in {"Divination Cards", "Gems", "Uncut Gems"}:
                    continue
                for href, url in re.findall(rf'<a class="{item_class}"[^>]* href="([^"]+)"[^>]*><img[^>]* src="([^"]+)"', section):
                    exchange[html.unescape(url)] = (html.unescape(href), heading)
        for tag in re.findall(r"<(?:img|image)\b[^>]*>", markup):
            attrs = {key: html.unescape(value) for key, value in re.findall(r'([\w:-]+)="([^"]*)"', tag)}
            url = attrs.get("src", attrs.get("xlink:href", ""))
            asset = urlsplit(url)
            if asset.hostname != f"cdn.{host}" or not asset.path.endswith(".webp"):
                continue
            asset_path = asset.path.lower()
            if page == "MinimapIcons" and "/minimap/" in asset_path:
                category, group = "mechanic", "minimap"
            elif page == "MinimapIcons" and "/enemyhealthbars/" in asset_path:
                category, group = "mechanic", "monster"
            elif page in ("Atlas", "Atlas_of_Worlds", "League", "Map_Boss") and (
                "atlasiconcontent" in asset_path or "/maplegend/" in asset_path
                or "league_minimap" in attrs.get("class", "")
            ):
                category, group = "mechanic", "league" if page == "League" else "atlas"
            elif (page.startswith("Currency") or page == "Stackable_Currency") and (
                tag.startswith("<image") or "/2ditems/currency/" in asset_path or url in exchange
            ):
                category, group = "currency", "items"
            else:
                continue
            key = asset_path
            if key in entries:
                row = entries[key]
                sources = row["sources"]
                if source not in sources:
                    sources.append(source)
            else:
                filename = PurePosixPath(asset.path).name
                if not re.fullmatch(r"[A-Za-z0-9_.-]+\.webp", filename):
                    continue
                path = f"icons/{game}/{category}/{group}/{filename}"
                if path.lower() in taken:
                    basename = PurePosixPath(filename).stem
                    suffix = hashlib.sha256(key.encode()).hexdigest()[:10]
                    path = f"icons/{game}/{category}/{group}/{basename}-{suffix}.webp"
                taken.add(path.lower())
                row = entries[key] = {
                    "game": game, "category": category, "group": group,
                    "id": attrs.get("alt") or PurePosixPath(filename).stem,
                    "path": path, "url": url, "sources": [source],
                }
            if url in exchange and "entry" not in row:
                slug, section = exchange[url]
                row.update(
                    exchange_section=section, entry=f"https://{host}/us/{slug}",
                    names={language: labels[slug] for language, labels in names.items() if slug in labels},
                )
        print(game, page, len(entries) - before, flush=True)

    if include_extended:
        for page, category, default_group in EXTENDED_PAGES.get(game, []):
            source = f"https://{host}/us/{page}"
            label_maps = {}
            us_markup = ""
            try:
                for language, locale in locales.items():
                    page_text = fetch(f"https://{host}/{locale}/{page}").decode("utf-8", "replace")
                    if locale == "us":
                        us_markup = page_text
                    lang_map = {}
                    for slug, label_u, label_p in LABEL_LINK_RE.findall(page_text):
                        clean_s = html.unescape(slug).strip().lstrip("/")
                        clean_l = html.unescape(label_u or label_p).strip()
                        if clean_s and clean_l and clean_s not in lang_map:
                            lang_map[clean_s] = clean_l
                    label_maps[language] = lang_map
            except OSError as exc:
                if category == "base":
                    print(f"{game} base page {page} skipped: {exc}", flush=True)
                    continue
                raise

            before = len(entries)
            for href1, img_url, link_cls, href2, label_u, label_p in CARD_PAIR_RE.findall(us_markup):
                label_text = label_u or label_p
                slug = href2 or href1
                img_url = html.unescape(img_url)
                low_url = img_url.lower()
                low_cls = link_cls.lower()
                if category == "skill":
                    if "/gems/" not in low_url and "/skillicons/" not in low_url:
                        continue
                    group = _infer_poe1_gem_group(slug, low_url) if game == "poe1" else default_group
                elif category == "unique":
                    if "/2ditems/" not in low_url:
                        continue
                    group = _infer_unique_group(low_url)
                elif category == "base":
                    if "whiteitem" not in low_cls or "/2ditems/" not in low_url:
                        continue
                    group = default_group
                elif category == "passive":
                    if "/passives/" not in low_url and "/skillicons/" not in low_url:
                        continue
                    group = default_group
                else:
                    group = default_group

                clean_slug = html.unescape(slug).strip().lstrip("/")
                if clean_slug and clean_slug not in label_maps.get("en", {}):
                    label_maps.setdefault("en", {})[clean_slug] = html.unescape(label_text).strip()

                _register_entry(
                    entries, taken,
                    game=game, category=category, group=group,
                    slug=clean_slug, url=img_url, source=source,
                    host=host, label_maps=label_maps,
                )
            print(game, page, len(entries) - before, flush=True)

    result = list(entries.values())
    if version:
        for row in result:
            row["version"] = version
    return result


def _valid_webp_pure(data: bytes) -> bool:
    if len(data) < 28 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size + 8 > len(data) + 1:
        return False
    chunk = data[12:16]
    if chunk == b"VP8 ":
        # Keyframe start code 0x9d 0x01 0x2a at byte offset 23..26.
        return len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a"
    if chunk == b"VP8L":
        return len(data) >= 25 and data[20] == 0x2F
    if chunk == b"VP8X":
        return len(data) >= 30 and any(b != 0 for b in data[20:30])
    return False


def _valid_png_pure(data: bytes) -> bool:
    return (
        len(data) >= 33
        and data[:8] == b"\x89PNG\r\n\x1a\n"
        and data[12:16] == b"IHDR"
        and b"IEND" in data[-16:]
    )


def _valid_jpeg_pure(data: bytes) -> bool:
    if len(data) < 20 or data[:2] != b"\xff\xd8":
        return False
    # Verify JPEG segment structure contains at least one SOF header and ends with EOI (0xFFD9).
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    i = 2
    n = len(data)
    saw_sof = False
    while i < n:
        if data[i] != 0xFF:
            return False
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return False
        marker = data[i]
        i += 1
        if marker == 0xD9:
            return saw_sof
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > n:
            return False
        seg_len = struct.unpack_from(">H", data, i)[0]
        if seg_len < 2 or i + seg_len > n:
            return False
        if marker in sof_markers:
            if seg_len < 7:
                return False
            h, w = struct.unpack_from(">HH", data, i + 3)
            if h <= 0 or w <= 0:
                return False
            saw_sof = True
        if marker == 0xDA:
            # Entropy-coded scan data runs until EOI (0xFFD9); allow trailing whitespace/padding bytes.
            tail = data.rstrip(b"\x00 \t\r\n")
            return saw_sof and len(tail) >= i + seg_len and tail[-2:] == b"\xff\xd9"
        i += seg_len
    return False


def _valid_gif_pure(data: bytes) -> bool:
    if len(data) < 14 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return False
    w, h = struct.unpack_from("<HH", data, 6)
    tail = data.rstrip(b"\x00 \t\r\n")
    return w > 0 and h > 0 and len(tail) >= 14 and tail[-1] == 0x3B


def valid_image(path, data):
    expected = IMAGE_FORMATS.get(path.suffix.lower())
    if expected is None:
        return False
    # Pillow can decode the last frame even when the GIF trailer is missing.
    if expected == "GIF":
        if not _valid_gif_pure(data):
            return False
        if Image is None:
            return True
    if Image is None:
        if expected == "WEBP":
            return _valid_webp_pure(data)
        if expected == "PNG":
            return _valid_png_pure(data)
        if expected == "JPEG":
            return _valid_jpeg_pure(data)
        return False
    try:
        with Image.open(BytesIO(data), formats=[expected]) as image:
            image.verify()
        with Image.open(BytesIO(data), formats=[expected]) as image:
            for frame in range(getattr(image, "n_frames", 1)):
                image.seek(frame)
                image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    return True


def download(row, *, force_refresh=False, archive_version=""):
    path = ROOT / row["path"]
    try:
        existing = path.read_bytes() if path.is_file() else b""
        existing_valid = bool(existing) and valid_image(path, existing)
        if existing_valid and not force_refresh:
            data = existing
        else:
            data = fetch(row["url"], row["sources"][0])
            if not valid_image(path, data):
                raise ValueError(f"Cannot decode {path.suffix} image")
            if existing_valid and archive_version:
                old_sha = hashlib.sha256(existing).hexdigest()
                new_sha = hashlib.sha256(data).hexdigest()
                if old_sha != new_sha:
                    archived_rel = archive_icon_bytes(ROOT, row.get("game", "unknown"), archive_version, row["path"], existing)
                    record_archived_icon_version(row, archive_version, archived_rel, old_sha, "icon_updated")
            write_atomically(path, data)
        row.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        row.pop("error", None)
    except (OSError, ValueError) as error:
        row.pop("bytes", None)
        row.pop("sha256", None)
        row["error"] = str(error)
    return row


def icon_key(row):
    asset = urlsplit(row["url"])
    return row["game"], asset.hostname, asset.path.lower()


def merge_metadata(previous, current):
    merged = {**previous, **current}
    merged["sources"] = list(dict.fromkeys([*current["sources"], *previous.get("sources", [])]))
    if "names" in previous or "names" in current:
        merged["names"] = {**previous.get("names", {}), **current.get("names", {})}
    if "archived_versions" in previous or "archived_versions" in current:
        seen = set()
        combined = []
        for item in [*(previous.get("archived_versions") or []), *(current.get("archived_versions") or [])]:
            sig = (item.get("version"), item.get("sha256"))
            if sig not in seen:
                seen.add(sig)
                combined.append(item)
        merged["archived_versions"] = combined
    return merged


def merge_catalog_icons(rows, catalog=(), previous=(), overrides=(), *, refreshed_games=None, old_versions=None, new_versions=None):
    indexed = {icon_key(row): row for row in previous}
    seen_current_keys = set()
    for row in rows:
        key = icon_key(row)
        seen_current_keys.add(key)
        old = indexed.get(key, {})
        # Stable paths keep references to already published assets valid.
        merged = merge_metadata(old, {**row, "path": old.get("path", row["path"])})
        merged.pop("status", None)
        merged.pop("removed_in", None)
        indexed[key] = merged

    # Mark entries missing from a successfully refreshed game as archived instead of deleting them.
    override_keys = {icon_key(row) for row in overrides}
    catalog_keys = set()
    for record in catalog:
        icon = record.get("icon")
        if not icon:
            continue
        sources = record["sources"]
        entries = [sources[locale] for locale in ("zh_TW", "zh_CN", "en") if locale in sources]
        if not entries:
            raise ValueError(f"No localized source for {record['game']}/{record['id']}")
        entry = entries[0]
        row = {
            "game": record["game"], "category": record["category"], "group": "catalog",
            "id": record["id"], "path": icon["path"], "url": icon["url"],
            "sources": entries, "entry": entry, "names": record["names"],
        }
        key = icon_key(row)
        catalog_keys.add(key)
        if key in indexed:
            old = indexed[key]
            row = {**old, "path": row["path"], "names": row["names"],
                   "sources": [*old["sources"], *entries]}
        indexed[key] = merge_metadata(indexed.get(key, {}), row)

    for row in overrides:
        key = icon_key(row)
        indexed[key] = merge_metadata(indexed.get(key, {}), row)

    if refreshed_games:
        old_versions = old_versions or {}
        new_versions = new_versions or {}
        for key, row in list(indexed.items()):
            game = row.get("game")
            if game not in refreshed_games:
                continue
            if key in seen_current_keys or key in override_keys or key in catalog_keys:
                continue
            old_ver = old_versions.get(game) or row.get("version") or "previous"
            new_ver = new_versions.get(game) or old_ver
            if row.get("status") != "archived":
                row["status"] = "archived"
                row["archived_from"] = old_ver
                row["removed_in"] = new_ver
                local_file = ROOT / row["path"]
                if local_file.is_file():
                    raw = local_file.read_bytes()
                    arch_rel = archive_icon_bytes(ROOT, game, old_ver, row["path"], raw)
                    record_archived_icon_version(row, old_ver, arch_rel, hashlib.sha256(raw).hexdigest(), "removed_upstream")

    # Resolve any local path collisions (e.g. upstream CDN URL changed for the same filename across versions).
    by_path: dict[str, list[dict]] = {}
    for row in indexed.values():
        by_path.setdefault(row["path"].lower(), []).append(row)
    used_paths = set(by_path.keys())
    for low_p, group in by_path.items():
        if len(group) <= 1:
            continue
        # Keep the canonical path on the first active (non-archived) entry.
        group.sort(key=lambda r: (1 if r.get("status") == "archived" else 0, r.get("url", "")))
        for extra in group[1:]:
            if extra.get("status") == "archived" and extra.get("archived_versions"):
                arch_path = extra["archived_versions"][-1].get("path") or ""
                if arch_path and arch_path.lower() not in used_paths:
                    extra["path"] = arch_path
                    used_paths.add(arch_path.lower())
                    continue
            orig = PurePosixPath(extra["path"])
            h = hashlib.sha256(extra.get("url", "").encode("utf-8")).hexdigest()[:8]
            cand = str(orig.with_name(f"{orig.stem}-{h}{orig.suffix}"))
            n = 2
            while cand.lower() in used_paths:
                cand = str(orig.with_name(f"{orig.stem}-{h}-{n}{orig.suffix}"))
                n += 1
            extra["path"] = cand
            used_paths.add(cand.lower())

    return sorted(indexed.values(), key=lambda row: row["path"])


def verify_local(rows):
    failures = []
    for row in rows:
        path = ROOT / row["path"]
        try:
            data = path.read_bytes()
            if not valid_image(path, data):
                raise ValueError("invalid image")
            if len(data) != row.get("bytes") or hashlib.sha256(data).hexdigest() != row.get("sha256"):
                raise ValueError("index size or SHA-256 mismatch")
        except (OSError, ValueError) as error:
            failures.append((row["path"], str(error)))
    for path, error in failures:
        print(f"{path}: {error}")
    mode = "Pillow" if Image is not None else "pure-Python header check"
    print(f"Verified {len(rows) - len(failures)}/{len(rows)} local icons ({mode})")
    return bool(failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-local", action="store_true", help="Decode and hash existing assets without updating them")
    parser.add_argument("--heal-local", action="store_true", help="Offline repair index size/SHA-256 for existing valid local files that had prior decode errors")
    parser.add_argument("--core-only", action="store_true", help="Only refresh original currency/minimap/atlas directories")
    parser.add_argument("--games", nargs="+", choices=sorted(GAMES), default=list(GAMES), help="Games to refresh (default: poe1 poe2)")
    parser.add_argument("--poe1-version", help="Record target PoE1 version (e.g. 3.30) and archive prior version if changed")
    parser.add_argument("--poe2-version", help="Record target PoE2 version (e.g. 1.0.0) and archive prior version if changed")
    parser.add_argument("--force-refresh-images", action="store_true", help="Re-download existing icons to detect art changes and archive replaced binaries")
    args = parser.parse_args()
    index = ROOT / "icon-index.json"
    previous = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else []
    if args.heal_local:
        if not previous:
            parser.error("No existing icon index to heal")
        healed = 0
        for row in previous:
            if "error" not in row and row.get("bytes") and row.get("sha256"):
                continue
            path = ROOT / row["path"]
            if path.is_file():
                data = path.read_bytes()
                if valid_image(path, data):
                    row["bytes"] = len(data)
                    row["sha256"] = hashlib.sha256(data).hexdigest()
                    row.pop("error", None)
                    healed += 1
        if healed:
            write_atomically(index, (json.dumps(previous, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(f"Healed {healed} local icon index entries.")
        return verify_local(previous)
    if args.verify_local:
        if not previous:
            parser.error("No existing icon index to verify")
        return verify_local(previous)

    versions = load_versions(ROOT)
    old_versions = {g: versions.get(g, {}).get("version", "") for g in GAMES}
    new_versions = {
        "poe1": args.poe1_version or old_versions.get("poe1", "3.30"),
        "poe2": args.poe2_version or old_versions.get("poe2", "1.0.0"),
    }
    version_changed = {g: bool(old_versions[g] and old_versions[g] != new_versions[g]) for g in GAMES}
    include_extended = not args.core_only
    target_games = [(g, GAMES[g]) for g in args.games]

    def refresh(pair):
        game, host = pair
        try:
            try:
                rows = extract(game, host, include_extended=include_extended, version=new_versions[game])
            except TypeError:
                # Backward compatibility for tests monkeypatching extract(game, host).
                rows = extract(game, host)
            return game, rows, False
        except (OSError, ValueError) as error:
            print(f"{game} listing refresh failed, previous entries retained: {error}", flush=True)
            return game, [], True

    with ThreadPoolExecutor(max_workers=len(target_games)) as pool:
        listings = list(pool.map(refresh, target_games))

    refreshed_games = {game for game, _, failed in listings if not failed} if include_extended else set()
    overrides = json.loads((ROOT / "icon-overrides.json").read_text(encoding="utf-8"))
    rows = merge_catalog_icons(
        (row for _, listing, _ in listings for row in listing),
        (),
        previous,
        overrides,
        refreshed_games=refreshed_games if any(version_changed.values()) else set(),
        old_versions=old_versions,
        new_versions=new_versions,
    )
    if len({row["path"].lower() for row in rows}) != len(rows):
        raise ValueError("Conflicting local paths in icon sources")

    def _download_one(row):
        g = row.get("game", "")
        if row.get("status") == "archived":
            return download(row, force_refresh=False, archive_version="")
        in_target = g in args.games
        should_force = in_target and (args.force_refresh_images or version_changed.get(g, False))
        return download(row, force_refresh=should_force, archive_version=old_versions.get(g, ""))

    with ThreadPoolExecutor(max_workers=24) as pool:
        for count, _ in enumerate(pool.map(_download_one, rows), 1):
            if count % 200 == 0:
                print(f"{count}/{len(rows)}", flush=True)

    write_atomically(index, (json.dumps(rows, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    # Write version diff & archive snapshot whenever content changed or version bumped.
    for game in sorted(refreshed_games):
        diff = diff_icon_sets(previous, rows, game, old_versions.get(game) or new_versions[game], new_versions[game])
        c = diff["counts"]
        if version_changed.get(game) or c["added"] or c["icon_changed"] or c["archived_removed"]:
            rec = write_version_snapshot(ROOT, game, old_versions.get(game) or new_versions[game], new_versions[game], previous, diff)
            print(f"Archive diff saved for {game}: {rec['diff']} ({c})", flush=True)
        versions.setdefault(game, {})["version"] = new_versions[game]
        versions[game]["updated"] = dt.date.today().isoformat()
    if refreshed_games:
        save_versions(versions, ROOT)

    print(dict(Counter((row["game"], row.get("category", ""), row["group"], "error" not in row) for row in rows)))
    return any(failed for _, _, failed in listings) or any("error" in row for row in rows)


if __name__ == "__main__":
    raise SystemExit(main())
