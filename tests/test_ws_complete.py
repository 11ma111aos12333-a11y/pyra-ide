"""Unit tests for pyra_ws_complete (safe AST local workspace import & autocomplete)."""

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# خادم أندرويد المدمج (pyra_server) يسكن في android/embedded — نضيفه للمسار
# بعد الجذر حتى تظل نسخ الويب (shim_pygame …) هي المُستورَدة أولاً.
EMBED_DIR = os.path.join(ROOT, "android", "embedded")
if EMBED_DIR not in sys.path:
    sys.path.append(EMBED_DIR)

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

    def test_server_fallback_and_resolve_ws_readonly(self):
        self._write("snake_classes.py", "class Game:\n    def run(self):\n        pass\n")
        import pyra_server as srv
        orig_ws = srv.WS
        try:
            srv.WS = self.ws
            self.assertTrue(srv._fallback_is_ws_module(self.ws, "snake_classes"))
            self.assertFalse(srv._fallback_is_ws_module(self.ws, "nonexistent_mod"))
            self.assertIn("snake_classes", srv._fallback_list_ws_modules(self.ws))
            # Passing the active absolute path should return WS without creating .pyra_write_test
            self.assertEqual(srv._resolve_req_ws({"ws": [self.ws]}), self.ws)
            self.assertFalse(os.path.exists(os.path.join(self.ws, ".pyra_write_test")))
            # Invalid non-traversal ws string falls back to active WS instead of None
            self.assertEqual(srv._resolve_req_ws({"ws": ["bad..name/!@#"]}), self.ws)
            # Traversal attempt must be rejected
            self.assertIsNone(srv._resolve_req_ws({"ws": ["../secret"]}))
            # Verify realpath symlink check works in safe_ws
            self.assertTrue(srv.safe_ws("snake_classes.py").endswith("snake_classes.py"))
        finally:
            srv.WS = orig_ws

    def test_pygame_partial_blit_and_compact_coords(self):
        import shim_pygame
        shim_pygame.reset()
        pg = shim_pygame.install()
        screen = pg.display.set_mode((200, 150))
        overlay = pg.Surface((80, 60), pg.SRCALPHA)
        overlay.fill((0, 0, 0, 160))
        screen.blit(overlay, (10, 20))
        pg.draw.rect(screen, (70, 200, 90), pg.Rect(4, 8, 26, 26).inflate(-4, -4), border_radius=8)
        last_fill = screen._ops[1]
        self.assertEqual(last_fill[0], "r")
        self.assertEqual(last_fill[2:6], [10, 20, 80, 60])
        self.assertEqual(screen._ops[2], ["r", "rgb(70,200,90)", 6, 10, 22, 22, 0, 8])
        # Verify ints (not floats like 6.0) for compact JSON frames
        self.assertIsInstance(screen._ops[2][2], int)

    def test_fast_evict_shims_and_ui_events_tmp(self):
        import atexit
        import sys
        import time
        import pyra_server as srv
        import shim_tk

        # Repeated _ensure_shims_ready must not accumulate atexit callbacks
        before_cb = atexit._ncallbacks()
        for _ in range(10):
            srv._ensure_shims_ready(do_reset=True)
        after_cb = atexit._ncallbacks()
        self.assertLessEqual(after_cb - before_cb, 1)

        # Workspace modules are still evicted accurately when edited while skipping zip/stdlib mods
        mod_fp = self._write("_tmp_evict_mod.py", "VAL = 1\n")
        fake_mod = type(sys)("_tmp_evict_mod")
        fake_mod.__file__ = mod_fp
        sys.modules["_tmp_evict_mod"] = fake_mod
        zip_mod = type(sys)("_tmp_zip_mod")
        zip_mod.__file__ = "/data/user/0/com.pyra.ide/files/python/stdlib.zip/pkg/m.pyc"
        sys.modules["_tmp_zip_mod"] = zip_mod
        try:
            srv._evict_ws_modules(self.ws, self.ws)
            self.assertNotIn("_tmp_evict_mod", sys.modules)
            self.assertIn("_tmp_zip_mod", sys.modules)
        finally:
            sys.modules.pop("_tmp_evict_mod", None)
            sys.modules.pop("_tmp_zip_mod", None)

        # st.ui_events should live in TMP_DIR (not inside WS)
        script_fp = self._write("hello_fast.py", "print('OK_FAST')\n")
        orig_ws = srv.WS
        try:
            srv.WS = self.ws
            st = srv.RunState("fast1")
            srv.run_python(st, script_fp)
            t0 = time.perf_counter()
            while not st.finished and (time.perf_counter() - t0) < 3.0:
                time.sleep(0.005)
            self.assertTrue(st.finished)
            self.assertEqual(st.status, "done")
            self.assertIn("OK_FAST", "".join(x["s"] for x in st.lines if x["k"] == "out"))
            self.assertTrue(st.ui_events and st.ui_events.startswith(srv.TMP_DIR))
            self.assertFalse(any(n.startswith(".pyra_ui_") for n in os.listdir(self.ws)))
        finally:
            srv.WS = orig_ws

    def test_list_ws_modules_skips_android_media_dirs(self):
        self._write("app_mod.py", "X = 1\n")
        for skip in ("DCIM", "Android", "Pictures"):
            d = os.path.join(self.ws, skip)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "__init__.py"), "w", encoding="utf-8") as f:
                f.write("")
            with open(os.path.join(d, "ignored.py"), "w", encoding="utf-8") as f:
                f.write("Y = 2\n")
        mods = wsc.list_ws_modules(self.ws)
        self.assertIn("app_mod", mods)
        self.assertNotIn("DCIM", mods)
        self.assertNotIn("Android", mods)
        self.assertNotIn("Pictures", mods)


if __name__ == "__main__":
    unittest.main()
