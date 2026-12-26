#!/usr/bin/env python3
"""
PoE 攻略审阅稿自动化体检脚本（面向公开读者交付前门禁）

检查项（拦截真实复发错误）：
  1. 内部工具与台账黑话（路线 A / 无头 PoB / passive-solver / pob_bridge / POE-xx 等）
  2. 对话草稿残留（对照你截图 / 你当前实机 / 之前踩过的老坑 等）
  3. 模拟与实测混淆（「实测面板」「实测均伤」但全文未标注游戏实跑/录像来源）
  4. 同文专名漂移（混用 冰冷同調/調和、冰冷曝曬/冰霜曝曬、時間掌控/專精、增幅光環/擴大範圍 等）
  5. 绝对化与夸大措辞警告（全程 0 蓝耗 / 全面碾压 / 白嫖 / 轻轻松松 / 彻底压死）
  6. 文档版式规范（DOC-02 禁止数字点号标题如 `### 1. `，以及页脚署名 `iAhri-Agent-Share`）

用法：
  python tools/poe-kit/audit_guide.py <guide.md> [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


INTERNAL_JARGON_PATTERNS = [
    (r"路线\s*A", "内部工具话术：路线 A"),
    (r"无头\s*PoB", "内部工具话术：无头 PoB"),
    (r"passive[-_]solver", "内部工具名：passive-solver"),
    (r"pob_bridge", "内部工具名：pob_bridge"),
    (r"本机验算", "内部流程措辞：本机验算"),
    (r"\b(?:POE|DOC|TOOL|VID)-\d+\b", "内部问题台账编号"),
]

CONVERSATION_RESIDUE_PATTERNS = [
    (r"对照你截图", "对话草稿残留：对照你截图"),
    (r"你当前实机", "对话草稿残留：你当前实机"),
    (r"之前踩过的.{0,8}坑", "对话草稿残留：之前踩过的坑"),
    (r"按你的.{0,6}条意见", "对话草稿残留：按你的意见"),
]

SIM_LIVE_CONFLATION_PATTERNS = [
    (r"实测面板", "将 PoB 模拟写作「实测面板」（应写「PoB 模拟面板」或附游戏实跑录像证据）"),
    (r"实测均伤", "将 PoB 模拟写作「实测均伤」（应写「PoB 模拟均伤」或附游戏实跑录像证据）"),
    (r"实测对比", "「实测对比」须确认是否真有游戏实跑；若仅为 PoB 模拟请改写「PoB 模拟对比」"),
]

# 同篇攻略中若同时出现多个变体则直接报错（专名漂移）
TERMINOLOGY_DRIFT_GROUPS = [
    ("冰冷調和/冰冷同調", ["冰冷調和", "冰冷同調"]),
    ("冰冷曝曬/冰霜曝曬", ["冰冷曝曬", "冰霜曝曬"]),
    ("時間掌控/時間專精", ["時間掌控", "時間專精"]),
    ("增幅光環/擴大範圍（需区分两个不同辅助）", ["增幅光環 II", "擴大範圍 II"]),
]

OVERCLAIM_WARNING_PATTERNS = [
    (r"全程\s*0\s*蓝耗", "绝对化描述「全程 0 蓝耗」（若含持续耗蓝技能如海妖之鱗，须改写为主力爆炸循环不主动耗蓝）"),
    (r"全面碾压", "绝对化结论「全面碾压」（建议按场景拆分优劣边界）"),
    (r"白嫖", "口语夸张词「白嫖」"),
    (r"轻轻松松", "口语夸张词「轻轻松松」"),
    (r"彻底压死", "绝对化口语「彻底压死」"),
    (r"全面拉满", "绝对化口语「全面拉满」"),
]


def audit_markdown(text: str, check_footer: bool = True) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    lines = text.splitlines()

    def scan(patterns: list[tuple[str, str]], target_list: list[dict], code: str) -> None:
        for pat, desc in patterns:
            for idx, line in enumerate(lines, 1):
                if re.search(pat, line, re.IGNORECASE):
                    target_list.append({
                        "code": code,
                        "line": idx,
                        "message": desc,
                        "snippet": line.strip()[:100],
                    })

    scan(INTERNAL_JARGON_PATTERNS, errors, "INTERNAL_JARGON")
    scan(CONVERSATION_RESIDUE_PATTERNS, errors, "CONVERSATION_RESIDUE")
    scan(SIM_LIVE_CONFLATION_PATTERNS, warnings, "SIM_LIVE_CONFLATION")
    scan(OVERCLAIM_WARNING_PATTERNS, warnings, "OVERCLAIM_TONE")

    # Check mixed terminology drift in the same file
    for label, variants in TERMINOLOGY_DRIFT_GROUPS:
        found = [v for v in variants if v in text]
        if len(found) >= 2:
            errors.append({
                "code": "TERMINOLOGY_DRIFT",
                "line": 0,
                "message": f"同篇混用专名变体（{label}）：同时出现 {', '.join(found)}",
                "snippet": "",
            })

    # DOC-02: No Markdown heading starting with digit + dot (e.g. `### 1. `)
    for idx, line in enumerate(lines, 1):
        if re.match(r"^#{1,6}\s+\d+\.\s+", line):
            errors.append({
                "code": "DOC02_DIGIT_DOT_HEADING",
                "line": idx,
                "message": "违反 DOC-02：标题以数字+点号开头（易被文档误判为有序列表）",
                "snippet": line.strip()[:100],
            })

    if check_footer and "iAhri-Agent-Share" not in text:
        errors.append({
            "code": "MISSING_FOOTER_SIGNATURE",
            "line": 0,
            "message": "缺少规范页脚署名：iAhri-Agent-Share",
            "snippet": "",
        })

    return {
        "passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="PoE 攻略审阅稿自动化体检脚本")
    parser.add_argument("path", help="待检 Markdown 攻略路径")
    parser.add_argument("--strict", action="store_true", help="将 warning 也视为失败（exit 1）")
    parser.add_argument("--no-footer", action="store_true", help="跳过页脚署名检查")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = parser.parse_args()

    fp = Path(args.path)
    if not fp.exists():
        print(f"File not found: {fp}", file=sys.stderr)
        sys.exit(2)

    res = audit_markdown(fp.read_text(encoding="utf-8"), check_footer=not args.no_footer)
    res["file"] = str(fp.resolve())

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["passed"] and (not args.strict or res["warning_count"] == 0) else "FAIL"
        print(f"[{status}] {fp.name} | errors={res['error_count']} warnings={res['warning_count']}")
        for e in res["errors"]:
            loc = f"L{e['line']}" if e["line"] else "GLOBAL"
            print(f"  [ERROR] {e['code']} ({loc}): {e['message']}")
        for w in res["warnings"]:
            loc = f"L{w['line']}" if w["line"] else "GLOBAL"
            print(f"  [WARN]  {w['code']} ({loc}): {w['message']}")

    if not res["passed"] or (args.strict and res["warning_count"] > 0):
        sys.exit(1)


if __name__ == "__main__":
    main()
