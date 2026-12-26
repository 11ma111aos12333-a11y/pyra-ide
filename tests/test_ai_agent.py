import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import pyra_ai


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class AIToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        with open(os.path.join(self.root, "x.py"), "w", encoding="utf-8") as handle:
            handle.write("print('x')\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_find_read_and_missing_file_is_explicit(self):
        found = pyra_ai.execute_tool(self.root, "find_file", {"name": "x.py"})
        self.assertTrue(found["exists"])
        self.assertIn("x.py", found["matches"])
        missing = pyra_ai.execute_tool(self.root, "read_file", {"path": "missing.py"})
        self.assertFalse(missing["exists"])
        self.assertEqual(missing["content"], "")

    def test_write_lint_search_and_delete(self):
        written = pyra_ai.execute_tool(self.root, "write_file", {"path": "new.py", "content": "value = 42\n"})
        self.assertTrue(written["written"])
        self.assertEqual(pyra_ai.execute_tool(self.root, "lint_file", {"path": "new.py"})["errors"], [])
        found = pyra_ai.execute_tool(self.root, "search_files", {"query": "42", "filename": "*.py"})
        self.assertEqual(found["matches"][0]["path"], "new.py")
        deleted = pyra_ai.execute_tool(self.root, "delete_file", {"path": "new.py"})
        self.assertTrue(deleted["deleted"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "new.py")))

    def test_paths_cannot_escape_or_use_hidden_files(self):
        for path in ("../outside.py", "/tmp/outside.py", ".git/config", "a/../../x.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                pyra_ai.resolve_path(self.root, path)
        outside = tempfile.NamedTemporaryFile(suffix=".py", delete=False)
        outside.close()
        try:
            link = os.path.join(self.root, "link.py")
            try:
                os.symlink(outside.name, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                pyra_ai.resolve_path(self.root, "link.py")
            inside = os.path.join(self.root, "inside.py")
            with open(inside, "w", encoding="utf-8") as handle:
                handle.write("print('inside')\n")
            os.unlink(link)
            os.symlink(inside, link)
            with self.assertRaises(ValueError):
                pyra_ai.execute_tool(self.root, "delete_file", {"path": "link.py"})
            self.assertTrue(os.path.exists(inside))
        finally:
            os.unlink(outside.name)

    def test_tool_schemas_and_write_size_are_valid(self):
        lint = next(d["function"] for d in pyra_ai.TOOL_DEFINITIONS if d["function"]["name"] == "lint_file")
        self.assertIs(lint["parameters"]["additionalProperties"], False)
        self.assertEqual(lint["parameters"]["required"], ["path"])
        with self.assertRaises(ValueError):
            pyra_ai.validate_tool(self.root, "write_file", {"path": "large.py", "content": "x" * (pyra_ai.MAX_FILE_BYTES + 1)})

    def test_package_validation_rejects_shell_and_urls(self):
        for value in ("requests; rm -rf /", "https://example.com/x", "--upgrade"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                pyra_ai.validate_tool(self.root, "install_package", {"packages": [value]})
        pyra_ai.validate_tool(self.root, "install_package", {"packages": ["requests>=2.0"]})

    def test_approval_is_bound_expiring_and_single_use(self):
        manager = pyra_ai.ApprovalManager(ttl=60)
        approval = manager.create("my_workspace", "delete_file", {"path": "x.py"})
        cancelled = manager.consume(approval, False)
        self.assertTrue(cancelled["cancelled"])
        self.assertIsNone(manager.consume(approval, True))
        approval = manager.create("my_workspace", "delete_file", {"path": "x.py"})
        confirmed = manager.consume(approval, True)
        self.assertTrue(confirmed["confirmed"])
        self.assertEqual(confirmed["item"]["args"]["path"], "x.py")
        self.assertIsNone(manager.consume(approval, True))
        expiring = pyra_ai.ApprovalManager(ttl=-1)
        approval = expiring.create("my_workspace", "run_file", {"path": "x.py"})
        self.assertIsNone(expiring.consume(approval, True))


class AIProviderTests(unittest.TestCase):
    def test_openai_compatible_providers_normalize_tool_calls(self):
        for provider in ("openai", "openrouter", "groq"):
            with self.subTest(provider=provider), mock.patch.object(pyra_ai, "_request_json") as request:
                request.return_value = {"choices": [{"message": {
                    "content": "سأقرأ الملف",
                    "tool_calls": [{"id": "call-1", "type": "function", "function": {
                        "name": "read_file", "arguments": '{"path":"x.py"}'}}]
                }}]}
                result = pyra_ai.call_provider(provider, "model-test", "secret-test",
                                               [{"role": "user", "content": "read x.py"}])
                self.assertEqual(result["tool_calls"][0]["name"], "read_file")
                self.assertEqual(result["tool_calls"][0]["arguments"], {"path": "x.py"})
                self.assertNotIn("secret-test", json.dumps(result, ensure_ascii=False))
                self.assertEqual(request.call_args.args[2]["Authorization"], "Bearer secret-test")
                self.assertIn("tools", request.call_args.args[1])

    def test_gemini_function_call_and_response_history(self):
        with mock.patch.object(pyra_ai, "_request_json") as request:
            request.return_value = {"candidates": [{"content": {"parts": [
                {"text": "تم"}, {"functionCall": {"id": "g-1", "name": "lint_file", "args": {"path": "x.py"}}}
            ]}}]}
            result = pyra_ai.call_provider("gemini", "gemini-test", "secret-test", [{"role": "user", "content": "lint"}])
            self.assertEqual(result["content"], "تم")
            self.assertEqual(result["tool_calls"][0]["id"], "g-1")
            payload = request.call_args.args[1]
            self.assertIn("system_instruction", payload)
            self.assertIn("functionDeclarations", payload["tools"][0])
            self.assertEqual(request.call_args.args[2]["x-goog-api-key"], "secret-test")

    def test_provider_network_errors_redact_credentials(self):
        import urllib.error
        with mock.patch.object(pyra_ai.urllib.request, "urlopen", side_effect=urllib.error.URLError("secret-test")):
            with self.assertRaises(pyra_ai.ProviderError) as caught:
                pyra_ai._request_json("https://example.invalid", {}, {"Authorization": "Bearer secret-test"})
            self.assertNotIn("secret-test", str(caught.exception))
            self.assertIn("[redacted]", str(caught.exception))

    def test_grok_responses_api_and_chat_fallback(self):
        with mock.patch.object(pyra_ai, "_request_json") as request:
            request.return_value = {"output": [
                {"type": "message", "content": [{"type": "output_text", "text": "hello"}]},
                {"type": "function_call", "call_id": "x-1", "name": "find_file", "arguments": '{"name":"x.py"}'}
            ]}
            result = pyra_ai.call_provider("grok", "grok-test", "secret-test", [{"role": "user", "content": "find"}])
            self.assertEqual(result["content"], "hello")
            self.assertEqual(result["tool_calls"][0]["name"], "find_file")
            self.assertIn("input", request.call_args.args[1])
        with mock.patch.object(pyra_ai, "_request_json") as request:
            request.side_effect = [pyra_ai.ProviderError("not found", 404), {"choices": [{"message": {"content": "fallback"}}]}]
            result = pyra_ai.call_provider("grok", "grok-test", "secret-test", [{"role": "user", "content": "hello"}])
            self.assertEqual(result["content"], "fallback")
            self.assertEqual(request.call_count, 2)

    def test_model_catalog_uses_key_filtered_endpoint_and_groups_prices(self):
        with mock.patch.object(pyra_ai, "_request_get_json", return_value={"data": [
            {"id": "free-model", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "paid-model", "pricing": {"prompt": "0.1", "completion": "0.2"}},
        ]}) as request:
            result = pyra_ai.fetch_models("openrouter", "secret-test")
        self.assertTrue(result["ok"])
        self.assertEqual(result["free"], ["free-model"])
        self.assertEqual(result["paid"], ["paid-model"])
        self.assertEqual(result["counts"]["total"], 2)
        self.assertIn("/models/user", request.call_args.args[0])
        self.assertEqual(request.call_args.args[1]["Authorization"], "Bearer secret-test")
        self.assertNotIn("secret-test", json.dumps(result, ensure_ascii=False))

    def test_model_catalog_follows_openai_pagination(self):
        def response(url, headers, timeout):
            if "after=" not in url:
                return {"data": [{"id": "one"}], "has_more": True, "last_id": "one"}
            self.assertIn("after=one", url)
            return {"data": [{"id": "two"}], "has_more": False}
        with mock.patch.object(pyra_ai, "_request_get_json", side_effect=response) as request:
            result = pyra_ai.fetch_models("openai", "secret-test")
        self.assertEqual([m["id"] for m in result["models"]], ["one", "two"])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(result["unclassified"], ["one", "two"])
        with mock.patch.object(pyra_ai, "_request_get_json", side_effect=response):
            declared = pyra_ai.fetch_models("openai", "secret-test", key_type="paid")
        self.assertEqual(declared["paid"], ["one", "two"])
        self.assertTrue(all(m["classificationSource"] == "key_type" for m in declared["models"]))

    def test_model_catalog_uses_gemini_pricing_and_chat_capability(self):
        catalog = {"models": [
            {"name": "models/gemini-helium", "baseModelId": "gemini-helium",
             "displayName": "Helium", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-embedding-001", "baseModelId": "gemini-embedding-001",
             "supportedGenerationMethods": ["embedContent"]},
        ]}
        pricing = """## Helium
_[`gemini-helium`]_
| Feature | Free Tier | Paid Tier |
| Input price | Free of charge | $1.50 |
| Output price | Free of charge | $7.50 |
## Embedding
_[`gemini-embedding-001`]_
| Feature | Free Tier | Paid Tier |
| Input price | Free of charge | $0.15 |
"""
        with mock.patch.object(pyra_ai, "_request_get_json", return_value=catalog), \
             mock.patch.object(pyra_ai, "_request_get", return_value=pricing) as docs:
            result = pyra_ai.fetch_models("gemini", "secret-test")
        self.assertEqual(result["free"], ["gemini-helium", "gemini-embedding-001"])
        self.assertEqual(result["paid"], [])
        self.assertIs(result["models"][1]["supportsChat"], False)
        self.assertEqual(docs.call_args.args[0], pyra_ai.GEMINI_PRICING_URL)

    def test_model_catalog_uses_groq_explicit_prices_not_rate_limits(self):
        catalog = {"data": [
            {"id": "openai/gpt-oss-120b"},
            {"id": "meta-models/muse-spark-open"},
            {"id": "example/free-model"},
        ]}
        models = """| MODEL ID | PRICE |
| OpenAI GPT OSS 120B<br>openai/gpt-oss-120b | $0.33 input |
| Muse Spark Open Enterprise<br>meta-models/muse-spark-open | Contact Sales |
| Free model<br>example/free-model | $0.00 input |
"""
        with mock.patch.object(pyra_ai, "_request_get_json", return_value=catalog), \
             mock.patch.object(pyra_ai, "_request_get", return_value=models) as docs:
            result = pyra_ai.fetch_models("groq", "secret-test")
        self.assertEqual(result["free"], ["example/free-model"])
        self.assertEqual(result["paid"], ["openai/gpt-oss-120b", "meta-models/muse-spark-open"])
        docs.assert_called_once_with(pyra_ai.GROQ_MODELS_URL, timeout=20)

    def test_model_catalog_validates_key_and_propagates_provider_errors(self):
        with self.assertRaises(ValueError):
            pyra_ai.fetch_models("openai", "")
        with mock.patch.object(pyra_ai, "_request_get_json",
                               side_effect=pyra_ai.ProviderError("bad secret-test", 401)):
            with self.assertRaises(pyra_ai.ProviderError) as caught:
                pyra_ai.fetch_models("openai", "secret-test")
            self.assertEqual(caught.exception.status, 401)


class DesktopAIEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_root = __import__("server").WORKSPACES_DIR
        self.server = __import__("server")
        self.server.WORKSPACES_DIR = self.temp.name
        self.server.AI_APPROVALS.cancel_all()
        self.client = self.server.app.test_client()
        os.makedirs(os.path.join(self.temp.name, "my_workspace"), exist_ok=True)
        with open(os.path.join(self.temp.name, "my_workspace", "x.py"), "w", encoding="utf-8") as handle:
            handle.write("print('x')\n")

    def tearDown(self):
        self.server.AI_APPROVALS.cancel_all()
        self.server.WORKSPACES_DIR = self.old_root
        self.temp.cleanup()

    def test_sensitive_write_requires_approval_and_cannot_replay(self):
        response = self.client.post("/api/ai/tool", json={"workspace": "my_workspace", "tool": "write_file",
                                                           "args": {"path": "made.py", "content": "print(1)"}})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["approval_required"])
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "my_workspace", "made.py")))
        denied = self.client.post("/api/ai/approve", json={"approval_id": data["approval_id"], "confirmed": False})
        self.assertTrue(denied.get_json()["cancelled"])
        self.assertFalse(os.path.exists(os.path.join(self.temp.name, "my_workspace", "made.py")))

        response = self.client.post("/api/ai/tool", json={"workspace": "my_workspace", "tool": "write_file",
                                                           "args": {"path": "made.py", "content": "print(1)"}})
        approval = response.get_json()["approval_id"]
        approved = self.client.post("/api/ai/approve", json={"approval_id": approval, "confirmed": True})
        self.assertTrue(approved.get_json()["written"])
        self.assertTrue(os.path.exists(os.path.join(self.temp.name, "my_workspace", "made.py")))
        replay = self.client.post("/api/ai/approve", json={"approval_id": approval, "confirmed": True})
        self.assertEqual(replay.status_code, 400)

    def test_every_sensitive_tool_waits_for_confirmation(self):
        cases = [
            ("delete_file", {"path": "x.py"}),
            ("run_file", {"path": "x.py"}),
            ("install_package", {"packages": ["requests"]}),
            ("uninstall_package", {"name": "requests"}),
        ]
        with mock.patch.object(self.server, "_ai_execute", return_value={"ok": True}) as execute:
            for tool, args in cases:
                with self.subTest(tool=tool):
                    response = self.client.post("/api/ai/tool", json={"workspace": "my_workspace", "tool": tool, "args": args})
                    data = response.get_json()
                    self.assertTrue(data["approval_required"])
                    execute.assert_not_called()
                    self.client.post("/api/ai/approve", json={"approval_id": data["approval_id"], "confirmed": False})
                    execute.assert_not_called()
            # A confirmed approval executes the exact bound operation once.
            response = self.client.post("/api/ai/tool", json={"workspace": "my_workspace", "tool": "install_package", "args": {"packages": ["requests"]}})
            approval = response.get_json()["approval_id"]
            self.client.post("/api/ai/approve", json={"approval_id": approval, "confirmed": True})
            execute.assert_called_once_with("my_workspace", "install_package", {"packages": ["requests"]})

    def test_models_endpoint_passes_key_once_and_never_returns_it(self):
        result = {"ok": True, "provider": "openrouter", "models": [], "free": [], "paid": []}
        with mock.patch.object(self.server.pyra_ai, "fetch_models", return_value=result) as fetch:
            response = self.client.post("/api/ai/models", json={
                "provider": "openrouter", "apiKey": "secret-test", "keyType": "free"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("secret-test", response.get_data(as_text=True))
        fetch.assert_called_once_with("openrouter", "secret-test", "free")

    def test_models_endpoint_integrates_catalog_and_groups_response(self):
        catalog = {"data": [
            {"id": "vendor/free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "vendor/paid", "pricing": {"prompt": "1", "completion": "2"}},
        ]}
        with mock.patch.object(self.server.pyra_ai, "_request_get_json", return_value=catalog) as request:
            response = self.client.post("/api/ai/models", json={
                "provider": "openrouter", "apiKey": "secret-test"})
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["free"], ["vendor/free"])
        self.assertEqual(body["paid"], ["vendor/paid"])
        self.assertIn("/models/user", request.call_args.args[0])
        self.assertNotIn("secret-test", response.get_data(as_text=True))

    def test_models_endpoint_redacts_provider_error(self):
        with mock.patch.object(self.server.pyra_ai, "fetch_models",
                               side_effect=pyra_ai.ProviderError("bad secret-test", 401)):
            response = self.client.post("/api/ai/models", json={
                "provider": "openrouter", "apiKey": "secret-test"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["providerStatus"], 401)
        self.assertNotIn("secret-test", response.get_data(as_text=True))
        self.assertIn("[redacted]", response.get_json()["error"])

    def test_chat_uses_mock_and_does_not_return_key(self):
        with mock.patch.object(self.server.pyra_ai, "call_provider", return_value={"role": "assistant", "content": "ok", "tool_calls": []}) as call:
            response = self.client.post("/api/ai/chat", json={"provider": "openai", "model": "m", "apiKey": "secret-test",
                                                               "workspace": "my_workspace", "messages": [{"role": "user", "content": "hello"}]})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("secret-test", response.get_data(as_text=True))
            self.assertEqual(call.call_args.args[2], "secret-test")


class AIAssetTests(unittest.TestCase):
    def test_desktop_and_embedded_assets_are_synchronized(self):
        for name in ("ai.js", "ai.css"):
            with self.subTest(asset=name):
                with open(os.path.join(ROOT, "static", name), encoding="utf-8") as handle:
                    desktop = handle.read()
                with open(os.path.join(ROOT, "android", "embedded", "web", name), encoding="utf-8") as handle:
                    embedded = handle.read()
                self.assertEqual(desktop, embedded)
        for name in ("index.html",):
            with open(os.path.join(ROOT, "static", name), encoding="utf-8") as handle:
                desktop = handle.read()
            with open(os.path.join(ROOT, "android", "embedded", "web", name), encoding="utf-8") as handle:
                embedded = handle.read()
            for marker in ('id="btnAI"', 'id="aiSettingsCard"', '/static/ai.js', '/static/ai.css'):
                self.assertIn(marker, desktop)
                self.assertIn(marker, embedded)
            with open(os.path.join(ROOT, "static", "ai.js"), encoding="utf-8") as handle:
                script = handle.read()
            for marker in ('data-ai-fetch-models', 'جلب المودلات', '/api/ai/models', 'مجانية', 'مدفوعة'):
                self.assertIn(marker, script)


class AndroidAIEndpointTests(unittest.TestCase):
    def setUp(self):
        import importlib
        import atexit
        import shutil
        # Keep the embedded module's TMP_DIR alive for later test modules;
        # clean it at interpreter exit, after their atexit callbacks.
        self.data_temp = tempfile.mkdtemp(prefix="pyra-ai-test-")
        atexit.register(shutil.rmtree, self.data_temp, ignore_errors=True)
        previous_data_dir = os.environ.get("PYRA_DATA_DIR")
        previous_tempdir = tempfile.tempdir
        temp_vars = ("TMPDIR", "TEMP", "TMP", "XDG_CACHE_HOME")
        previous_temp_vars = {name: os.environ.get(name) for name in temp_vars}
        os.environ["PYRA_DATA_DIR"] = self.data_temp
        embedded = os.path.join(ROOT, "android", "embedded")
        if embedded not in sys.path:
            sys.path.insert(0, embedded)
        try:
            self.android = importlib.import_module("pyra_server")
        finally:
            tempfile.tempdir = previous_tempdir
            if previous_data_dir is None:
                os.environ.pop("PYRA_DATA_DIR", None)
            else:
                os.environ["PYRA_DATA_DIR"] = previous_data_dir
            for name, value in previous_temp_vars.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        self.temp = tempfile.TemporaryDirectory()
        with open(os.path.join(self.temp.name, "x.py"), "w", encoding="utf-8") as handle:
            handle.write("print('x')\n")
        self.android.AI_APPROVALS.cancel_all()

    def tearDown(self):
        self.android.AI_APPROVALS.cancel_all()
        self.temp.cleanup()

    def test_android_approval_gate_and_exact_execution(self):
        with mock.patch.object(self.android, "_ai_root", return_value=self.temp.name), \
             mock.patch.object(self.android, "_ai_execute", return_value={"ok": True}) as execute:
            payload, status = self.android._ai_tool_payload({"workspace": "my_workspace", "tool": "write_file",
                                                               "args": {"path": "android.py", "content": "print(1)"}})
            self.assertEqual(status, 200)
            self.assertTrue(payload["approval_required"])
            execute.assert_not_called()
            payload, status = self.android._ai_approve_payload({"approval_id": payload["approval_id"], "confirmed": True})
            self.assertEqual(status, 200)
            execute.assert_called_once_with("my_workspace", "write_file", {"path": "android.py", "content": "print(1)"})

    def test_android_models_payload_uses_shared_catalog(self):
        result = {"ok": True, "provider": "groq", "models": [], "free": [], "paid": []}
        with mock.patch.object(self.android.pyra_ai, "fetch_models", return_value=result) as fetch:
            payload, status = self.android._ai_models_payload({
                "provider": "groq", "apiKey": "secret-test", "keyType": "paid"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertNotIn("secret-test", json.dumps(payload))
        fetch.assert_called_once_with("groq", "secret-test", "paid")

    def test_android_models_payload_preserves_provider_status_and_redacts_key(self):
        with mock.patch.object(self.android.pyra_ai, "fetch_models",
                               side_effect=pyra_ai.ProviderError("bad secret-test", 401)):
            payload, status = self.android._ai_models_payload({
                "provider": "openrouter", "apiKey": "secret-test"})
        self.assertEqual(status, 502)
        self.assertEqual(payload["providerStatus"], 401)
        self.assertNotIn("secret-test", json.dumps(payload))
        self.assertIn("[redacted]", payload["error"])


if __name__ == "__main__":
    unittest.main()
