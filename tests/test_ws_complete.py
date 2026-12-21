"""Unit tests for pyra_ws_complete (safe AST local workspace import & autocomplete)."""

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pyra_ws_complete as wsc


class TestWsComplete(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, rel, content):
        full = os.path.join(self.ws, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
        return full

    def test_list_ws_modules_and_skip_dirs(self):
        self._write("H.py", "class Hero:\n    pass\n")
        self._write("utils.py", "def add(a, b):\n    return a + b\n")
        self._write("pkg/__init__.py", "from .sub import Sub\n")
        self._write("pkg/sub.py", "class Sub:\n    pass\n")
        self._write(".hidden.py", "SECRET = 1\n")
        self._write("__pycache__/cached.py", "X = 1\n")
        self._write("sitepkg/third.py", "Y = 1\n")
        mods = wsc.list_ws_modules(self.ws)
        self.assertIn("H", mods)
        self.assertIn("utils", mods)
        self.assertIn("pkg", mods)
        self.assertIn("pkg.sub", mods)
        self.assertNotIn(".hidden", mods)
        self.assertNotIn("__pycache__.cached", mods)
        self.assertNotIn("sitepkg.third", mods)

    def test_security_rejects_traversal_and_invalid_names(self):
        self._write("ok.py", "A = 1\n")
        self.assertIsNotNone(wsc.resolve_ws_module(self.ws, "ok"))
        self.assertIsNone(wsc.resolve_ws_module(self.ws, "../ok"))
        self.assertIsNone(wsc.resolve_ws_module(self.ws, "a/b"))
        self.assertIsNone(wsc.resolve_ws_module(self.ws, "a\\b"))
        self.assertIsNone(wsc.resolve_ws_module(self.ws, ".hidden"))
        self.assertFalse(wsc.is_valid_module_name("../evil"))
        self.assertFalse(wsc.is_valid_module_name("123bad"))
        self.assertTrue(wsc.is_valid_module_name("H"))
        self.assertTrue(wsc.is_valid_module_name("pkg.sub_mod"))
        # Symlink escaping workspace root must be rejected
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as ext:
            ext.write("SECRET = 42\n")
            ext_path = ext.name
        try:
            link_path = os.path.join(self.ws, "escape.py")
            os.symlink(ext_path, link_path)
            self.assertIsNone(wsc.resolve_ws_module(self.ws, "escape"))
        finally:
            os.unlink(ext_path)

    def test_never_executes_user_code(self):
        marker = os.path.join(self.ws, "pwned.txt")
        self._write(
            "danger.py",
            f"open({marker!r}, 'w').write('bad')\n"
            "raise RuntimeError('MUST NOT EXECUTE')\n"
            "class SafeClass:\n"
            "    def run(self):\n"
            "        return 1\n",
        )
        found, members = wsc.ws_module_members(self.ws, "danger")
        self.assertTrue(found)
        self.assertIn("SafeClass", members)
        self.assertFalse(os.path.exists(marker))
        found_cls, cls_members = wsc.ws_module_members(self.ws, "danger", "SafeClass")
        self.assertTrue(found_cls)
        self.assertIn("run", cls_members)
        self.assertFalse(os.path.exists(marker))

    def test_class_members_self_attrs_properties_and_inheritance(self):
        self._write(
            "base.py",
            "class Entity:\n"
            "    KIND = 'entity'\n"
            "    def __init__(self, eid):\n"
            "        self.eid = eid\n"
            "    def move(self, dx, dy):\n"
            "        pass\n",
        )
        self._write(
            "H.py",
            "from base import Entity\n"
            "MAX_HP = 100\n"
            "version: str = '1.0'\n"
            "def calc_score(pts, bonus=0):\n"
            "    '''Compute final score.'''\n"
            "    return pts + bonus\n"
            "async def fetch_data():\n"
            "    pass\n"
            "class Hero(Entity):\n"
            "    '''Main player hero.'''\n"
            "    ROLE = 'warrior'\n"
            "    def __init__(self, name, hp=MAX_HP):\n"
            "        super().__init__(1)\n"
            "        self.name = name\n"
            "        self.hp = hp\n"
            "    def attack(self, target):\n"
            "        '''Attack target.'''\n"
            "        return target\n"
            "    @property\n"
            "    def alive(self):\n"
            "        return self.hp > 0\n"
            "    def _private(self):\n"
            "        pass\n"
            "default_hero = Hero('Ali')\n",
        )
        ok, top = wsc.ws_module_members(self.ws, "H")
        self.assertTrue(ok)
        for name in ("Entity", "Hero", "MAX_HP", "version", "calc_score", "fetch_data", "default_hero"):
            self.assertIn(name, top)

        ok, h_mem = wsc.ws_module_members(self.ws, "H", "Hero")
        self.assertTrue(ok)
        for name in ("__init__", "ROLE", "name", "hp", "attack", "alive", "KIND", "eid", "move"):
            self.assertIn(name, h_mem)
        self.assertNotIn("_private", h_mem)

        # Top-level instance variable completion
        ok, inst_mem = wsc.ws_module_members(self.ws, "H", "default_hero")
        self.assertTrue(ok)
        self.assertIn("attack", inst_mem)
        self.assertIn("name", inst_mem)

    def test_reexports_and_dotted_submodules(self):
        self._write("pkg/__init__.py", "from .models import Player\nPKG_VER = 2\n")
        self._write(
            "pkg/models.py",
            "class Player:\n"
            "    def jump(self):\n"
            "        pass\n",
        )
        ok, pkg_top = wsc.ws_module_members(self.ws, "pkg")
        self.assertTrue(ok)
        self.assertIn("Player", pkg_top)
        self.assertIn("PKG_VER", pkg_top)
        self.assertIn("models", pkg_top)

        ok, player_mem = wsc.ws_module_members(self.ws, "pkg", "Player")
        self.assertTrue(ok)
        self.assertIn("jump", player_mem)

        ok, sub_mem = wsc.ws_module_members(self.ws, "pkg", "models")
        self.assertTrue(ok)
        self.assertIn("Player", sub_mem)

        ok, sub_cls_mem = wsc.ws_module_members(self.ws, "pkg", "models.Player")
        self.assertTrue(ok)
        self.assertIn("jump", sub_cls_mem)

    def test_mtime_cache_invalidation(self):
        path = self._write("H.py", "def first_fn():\n    pass\n")
        ok, m1 = wsc.ws_module_members(self.ws, "H")
        self.assertTrue(ok)
        self.assertEqual(m1, ["first_fn"])
        # Rewrite with different content & ensure mtime_ns/size updates
        time.sleep(0.02)
        with open(path, "w", encoding="utf-8") as f:
            f.write("def first_fn():\n    pass\ndef second_fn():\n    pass\n")
        ok, m2 = wsc.ws_module_members(self.ws, "H")
        self.assertTrue(ok)
        self.assertIn("second_fn", m2)

    def test_syntax_error_fallback(self):
        self._write(
            "wip.py",
            "class Partial:\n"
            "    def greet(self, who):\n"
            "        self.who = who\n"
            "def broken(:\n",
        )
        ok, top = wsc.ws_module_members(self.ws, "wip")
        self.assertTrue(ok)
        self.assertIn("Partial", top)
        ok, pmem = wsc.ws_module_members(self.ws, "wip", "Partial")
        self.assertTrue(ok)
        self.assertIn("greet", pmem)
        self.assertIn("who", pmem)

    def test_symbol_signature_helper(self):
        self._write(
            "H.py",
            "class Hero:\n"
            "    '''Brave hero.'''\n"
            "    def __init__(self, name: str, hp: int = 100):\n"
            "        self.name = name\n"
            "        self.hp = hp\n"
            "    def attack(self, target, power=10):\n"
            "        '''Deal damage.'''\n"
            "        return power\n"
            "def calc(a, b=5) -> int:\n"
            "    '''Add numbers.'''\n"
            "    return a + b\n",
        )
        ok, fn_sig = wsc.ws_symbol_signature(self.ws, "H", "calc")
        self.assertTrue(ok)
        self.assertEqual(fn_sig["signatures"][0]["text"], "calc(a, b=5) -> int")
        self.assertEqual(fn_sig["signatures"][0]["params"], ["a", "b"])
        self.assertEqual(fn_sig["doc"], "Add numbers.")

        ok, cls_sig = wsc.ws_symbol_signature(self.ws, "H", "Hero")
        self.assertTrue(ok)
        self.assertIn("Hero(name: str, hp: int=100)", cls_sig["signatures"][0]["text"])
        self.assertEqual(cls_sig["signatures"][0]["params"], ["name", "hp"])

        ok, m_sig = wsc.ws_symbol_signature(self.ws, "H", "Hero.attack")
        self.assertTrue(ok)
        self.assertEqual(m_sig["signatures"][0]["text"], "attack(target, power=10)")
        self.assertEqual(m_sig["signatures"][0]["params"], ["target", "power"])


if __name__ == "__main__":
    unittest.main()
