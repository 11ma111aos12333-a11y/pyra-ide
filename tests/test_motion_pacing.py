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


if __name__ == "__main__":
    unittest.main()
