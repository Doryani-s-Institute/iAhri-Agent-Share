"""Isolated checks for the paths passed to LuaJIT."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent
POB_BRIDGE_PATH = FRAMEWORK_DIR / "tools" / "poe-kit" / "pob-bridge" / "pob_bridge.py"


def _load_pob_bridge():
    spec = importlib.util.spec_from_file_location("pob_bridge_under_test", POB_BRIDGE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {POB_BRIDGE_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pob_bridge = _load_pob_bridge()


class TestLuaStringEscaping(unittest.TestCase):
    def test_chinese_and_space_path_has_no_json_unicode_escape(self) -> None:
        raw = r"C:\流放之路 工具\PoE 2 测试\engines\PoE2"
        normalized = pob_bridge.normalize_lua_path(raw)
        literal = pob_bridge.lua_string_literal(normalized)

        self.assertNotIn(r"\u", literal)
        self.assertEqual(literal, '"C:/流放之路 工具/PoE 2 测试/engines/PoE2"')

    def test_special_and_control_characters_safely_escaped(self) -> None:
        tricky = (
            'C:/中文 "引号" 路径/a\\b\nline\rret\ttab\a\b\f\v'
            '\x001\x1b9\x7f0"; print("test"); --'
        )
        literal = pob_bridge.lua_string_literal(tricky)

        self.assertNotIn(r"\u", literal)
        self.assertNotIn("\n", literal)
        self.assertNotIn("\r", literal)
        self.assertIn(r"\0001", literal)
        self.assertIn(r"\0279", literal)
        self.assertIn(r"\1270", literal)

    def test_setup_and_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "中文 安装 #1"
            root.mkdir()
            host = root / "headless_host.lua"
            host.write_text("-- 注释", encoding="utf-8-sig")
            source, name = pob_bridge.load_lua_file_buffer(host)
            self.assertEqual(source, "-- 注释".encode())
            self.assertEqual(name, b"@headless_host.lua")
            for game in ("PoE1", "PoE2"):
                setup = pob_bridge.build_lua_setup_code(root / game, root / "user").decode()
                self.assertIn(f"中文 安装 #1/{game}", setup)
                self.assertIn("中文 安装 #1/user", setup)
                self.assertNotIn(r"\u", setup)


if __name__ == "__main__":
    unittest.main()
