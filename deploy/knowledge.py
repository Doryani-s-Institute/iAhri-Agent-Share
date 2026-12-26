"""Install a small, optional data layer and report the verified local coverage."""
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

TYPES = ("unique", "skill", "spirit", "support", "keystone", "notable", "ascendancy")
TOPICS = {"mechanics": ("Damage", "Armour", "Skill gem"), "crafting": ("Chaos Orb", "Essence")}


def install(kb, opts, root=None):
    """Only starter downloads are best effort. Explicit full imports remain strict."""
    failed = []
    starter = not (opts.Offline or opts.SkipStarter)

    def attempt(label, script, *args):
        try:
            kb(script, *args, "--starter")
        except subprocess.CalledProcessError:
            failed.append(label)
            print(f"基础资料未补齐（{label}），继续安装。稍后可重跑 ./install.ps1。", flush=True)

    if opts.Icons:
        kb("sync_icons.py")
    if opts.Knowledge:
        kb("sync_mods.py")
        kb("kb/sync_base.py")
        for mode in ("--skill-details", "--support-details", "--jewel-pools", "--link-granted"):
            kb("kb/sync_base.py", mode)
    else:
        if starter:
            attempt("PoE2", "kb/sync_base.py")
        # A routine reinstall must not rebuild an existing user's local mod index.
        if opts.Icons or root is None or not (root / "kb/poe2_trilingual.db").is_file():
            kb("kb/sync_base.py", "--refresh-local-only")
    for section in TOPICS:
        if opts.Wiki:
            kb("sync_mechanics_wiki.py", "--section", section)
        elif starter:
            attempt(section, "sync_mechanics_wiki.py", "--section", section)
    if opts.Foundry:
        kb("kb/sync_extended.py", "--from-foundry", opts.Foundry)
    return failed


def _json(path, empty):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else empty


def wiki_status(root, game, required):
    groups = _json(root / "wiki-topics.json", {}).get(game, {})
    expected = {name for group in groups.values() for name in group}
    folder = root / game
    rows = _json(folder / "wiki-index.json", {}).get("articles", [])
    ready = set()
    for row in rows:
        relative = row.get("path", "")
        path = (root / relative).resolve()
        if (row.get("stale") or not path.is_relative_to((folder / "wiki").resolve())
                or not path.is_file()):
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() == row.get("sha256"):
            ready.add(row["topic"])
    return {"available": len(ready & expected), "total": len(expected),
            "missing_starter": sorted(set(required) - ready), "missing": sorted(expected - ready)}


def inspect(kb, opts, failed):
    version = _json(kb / "versions.json", {}).get("poe2", {}).get("version", "")
    counts = {}
    details = mods = 0
    extensions = []
    db = kb / "kb/poe2_trilingual.db"
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            counts = dict(conn.execute("SELECT entity_type, count(*) FROM entities "
                                       "WHERE patch_version=? GROUP BY entity_type", (version,)))
            details = conn.execute("SELECT count(*) FROM entities WHERE patch_version=? "
                                   "AND detail_fetched_at!='' AND detail_json!=''", (version,)).fetchone()[0]
            mods = conn.execute("SELECT count(*) FROM local_mods WHERE patch_version=?", (version,)).fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("anoints", "bases", "skill_levels", "endgame_entries", "vaal_enchants",
                          "emotions", "ascendancy_choices", "class_tree_overrides"):
                if table in tables and conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    extensions.append(table)
    wiki = {f"{game}/{section}": wiki_status(kb / section, game, topics)
            for game in ("poe1", "poe2") for section, topics in TOPICS.items()}
    missing = sorted(set(TYPES) - set(counts))
    available = bool(version and not failed and not missing and not any(r["missing_starter"] for r in wiki.values()))
    return dict(timestamp=datetime.now(timezone.utc).isoformat(), version=version,
                mode="offline" if opts.Offline else "skip-starter" if opts.SkipStarter else "online",
                starter_ready=available, failed_steps=failed, entities=counts, missing_types=missing,
                details_with_timestamp=details, local_mods=mods, icons=len(_json(kb / "icon-index.json", [])),
                extension_tables=extensions, wiki=wiki)


def report(kb, local, opts, failed):
    status = inspect(kb, opts, failed)
    out = local / "knowledge-status.json"
    with tempfile.NamedTemporaryFile(dir=local, mode="w", encoding="utf-8", delete=False) as fh:
        json.dump(status, fh, indent=2, ensure_ascii=False)
    try:
        os.replace(fh.name, out)
    finally:
        Path(fh.name).unlink(missing_ok=True)
    print("\n基础资料已就绪" if status["starter_ready"] else "\n基础资料尚未齐备。联网后重跑 ./install.ps1 可补缺。")
    print(f"PoE2 {status['version']} 本机索引 {sum(status['entities'].values())} 条，"
          f"带详情时间戳 {status['details_with_timestamp']} 条，词缀 {status['local_mods']} 条，"
          f"图标索引 {status['icons']} 条，扩展表有数据 {len(status['extension_tables'])}/8。")
    if status["missing_types"]:
        print("缺少类别", ", ".join(status["missing_types"]))
    for key, row in status["wiki"].items():
        pending = "，缺基础篇目 " + ", ".join(row["missing_starter"]) if row["missing_starter"] else ""
        print(f"Wiki {key} 已有 {row['available']}/{row['total']} 篇{pending}")
    print("基础安装不含全量资料。缺项见 .local/knowledge-status.json。可先使用，按需运行 ./install.ps1 并指定所需选项。")
    print("-Wiki 补齐登记主题，-Knowledge 同步词缀和完整底座及批量详情，-Icons 下载图标，-Foundry 路径导入自备扩展。")
    print("列表仅查本机。工作台搜索可能自动打开首条结果。打开已收录条目时，缺少的详情会尝试联网，三语校验成功后自动存入本机并优先复用。")
    print("未收录的类别需另行同步。仅查本机可用 detail --offline 或启动前设置 POE_KB_OFFLINE=1。")
    print("是否补充可选资料？请告诉 Agent 需要的项目，也可以稍后再选。")
    return status
