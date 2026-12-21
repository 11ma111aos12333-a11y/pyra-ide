"""اختبارات الوحدة لمدير الحزم النقي pyra_pip.py (الأمان والتثبيت وإلغاء التثبيت)."""

import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pyra_pip


def _make_wheel(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


class TestPyraPip(unittest.TestCase):
    def test_validate_and_normalize_names(self):
        self.assertEqual(pyra_pip.normalize_name("My_Pkg.Name"), "my-pkg-name")
        self.assertEqual(pyra_pip.validate_pkg_name("requests"), "requests")
        for bad in ("../evil", "pkg;rm -rf /", "https://evil.com/x.whl", ""):
            with self.assertRaises(ValueError):
                pyra_pip.validate_pkg_name(bad)

    def test_allowlisted_https_hosts(self):
        pyra_pip._assert_allowed_url("https://pypi.org/pypi/requests/json")
        pyra_pip._assert_allowed_url("https://files.pythonhosted.org/packages/a/b.whl")
        for bad in (
            "http://pypi.org/pypi/requests/json",
            "https://evil.example/a.whl",
            "https://127.0.0.1:8000/secret",
            "https://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError):
                pyra_pip._assert_allowed_url(bad)

    def test_version_matching(self):
        self.assertTrue(pyra_pip.version_matches("2.34.2", ">=2.20,<3.0"))
        self.assertFalse(pyra_pip.version_matches("3.0.0", ">=2.20,<3.0"))
        self.assertTrue(pyra_pip.version_matches("1.4.2", "~=1.4.0"))
        self.assertFalse(pyra_pip.version_matches("1.5.0", "~=1.4.0"))
        self.assertTrue(pyra_pip.version_matches("2.0.1", "==2.0.*"))
        self.assertFalse(pyra_pip.version_matches("2.1.0", "==2.0.*"))
        self.assertTrue(pyra_pip.version_matches("1.2.3", "==1.2.3"))
        self.assertFalse(pyra_pip.version_matches("1.2.3", "!=1.2.3"))

    def test_eval_marker_safe(self):
        self.assertFalse(pyra_pip._eval_marker('extra == "socks"'))
        self.assertTrue(pyra_pip._eval_marker('python_version >= "3.0"'))
        self.assertFalse(pyra_pip._eval_marker('sys_platform == "no_such_os_xyz"'))
        self.assertTrue(pyra_pip._eval_marker('platform_python_implementation == "CPython"'))

    def test_safe_extract_blocks_zip_slip_and_bad_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            evil_whl = _make_wheel({"../../escape.txt": "nope"})
            with self.assertRaises(ValueError):
                pyra_pip._extract_wheel_safe(evil_whl, tmp)

            good_whl = _make_wheel({"demo/__init__.py": "X = 1\n"})
            with self.assertRaises(ValueError):
                pyra_pip._extract_wheel_safe(good_whl, tmp, expected_sha256="0" * 64)

            good_sha = hashlib.sha256(good_whl).hexdigest()
            files = pyra_pip._extract_wheel_safe(good_whl, tmp, expected_sha256=good_sha)
            self.assertEqual(files, ["demo/__init__.py"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "demo", "__init__.py")))

    def test_safe_extract_blocks_symlinks(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zi = zipfile.ZipInfo("link.py")
            zi.external_attr = 0o120777 << 16
            zf.writestr(zi, "/etc/passwd")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                pyra_pip._extract_wheel_safe(buf.getvalue(), tmp)

    def test_list_show_uninstall_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            whl = _make_wheel({
                "tiny/__init__.py": "VAL = 42\n",
                "tiny-1.0.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: tiny\nVersion: 1.0.0\nSummary: Tiny demo\n",
                "tiny-1.0.0.dist-info/RECORD": "tiny/__init__.py,,\ntiny-1.0.0.dist-info/METADATA,,\ntiny-1.0.0.dist-info/RECORD,,\n",
            })
            pyra_pip._extract_wheel_safe(whl, tmp)
            msgs = []
            push = lambda s, t: msgs.append((s, t))

            self.assertEqual(pyra_pip.run_cli(["--version"], tmp, push), 0)
            self.assertEqual(pyra_pip.run_cli(["list"], tmp, push), 0)
            self.assertTrue(any("tiny" in t for _, t in msgs))
            self.assertEqual(pyra_pip.run_cli(["show", "tiny"], tmp, push), 0)
            self.assertEqual(pyra_pip.run_cli(["uninstall", "tiny"], tmp, push), 0)
            self.assertFalse(os.path.exists(os.path.join(tmp, "tiny", "__init__.py")))
            self.assertEqual(pyra_pip.list_installed(tmp), [])


if __name__ == "__main__":
    unittest.main()
