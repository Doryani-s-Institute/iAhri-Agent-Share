"""Standalone mock-based unit tests for deploy/setup.py (no network access)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

DEPLOY_DIR = Path(__file__).resolve().parent
if str(DEPLOY_DIR) not in sys.path:
    sys.path.insert(0, str(DEPLOY_DIR))

import fetch  # noqa: E402
import setup  # noqa: E402


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _put_cache(cache_dir: Path, data: bytes) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _sha256(data)
    (cache_dir / digest).write_bytes(data)
    return digest


class SetupTestBase(unittest.TestCase):
    """Isolated temporary workspace with hard block against real network calls."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="setup-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.here = self.root / "deploy"
        self.here.mkdir()
        self.local = self.root / ".local"
        self.tools = self.root / "tools"
        self.kit = self.tools / "poe-kit"
        self.node_dir = self.tools / "runtime/node"
        self.passive_dir = self.kit / "passive-solver"
        self.kb_dir = self.root / "poe-knowledge"
        self.py_exe = self.kit / "servers/Scripts/python.exe"
        self.app_exe = self.kit / "craft-planner-agent/craft-planner-agent.exe"
        self.skill_md = self.root / ".agents/skills/craft-planner-agent/SKILL.md"
        self.cache = self.base / "cache"

        # Build deterministic test payloads and populate content-addressed cache.
        self.tree_bytes = b'{"nodes": {"1": {}}, "sockets": 60}\n'
        self.tree_digest = _sha256(self.tree_bytes)
        self.app_bytes = b"fake-craft-planner-agent-binary"
        self.skill_bytes = b"# craft-planner-agent skill\n"
        self.agent_map = {
            self.app_exe: _sha256(self.app_bytes),
            self.skill_md: _sha256(self.skill_bytes),
        }

        agent_zip = _zip_bytes(
            {
                self.app_exe.name: self.app_bytes,
                self.skill_md.name: self.skill_bytes,
            }
        )
        source_zip = _zip_bytes(
            {
                "solver-commit/src/frontend/assets/tree_1_0.json": self.tree_bytes,
                "solver-commit/src/cmd/passive-solver-cli/main.go": b"package main\nfunc main() {}\n",
            }
        )
        node_zip = _zip_bytes(
            {
                "node-v26/node.exe": b"node-bin",
                "node-v26/node_modules/npm/bin/npm-cli.js": b"// npm",
            }
        )
        go_zip = _zip_bytes({"go/bin/go.exe": b"go-bin"})
        poe1_zip = _zip_bytes({"Path of Building.exe": b"pob1"})
        poe2_zip = _zip_bytes({"Path of Building.exe": b"pob2"})
        ffmpeg_zip = _zip_bytes({"ffmpeg-9.1/bin/ffmpeg.exe": b"ffmpeg"})
        gh_zip = _zip_bytes({"bin/gh.exe": b"gh"})
        passive_html = b"<!doctype html><title>passive</title>"
        passive_desktop = b"passive-desktop-exe"
        agent_desktop = b"agent-desktop-exe"

        self.pins = {
            "agent": [
                "https://github.com/example/agent/releases/download/v1/agent.zip",
                _put_cache(self.cache, agent_zip),
            ],
            "agent-desktop": [
                "https://github.com/example/agent/releases/download/v1/example-desktop.exe",
                _put_cache(self.cache, agent_desktop),
            ],
            "passive": [
                "https://github.com/example/passive/releases/download/v1/poe2-passive-solver_v23.html",
                _put_cache(self.cache, passive_html),
            ],
            "passive-desktop": [
                "https://github.com/example/passive/releases/download/v1/poe2-passive-solver_v23.exe",
                _put_cache(self.cache, passive_desktop),
            ],
            "poe1": [
                "https://github.com/example/poe1/releases/download/v1/pob1.zip",
                _put_cache(self.cache, poe1_zip),
            ],
            "poe2": [
                "https://github.com/example/poe2/releases/download/v1/pob2.zip",
                _put_cache(self.cache, poe2_zip),
            ],
            "go": [
                "https://dl.google.com/go/go1.27.5.windows-amd64.zip",
                _put_cache(self.cache, go_zip),
            ],
            "node": [
                "https://nodejs.org/dist/v26.13.1/node-v26.13.1-win-x64.zip",
                _put_cache(self.cache, node_zip),
            ],
            "ffmpeg": [
                "https://github.com/example/ffmpeg/releases/download/v1/ffmpeg.zip",
                _put_cache(self.cache, ffmpeg_zip),
            ],
            "gh": [
                "https://github.com/cli/cli/releases/download/v1/gh.zip",
                _put_cache(self.cache, gh_zip),
            ],
            "source": [
                "https://codeload.github.com/example/solver/zip/abcdef",
                _put_cache(self.cache, source_zip),
            ],
        }

        # Create package-lock.json files with UTF-8 content for both Node targets.
        for rel in ("card-renderer", "video-tools"):
            target = self.tools / rel
            target.mkdir(parents=True, exist_ok=True)
            lock = {
                "name": f"{rel}-中文",
                "packages": {
                    "node_modules/playwright-core": {"version": "1.50.0"},
                },
            }
            (target / "package-lock.json").write_text(
                json.dumps(lock, ensure_ascii=False), encoding="utf8"
            )

        # Patch all module-level paths and pins on setup.
        patches = {
            "HERE": self.here,
            "ROOT": self.root,
            "LOCAL": self.local,
            "TOOLS": self.tools,
            "KIT": self.kit,
            "NODE": self.node_dir,
            "PASSIVE": self.passive_dir,
            "KB": self.kb_dir,
            "PY": self.py_exe,
            "APP": self.app_exe,
            "SKILL": self.skill_md,
            "AGENT": self.agent_map,
            "PINS": self.pins,
            "TREE": self.tree_digest,
        }
        for name, value in patches.items():
            p = mock.patch.object(setup, name, value)
            p.start()
            self.addCleanup(p.stop)

        # Guarantee zero network traffic during all tests.
        net_guard = mock.patch.object(
            fetch,
            "_open_no_redirect",
            side_effect=AssertionError("Network access is forbidden in unit tests"),
        )
        net_guard.start()
        self.addCleanup(net_guard.stop)

        self.set_opts(cache=self.cache, Offline=True)

    def set_opts(self, **overrides: object) -> types.SimpleNamespace:
        defaults = {
            "Offline": False,
            "Video": False,
            "EquipmentDesktop": False,
            "PassiveDesktop": False,
            "GitHubCLI": False,
            "MyGo": False,
            "Knowledge": False,
            "Icons": False,
            "PassiveOnly": False,
            "Wheelhouse": None,
            "VideoWheelhouse": None,
            "Foundry": None,
            "cache": self.cache,
        }
        defaults.update(overrides)
        ns = types.SimpleNamespace(**defaults)
        setup.opts = ns
        return ns


class TestFilePrimitives(SetupTestBase):
    def test_copy_verifies_idempotent_and_cleans_temp_on_failure(self) -> None:
        src = self.base / "src.bin"
        src.write_bytes(b"hello-world")
        digest = _sha256(b"hello-world")
        dest = self.root / "out" / "dst.bin"

        setup.copy(src, dest, digest)
        self.assertEqual(dest.read_bytes(), b"hello-world")

        # Repeated copy with identical digest succeeds.
        setup.copy(src, dest, digest)

        # Tampered destination is rejected.
        dest.write_bytes(b"corrupted")
        with self.assertRaises(ValueError):
            setup.copy(src, dest, digest)

        # Failure during rename cleans up temporary file in dest.parent.
        dest2 = self.root / "out2" / "dst.bin"
        with mock.patch.object(Path, "rename", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                setup.copy(src, dest2, digest)
        self.assertEqual(list(dest2.parent.iterdir()), [])

    def test_copy_rejects_symlink_destination(self) -> None:
        src = self.base / "src.bin"
        src.write_bytes(b"data")
        digest = _sha256(b"data")
        dest = self.root / "symlink-target.bin"

        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(path: Path) -> bool:
            if path == dest:
                return True
            return orig_is_symlink(path)

        with mock.patch.object(Path, "is_symlink", fake_is_symlink):
            with self.assertRaisesRegex(ValueError, "symlink"):
                setup.copy(src, dest, digest)

    def test_unpack_inner_stages_in_dest_parent_and_validates_markers(self) -> None:
        dest = self.tools / "runtime/node"
        seen_dirs: list[Path] = []
        orig_tempdir = tempfile.TemporaryDirectory

        def spy_tempdir(*args, **kwargs):
            if "dir" in kwargs and kwargs["dir"] is not None:
                seen_dirs.append(Path(kwargs["dir"]))
            return orig_tempdir(*args, **kwargs)

        with mock.patch.object(setup.tempfile, "TemporaryDirectory", side_effect=spy_tempdir):
            with contextlib.redirect_stdout(io.StringIO()):
                setup.unpack("node", dest, inner=True)

        self.assertEqual(seen_dirs, [dest.parent])
        self.assertTrue((dest / "node.exe").is_file())
        marker = self.local / "installed-node"
        self.assertEqual(marker.read_text(encoding="utf8"), self.pins["node"][1])

        # Idempotent re-run when dest and matching marker exist.
        setup.unpack("node", dest, inner=True)

        # Outdated marker fails closed.
        marker.write_text("0" * 64, encoding="utf8")
        with self.assertRaisesRegex(RuntimeError, "Unknown or outdated"):
            setup.unpack("node", dest, inner=True)

        # Symlink destination fails closed.
        symlink_dest = self.tools / "runtime/node-link"
        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(path: Path) -> bool:
            if path == symlink_dest:
                return True
            return orig_is_symlink(path)

        with mock.patch.object(Path, "is_symlink", fake_is_symlink):
            with self.assertRaisesRegex(RuntimeError, "Unknown or outdated"):
                setup.unpack("node", symlink_dest, inner=True)


class TestNodeAndGoIsolation(SetupTestBase):
    def test_node_resolves_relative_cache_and_isolates_npm_and_node_env(self) -> None:
        rel_work = self.base / "caller"
        rel_work.mkdir()
        rel_cache = rel_work / "rel-cache"
        rel_cache.mkdir()
        # Copy pinned node zip into rel_cache so offline fetch hits it.
        node_digest = self.pins["node"][1]
        (rel_cache / node_digest).write_bytes((self.cache / node_digest).read_bytes())

        self.set_opts(cache=Path("rel-cache"), Offline=True)
        calls: list[tuple[tuple[object, ...], Path, dict[str, str], bool]] = []

        def fake_run(cmd, cwd=None, check=False, env=None, **kw):
            cmd_strs = [str(c) for c in cmd]
            userconfig_empty = False
            if len(cmd_strs) > 1 and cmd_strs[1].endswith("npm-cli.js"):
                uc_idx = cmd_strs.index("--userconfig")
                uc_path = Path(cmd_strs[uc_idx + 1])
                userconfig_empty = uc_path.is_file() and uc_path.read_text(encoding="utf8") == ""
                mod = Path(cwd) / "node_modules/playwright-core/package.json"
                mod.parent.mkdir(parents=True, exist_ok=True)
                mod.write_text(
                    json.dumps({"name": "playwright-core", "version": "1.50.0", "desc": "中文"}),
                    encoding="utf8",
                )
            calls.append((tuple(cmd), Path(cwd), dict(env or {}), userconfig_empty))
            return mock.Mock(returncode=0)

        polluted = {
            "NPM_CONFIG_REGISTRY": "https://evil.example/npm",
            "npm_config_offline": "false",
            "NPM_CONFIG_IGNORE_SCRIPTS": "false",
            "NODE_OPTIONS": "--require /evil.js",
            "NODE_PATH": r"C:\external\node_modules",
            "NPM_TOKEN": "secret-token",
            "NODE_AUTH_TOKEN": "secret-auth",
        }
        orig_cwd = os.getcwd()
        try:
            os.chdir(rel_work)
            with mock.patch.dict(os.environ, polluted, clear=False):
                with mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
                    with contextlib.redirect_stdout(io.StringIO()):
                        setup.node()
        finally:
            os.chdir(orig_cwd)

        # Two targets -> each runs npm ci + node -e.
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[-1][0][-1], "--probe")
        npm_calls = [c for c in calls if len(c[0]) > 1 and str(c[0][1]).endswith("npm-cli.js")]
        node_calls = [c for c in calls if len(c[0]) > 1 and str(c[0][1]) == "-e"]
        self.assertEqual(len(npm_calls), 2)
        self.assertEqual(len(node_calls), 2)

        expected_npm_cache = rel_cache.resolve() / "npm"
        for cmd, cwd, env, uc_empty in npm_calls:
            cmd_strs = [str(x) for x in cmd]
            self.assertIn("--offline", cmd_strs)
            self.assertIn("--ignore-scripts", cmd_strs)
            cache_arg = Path(cmd_strs[cmd_strs.index("--cache") + 1])
            self.assertEqual(cache_arg, expected_npm_cache)
            self.assertTrue(cache_arg.is_absolute())
            self.assertTrue(uc_empty)

            uc_arg = cmd_strs[cmd_strs.index("--userconfig") + 1]
            self.assertEqual(env.get("NPM_CONFIG_USERCONFIG"), uc_arg)
            self.assertEqual(env.get("NPM_CONFIG_GLOBALCONFIG"), str(Path(uc_arg).with_name("global-npmrc")))
            self.assertEqual(env.get("NPM_CONFIG_UPDATE_NOTIFIER"), "false")
            self.assertEqual(env.get("NPM_CONFIG_LOGS_DIR"), str(self.local / "npm-logs"))

            lower_keys = {k.lower() for k in env}
            for leaked in (
                "npm_config_registry",
                "npm_config_offline",
                "npm_config_ignore_scripts",
                "node_options",
                "node_path",
                "npm_token",
                "node_auth_token",
            ):
                self.assertNotIn(leaked, lower_keys)

        for _, _, env, _ in node_calls:
            lower_keys = {k.lower() for k in env}
            self.assertNotIn("node_options", lower_keys)
            self.assertNotIn("node_path", lower_keys)

    def test_browser_fallback(self):
        with mock.patch.object(setup, "unpack") as unpack, mock.patch.object(setup.subprocess, "run") as run:
            run.return_value = setup.subprocess.CompletedProcess([], 0)
            setup.ensure_browser({})
            unpack.assert_not_called()
            run.return_value = setup.subprocess.CompletedProcess([], 1)
            with self.assertRaises(setup.subprocess.CalledProcessError):
                setup.ensure_browser({})
            unpack.assert_not_called()
            run.reset_mock()
            run.side_effect = [setup.subprocess.CompletedProcess([], n) for n in (2, 0)]
            setup.ensure_browser({})
            unpack.assert_called_once_with("browser", setup.TOOLS / "runtime/browser", True)
            self.assertEqual(run.call_count, 2)
            self.assertTrue(run.call_args.kwargs["check"])

    def test_browser_download_allowlist(self):
        origin = "https://storage.googleapis.com/"
        key = "chrome-for-testing-public/159.0.8154.6/win64/chrome-headless-shell-win64.zip"
        self.assertEqual(fetch.validate_url(origin + key), origin + key)
        for path in ("other-bucket/a.zip", key + "?extra=1", key.replace("win64/", "../")):
            with self.assertRaises(fetch.UntrustedURLError):
                fetch.validate_url(origin + path)

    def test_node_detects_playwright_version_drift(self) -> None:
        mod = self.tools / "card-renderer/node_modules/playwright-core/package.json"
        mod.parent.mkdir(parents=True, exist_ok=True)
        mod.write_text(json.dumps({"version": "9.9.9"}), encoding="utf8")

        with mock.patch.object(setup.subprocess, "run"):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError, "Playwright drift"):
                    setup.node()

    def test_passive_isolates_go_env_stages_in_cli_parent_and_copies_desktop(self) -> None:
        self.set_opts(cache=self.cache, Offline=True, PassiveDesktop=True)
        build_envs: list[dict[str, str]] = []
        build_outputs: list[Path] = []
        check_output_cwds: list[Path] = []

        def fake_run(cmd, cwd=None, check=False, env=None, **kw):
            cmd_strs = [str(c) for c in cmd]
            if len(cmd_strs) > 1 and cmd_strs[1] == "build":
                build_envs.append(dict(env or {}))
                out_path = Path(cmd_strs[cmd_strs.index("-o") + 1])
                build_outputs.append(out_path)
                out_path.write_bytes(b"built-cli")
            return mock.Mock(returncode=0)

        def fake_check_output(cmd, cwd=None, env=None, **kw):
            check_output_cwds.append(Path(cwd))
            return json.dumps({"ok": True, "counts": {"sockets": 60}, "tree_drift": False}).encode("utf8")

        polluted_go = {
            "GOROOT": r"C:\host-go",
            "GOFLAGS": "-mod=vendor",
            "GOEXPERIMENT": "arenas",
            "GOMODCACHE": r"C:\host-modcache",
            "GOTMPDIR": r"C:\host-gotmp",
            "GOAMD64": "v4",
            "GOOS": "linux",
            "GOARCH": "arm64",
            "GOTELEMETRY": "on",
            "GOPROXY": "https://proxy.example",
            "GOSUMDB": "sum.example",
        }

        with mock.patch.dict(os.environ, polluted_go, clear=False):
            with mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
                with mock.patch.object(setup.subprocess, "check_output", side_effect=fake_check_output):
                    with contextlib.redirect_stdout(io.StringIO()):
                        setup.passive()

        self.assertEqual(len(build_envs), 1)
        env = build_envs[0]
        self.assertEqual(env["GOTOOLCHAIN"], "local")
        self.assertEqual(env["GOPROXY"], "off")
        self.assertEqual(env["GOSUMDB"], "off")
        self.assertEqual(env["GOWORK"], "off")
        self.assertEqual(env["GOENV"], "off")
        self.assertEqual(env["GOTMPDIR"], str(self.local))
        self.assertEqual(env["GOTELEMETRY"], "off")
        self.assertEqual(env["CGO_ENABLED"], "0")
        self.assertEqual(env["GOOS"], "windows")
        self.assertEqual(env["GOARCH"], "amd64")
        self.assertEqual(env["GOCACHE"], str(self.local / "go-cache"))
        self.assertEqual(env["GOPATH"], str(self.local / "go-path"))
        self.assertEqual(env["GOMODCACHE"], str(self.local / "go-path/pkg/mod"))
        self.assertEqual(env["POE2_PASSIVE_SOLVER_DIR"], str(self.passive_dir / "resources"))

        lower_keys = {k.lower() for k in env}
        for dropped in ("goroot", "goflags", "goexperiment", "goamd64"):
            self.assertNotIn(dropped, lower_keys)

        # CLI staging temp dir is inside cli.parent (PASSIVE), not LOCAL.
        self.assertEqual(build_outputs[0].parent.parent, self.passive_dir)
        self.assertEqual((self.passive_dir / "passive-solver-cli.exe").read_bytes(), b"built-cli")
        self.assertEqual(check_output_cwds, [self.root])
        self.assertTrue((self.local / "desktop/poe2-passive-solver_v23.exe").is_file())

    def test_passive_rejects_modified_or_symlinked_source(self) -> None:
        src = self.local / "passive-source"
        with contextlib.redirect_stdout(io.StringIO()):
            setup.unpack("source", src, True)

        # Extra file fails inventory check.
        extra = src / "src/extra.go"
        extra.write_text("package extra\n", encoding="utf8")
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "Public source inventory changed"):
                setup.passive()
        extra.unlink()

        # Symlink inside passive-source fails closed.
        target_file = src / "src/cmd/passive-solver-cli/main.go"
        orig_is_symlink = Path.is_symlink

        def fake_is_symlink(path: Path) -> bool:
            if path == target_file:
                return True
            return orig_is_symlink(path)

        with mock.patch.object(Path, "is_symlink", fake_is_symlink):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError, "Public source inventory changed"):
                    setup.passive()


class TestPythonEnvAndEquipment(SetupTestBase):
    def test_python_env_offline_check_install_and_env_isolation(self) -> None:
        env_root = self.kit / "servers"
        wh = self.base / "wheels"
        wh.mkdir()

        # Offline + missing env + no wheelhouse raises ValueError.
        self.set_opts(cache=self.cache, Offline=True)
        with self.assertRaisesRegex(ValueError, "Missing wheelhouse"):
            setup.python_env("poe", None, env_root)

        calls: list[tuple[tuple[object, ...], dict[str, str]]] = []

        def fake_run(cmd, cwd=None, check=False, env=None, **kw):
            calls.append((tuple(cmd), dict(env or {})))
            return mock.Mock(returncode=0)

        polluted = {
            "VIRTUAL_ENV": r"C:\other-venv",
            "CONDA_PREFIX": r"C:\conda",
            "PYTHONPATH": r"C:\ext-py",
            "PIP_EXTRA_INDEX_URL": "https://evil.example/simple",
            "POE2_PASSIVE_SOLVER_DIR": r"C:\other-solver",
        }
        with mock.patch.dict(os.environ, polluted, clear=False):
            with mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
                setup.python_env("poe", wh, env_root)

        cmd, env = calls[0]
        self.assertEqual(Path(cmd[0]), Path(sys.executable).resolve())
        self.assertEqual(cmd[1:5], ("-I", "-B", "-X", "utf8"))
        self.assertEqual(cmd[6:9], ("install", "--env", "poe"))
        self.assertEqual(cmd[9:], ("--wheelhouse", wh.resolve()))
        lower_keys = {k.lower() for k in env}
        for leaked in (
            "virtual_env",
            "conda_prefix",
            "pythonpath",
            "pip_extra_index_url",
            "poe2_passive_solver_dir",
        ):
            self.assertNotIn(leaked, lower_keys)

        # Existing env switches to check mode, omits --wheelhouse, and works offline without wheelhouse.
        env_root.mkdir(parents=True)
        calls.clear()
        with mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
            setup.python_env("poe", wh, env_root)
        self.assertEqual(calls[0][0][6:], ("check", "--env", "poe"))

    def test_equipment_installs_agent_mcp_and_rejects_unexpected_entries(self) -> None:
        self.set_opts(cache=self.cache, Offline=True, EquipmentDesktop=True)
        with contextlib.redirect_stdout(io.StringIO()):
            setup.equipment()

        self.assertEqual(self.app_exe.read_bytes(), self.app_bytes)
        self.assertEqual(self.skill_md.read_bytes(), self.skill_bytes)
        self.assertTrue((self.local / "desktop/example-desktop.exe").is_file())
        mcp = json.loads((self.local / "mcp.json").read_text(encoding="utf8"))
        self.assertEqual(
            mcp["mcpServers"]["craft-planner-agent"],
            {
                "command": str(self.app_exe),
                "args": ["--mcp", "--no-auto-update", "--no-web-cabin"],
            },
        )
        self.assertEqual(
            mcp["mcpServers"]["poe1-data"],
            {"command": str(self.py_exe.with_name("poemcp.exe")), "args": []},
        )

        # Zip with directory matching a file name or extra file must fail.
        bad_zip = _zip_bytes(
            {
                f"{self.app_exe.name}/nested.txt": b"not-a-file",
                self.skill_md.name: self.skill_bytes,
            }
        )
        self.pins["agent"] = [
            "https://github.com/example/agent/releases/download/v1/bad.zip",
            _put_cache(self.cache, bad_zip),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "Release file list changed"):
                setup.equipment()


class TestMainCLIAndFlows(SetupTestBase):
    def _expect_cli_error(self, argv: list[str], expected_substr: str) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                setup.main(argv)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(expected_substr, err.getvalue())

    def test_main_fail_fast_validation_before_side_effects(self) -> None:
        wh = self.base / "wh"
        wh.mkdir()

        # Offline + online sources.
        for flag in ("--Icons", "--Knowledge", "--MyGo"):
            self._expect_cli_error(
                ["--cache", str(self.cache), "--Offline", "--Wheelhouse", str(wh), flag],
                "Online sources requested in offline mode",
            )
            self.assertFalse(self.local.exists())

        # PassiveOnly + non-passive options.
        for flag in ("--Video", "--EquipmentDesktop", "--GitHubCLI", "--MyGo", "--Knowledge", "--Icons"):
            self._expect_cli_error(
                ["--cache", str(self.cache), "--PassiveOnly", flag],
                "cannot be combined with --PassiveOnly",
            )
            self.assertFalse(self.local.exists())

        foundry = self.base / "foundry.json"
        foundry.write_text("{}", encoding="utf8")
        self._expect_cli_error(
            ["--cache", str(self.cache), "--PassiveOnly", "--Foundry", str(foundry)],
            "cannot be combined with --PassiveOnly",
        )

        # Offline missing required wheelhouses fails fast before node()/passive().
        with mock.patch.object(setup, "node", side_effect=AssertionError("node should not run")):
            self._expect_cli_error(
                ["--cache", str(self.cache), "--Offline"],
                "Missing --Wheelhouse",
            )
            self._expect_cli_error(
                ["--cache", str(self.cache), "--Offline", "--Wheelhouse", str(wh), "--Video"],
                "Missing --VideoWheelhouse",
            )

        # Invalid path arguments fail fast.
        bad_cache = self.base / "cache-file"
        bad_cache.write_text("x", encoding="utf8")
        self._expect_cli_error(["--cache", str(bad_cache)], "not a directory")
        self._expect_cli_error(
            ["--cache", str(self.cache), "--Wheelhouse", str(self.base / "missing-wh")],
            "Wheelhouse directory not found",
        )
        self._expect_cli_error(
            ["--cache", str(self.cache), "--VideoWheelhouse", str(self.base / "missing-vwh")],
            "VideoWheelhouse directory not found",
        )
        self._expect_cli_error(
            ["--cache", str(self.cache), "--Foundry", str(self.base / "missing-foundry")],
            "Foundry path not found",
        )

    def test_main_passive_only_offline_skips_full_components(self) -> None:
        with mock.patch.object(setup, "node") as m_node, \
             mock.patch.object(setup, "passive") as m_passive, \
             mock.patch.object(setup, "equipment", side_effect=AssertionError("should not run")), \
             mock.patch.object(setup, "python_env", side_effect=AssertionError("should not run")):
            setup.main(["--cache", str(self.cache), "--Offline", "--PassiveOnly", "--PassiveDesktop"])

        m_node.assert_called_once_with()
        m_passive.assert_called_once_with()
        self.assertTrue(setup.opts.PassiveDesktop)
        self.assertTrue(setup.opts.Offline)

    def test_main_full_offline_flow_resolves_paths_copies_seeds_and_isolates_kb(self) -> None:
        caller = self.base / "caller-dir"
        caller.mkdir()
        wh = caller / "wh"
        wh.mkdir()
        vwh = caller / "vwh"
        vwh.mkdir()
        foundry = caller / "foundry-data"
        foundry.mkdir()

        # Prepare seed files (one new, one pre-existing that must not be overwritten).
        seed_new = self.here / "seeds/poe-knowledge/seed-new.json"
        seed_keep = self.here / "seeds/poe-knowledge/seed-keep.json"
        seed_new.parent.mkdir(parents=True, exist_ok=True)
        seed_new.write_text('{"seeded": true}', encoding="utf8")
        seed_keep.write_text('{"seeded": "new"}', encoding="utf8")
        existing = self.root / "poe-knowledge/seed-keep.json"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text('{"user": "keep"}', encoding="utf8")

        calls: list[tuple[tuple[object, ...], Path, dict[str, str]]] = []

        def fake_run(cmd, cwd=None, check=False, env=None, **kw):
            calls.append((tuple(cmd), Path(cwd), dict(env or {})))
            return mock.Mock(returncode=0)

        orig_cwd = os.getcwd()
        try:
            os.chdir(caller)
            with mock.patch.dict(os.environ, {"VIRTUAL_ENV": r"C:\host-venv", "PYTHONPATH": r"C:\host-py"}, clear=False):
                with mock.patch.object(setup, "node"), \
                     mock.patch.object(setup, "passive"), \
                     mock.patch.object(setup, "equipment"), \
                     mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
                    with contextlib.redirect_stdout(io.StringIO()):
                        setup.main([
                            "--cache", str(self.cache),
                            "--Offline",
                            "--Wheelhouse", "wh",
                            "--Video",
                            "--VideoWheelhouse", "vwh",
                            "--GitHubCLI",
                            "--Foundry", "foundry-data",
                        ])
        finally:
            os.chdir(orig_cwd)

        # Unpacked optional & mandatory archives.
        self.assertTrue((self.kit / "pob-bridge/engines/PoE1/Path of Building.exe").is_file())
        self.assertTrue((self.kit / "pob-bridge/engines/PoE2/Path of Building.exe").is_file())
        self.assertTrue((self.tools / "video-tools/ffmpeg/bin/ffmpeg.exe").is_file())
        self.assertTrue((self.tools / ".github-cli/bin/gh.exe").is_file())

        # Seeds: new copied, existing preserved.
        self.assertEqual((self.root / "poe-knowledge/seed-new.json").read_text(encoding="utf8"), '{"seeded": true}')
        self.assertEqual(existing.read_text(encoding="utf8"), '{"user": "keep"}')
        self.assertTrue((self.root / "music-library/tracks").is_dir())
        self.assertTrue((self.root / "music-library/pending").is_dir())

        # Relative wheelhouse/foundry paths were resolved against caller's CWD, not ROOT.
        runtime_calls = [c for c in calls if Path(c[0][5]) == self.tools / "setup/runtime.py"]
        self.assertEqual(len(runtime_calls), 2)
        self.assertEqual(runtime_calls[0][0][-2:], ("--wheelhouse", wh.resolve()))
        self.assertEqual(runtime_calls[1][0][-2:], ("--wheelhouse", vwh.resolve()))

        # KB and music-library scripts run with -B -E -s -X utf8 and sanitized env.
        py_calls = [c for c in calls if Path(c[0][0]) == self.py_exe]
        scripts = [Path(c[0][6]).name for c in py_calls]
        self.assertEqual(
            scripts,
            ["sync_pob_excerpts.py", "sync_base.py", "sync_extended.py", "manage.py", "build_portal.py"],
        )
        for cmd, _, env in py_calls:
            self.assertEqual(cmd[1:6], ("-B", "-E", "-s", "-X", "utf8"))
            lower_keys = {k.lower() for k in env}
            self.assertNotIn("virtual_env", lower_keys)
            self.assertNotIn("pythonpath", lower_keys)
        extended_cmd = [c[0] for c in py_calls if Path(c[0][6]).name == "sync_extended.py"][0]
        self.assertEqual(extended_cmd[-2:], ("--from-foundry", foundry.resolve()))

    def test_main_online_mygo_and_knowledge_flags(self) -> None:
        calls: list[tuple[tuple[object, ...], dict[str, str]]] = []

        def fake_run(cmd, cwd=None, check=False, env=None, **kw):
            calls.append((tuple(cmd), dict(env or {})))
            return mock.Mock(returncode=0)

        polluted = {
            "GOROOT": r"C:\host-go",
            "GOFLAGS": "-race",
            "GOMODCACHE": r"C:\host-mod",
            "GOEXPERIMENT": "bad",
            "GOOS": "linux",
            "GOARCH": "arm64",
            "GOPROXY": "https://goproxy.cn,direct",
        }
        # Pre-create audition.html to verify manage.py sync is skipped when already present.
        audition = self.root / "music-library/audition.html"
        audition.parent.mkdir(parents=True, exist_ok=True)
        audition.write_text("<html></html>", encoding="utf8")

        with mock.patch.dict(os.environ, polluted, clear=False):
            with mock.patch.object(setup, "node"), \
                 mock.patch.object(setup, "passive"), \
                 mock.patch.object(setup, "equipment"), \
                 mock.patch.object(setup.subprocess, "run", side_effect=fake_run):
                with contextlib.redirect_stdout(io.StringIO()):
                    setup.main(["--cache", str(self.cache), "--MyGo", "--Knowledge", "--Icons"])

        go_calls = [c for c in calls if Path(c[0][0]) == self.local / "go/bin/go.exe"]
        self.assertEqual(len(go_calls), 1)
        go_cmd, go_env = go_calls[0]
        self.assertEqual(go_cmd[1], "install")
        self.assertEqual(go_env["GOOS"], "windows")
        self.assertEqual(go_env["GOARCH"], "amd64")
        self.assertEqual(go_env["GOTELEMETRY"], "off")
        self.assertEqual(go_env["GOMODCACHE"], str(self.local / "go-path/pkg/mod"))
        self.assertEqual(go_env["GOBIN"], str(self.local / "go-path/bin"))
        self.assertEqual(go_env["GOPROXY"], "https://goproxy.cn,direct")
        lower_keys = {k.lower() for k in go_env}
        for dropped in ("goroot", "goflags", "goexperiment"):
            self.assertNotIn(dropped, lower_keys)

        kb_calls = [c[0] for c in calls if Path(c[0][0]) == self.py_exe]
        kb_summary = [(Path(c[6]).name, tuple(c[7:])) for c in kb_calls]
        self.assertEqual(
            kb_summary,
            [
                ("sync_pob_excerpts.py", ()),
                ("sync_icons.py", ()),
                ("sync_mods.py", ()),
                ("sync_base.py", ()),
                ("sync_base.py", ("--skill-details",)),
                ("sync_base.py", ("--support-details",)),
                ("sync_base.py", ("--jewel-pools",)),
                ("sync_base.py", ("--link-granted",)),
                ("sync_mechanics_wiki.py", ("--section", "mechanics", "--starter")),
                ("sync_mechanics_wiki.py", ("--section", "crafting", "--starter")),
                ("build_portal.py", ()),
            ],
        )


if __name__ == "__main__":
    unittest.main()
