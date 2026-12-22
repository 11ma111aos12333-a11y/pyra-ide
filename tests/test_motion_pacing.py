"""اختبارات التوقيت والسلاسة لـ turtle و pygame."""

import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import shim_pygame
import shim_tk


class TestMotionAndPacing(unittest.TestCase):
    def setUp(self):
        shim_tk.reset()
        shim_pygame.reset()

    def test_turtle_speed_zero_is_progressive_not_instant(self):
        s = shim_tk.TurtleScreen()
        shim_tk._DEFAULT_SCREEN[0] = s
        t = shim_tk.Turtle()
        t.speed(0)
        t0 = time.monotonic()
        for _ in range(12):
            t.forward(80)
            t.right(30)
        elapsed = time.monotonic() - t0
        # 12 segments * ~0.019s each ≈ 0.22s (fast, yet visibly progressive instead of 0.001s flash)
        self.assertGreater(elapsed, 0.08, f"speed(0) finished too instantaneously: {elapsed:.4f}s")
        self.assertLess(elapsed, 1.5, f"speed(0) took too long: {elapsed:.4f}s")

    def test_turtle_tracer_zero_remains_instant(self):
        s = shim_tk.TurtleScreen()
        shim_tk._DEFAULT_SCREEN[0] = s
        s.tracer(0)
        t = shim_tk.Turtle()
        t.speed(0)
        t0 = time.monotonic()
        for _ in range(30):
            t.forward(60)
            t.right(12)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.05)

    def test_turtle_write_preserves_text_and_align(self):
        s = shim_tk.TurtleScreen()
        shim_tk._DEFAULT_SCREEN[0] = s
        t = shim_tk.Turtle()
        t.shape("turtle")
        t.write("مرحبا بالعالم", align="center", font=("Arial", 16, "bold"))
        st = t._state()
        self.assertEqual(len(st["texts"]), 1)
        self.assertEqual(st["texts"][0]["text"], "مرحبا بالعالم")
        self.assertEqual(st["texts"][0]["align"], "center")
        self.assertEqual(st["shape"], "turtle")

    def test_pygame_min_emit_interval_allows_60fps(self):
        self.assertLessEqual(shim_pygame._MIN_EMIT_INTERVAL, 0.008)

    def test_pygame_flip_emits_delta_frames(self):
        """الإطارات الفارقية: أول إطار لقطة كاملة، ثم الأوامر الجديدة فقط،
        وfill كامل يعيد البناء (reset=True)."""
        import io
        import json
        from contextlib import redirect_stdout

        shim_pygame.reset()
        pg = shim_pygame.install()
        frames = []
        buf = io.StringIO()
        with redirect_stdout(buf):
            screen = pg.display.set_mode((100, 80))     # أول إطار: reset
            pg.draw.rect(screen, (255, 0, 0), pg.Rect(5, 5, 10, 10))
            pg.display.flip(force=True)                 # إطار 2: فارق (أمر واحد)
            pg.draw.circle(screen, (0, 255, 0), (40, 40), 8)
            pg.display.flip(force=True)                 # إطار 3: فارق
        for line in buf.getvalue().splitlines():
            if line.startswith(shim_pygame.MAGIC):
                frames.append(json.loads(line[len(shim_pygame.MAGIC):]))
        self.assertGreaterEqual(len(frames), 3)
        f1, f2, f3 = frames[0], frames[1], frames[2]
        self.assertTrue(f1.get("reset"), "الإطار الأول يجب أن يكون لقطة كاملة")
        self.assertFalse(f2.get("reset"), "الإطار الثاني يجب أن يكون فرقًا")
        self.assertEqual(f2["base"], f1["total"])
        self.assertEqual(len(f2["ops"]), 1, "الإطار الفارق يرسل الأوامر الجديدة فقط")
        self.assertEqual(f2["total"], f1["total"] + 1)
        self.assertFalse(f3.get("reset"))
        self.assertEqual(len(f3["ops"]), 1)
        # fill كامل يمسح السطح → إعادة بناء
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            screen.fill((0, 0, 0))
            pg.display.flip(force=True)
        f4 = json.loads([l for l in buf2.getvalue().splitlines()
                         if l.startswith(shim_pygame.MAGIC)][0][len(shim_pygame.MAGIC):])
        self.assertTrue(f4.get("reset"), "بعد fill كامل يجب إرسال لقطة كاملة")
        self.assertEqual(f4["ops"][0][0], "f")


if __name__ == "__main__":
    unittest.main()
