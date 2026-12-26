#!/usr/bin/env python3
"""
Route A: 极简自研 LuaJIT 无头构筑计算桥（零第三方 GPL 封装壳，支持 PoE2 & PoE1）
直接通过 Python ctypes 加载官方 MIT PoB2 / PoB1 原生 lua51.dll (LuaJIT 2.1)，
支持：
  - calc        : 完整构筑快照（DPS / EHP / 抗性 / 精魂 / 装备槽）
  - whatif      : 自定义词缀 What-If 差值重算（before / after / delta %）
  - anoint-rank : 涂油 / 显著天赋帕累托增幅排行（按 DPS% 或 EHP% 排序）
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path


class CharacterPageError(ValueError):
    """poe.ninja 角色展示页无法直拉 raw PoB 码时的结构化异常。"""

    def __init__(self, url: str, game: str = "poe2") -> None:
        self.url = url
        self.game = game
        self.error_code = "CHARACTER_PAGE_REQUIRES_POB_CODE"
        self.next_action = (
            "严禁在浏览器中逐项翻看装备、技能或天赋树；"
            "若需访问该页面，只允许单步点击页面上的 'Copy PoB code' 按钮获取 PoB 导入码并立即退出浏览器，"
            f"随后将导入码保存并通过 pob_bridge.cmd --game {game} --mode inspect --code-file <path> "
            "由本机无头 PoB 完成全量解析与计算。"
        )
        super().__init__(
            f"这是 poe.ninja 角色展示页链接（无公开直拉 PoB API，直连会返回 HTTP 403）。{self.next_action}"
        )

BRIDGE_DIR = Path(__file__).resolve().parent
HEADLESS_LUA = BRIDGE_DIR / "headless_host.lua"

DEFAULT_ENGINE_DIRS = {
    "poe2": BRIDGE_DIR / "engines" / "PoE2",
    "poe1": BRIDGE_DIR / "engines" / "PoE1",
}


def resolve_engine_dir(game: str, custom_dir: str | None = None) -> Path:
    p = Path(custom_dir).resolve() if custom_dir else DEFAULT_ENGINE_DIRS[game].resolve()
    if (p / "Launch.lua").exists() and (p / "lua51.dll").exists():
        return p
    raise FileNotFoundError(f"未找到 {game} 官方 PoB 引擎目录（需含 Launch.lua 与 lua51.dll）: {p}")


def decode_pob_code(code: str) -> str:
    text = code.strip()
    if text.startswith("<?xml") or text.startswith("<PathOfBuilding"):
        return text
    clean = "".join(text.split())
    clean = clean.replace("-", "+").replace("_", "/")
    pad = (-len(clean)) % 4
    try:
        raw = base64.b64decode(clean + ("=" * pad))
        return zlib.decompress(raw).decode("utf-8", errors="replace")
    except Exception as exc:
        preview = text[:120].replace("\n", " ")
        raise ValueError(f"无法解码 PoB 导入码（响应可能不是有效 PoB 码）: {exc} | 预览: {preview}") from exc


def resolve_build_site_url(url: str, game: str = "poe2") -> tuple[str, str]:
    """将常见 PoB 分享链接或协议 URI 归一化为可直接下载原始 PoB 码的 URL。"""
    u = url.strip().strip("<>\"'")

    # 1. 协议处理 URI: pob://... 或 pob2://...
    m_proto = re.match(r"^(pob2?):[/\\]*([a-z0-9_-]+)[/\\]+(.+?)\s*$", u, re.IGNORECASE)
    if m_proto:
        scheme = m_proto.group(1).lower()
        site_id = m_proto.group(2).lower()
        build_id = m_proto.group(3).strip("/")
        proto_game = "poe2" if scheme == "pob2" else "poe1"
        if site_id == "poeninja":
            return f"https://poe.ninja/{proto_game}/pob/raw/{build_id}", "poe.ninja"
        if site_id == "pobbin":
            return f"https://pobb.in/pob/{build_id}", "pobb.in"
        if site_id == "maxroll":
            seg = "poe2" if proto_game == "poe2" else "poe"
            return f"https://maxroll.gg/{seg}/api/pob/{build_id}", "maxroll.gg"
        if site_id == "poe2db":
            return f"https://poe2db.tw/pob/{build_id}/raw", "poe2db.tw"
        if site_id == "poedb":
            return f"https://poedb.tw/pob/{build_id}/raw", "poedb.tw"
        if site_id == "pobcodes":
            return f"https://api.pob.codes/{build_id}/raw", "pob.codes"
        raise ValueError(f"不支持的 PoB 协议链接站点: {u}")

    if not re.match(r"^https?://", u, re.IGNORECASE):
        u = "https://" + u

    parsed = urllib.parse.urlparse(u)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/")

    # 2. poe.ninja / poe2.ninja
    if host in ("poe.ninja", "poe2.ninja"):
        m_raw = re.match(r"^/(poe1|poe2)/pob/raw/([^/\s]+)$", path, re.IGNORECASE)
        if m_raw:
            return f"https://poe.ninja/{m_raw.group(1).lower()}/pob/raw/{m_raw.group(2)}", "poe.ninja"
        m_raw_short = re.match(r"^/pob/raw/([^/\s]+)$", path, re.IGNORECASE)
        if m_raw_short:
            ver = "poe2" if (host == "poe2.ninja" or game == "poe2") else "poe1"
            return f"https://poe.ninja/{ver}/pob/raw/{m_raw_short.group(1)}", "poe.ninja"
        m_pob = re.match(r"^/(?:(poe1|poe2)/)?pob/([^/\s]+)$", path, re.IGNORECASE)
        if m_pob:
            ver = m_pob.group(1).lower() if m_pob.group(1) else ("poe2" if (host == "poe2.ninja" or game == "poe2") else "poe1")
            return f"https://poe.ninja/{ver}/pob/raw/{m_pob.group(2)}", "poe.ninja"
        if "/profile/" in path.lower() or "/builds/" in path.lower() or "/character/" in path.lower():
            detected_game = "poe2" if (host == "poe2.ninja" or path.lower().startswith("/poe2/")) else ("poe1" if path.lower().startswith("/poe1/") else game)
            raise CharacterPageError(url, game=detected_game)
        raise ValueError(f"无法识别的 poe.ninja 链接格式（期望 /poe2/pob/<id> 或 /poe1/pob/<id>）: {url}")

    # 3. pobb.in
    if host == "pobb.in":
        m_pob = re.match(r"^/pob/([^/\s]+)$", path, re.IGNORECASE)
        if m_pob:
            return f"https://pobb.in/pob/{m_pob.group(1)}", "pobb.in"
        m_raw = re.match(r"^/([^/\s]+)/raw$", path, re.IGNORECASE)
        if m_raw:
            return f"https://pobb.in/{m_raw.group(1)}/raw", "pobb.in"
        m_id = re.match(r"^/([^/\s]+)$", path)
        if m_id:
            return f"https://pobb.in/{m_id.group(1)}/raw", "pobb.in"
        raise ValueError(f"无法识别的 pobb.in 链接格式: {url}")

    # 4. maxroll.gg
    if host == "maxroll.gg":
        m_api = re.match(r"^/(poe2|poe)/api/pob/([^/\s]+)$", path, re.IGNORECASE)
        if m_api:
            return f"https://maxroll.gg/{m_api.group(1).lower()}/api/pob/{m_api.group(2)}", "maxroll.gg"
        m_pob = re.match(r"^/(poe2|poe)/pob/([^/\s]+)$", path, re.IGNORECASE)
        if m_pob:
            return f"https://maxroll.gg/{m_pob.group(1).lower()}/api/pob/{m_pob.group(2)}", "maxroll.gg"
        raise ValueError(f"无法识别的 maxroll.gg PoB 链接格式: {url}")

    # 5. poe2db.tw / poedb.tw
    if host in ("poe2db.tw", "poedb.tw"):
        m_db = re.match(r"^/pob/([^/\s]+?)(?:/raw)?$", path, re.IGNORECASE)
        if m_db:
            return f"https://{host}/pob/{m_db.group(1)}/raw", host
        raise ValueError(f"无法识别的 {host} PoB 链接格式: {url}")

    # 6. pob.codes
    if host == "pob.codes":
        m_pc = re.match(r"^/b/([^/\s]+)$", path, re.IGNORECASE)
        if m_pc:
            return f"https://api.pob.codes/{m_pc.group(1)}/raw", "pob.codes"
    if host == "api.pob.codes":
        m_pc_raw = re.match(r"^/([^/\s]+)/raw$", path, re.IGNORECASE)
        if m_pc_raw:
            return f"https://api.pob.codes/{m_pc_raw.group(1)}/raw", "pob.codes"

    # 7. pastebin.com / pastebinp.com
    if host in ("pastebin.com", "pastebinp.com"):
        m_pb = re.match(r"^/(?:raw/)?([A-Za-z0-9]+)$", path)
        if m_pb:
            return f"https://{host}/raw/{m_pb.group(1)}", host

    # 8. rentry.co / rentry.org
    if host in ("rentry.co", "rentry.org"):
        m_rt = re.match(r"^/(?:paste/)?([A-Za-z0-9_-]+)(?:/raw)?$", path)
        if m_rt:
            return f"https://{host}/paste/{m_rt.group(1)}/raw", host

    # 9. 其他直链（默认原样请求）
    return u, host or "direct"


def fetch_build_xml(url: str, game: str = "poe2") -> tuple[str, dict]:
    raw_url, site = resolve_build_site_url(url, game=game)
    user_agents = [
        "Path of Building/2.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    ]
    last_err: Exception | None = None
    body: str | None = None
    for idx, ua in enumerate(user_agents):
        req = urllib.request.Request(
            raw_url,
            headers={
                "User-Agent": ua,
                "Accept": "text/plain, application/xml, text/xml, */*",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read().decode("utf-8", errors="replace").strip()
            break
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (403, 406) and idx + 1 < len(user_agents):
                continue
            raise RuntimeError(f"拉取 {site} 原始 PoB 码失败（HTTP {exc.code}）: {raw_url}") from exc
        except urllib.error.URLError as exc:
            last_err = exc
            raise RuntimeError(f"连接 {site} 失败（{exc.reason}）: {raw_url}") from exc

    if body is None:
        raise RuntimeError(f"拉取 {site} 原始 PoB 码失败: {last_err}")

    head_lower = body[:200].lstrip().lower()
    if head_lower.startswith("<!doctype html") or head_lower.startswith("<html"):
        raise RuntimeError(
            f"{site} 返回了 HTML 页面而非 PoB 原始码（可能遇到 Cloudflare/反爬拦截或链接已失效）: {raw_url}"
        )

    xml_text = decode_pob_code(body)
    return xml_text, {"site": site, "source_url": url, "raw_url": raw_url}


def fetch_pobb_xml(url: str, game: str = "poe2") -> str:
    xml_text, _ = fetch_build_xml(url, game=game)
    return xml_text


def parse_item_raw_text(raw_text: str) -> dict:
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    rarity = ""
    name = ""
    base = ""
    mods: list[str] = []
    meta: dict[str, str] = {}
    header_done = False
    for idx, ln in enumerate(lines):
        if ln.startswith("Rarity:"):
            rarity = ln.split(":", 1)[1].strip()
            continue
        if not name and ":" not in ln:
            name = ln
            continue
        if name and not base and not header_done and ":" not in ln and not ln.startswith("{") and not ln.startswith("Implicits:"):
            base = ln
            header_done = True
            continue
        if any(
            ln.startswith(prefix)
            for prefix in (
                "Unique ID:",
                "Item Level:",
                "Quality:",
                "Sockets:",
                "LevelReq:",
                "Implicits:",
                "Armour:",
                "Energy Shield:",
                "Evasion:",
                "Physical Damage:",
                "Elemental Damage:",
                "Critical Strike Chance:",
                "Attacks per Second:",
                "Radius:",
                "Limited to:",
                "Catalyst:",
                "CatalystQuality:",
            )
        ):
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip()
            header_done = True
            continue
        header_done = True
        mods.append(ln)
    return {
        "rarity": rarity,
        "name": name,
        "base": base,
        "meta": meta,
        "mods": mods,
    }


def parse_pob_xml_details(xml_text: str) -> dict:
    """从 PoB XML 中提取完整的装备词缀、技能连法、天赋树节点/武器套装组与配置，避免去网页逐项翻看。"""
    root = ET.fromstring(xml_text.strip())
    build_el = root.find("Build")
    build_info = dict(build_el.attrib) if build_el is not None else {}

    # 1. Items & active ItemSet
    items_el = root.find("Items")
    items_by_id: dict[str, dict] = {}
    equipped: list[dict] = []
    if items_el is not None:
        for it in items_el.findall("Item"):
            iid = it.attrib.get("id", "")
            parsed = parse_item_raw_text(it.text or "")
            parsed["id"] = iid
            items_by_id[iid] = parsed

        active_set_id = items_el.attrib.get("activeItemSet", "1")
        target_set = None
        for iset in items_el.findall("ItemSet"):
            if iset.attrib.get("id") == active_set_id:
                target_set = iset
                break
        if target_set is None:
            sets = items_el.findall("ItemSet")
            target_set = sets[0] if sets else None

        slot_containers = [items_el] + ([target_set] if target_set is not None else [])
        seen_slots: set[str] = set()
        for container in slot_containers:
            for sl in container.findall("Slot"):
                slot_name = sl.attrib.get("name", "")
                iid = sl.attrib.get("itemId", "0")
                if not slot_name or iid in ("", "0") or slot_name in seen_slots:
                    continue
                seen_slots.add(slot_name)
                entry = {"slot": slot_name, "item_id": iid}
                if iid in items_by_id:
                    entry.update(items_by_id[iid])
                equipped.append(entry)

    # 2. Skills & active SkillSet
    skills_el = root.find("Skills")
    skill_groups: list[dict] = []
    if skills_el is not None:
        active_skill_set = skills_el.attrib.get("activeSkillSet", "1")
        target_ss = None
        for ss in skills_el.findall("SkillSet"):
            if ss.attrib.get("id") == active_skill_set:
                target_ss = ss
                break
        skill_nodes = target_ss.findall("Skill") if target_ss is not None else skills_el.findall("Skill")
        for idx, sk in enumerate(skill_nodes, start=1):
            gems = []
            for g in sk.findall("Gem"):
                gems.append(
                    {
                        "name": g.attrib.get("nameSpec") or g.attrib.get("skillId") or "",
                        "level": int(g.attrib.get("level", "0") or 0),
                        "quality": int(g.attrib.get("quality", "0") or 0),
                        "enabled": g.attrib.get("enabled", "true").lower() != "false",
                        "gem_id": g.attrib.get("gemId", ""),
                    }
                )
            skill_groups.append(
                {
                    "index": idx,
                    "slot": sk.attrib.get("slot", ""),
                    "label": sk.attrib.get("label", ""),
                    "enabled": sk.attrib.get("enabled", "true").lower() != "false",
                    "main_active_skill": sk.attrib.get("mainActiveSkill", ""),
                    "include_in_full_dps": sk.attrib.get("includeInFullDPS", "false").lower() == "true",
                    "gems": gems,
                }
            )

    # 3. Passive Tree (active spec, nodes, weapon sets, sockets)
    tree_el = root.find("Tree")
    tree_info: dict = {}
    if tree_el is not None:
        active_spec_idx = int(tree_el.attrib.get("activeSpec", "1") or 1)
        specs = tree_el.findall("Spec")
        spec_el = specs[active_spec_idx - 1] if 1 <= active_spec_idx <= len(specs) else (specs[0] if specs else None)
        if spec_el is not None:
            raw_nodes = (spec_el.attrib.get("nodes") or "").strip()
            node_ids = [int(x) for x in raw_nodes.split(",") if x.strip().isdigit()]
            sockets = []
            sockets_el = spec_el.find("Sockets")
            if sockets_el is not None:
                for sock in sockets_el.findall("Socket"):
                    iid = sock.attrib.get("itemId", "0")
                    if iid not in ("", "0"):
                        s_entry = {
                            "node_id": int(sock.attrib.get("nodeId", "0") or 0),
                            "item_id": iid,
                        }
                        if iid in items_by_id:
                            s_entry["item_name"] = items_by_id[iid].get("name", "")
                            s_entry["item_base"] = items_by_id[iid].get("base", "")
                            s_entry["mods"] = items_by_id[iid].get("mods", [])
                        sockets.append(s_entry)

            weapon_sets: dict[str, list[int]] = {}
            sets_el = spec_el.find("Sets")
            if sets_el is not None:
                for ws in sets_el.findall("Set"):
                    ws_id = ws.attrib.get("id", "")
                    ws_nodes = [int(x) for x in (ws.attrib.get("nodes") or "").split(",") if x.strip().isdigit()]
                    if ws_id:
                        weapon_sets[ws_id] = ws_nodes

            tree_info = {
                "active_spec": active_spec_idx,
                "spec_count": len(specs),
                "title": spec_el.attrib.get("title", ""),
                "tree_version": spec_el.attrib.get("treeVersion", ""),
                "class_id": spec_el.attrib.get("classId", ""),
                "ascend_class_id": spec_el.attrib.get("ascendClassId", ""),
                "node_count": len(node_ids),
                "nodes": node_ids,
                "weapon_sets": weapon_sets,
                "jewel_sockets": sockets,
            }

    # 4. Config inputs
    cfg_el = root.find("Config")
    config_inputs: dict[str, str] = {}
    if cfg_el is not None:
        active_cfg = cfg_el.attrib.get("activeConfigSet", "1")
        target_cfg = None
        for cs in cfg_el.findall("ConfigSet"):
            if cs.attrib.get("id") == active_cfg:
                target_cfg = cs
                break
        cfg_container = target_cfg if target_cfg is not None else cfg_el
        for inp in cfg_container.findall("Input"):
            k = inp.attrib.get("name", "")
            v = inp.attrib.get("string") or inp.attrib.get("number") or inp.attrib.get("boolean") or ""
            if k:
                config_inputs[k] = v

    return {
        "build_xml_meta": {
            "level": build_info.get("level", ""),
            "class_name": build_info.get("className", ""),
            "ascend_class_name": build_info.get("ascendClassName", ""),
            "main_socket_group": build_info.get("mainSocketGroup", ""),
            "target_version": build_info.get("targetVersion", ""),
        },
        "items": equipped,
        "skills": skill_groups,
        "tree": tree_info,
        "config": config_inputs,
    }


def normalize_lua_path(path: Path | str) -> str:
    """将本地路径归一化为正斜杠形式，避免 Windows 反斜杠在路径拼接中产生歧义。"""
    return str(path).replace("\\", "/")


def lua_string_literal(value: str) -> str:
    """将字符串安全编码为 Lua 5.1 / LuaJIT 双引号字面量（保留 UTF-8 原字符，不生成 \\uXXXX）。"""
    escaped: list[str] = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            escaped.append("\\\\")
        elif ch == '"':
            escaped.append('\\"')
        elif ch == "\a":
            escaped.append("\\a")
        elif ch == "\b":
            escaped.append("\\b")
        elif ch == "\f":
            escaped.append("\\f")
        elif ch == "\n":
            escaped.append("\\n")
        elif ch == "\r":
            escaped.append("\\r")
        elif ch == "\t":
            escaped.append("\\t")
        elif ch == "\v":
            escaped.append("\\v")
        elif code < 0x20 or code == 0x7F:
            escaped.append(f"\\{code:03d}")
        else:
            escaped.append(ch)
    escaped.append('"')
    return "".join(escaped)


def build_lua_setup_code(engine_dir: Path, user_dir: Path) -> bytes:
    """构造注入到 LuaJIT 的初始化代码，安全传递含中文与空格的引擎及用户目录路径。"""
    script_path = lua_string_literal(normalize_lua_path(engine_dir))
    user_path = lua_string_literal(normalize_lua_path(user_dir))
    return (
        'package.path = "./lua/?.lua;./lua/?/init.lua;./?.lua;" .. package.path; '
        'package.cpath = "./?.dll;" .. package.cpath; '
        f"_G.POB_BRIDGE_SCRIPT_PATH = {script_path}; "
        f"_G.POB_BRIDGE_USER_PATH = {user_path};"
    ).encode("utf-8")


def load_lua_file_buffer(file_path: Path) -> tuple[bytes, bytes]:
    """用 Python Unicode 文件 API 读取 Lua 源码并保留 @文件名 chunk 诊断，避免 Windows luaL_loadfile 受本地代码页限制。"""
    source = file_path.read_bytes()
    if source.startswith(b"\xef\xbb\xbf"):
        source = source[3:]
    chunk_name = f"@{file_path.name}".encode("utf-8")
    return source, chunk_name


def invoke_lua_bridge(engine_dir: Path, fn_name: str, str_args: list[str]) -> dict:
    engine_dir = Path(engine_dir).resolve()
    lua_dll_path = engine_dir / "lua51.dll"
    user_dir = (BRIDGE_DIR / "user_data").resolve()
    user_dir.mkdir(parents=True, exist_ok=True)

    prev_cwd = os.getcwd()
    prev_path = os.environ.get("PATH")
    dll_dir_handle = None
    lua = None
    L = None

    try:
        if hasattr(os, "add_dll_directory"):
            dll_dir_handle = os.add_dll_directory(str(engine_dir))
        os.environ["PATH"] = str(engine_dir) + (os.pathsep + prev_path if prev_path else "")

        lua = ctypes.CDLL(str(lua_dll_path))
        lua.luaL_newstate.restype = ctypes.c_void_p
        lua.luaL_openlibs.argtypes = [ctypes.c_void_p]
        lua.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        lua.luaL_loadbuffer.restype = ctypes.c_int
        lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lua.luaL_loadstring.restype = ctypes.c_int
        lua.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lua.lua_pcall.restype = ctypes.c_int
        lua.lua_getfield.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
        lua.lua_pushlstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lua.lua_tolstring.restype = ctypes.c_char_p
        lua.lua_close.argtypes = [ctypes.c_void_p]

        LUA_GLOBALSINDEX = -10002

        os.chdir(str(engine_dir))
        L = lua.luaL_newstate()
        if not L:
            return {"ok": False, "error": "luaL_newstate failed"}

        lua.luaL_openlibs(L)
        setup_paths = build_lua_setup_code(engine_dir, user_dir)
        if lua.luaL_loadstring(L, setup_paths) != 0 or lua.lua_pcall(L, 0, 0, 0) != 0:
            err = lua.lua_tolstring(L, -1, None)
            return {"ok": False, "error": f"Lua setup failed: {err.decode('utf-8', 'replace') if err else ''}"}

        try:
            headless_source, headless_chunk_name = load_lua_file_buffer(HEADLESS_LUA)
        except OSError as exc:
            return {"ok": False, "error": f"headless_host.lua failed: {exc}"}

        if (
            lua.luaL_loadbuffer(L, headless_source, len(headless_source), headless_chunk_name) != 0
            or lua.lua_pcall(L, 0, 0, 0) != 0
        ):
            err = lua.lua_tolstring(L, -1, None)
            return {"ok": False, "error": f"headless_host.lua failed: {err.decode('utf-8', 'replace') if err else ''}"}

        lua.lua_getfield(L, LUA_GLOBALSINDEX, fn_name.encode("utf-8"))
        for a in str_args:
            b = a.encode("utf-8")
            lua.lua_pushlstring(L, b, len(b))
        if lua.lua_pcall(L, len(str_args), 1, 0) != 0:
            err = lua.lua_tolstring(L, -1, None)
            return {"ok": False, "error": f"{fn_name} runtime error: {err.decode('utf-8', 'replace') if err else ''}"}

        out_ptr = lua.lua_tolstring(L, -1, None)
        out_str = out_ptr.decode("utf-8", errors="replace") if out_ptr else "{}"
        return json.loads(out_str)
    finally:
        if L and lua is not None:
            lua.lua_close(L)
        os.chdir(prev_cwd)
        if prev_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = prev_path
        if dll_dir_handle is not None:
            dll_dir_handle.close()


SAMPLE_XML = {
    "poe2": """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build level="90" targetVersion="0_1" className="Sorceress" ascendClassName="Stormweaver" mainSocketGroup="1"/>
  <Tree activeSpec="1"><Spec title="Default" treeVersion="1_0" classId="4" ascendClassId="1"/></Tree>
  <Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" mainActiveSkill="1"><Gem nameSpec="Spark" level="20" quality="20" enabled="true"/></Skill></SkillSet></Skills>
  <Items activeItemSet="1"><ItemSet id="1"/></Items>
  <Config/>
</PathOfBuilding2>""",
    "poe1": """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding>
  <Build level="90" targetVersion="3_0" className="Witch" ascendClassName="Elementalist" mainSocketGroup="1"/>
  <Tree activeSpec="1"><Spec title="Default" treeVersion="3_30" classId="3" ascendClassId="2"/></Tree>
  <Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" mainActiveSkill="1"><Gem nameSpec="Arc" level="20" quality="20" enabled="true"/></Skill></SkillSet></Skills>
  <Items activeItemSet="1"><ItemSet id="1"/></Items>
  <Config/>
</PathOfBuilding>""",
}


def run_route_self_tests() -> dict:
    cases = [
        ("https://poe.ninja/poe2/pob/abc123", "poe2", "https://poe.ninja/poe2/pob/raw/abc123"),
        ("https://poe.ninja/poe1/pob/def456", "poe1", "https://poe.ninja/poe1/pob/raw/def456"),
        ("pob2://poeninja/abc123", "poe2", "https://poe.ninja/poe2/pob/raw/abc123"),
        ("https://pobb.in/xyz999", "poe1", "https://pobb.in/xyz999/raw"),
    ]
    for url, game, expected in cases:
        got, _ = resolve_build_site_url(url, game=game)
        if got != expected:
            raise AssertionError(f"Route mismatch for {url}: expected {expected}, got {got}")

    char_cases = [
        ("https://poe.ninja/poe2/profile/Keanie-6262/conquerorsofwraeclast/character/KaBaAkh_CoW", "poe2"),
        ("https://poe.ninja/builds/settlers/character/Acc/Name", "poe1"),
        ("https://poe.ninja/poe2/builds/dawn/character/Acc/Name", "poe2"),
    ]
    for bad_url, expect_game in char_cases:
        try:
            resolve_build_site_url(bad_url, game=expect_game)
        except CharacterPageError as exc:
            if exc.error_code != "CHARACTER_PAGE_REQUIRES_POB_CODE":
                raise AssertionError(f"Unexpected error_code: {exc.error_code}")
            if exc.game != expect_game:
                raise AssertionError(f"Unexpected game for {bad_url}: {exc.game}")
            if "Copy PoB code" not in exc.next_action or "--mode inspect" not in exc.next_action:
                raise AssertionError(f"Incomplete next_action: {exc.next_action}")
        else:
            raise AssertionError(f"Expected CharacterPageError for {bad_url}")

    return {"ok": True, "mode": "self-test-routes", "share_cases": len(cases), "character_guard_cases": len(char_cases)}


def _load_poe2_tree_asc_graph() -> tuple[dict, dict] | None:
    """加载 PoE2 1.0 天赋树升华拓扑（ascNodes + ascEdges），用于连通性校验。"""
    root = BRIDGE_DIR.parent / "passive-solver" / "resources" / "src" / "frontend" / "assets"
    candidates = list(root.glob("tree_*.json"))
    if len(candidates) != 1:
        raise FileNotFoundError(f"Expected one local passive tree under {root}")
    data = json.loads(candidates[0].read_text(encoding="utf8"))
    if not data.get("ascNodes") or not data.get("ascEdges"):
        raise ValueError("Missing ascendancy graph")
    raw_asc = data["ascNodes"]
    asc_nodes = {str(n["id"]): n for n in raw_asc} if isinstance(raw_asc, list) else {str(k): v for k, v in raw_asc.items()}
    asc_adj: dict[str, set[str]] = {}
    for edge in data["ascEdges"]:
        a, b = str(edge[0]), str(edge[1])
        asc_adj.setdefault(a, set()).add(b)
        asc_adj.setdefault(b, set()).add(a)
    return asc_nodes, asc_adj


def audit_build(calc_result: dict, details: dict, xml_text: str, game: str = "poe2") -> dict:
    """对 PoB 构筑做硬性合法性与自洽性审计（属性需求、精魂、升华连通性、模拟词条、辅助冲突、自伤门槛）。"""
    errors: list[dict] = []
    warnings: list[dict] = []

    attrs = calc_result.get("attributes") or {}
    for stat, req in (("Str", "ReqStr"), ("Dex", "ReqDex"), ("Int", "ReqInt")):
        val = float(attrs.get(stat, 0) or 0)
        req_val = float(attrs.get(req, 0) or 0)
        if req_val > 0 and val < req_val:
            errors.append({
                "code": "ATTR_REQ_DEFICIT",
                "message": f"{stat} 不足：{int(val)} < 需求 {int(req_val)}（差 {int(req_val - val)} 点，游戏内无法穿戴装备或开启宝石）",
            })

    defn = calc_result.get("defense") or {}
    spirit_unres = float(defn.get("SpiritUnreserved", 0) or 0)
    if spirit_unres < 0:
        errors.append({
            "code": "SPIRIT_OVERFLOW",
            "message": f"精魂透支：剩余精魂 {int(spirit_unres)} < 0（总精魂 {int(defn.get('Spirit', 0) or 0)}）",
        })

    # Ascendancy connectivity & 8-point cap check (PoE2)
    tree_info = details.get("tree") or {}
    alloc_nodes = {str(n) for n in (tree_info.get("nodes") or [])}
    if game == "poe2" and alloc_nodes:
        graph = _load_poe2_tree_asc_graph()
        if graph is not None:
            asc_nodes, asc_adj = graph
            alloc_asc = alloc_nodes & set(asc_nodes.keys())
            if alloc_asc:
                starts = [nid for nid in alloc_asc if asc_nodes[nid].get("kind") == "asc_start"]
                if not starts:
                    errors.append({
                        "code": "ASCENDANCY_NO_START",
                        "message": f"已分配 {len(alloc_asc)} 个升华节点但缺少升华起点（asc_start）",
                    })
                else:
                    vis = set(starts)
                    queue = list(starts)
                    while queue:
                        u = queue.pop(0)
                        for v in asc_adj.get(u, ()):
                            if v in alloc_asc and v not in vis:
                                vis.add(v)
                                queue.append(v)
                    disconnected = sorted(alloc_asc - vis, key=int)
                    if disconnected:
                        names = [f"{nid}({asc_nodes[nid].get('name', {}).get('tw', nid)})" for nid in disconnected]
                        errors.append({
                            "code": "ASCENDANCY_DISCONNECTED",
                            "message": f"升华树存在断连节点（PoB2 不会自动报错）：{', '.join(names)}",
                        })
                    non_start_pts = len(alloc_asc) - len(starts)
                    if non_start_pts > 8:
                        errors.append({
                            "code": "ASCENDANCY_OVER_BUDGET",
                            "message": f"升华点数超限：{non_start_pts} > 8",
                        })

    # Custom / simulated mods disclosure
    cfg = details.get("config") or {}
    custom_mods = (cfg.get("customMods") or "").strip()
    if custom_mods:
        warnings.append({
            "code": "SIMULATED_CUSTOM_MODS",
            "message": f"存在自定义模拟词条（需在攻略中注明为模拟项或落实到真实装备/珠宝）：{custom_mods}",
        })
    m_block = re.search(r"<CustomModifierBlock[^>]*enabled=\"true\"[^>]*>(.*?)</CustomModifierBlock>", xml_text, re.S)
    if m_block and m_block.group(1).strip():
        warnings.append({
            "code": "SIMULATED_CUSTOM_BLOCK",
            "message": f"存在启用的 CustomModifierBlock：{m_block.group(1).strip()[:120]}",
        })

    # Support conflict check: Elemental Focus vs Cold Exposure / Herald of Ice
    skills = details.get("skills") or []
    has_ef_on_main = False
    has_cold_exposure = False
    has_hoi = False
    siren_level = 0
    for sk in skills:
        if not sk.get("enabled", True):
            continue
        gem_names = [g.get("name", "") for g in (sk.get("gems") or []) if g.get("enabled", True)]
        if "Elemental Focus" in gem_names and ("Shadow Illusion" in gem_names or sk.get("slot") == "Body Armour"):
            has_ef_on_main = True
        if "Cold Exposure" in gem_names:
            has_cold_exposure = True
        if "Herald of Ice" in gem_names:
            has_hoi = True
        if "Siren's Scales" in gem_names:
            for g in sk.get("gems") or []:
                if g.get("name") == "Siren's Scales":
                    siren_level = int(g.get("level") or 0)
            if "Cold Mastery" in gem_names:
                siren_level += 1
            if "Physical Mastery" in gem_names:
                siren_level += 1

    if has_ef_on_main and (has_cold_exposure or has_hoi):
        warnings.append({
            "code": "SUPPORT_CONFLICT_ELEMENTAL_FOCUS",
            "message": "主技能连了 Elemental Focus（无法造成元素异常/冰冻），与 Cold Exposure（1.0 需冰冻触发）或 Herald of Ice 存在触发冲突，需确认是否有其他稳定冰冻源",
        })

    # Queen's Procession (Devotion to the King = 38813) 1.0.1 self-hit Armour x Siren's Scales check
    if game == "poe2" and "38813" in alloc_nodes:
        armour = float(defn.get("Armour", 0) or 0)
        # 1.0.1 Lv20 Queen's Procession max self-hit 118 -> zeroing Armour by Siren's Scales level (w/ 20Q)
        zero_armour_req = {14: 1605, 15: 1420, 16: 1263, 17: 1120, 18: 996, 19: 868, 20: 782, 21: 677, 22: 583}
        req_arm = zero_armour_req.get(min(max(siren_level, 14), 22), 1605) if siren_level > 0 else 1605
        if siren_level == 0 or armour < req_arm:
            warnings.append({
                "code": "QUEENS_PROCESSION_SELF_HIT_RISK",
                "message": f"女王進軍(1.0.1 自伤 79–118) 未达零自伤门槛：当前护甲 {int(armour)}、海妖之鱗有效等级 {siren_level}（满骰归零需护甲 >= {req_arm}）",
            })

    return {
        "passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="路线 A 极简自研 PoB LuaJIT 无头计算桥（PoE2 / PoE1）")
    parser.add_argument("--game", default="poe2", choices=("poe2", "poe1"))
    parser.add_argument("--mode", default="calc", choices=("calc", "inspect", "audit", "whatif", "anoint-rank"))
    parser.add_argument("--engine-dir", help="可选：自定义官方 PoB 引擎目录")
    parser.add_argument("--add-mod", action="append", default=[], help="whatif 模式：注入一条或多条自定义词缀")
    parser.add_argument("--sort-by", default="dps", choices=("dps", "ehp"), help="anoint-rank 排序维度")
    parser.add_argument("--top", type=int, default=12, help="anoint-rank 返回前 N 个显著天赋")
    parser.add_argument("--save-xml", help="可选：将解码后的 PoB XML 保存到指定路径（供 passive_solver 等工具复用）")
    parser.add_argument("--no-calc", action="store_true", help="inspect 模式可选：跳过 LuaJIT 面板计算，仅快速输出 XML 装备/技能/天赋结构")
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--xml", help="本地 PoB XML 文件路径")
    grp.add_argument("--code", help="PoB 导出码（Base64+zlib），或 @文件路径 / -（从标准输入读取）")
    grp.add_argument("--code-file", help="存放 PoB 导出码的本地文本文件路径（避免命令行长度限制）")
    grp.add_argument(
        "--url",
        "--pobb",
        dest="url",
        help="PoB 分享链接（支持 poe.ninja/.../pob/<id>、pobb.in、maxroll、poe2db、poedb、pob.codes、pastebin、rentry 及 pob:// / pob2://）",
    )
    grp.add_argument("--self-test", action="store_true", help="使用内置 90 级样本做自检")
    grp.add_argument("--self-test-routes", action="store_true", help="离线回归测试 poe.ninja / pobb.in 路由与角色页拦截")
    args = parser.parse_args()

    if args.self_test_routes:
        res = run_route_self_tests()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    fetch_meta: dict | None = None
    try:
        engine_dir = None if (args.mode == "inspect" and args.no_calc) else resolve_engine_dir(args.game, args.engine_dir)
        if args.self_test:
            xml_text = SAMPLE_XML[args.game]
        elif args.xml:
            xml_text = Path(args.xml).read_text(encoding="utf-8")
        elif args.code_file:
            xml_text = decode_pob_code(Path(args.code_file).read_text(encoding="utf-8"))
        elif args.code:
            if args.code == "-":
                raw_code = sys.stdin.read()
            elif args.code.startswith("@"):
                raw_code = Path(args.code[1:]).read_text(encoding="utf-8")
            else:
                raw_code = args.code
            xml_text = decode_pob_code(raw_code)
        else:
            xml_text, fetch_meta = fetch_build_xml(args.url, game=args.game)
        if args.save_xml:
            save_path = Path(args.save_xml)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_text(xml_text, encoding="utf-8")
    except CharacterPageError as exc:
        err_payload = {
            "ok": False,
            "error_code": exc.error_code,
            "error": str(exc),
            "next_action": exc.next_action,
            "source_url": exc.url,
            "detected_game": exc.game,
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        sys.exit(1)
    except Exception as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if args.url:
            err_payload["source_url"] = args.url
        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        sys.exit(1)

    if args.mode == "calc":
        result = invoke_lua_bridge(engine_dir, "POB_BRIDGE_RUN_XML", [xml_text])
    elif args.mode in ("inspect", "audit"):
        details = parse_pob_xml_details(xml_text)
        if args.mode == "inspect" and args.no_calc:
            result = {"ok": True, "mode": "inspect", "calc_skipped": True}
        else:
            result = invoke_lua_bridge(engine_dir, "POB_BRIDGE_RUN_XML", [xml_text])
            if isinstance(result, dict):
                result["mode"] = args.mode
        if isinstance(result, dict):
            result.update(details)
            if not (args.mode == "inspect" and args.no_calc) and result.get("ok"):
                audit_res = audit_build(result, details, xml_text, game=args.game)
                result["audit"] = audit_res
                if args.mode == "audit" and not audit_res["passed"]:
                    result["ok"] = False
    elif args.mode == "whatif":
        extra_mods = "\n".join(args.add_mod)
        result = invoke_lua_bridge(engine_dir, "POB_BRIDGE_WHATIF", [xml_text, extra_mods])
    else:
        result = invoke_lua_bridge(engine_dir, "POB_BRIDGE_ANOINT_RANK", [xml_text, args.sort_by, str(args.top)])

    if fetch_meta and isinstance(result, dict):
        result["source"] = fetch_meta
    if args.save_xml and isinstance(result, dict):
        result["saved_xml"] = str(Path(args.save_xml).resolve())

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
