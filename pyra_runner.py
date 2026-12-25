"""
PyMo Runner — يشغّل كود المستخدم في عملية معزولة مع دعم:
  • turtle و tkinter عبر shim (وضع PyMo Light) إن لم توجد شاشة
  • إدخال تفاعلي عبر ملفات (input()) من واجهة الويب
  • الإنهاء القسري من الزر "إيقاف"

يُستدعى من الخادم: python -u pyra_runner.py <script.py>
"""

import builtins
import os
import sys
import tempfile
import threading
import time
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

INPUT_MARK = "@@PYRA-INPUT@@"
INPUT_TIMEOUT = int(os.environ.get("PYRA_INPUT_TIMEOUT", "600"))


def web_input(prompt=""):
    """input() تفاعلي: نطبع طلبًا في سطر مستقل، ثم ننتظر رد الواجهة."""
    fd, req = tempfile.mkstemp(prefix="pyra_in_", suffix=".txt")
    os.close(fd)
    # اطبع السؤال أولًا (بسطر جديد) ثم علامة طلب الإدخال، حتى يراه المستخدم
    # قبل أن تظهر خانة الإدخال بلا ترتيب معكوس.
    if prompt:
        p = str(prompt)
        sys.stdout.write(p if p.endswith("\n") else p + "\n")
        sys.stdout.flush()
    print(INPUT_MARK + req, flush=True)
    done = req + ".done"
    deadline = time.time() + INPUT_TIMEOUT
    try:
        while time.time() < deadline:
            if os.path.exists(done):
                try:
                    with open(done, "r", encoding="utf-8", errors="replace") as f:
                        val = f.read()
                finally:
                    for p in (done, req):
                        try:
                            os.remove(p)
                        except OSError:
                            pass
                return val.rstrip("\r\n")
            time.sleep(0.03)
        raise EOFError("انتهت مهلة انتظار الإدخال من الواجهة")
    finally:
        for p in (done, req):
            try:
                os.remove(p)
            except OSError:
                pass


class _Stdin:
    """sys.stdin بديل حتى لا تتجمد مكتبات تقرأ منه."""
    def readline(self, *a):
        try:
            return web_input("") + "\n"
        except Exception:
            return ""
    def read(self, *a):
        try:
            return web_input("")
        except Exception:
            return ""
    def isatty(self):
        return False
    def fileno(self):
        raise OSError("pyra: no fileno")
    def __iter__(self):
        while True:
            line = self.readline()
            if not line:
                return
            yield line


def main():
    if len(sys.argv) < 2:
        print("usage: pyra_runner.py <script.py>", file=sys.stderr)
        return 2
    target = os.path.abspath(sys.argv[1])
    with open(target, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()

    gui_mode = os.environ.get("PYRA_GUI", "") in ("light", "always")
    tk_shim = None
    if gui_mode:
        try:
            import shim_tk
            tk_shim = shim_tk
            tk_shim.reset()
            tk_shim.install()
        except Exception:
            traceback.print_exc()
        try:
            import shim_pygame
            shim_pygame.reset()
            shim_pygame.install()
        except Exception:
            traceback.print_exc()

    # إدخال تفاعلي دائمًا
    builtins.input = web_input
    sys.stdin = _Stdin()

    g = {"__name__": "__main__", "__file__": target, "__builtins__": builtins}
    code = compile(src, target, "exec")
    rc = 0
    if tk_shim is not None:
        tk_shim._begin_widget_batch()
    try:
        exec(code, g)
    except SystemExit as e:
        rc = int(e.code or 0)
    except EOFError as e:
        print(f"\n[الإدخال] {e}", file=sys.stderr)
        rc = 1
    except KeyboardInterrupt:
        rc = 130
    except Exception:
        traceback.print_exc()
        rc = 1
    finally:
        if tk_shim is not None:
            try:
                tk_shim._flush_turtle_now()
            except Exception:
                pass
            try:
                tk_shim._end_widget_batch()
            except Exception:
                pass
        sys.stdout.flush()
        sys.stderr.flush()
    return rc


if __name__ == "__main__":
    try:
        code = main()
    except BaseException:
        traceback.print_exc()
        code = 1
    # استخدم os._exit لقتل أي خيوط معلّقة (مثل mainloop حقيقي)
    os._exit(code)
