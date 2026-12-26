#!/usr/bin/env python3
"""
PoE2 三语知识库结构自检门禁（data_health.py）

校验数据结构不变量（字段完整性、三语覆盖、版本一致性、扩展表规模下限、
已下架辅助宝石残留、涂油配方 3 瓶校验、图标磁盘落地率），不锁死赛季数值。

用法：
  python poe-knowledge/kb/data_health.py
  python poe-knowledge/kb/data_health.py --quiet
  python poe-knowledge/kb/data_health.py --json
  python poe-knowledge/kb/data_health.py --no-assets

退出码：0 = 无 error；1 = 存在至少 1 个 error；2 = 数据库无法读取。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

KB_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = KB_DIR.parent
WORKSPACE_ROOT = KNOWLEDGE_DIR.parent
DB_PATH = KB_DIR / "poe2_trilingual.db"
VERSIONS_PATH = KNOWLEDGE_DIR / "versions.json"
ARCHIVE_DIR = KNOWLEDGE_DIR / "archive" / "poe2"

ERROR = "error"
WARN = "warn"

MIN_ENTITY_COUNTS = {
    "unique": (450, "暗金装备"),
    "skill": (400, "技能宝石"),
    "support": (500, "在役辅助宝石"),
    "spirit": (50, "精魂宝石"),
    "notable": (900, "核心天赋"),
    "keystone": (30, "关键天赋"),
    "ascendancy": (200, "升华天赋"),
}

MIN_EXTENDED_COUNTS = {
    "local_mods": (20000, "装备词缀"),
    "vaal_enchants": (300, "瓦尔宝珠腐化附魔"),
    "emotions": (25, "液化情感"),
    "anoints": (900, "涂油配方"),
    "bases": (1500, "装备底材"),
    "skill_levels": (15000, "技能 1-40 级数值表"),
    "endgame_entries": (1800, "终局百科条目"),
    "ascendancy_choices": (10, "升华分支可选效果"),
    "class_tree_overrides": (150, "12 职业专属出门覆盖"),
}

MISSING_ICON_ERROR_RATIO = 0.08


@dataclass(frozen=True)
class Issue:
    code: str
    level: str
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.code}: {self.message}"


def _sample(items: list[str], limit: int = 5) -> str:
    shown = items[:limit]
    rest = max(0, len(items) - limit)
    return "、".join(shown) + (f" …（另有 {rest} 项）" if rest else "")


def load_active_version() -> str:
    try:
        data = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
        return str((data.get("poe2") or {}).get("version") or "")
    except Exception:
        return ""


def run_health_check(check_assets: bool = True) -> dict:
    issues: list[Issue] = []
    if not DB_PATH.exists():
        return {"ok": False, "exit_code": 2, "issues": [asdict(Issue("db.missing", ERROR, f"数据库不存在: {DB_PATH}"))]}

    try:
        con = sqlite3.connect(str(DB_PATH))
        cur = con.cursor()
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    except Exception as exc:
        return {"ok": False, "exit_code": 2, "issues": [asdict(Issue("db.unreadable", ERROR, str(exc)))]}

    try:
        active_ver = load_active_version()
        meta = dict(cur.execute("SELECT key, value FROM meta").fetchall()) if "meta" in tables else {}
        ext_ver = meta.get("extended_version", "")
        db_ver = meta.get("patch_version", "")

        # 1. 版本对齐检查
        if active_ver and ext_ver and ext_ver != active_ver:
            issues.append(Issue("version.extended_mismatch", WARN, f"extended_version={ext_ver} 与 versions.json({active_ver}) 不一致"))
        if active_ver and db_ver and db_ver != active_ver:
            issues.append(Issue("version.base_mismatch", WARN, f"patch_version={db_ver} 与 versions.json({active_ver}) 不一致"))

        # 2. 核心实体规模与三语完整性
        if "entities" not in tables:
            issues.append(Issue("schema.missing_entities", ERROR, "缺少核心表 entities"))
        else:
            ecounts = dict(cur.execute("SELECT entity_type, COUNT(*) FROM entities GROUP BY entity_type").fetchall())
            for etype, (minimum, label) in MIN_ENTITY_COUNTS.items():
                cnt = ecounts.get(etype, 0)
                if cnt < minimum:
                    issues.append(Issue(f"scale.entity.{etype}", WARN, f"{label} 仅 {cnt} 条，低于预期下限 {minimum}"))

            # 空名 / 缺三语
            missing_names = [
                f"{r[0]}:{r[1]}"
                for r in cur.execute(
                    "SELECT entity_type, slug FROM entities WHERE coalesce(name_tw,'')='' OR coalesce(name_cn,'')='' OR coalesce(name_en,'')=''"
                ).fetchall()
            ]
            if missing_names:
                issues.append(Issue("trilingual.missing_name", ERROR, f"存在缺少繁/简/英名称的实体（{len(missing_names)} 条）：{_sample(missing_names)}"))

            # 重复 (entity_type, slug)
            dups = [
                f"{r[0]}:{r[1]}({r[2]})"
                for r in cur.execute(
                    "SELECT entity_type, slug, COUNT(*) c FROM entities GROUP BY entity_type, slug HAVING c > 1"
                ).fetchall()
            ]
            if dups:
                issues.append(Issue("entity.duplicate_key", ERROR, f"存在重复 (entity_type, slug)：{_sample(dups)}"))

            # 检查归档的已下架辅助宝石是否残留回活跃表
            arch_removed = ARCHIVE_DIR / (active_ver or "1.0.1") / "removed_supports.json"
            if arch_removed.exists():
                removed_data = json.loads(arch_removed.read_text(encoding="utf-8"))
                removed_slugs = {x["slug"] for x in removed_data.get("items", []) if x.get("slug")}
                active_sup_slugs = {r[0] for r in cur.execute("SELECT slug FROM entities WHERE entity_type='support'").fetchall()}
                leaked = sorted(removed_slugs & active_sup_slugs)
                if leaked:
                    issues.append(Issue("support.removed_leaked", ERROR, f"已下架辅助宝石残留在活跃表（{len(leaked)} 条）：{_sample(leaked)}"))

            # 检查 1.0.1 关键装备授予技能是否存在
            required_granted = ("Arohonguis_Bloodmoon", "Graven_Stakes", "His_Grave_Command")
            present_skills = {r[0] for r in cur.execute("SELECT slug FROM entities WHERE entity_type IN ('skill','spirit')").fetchall()}
            missing_granted = [s for s in required_granted if s not in present_skills]
            if missing_granted:
                issues.append(Issue("skill.missing_granted", ERROR, f"缺失关键装备授予技能：{_sample(missing_granted)}"))

            # 本地图标落地率
            if check_assets:
                icon_rows = cur.execute("SELECT slug, icon_local FROM entities WHERE coalesce(icon_local,'') != ''").fetchall()
                missing_icons = [
                    f"{slug}({p})"
                    for slug, p in icon_rows
                    if not (WORKSPACE_ROOT / p).exists() and not (KNOWLEDGE_DIR / p).exists()
                ]
                if icon_rows:
                    ratio = len(missing_icons) / len(icon_rows)
                    if ratio > MISSING_ICON_ERROR_RATIO:
                        issues.append(Issue("assets.missing_icons", ERROR, f"本地图标缺失 {len(missing_icons)}/{len(icon_rows)} ({ratio:.1%})：{_sample(missing_icons)}"))
                    elif missing_icons:
                        issues.append(Issue("assets.missing_icons", WARN, f"少量本地图标未落地 {len(missing_icons)}/{len(icon_rows)} ({ratio:.1%})：{_sample(missing_icons)}"))

        # 3. 扩展表规模与结构不变量
        for tbl, (minimum, label) in MIN_EXTENDED_COUNTS.items():
            if tbl not in tables:
                issues.append(Issue(f"schema.missing_{tbl}", ERROR, f"缺少扩展表 {tbl}（{label}）"))
                continue
            cnt = cur.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
            if cnt < minimum:
                issues.append(Issue(f"scale.{tbl}", WARN, f"{label} ({tbl}) 仅 {cnt} 条，低于预期下限 {minimum}"))

        # 4. 涂油配方完整性（必须 3 瓶且在 emotions 中可解析）
        if "anoints" in tables and "emotions" in tables:
            valid_emo = {r[0] for r in cur.execute("SELECT slug FROM emotions").fetchall()}
            bad_recipes: list[str] = []
            for slug, ej in cur.execute("SELECT slug, emotion_slugs_json FROM anoints").fetchall():
                try:
                    arr = json.loads(ej or "[]")
                except Exception:
                    arr = []
                if len(arr) != 3 or any(e not in valid_emo for e in arr):
                    bad_recipes.append(slug)
            if bad_recipes:
                issues.append(Issue("anoint.invalid_recipe", ERROR, f"涂油配方异常（非 3 瓶或引用未知情感，共 {len(bad_recipes)} 条）：{_sample(bad_recipes)}"))

        # 5. 瓦尔附魔非空文本检查
        if "vaal_enchants" in tables:
            empty_vaal = cur.execute(
                "SELECT COUNT(*) FROM vaal_enchants WHERE coalesce(text_tw,'')='' OR coalesce(text_cn,'')='' OR coalesce(text_en,'')=''"
            ).fetchone()[0]
            if empty_vaal:
                issues.append(Issue("vaal.empty_text", ERROR, f"瓦尔附魔存在 {empty_vaal} 条空三语文本"))

        # 6. FTS5 索引可用性
        if "entities_fts" in tables:
            try:
                cur.execute("SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH 'Mageblood'").fetchone()
            except Exception as exc:
                issues.append(Issue("fts.broken", ERROR, f"entities_fts 全文索引查询异常: {exc}"))
    finally:
        con.close()

    errors = [i for i in issues if i.level == ERROR]
    warns = [i for i in issues if i.level == WARN]
    return {
        "ok": len(errors) == 0,
        "exit_code": 1 if errors else 0,
        "error_count": len(errors),
        "warn_count": len(warns),
        "issues": [asdict(i) for i in issues],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="PoE2 三语知识库结构自检门禁")
    ap.add_argument("--quiet", action="store_true", help="仅输出结论摘要")
    ap.add_argument("--json", action="store_true", help="输出 JSON 格式报告")
    ap.add_argument("--no-assets", action="store_true", help="跳过本地图标磁盘存在性检查")
    args = ap.parse_args()

    report = run_health_check(check_assets=not args.no_assets)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.quiet:
        status = "PASS" if report["ok"] else "FAIL"
        print(f"[{status}] poe2_trilingual.db: {report.get('error_count', 0)} error / {report.get('warn_count', 0)} warn")
    else:
        status = "PASS" if report["ok"] else "FAIL"
        print(f"=== PoE2 Trilingual KB Health Check: {status} ({report.get('error_count', 0)} error / {report.get('warn_count', 0)} warn) ===")
        for item in report["issues"]:
            print(f"  [{item['level']}] {item['code']}: {item['message']}")
    sys.exit(report["exit_code"])


if __name__ == "__main__":
    main()
