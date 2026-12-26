#!/usr/bin/env python3
"""
Local companion HTTP server for 资料总览.html.
- Binds strictly to 127.0.0.1:8765 (loopback only).
- Serves static workspace files and exposes /api/health & /api/trash/empty.
- Moves trashed assets safely to the Windows Recycle Bin (strictly allowlisted
  to music-library/, templates/, Project output/, workflows/, poe-knowledge/media/) and rebuilds portal data.
"""
from __future__ import annotations

import argparse
import functools
import hmac
import json
import os
import secrets
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
BUILD_PORTAL_PY = Path(__file__).resolve().parent / "build_portal.py"
KB_DIR = Path(__file__).resolve().parent / "kb"
if str(KB_DIR) not in sys.path:
    sys.path.insert(0, str(KB_DIR))
try:
    import query_engine as kb_engine
except Exception:
    kb_engine = None

MEDIA_ROOT = (WORKSPACE_ROOT / "poe-knowledge" / "media").resolve()
ALLOWED_ROOTS = [
    (WORKSPACE_ROOT / "music-library").resolve(),
    (WORKSPACE_ROOT / "templates").resolve(),
    (WORKSPACE_ROOT / "Project output").resolve(),
    (WORKSPACE_ROOT / "workflows").resolve(),
    MEDIA_ROOT,
]


def is_safe_asset_target(rel_path: str) -> tuple[bool, Path | None, str]:
    clean = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean or ".." in Path(clean).parts:
        return False, None, "非法路径"
    candidate = (WORKSPACE_ROOT / clean).resolve()
    for root in ALLOWED_ROOTS:
        if candidate == root:
            return False, None, "禁止删除资产根目录"
        try:
            rel_inside = candidate.relative_to(root)
            if root == MEDIA_ROOT:
                if len(rel_inside.parts) < 2 or candidate.name.lower() in ("index.json", "readme.md"):
                    return False, None, "仅允许清理官方素材目录内的单个图片文件"
            return True, candidate, ""
        except ValueError:
            continue
    return False, None, "路径不在允许清理的创作与资产目录内"


def prune_deleted_media_indexes(deleted_paths: list[str]) -> None:
    deleted_rel = {
        str(Path(d).resolve().relative_to(WORKSPACE_ROOT)).replace("\\", "/")
        for d in deleted_paths
    }
    if any(p.startswith("music-library/") for p in deleted_rel):
        manage_py = WORKSPACE_ROOT / "music-library" / "manage.py"
        if manage_py.is_file():
            subprocess.run(
                [sys.executable, "-E", "-s", "-B", "-X", "utf8", str(manage_py), "sync", "--prune-missing"],
                cwd=str(WORKSPACE_ROOT),
                capture_output=True,
                timeout=60,
            )
    if not any(p.startswith("poe-knowledge/media/") for p in deleted_rel):
        return
    for idx_path in sorted(MEDIA_ROOT.glob("*/index.json")):
        try:
            data = json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        assets = data.get("assets")
        if not isinstance(assets, list):
            continue
        kept = [a for a in assets if str(a.get("path", "")).replace("\\", "/") not in deleted_rel]
        if len(kept) != len(assets):
            data["assets"] = kept
            data["total_assets"] = len(kept)
            tmp = idx_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, idx_path)


def send_to_recycle_bin(targets: list[Path]) -> tuple[list[str], list[str]]:
    if not targets:
        return [], []
    ps_targets = ", ".join(
        "'" + str(p).replace("'", "''") + "'" for p in targets
    )
    ps_script = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName Microsoft.VisualBasic
$deleted = New-Object System.Collections.Generic.List[string]
$skipped = New-Object System.Collections.Generic.List[string]
foreach ($full in @({ps_targets})) {{
  if (Test-Path -LiteralPath $full -PathType Container) {{
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($full, 'OnlyErrorDialogs', 'SendToRecycleBin')
    $deleted.Add($full)
  }} elseif (Test-Path -LiteralPath $full -PathType Leaf) {{
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($full, 'OnlyErrorDialogs', 'SendToRecycleBin')
    $deleted.Add($full)
  }} else {{
    $skipped.Add($full)
  }}
}}
@{{ deleted = $deleted; skipped = $skipped }} | ConvertTo-Json -Compress
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "PowerShell 回收站调用失败")
    out = proc.stdout.strip()
    if not out:
        return [], []
    data = json.loads(out)
    deleted = data.get("deleted") or []
    skipped = data.get("skipped") or []
    if isinstance(deleted, str):
        deleted = [deleted]
    if isinstance(skipped, str):
        skipped = [skipped]
    return deleted, skipped


def rebuild_portal() -> None:
    proc = subprocess.run(
        [sys.executable, "-E", "-s", "-B", "-X", "utf8", str(BUILD_PORTAL_PY)],
        cwd=str(WORKSPACE_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "build_portal.py 执行失败")


MAX_JSON_BODY_BYTES = 1024 * 1024


class PortalHTTPServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], handler_cls, session_token: str | None = None):
        if server_address[0] not in ('127.0.0.1','localhost'):
            raise ValueError('Use a loopback address')
        self.bind_host = server_address[0]
        self.bind_port = server_address[1]
        self.session_token = session_token or secrets.token_urlsafe(32)
        super().__init__(server_address, handler_cls)
        actual_port = self.server_address[1]
        hosts = {
            f"127.0.0.1:{actual_port}",
            f"localhost:{actual_port}",
            f"{self.bind_host}:{actual_port}",
        }
        self.allowed_hosts = {h.lower() for h in hosts}
        self.allowed_origins = {f"http://{h}" for h in self.allowed_hosts}


class PortalHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        super().end_headers()

    def _validate_request_origin(self, *, is_post: bool = False) -> tuple[bool, str]:
        server = self.server
        allowed_hosts = getattr(server, "allowed_hosts", set())
        allowed_origins = getattr(server, "allowed_origins", set())

        host = (self.headers.get("Host") or "").strip().lower()
        if allowed_hosts and host and host not in allowed_hosts:
            return False, "拒绝非法 Host 请求头"

        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
            return False, f"拒绝跨站请求 (Sec-Fetch-Site: {sec_fetch_site})"

        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            if allowed_origins and origin not in allowed_origins:
                return False, "拒绝跨源请求 (Origin 不在本地同源白名单)"
        elif is_post:
            referer = (self.headers.get("Referer") or "").strip().lower()
            if referer and allowed_origins and not any(
                referer == o or referer.startswith(o + "/") for o in allowed_origins
            ):
                return False, "拒绝跨源 POST 请求 (Referer 不在本地同源白名单)"

        return True, ""

    def do_OPTIONS(self) -> None:
        ok, reason = self._validate_request_origin(is_post=True)
        if not ok:
            self._send_json(403, {"ok": False, "error": reason})
            return
        self.send_response(204)
        self.end_headers()

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_head(self):
        target = Path(self.translate_path(self.path)).resolve()
        rel = target.relative_to(WORKSPACE_ROOT) if target.is_relative_to(WORKSPACE_ROOT) else None
        if not rel or not rel.parts or any(part.startswith('.') for part in rel.parts) or rel.parts[0].lower() in ('local','deploy','tools') or target.is_dir():
            self.send_error(403, 'Unavailable')
            return None
        return super().send_head()

    def do_GET(self) -> None:
        ok, reason = self._validate_request_origin(is_post=False)
        if not ok:
            self._send_json(403, {"ok": False, "error": reason})
            return
        parsed_url = urllib.parse.urlsplit(self.path)
        req_path = parsed_url.path
        qs = urllib.parse.parse_qs(parsed_url.query)
        if req_path == "/api/health":
            self._send_json(200, {
                "ok": True,
                "service": "poe-portal-server",
                "workspace": str(WORKSPACE_ROOT),
                "token": getattr(self.server, "session_token", ""),
            })
            return
        if req_path.startswith("/api/kb/"):
            if kb_engine is None:
                self._send_json(503, {"ok": False, "error": "三语知识库引擎未加载"})
                return
            try:
                if req_path == "/api/kb/status":
                    self._send_json(200, {"ok": True, **kb_engine.get_kb_status()})
                    return
                if req_path == "/api/kb/search":
                    q = (qs.get("q") or [""])[0]
                    lang = (qs.get("lang") or ["tw"])[0]
                    inc_sup = (qs.get("supports") or ["0"])[0] in ("1", "true", "yes")
                    strict_mode = (qs.get("strict") or ["1"])[0] not in ("0", "false", "no")
                    lim = int((qs.get("limit") or ["24"])[0])
                    self._send_json(200, kb_engine.search_synergy(q, lang=lang, include_supports=inc_sup, strict=strict_mode, limit_per_group=lim))
                    return
                if req_path == "/api/kb/list":
                    etype = (qs.get("type") or ["unique"])[0]
                    q = (qs.get("q") or [""])[0]
                    lang = (qs.get("lang") or ["tw"])[0]
                    tags_raw = (qs.get("tags") or [""])[0]
                    tags_list = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []
                    only_cult = (qs.get("cultivated") or ["0"])[0] in ("1", "true", "yes")
                    lim = int((qs.get("limit") or ["80"])[0])
                    off = int((qs.get("offset") or ["0"])[0])
                    self._send_json(200, kb_engine.list_atlas_entities(etype, q=q, lang=lang, tags_filter=tags_list, only_cultivated=only_cult, limit=lim, offset=off))
                    return
                if req_path == "/api/kb/detail":
                    etype = (qs.get("type") or [""])[0]
                    slug = (qs.get("slug") or [""])[0]
                    lang = (qs.get("lang") or ["tw"])[0]
                    refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                    self._send_json(200, kb_engine.get_entity_detail(etype, slug, lang=lang, force_refresh=refresh))
                    return
                self._send_json(404, {"ok": False, "error": "Unknown KB endpoint"})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
        if req_path == "/workbench":
            self.send_response(302)
            self.send_header("Location", "/poe-knowledge/workbench.html")
            self.end_headers()
            return
        if req_path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/%E8%B5%84%E6%96%99%E6%80%BB%E8%A7%88.html")
            self.end_headers()
            return
        super().do_GET()

    def do_POST(self) -> None:
        ok, reason = self._validate_request_origin(is_post=True)
        if not ok:
            self._send_json(403, {"ok": False, "error": reason})
            return
        req_path = urllib.parse.urlsplit(self.path).path
        if req_path == "/api/kb/ai_build":
            if kb_engine is None:
                self._send_json(503, {"ok": False, "error": "三语知识库引擎未加载"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_JSON_BODY_BYTES:
                    self._send_json(400, {"ok": False, "error": "无效的请求体大小"})
                    return
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                res = kb_engine.ai_build_synthesis(
                    query=str(payload.get("query") or ""),
                    api_base=str(payload.get("api_base") or ""),
                    api_key=str(payload.get("api_key") or ""),
                    model=str(payload.get("model") or ""),
                    lang=str(payload.get("lang") or "tw"),
                    include_supports=bool(payload.get("supports")),
                )
                self._send_json(200 if res.get("ok") else 400, res)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        if req_path != "/api/trash/empty":
            self._send_json(404, {"ok": False, "error": "Not found"})
            return
        expected_token = getattr(self.server, "session_token", "")
        provided_token = (self.headers.get("X-Portal-Token") or "").strip()
        if not expected_token or not provided_token or not hmac.compare_digest(provided_token, expected_token):
            self._send_json(403, {"ok": False, "error": "缺少或无效的会话令牌 (X-Portal-Token)"})
            return
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "无效的 Content-Length"})
                return
            if length < 0 or length > MAX_JSON_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "请求体超过大小限制"})
                return
            raw = self.rfile.read(length).decode("utf-8")
            payload = json.loads(raw) if raw else {}
            paths = payload.get("paths") or []
            if not isinstance(paths, list) or not paths:
                self._send_json(400, {"ok": False, "error": "paths 不能为空"})
                return

            valid_targets: list[Path] = []
            rejected: list[dict] = []
            for p in paths:
                ok, full, reason = is_safe_asset_target(str(p))
                if ok and full is not None:
                    valid_targets.append(full)
                else:
                    rejected.append({"path": str(p), "reason": reason})

            if not valid_targets:
                self._send_json(400, {"ok": False, "error": "没有符合安全白名单的可清理路径", "rejected": rejected})
                return

            deleted, skipped = send_to_recycle_bin(valid_targets)
            if deleted:
                prune_deleted_media_indexes(deleted)
                rebuild_portal()

            self._send_json(200, {
                "ok": True,
                "deleted_count": len(deleted),
                "deleted": [str(Path(d).relative_to(WORKSPACE_ROOT)).replace("\\", "/") for d in deleted],
                "skipped": skipped,
                "rejected": rejected,
            })
        except json.JSONDecodeError:
            self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})


def main() -> None:
    parser = argparse.ArgumentParser(description="PoE 资料库本地工作台服务（支持垃圾桶一键清理）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后自动在浏览器打开资料总览")
    parser.add_argument("--workbench", action="store_true", help="配合 --open 直接打开 PoE2 三语联动构筑工作台")
    args = parser.parse_args()

    handler = functools.partial(PortalHandler, directory=str(WORKSPACE_ROOT))
    server = PortalHTTPServer((args.host, args.port), handler)
    url = (
        f"http://{args.host}:{args.port}/poe-knowledge/workbench.html"
        if args.workbench
        else f"http://{args.host}:{args.port}/%E8%B5%84%E6%96%99%E6%80%BB%E8%A7%88.html"
    )
    print(f"PoE 资料库工作台服务已启动：{url}")
    print("安全模式：仅允许本地同源访问，清理接口已启用每会话随机令牌校验。")
    print("按 Ctrl+C 停止服务。")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。")


if __name__ == "__main__":
    main()
