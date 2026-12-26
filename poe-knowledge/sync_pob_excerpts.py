#!/usr/bin/env python3
"""Synchronize poe-knowledge/mechanics/poe{1,2}/pob/ Lua excerpts from Route A pob-bridge engines.

Single source of truth: tools/poe-kit/pob-bridge/engines/PoE{1,2}
Supports --verify to check that mechanics/poe{1,2}/pob/ matches the active local PoB engines without writing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from sync_storage import write_atomically

KNOWLEDGE_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = KNOWLEDGE_DIR.parent
ENGINES_ROOT = WORKSPACE_ROOT / "tools" / "poe-kit" / "pob-bridge" / "engines"

SPECS = (
    ("poe1", "PoE1", "manifest.json"),
    ("poe2", "PoE2", "snapshot.json"),
)


def read_engine_meta(engine_dir: Path) -> tuple[str, str]:
    manifest_xml = engine_dir / "manifest.xml"
    ver = ""
    if manifest_xml.is_file():
        root = ET.fromstring(manifest_xml.read_text(encoding="utf-8"))
        v_el = root.find("Version")
        if v_el is not None:
            ver = (v_el.attrib.get("number") or "").strip()
    gv_lua = engine_dir / "GameVersions.lua"
    if not gv_lua.is_file():
        gv_lua = engine_dir / "src" / "GameVersions.lua"
    latest_tree = ""
    if gv_lua.is_file():
        txt = gv_lua.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'latestTreeVersion\s*=\s*"([^"]+)"', txt)
        if m:
            latest_tree = m.group(1)
        else:
            versions = re.findall(r'\[\s*"(\d+_\d+)"\s*\]\s*=\s*\{', txt)
            if versions:
                latest_tree = versions[-1]
    return ver, latest_tree


def sync_or_verify(verify_only: bool = False) -> int:
    drifts: list[str] = []
    today = dt.date.today().isoformat()

    for game, eng_sub, meta_filename in SPECS:
        engine_dir = ENGINES_ROOT / eng_sub
        pob_dir = KNOWLEDGE_DIR / "mechanics" / game / "pob"
        meta_path = pob_dir / meta_filename
        if not engine_dir.is_dir():
            drifts.append(f"{game}: missing engine directory {engine_dir}")
            continue
        if not meta_path.is_file():
            drifts.append(f"{game}: missing {meta_path}")
            continue

        pob_ver, latest_tree = read_engine_meta(engine_dir)
        tree_dot = latest_tree.replace("_", ".") if latest_tree else ""
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        files = meta.get("files") or []

        changed_files = 0
        for entry in files:
            rel = entry.get("path", "")
            if not rel:
                continue
            dst = pob_dir / rel
            src = engine_dir / rel
            if not src.is_file() and rel.startswith("src/"):
                src = engine_dir / rel[4:]
            if not src.is_file():
                # Keep static license/changelog files already stored in pob_dir
                if dst.is_file():
                    raw = dst.read_bytes()
                    entry["bytes"] = len(raw)
                    entry["sha256"] = hashlib.sha256(raw).hexdigest()
                else:
                    drifts.append(f"{game}: missing excerpt file {rel}")
                continue

            src_bytes = src.read_bytes()
            src_sha = hashlib.sha256(src_bytes).hexdigest()
            dst_bytes = dst.read_bytes() if dst.is_file() else None
            dst_sha = hashlib.sha256(dst_bytes).hexdigest() if dst_bytes is not None else ""

            if dst_sha != src_sha or entry.get("sha256") != src_sha:
                if verify_only:
                    drifts.append(f"{game}/{rel}: excerpt SHA-256 drifted from Route A engine ({eng_sub} v{pob_ver})")
                else:
                    write_atomically(dst, src_bytes)
                    entry["bytes"] = len(src_bytes)
                    entry["sha256"] = src_sha
                    changed_files += 1

        if game == "poe1":
            expected_release = f"v{pob_ver}" if pob_ver and not pob_ver.startswith("v") else pob_ver
            if verify_only:
                if expected_release and meta.get("release") != expected_release:
                    drifts.append(f"poe1 manifest release={meta.get('release')} != {expected_release}")
                if tree_dot and meta.get("tree_version") != tree_dot:
                    drifts.append(f"poe1 manifest tree_version={meta.get('tree_version')} != {tree_dot}")
            else:
                if expected_release:
                    meta["release"] = expected_release
                if tree_dot:
                    meta["tree_version"] = tree_dot
                meta["synced_from"] = f"tools/poe-kit/pob-bridge/engines/{eng_sub}"
                meta["retrieved_on"] = today
                write_atomically(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        else:
            expected_release = f"v{pob_ver}" if pob_ver and not pob_ver.startswith("v") else pob_ver
            if verify_only:
                if expected_release and meta.get("latestStableRelease") != expected_release:
                    drifts.append(f"poe2 snapshot latestStableRelease={meta.get('latestStableRelease')} != {expected_release}")
                if latest_tree and meta.get("treeVersion") != latest_tree:
                    drifts.append(f"poe2 snapshot treeVersion={meta.get('treeVersion')} != {latest_tree}")
            else:
                if expected_release:
                    meta["latestStableRelease"] = expected_release
                    meta["version"] = expected_release
                if latest_tree:
                    meta["treeVersion"] = latest_tree
                    meta["tree_version"] = tree_dot
                meta["synced_from"] = f"tools/poe-kit/pob-bridge/engines/{eng_sub}"
                meta["checked"] = today
                write_atomically(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

        if not verify_only:
            print(f"[SYNCED] {game}: engine={eng_sub} v{pob_ver} (tree={latest_tree}), updated_files={changed_files}/{len(files)}")

    if verify_only:
        if drifts:
            for d in drifts:
                print(f"[DRIFT] {d}")
            return 1
        print("Verified poe1 & poe2 PoB excerpts match Route A pob-bridge engines.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify excerpts match Route A pob-bridge engines without writing")
    args = parser.parse_args()
    return sync_or_verify(verify_only=args.verify)


if __name__ == "__main__":
    raise SystemExit(main())
