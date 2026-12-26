#!/usr/bin/env python3
"""
PoE2 三语两层检索引擎（通用机制硬门槛 + 噪声黑名单 + 简中缺翻自动补全 + 技能标签云 + 二跳联动图谱）

第一层：本地 SQLite 毫秒级三语联查（支持繁/简/英/俗称任意输入，输出按 lang=tw|cn|en 完整切换）
        借鉴 poe2-foundry search_mechanism 的三道硬门槛与噪声短语黑名单，适用于魔力/生命/护盾/
        护甲/闪避/暴击/精魂/召唤/荆棘等全机制；支持 strict（精选硬门槛，默认）与 broad（宽松全词）。
第二层：版本校验（对比 poe-knowledge/versions.json）+ 按需联网抓取三语深度详情（含技能
        推荐辅助宝石 T1-T5、瓦尔栽培词池）并自动归档写回 SQLite，同时返回「與此條目強聯動」二跳图谱。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import html as html_lib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KB_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = KB_DIR.parent
DB_PATH = KB_DIR / "poe2_trilingual.db"
VERSIONS_PATH = KNOWLEDGE_DIR / "versions.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}

# =====================================================================
# 轻量零依赖 繁 -> 简 转换器（用于补齐 poe2db.tw/cn 缺翻英文或残留繁体字）
# =====================================================================
# 精确成对 繁 -> 简 字典（每一对显式配对，零错位风险）
_TW_PHRASE_TO_CN = (
    ("引導", "吟唱"),
    ("能量護盾", "能量护盾"),
    ("最大魔力", "魔力上限"),
    ("最大生命", "生命上限"),
    ("暴擊機率", "暴击几率"),
    ("暴擊率", "暴击率"),
    ("法術傷害", "法术伤害"),
    ("異常狀態", "异常状态"),
    ("瓦爾栽培", "瓦尔栽培"),
    ("推薦輔助寶石", "推荐辅助宝石"),
    ("品質額外效果", "品质额外效果"),
    ("永恆凝視", "永恒凝视"),
    ("獻祭之心", "献祭之心"),
    ("地印之環", "靛蓝之冠"),
    ("心靈昇華", "心灵升华"),
    ("異能魔力", "异能魔力"),
    ("召喚物", "召唤生物"),
    ("範圍效果", "效果区域"),
    ("非引導", "非吟唱"),
)
_TW_CHAR_MAP: dict[str, str] = {
    "護": "护", "盾": "盾", "術": "术", "擊": "击", "機": "机", "傷": "伤", "異": "异", "狀": "状",
    "態": "态", "爾": "尔", "薦": "荐", "輔": "辅", "寶": "宝", "質": "质", "額": "额", "恆": "恒",
    "視": "视", "獻": "献", "環": "环", "靈": "灵", "昇": "升", "華": "华", "喚": "唤", "範": "范",
    "圍": "围", "閃": "闪", "電": "电", "凍": "冻", "緩": "缓", "點": "点", "燃": "燃", "燒": "烧",
    "鎧": "铠", "裝": "装", "備": "备", "詞": "词", "綴": "缀", "賦": "赋", "氣": "气", "總": "总",
    "數": "数", "量": "量", "層": "层", "個": "个", "與": "与", "為": "为", "無": "无", "對": "对",
    "從": "从", "後": "后", "時": "时", "於": "于", "將": "将", "會": "会", "當": "当", "處": "处",
    "這": "这", "該": "该", "進": "进", "過": "过", "還": "还", "讓": "让", "給": "给", "體": "体",
    "頭": "头", "項": "项", "鍊": "链", "腕": "腕", "戰": "战", "遊": "游", "俠": "侠", "師": "师",
    "聖": "圣", "儀": "仪", "殘": "残", "跡": "迹", "風": "风", "雲": "云", "餘": "余", "轉": "转",
    "換": "换", "當": "当", "動": "动", "觸": "触", "發": "发", "冷": "冷", "卻": "却", "持": "持",
    "續": "续", "間": "间", "移": "移", "離": "离", "減": "减", "少": "少", "增": "增", "強": "强",
    "獲": "获", "額": "额", "藥": "药", "劑": "剂", "復": "复", "恢": "恢", "詛": "诅", "咒": "咒",
    "圖": "图", "騰": "腾", "擋": "挡", "荊": "荆", "棘": "棘", "雙": "双", "視": "视", "無法": "无法",
    "費": "费", "貧": "贫", "滿": "满", "高": "高", "極": "极", "鐵": "铁", "鋼": "钢", "鋒": "锋",
    "銳": "锐", "堅": "坚", "毅": "毅", "韌": "韧", "脈": "脉", "輪": "轮", "衝": "冲", "響": "响",
    "導": "导", "變": "变", "聯": "联", "網": "网", "庫": "库", "歸": "归", "檔": "档", "驗": "验",
    "標": "标", "籤": "签", "詳": "详", "檢": "检", "篩": "筛", "選": "选", "歷": "历", "記": "记",
    "錄": "录", "鍵": "键", "構": "构", "築": "筑", "純": "纯", "編": "编", "頁": "页", "載": "载",
    "顯": "显", "關": "关", "開": "开", "閉": "闭", "啟": "启", "僅": "仅", "專": "专", "類": "类",
    "別": "别", "級": "级", "階": "阶", "語": "语", "簡": "简", "繁": "繁", "譯": "译", "註": "注",
    "釋": "释", "設": "设", "置": "置", "統": "统", "計": "计", "稱": "称", "號": "号", "碼": "码",
    "敵": "敌", "敗": "败", "殺": "杀", "損": "损", "壞": "坏", "破": "破", "碎": "碎", "貫": "贯",
    "穿": "穿", "疊": "叠", "達": "达", "實": "实", "際": "际", "節": "节", "組": "组", "件": "件",
    "藍": "蓝", "紅": "红", "綠": "绿", "黃": "黄", "黑": "黑", "白": "白", "銀": "银", "銅": "铜",
    "龍": "龙", "鳳": "凤", "獸": "兽", "惡": "恶", "鬼": "鬼", "獵": "猎", "術": "术", "衛": "卫",
    "軍": "军", "團": "团", "隊": "队", "陣": "阵", "營": "营", "國": "国", "議": "议", "會": "会",
    "夢": "梦", "語": "语", "痕": "痕", "渦": "涡", "漩": "漩", "穹": "穹", "畸": "畸", "潔": "洁",
    "淨": "净", "滌": "涤", "煉": "炼", "鑄": "铸", "鍛": "锻", "銘": "铭", "紋": "纹", "印": "印",
    "記": "记", "契": "契", "約": "约", "協": "协", "調": "调", "諧": "谐", "鳴": "鸣", "嘯": "啸",
    "轟": "轰", "震": "震", "裂": "裂", "崩": "崩", "殞": "陨", "隕": "陨", "災": "灾", "禍": "祸",
    "罰": "罚", "審": "审", "判": "判", "懲": "惩", "戒": "戒", "贖": "赎", "罪": "罪", "贖": "赎",
    "禱": "祷", "祈": "祈", "祝": "祝", "賜": "赐", "恩": "恩", "澤": "泽", "惠": "惠", "賞": "赏",
    "權": "权", "威": "威", "勢": "势", "統": "统", "治": "治", "領": "领", "域": "域", "界": "界",
    "境": "境", "淵": "渊", "獄": "狱", "冥": "冥", "幽": "幽", "暗": "暗", "影": "影", "霧": "雾",
    "霜": "霜", "雪": "雪", "雹": "雹", "雷": "雷", "霆": "霆", "熾": "炽", "焰": "焰", "燼": "烬",
    "滅": "灭", "毀": "毁", "絕": "绝", "斷": "断", "斬": "斩", "刺": "刺", "擊": "击", "錘": "锤",
    "劍": "剑", "槍": "枪", "矛": "矛", "弓": "弓", "弩": "弩", "杖": "杖", "鐘": "钟", "鏡": "镜",
    "門": "门", "鎖": "锁", "鑰": "钥", "寶": "宝", "鑽": "钻", "瑪": "玛", "瑙": "瑙", "翠": "翠",
    "玉": "玉", "珠": "珠", "環": "环", "冠": "冠", "盔": "盔", "甲": "甲", "袍": "袍", "靴": "靴",
    "帶": "带", "戒": "戒", "符": "符", "壺": "壶", "瓶": "瓶", "杯": "杯", "盤": "盘", "書": "书",
    "卷": "卷", "軸": "轴", "頁": "页", "圖": "图", "冊": "册", "典": "典", "錄": "录", "誌": "志",
    "學": "学", "藝": "艺", "技": "技", "巧": "巧", "嫻": "娴", "熟": "熟", "專": "专", "精": "精",
    "通": "通", "曉": "晓", "覺": "觉", "醒": "醒", "悟": "悟", "思": "思", "維": "维", "憶": "忆",
    "識": "识", "智": "智", "慧": "慧", "靈": "灵", "魂": "魂", "魄": "魄", "神": "神", "聖": "圣",
    "誠": "诚", "信": "信", "仰": "仰", "條": "条", "規": "规", "則": "则", "律": "律", "令": "令",
    "護": "护", "佑": "佑", "庇": "庇", "禦": "御", "抗": "抗", "免": "免", "疫": "疫", "耐": "耐",
    "堅": "坚", "固": "固", "穩": "稳", "定": "定", "平": "平", "衡": "衡", "順": "顺", "暢": "畅",
    "迅": "迅", "捷": "捷", "敏": "敏", "銳": "锐", "靈": "灵", "活": "活", "輕": "轻", "盈": "盈",
    "重": "重", "沉": "沉", "厚": "厚", "實": "实", "廣": "广", "闊": "阔", "深": "深", "遠": "远",
    "長": "长", "短": "短", "寬": "宽", "窄": "窄", "高": "高", "低": "低", "強": "强", "弱": "弱",
    "優": "优", "劣": "劣", "勝": "胜", "負": "负", "盈": "盈", "虧": "亏", "增": "增", "減": "减",
    "漲": "涨", "落": "落", "升": "升", "降": "降", "進": "进", "退": "退", "來": "来", "往": "往",
    "動": "动", "靜": "静", "開": "开", "合": "合", "聚": "聚", "散": "散", "收": "收", "放": "放",
    "吸": "吸", "納": "纳", "吐": "吐", "釋": "释", "吞": "吞", "噬": "噬", "燃": "燃", "熄": "熄",
    "凍": "冻", "融": "融", "凝": "凝", "結": "结", "化": "化", "解": "解", "轉": "转", "移": "移",
    "變": "变", "異": "异", "常": "常", "態": "态", "勢": "势", "能": "能", "力": "力", "效": "效",
    "果": "果", "幅": "幅", "度": "度", "率": "率", "值": "值", "限": "限", "頂": "顶", "底": "底",
    "內": "内", "外": "外", "間": "间", "際": "际", "邊": "边", "緣": "缘", "角": "角", "落": "落",
    "點": "点", "線": "线", "面": "面", "體": "体", "形": "形", "狀": "状", "色": "色", "彩": "彩",
    "光": "光", "芒": "芒", "輝": "辉", "耀": "耀", "閃": "闪", "爍": "烁", "明": "明", "亮": "亮",
    "昏": "昏", "暗": "暗", "黑": "黑", "白": "白", "紅": "红", "藍": "蓝", "綠": "绿", "紫": "紫",
    "黃": "黄", "橙": "橙", "青": "青", "灰": "灰", "棕": "棕", "金": "金", "銀": "银", "鐵": "铁",
    "銅": "铜", "錫": "锡", "鉛": "铅", "鋼": "钢", "石": "石", "岩": "岩", "砂": "砂", "塵": "尘",
    "土": "土", "泥": "泥", "木": "木", "樹": "树", "葉": "叶", "花": "花", "草": "草", "根": "根",
    "藤": "藤", "荊": "荆", "棘": "棘", "毒": "毒", "疫": "疫", "瘟": "瘟", "腐": "腐", "蝕": "蚀",
    "血": "血", "肉": "肉", "骨": "骨", "髓": "髓", "筋": "筋", "脈": "脉", "心": "心", "肺": "肺",
    "肝": "肝", "腎": "肾", "眼": "眼", "耳": "耳", "口": "口", "鼻": "鼻", "舌": "舌", "齒": "齿",
    "手": "手", "足": "足", "掌": "掌", "拳": "拳", "指": "指", "爪": "爪", "翼": "翼", "尾": "尾",
    "角": "角", "鱗": "鳞", "甲": "甲", "羽": "羽", "毛": "毛", "皮": "皮", "膚": "肤", "髮": "发",
    "鬚": "须", "淚": "泪", "汗": "汗", "息": "息", "聲": "声", "音": "音", "語": "语", "言": "言",
    "詞": "词", "句": "句", "文": "文", "字": "字", "名": "名", "稱": "称", "號": "号", "標": "标",
    "題": "题", "簽": "签", "註": "注", "釋": "释", "譯": "译", "說": "说", "話": "话", "談": "谈",
    "論": "论", "議": "议", "評": "评", "價": "价", "計": "计", "算": "算", "測": "测", "量": "量",
    "試": "试", "驗": "验", "查": "查", "詢": "询", "檢": "检", "索": "索", "尋": "寻", "找": "找",
    "篩": "筛", "選": "选", "擇": "择", "排": "排", "序": "序", "列": "列", "表": "表", "圖": "图",
    "譜": "谱", "錄": "录", "檔": "档", "案": "案", "庫": "库", "倉": "仓", "儲": "储", "存": "存",
    "備": "备", "份": "份", "還": "还", "原": "原", "更": "更", "新": "新", "舊": "旧", "歷": "历",
    "史": "史", "記": "记", "載": "载", "傳": "传", "承": "承", "繼": "继", "續": "续", "斷": "断",
    "絕": "绝", "終": "终", "始": "始", "初": "初", "末": "末", "前": "前", "後": "后", "左": "左",
    "右": "右", "上": "上", "下": "下", "中": "中", "間": "间", "旁": "旁", "側": "侧", "周": "周",
    "圍": "围", "環": "环", "繞": "绕", "包": "包", "含": "含", "括": "括", "屬": "属", "於": "于",
    "類": "类", "型": "型", "種": "种", "別": "别", "樣": "样", "式": "式", "格": "格", "局": "局",
    "構": "构", "築": "筑", "建": "建", "造": "造", "製": "制", "作": "作", "產": "产", "生": "生",
    "成": "成", "長": "长", "發": "发", "展": "展", "演": "演", "進": "进", "改": "改", "變": "变",
    "革": "革", "創": "创", "立": "立", "設": "设", "定": "定", "規": "规", "劃": "划", "計": "计",
    "策": "策", "略": "略", "方": "方", "法": "法", "術": "术", "道": "道", "理": "理", "義": "义",
    "意": "意", "願": "愿", "望": "望", "期": "期", "待": "待", "希": "希", "求": "求", "需": "需",
    "要": "要", "必": "必", "須": "须", "應": "应", "該": "该", "當": "当", "可": "可", "能": "能",
    "許": "许", "准": "准", "允": "允", "禁": "禁", "止": "止", "限": "限", "制": "制", "約": "约",
    "束": "束", "綁": "绑", "縛": "缚", "鎖": "锁", "封": "封", "印": "印", "解": "解", "除": "除",
    "放": "放", "開": "开", "啟": "启", "關": "关", "閉": "闭", "停": "停", "止": "止", "暫": "暂",
    "緩": "缓", "延": "延", "遲": "迟", "速": "速", "快": "快", "慢": "慢", "急": "急", "穩": "稳",
    "準": "准", "確": "确", "實": "实", "真": "真", "假": "假", "虛": "虚", "偽": "伪", "純": "纯",
    "雜": "杂", "清": "清", "濁": "浊", "淨": "净", "污": "污", "潔": "洁", "穢": "秽", "美": "美",
    "醜": "丑", "善": "善", "惡": "恶", "好": "好", "壞": "坏", "優": "优", "劣": "劣", "貴": "贵",
    "賤": "贱", "富": "富", "貧": "贫", "豐": "丰", "乏": "乏", "足": "足", "缺": "缺", "滿": "满",
    "空": "空", "多": "多", "少": "少", "大": "大", "小": "小", "巨": "巨", "微": "微", "極": "极",
    "甚": "甚", "頗": "颇", "略": "略", "稍": "稍", "僅": "仅", "只": "只", "單": "单", "獨": "独",
    "雙": "双", "複": "复", "眾": "众", "群": "群", "全": "全", "總": "总", "共": "共", "同": "同",
    "異": "异", "別": "别", "特": "特", "殊": "殊", "奇": "奇", "怪": "怪", "罕": "罕", "稀": "稀",
    "常": "常", "普": "普", "遍": "遍", "廣": "广", "泛": "泛", "每": "每", "各": "各", "凡": "凡",
    "諸": "诸", "某": "某", "此": "此", "彼": "彼", "這": "这", "那": "那", "哪": "哪", "誰": "谁",
    "何": "何", "怎": "怎", "麼": "么", "幾": "几", "為": "为", "與": "与", "及": "及", "並": "并",
    "且": "且", "而": "而", "但": "但", "卻": "却", "雖": "虽", "然": "然", "若": "若", "如": "如",
    "果": "果", "則": "则", "即": "即", "便": "便", "就": "就", "才": "才", "都": "都", "也": "也",
    "還": "还", "又": "又", "再": "再", "更": "更", "最": "最", "極": "极", "非": "非", "不": "不",
    "無": "无", "沒": "没", "未": "未", "莫": "莫", "勿": "勿", "別": "别", "從": "从", "由": "由",
    "向": "向", "往": "往", "到": "到", "至": "至", "於": "于", "在": "在", "對": "对", "給": "给",
    "被": "被", "讓": "让", "使": "使", "令": "令", "將": "将", "把": "把", "以": "以", "用": "用",
    "憑": "凭", "靠": "靠", "依": "依", "據": "据", "按": "按", "照": "照", "隨": "随", "著": "着",
    "了": "了", "過": "过", "的": "的", "地": "地", "得": "得", "之": "之", "者": "者", "所": "所",
}
_T2S_TABLE = str.maketrans({k: v for k, v in _TW_CHAR_MAP.items() if len(k) == 1 and len(v) == 1 and k != v})

# 过滤 poe2db 隐藏内部引擎代码行（如 rathpith surge [3], local jewel effect base radius [1000]）
_INTERNAL_STAT_RE = re.compile(r"^[a-z0-9_ ]+\[\-?\d+\]$")


def tw_to_cn(text: str) -> str:
    if not text:
        return ""
    s = text
    for tw_p, cn_p in _TW_PHRASE_TO_CN:
        s = s.replace(tw_p, cn_p)
    return s.translate(_T2S_TABLE)


def _is_internal_stat(line: str) -> bool:
    return bool(_INTERNAL_STAT_RE.match((line or "").strip()))


def _strip_internal_lines(text: str) -> str:
    if not text:
        return ""
    return "\n".join(ln for ln in text.split("\n") if not _is_internal_stat(ln))


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _normalize_cn_with_tw_fallback(cn_text: str, tw_text: str) -> str:
    """修复 poe2db.tw/cn 缺翻成英文或残留繁体字的问题，并剔除内部引擎代码行。"""
    cn_clean = _strip_internal_lines(cn_text)
    tw_clean = _strip_internal_lines(tw_text)
    if not cn_clean:
        return tw_to_cn(tw_clean)
    if not tw_clean:
        return tw_to_cn(cn_clean)
    cn_lines = cn_clean.split("\n")
    tw_lines = tw_clean.split("\n")
    fixed: list[str] = []
    for idx, ln in enumerate(cn_lines):
        s = ln.strip()
        if s and not _has_cjk(s) and idx < len(tw_lines) and _has_cjk(tw_lines[idx]):
            fixed.append(tw_to_cn(tw_lines[idx]))
        else:
            fixed.append(tw_to_cn(ln))
    return "\n".join(fixed)


# =====================================================================
# 通用同义词库（全机制覆盖：魔力/生命/护盾/护甲/闪避/暴击/元素/召唤/荆棘/属性等）
# =====================================================================
SYNONYM_GROUPS: list[tuple[str, ...]] = [
    ("魔力", "蓝量", "最大魔力", "魔力上限", "mana"),
    ("能量护盾", "能量護盾", "护盾", "護盾", "es", "energy shield"),
    ("生命", "血量", "最大生命", "生命上限", "life"),
    ("暴击", "暴擊", "暴击率", "暴擊率", "暴击几率", "暴擊機率", "暴击伤害", "暴擊傷害", "critical"),
    ("闪电", "閃電", "雷电", "感电", "感電", "lightning", "shock"),
    ("冰冷", "冰霜", "冰凍", "冰冻", "冰緩", "冰缓", "cold", "freeze"),
    ("火焰", "點燃", "点燃", "燃燒", "燃烧", "fire", "ignite"),
    ("混沌", "中毒", "凋零", "chaos", "poison"),
    ("物理", "流血", "破甲", "physical", "bleed"),
    ("护甲", "護甲", "armour", "armor"),
    ("闪避", "閃避", "evasion"),
    ("格挡", "格擋", "block"),
    ("荆棘", "荊棘", "反伤", "反傷", "thorns"),
    ("精魂", "精神", "spirit"),
    ("召唤", "召喚", "召唤物", "召喚物", "召唤生物", "minion"),
    ("投射物", "projectile"),
    ("范围", "範圍", "范围效果", "範圍效果", "area of effect"),
    ("法术", "法術", "spell"),
    ("攻击", "攻擊", "attack"),
    ("近战", "近戰", "melee"),
    ("图腾", "圖騰", "totem"),
    ("诅咒", "詛咒", "curse"),
    ("光环", "光環", "aura"),
    ("印记", "印記", "mark"),
    ("偷取", "吸血", "吸取", "leech"),
    ("穿透", "penetration"),
    ("大法师", "大法師", "archmage"),
    ("献祭之心", "獻祭之心", "rathpith"),
    ("靛蓝之冠", "地印之環", "indigon"),
    ("永恒凝视", "永恆凝視", "everlasting gaze"),
    ("心灵升华", "心靈昇華", "mind over matter"),
    ("血法", "血法師", "血法师", "blood mage"),
    ("暴击时施放", "暴擊時施放", "coc", "cast on critical"),
    ("盛怒", "狂戰", "rage"),
    ("充能球", "暴擊球", "狂怒球", "耐力球", "charge"),
    ("触发", "觸發", "引爆", "trigger"),
    ("冷却", "冷卻", "cooldown"),
    ("持续时间", "持續時間", "duration"),
    ("移速", "移动速度", "移動速度", "movement speed"),
    ("施法速度", "技能速度", "cast speed"),
    ("攻速", "攻击速度", "攻擊速度", "技能速度", "attack speed"),
    ("智慧", "智力", "intelligence"),
    ("力量", "strength"),
    ("敏捷", "dexterity"),
    ("属性", "屬性", "能力值", "attribute"),
    ("稀有度", "打宝", "rarity"),
    ("瓦尔栽培", "瓦爾栽培", "栽培", "cultivated"),
    ("痕跡", "痕迹", "痕跡效果", "痕迹效果", "remnant", "remnants"),
    ("奉獻", "奉献", "貢禮", "贡礼", "tribute"),
    ("親和", "亲和", "affinity", "affinities"),
    (
        "受击触发", "受擊觸發", "被击中触发", "被擊中觸發", "受伤触发", "受傷觸發",
        "受击时", "受擊時", "被击中时", "被擊中時", "when hit", "being hit",
        "when you are hit", "when you're hit", "cast on damage taken",
        "taking lightning damage", "taking fire damage", "taking cold damage",
        "taking physical damage", "taking chaos damage", "on block", "when you block",
        "backlash",
    ),
]

NOISE_PHRASES_INPUT = (
    "我需要", "我想", "帮我", "幫我", "构筑一个", "構築一個", "通过", "通過",
    "堆叠", "堆疊", "达到", "達到", "获得", "獲得", "以及", "相关", "相關",
    "所有", "全部", "联动", "聯動", "哪些", "什么", "什麼", "的bd", "的BD",
    "bd", "BD", "流派", "玩法", "思路", "怎么", "怎麼", "如何", "和", "与", "與",
)

# =====================================================================
# 借鉴 poe2-foundry search_mechanism：通用三道硬门槛 + 噪声词条黑名单
# =====================================================================
# 1. 常规续航/杂鱼词条黑名单（仅命中这些词的行直接剔除，不入核心联动榜）
MECH_NOISE_PHRASES = (
    "生命偷取", "魔力偷取", "每秒再生", "每秒回復", "每秒回复",
    "每擊敗", "每击败", "每擊中一名敵人獲得", "每击中一名敌人获得",
    "擊殺時回復", "击杀时回复", "擊殺時獲得", "击杀时获得",
    "吸納為生命", "吸纳为生命", "每秒失去",
    "藥劑恢復", "药剂恢复", "藥劑回復", "药剂回复", "藥劑充能", "药剂充能",
    "魔力藥劑", "魔力药剂", "生命藥劑", "生命药剂", "使用藥劑", "使用药剂",
    "消耗轉換為", "消耗转换为", "消耗轉化為", "消耗转化为", "而不是魔力", "而不是生命",
    "life leech", "mana leech", "regenerate", "on kill", "flask recovery",
    "mana flask", "life flask", "cost converted to", "instead of mana", "instead of life",
)

# 2. 核心构筑机制模式（缩放型 / 转化附加型 / 消耗献祭型 / 条件质变型）
MECH_GATE_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("scaling", ("每", "per ", "for each ")),
    ("conversion", ("相當於", "相当于", "等同", "轉化為", "转化为", "轉換為", "转换为", "附加", "造成", "扣除", "根據你的", "根据你的", "as extra", "converted to", "taken from", "before life", "based on", "equal to")),
    ("spend_trigger", ("消耗", "花費", "花费", "獻祭", "献祭", "觸發", "触发", "施放", "spent", "sacrifice", "trigger", "cast on damage taken", "backlash")),
    ("when_hit", ("被擊中", "被击中", "受擊", "受击", "when hit", "being hit", "when you are hit", "when you're hit", "damaged by enemy", "taking lightning damage", "taking fire damage", "taking cold damage", "taking physical damage", "taking chaos damage", "on block", "when you block")),
    ("threshold", ("滿魔", "满魔", "低魔", "貧血", "贫血", "高於", "高于", "雙倍", "双倍", "視為", "视为", "無法", "无法", "取代", "instead of", "counts as", "double")),
]

# 高精度构筑缩放正则（额外加权）
SCALING_PATTERNS = [
    re.compile(r"每(?:擁有|拥有)?\s*\d+\s*(?:點|点)?\s*(?:最大|總|总)?(?:魔力|生命|能量護盾|能量护盾|智慧|力量|敏捷|護甲|护甲|閃避|闪避|精魂|格擋|格挡|力量|能力值|奉獻|奉献|貢禮|贡礼)", re.I),
    re.compile(r"per\s+\d+\s+(?:maximum\s+)?(?:mana|life|energy shield|intelligence|strength|dexterity|armour|evasion|spirit|block|tribute)", re.I),
    re.compile(r"(?:近期|最近)?每(?:消耗|花費|花费|失去)(?:共|總|总)?\s*\d+", re.I),
    re.compile(r"(?:for each|per)\s+\d+\s+(?:total\s+)?(?:mana|life)\s+(?:you have\s+)?spent", re.I),
    re.compile(r"(?:相當於|相当于|等同於|等同于|根據你的|根据你的)\s*(?:最大|當前|当前)?(?:魔力|生命|能量護盾|能量护盾|護甲|护甲|閃避|闪避|智慧|力量|敏捷)", re.I),
    re.compile(r"(?:based on|as extra|equal to|of)\s+(?:your\s+)?(?:maximum|current)\s+(?:mana|life|energy shield|armour|evasion)", re.I),
    re.compile(r"(?:傷害|伤害).*?(?:從魔力|从魔力|先扣魔|魔力扣除|before life|taken from mana)", re.I),
    re.compile(r"(?:額外消耗|额外消耗|獻祭|献祭|消耗).*?\d+%.*?(?:最大|當前|当前)?(?:魔力|生命)", re.I),
    re.compile(r"(?:轉化為|转化为|轉換為|转换为|converted to|gain .*? as extra)", re.I),
]

OFFENSE_RE = re.compile(
    r"(?:傷害|伤害|暴擊|暴击|附加|額外.*?(?:閃電|冰冷|火焰|混沌|物理)|法術|法术|攻擊|攻击|點燃|点燃|感電|感电|穿透|荊棘|荆棘|流血|中毒|damage|critical|spell|attack|extra|thorns|bleed|poison)",
    re.I,
)
DEFENSE_RE = re.compile(
    r"(?:能量護盾|能量护盾|護甲|护甲|閃避|闪避|格擋|格挡|抗性|從魔力|从魔力|先扣魔|回復|回复|再生|減傷|减伤|免傷|受到.*?傷害|shield|armour|evasion|block|before life|taken from mana|resist)",
    re.I,
)

# 二跳图谱核心机制特征
MECHANIC_TAGS: list[tuple[str, tuple[str, ...]]] = [
    ("mana", ("魔力", "mana")),
    ("energy_shield", ("能量護盾", "能量护盾", "energy shield")),
    ("life", ("最大生命", "生命上限", "maximum life")),
    ("critical", ("暴擊", "暴击", "critical")),
    ("spell", ("法術", "法术", "spell")),
    ("attack", ("攻擊", "攻击", "attack")),
    ("lightning", ("閃電", "闪电", "lightning")),
    ("cold", ("冰冷", "冰霜", "cold", "freeze")),
    ("fire", ("火焰", "點燃", "点燃", "fire", "ignite")),
    ("chaos", ("混沌", "中毒", "chaos", "poison")),
    ("minion", ("召喚", "召唤", "minion")),
    ("armour", ("護甲", "护甲", "armour", "armor")),
    ("evasion", ("閃避", "闪避", "evasion")),
    ("block", ("格擋", "格挡", "block")),
    ("thorns", ("荊棘", "荆棘", "thorns")),
    ("spirit", ("精魂", "精神", "spirit")),
    ("trigger", ("觸發", "触发", "施放", "trigger")),
    ("non_channel", ("非引導", "非吟唱", "non-channelling")),
    ("mana_spend", ("消耗", "花費", "花费", "spent")),
]


def load_active_version() -> str:
    try:
        data = json.loads(VERSIONS_PATH.read_text(encoding="utf-8"))
        return str((data.get("poe2") or {}).get("version") or "1.0.0")
    except Exception:
        return "1.0.0"


BASE_REQUIRED_TABLES: tuple[str, ...] = ("meta", "entities", "local_mods")
EXTENDED_TABLES: tuple[str, ...] = (
    "vaal_enchants",
    "emotions",
    "anoints",
    "bases",
    "skill_levels",
    "endgame_entries",
    "ascendancy_choices",
    "class_tree_overrides",
)


def get_conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"三语知识库尚未初始化：{DB_PATH}，请先运行 poe-knowledge/kb/sync_base.py")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _list_db_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        ).fetchall()
    }


def _is_table_empty(conn: sqlite3.Connection, table: str) -> bool:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        raise ValueError(f"非法表名: {table}")
    return conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone() is None


def _build_sync_commands(
    missing_tables: list[str],
    empty_tables: list[str],
    db_missing: bool = False,
) -> list[str]:
    needed = list(dict.fromkeys([*missing_tables, *empty_tables]))
    cmds: list[str] = []
    needs_base = db_missing or any(t in BASE_REQUIRED_TABLES for t in needed)
    needs_mods = db_missing or ("local_mods" in needed)
    needs_ext = any(t in EXTENDED_TABLES for t in needed)
    if needs_mods:
        cmds.append("poe-knowledge/sync_mods.py")
    if needs_base:
        cmds.append("poe-knowledge/kb/sync_base.py")
    if needs_ext:
        cmds.append("poe-knowledge/kb/sync_extended.py --from-foundry <foundry_dir>")
    return cmds


def _make_needs_sync_response(
    *,
    command: str,
    missing_tables: list[str] | None = None,
    empty_tables: list[str] | None = None,
    missing_dependencies: list[str] | None = None,
    db_missing: bool = False,
    reason: str = "",
    sync_commands: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    m_tables = list(missing_tables or [])
    e_tables = list(empty_tables or [])
    m_deps = list(missing_dependencies or [])
    cmds = (
        list(sync_commands)
        if sync_commands is not None
        else _build_sync_commands(m_tables, e_tables, db_missing=db_missing)
    )
    parts: list[str] = []
    if db_missing:
        parts.append(f"知识库文件不存在 ({DB_PATH.name})")
    if m_tables:
        parts.append(f"缺少数据表: {', '.join(m_tables)}")
    if e_tables:
        parts.append(f"数据表为空(无数据): {', '.join(e_tables)}")
    if m_deps:
        parts.append(f"缺少依赖数据: {', '.join(m_deps)}")
    if reason and reason not in parts:
        parts.append(reason)
    summary = "；".join(parts) or "知识库尚未完成同步"
    hint = (
        f"请先按顺序同步补全：{' -> '.join(cmds)}"
        if cmds
        else "请先运行知识库同步脚本补全数据。"
    )
    payload: dict[str, Any] = {
        "ok": False,
        "ready": False,
        "status": "NEEDS_SYNC",
        "error_code": "NEEDS_SYNC",
        "command": command,
        "active_version": load_active_version(),
        "db_path": str(DB_PATH),
        "db_exists": DB_PATH.exists(),
        "missing_tables": m_tables,
        "empty_tables": e_tables,
        "missing_dependencies": m_deps,
        "sync_commands": cmds,
        "hint": hint,
        "error": f"NEEDS_SYNC: {summary}。{hint}",
    }
    if extra:
        payload.update(extra)
    return payload


def _open_checked_conn(
    command: str,
    required_tables: tuple[str, ...],
    non_empty_tables: tuple[str, ...] | None = None,
    extra_on_error: dict[str, Any] | None = None,
) -> tuple[sqlite3.Connection | None, dict[str, Any] | None]:
    if not DB_PATH.exists():
        return None, _make_needs_sync_response(
            command=command,
            missing_tables=list(required_tables),
            db_missing=True,
            extra=extra_on_error,
        )
    conn = get_conn()
    try:
        existing = _list_db_tables(conn)
        missing = [t for t in required_tables if t not in existing]
        check_non_empty = required_tables if non_empty_tables is None else non_empty_tables
        empty = [t for t in check_non_empty if t in existing and _is_table_empty(conn, t)]
        if missing or empty:
            conn.close()
            return None, _make_needs_sync_response(
                command=command,
                missing_tables=missing,
                empty_tables=empty,
                extra=extra_on_error,
            )
        return conn, None
    except Exception:
        conn.close()
        raise


def get_kb_status() -> dict[str, Any]:
    active_ver = load_active_version()
    if not DB_PATH.exists():
        return _make_needs_sync_response(
            command="status",
            missing_tables=list(BASE_REQUIRED_TABLES),
            db_missing=True,
            extra={
                "extended_ready": False,
                "db_version": "",
                "extended_version": "",
                "version_match": False,
                "synced_at": "",
                "extended_synced_at": "",
                "counts": {},
                "local_mods_count": 0,
                "extended_counts": {},
                "missing_extended_tables": list(EXTENDED_TABLES),
                "empty_extended_tables": [],
                "removed_supports_archived": 0,
                "cultivated_unique_count": 0,
                "archived_detail_count": 0,
            },
        )
    conn = get_conn()
    try:
        existing = _list_db_tables(conn)
        missing_base = [t for t in BASE_REQUIRED_TABLES if t not in existing]
        missing_ext = [t for t in EXTENDED_TABLES if t not in existing]

        meta = (
            dict(conn.execute("SELECT key, value FROM meta").fetchall())
            if "meta" in existing
            else {}
        )
        if "entities" in existing:
            archived_details = conn.execute(
                "SELECT count(*) FROM entities WHERE detail_json != '' AND patch_version = ?",
                (active_ver,),
            ).fetchone()[0]
            cultivated_count = conn.execute(
                "SELECT count(*) FROM entities WHERE entity_type = 'unique' AND tags_tw LIKE '%Cultivated%'"
            ).fetchone()[0]
            live_counts = dict(
                conn.execute("SELECT entity_type, count(*) FROM entities GROUP BY entity_type").fetchall()
            )
        else:
            archived_details = 0
            cultivated_count = 0
            live_counts = {}

        local_mods_count = (
            conn.execute("SELECT count(*) FROM local_mods").fetchone()[0]
            if "local_mods" in existing
            else 0
        )

        extended_counts: dict[str, int] = {}
        empty_ext: list[str] = []
        for tbl in EXTENDED_TABLES:
            if tbl in existing:
                cnt = conn.execute(f'SELECT count(*) FROM "{tbl}"').fetchone()[0]
                extended_counts[tbl] = cnt
                if cnt == 0:
                    empty_ext.append(tbl)

        empty_base: list[str] = []
        if "entities" in existing and not live_counts:
            empty_base.append("entities")

        db_version = meta.get("patch_version", "")
        version_match = bool(db_version) and db_version == active_ver
        base_ready = (not missing_base) and (not empty_base) and bool(live_counts) and version_match
        extended_ready = (not missing_ext) and (not empty_ext)

        status_extra: dict[str, Any] = {
            "extended_ready": extended_ready,
            "db_version": db_version,
            "extended_version": meta.get("extended_version", ""),
            "version_match": version_match,
            "synced_at": meta.get("synced_at", ""),
            "extended_synced_at": meta.get("extended_synced_at", ""),
            "counts": live_counts,
            "local_mods_count": local_mods_count,
            "extended_counts": extended_counts,
            "missing_extended_tables": missing_ext,
            "empty_extended_tables": empty_ext,
            "removed_supports_archived": int(meta.get("removed_supports_archived") or 0),
            "cultivated_unique_count": cultivated_count,
            "archived_detail_count": archived_details,
        }

        if not base_ready:
            reason = ""
            sync_cmds = _build_sync_commands(missing_base, empty_base, db_missing=False)
            if not missing_base and not empty_base and not version_match:
                reason = f"数据库版本 ({db_version or '未记录'}) 与当前活动版本 ({active_ver}) 不一致"
                sync_cmds = ["poe-knowledge/kb/sync_base.py"]
            return _make_needs_sync_response(
                command="status",
                missing_tables=missing_base,
                empty_tables=empty_base,
                reason=reason,
                sync_commands=sync_cmds,
                extra=status_extra,
            )

        ext_hint = ""
        if not extended_ready:
            ext_hint = (
                "扩展表尚未完整导入，如需使用 vaal/anoint/bases/rank-skills/endgame/ascendancy-choices/class-overrides，"
                "请运行：poe-knowledge/kb/sync_extended.py --from-foundry <foundry_dir>"
            )
        return {
            "ok": True,
            "ready": True,
            "status": "OK",
            "active_version": active_ver,
            "db_path": str(DB_PATH),
            "db_exists": True,
            "missing_tables": [],
            "empty_tables": [],
            "extended_hint": ext_hint,
            **status_extra,
        }
    finally:
        conn.close()


def _detect_intents(raw_query: str) -> dict[str, bool]:
    ql = raw_query.lower()
    return {
        "wants_offense": any(k in ql for k in ("伤害", "傷害", "输出", "輸出", "暴击", "暴擊", "增伤", "增傷", "dps", "damage")),
        "wants_defense": any(k in ql for k in ("生存", "防御", "防禦", "保命", "坦度", "护盾", "護盾", "减伤", "減傷", "defense", "survival", "ehp")),
    }


_EN_STOPWORDS = {"of", "the", "in", "on", "to", "for", "and", "or", "a", "an", "with", "by", "from", "at", "as", "is"}


def _extract_core_tokens(raw_query: str) -> list[str]:
    q = raw_query.strip()
    if not q:
        return []
    is_ascii_phrase = bool(re.fullmatch(r"[A-Za-z0-9 _'-]+", q))
    cleaned = q
    if len(q) > 6 and not is_ascii_phrase:
        for p in NOISE_PHRASES_INPUT:
            cleaned = cleaned.replace(p, " ")
        for intent_w in ("生存", "防御", "防禦", "伤害", "傷害", "输出", "輸出"):
            if len(cleaned.replace(intent_w, "").strip()) >= 2:
                cleaned = cleaned.replace(intent_w, " ")
    raw_tokens = [t.strip() for t in re.split(r"[\s,，、/+|]+", cleaned) if t.strip()]
    tokens = [t for t in raw_tokens if t.lower() not in _EN_STOPWORDS]
    # Preserve multi-word English/ASCII entity names (e.g. "Flicker Strike", "Herald of Ice") as the primary exact token
    if is_ascii_phrase and " " in q and len(q) <= 48:
        out = [q]
        for t in tokens:
            if t.lower() != q.lower() and len(t) >= 3:
                out.append(t)
        return out
    return tokens or [q]


def _expand_query_terms(primary_tokens: list[str]) -> list[str]:
    expanded: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        tl = term.lower()
        if tl and tl not in seen:
            seen.add(tl)
            expanded.append(term)

    for tok in primary_tokens:
        add(tok)
        tl = tok.lower()
        for grp in SYNONYM_GROUPS:
            if any((g.lower() in tl or tl in g.lower()) and len(tl) >= 2 for g in grp):
                for g in grp:
                    add(g)
    return expanded


def _pick_lang(row: sqlite3.Row, prefix: str, lang: str) -> str:
    if lang == "cn":
        return _normalize_cn_with_tw_fallback(str(row[f"{prefix}_cn"] or ""), str(row[f"{prefix}_tw"] or ""))
    order = {
        "tw": (f"{prefix}_tw", f"{prefix}_cn", f"{prefix}_en"),
        "en": (f"{prefix}_en", f"{prefix}_tw", f"{prefix}_cn"),
    }.get(lang, (f"{prefix}_tw", f"{prefix}_cn", f"{prefix}_en"))
    for col in order:
        val = row[col]
        if val:
            return _strip_internal_lines(str(val))
    return ""


_DNT_SLUG_RE = re.compile(r"(?:^|[_-])(?:dnt|unused)(?:$|[_-])", re.I)
_DNT_NAME_RE = re.compile(r"\[(?:dnt|unused)[^\]]*\]", re.I)


def _is_dnt_row(row: sqlite3.Row) -> bool:
    slug = str(row["slug"] or "")
    if _DNT_SLUG_RE.search(slug):
        return True
    for col in ("name_en", "name_tw", "name_cn"):
        val = str(row[col] or "")
        if val and _DNT_NAME_RE.search(val):
            return True
    return False


def _active_version_clause(conn: sqlite3.Connection, active_ver: str, table: str = "entities") -> tuple[str, list[str], bool]:
    """Return (sql_clause, params, version_matched). Enforces active patch_version whenever present in DB."""
    if not active_ver:
        return "", [], True
    cnt = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE patch_version = ?", (active_ver,)).fetchone()[0]
    if cnt > 0:
        return "patch_version = ?", [active_ver], True
    return "", [], False


def _detect_skill_source(tags_tw: str, tags_cn: str, tags_en: str) -> str:
    joined = f"{tags_tw},{tags_cn},{tags_en}"
    if "Gemcutting" in joined or "寶石切割" in joined or "宝石切割" in joined:
        return "gemcutting"
    if "Granted" in joined or "裝備/昇華賦予" in joined or "装备/升华赋予" in joined:
        return "granted"
    return ""


def _serialize_entity(row: sqlite3.Row, lang: str = "tw", score: float = 0.0) -> dict[str, Any]:
    name_tw = row["name_tw"] or ""
    name_cn = _normalize_cn_with_tw_fallback(row["name_cn"] or "", name_tw)
    name_en = row["name_en"] or ""
    skill_source = (
        _detect_skill_source(row["tags_tw"] or "", row["tags_cn"] or "", row["tags_en"] or "")
        if row["entity_type"] in ("skill", "spirit")
        else ""
    )
    return {
        "entity_type": row["entity_type"],
        "slug": row["slug"],
        "sub_type": tw_to_cn(row["sub_type"] or "") if lang == "cn" else (row["sub_type"] or ""),
        "skill_source": skill_source,
        "name": name_cn if lang == "cn" else (name_en if lang == "en" else name_tw),
        "name_tw": name_tw,
        "name_cn": name_cn,
        "name_en": name_en,
        "base": _pick_lang(row, "base", lang),
        "tags": _pick_lang(row, "tags", lang),
        "req": _pick_lang(row, "req", lang),
        "mods": _pick_lang(row, "mods", lang),
        "icon_local": row["icon_local"] or "",
        "icon_url": row["icon_url"] or "",
        "source_url": row[f"source_url_{lang}"] or row["source_url_tw"] or "",
        "source_url_tw": row["source_url_tw"] or "",
        "source_url_cn": row["source_url_cn"] or "",
        "source_url_en": row["source_url_en"] or "",
        "patch_version": row["patch_version"] or "",
        "has_detail": bool(row["detail_json"]),
        "detail_fetched_at": row["detail_fetched_at"] or "",
        "score": round(score, 2),
    }


def _evaluate_strict_mechanism(
    row: sqlite3.Row,
    primary_tokens: list[str],
    all_terms: list[str],
    intents: dict[str, bool],
    strict: bool = True,
) -> tuple[float, str, list[str], list[str]]:
    """
    借鉴 poe2-foundry search_mechanism 的三道硬门槛过滤（全机制通用）：
    返回 (score, role, mech_types, matched_lines)。score <= 0 代表不入榜。
    """
    names_l = " ".join([row["name_tw"] or "", row["name_cn"] or "", row["name_en"] or "", row["slug"] or ""]).lower()
    tags_l = " ".join([row["tags_tw"] or "", row["tags_cn"] or "", row["tags_en"] or ""]).lower()
    terms_l = [t.lower() for t in all_terms]

    # 精确名称匹配直通（用户直接搜某暗金/技能/天赋名时，不受硬门槛过滤）
    exact_name_hit = any(
        tok.lower() in (
            (row["name_tw"] or "").lower(),
            (row["name_cn"] or "").lower(),
            (row["name_en"] or "").lower(),
            (row["slug"] or "").lower(),
        )
        for tok in primary_tokens
    )
    partial_name_hit = any(len(tok) >= 2 and tok.lower() in names_l for tok in primary_tokens)

    # 合并繁体与英文词条行做语义判定（避免纯英文检索或 cn 缺翻英文时被 mods_tw 单列漏判）
    tw_lines = [ln.strip() for ln in (row["mods_tw"] or row["mods_cn"] or "").split("\n") if ln.strip()]
    en_lines = [ln.strip() for ln in (row["mods_en"] or "").split("\n") if ln.strip()]
    has_ascii_term = any(t.isascii() and len(t) >= 2 for t in terms_l)
    lines = tw_lines + (en_lines if (has_ascii_term or not tw_lines) else [])

    matched_lines: list[str] = []
    mech_types: list[str] = []
    true_scaling_hits = 0
    offense_hits = 0
    defense_hits = 0
    enemy_break_only = True

    for ln in lines:
        if (
            ln.startswith("[瓦爾栽培")
            or ln.startswith("[瓦尔栽培")
            or ln.startswith("[Vaal Cultivated")
            or ln.startswith("=== [傳奇珠寶獨立詞池")
            or ln.startswith("=== [賦予技能詳情")
        ):
            continue
        lnl = ln.lower()
        if not any(t in lnl for t in terms_l):
            continue
        # 闸门 1：噪声短语黑名单直接跳过
        if any(np in lnl for np in MECH_NOISE_PHRASES):
            continue

        # 闸门 2：必须命中核心构筑机制模式（缩放 / 转化附加 / 消耗触发 / 条件质变）
        line_mechs: list[str] = []
        for mtype, mwords in MECH_GATE_PATTERNS:
            if any(mw in lnl for mw in mwords):
                line_mechs.append(mtype)

        is_true_scaling = any(pat.search(ln) for pat in SCALING_PATTERNS)
        if is_true_scaling and "scaling" not in line_mechs:
            line_mechs.append("scaling")

        is_keystone = row["entity_type"] == "keystone"
        if strict and not line_mechs and not exact_name_hit and not is_keystone:
            # 技能/辅助宝石允许按标签精准匹配（如搜「閃電」「召喚物」「投射物」时匹配对应技能标签）
            if row["entity_type"] not in ("skill", "spirit", "support") or not any(tok.lower() in tags_l for tok in primary_tokens):
                continue

        if line_mechs or not strict or exact_name_hit or is_keystone:
            matched_lines.append(ln)
            for m in line_mechs:
                if m not in mech_types:
                    mech_types.append(m)
            if is_true_scaling:
                true_scaling_hits += 1
            if OFFENSE_RE.search(ln):
                offense_hits += 1
            if DEFENSE_RE.search(ln):
                defense_hits += 1
            if not (("破損" in ln or "破损" in ln or "粉碎" in ln) and "每" not in ln):
                enemy_break_only = False

    # 严格模式下：既没精确名命中，又没命中机制行（且不是技能标签直中）-> 直接淘汰！
    tag_direct_hit = row["entity_type"] in ("skill", "spirit") and any(tok.lower() in tags_l for tok in primary_tokens)
    if strict and not exact_name_hit and not matched_lines and not tag_direct_hit:
        return 0.0, "mechanic", [], []

    # 药剂类暗金（含融解漩涡等）在严格模式下，除非用户明确搜药剂，否则不放进核心装备联动榜
    sub_l = (row["sub_type"] or "").lower()
    if strict and any(k in sub_l for k in ("藥劑", "药剂", "flask")) and not exact_name_hit:
        if not any(k in "".join(primary_tokens).lower() for k in ("藥劑", "药剂", "flask")):
            return 0.0, "mechanic", [], []

    # 严格模式下：暗金/显著天赋必须至少命中「核心缩放」「属性转化/承伤」「受击/触发机制」或「赋予技能机制」
    if strict and row["entity_type"] in ("unique", "notable") and not exact_name_hit:
        if true_scaling_hits == 0 and "conversion" not in mech_types and "when_hit" not in mech_types:
            # 仅允许明确的「每秒獻祭 X% 魔力/生命」「額外消耗 X% 最大…」或赋予技能触发机制通过
            strong_spend = any(
                re.search(r"(?:額外消耗|额外消耗|每秒獻祭|每秒献祭).*?\d+%", l)
                or (
                    (l.startswith("[賦予技能:") or l.startswith("[赋予技能:") or l.startswith("[Granted Skill:"))
                    and "spend_trigger" in mech_types
                )
                for l in matched_lines
            )
            if not strong_spend:
                return 0.0, "mechanic", [], []

    score = 0.0
    if exact_name_hit:
        score += 240.0
    elif partial_name_hit:
        score += 40.0
    if tag_direct_hit:
        score += 28.0

    score += true_scaling_hits * 95.0
    score += (35.0 if "conversion" in mech_types else 0.0)
    score += (26.0 if "scaling" in mech_types else 0.0)
    score += (18.0 if "spend_trigger" in mech_types else 0.0)
    score += (28.0 if "when_hit" in mech_types else 0.0)
    if "when_hit" in mech_types and "spend_trigger" in mech_types:
        score += 35.0
    score += (16.0 if "threshold" in mech_types else 0.0)
    score += min(len(matched_lines), 4) * 12.0

    if offense_hits > 0:
        score += 24.0 if intents.get("wants_offense") else 10.0
    if defense_hits > 0:
        score += 24.0 if intents.get("wants_defense") else 10.0

    # 借鉴原版：削弱敌方护甲/抗性类降权，突出自身属性缩放
    if matched_lines and enemy_break_only:
        score -= 28.0

    et = row["entity_type"]
    if et == "keystone":
        score += 36.0
    elif et == "spirit":
        score += 32.0
    elif et == "ascendancy":
        score += 22.0
    elif et == "unique" and true_scaling_hits > 0:
        score += 24.0

    if offense_hits > 0 and defense_hits == 0:
        role = "offense"
    elif defense_hits > 0 and offense_hits == 0:
        role = "defense"
    elif offense_hits > 0 and defense_hits > 0:
        role = "offense" if offense_hits >= defense_hits + 1 else ("defense" if defense_hits >= offense_hits + 1 else "both")
    else:
        role = "mechanic"

    return score, role, mech_types, matched_lines


def _pick_relevant_summary(mods_text: str, terms: list[str], max_len: int = 115) -> str:
    if not mods_text:
        return ""
    lines = [ln.strip() for ln in mods_text.split("\n") if ln.strip()]
    terms_l = [t.lower() for t in terms]
    scored_lines: list[tuple[int, str]] = []
    in_cultivated = False
    for ln in lines:
        if ln.startswith("[瓦爾栽培") or ln.startswith("[瓦尔栽培") or ln.startswith("[Vaal Cultivated"):
            in_cultivated = True
            continue
        lnl = ln.lower()
        if any(np in lnl for np in MECH_NOISE_PHRASES):
            continue
        prio = 0
        if any(t in lnl for t in terms_l):
            prio += 10
        if any(p.search(ln) for p in SCALING_PATTERNS):
            prio += 30
        elif any(any(mw in lnl for mw in mwords) for _, mwords in MECH_GATE_PATTERNS):
            prio += 12
        if prio > 0:
            prefix = "[栽培] " if in_cultivated else ""
            scored_lines.append((prio, prefix + ln))

    if scored_lines:
        scored_lines.sort(key=lambda x: -x[0])
        chosen = [x[1] for x in scored_lines[:2]]
    else:
        chosen = [ln for ln in lines if not ln.startswith("[")][:2]
    joined = "；".join(chosen)
    return joined[:max_len] + ("…" if len(joined) > max_len else "")


_GRANTED_SKILL_LINE_RE = re.compile(r"^\s*Grants Skill:\s*(?:Level\s*\d+\s*)?(.+?)\s*$", re.I | re.M)


def _expand_granted_skill_sources(
    conn: sqlite3.Connection,
    ver_sql: str,
    ver_params: list[str],
    buckets: dict[str, list[dict[str, Any]]],
    lang: str,
) -> None:
    """为命中的 Granted 技能反向召回赋予它的传奇装备/升华，并挂接 granted_by 来源标注。"""
    granted_skills = [
        sk for sk in buckets.get("skills", [])
        if sk.get("skill_source") == "granted" and sk.get("name_en")
    ]
    if not granted_skills:
        return

    where_sql = "entity_type IN ('unique', 'ascendancy') AND mods_en LIKE '%Grants Skill:%'"
    if ver_sql:
        where_sql = f"{ver_sql} AND {where_sql}"
    granter_rows = [
        r for r in conn.execute(f"SELECT * FROM entities WHERE {where_sql}", ver_params).fetchall()
        if not _is_dnt_row(r)
    ]
    skill_to_granters: dict[str, list[sqlite3.Row]] = {}
    for gr in granter_rows:
        base_en = (gr["mods_en"] or "").split("=== [賦予技能詳情")[0]
        for m in _GRANTED_SKILL_LINE_RE.finditer(base_en):
            sk_name = m.group(1).strip().lower()
            if sk_name:
                skill_to_granters.setdefault(sk_name, []).append(gr)

    existing_unique_slugs = {str(x.get("slug") or "").lower() for x in buckets.get("uniques", [])}
    existing_passive_slugs = {str(x.get("slug") or "").lower() for x in buckets.get("passives", [])}
    label = {"tw": "賦予技能", "cn": "赋予技能", "en": "Grants Skill"}.get(lang, "賦予技能")

    for sk in granted_skills:
        sk_en_l = str(sk.get("name_en") or "").strip().lower()
        granters = skill_to_granters.get(sk_en_l, [])
        if not granters:
            continue
        sk_display = sk.get("name") or sk.get("name_tw") or sk.get("name_en")
        sk["granted_by"] = [
            (_normalize_cn_with_tw_fallback(r["name_cn"] or "", r["name_tw"] or "") if lang == "cn"
             else (r["name_en"] if lang == "en" else r["name_tw"]))
            for r in granters
        ]
        # 泛用基础动作（如 Raise Shield / Parry 超过 6 件装备共用）仅标注 granted_by，不反向灌水 uniques 榜
        if len(granters) > 6:
            continue
        sk_score = float(sk.get("score") or 0.0)
        sk_summary = str(sk.get("relevant_summary") or "")
        for gr in granters:
            gslug = str(gr["slug"] or "").lower()
            et = gr["entity_type"]
            target_bucket = "uniques" if et == "unique" else "passives"
            seen_set = existing_unique_slugs if et == "unique" else existing_passive_slugs
            if gslug in seen_set:
                continue
            seen_set.add(gslug)
            item = _serialize_entity(gr, lang=lang, score=max(sk_score * 0.96, 60.0))
            item["role"] = sk.get("role", "mechanic")
            item["mech_types"] = list(sk.get("mech_types") or [])
            item["has_scaling"] = bool(sk.get("has_scaling"))
            item["granted_skill_match"] = sk_display
            item["relevant_summary"] = (
                f"{label}：{sk_display}" + (f"（{sk_summary}）" if sk_summary else "")
            )[:120]
            buckets[target_bucket].append(item)


def search_synergy(
    query: str,
    lang: str = "tw",
    include_supports: bool = False,
    strict: bool = True,
    limit_per_group: int = 24,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    lang = lang if lang in ("tw", "cn", "en") else "tw"
    raw_q = (query or "").strip()
    active_ver = load_active_version()
    conn, err = _open_checked_conn(
        "search",
        ("entities", "local_mods"),
        non_empty_tables=("entities",),
        extra_on_error={
            "query": raw_q, "lang": lang, "strict": strict, "elapsed_ms": 0,
            "counts": {"uniques": 0, "skills": 0, "supports": 0, "passives": 0, "mods": 0},
            "uniques": [], "skills": [], "supports": [], "passives": [], "mods": [], "sections": [],
        },
    )
    if err is not None:
        return err
    assert conn is not None
    if not raw_q:
        conn.close()
        return {
            "ok": True, "status": "OK", "query": "", "lang": lang, "strict": strict,
            "active_version": active_ver, "elapsed_ms": 0,
            "uniques": [], "skills": [], "supports": [], "passives": [], "mods": [], "sections": [],
        }

    intents = _detect_intents(raw_q)
    primary_tokens = _extract_core_tokens(raw_q)
    terms = _expand_query_terms(primary_tokens)

    try:
        ver_sql, ver_params, ver_matched = _active_version_clause(conn, active_ver, "entities")
        like_clauses: list[str] = []
        params: list[str] = list(ver_params)
        search_terms = terms[:28]
        for term in search_terms:
            pat = f"%{term}%"
            like_clauses.append(
                "(name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ? "
                "OR tags_tw LIKE ? OR tags_cn LIKE ? OR tags_en LIKE ? "
                "OR mods_tw LIKE ? OR mods_cn LIKE ? OR mods_en LIKE ? "
                "OR base_tw LIKE ? OR base_cn LIKE ? OR base_en LIKE ?)"
            )
            params.extend([pat] * 12)

        where_expr = f"({ ' OR '.join(like_clauses) })"
        if ver_sql:
            where_expr = f"{ver_sql} AND {where_expr}"
        rows = [
            r for r in conn.execute(f"SELECT * FROM entities WHERE {where_expr}", params).fetchall()
            if not _is_dnt_row(r)
        ]

        buckets: dict[str, list[dict[str, Any]]] = {
            "uniques": [], "skills": [], "supports": [], "passives": [],
        }
        for r in rows:
            sc, role, mtypes, _ = _evaluate_strict_mechanism(r, primary_tokens, search_terms, intents, strict=strict)
            if sc <= 0:
                continue
            item = _serialize_entity(r, lang=lang, score=sc)
            item["role"] = role
            item["mech_types"] = mtypes
            item["has_scaling"] = "scaling" in mtypes
            item["relevant_summary"] = _pick_relevant_summary(item["mods"], search_terms)
            et = r["entity_type"]
            if et == "unique":
                buckets["uniques"].append(item)
            elif et in ("skill", "spirit"):
                buckets["skills"].append(item)
            elif et == "support":
                buckets["supports"].append(item)
            elif et in ("keystone", "notable", "ascendancy"):
                buckets["passives"].append(item)

        # 如果严格模式全空（比如搜了非常冷门的词），自动回退宽松模式一次并标记 fallback
        used_fallback = False
        if strict and not (buckets["uniques"] or buckets["skills"] or buckets["passives"]):
            used_fallback = True
            for r in rows:
                sc, role, mtypes, _ = _evaluate_strict_mechanism(r, primary_tokens, search_terms, intents, strict=False)
                if sc <= 0:
                    continue
                item = _serialize_entity(r, lang=lang, score=sc)
                item["role"] = role
                item["mech_types"] = mtypes
                item["has_scaling"] = "scaling" in mtypes
                item["relevant_summary"] = _pick_relevant_summary(item["mods"], search_terms)
                et = r["entity_type"]
                if et == "unique":
                    buckets["uniques"].append(item)
                elif et in ("skill", "spirit"):
                    buckets["skills"].append(item)
                elif et == "support":
                    buckets["supports"].append(item)
                elif et in ("keystone", "notable", "ascendancy"):
                    buckets["passives"].append(item)

        # 反向召回：凡命中「裝備/昇華賦予」技能（Granted Skill），自动把赋予它的传奇装备与升华节点联带召回，
        # 彻底避免暗金本体仅写 `Grants Skill: Level X ...` 而在机制/触发检索中漏掉对应装备（如 雷語/冰息/幽暗之衣/索拉萊的輝耀/史瓦林/瑟雷的毅力）。
        _expand_granted_skill_sources(conn, ver_sql, ver_params, buckets, lang)

        for k in buckets:
            buckets[k].sort(key=lambda x: (-x["score"], x["name"]))
            # Deduplicate by slug (keeping highest-scored entry) so no entity/skill ever repeats
            deduped: list[dict[str, Any]] = []
            seen_slugs: set[str] = set()
            for it in buckets[k]:
                sk = str(it.get("slug") or "").lower()
                if sk and sk in seen_slugs:
                    continue
                if sk:
                    seen_slugs.add(sk)
                deduped.append(it)
            buckets[k] = deduped
            if strict and not used_fallback and buckets[k]:
                top_sc = buckets[k][0]["score"]
                # 动态精简截断：当头部已有强核心缩放条目时，滤掉低分边缘杂鱼，但保留强触发/赋予技能核心联动
                if top_sc >= 160.0 and k in ("uniques", "passives"):
                    min_keep = max(95.0, top_sc * 0.38)
                    pruned = [
                        x for x in buckets[k]
                        if x["score"] >= min_keep
                        or x.get("granted_skill_match")
                        or ("when_hit" in (x.get("mech_types") or []) and "spend_trigger" in (x.get("mech_types") or []))
                    ]
                    if len(pruned) >= 3:
                        buckets[k] = pruned
            buckets[k] = buckets[k][:limit_per_group]

        # Query local_mods (strictly scoped to active version when available)
        mod_ver_sql, mod_ver_params, _ = _active_version_clause(conn, active_ver, "local_mods")
        mod_clauses: list[str] = []
        mod_params: list[str] = list(mod_ver_params)
        for term in search_terms[:8]:
            pat = f"%{term}%"
            mod_clauses.append("(mod_text_tw LIKE ? OR mod_text_cn LIKE ? OR mod_text_en LIKE ? OR tags LIKE ?)")
            mod_params.extend([pat] * 4)
        mod_where = f"({' OR '.join(mod_clauses)})"
        if mod_ver_sql:
            mod_where = f"{mod_ver_sql} AND {mod_where}"
        mod_rows = conn.execute(
            f"SELECT slot_slug, slot_name_cn, slot_name_en, generation, mod_text_tw, mod_text_cn, mod_text_en, tier_summary, tags "
            f"FROM local_mods WHERE {mod_where} LIMIT 60",
            mod_params,
        ).fetchall()
        mods_out: list[dict[str, Any]] = []
        seen_mods: set[tuple[str, str, str]] = set()
        for mr in mod_rows:
            txt = (
                mr["mod_text_en"] if lang == "en"
                else (_normalize_cn_with_tw_fallback(mr["mod_text_cn"] or "", mr["mod_text_tw"] or "") if lang == "cn" else (mr["mod_text_tw"] or mr["mod_text_cn"]))
            )
            mk = (str(mr["slot_slug"]), str(mr["generation"]), str(txt))
            if mk in seen_mods:
                continue
            seen_mods.add(mk)
            mods_out.append({
                "slot_slug": mr["slot_slug"],
                "slot_name": mr["slot_name_en"] if lang == "en" else (tw_to_cn(mr["slot_name_cn"]) if lang == "cn" else mr["slot_name_cn"]),
                "generation": tw_to_cn(mr["generation"]) if lang == "cn" else mr["generation"],
                "text": txt,
                "tier_summary": mr["tier_summary"],
                "tags": mr["tags"],
            })
            if len(mods_out) >= 40:
                break

        sections = _build_summary_sections(raw_q, buckets, lang, include_supports, intents)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "ok": True,
            "status": "OK",
            "query": raw_q,
            "expanded_terms": search_terms,
            "intents": intents,
            "strict": strict,
            "used_fallback": used_fallback,
            "version_mismatch": not ver_matched,
            "lang": lang,
            "active_version": active_ver,
            "elapsed_ms": elapsed_ms,
            "counts": {
                "uniques": len(buckets["uniques"]),
                "skills": len(buckets["skills"]),
                "supports": len(buckets["supports"]),
                "passives": len(buckets["passives"]),
                "mods": len(mods_out),
            },
            "uniques": buckets["uniques"],
            "skills": buckets["skills"],
            "supports": buckets["supports"] if include_supports else [],
            "passives": buckets["passives"],
            "mods": mods_out,
            "sections": sections,
        }
    finally:
        conn.close()


def _to_sec_item(x: dict[str, Any], lang: str) -> dict[str, Any]:
    et = x["entity_type"]
    if et == "unique":
        badge = x["base"] or x["sub_type"]
        if "Cultivated" in (x.get("tags") or ""):
            badge = f"{badge} · 栽培" if lang != "en" else f"{badge} · Cultivated"
    elif et in ("skill", "spirit"):
        base_b = ("精魂" if et == "spirit" else "技能") if lang != "en" else et.title()
        src = x.get("skill_source") or ""
        if src == "gemcutting":
            src_b = "寶石切割" if lang == "tw" else ("宝石切割" if lang == "cn" else "Gemcutting")
            badge = f"{base_b} · {src_b}"
        elif src == "granted":
            src_b = "賦予" if lang == "tw" else ("赋予" if lang == "cn" else "Granted")
            badge = f"{base_b} · {src_b}"
        else:
            badge = base_b
    elif et == "keystone":
        badge = "核心天賦" if lang == "tw" else ("核心天赋" if lang == "cn" else "Keystone")
    elif et == "ascendancy":
        badge = x["base"] or ("昇華" if lang == "tw" else ("升华" if lang == "cn" else "Ascendancy"))
    else:
        badge = x["base"] or ("顯著天賦" if lang == "tw" else ("显著天赋" if lang == "cn" else "Notable"))
    return {
        "entity_type": et,
        "slug": x["slug"],
        "name": x["name"],
        "kind": "unique" if et == "unique" else ("skill" if et in ("skill", "spirit") else ("support" if et == "support" else "passive")),
        "badge": badge,
        "summary": x.get("relevant_summary") or "",
    }


def _build_summary_sections(
    query: str,
    buckets: dict[str, list[dict[str, Any]]],
    lang: str,
    include_supports: bool,
    intents: dict[str, bool],
) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    combined_core = buckets["skills"][:12] + buckets["uniques"][:12] + [
        p for p in buckets["passives"][:12] if p["entity_type"] in ("keystone", "ascendancy") or p.get("has_scaling")
    ]
    combined_core.sort(key=lambda x: -x["score"])

    offense_items = [x for x in combined_core if x.get("role") in ("offense", "both")][:8]
    defense_items = [x for x in combined_core if x.get("role") in ("defense", "both")][:8]

    if (intents.get("wants_offense") or intents.get("wants_defense")) and (offense_items or defense_items):
        if offense_items:
            sections.append({
                "title": "傷害縮放端（核心技能 · 暗金 · 關鍵機制）" if lang == "tw" else ("伤害缩放端（核心技能 · 暗金 · 关键机制）" if lang == "cn" else "Offense & Scaling Core"),
                "kind": "mixed",
                "items": [_to_sec_item(x, lang) for x in offense_items],
            })
        if defense_items:
            sections.append({
                "title": "生存轉化端（防禦 · 承傷 · 續航）" if lang == "tw" else ("生存转化端（防御 · 承伤 · 续航）" if lang == "cn" else "Defense & Sustain Core"),
                "kind": "mixed",
                "items": [_to_sec_item(x, lang) for x in defense_items],
            })
        if buckets["passives"]:
            sections.append({
                "title": "關鍵天賦與昇華聯動" if lang == "tw" else ("关键天赋与升华联动" if lang == "cn" else "Keystone, Notable & Ascendancy Synergies"),
                "kind": "passive",
                "items": [_to_sec_item(p, lang) for p in buckets["passives"][:8]],
            })
    else:
        if buckets["uniques"]:
            sections.append({
                "title": "核心暗金聯動（已濾除無關白值雜魚）" if lang == "tw" else ("核心暗金联动（已滤除无关白值杂鱼）" if lang == "cn" else "Core Unique Synergies"),
                "kind": "unique",
                "items": [_to_sec_item(u, lang) for u in buckets["uniques"][:8]],
            })
        if buckets["skills"]:
            sections.append({
                "title": "技能與精魂聯動" if lang == "tw" else ("技能与精魂联动" if lang == "cn" else "Skill & Spirit Gem Synergies"),
                "kind": "skill",
                "items": [_to_sec_item(s, lang) for s in buckets["skills"][:8]],
            })
        if buckets["passives"]:
            sections.append({
                "title": "核心天賦與昇華聯動" if lang == "tw" else ("核心天赋与升华联动" if lang == "cn" else "Keystone, Notable & Ascendancy Synergies"),
                "kind": "passive",
                "items": [_to_sec_item(p, lang) for p in buckets["passives"][:10]],
            })

    if include_supports and buckets["supports"]:
        sections.append({
            "title": "推薦輔助寶石聯動" if lang == "tw" else ("推荐辅助宝石联动" if lang == "cn" else "Support Gem Synergies"),
            "kind": "support",
            "items": [_to_sec_item(s, lang) for s in buckets["supports"][:8]],
        })
    return sections


def find_related_entities(conn: sqlite3.Connection, target_row: sqlite3.Row, lang: str = "tw") -> dict[str, list[dict[str, Any]]]:
    """二跳实体图谱：根据当前条目的核心机制指纹，反查强联动的暗金、技能与天赋。"""
    blob = " ".join([
        target_row["name_tw"] or "", target_row["name_en"] or "",
        target_row["tags_tw"] or "", target_row["tags_en"] or "",
        target_row["mods_tw"] or "", target_row["mods_en"] or "",
    ]).lower()

    active_mechs: list[tuple[str, tuple[str, ...]]] = []
    for mkey, kws in MECHANIC_TAGS:
        if any(k.lower() in blob for k in kws):
            active_mechs.append((mkey, kws))
    if not active_mechs:
        return {"uniques": [], "skills": [], "passives": []}

    broad = {"spell", "attack", "life"}
    specific = [m for m in active_mechs if m[0] not in broad]
    chosen_mechs = (specific[:4] + [m for m in active_mechs if m[0] in broad][:2])[:5]

    search_kws: list[str] = []
    for _, kws in chosen_mechs:
        search_kws.extend(kws[:2])

    like_sql = " OR ".join("(mods_tw LIKE ? OR tags_tw LIKE ? OR mods_en LIKE ?)" for _ in search_kws)
    params: list[str] = []
    for kw in search_kws:
        pat = f"%{kw}%"
        params.extend([pat, pat, pat])

    active_ver = load_active_version()
    ver_sql, ver_params, _ = _active_version_clause(conn, active_ver, "entities")
    where_parts = ["NOT (entity_type = ? AND slug = ?)", "entity_type != 'support'", f"({like_sql})"]
    query_params: list[str] = [target_row["entity_type"], target_row["slug"]] + params
    if ver_sql:
        where_parts.insert(0, ver_sql)
        query_params = list(ver_params) + query_params

    rows = [
        r for r in conn.execute(
            f"SELECT * FROM entities WHERE {' AND '.join(where_parts)}",
            query_params,
        ).fetchall()
        if not _is_dnt_row(r)
    ]

    out: dict[str, list[tuple[float, dict[str, Any]]]] = {"uniques": [], "skills": [], "passives": []}
    for r in rows:
        rb = " ".join([r["tags_tw"] or "", r["mods_tw"] or "", r["mods_en"] or ""]).lower()
        overlap = 0.0
        for mkey, kws in chosen_mechs:
            if any(k.lower() in rb for k in kws):
                overlap += 12.0 if mkey in broad else 30.0
        if overlap < 28.0:
            continue
        if any(pat.search(r["mods_tw"] or "") for pat in SCALING_PATTERNS):
            overlap += 35.0
        et = r["entity_type"]
        if et == "keystone":
            overlap += 18.0
        elif et in ("spirit", "ascendancy"):
            overlap += 12.0
        item = {
            "entity_type": et,
            "slug": r["slug"],
            "name": _pick_lang(r, "name", lang),
            "badge": _pick_lang(r, "base", lang) or et,
        }
        if et == "unique":
            out["uniques"].append((overlap, item))
        elif et in ("skill", "spirit"):
            out["skills"].append((overlap, item))
        elif et in ("keystone", "notable", "ascendancy"):
            out["passives"].append((overlap, item))

    def _top_dedup(items_scored: list[tuple[float, dict[str, Any]]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        res: list[dict[str, Any]] = []
        for _, it in sorted(items_scored, key=lambda t: (-t[0], t[1]["name"])):
            sk = str(it.get("slug") or "").lower()
            if sk in seen:
                continue
            seen.add(sk)
            res.append(it)
            if len(res) >= 6:
                break
        return res

    return {k: _top_dedup(v) for k, v in out.items()}


def list_atlas_entities(
    entity_type: str,
    q: str = "",
    lang: str = "tw",
    tags_filter: list[str] | None = None,
    only_cultivated: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> dict[str, Any]:
    """
    右侧图鉴浏览接口：
    借鉴 poe2-foundry 0.1.2：支持技能/辅助页返回全库关键词标签云 facets，多选标签为 AND 语义；
    暗金页支持 only_cultivated 一键筛选瓦尔栽培暗金。
    """
    lang = lang if lang in ("tw", "cn", "en") else "tw"
    conn, err = _open_checked_conn(
        "list_atlas",
        ("entities",),
        non_empty_tables=("entities",),
        extra_on_error={
            "entity_type": entity_type,
            "total": 0,
            "facets": [],
            "items": [],
        },
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        type_map = {
            "unique": ("unique",),
            "skill": ("skill", "spirit"),
            "support": ("support",),
            "passive": ("keystone", "notable"),
            "ascendancy": ("ascendancy",),
        }
        types = type_map.get(entity_type, (entity_type,))
        t_ph = ",".join("?" for _ in types)
        active_ver = load_active_version()
        ver_sql, ver_params, ver_matched = _active_version_clause(conn, active_ver, "entities")
        list_where = f"entity_type IN ({t_ph})"
        list_params: list[str] = list(types)
        if ver_sql:
            list_where = f"{ver_sql} AND {list_where}"
            list_params = list(ver_params) + list_params
        all_rows = [
            r for r in conn.execute(
                f"SELECT * FROM entities WHERE {list_where} ORDER BY entity_type, name_tw",
                list_params,
            ).fetchall()
            if not _is_dnt_row(r)
        ]

        # Compute tag cloud facets across the whole tab (so selecting tags never collapses the facet bar)
        facet_counter: Counter[str] = Counter()
        serialized_all: list[dict[str, Any]] = []
        seen_slugs: set[str] = set()
        for r in all_rows:
            sk = str(r["slug"] or "").lower()
            if sk and sk in seen_slugs:
                continue
            if sk:
                seen_slugs.add(sk)
            it = _serialize_entity(r, lang=lang)
            serialized_all.append(it)
            if entity_type in ("skill", "support", "ascendancy"):
                raw_tags = it["tags"] or ""
                for t in raw_tags.split(","):
                    tc = re.sub(r"^(?:類別|类别|Category)\s*[:：]\s*", "", t.strip())
                    if tc and not re.match(r"^(?:等級|等级|Level)\s*[:：]", tc):
                        facet_counter[tc] += 1

        facets = [{"tag": k, "count": v} for k, v in facet_counter.most_common(36)]

        # Apply filters
        ql = (q or "").strip().lower()
        req_tags = [t.strip().lower() for t in (tags_filter or []) if t.strip()]
        filtered: list[dict[str, Any]] = []
        for it in serialized_all:
            if only_cultivated and "cultivated" not in (it["tags"] or "").lower() and "栽培" not in (it["mods"] or ""):
                continue
            if req_tags:
                it_tags_set = {
                    re.sub(r"^(?:類別|类别|Category)\s*[:：]\s*", "", t.strip()).lower()
                    for t in (it["tags"] or "").split(",")
                    if t.strip()
                }
                if not all(rt in it_tags_set for rt in req_tags):
                    continue
            if ql:
                hay = " ".join([
                    it["name_tw"], it["name_cn"], it["name_en"],
                    it["base"], it["tags"], it["mods"],
                ]).lower()
                if ql not in hay:
                    continue
            filtered.append(it)

        total = len(filtered)
        page_items = filtered[offset: offset + limit] if limit > 0 else filtered
        return {
            "ok": True,
            "status": "OK",
            "entity_type": entity_type,
            "total": total,
            "facets": facets,
            "items": page_items,
        }
    finally:
        conn.close()


# =====================================================================
# 第二层：按需联网校验与归档（抓取 poe2db.tw/{tw,cn,us}/{slug} 深度详情）
# =====================================================================

def _clean_text(fragment: str) -> str:
    if not fragment:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    s = re.sub(r"</(?:div|p|li|tr)>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


_DETAIL_LOCALES: tuple[str, ...] = ("tw", "cn", "en")
_DETAIL_TEXT_FIELDS: tuple[str, ...] = ("requirements", "description", "flavour")
_DETAIL_LIST_FIELDS: tuple[str, ...] = (
    "properties",
    "explicit_mods",
    "implicit_mods",
    "cultivated_mods",
    "quality_mods",
    "secondary_quality_mods",
    "keyword_effects",
)
_ERROR_TITLE_RE = re.compile(
    r"(?:\b(?:400|401|403|404|408|429|500|502|503|504|520|521|522|523|524|525|526)\b"
    r"|page\s+not\s+found|\bnot\s+found\b|access\s+denied|bad\s+gateway"
    r"|service\s+unavailable|gateway\s+timeout|internal\s+server\s+error"
    r"|too\s+many\s+requests|just\s+a\s+moment|attention\s+required|cloudflare"
    r"|找不到頁面|找不到页面|頁面不存在|页面不存在|系統錯誤|系统错误|伺服器錯誤|服务器错误)",
    re.I,
)
_ERROR_EXACT_TITLE_RE = re.compile(
    r"^(?:error|forbidden|blocked|denied|unavailable|not\s+found|404|403|500|502|503|504)$",
    re.I,
)
_CHALLENGE_BODY_RE = re.compile(
    r"(?:cf-browser-verification|cdn-cgi/challenge-platform|cf_chl_opt"
    r"|Attention Required!\s*\|\s*Cloudflare|Verify you are human"
    r"|Enable JavaScript and cookies to continue)",
    re.I,
)
_ERROR_HEADING_RE = re.compile(
    r"<h[12][^>]*>[^<]*(?:\b(?:403|404|500|502|503|504)\b|not\s+found|bad\s+gateway|service\s+unavailable|access\s+denied|找不到)[^<]*</h[12]>",
    re.I,
)


class _DetailFetchError(ValueError):
    def __init__(self, message: str, *, safe_reason: str) -> None:
        super().__init__(message)
        self.safe_reason = safe_reason


def _is_offline_env() -> bool:
    val = (os.environ.get("POE_KB_OFFLINE") or "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _parse_detail_json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _is_valid_locale_detail(data: Any) -> bool:
    if not isinstance(data, dict) or not data:
        return False
    if data.get("error"):
        return False
    for key in _DETAIL_TEXT_FIELDS:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return True
    for key in _DETAIL_LIST_FIELDS:
        val = data.get(key)
        if isinstance(val, list) and any(isinstance(x, str) and x.strip() for x in val):
            return True
    rec = data.get("recommended_supports")
    if isinstance(rec, list):
        for entry in rec:
            if isinstance(entry, dict) and isinstance(entry.get("gems"), list) and len(entry["gems"]) > 0:
                return True
    return False


def _has_complete_trilingual_detail(detail_all: Any) -> bool:
    if not isinstance(detail_all, dict):
        return False
    return all(_is_valid_locale_detail(detail_all.get(loc)) for loc in _DETAIL_LOCALES)


def _is_error_html(page_html: str) -> bool:
    if not isinstance(page_html, str) or not page_html.strip():
        return True
    m_title = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.I | re.S)
    if m_title:
        title_txt = _clean_text(m_title.group(1)).strip()
        if title_txt and (_ERROR_TITLE_RE.search(title_txt) or _ERROR_EXACT_TITLE_RE.fullmatch(title_txt)):
            return True
    has_item_box = bool(re.search(r'class="[^"]*\bitemBoxContent\b', page_html, re.I))
    if _CHALLENGE_BODY_RE.search(page_html) and not has_item_box:
        return True
    if not has_item_box and _ERROR_HEADING_RE.search(page_html):
        return True
    return False


def _resolve_detail_urls(row: sqlite3.Row, slug: str) -> dict[str, str]:
    prefixes = {"tw": "tw", "cn": "cn", "en": "us"}
    urls: dict[str, str] = {}
    quoted = urllib.parse.quote(slug)
    for loc, prefix in prefixes.items():
        raw_url = str(row[f"source_url_{loc}"] or "").strip()
        if raw_url.startswith(f"https://poe2db.tw/{prefix}/"):
            urls[loc] = raw_url
        else:
            urls[loc] = f"https://poe2db.tw/{prefix}/{quoted}"
    return urls


def _safe_fetch_fallback_reason(exc: Exception) -> str:
    if isinstance(exc, _DetailFetchError) and exc.safe_reason:
        return exc.safe_reason
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return "网络请求失败"
    return "联网抓取失败"


def _fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=18) as resp:
        status = getattr(resp, "status", None)
        if status is None and hasattr(resp, "getcode"):
            status = resp.getcode()
        if isinstance(status, int) and status >= 400:
            raise _DetailFetchError("HTTP 状态异常", safe_reason="网络请求失败")
        return resp.read().decode("utf-8", errors="replace")


def _parse_detail_html(page_html: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "properties": [],
        "requirements": "",
        "description": "",
        "explicit_mods": [],
        "implicit_mods": [],
        "cultivated_mods": [],
        "quality_mods": [],
        "secondary_quality_mods": [],
        "keyword_effects": [],
        "flavour": "",
        "recommended_supports": [],
    }
    m_box = re.search(r'<div class="itemBoxContent"[^>]*>(.*?)</div>\s*</div>\s*</div>', page_html, re.S)
    box = m_box.group(1) if m_box else page_html[:28000]

    for m in re.finditer(r'<div class="property"[^>]*>(.*?)</div>', box, re.S):
        t = _clean_text(m.group(1))
        if t and t not in out["properties"]:
            out["properties"].append(t)

    m_req = re.search(r'<div class="requirements"[^>]*>(.*?)</div>', box, re.S)
    if m_req:
        out["requirements"] = _clean_text(m_req.group(1))

    m_desc = re.search(r'<div class="secDescrText"[^>]*>(.*?)</div>', box, re.S)
    if m_desc:
        out["description"] = _clean_text(m_desc.group(1))

    for m in re.finditer(r'<div class="implicitMod"[^>]*>(.*?)</div>', box, re.S):
        t = _clean_text(m.group(1))
        if t and t not in out["implicit_mods"]:
            out["implicit_mods"].append(t)

    for m in re.finditer(r'<div class="explicitMod"[^>]*>(.*?)</div>', box, re.S):
        t = _clean_text(m.group(1))
        if t and t not in out["explicit_mods"]:
            out["explicit_mods"].append(t)

    for m_mut in re.finditer(r'<div class="[^"]*mutatedMod[^"]*"[^>]*>\s*<div>(.*?)</div>', page_html, re.S):
        t = _clean_text(m_mut.group(1))
        if t and t not in out["cultivated_mods"]:
            out["cultivated_mods"].append(t)

    for m_q in re.finditer(r'<div class="[^"]*\bqualityMod\b[^"]*"[^>]*>(.*?)</div>', box, re.S):
        qtxt = _clean_text(m_q.group(1))
        if qtxt and qtxt not in out["quality_mods"]:
            out["quality_mods"].append(qtxt)

    for m_sq in re.finditer(r'<div class="[^"]*\bsecondaryQualityMod\b[^"]*"[^>]*>(.*?)</div>', box, re.S):
        sqtxt = _clean_text(m_sq.group(1))
        if sqtxt and sqtxt not in out["secondary_quality_mods"]:
            out["secondary_quality_mods"].append(sqtxt)

    if not out["quality_mods"]:
        m_qual = re.search(
            r'(?:來自品質的額外效果|品質的額外效果|品質額外效果|品质额外效果|Additional Effects From Quality).*?<div class="(?:qualityMod|explicitMod)"[^>]*>(.*?)</div>',
            box,
            re.S,
        )
        if m_qual:
            qtxt = _clean_text(m_qual.group(1))
            if qtxt:
                out["quality_mods"].append(qtxt)

    m_flv = re.search(r'<div class="flavourText"[^>]*>(.*?)</div>', box, re.S)
    if m_flv:
        out["flavour"] = _clean_text(m_flv.group(1))

    # Extract nested Buff / Keyword explanation cards (e.g. Khatal's Rejuvenation -> 8 stacks x 5% CDR)
    for m_kw in re.finditer(
        r'<div class="newItemPopup keywordPopups"[^>]*>.*?<h5 class="card-header"[^>]*>(.*?)</h5>.*?<div class="keyword-body"[^>]*>(?:\s*<div class="ItemRareSeparator"[^>]*></div>)?(.*?)</div>\s*</div>',
        page_html,
        re.S,
    ):
        kw_title = _clean_text(m_kw.group(1))
        kw_body = _clean_text(m_kw.group(2))
        if kw_body:
            entry = f"{kw_title}: {kw_body}" if kw_title else kw_body
            if entry not in out["keyword_effects"]:
                out["keyword_effects"].append(entry)

    m_rec = re.search(r'Recommended Support Gems.*?</h[45]>\s*<div[^>]*><table[^>]*>.*?<tbody[^>]*>(.*?)</tbody>', page_html, re.S)
    if m_rec:
        tbody = m_rec.group(1)
        for tr_m in re.finditer(r"<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>", tbody, re.S):
            tier = _clean_text(tr_m.group(1))
            gems_html = tr_m.group(2)
            gems = []
            for a_m in re.finditer(r'<a[^>]*class="(gem_[a-z]+)"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', gems_html, re.S):
                g_color = a_m.group(1)
                g_href = a_m.group(2)
                g_slug = re.sub(r"^/(?:tw|cn|us)/", "", html_lib.unescape(g_href)).split("?")[0].strip("/")
                g_name = _clean_text(a_m.group(3))
                if g_slug and g_name:
                    gems.append({"slug": urllib.parse.unquote(g_slug), "name": g_name, "color": g_color})
            if gems:
                out["recommended_supports"].append({"tier": f"T{tier}" if tier.isdigit() else tier, "gems": gems})

    return out


def fetch_and_archive_detail(entity_type: str, slug: str) -> dict[str, Any]:
    if _is_offline_env():
        raise _DetailFetchError(
            "当前处于离线模式 (POE_KB_OFFLINE)，已禁止联网抓取",
            safe_reason="离线模式，未联网抓取",
        )
    version = load_active_version()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 仅允许为本地已有且匹配现行版本的条目按需抓取，避免无谓联网
    check_conn = get_conn()
    try:
        existing_tables = _list_db_tables(check_conn)
        if "entities" not in existing_tables:
            raise _DetailFetchError(
                "本地知识库尚未初始化，无法写入详情缓存",
                safe_reason="本地知识库未就绪",
            )
        check_row = check_conn.execute(
            "SELECT * FROM entities WHERE entity_type=? AND slug=? AND patch_version=? LIMIT 1",
            (entity_type, slug, version),
        ).fetchone()
        if check_row is None:
            check_row = check_conn.execute(
                "SELECT * FROM entities WHERE entity_type=? AND LOWER(slug)=LOWER(?) AND patch_version=? LIMIT 1",
                (entity_type, slug, version),
            ).fetchone()
        if check_row is None or _is_dnt_row(check_row):
            raise _DetailFetchError(
                "条目不存在或活动版本已改变",
                safe_reason="条目不存在或版本不一致",
            )
        actual_type = str(check_row["entity_type"])
        actual_slug = str(check_row["slug"])
        urls = _resolve_detail_urls(check_row, actual_slug)
    finally:
        check_conn.close()

    parsed: dict[str, dict[str, Any]] = {}
    network_failed = False
    invalid_failed = False
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(_fetch_url, u): k for k, u in urls.items()}
        for fut in concurrent.futures.as_completed(futs):
            k = futs[fut]
            try:
                page_html = fut.result()
            except Exception:
                network_failed = True
                continue
            if _is_error_html(page_html):
                invalid_failed = True
                continue
            loc_data = _parse_detail_html(page_html)
            if not _is_valid_locale_detail(loc_data):
                invalid_failed = True
                continue
            parsed[k] = loc_data

    if network_failed:
        raise _DetailFetchError(
            "联网获取三语详情失败，已保留本地缓存",
            safe_reason="网络请求失败",
        )
    if invalid_failed or not _has_complete_trilingual_detail(parsed):
        raise _DetailFetchError(
            "返回网页无效或三语详情不完整，已拒绝写入缓存",
            safe_reason="返回网页无效或三语详情不完整",
        )

    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM entities WHERE entity_type=? AND slug=? AND patch_version=? LIMIT 1",
            (actual_type, actual_slug, version),
        ).fetchone()
        if not row:
            conn.rollback()
            raise _DetailFetchError(
                "条目不存在或活动版本已改变",
                safe_reason="条目不存在或版本不一致",
            )
        previous = _parse_detail_json_dict(row["detail_json"])
        merged: dict[str, Any] = dict(previous)
        for loc in _DETAIL_LOCALES:
            prev_loc = previous.get(loc)
            new_loc = dict(parsed[loc])
            if isinstance(prev_loc, dict):
                for ek, ev in prev_loc.items():
                    if ek not in new_loc and ek != "error":
                        new_loc[ek] = ev
            merged[loc] = new_loc
        detail_str = json.dumps(merged, ensure_ascii=False)
        if actual_type == "unique" and any(parsed[loc].get("cultivated_mods") for loc in _DETAIL_LOCALES):
            try:
                from sync_base import complete_cultivated_locales
            except ImportError:
                complete_cultivated_locales = None
            if complete_cultivated_locales is not None:
                items = [dict(tags=row["tags_" + lang] or "", mods=row["mods_" + lang] or "") for lang in _DETAIL_LOCALES]
                original = [i.copy() for i in items]
                complete_cultivated_locales(items, parsed)
                if items != original:
                    conn.execute(
                        "UPDATE entities SET tags_tw=?,tags_cn=?,tags_en=?,mods_tw=?,mods_cn=?,mods_en=? "
                        "WHERE entity_type=? AND slug=? AND patch_version=?",
                        (*[i[key] for key in ("tags", "mods") for i in items], actual_type, actual_slug, version),
                    )
                    if "entities_fts" in _list_db_tables(conn):
                        columns = "entity_type,slug,name_tw,name_cn,name_en,base_tw,base_cn,base_en,tags_tw,tags_cn,tags_en,mods_tw,mods_cn,mods_en"
                        conn.execute("DELETE FROM entities_fts WHERE entity_type=? AND slug=?", (actual_type, actual_slug))
                        conn.execute(
                            f"INSERT INTO entities_fts ({columns}) SELECT {columns} FROM entities "
                            "WHERE entity_type=? AND slug=? AND patch_version=?",
                            (actual_type, actual_slug, version),
                        )
        conn.execute(
            """
            UPDATE entities
            SET detail_json = ?, patch_version = ?, detail_fetched_at = ?, updated_at = ?
            WHERE entity_type = ? AND slug = ? AND patch_version = ?
            """,
            (detail_str, version, now_iso, now_iso, actual_type, actual_slug, version),
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    return merged


def _normalize_detail_for_cn(cn_detail: dict[str, Any], tw_detail: dict[str, Any]) -> dict[str, Any]:
    """确保简体详情中的栽培词条/显式词条/推荐辅助不含未翻译英文或残留繁体。"""
    out = dict(cn_detail)
    for list_key in ("properties", "implicit_mods", "explicit_mods", "cultivated_mods", "quality_mods", "secondary_quality_mods", "keyword_effects"):
        cn_list = list(out.get(list_key) or [])
        tw_list = list(tw_detail.get(list_key) or [])
        if not cn_list and tw_list:
            out[list_key] = [tw_to_cn(x) for x in tw_list]
        elif cn_list:
            fixed = []
            for idx, item in enumerate(cn_list):
                if item and not _has_cjk(item) and idx < len(tw_list) and _has_cjk(tw_list[idx]):
                    fixed.append(tw_to_cn(tw_list[idx]))
                else:
                    fixed.append(tw_to_cn(item))
            out[list_key] = fixed
    for str_key in ("requirements", "description", "flavour"):
        val = out.get(str_key) or ""
        tw_val = tw_detail.get(str_key) or ""
        if val and not _has_cjk(val) and _has_cjk(tw_val):
            out[str_key] = tw_to_cn(tw_val)
        elif val:
            out[str_key] = tw_to_cn(val)
    if out.get("recommended_supports"):
        rec_fixed = []
        for row in out["recommended_supports"]:
            rec_fixed.append({
                "tier": row.get("tier", ""),
                "gems": [
                    {**g, "name": tw_to_cn(g.get("name", ""))}
                    for g in (row.get("gems") or [])
                ],
            })
        out["recommended_supports"] = rec_fixed
    return out


def get_entity_detail(
    entity_type: str,
    slug: str,
    lang: str = "tw",
    force_refresh: bool = False,
    auto_fetch: bool = True,
) -> dict[str, Any]:
    lang = lang if lang in ("tw", "cn", "en") else "tw"
    active_ver = load_active_version()
    conn, err = _open_checked_conn(
        "detail",
        ("entities",),
        non_empty_tables=("entities",),
        extra_on_error={"entity_type": entity_type, "slug": slug, "item": None},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        ver_sql, ver_params, _ = _active_version_clause(conn, active_ver, "entities")
        if ver_sql:
            row = conn.execute(
                f"SELECT * FROM entities WHERE {ver_sql} AND entity_type = ? AND LOWER(slug) = LOWER(?) LIMIT 1",
                ver_params + [entity_type, slug],
            ).fetchone()
            if row is None:
                row = conn.execute(
                    f"SELECT * FROM entities WHERE {ver_sql} AND LOWER(slug) = LOWER(?) LIMIT 1",
                    ver_params + [slug],
                ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM entities WHERE entity_type = ? AND LOWER(slug) = LOWER(?) LIMIT 1",
                (entity_type, slug),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM entities WHERE LOWER(slug) = LOWER(?) LIMIT 1",
                    (slug,),
                ).fetchone()
        if row is None or _is_dnt_row(row):
            return {"ok": False, "error": f"本地未找到现行版本 ({active_ver}) 条目: {entity_type}/{slug}"}

        actual_type = row["entity_type"]
        actual_slug = row["slug"]
        existing_detail = _parse_detail_json_dict(row["detail_json"])
        has_complete_local = (row["patch_version"] == active_ver) and _has_complete_trilingual_detail(existing_detail)
        needs_fetch = force_refresh or (not has_complete_local)
        offline_env = _is_offline_env()
        cache_status = "local_hit"
        detail_all: dict[str, Any] = existing_detail

        if needs_fetch:
            if offline_env:
                reason = "离线模式，未联网刷新" if (force_refresh and has_complete_local) else "离线模式，未联网抓取"
                cache_status = f"local_fallback ({reason})"
            elif not auto_fetch:
                reason = "已关闭自动联网，未联网刷新" if (force_refresh and has_complete_local) else "已关闭自动联网，未联网抓取"
                cache_status = f"local_fallback ({reason})"
            else:
                conn.close()
                conn = None
                try:
                    detail_all = fetch_and_archive_detail(actual_type, actual_slug)
                    cache_status = "fetched_and_archived"
                except Exception as exc:
                    detail_all = existing_detail
                    cache_status = f"local_fallback ({_safe_fetch_fallback_reason(exc)})"
                conn = get_conn()
                if cache_status == "fetched_and_archived":
                    refreshed_row = conn.execute(
                        "SELECT * FROM entities WHERE entity_type = ? AND slug = ? AND patch_version = ? LIMIT 1",
                        (actual_type, actual_slug, active_ver),
                    ).fetchone()
                    if refreshed_row is None:
                        refreshed_row = conn.execute(
                            "SELECT * FROM entities WHERE entity_type = ? AND slug = ? LIMIT 1",
                            (actual_type, actual_slug),
                        ).fetchone()
                    if refreshed_row is not None:
                        row = refreshed_row

        base_item = _serialize_entity(row, lang=lang)
        tw_detail = detail_all.get("tw") if _is_valid_locale_detail(detail_all.get("tw")) else {}
        cn_detail = detail_all.get("cn") if _is_valid_locale_detail(detail_all.get("cn")) else {}
        en_detail = detail_all.get("en") if _is_valid_locale_detail(detail_all.get("en")) else {}
        lang_map = {"tw": tw_detail, "cn": cn_detail, "en": en_detail}
        lang_detail = dict(lang_map.get(lang) or tw_detail or en_detail or cn_detail or {})

        # Fallback: extract Cultivated lines from base mods if detail didn't have mutatedMod
        if not lang_detail.get("cultivated_mods") and base_item["mods"]:
            m_lines = base_item["mods"].split("\n")
            cult: list[str] = []
            in_c = False
            for ln in m_lines:
                if ln.startswith("[瓦爾栽培") or ln.startswith("[瓦尔栽培") or ln.startswith("[Vaal Cultivated"):
                    in_c = True
                    continue
                if in_c and ln.strip():
                    cult.append(ln.strip())
            if cult:
                lang_detail["cultivated_mods"] = cult

        if lang == "cn":
            lang_detail = _normalize_detail_for_cn(lang_detail, tw_detail)

        base_item["has_detail"] = _has_complete_trilingual_detail(detail_all)
        base_item["detail"] = lang_detail
        base_item["related"] = find_related_entities(conn, row, lang=lang)
        base_item["cache_status"] = cache_status
        base_item["offline_mode"] = offline_env or not auto_fetch
        base_item["active_version"] = active_ver
        return {"ok": True, "status": "OK", "item": base_item}
    finally:
        if conn is not None:
            conn.close()


def ai_build_synthesis(
    query: str,
    api_base: str,
    api_key: str,
    model: str,
    lang: str = "tw",
    include_supports: bool = False,
    timeout_sec: int = 90,
) -> dict[str, Any]:
    """
    可选「AI 深度精选模式」：
    先用本地三语底座检索真实候选（暗金/栽培/技能/天赋），再交由用户配置的 OpenAI 兼容 LLM
    精选出最契合的 5-8 个核心组件并生成「核心框架 / 伤害端 / 生存端 / 避坑」结构化方案，
    最后从精选正文中提取实际提及的实体作为顶部极简联动胶囊。
    """
    t0 = time.perf_counter()
    lang = lang if lang in ("tw", "cn", "en") else "tw"
    if not (api_base and api_key and model):
        return {"ok": False, "error": "请先在「API 设置」中填写 Base URL、API Key 与 Model。"}

    # Step 1: Grounding with local trilingual KB
    local_res = search_synergy(query, lang=lang, include_supports=include_supports, strict=True, limit_per_group=18)
    if not local_res.get("ok"):
        return local_res
    if not (local_res["uniques"] or local_res["skills"] or local_res["passives"]):
        local_res = search_synergy(query, lang=lang, include_supports=include_supports, strict=False, limit_per_group=15)
        if not local_res.get("ok"):
            return local_res

    def _fmt_list(items: list[dict[str, Any]], cap: int) -> str:
        lines = []
        for it in items[:cap]:
            summ = (it.get("relevant_summary") or it.get("mods") or "").replace("\n", "；")[:160]
            lines.append(f"- {it['name']} ({it['name_en']}): {summ}")
        return "\n".join(lines) or "(无)"

    context_block = (
        f"当前 PoE2 版本：{local_res['active_version']}\n\n"
        f"【候选暗金（含瓦尔栽培变体）】\n{_fmt_list(local_res['uniques'], 16)}\n\n"
        f"【候选主动/精魂技能】\n{_fmt_list(local_res['skills'], 14)}\n\n"
        f"【候选核心天赋/显著天赋/升华】\n{_fmt_list(local_res['passives'], 14)}\n"
    )

    lang_rule = {
        "tw": "正文可用簡體或繁體中文，但所有 PoE2 暗金、技能、天賦與昇華專名必須嚴格使用上方提供的「繁體中文」原名。",
        "cn": "全程使用简体中文，所有 PoE2 暗金、技能、天赋与升华专名必须严格使用上方提供的「简体中文」原名。",
        "en": "Respond in English using the exact English unique, skill, and passive names provided above.",
    }[lang]

    sys_prompt = (
        "你是《流放之路 2》（PoE2）构筑精选专家。\n"
        "【核心铁律】只能基于下方提供的本地 PoE2 数据库真实候选条目作答，严禁凭记忆编造未在候选中的装备、技能或数值。\n"
        f"{lang_rule}\n"
        "请输出极度精炼的构筑方案（不要客套），严格按以下结构分点：\n"
        "1. **核心框架**（1-2 句话点明主线与 3-4 个核心组件）\n"
        "2. **伤害端**（精选 3-6 个最核心的增伤暗金/技能，附关键数值）\n"
        "3. **生存端**（精选 2-5 个最核心的防御/承伤/续航暗金、技能或天赋）\n"
        "4. **天赋与升华**（精选 3-5 个最契合的核心天赋/升华节点）\n"
        "5. **避坑**（1-3 条冲突点或机制限制）\n"
        "务必克制数量，只挑真正形成闭环的强联动组件，宁缺毋滥。"
    )

    endpoint = api_base.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"构筑需求：{query}\n\n以下是本地数据库检索到的真实候选：\n{context_block}"},
        ],
        "temperature": 0.3,
    }).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": HEADERS["User-Agent"],
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        reply = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    except Exception as exc:
        return {"ok": False, "error": f"AI 接口调用失败：{exc}"}

    # Step 2: Extract ONLY the entities actually mentioned in AI's curated reply (for ultra-clean chips!)
    def _filter_mentioned(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        hits = []
        for it in items:
            if (it["name"] and it["name"] in reply) or (it["name_en"] and it["name_en"].lower() in reply.lower()):
                hits.append(it)
        return hits

    m_uniques = _filter_mentioned(local_res["uniques"])
    m_skills = _filter_mentioned(local_res["skills"])
    m_passives = _filter_mentioned(local_res["passives"])

    elapsed_sec = round(time.perf_counter() - t0, 1)
    return {
        "ok": True,
        "mode": "ai_curated",
        "query": query,
        "lang": lang,
        "model": model,
        "active_version": local_res["active_version"],
        "elapsed_sec": elapsed_sec,
        "reply": reply,
        "uniques": m_uniques,
        "skills": m_skills,
        "passives": m_passives,
        "mods": local_res["mods"],
        "counts": {
            "uniques": len(m_uniques),
            "skills": len(m_skills),
            "passives": len(m_passives),
            "mods": len(local_res["mods"]),
            "candidates": len(local_res["uniques"]) + len(local_res["skills"]) + len(local_res["passives"]),
        },
    }


def list_entities(
    entity_types: list[str] | None = None,
    tag: str = "",
    slot: str = "",
    granted_only: bool = False,
    lang: str = "tw",
    limit: int = 200,
) -> dict[str, Any]:
    """按官方标签/实体类型/部位结构化全量枚举（带 granted_by 宿主反查），避免手写关键词正则盲扫漏检。"""
    t0 = time.perf_counter()
    lang = lang if lang in ("tw", "cn", "en") else "tw"
    active_ver = load_active_version()
    conn, err = _open_checked_conn(
        "list",
        ("entities",),
        non_empty_tables=("entities",),
        extra_on_error={"elapsed_ms": 0, "total_matched": 0, "returned": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        ver_sql, ver_params, _ = _active_version_clause(conn, active_ver, "entities")
        clauses: list[str] = []
        params: list[Any] = []
        if ver_sql:
            clauses.append(ver_sql)
            params.extend(ver_params)
        if entity_types:
            ph = ",".join("?" for _ in entity_types)
            clauses.append(f"entity_type IN ({ph})")
            params.extend(entity_types)
        if tag:
            clauses.append("(tags_en LIKE ? OR tags_tw LIKE ? OR tags_cn LIKE ?)")
            tp = f"%{tag}%"
            params.extend([tp, tp, tp])
        if slot:
            clauses.append("(tags_en LIKE ? OR sub_type LIKE ? OR base_tw LIKE ? OR base_en LIKE ?)")
            sp = f"%{slot}%"
            params.extend([sp, sp, sp, sp])
        if granted_only:
            clauses.append("(tags_en LIKE '%Granted%' OR mods_en LIKE '%Grants Skill:%')")
        where_sql = " AND ".join(clauses) if clauses else "1=1"
        rows = [
            r for r in conn.execute(f"SELECT * FROM entities WHERE {where_sql} ORDER BY entity_type, name_en", params).fetchall()
            if not _is_dnt_row(r)
        ]

        # Build reverse map for granted skills
        g_where = "entity_type IN ('unique', 'ascendancy') AND mods_en LIKE '%Grants Skill:%'"
        if ver_sql:
            g_where = f"{ver_sql} AND {g_where}"
        skill_to_hosts: dict[str, list[str]] = {}
        for gr in conn.execute(f"SELECT name_tw, name_cn, name_en, mods_en FROM entities WHERE {g_where}", ver_params).fetchall():
            hname = (
                _normalize_cn_with_tw_fallback(gr["name_cn"] or "", gr["name_tw"] or "")
                if lang == "cn"
                else (gr["name_en"] if lang == "en" else gr["name_tw"])
            )
            base_en = (gr["mods_en"] or "").split("=== [賦予技能詳情")[0]
            for m in _GRANTED_SKILL_LINE_RE.finditer(base_en):
                sk_k = m.group(1).strip().lower()
                if sk_k:
                    skill_to_hosts.setdefault(sk_k, [])
                    if hname not in skill_to_hosts[sk_k]:
                        skill_to_hosts[sk_k].append(hname)

        items: list[dict[str, Any]] = []
        for r in rows[:limit]:
            it = _serialize_entity(r, lang=lang, score=0.0)
            if r["entity_type"] in ("skill", "spirit") and it.get("name_en"):
                hosts = skill_to_hosts.get(str(it["name_en"]).strip().lower(), [])
                if hosts:
                    it["granted_by"] = hosts
            first_line = next((ln.strip() for ln in (it["mods"] or "").splitlines() if ln.strip()), "")
            it["summary"] = first_line[:220]
            items.append(it)

        return {
            "ok": True,
            "status": "OK",
            "active_version": active_ver,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "total_matched": len(rows),
            "returned": len(items),
            "items": items,
        }
    finally:
        conn.close()


_MOD_CLASS_TO_POB_BASE = {
    "Amulets": "amulet.lua",
    "Belts": "belt.lua",
    "Bows": "bow.lua",
    "Bucklers": "buckler.lua",
    "Charms": "flask.lua",
    "Claws": "claw.lua",
    "Crest_Shields": "crestshield.lua",
    "Crossbows": "crossbow.lua",
    "Daggers": "dagger.lua",
    "Flails": "flail.lua",
    "Foci": "focus.lua",
    "Life_Flasks": "flask.lua",
    "Mana_Flasks": "flask.lua",
    "One_Hand_Axes": "axe.lua",
    "One_Hand_Maces": "mace.lua",
    "One_Hand_Swords": "sword.lua",
    "Quarterstaves": "quarterstaff.lua",
    "Quivers": "quiver.lua",
    "Rings": "ring.lua",
    "Sceptres": "sceptre.lua",
    "Spears": "spear.lua",
    "Staves": "staff.lua",
    "Talismans": "talisman.lua",
    "Targes": "targe.lua",
    "Tower_Shields": "towershield.lua",
    "Traps": "traptool.lua",
    "Two_Hand_Axes": "axe.lua",
    "Two_Hand_Maces": "mace.lua",
    "Two_Hand_Swords": "sword.lua",
    "Wands": "wand.lua",
}

_NON_WEAPON_UNIQUE_HINTS = {
    "UniqueGrantsSerpentBearer1",
    "UniqueGrantsBlessingOfLunaris1",
    "UniqueArcticTombSkill1",
    "HandWrapsUniqueGrantsChargedflame1",
}


def list_item_classes(group: str = "", availability: str = "") -> dict[str, Any]:
    """Return authoritative PoE2 item-class availability from mods/poe2/*.json + PoB2 Bases/*.lua."""
    t0 = time.perf_counter()
    active_ver = load_active_version()
    mods_dir = KNOWLEDGE_DIR / "mods" / "poe2"
    bases_dir = KNOWLEDGE_DIR.parent / "tools" / "poe-kit" / "pob-bridge" / "engines" / "PoE2" / "Data" / "Bases"

    json_files = sorted(mods_dir.glob("*.json")) if mods_dir.exists() else []
    if not json_files:
        return _make_needs_sync_response(
            command="classes",
            missing_dependencies=["poe-knowledge/mods/poe2/*.json"],
            sync_commands=["poe-knowledge/sync_mods.py"],
            extra={
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                "total": 0,
                "active_count": 0,
                "unreleased_count": 0,
                "items": [],
            },
        )

    base_counts: dict[str, int] = {}
    if bases_dir.exists():
        for bf in bases_dir.glob("*.lua"):
            txt = bf.read_text(encoding="utf-8", errors="ignore")
            base_counts[bf.name] = len(re.findall(r'itemBases\["[^"]+"\]\s*=\s*\{', txt))

    items: list[dict[str, Any]] = []
    for fp in json_files:
        data = json.loads(fp.read_text(encoding="utf-8"))
        ic = str(data.get("item_class") or fp.stem)
        ig = str(data.get("item_group") or "")
        ca = str(data.get("class_availability") or "unknown")
        if group and ig.lower() != group.lower():
            continue
        if availability and ca.lower() != availability.lower():
            continue
        bm = data.get("pools", {}).get("bloodmark")
        bm_cnt = len(bm) if isinstance(bm, list) else 0
        pob_file = _MOD_CLASS_TO_POB_BASE.get(ic, "")
        if not pob_file:
            if ic.startswith("Body_Armours_"):
                pob_file = "body.lua"
            elif ic.startswith("Boots_"):
                pob_file = "boots.lua"
            elif ic.startswith("Gloves_"):
                pob_file = "gloves.lua"
            elif ic.startswith("Helmets_"):
                pob_file = "helmet.lua"
            elif ic.startswith("Shields_"):
                pob_file = "towershield.lua"
            elif ic in ("Diamond", "Emerald", "Ruby", "Sapphire"):
                pob_file = "jewel.lua"
        items.append({
            "item_class": ic,
            "label": str(data.get("label") or ic),
            "item_group": ig,
            "class_availability": ca,
            "bloodmark_count": bm_cnt,
            "pob_base_file": pob_file,
            "pob_base_count": base_counts.get(pob_file, 0) if pob_file else 0,
        })

    return {
        "ok": True,
        "status": "OK",
        "active_version": active_ver,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "total": len(items),
        "active_count": sum(1 for x in items if x["class_availability"] == "active"),
        "unreleased_count": sum(1 for x in items if x["class_availability"] == "unreleased_in_version"),
        "items": items,
    }


_GENERIC_CONSTRAINT_RE = re.compile(
    r'"([a-z0-9_]*(?:same_weapon|weapon_set|from_same|this_weapon|cannot_|only_|require|must_|prevent|exclude|disabled|while_|in_presence)[a-z0-9_]*)"',
    re.I,
)


def _extract_skill_constraints(body: str) -> list[str]:
    """Extract all generic restriction/precondition stat IDs from a PoB skill block."""
    return sorted({
        m.group(1)
        for m in _GENERIC_CONSTRAINT_RE.finditer(body)
        if not m.group(1).startswith("display_")
    })


def list_any_set_triggers(weapons_only: bool = False) -> dict[str, Any]:
    """Scan PoE2/Data/Skills/*.lua for all fromItem skills carrying triggerable_in_any_set."""
    t0 = time.perf_counter()
    active_ver = load_active_version()
    pob_data = KNOWLEDGE_DIR.parent / "tools" / "poe-kit" / "pob-bridge" / "engines" / "PoE2" / "Data"
    skills_dir = pob_data / "Skills"
    bm_path = pob_data / "ModBloodmarked.lua"

    lua_files = sorted(skills_dir.glob("*.lua")) if skills_dir.exists() else []
    if not lua_files:
        return _make_needs_sync_response(
            command="any-set-triggers",
            missing_dependencies=["tools/poe-kit/pob-bridge/engines/PoE2/Data/Skills/*.lua"],
            sync_commands=["部署 PoB2 引擎数据至 tools/poe-kit/pob-bridge/engines/PoE2/Data/Skills"],
            extra={
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                "weapons_only": weapons_only,
                "total": 0,
                "items": [],
            },
        )

    zero_weight_bm: set[str] = set()
    if bm_path.exists():
        bm_txt = bm_path.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'\["([^"]+)"\]\s*=\s*\{([^\n]+)\}', bm_txt):
            mid, line = m.group(1), m.group(2)
            wv = re.search(r'weightVal\s*=\s*\{([^\}]+)\}', line)
            if wv:
                nums = [int(x.strip()) for x in wv.group(1).split(",") if x.strip().isdigit()]
                if nums and all(n == 0 for n in nums):
                    zero_weight_bm.add(mid)

    pat = re.compile(r'skills\["([^"]+)"\]\s*=\s*\{(.*?)\n\}', re.S)
    items: list[dict[str, Any]] = []
    for fp in lua_files:
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        for m in pat.finditer(txt):
            sid, body = m.group(1), m.group(2)
            if "triggerable_in_any_set" not in body or "fromItem = true" not in body:
                continue
            nm = re.search(r'name\s*=\s*"([^"]+)"', body)
            fi = re.search(r'fromItem\s*=\s*true(?:,\s*--\s*([^\n]+))?', body)
            cd = re.search(r'cooldown\s*=\s*([0-9.]+)', body)
            desc = re.search(r'description\s*=\s*"([^"]+)"', body)
            hint = fi.group(1).strip() if (fi and fi.group(1)) else ""
            hint_key = hint.replace("granted by ", "").strip()

            if hint_key.startswith("Conquerors"):
                source_kind = "bloodmark"
                is_weapon = "Belt" not in hint_key and "BodyArmour" not in hint_key and "Amulet" not in hint_key and "Boots" not in hint_key
                obtainable = hint_key not in zero_weight_bm
            elif "Metadata/Items/Weapons/" in hint_key:
                source_kind = "base_weapon"
                is_weapon = True
                obtainable = True
            elif hint_key in _NON_WEAPON_UNIQUE_HINTS:
                source_kind = "unique_non_weapon"
                is_weapon = False
                obtainable = True
            elif sid in ("TriggeredMoltenShowerPlayer", "TriggeredBloodMoonCrystalPlayer", "TheStarsAnswerCometPlayer"):
                source_kind = "unique_weapon"
                is_weapon = True
                obtainable = True
            else:
                source_kind = "other"
                is_weapon = False
                obtainable = True

            if weapons_only and not is_weapon:
                continue
            all_constraints = _extract_skill_constraints(body)
            set_restrictions = [c for c in all_constraints if any(k in c.lower() for k in ("same_weapon", "weapon_set", "from_same", "this_weapon"))]
            true_offhand = bool(obtainable and not set_restrictions and sid not in ("TheStarsAnswerCometPlayer", "ShardOfWinterFragmentsPlayer"))
            items.append({
                "skill_id": sid,
                "name_en": nm.group(1) if nm else sid,
                "source_kind": source_kind,
                "is_weapon": is_weapon,
                "obtainable": obtainable,
                "true_offhand_usable": true_offhand,
                "restrictions": set_restrictions,
                "constraints": all_constraints,
                "cooldown": float(cd.group(1)) if cd else None,
                "source_hint": hint_key,
                "description": desc.group(1) if desc else "",
            })

    return {
        "ok": True,
        "status": "OK",
        "active_version": active_ver,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "weapons_only": weapons_only,
        "total": len(items),
        "items": items,
    }


def audit_term(query: str, lang: str = "tw", limit_per_source: int = 30) -> dict[str, Any]:
    """
    Exhaustive cross-source audit for any PoE2 term/mechanic (anti-early-stop).
    Simultaneously queries:
      1) All 7 entity types in SQLite via LIKE (bypasses FTS5 trigram 2-char blind spot)
      2) All local_mods pools (normal/bloodmark/desecrated/essence/corrupted/bonded)
      3) PoB2 Data/Skills/*.lua for triggerable_in_any_set & same_weapon_set / weaponTypes restrictions
      4) mods/poe2/*.json class_availability if query matches an item class
    """
    t0 = time.perf_counter()
    q = (query or "").strip()
    active_ver = load_active_version()
    conn, err = _open_checked_conn(
        "audit",
        ("entities", "local_mods"),
        non_empty_tables=("entities",),
        extra_on_error={
            "elapsed_ms": 0,
            "query": q,
            "entities_by_type": {},
            "local_mods": [],
            "pob_skills": [],
            "item_classes": [],
        },
    )
    if err is not None:
        return err
    assert conn is not None
    if not q:
        conn.close()
        return {
            "ok": True, "status": "OK", "active_version": active_ver, "elapsed_ms": 0,
            "query": "", "entities_by_type": {}, "local_mods": [], "pob_skills": [], "item_classes": [],
        }

    like_pat = f"%{q}%"
    try:
        rows = conn.execute(
            """
            SELECT entity_type, slug, sub_type, name_tw, name_cn, name_en, tags_tw, tags_en, mods_tw, mods_cn, mods_en
            FROM entities
            WHERE name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ?
               OR mods_tw LIKE ? OR mods_cn LIKE ? OR mods_en LIKE ?
               OR tags_tw LIKE ? OR tags_en LIKE ?
            ORDER BY
              CASE entity_type
                WHEN 'keystone' THEN 1
                WHEN 'notable' THEN 2
                WHEN 'ascendancy' THEN 3
                WHEN 'skill' THEN 4
                WHEN 'spirit' THEN 5
                WHEN 'support' THEN 6
                WHEN 'unique' THEN 7
                ELSE 8
              END,
              CASE WHEN lower(name_tw)=lower(?) OR lower(name_cn)=lower(?) OR lower(name_en)=lower(?) THEN 0 ELSE 1 END,
              name_tw
            """,
            (like_pat, like_pat, like_pat, like_pat, like_pat, like_pat, like_pat, like_pat, q, q, q),
        ).fetchall()

        entities_by_type: dict[str, list[dict[str, Any]]] = {}
        name_col = f"name_{lang}" if lang in ("tw", "cn", "en") else "name_tw"
        mods_col = f"mods_{lang}" if lang in ("tw", "cn", "en") else "mods_tw"
        matched_en_names: set[str] = set()
        for r in rows:
            et = r["entity_type"]
            bucket = entities_by_type.setdefault(et, [])
            if len(bucket) >= limit_per_source:
                continue
            nm = r[name_col] or r["name_tw"] or r["name_en"] or r["slug"]
            en_nm = r["name_en"] or ""
            if en_nm:
                matched_en_names.add(en_nm.lower())
            first_line = next((l.strip() for l in (r[mods_col] or r["mods_tw"] or "").splitlines() if l.strip() and not l.startswith("階級:")), "")
            bucket.append({
                "slug": r["slug"],
                "name": nm,
                "name_en": en_nm,
                "sub_type": r["sub_type"] or "",
                "summary": first_line[:160],
            })

        mod_rows = conn.execute(
            """
            SELECT slot_slug, slot_name_cn, generation, mod_text_tw, mod_text_en, tier_summary
            FROM local_mods
            WHERE mod_text_tw LIKE ? OR mod_text_cn LIKE ? OR mod_text_en LIKE ?
            ORDER BY generation, mod_text_tw
            """,
            (like_pat, like_pat, like_pat),
        ).fetchall()
        grouped_mods: dict[tuple[str, str], dict[str, Any]] = {}
        for mr in mod_rows:
            k = (mr["generation"] or "", mr["mod_text_tw"] or mr["mod_text_en"] or "")
            g = grouped_mods.setdefault(k, {"generation": k[0], "text": k[1], "slots": []})
            slot_lbl = mr["slot_name_cn"] or mr["slot_slug"]
            if slot_lbl not in g["slots"]:
                g["slots"].append(slot_lbl)
        local_mods = list(grouped_mods.values())[:limit_per_source]
    finally:
        conn.close()

    # Cross-check PoB2 skill files for underlying trigger/restriction stats
    pob_skills: list[dict[str, Any]] = []
    skills_dir = KNOWLEDGE_DIR.parent / "tools" / "poe-kit" / "pob-bridge" / "engines" / "PoE2" / "Data" / "Skills"
    if skills_dir.exists():
        pat = re.compile(r'skills\["([^"]+)"\]\s*=\s*\{(.*?)\n\}', re.S)
        q_l = q.lower()
        for fp in sorted(skills_dir.glob("*.lua")):
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for m in pat.finditer(txt):
                sid, body = m.group(1), m.group(2)
                nm_m = re.search(r'name\s*=\s*"([^"]+)"', body)
                nm_en = nm_m.group(1) if nm_m else ""
                if (q_l in sid.lower()) or (q_l in nm_en.lower()) or (nm_en.lower() in matched_en_names):
                    wt_m = re.search(r'weaponTypes\s*=\s*\{([^\}]+)\}', body)
                    wt_list = re.findall(r'\["([^"]+)"\]\s*=\s*true', wt_m.group(1)) if wt_m else []
                    restrictions = _extract_skill_constraints(body)
                    cd_m = re.search(r'cooldown\s*=\s*([0-9.]+)', body)
                    pob_skills.append({
                        "skill_id": sid,
                        "name_en": nm_en,
                        "from_item": "fromItem = true" in body,
                        "triggerable_in_any_set": "triggerable_in_any_set" in body,
                        "restrictions": restrictions,
                        "weapon_types": wt_list,
                        "cooldown": float(cd_m.group(1)) if cd_m else None,
                    })
                    if len(pob_skills) >= limit_per_source:
                        break
            if len(pob_skills) >= limit_per_source:
                break

    # Cross-check item-class availability if query matches any class label/slug
    cls_res = list_item_classes()
    cls_hits = [
        x for x in (cls_res.get("items") or [])
        if q.lower() in x["item_class"].lower() or q.lower() in x["label"].lower()
    ]

    return {
        "ok": True,
        "status": "OK",
        "active_version": active_ver,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "query": q,
        "entities_by_type": entities_by_type,
        "local_mods": local_mods,
        "pob_skills": pob_skills,
        "item_classes": cls_hits,
    }


def _lang_col(lang: str) -> str:
    return lang if lang in ("tw", "cn", "en") else "tw"


def query_vaal_enchants(query: str = "", category: str = "", lang: str = "tw", limit: int = 40) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "vaal",
        ("vaal_enchants",),
        extra_on_error={"elapsed_ms": 0, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if category:
            cat_s = category.strip()
            has_exact = conn.execute(
                "SELECT 1 FROM vaal_enchants WHERE LOWER(category_slug) = LOWER(?) LIMIT 1", (cat_s,)
            ).fetchone()
            if has_exact:
                clauses.append("LOWER(category_slug) = LOWER(?)")
                params.append(cat_s)
            else:
                like_c = f"%{cat_s}%"
                clauses.append("(category_slug LIKE ? OR category_tw LIKE ? OR category_cn LIKE ? OR category_en LIKE ? OR group_tw LIKE ? OR group_cn LIKE ? OR group_en LIKE ?)")
                params.extend([like_c] * 7)
        if query:
            like_q = f"%{query.strip()}%"
            clauses.append("(text_tw LIKE ? OR text_cn LIKE ? OR text_en LIKE ? OR tags_json LIKE ?)")
            params.extend([like_q] * 4)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT category_slug, group_{sfx}, category_{sfx}, level, weight, tags_json, text_{sfx}, text_en, url
            FROM vaal_enchants {where}
            ORDER BY category_slug, weight DESC, level ASC
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "category_slug": r[0], "group": r[1], "category": r[2],
                "level": r[3], "weight": r[4],
                "tags": json.loads(r[5] or "[]"),
                "text": r[6], "text_en": r[7], "url": r[8],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "count": len(items), "items": items}
    finally:
        conn.close()


def query_anoints(query: str = "", anoint_only: bool = False, lang: str = "tw", limit: int = 30) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "anoint",
        ("anoints",),
        extra_on_error={"elapsed_ms": 0, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if anoint_only:
            clauses.append("anoint_only = 1")
        if query:
            like_q = f"%{query.strip()}%"
            clauses.append("(name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ? OR stats_tw LIKE ? OR stats_cn LIKE ? OR stats_en LIKE ? OR recipe_tw LIKE ? OR recipe_cn LIKE ? OR recipe_en LIKE ?)")
            params.extend([like_q] * 9)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT slug, name_{sfx}, name_en, anoint_only, recipe_{sfx}, stats_{sfx}, url
            FROM anoints {where}
            ORDER BY anoint_only DESC, name_en ASC
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "slug": r[0], "name": r[1], "name_en": r[2],
                "anoint_only": bool(r[3]), "recipe": r[4], "stats": r[5], "url": r[6],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "count": len(items), "items": items}
    finally:
        conn.close()


def query_bases(query: str = "", category: str = "", sort_by: str = "req_level", lang: str = "tw", limit: int = 30) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    allowed_sort = {
        "req_level": "req_level DESC",
        "phys_dps": "phys_dps DESC",
        "crit": "crit_chance DESC",
        "aps": "aps DESC",
        "armour": "armour DESC",
        "evasion": "evasion DESC",
        "es": "energy_shield DESC",
        "block": "block_chance DESC",
        "spirit": "spirit DESC",
    }
    order_clause = allowed_sort.get(sort_by, "req_level DESC")
    conn, err = _open_checked_conn(
        "bases",
        ("bases",),
        extra_on_error={"elapsed_ms": 0, "sort_by": sort_by, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if category:
            cat_s = category.strip()
            has_exact = conn.execute(
                "SELECT 1 FROM bases WHERE LOWER(category_slug) = LOWER(?) LIMIT 1", (cat_s,)
            ).fetchone()
            if has_exact:
                clauses.append("LOWER(category_slug) = LOWER(?)")
                params.append(cat_s)
            else:
                like_c = f"%{cat_s}%"
                clauses.append("(category_slug LIKE ? OR category_tw LIKE ? OR category_cn LIKE ? OR category_en LIKE ? OR item_class LIKE ?)")
                params.extend([like_c] * 5)
        if query:
            like_q = f"%{query.strip()}%"
            clauses.append("(name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ? OR implicits_tw LIKE ? OR implicits_cn LIKE ? OR implicits_en LIKE ?)")
            params.extend([like_q] * 6)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT slug, name_{sfx}, name_en, category_{sfx}, item_class, req_level,
                   phys_dps, crit_chance, aps, armour, evasion, energy_shield, block_chance, spirit,
                   implicits_{sfx}, granted_skills_json, url
            FROM bases {where}
            ORDER BY {order_clause}, req_level DESC
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "slug": r[0], "name": r[1], "name_en": r[2], "category": r[3], "item_class": r[4],
                "req_level": r[5], "phys_dps": r[6], "crit_chance": r[7], "aps": r[8],
                "armour": r[9], "evasion": r[10], "energy_shield": r[11], "block_chance": r[12],
                "spirit": r[13], "implicits": r[14],
                "granted_skills": json.loads(r[15] or "[]"), "url": r[16],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "sort_by": sort_by, "count": len(items), "items": items}
    finally:
        conn.close()


def rank_skills_by_level(level: int = 20, metric: str = "damage_pct", entity_type: str = "", lang: str = "tw", limit: int = 25) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    metric_col = {
        "damage_pct": "damage_pct",
        "spell_avg": "spell_avg",
        "mana_cost": "mana_cost",
    }.get(metric, "damage_pct")
    conn, err = _open_checked_conn(
        "rank-skills",
        ("skill_levels",),
        extra_on_error={"elapsed_ms": 0, "level": level, "metric": metric_col, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses = ["gem_level = ?", f"{metric_col} > 0"]
        params: list[Any] = [level]
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        where = "WHERE " + " AND ".join(clauses)
        sql = f"""
            SELECT slug, entity_type, name_{sfx}, name_en, gem_level, req_level,
                   mana_cost, damage_pct, spell_min, spell_max, spell_avg
            FROM skill_levels {where}
            ORDER BY {metric_col} DESC
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "slug": r[0], "entity_type": r[1], "name": r[2], "name_en": r[3],
                "gem_level": r[4], "req_level": r[5], "mana_cost": r[6],
                "damage_pct": r[7], "spell_min": r[8], "spell_max": r[9], "spell_avg": r[10],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "level": level, "metric": metric_col, "count": len(items), "items": items}
    finally:
        conn.close()


def query_endgame(kind: str = "", query: str = "", lang: str = "tw", limit: int = 30) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "endgame",
        ("endgame_entries",),
        extra_on_error={"elapsed_ms": 0, "kind": kind or "all", "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if kind:
            clauses.append("kind = ?")
            params.append(kind.strip())
        if query:
            like_q = f"%{query.strip()}%"
            clauses.append("(name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ? OR summary_tw LIKE ? OR summary_cn LIKE ? OR summary_en LIKE ? OR category_tw LIKE ? OR category_cn LIKE ? OR category_en LIKE ?)")
            params.extend([like_q] * 9)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT kind, entry_key, category_{sfx}, name_{sfx}, name_en, summary_{sfx}, extra_json, url
            FROM endgame_entries {where}
            ORDER BY kind, id ASC
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "kind": r[0], "entry_key": r[1], "category": r[2],
                "name": r[3], "name_en": r[4], "summary": r[5],
                "extra": json.loads(r[6] or "{}"), "url": r[7],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "kind": kind or "all", "count": len(items), "items": items}
    finally:
        conn.close()


def query_ascendancy_choices(asc_query: str = "", lang: str = "tw") -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "ascendancy-choices",
        ("ascendancy_choices",),
        extra_on_error={"elapsed_ms": 0, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if asc_query:
            like_q = f"%{asc_query.strip()}%"
            clauses.append("(asc_slug LIKE ? OR asc_tw LIKE ? OR asc_cn LIKE ? OR asc_en LIKE ? OR node_tw LIKE ? OR node_cn LIKE ? OR node_en LIKE ?)")
            params.extend([like_q] * 7)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT asc_slug, asc_{sfx}, asc_en, node_id, node_{sfx}, node_en, choices_{sfx}_json, stats_{sfx}
            FROM ascendancy_choices {where}
            ORDER BY asc_slug, node_id
        """
        rows = conn.execute(sql, params).fetchall()
        items = [
            {
                "asc_slug": r[0], "asc": r[1], "asc_en": r[2],
                "node_id": r[3], "node": r[4], "node_en": r[5],
                "choices": json.loads(r[6] or "[]"), "stats": r[7],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "count": len(items), "items": items}
    finally:
        conn.close()


def query_class_overrides(class_query: str = "", lang: str = "tw", limit: int = 60) -> dict[str, Any]:
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "class-overrides",
        ("class_tree_overrides",),
        extra_on_error={"elapsed_ms": 0, "count": 0, "items": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        clauses, params = [], []
        if class_query:
            like_q = f"%{class_query.strip()}%"
            clauses.append("(class_key LIKE ? OR class_tw LIKE ? OR class_cn LIKE ? OR class_en LIKE ? OR name_tw LIKE ? OR name_cn LIKE ? OR name_en LIKE ?)")
            params.extend([like_q] * 7)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT class_key, class_{sfx}, node_id, name_{sfx}, name_en, is_notable, stats_{sfx}
            FROM class_tree_overrides {where}
            ORDER BY class_key, is_notable DESC, node_id
            LIMIT ?
        """
        rows = conn.execute(sql, (*params, limit)).fetchall()
        items = [
            {
                "class_key": r[0], "class_name": r[1], "node_id": r[2],
                "name": r[3], "name_en": r[4], "is_notable": bool(r[5]), "stats": r[6],
            }
            for r in rows
        ]
        return {"ok": True, "status": "OK", "active_version": load_active_version(), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "count": len(items), "items": items}
    finally:
        conn.close()


def match_entities_longest(text: str, entity_types: tuple[str, ...] = ("unique", "skill", "spirit", "support"), lang: str = "tw") -> dict[str, Any]:
    """最长词优先不重叠实体匹配（防止短词拆开暗金/授予技能长名称）。"""
    t0 = time.perf_counter()
    sfx = _lang_col(lang)
    conn, err = _open_checked_conn(
        "match-entities",
        ("entities",),
        extra_on_error={"elapsed_ms": 0, "count": 0, "matches": []},
    )
    if err is not None:
        return err
    assert conn is not None
    try:
        ph = ",".join("?" for _ in entity_types)
        rows = conn.execute(
            f"SELECT entity_type, slug, name_tw, name_cn, name_en FROM entities WHERE entity_type IN ({ph})",
            entity_types,
        ).fetchall()
        candidates: list[tuple[str, str, str, str, str]] = []
        seen_term: set[str] = set()
        for et, slug, n_tw, n_cn, n_en in rows:
            display = {"tw": n_tw, "cn": n_cn, "en": n_en}.get(sfx) or n_tw or n_en
            for term in (n_tw, n_cn, n_en):
                t_clean = (term or "").strip()
                if len(t_clean) < 2:
                    continue
                key = t_clean.lower()
                if key in seen_term:
                    continue
                seen_term.add(key)
                candidates.append((t_clean, et, slug, display, n_en or ""))
        # 最长词优先
        candidates.sort(key=lambda x: len(x[0]), reverse=True)
        occupied = [False] * len(text)
        matches: list[dict[str, Any]] = []
        low_text = text.lower()
        for term, et, slug, display, n_en in candidates:
            tl = term.lower()
            start = 0
            while True:
                idx = low_text.find(tl, start)
                if idx < 0:
                    break
                end = idx + len(term)
                if not any(occupied[idx:end]):
                    for i in range(idx, end):
                        occupied[i] = True
                    matches.append({
                        "start": idx, "end": end, "matched": text[idx:end],
                        "entity_type": et, "slug": slug, "name": display, "name_en": n_en,
                    })
                start = end
        matches.sort(key=lambda x: x["start"])
        return {"ok": True, "status": "OK", "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "count": len(matches), "matches": matches}
    finally:
        conn.close()


def _format_detail_cache_hint(
    cache_status: str,
    detail_fetched_at: str,
    has_usable_detail: bool,
) -> str:
    ts = f"（归档时间: {detail_fetched_at}）" if detail_fetched_at else ""
    if cache_status == "local_hit":
        return f"已命中本地三语详情缓存，未联网请求{ts}"
    if cache_status == "fetched_and_archived":
        return f"已按需联网拉取三语详情并写入本地知识库，下次查询将直接复用缓存{ts}"
    m_reason = re.search(r"\((.+)\)\s*$", cache_status or "")
    reason = m_reason.group(1).strip() if m_reason else "未更新缓存"
    if has_usable_detail:
        return f"未写入新缓存（{reason}），已保留本地底座与可用旧详情{ts}"
    return f"未写入本地缓存（{reason}），当前仅展示本地底座数据"


def _format_detail_cli_text(res: dict[str, Any], lang: str = "tw") -> str:
    item = res.get("item") or {}
    detail = item.get("detail") or {}
    cache_status = str(item.get("cache_status") or "")
    fetched_at = str(item.get("detail_fetched_at") or "")
    has_usable_detail = _is_valid_locale_detail(detail)

    name = str(item.get("name") or item.get("slug") or "")
    name_en = str(item.get("name_en") or "")
    title = f"{name} ({name_en})" if (name_en and name_en != name) else name
    lines: list[str] = [
        f"[{item.get('active_version', '')} | {item.get('entity_type', '')}/{item.get('slug', '')} | lang={lang}] {title}",
        f"存库状态: {_format_detail_cache_hint(cache_status, fetched_at, has_usable_detail)} [{cache_status}]",
    ]
    if item.get("base"):
        lines.append(f"底材/归属: {item['base']}")
    if item.get("tags"):
        lines.append(f"标签: {item['tags']}")
    if item.get("req"):
        lines.append(f"需求: {item['req']}")
    if detail.get("requirements") and detail.get("requirements") != item.get("req"):
        lines.append(f"详情需求: {detail['requirements']}")
    if detail.get("properties"):
        lines.append("属性: " + " | ".join(str(x) for x in detail["properties"]))
    if detail.get("description"):
        lines.append(f"说明: {detail['description']}")
    if detail.get("implicit_mods"):
        lines.append("基底词缀:")
        for m in detail["implicit_mods"]:
            lines.append(f"  - {m}")
    if detail.get("explicit_mods"):
        lines.append("显式词缀:")
        for m in detail["explicit_mods"]:
            lines.append(f"  - {m}")
    if detail.get("cultivated_mods"):
        lines.append("瓦尔栽培词缀:")
        for m in detail["cultivated_mods"]:
            lines.append(f"  - {m}")
    if detail.get("quality_mods"):
        lines.append("品质效果: " + " ; ".join(str(x) for x in detail["quality_mods"]))
    if detail.get("keyword_effects"):
        lines.append("关键词机制:")
        for kw in detail["keyword_effects"]:
            lines.append(f"  - {kw}")
    if detail.get("recommended_supports"):
        lines.append("推荐辅助宝石:")
        for row in detail["recommended_supports"]:
            tier = row.get("tier", "")
            gems = ", ".join(str(g.get("name") or g.get("slug") or "") for g in (row.get("gems") or []))
            if gems:
                lines.append(f"  - {tier}: {gems}")
    if not has_usable_detail and item.get("mods"):
        lines.append("本地底座词条:")
        for ln in str(item["mods"]).splitlines():
            s = ln.strip()
            if s:
                lines.append(f"  - {s}")
    if detail.get("flavour"):
        lines.append(f"背景: {detail['flavour']}")
    return "\n".join(lines)


def _is_unsynced_or_failed(res: dict[str, Any]) -> bool:
    return res.get("status") == "NEEDS_SYNC" or (res.get("ok") is False)


def _emit_needs_sync_and_exit(res: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        details: list[str] = []
        if res.get("db_exists") is False:
            details.append(f"db_missing={res.get('db_path', '')}")
        if res.get("missing_tables"):
            details.append(f"missing_tables={','.join(res['missing_tables'])}")
        if res.get("empty_tables"):
            details.append(f"empty_tables={','.join(res['empty_tables'])}")
        if res.get("missing_dependencies"):
            details.append(f"missing_deps={','.join(res['missing_dependencies'])}")
        detail_str = f" ({'; '.join(details)})" if details else ""
        msg = res.get("error") or res.get("hint") or "知识库尚未完成同步"
        print(f"[NEEDS_SYNC] {msg}{detail_str}", file=sys.stderr)
        if res.get("sync_commands"):
            print("补全提示: " + " ; ".join(res["sync_commands"]), file=sys.stderr)
    sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="PoE2 三语两层知识库检索 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="查看底座状态与版本")

    p_c = sub.add_parser("classes", help="按当前版本权威底材表查询全部装备/武器类别的实装状态（active vs unreleased）")
    p_c.add_argument("--group", default="", help="按分组过滤（如 weapon, armour, accessory, jewel, flask）")
    p_c.add_argument("--availability", default="", help="按状态过滤（如 active, unreleased_in_version）")
    p_c.add_argument("--json", action="store_true")

    p_a = sub.add_parser("any-set-triggers", help="扫描底层带 triggerable_in_any_set（副手可触发）的装备赋予技能（含限制条件）")
    p_a.add_argument("--weapons-only", action="store_true", help="仅列出武器栏来源（含血印、暗金武器、陷阱/法杖底材）")
    p_a.add_argument("--json", action="store_true")

    p_au = sub.add_parser("audit", help="跨全库 4 大真源一键溯源（全7类实体+词缀池+PoB底层限制+底材实装状态，防早停/防2字词漏检）")
    p_au.add_argument("query")
    p_au.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_au.add_argument("--limit", type=int, default=30)
    p_au.add_argument("--json", action="store_true")

    p_s = sub.add_parser("search", help="跨全库三语关键词联查")
    p_s.add_argument("query")
    p_s.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_s.add_argument("--supports", action="store_true")
    p_s.add_argument("--broad", action="store_true", help="关闭严格机制门槛，使用宽松全词匹配")
    p_s.add_argument("--limit", type=int, default=20)
    p_s.add_argument("--json", action="store_true")

    p_l = sub.add_parser("list", help="按官方标签/实体类型/部位结构化全量枚举（不截断、附带 granted_by）")
    p_l.add_argument("--type", dest="types", default="skill,spirit", help="逗号分隔类型：skill,spirit,unique,ascendancy,support,notable,keystone")
    p_l.add_argument("--tag", default="", help="官方标签过滤（如 Trigger, Buff, Persistent, Aura, Body Armour）")
    p_l.add_argument("--slot", default="", help="部位/子类型过滤（如 Body Armour, Belts, Tower Shields）")
    p_l.add_argument("--granted-only", action="store_true", help="仅列出赋予技能或带 Grants Skill 的实体")
    p_l.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_l.add_argument("--limit", type=int, default=200)
    p_l.add_argument("--json", action="store_true")

    p_d = sub.add_parser("detail", help="查询单条详情（自动校验版本并按需联网归档）")
    p_d.add_argument("entity_type")
    p_d.add_argument("slug")
    p_d.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_d.add_argument("--refresh", action="store_true")
    p_d.add_argument("--offline", action="store_true", help="离线模式（仅查本地底座与已有缓存，不联网）")
    p_d.add_argument("--json", action="store_true")

    p_v = sub.add_parser("vaal", help="查询瓦尔宝珠腐化附魔池（34 部位）")
    p_v.add_argument("query", nargs="?", default="")
    p_v.add_argument("--category", default="", help="部位过滤（如 Bows, Wands, Amulets, 弓）")
    p_v.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_v.add_argument("--limit", type=int, default=40)
    p_v.add_argument("--json", action="store_true")

    p_an = sub.add_parser("anoint", help="查询液化情感涂油配方（960 条）")
    p_an.add_argument("query", nargs="?", default="")
    p_an.add_argument("--anoint-only", action="store_true", help="仅列涂油专属核心天赋")
    p_an.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_an.add_argument("--limit", type=int, default=30)
    p_an.add_argument("--json", action="store_true")

    p_b = sub.add_parser("bases", help="查询装备底材数值表并按 DPS/护甲/护盾/暴击等排序")
    p_b.add_argument("query", nargs="?", default="")
    p_b.add_argument("--category", default="")
    p_b.add_argument("--sort", default="req_level", choices=("req_level", "phys_dps", "crit", "aps", "armour", "evasion", "es", "block", "spirit"))
    p_b.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_b.add_argument("--limit", type=int, default=30)
    p_b.add_argument("--json", action="store_true")

    p_rk = sub.add_parser("rank-skills", help="跨全库按指定宝石等级（1-40）排行攻击倍率/法术点伤/魔力消耗")
    p_rk.add_argument("--level", type=int, default=20)
    p_rk.add_argument("--metric", default="damage_pct", choices=("damage_pct", "spell_avg", "mana_cost"))
    p_rk.add_argument("--type", dest="etype", default="")
    p_rk.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_rk.add_argument("--limit", type=int, default=25)
    p_rk.add_argument("--json", action="store_true")

    p_eg = sub.add_parser("endgame", help="查询终局百科（boss/monster_mod/monster_stat/spectre/atlas_passive/catalyst/quest_reward/waystone/game_constant）")
    p_eg.add_argument("query", nargs="?", default="")
    p_eg.add_argument("--kind", default="", choices=("", "boss", "monster_mod", "monster_stat", "spectre", "atlas_passive", "catalyst", "quest_reward", "waystone", "game_constant"))
    p_eg.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_eg.add_argument("--limit", type=int, default=30)
    p_eg.add_argument("--json", action="store_true")

    p_ac = sub.add_parser("ascendancy-choices", help="查询升华互斥可选分支与武器大师战团效果")
    p_ac.add_argument("query", nargs="?", default="")
    p_ac.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_ac.add_argument("--json", action="store_true")

    p_co = sub.add_parser("class-overrides", help="查询 12 职业专属出门天赋覆盖（overridePairs）")
    p_co.add_argument("query", nargs="?", default="")
    p_co.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_co.add_argument("--limit", type=int, default=60)
    p_co.add_argument("--json", action="store_true")

    p_me = sub.add_parser("match-entities", help="对文本执行最长词优先不重叠实体匹配")
    p_me.add_argument("text")
    p_me.add_argument("--lang", default="tw", choices=("tw", "cn", "en"))
    p_me.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "status":
        res = get_kb_status()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if _is_unsynced_or_failed(res):
            sys.exit(1)
    elif args.cmd == "classes":
        res = list_item_classes(group=args.group, availability=args.availability)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | active={res['active_count']} unreleased={res['unreleased_count']}]")
            for it in res["items"]:
                print(f"- [{it['class_availability']}] {it['item_class']} ({it['label']}) | group={it['item_group']} | pob_bases={it['pob_base_count']} ({it['pob_base_file']}) | bloodmark={it['bloodmark_count']}")
    elif args.cmd == "any-set-triggers":
        res = list_any_set_triggers(weapons_only=args.weapons_only)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | total={res['total']} | weapons_only={res['weapons_only']}]")
            for it in res["items"]:
                cd_str = f"{it['cooldown']}s" if it["cooldown"] is not None else "no-cd"
                obt = "" if it["obtainable"] else " [weight=0/unobtainable]"
                rst = f" [RESTRICTED: {', '.join(it['restrictions'])}]" if it.get("restrictions") else ""
                off = "OFFHAND_OK" if it.get("true_offhand_usable") else "RESTRICTED"
                print(f"- [{off}|{it['source_kind']}] {it['name_en']} ({it['skill_id']}, {cd_str}){obt}{rst} | {it['source_hint']}")
    elif args.cmd == "audit":
        res = audit_term(args.query, lang=args.lang, limit_per_source=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms] AUDIT: {res['query']}")
            for et, items in res["entities_by_type"].items():
                print(f"  [{et}] ({len(items)}): " + ", ".join(f"{x['name']}({x['name_en']})" for x in items[:10]))
            if res["local_mods"]:
                print(f"  [local_mods] ({len(res['local_mods'])}):")
                for m in res["local_mods"][:10]:
                    print(f"    - [{m['generation']}] {m['text']} | slots={','.join(m['slots'][:6])}")
            if res["pob_skills"]:
                print(f"  [pob_skills] ({len(res['pob_skills'])}):")
                for ps in res["pob_skills"][:10]:
                    print(f"    - {ps['skill_id']} ({ps['name_en']}) | any_set={ps['triggerable_in_any_set']} | restrictions={ps['restrictions']} | weapons={ps['weapon_types']}")
            if res["item_classes"]:
                print("  [item_classes]: " + ", ".join(f"{c['item_class']}={c['class_availability']}({c['pob_base_count']})" for c in res["item_classes"]))
    elif args.cmd == "search":
        res = search_synergy(args.query, lang=args.lang, include_supports=args.supports, strict=not args.broad, limit_per_group=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | lang={res['lang']} | strict={res['strict']}] {res['query']}")
            print(f"联动暗金 ({len(res['uniques'])}):", ", ".join(x["name"] for x in res["uniques"][:10]))
            print(f"联动技能 ({len(res['skills'])}):", ", ".join(x["name"] for x in res["skills"][:10]))
            print(f"联动天赋 ({len(res['passives'])}):", ", ".join(x["name"] for x in res["passives"][:10]))
    elif args.cmd == "list":
        etypes = [t.strip() for t in (args.types or "").split(",") if t.strip()]
        res = list_entities(entity_types=etypes, tag=args.tag, slot=args.slot, granted_only=args.granted_only, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | {res['returned']}/{res['total_matched']}]")
            for it in res["items"]:
                gb = f" [赋予来源: {', '.join(it['granted_by'])}]" if it.get("granted_by") else ""
                print(f"- [{it['entity_type']}] {it['name']} ({it['name_en']}){gb}: {it['summary']}")
    elif args.cmd == "detail":
        res = get_entity_detail(
            args.entity_type,
            args.slug,
            lang=args.lang,
            force_refresh=args.refresh,
            auto_fetch=not args.offline,
        )
        if _is_unsynced_or_failed(res):
            if res.get("status") == "NEEDS_SYNC":
                _emit_needs_sync_and_exit(res, as_json=args.json)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(res.get("error") or "查询失败", file=sys.stderr)
            sys.exit(1)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(_format_detail_cli_text(res, lang=args.lang))
    elif args.cmd == "vaal":
        res = query_vaal_enchants(query=args.query, category=args.category, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | count={res['count']}]")
            for it in res["items"]:
                print(f"- [{it['category']}|{it['category_slug']}] (ilvl {it['level']}, w={it['weight']}) {it['text']}")
    elif args.cmd == "anoint":
        res = query_anoints(query=args.query, anoint_only=args.anoint_only, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | count={res['count']}]")
            for it in res["items"]:
                tag = " [涂油專屬]" if it["anoint_only"] else ""
                print(f"- {it['name']} ({it['name_en']}){tag} | {it['recipe']}\n    {it['stats'].replace(chr(10), ' ; ')}")
    elif args.cmd == "bases":
        res = query_bases(query=args.query, category=args.category, sort_by=args.sort, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | sort={res['sort_by']} | count={res['count']}]")
            for it in res["items"]:
                print(f"- [{it['category']}] {it['name']} ({it['name_en']}) Lv{it['req_level']} | pDPS={it['phys_dps']} crit={it['crit_chance']}% aps={it['aps']} AR={it['armour']} EV={it['evasion']} ES={it['energy_shield']} | {it['implicits'].replace(chr(10), ' ; ')}")
    elif args.cmd == "rank-skills":
        res = rank_skills_by_level(level=args.level, metric=args.metric, entity_type=args.etype, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | Lv{res['level']} by {res['metric']}]")
            for i, it in enumerate(res["items"], 1):
                print(f"{i:2d}. {it['name']} ({it['name_en']}) | dmg%={it['damage_pct']}% spellAvg={it['spell_avg']} ({it['spell_min']}-{it['spell_max']}) mana={it['mana_cost']}")
    elif args.cmd == "endgame":
        res = query_endgame(kind=args.kind, query=args.query, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | kind={res['kind']} | count={res['count']}]")
            for it in res["items"]:
                print(f"- [{it['kind']}|{it['category']}] {it['name']} ({it['name_en']}): {it['summary'].replace(chr(10), ' ; ')}")
    elif args.cmd == "ascendancy-choices":
        res = query_ascendancy_choices(asc_query=args.query, lang=args.lang)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | count={res['count']}]")
            for it in res["items"]:
                parts = []
                for c in it["choices"]:
                    if isinstance(c, dict):
                        cname = (c.get("name") or "").strip()
                        cstats = "; ".join(c.get("stats") or [])
                        parts.append(f"{cname}: {cstats}" if cname else cstats)
                    else:
                        parts.append(str(c))
                print(f"- [{it['asc']}] {it['node']} ({it['node_en']}) => {' | '.join(parts)}")
    elif args.cmd == "class-overrides":
        res = query_class_overrides(class_query=args.query, lang=args.lang, limit=args.limit)
        if _is_unsynced_or_failed(res):
            _emit_needs_sync_and_exit(res, as_json=args.json)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[{res['active_version']} | {res['elapsed_ms']}ms | count={res['count']}]")
            for it in res["items"]:
                nt = "★" if it["is_notable"] else "·"
                print(f"- [{it['class_name']}] {nt} {it['name']} ({it['name_en']}): {it['stats'].replace(chr(10), ' ; ')}")
    elif args.cmd == "match-entities":
        res = match_entities_longest(args.text, lang=args.lang)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if _is_unsynced_or_failed(res):
            sys.exit(1)


if __name__ == "__main__":
    main()
