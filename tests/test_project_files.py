import base64
import os
import tempfile
import unittest

import server


class DesktopProjectFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_root = server.WORKSPACES_DIR
        server.WORKSPACES_DIR = self.temp.name
        os.makedirs(os.path.join(self.temp.name, "my_workspace"), exist_ok=True)
        self.client = server.app.test_client()

    def tearDown(self):
        server.WORKSPACES_DIR = self.old_root
        self.temp.cleanup()

    def test_nested_file_list_open_duplicate_rename_download_and_delete(self):
        response = self.client.post("/api/file", json={
            "ws": "my_workspace", "name": "pkg/nested.py", "content": "print('nested')\n",
        })
        self.assertEqual(response.status_code, 200)
        files = self.client.get("/api/files?ws=my_workspace").get_json()["files"]
        self.assertIn("pkg/nested.py", {item["name"] for item in files})
        opened = self.client.get("/api/file?ws=my_workspace&name=pkg/nested.py")
        self.assertEqual(opened.get_json()["content"], "print('nested')\n")

        duplicated = self.client.post("/api/file/duplicate", json={
            "ws": "my_workspace", "name": "pkg/nested.py",
        }).get_json()
        self.assertEqual(duplicated["name"], "pkg/nested_copy.py")
        renamed = self.client.post("/api/file/rename", json={
            "ws": "my_workspace", "oldName": "pkg/nested_copy.py", "newName": "pkg/renamed.py",
        })
        self.assertTrue(renamed.get_json()["ok"])
        downloaded = self.client.post("/api/download", json={
            "ws": "my_workspace", "name": "pkg/renamed.py",
        }).get_json()
        self.assertEqual(base64.b64decode(downloaded["data_base64"]), b"print('nested')\n")
        deleted = self.client.delete("/api/file?ws=my_workspace&name=pkg/renamed.py")
        self.assertTrue(deleted.get_json()["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "my_workspace", "pkg", "renamed.py")))

    def test_project_file_paths_cannot_escape(self):
        for name in ("../outside.py", "/tmp/outside.py", "pkg/../../outside.py", ".hidden.py"):
            with self.subTest(name=name):
                response = self.client.post("/api/file", json={
                    "ws": "my_workspace", "name": name, "content": "print('bad')",
                })
                self.assertEqual(response.status_code, 400)


class DesktopAIFeatureEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_root = server.WORKSPACES_DIR
        server.WORKSPACES_DIR = self.temp.name
        server.AI_APPROVALS.cancel_all()
        os.makedirs(os.path.join(self.temp.name, "my_workspace"), exist_ok=True)
        self.client = server.app.test_client()

    def tearDown(self):
        server.AI_APPROVALS.cancel_all()
        server.WORKSPACES_DIR = self.old_root
        self.temp.cleanup()

    def test_skill_import_requires_approval_and_preserves_reference(self):
        args = {"name": "review", "instructions": "Review carefully", "content": "Reference only"}
        response = self.client.post("/api/ai/tool", json={
            "workspace": "my_workspace", "tool": "import_skill", "args": args,
        })
        self.assertTrue(response.get_json()["approval_required"])
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "my_workspace", "skills")))
        approved = self.client.post("/api/ai/approve", json={
            "approval_id": response.get_json()["approval_id"], "confirmed": True,
        }).get_json()
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["skill"]["content"], "Reference only")
        skills = self.client.get("/api/skills?workspace=my_workspace").get_json()["skills"]
        self.assertEqual(skills[0]["instructions"], "Review carefully")

    def test_dependency_detection_reports_safe_distribution_name(self):
        module = "pyra_missing_dependency_9f27"
        with open(os.path.join(self.temp.name, "my_workspace", "deps.py"), "w", encoding="utf-8") as handle:
            handle.write("import " + module + "\n")
        response = self.client.post("/api/dependencies", json={
            "workspace": "my_workspace", "name": "deps.py",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["missing"][0]["module"], module)

    def test_native_shims_are_not_reported_as_missing_imports(self):
        response = self.client.get("/api/imports?modules=pygame,tkinter,turtle")
        modules = response.get_json()["modules"]
        self.assertTrue(all(item["installed"] for item in modules.values()))
        completion = self.client.get("/api/complete?module=pygame").get_json()
        self.assertIn("Surface", completion["members"])

    def test_unicode_lint_spans_match_editor_columns(self):
        response = self.client.post("/api/lint", json={"code": 'print("😀", unknown)\n'})
        warnings = response.get_json()["errors"]
        unknown = next(item for item in warnings if item.get("text") == "unknown")
        self.assertEqual((unknown["col"], unknown["endCol"]), (12, 19))


if __name__ == "__main__":
    unittest.main()
