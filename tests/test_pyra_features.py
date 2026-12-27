import ast
import os
import sys
import tempfile
import unittest

import pyra_ai
import pyra_features
import shim_tk


class SharedFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

    def tearDown(self):
        self.temp.cleanup()

    def test_undefined_name_uses_code_mirror_utf16_columns(self):
        source = 'print("😀", unknown)\n'
        warnings = pyra_features.find_undefined_names(ast.parse(source), source)
        unknown = next(item for item in warnings if item["text"] == "unknown")
        # The emoji occupies two UTF-16 code units in CodeMirror.
        self.assertEqual((unknown["line"], unknown["col"], unknown["endCol"]), (0, 12, 19))
        self.assertEqual(pyra_features.find_undefined_names(ast.parse('name = "خ"\nprint(name)\n'), 'name = "خ"\nprint(name)\n'), [])

    def test_syntax_span_is_not_shifted_by_unicode(self):
        arabic = pyra_features.lint_syntax('print("خ" + )\n')[0]
        emoji = pyra_features.lint_syntax('print("😀" + )\n')[0]
        self.assertEqual((arabic["col"], arabic["endCol"]), (12, 13))
        self.assertEqual((emoji["col"], emoji["endCol"]), (13, 14))

    def test_missing_dependencies_skip_local_stdlib_and_shims(self):
        missing_name = "pyra_definitely_not_installed_9f27"
        source = f"import os\nimport tkinter\nimport {missing_name}\n"
        with open(os.path.join(self.root, "local_module.py"), "w", encoding="utf-8") as handle:
            handle.write("value = 1\n")
        source += "import local_module\n"
        missing = pyra_features.find_missing_dependencies(source, self.root)
        self.assertEqual([item["module"] for item in missing], [missing_name])
        self.assertEqual(missing[0]["package"], missing_name)
        self.assertEqual(pyra_features.package_for_module("PIL"), "pillow")

    def test_skill_crud_import_and_context(self):
        saved = pyra_features.save_skill(self.root, {
            "name": "مراجعة الكود", "description": "فحص",
            "instructions": "افحص الأخطاء أولًا", "content": "مرجع نصي",
        })
        self.assertEqual(pyra_features.get_skill(self.root, saved["id"])["content"], "مرجع نصي")
        self.assertIn("افحص الأخطاء أولًا", pyra_features.skill_context(self.root))
        imported = pyra_features.import_skill(self.root, "---\nname: imported\n---\nاتبع الخطوات")
        self.assertEqual(imported["name"], "imported")
        self.assertEqual(len(pyra_features.list_skills(self.root)), 2)
        self.assertTrue(pyra_features.delete_skill(self.root, saved["id"])["deleted"])
        self.assertEqual(len(pyra_features.list_skills(self.root)), 1)

    def test_ai_lint_and_run_handlers_expose_missing_packages(self):
        path = os.path.join(self.root, "app.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("import pyra_definitely_not_installed_9f27\n")
        lint = pyra_ai.execute_tool(self.root, "lint_file", {"path": "app.py"})
        self.assertEqual(lint["missing"][0]["module"], "pyra_definitely_not_installed_9f27")
        result = pyra_ai.execute_tool(self.root, "run_file", {"path": "app.py"}, {
            "run_file": lambda args: {"ok": False, "path": "app.py", "output": "ModuleNotFoundError: No module named 'other_missing'"},
        })
        self.assertEqual(result["missing"][0]["module"], "other_missing")


class TkCompletionMetadataTests(unittest.TestCase):
    def test_widget_classes_include_geometry_and_signatures(self):
        for kind in ("tkinter.Tk", "tkinter.Label", "tkinter.Button", "tkinter.ttk.Button"):
            with self.subTest(kind=kind):
                names = shim_tk.api_names(kind)
                self.assertIn("pack", names)
                self.assertIn("grid", names)
        signature = shim_tk.signature_info("tkinter", "Label.pack")
        params = signature["signatures"][0]["params"]
        for name in ("side", "fill", "expand", "padx", "pady", "anchor"):
            self.assertIn(name, params)


if __name__ == "__main__":
    unittest.main()
