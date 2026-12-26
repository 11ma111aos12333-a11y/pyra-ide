"""Shared, dependency-free AI agent support for the desktop and Android PyMo servers.

The API key is used only in memory for a provider request.  It is never written to
this module, a log, or a conversation.  File tools are confined to the selected
workspace; sensitive tools are gated by ApprovalManager before their handler runs.
"""

import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


PROVIDERS = {
    "openrouter": {
        "name": "OpenRouter",
        "kind": "openai",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "default_model": "openai/gpt-4o-mini",
        "key_url": "https://openrouter.ai/settings/keys",
        "docs_url": "https://openrouter.ai/docs/guides/features/compatibility",
    },
    "gemini": {
        "name": "Gemini",
        "kind": "gemini",
        "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "api_key_header": "x-goog-api-key",
        "default_model": "gemini-helium",
        "key_url": "https://aistudio.google.com/apikey",
        "docs_url": "https://ai.google.dev/gemini-api/docs/generate-content/get-started",
    },
    "openai": {
        "name": "OpenAI",
        "kind": "openai",
        "url": "https://api.openai.com/v1/chat/completions",
        "default_model": "gpt-4o-mini",
        "key_url": "https://platform.openai.com/api-keys",
        "docs_url": "https://platform.openai.com/docs/api-reference/chat/create",
    },
    "groq": {
        "name": "Groq",
        "kind": "openai",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "default_model": "openai/gpt-oss-120b",
        "key_url": "https://console.groq.com/keys",
        "docs_url": "https://console.groq.com/docs/quickstart",
    },
    "grok": {
        "name": "Grok (xAI)",
        "kind": "xai",
        "url": "https://api.grok.com/v1/responses",
        "chat_url": "https://api.x.ai/v1/chat/completions",
        "default_model": "grok-4.7",
        "key_url": "https://console.x.ai/team/default/api-keys",
        "docs_url": "https://docs.x.ai/developers/quickstart",
    },
}


SYSTEM_PROMPT = """أنت PyMo AI، وكيل برمجة متكامل داخل محرر PyMo. دورك هو خبير Python
عملي ودقيق، وتتحدث بالعربية عندما يكتب المستخدم بالعربية. لا تتظاهر بأنك نفذت
أمرًا أو قرأت ملفًا أو أصلحت خطأً قبل أن تعيد الأداة نتيجتها الحقيقية.

قواعد أساسية:
1. استعمل أدوات المشروع قبل الإجابة عن أسئلة تتعلق بملفاته أو أخطائه. ابحث عن
   الملف، ثم اقرأه، وأخبر المستخدم صراحة إن كان موجودًا أم غير موجود.
2. عند إصلاح كود، اقرأ الملف وأخطاء lint أو التشغيل أولًا. لا تخمّن سطرًا أو
   مكتبة أو دالة غير موجودة. إذا لم تجد دليلًا كافيًا، اذكر عدم اليقين واطلب
   معلومات إضافية بدل اختراع ملفات أو APIs أو رسائل خطأ.
3. عند إنشاء برنامج أو ملف، أعطِ المسار والمحتوى كاملًا في أداة write_file،
   وعرض معاينة الكود في الواجهة. لا تكتب ملفًا قبل موافقة المستخدم على العملية
   الحساسة. راجع الصياغة بـ lint_file بعد الكتابة إن أمكن.
4. لا تستعمل delete_file أو install_package أو uninstall_package أو run_file أو
   write_file إلا عند طلب المستخدم الواضح، وبعد ظهور الموافقة الصريحة. اذكر
   العملية والمسار أو الحزمة بالضبط في طلب الموافقة.
5. لا تنفذ shell عامًا ولا تقرأ ملفات خارج المشروع المحدد. لا تطلب مفتاح API
   في المحادثة؛ المفتاح يُدخل في إعدادات المزود ويُحفظ محليًا على الجهاز فقط.
6. إذا فشلت أداة، اقرأ الخطأ وأصلح السبب أو اشرح للمستخدم ما يحتاج إليه.
   لا تعِد بأن الإصلاح اكتمل قبل فحص النتيجة.
7. أجِب بإيجاز ووضوح، واذكر الملفات التي عدّلتها ونتائج الفحص والتشغيل الفعلية.
"""


# OpenAI-shaped schemas are converted to Gemini and Responses formats below.
TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "find_file",
            "description": "Find a file by exact relative path or basename in the selected project; report whether it exists.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "For example x.py"}},
                "required": ["name"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search text inside project files, optionally restricted by filename.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "filename": {"type": "string", "description": "Optional glob such as *.py"},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List text files in the selected project without reading their contents.",
            "parameters": {
                "type": "object",
                "properties": {"directory": {"type": "string", "description": "Optional safe relative directory"}},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a project file and report exists=false when it is missing.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or replace a project file. Requires explicit user approval and shows a code preview.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
        "name": "delete_file",
        "description": "Delete one project file. Requires explicit user approval.",
        "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lint_file",
            "description": "Check Python syntax in a project file without executing it.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_file",
            "description": "Run a Python project file with a timeout. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "install_package",
            "description": "Install or upgrade Python packages. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"packages": {"type": "array", "items": {"type": "string"}}},
                "required": ["packages"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {"name": "uninstall_package", "description": "Uninstall a Python package. Requires explicit user approval.",
                     "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                                    "required": ["name"], "additionalProperties": False}},
    },
]


SENSITIVE_TOOLS = {"write_file", "delete_file", "run_file", "install_package", "uninstall_package"}
SAFE_EXTENSIONS = {".py", ".txt", ".json", ".md", ".csv", ".html", ".css", ".js", ".svg",
                   ".yaml", ".yml", ".toml", ".ini", ".cfg"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "sitepkg", "node_modules", ".mypy_cache"}
MAX_FILE_BYTES = 2 * 1024 * 1024
PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,98}(?:\[[A-Za-z0-9,._-]+\])?"
                        r"(?:(?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9.*+!-]{1,40})?$")


class ProviderError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class ApprovalManager:
    """One-time, expiring approvals bound to the exact tool arguments."""

    def __init__(self, ttl=300, max_items=24):
        self.ttl = ttl
        self.max_items = max_items
        self._items = {}
        self._lock = threading.Lock()

    def create(self, workspace, tool, args):
        canonical = json.dumps({"workspace": workspace, "tool": tool, "args": args},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._lock:
            now = time.time()
            for key in [k for k, v in self._items.items() if now - v["created"] > self.ttl]:
                self._items.pop(key, None)
            if len(self._items) >= self.max_items:
                oldest = min(self._items, key=lambda k: self._items[k]["created"])
                self._items.pop(oldest, None)
            approval_id = secrets.token_urlsafe(24)
            self._items[approval_id] = {"workspace": workspace, "tool": tool,
                                        "args": args, "canonical": canonical, "created": now}
            return approval_id

    def consume(self, approval_id, confirmed):
        with self._lock:
            item = self._items.pop(str(approval_id or ""), None)
            if not item or time.time() - item["created"] > self.ttl:
                return None
            if not confirmed:
                return {"cancelled": True, "item": item}
            return {"confirmed": True, "item": item}

    def cancel_all(self):
        with self._lock:
            self._items.clear()


def operation_description(tool, args):
    args = args if isinstance(args, dict) else {}
    if tool == "write_file":
        return "إنشاء أو استبدال الملف «%s» داخل المشروع" % args.get("path", "")
    if tool == "delete_file":
        return "حذف الملف «%s» نهائيًا" % args.get("path", "")
    if tool == "run_file":
        return "تشغيل الملف «%s» Python بمهلة زمنية" % args.get("path", "")
    if tool == "install_package":
        packages = args.get("packages") or []
        if isinstance(packages, str):
            packages = [packages]
        return "تثبيت أو ترقية الحزم: %s" % "، ".join(map(str, packages))
    if tool == "uninstall_package":
        return "إلغاء تثبيت الحزمة «%s»" % args.get("name", "")
    return "تنفيذ أداة %s" % tool


def _rel_path(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("اسم الملف غير صالح")
    value = value.strip().replace("\\", "/")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ValueError("لا يُسمح بالمسارات المطلقة")
    parts = value.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        raise ValueError("مسار غير مسموح داخل المشروع")
    if len(parts) > 8 or any(len(p) > 120 for p in parts):
        raise ValueError("مسار طويل جدًا")
    return "/".join(parts)


def resolve_path(root, relative):
    root = os.path.realpath(root)
    rel = _rel_path(relative)
    current = root
    for part in rel.split("/"):
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise ValueError("الروابط الرمزية غير مسموحة داخل أدوات المشروع")
    candidate = os.path.realpath(os.path.join(root, *rel.split("/")))
    try:
        inside = os.path.commonpath([root, candidate]) == root
    except ValueError:
        inside = False
    if not inside or candidate == root:
        raise ValueError("المسار خارج مجلد المشروع")
    return candidate, rel


def _read_text(path):
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise ValueError("الملف كبير جدًا للقراءة")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    if "\x00" in text:
        raise ValueError("الملف ليس نصيًا")
    return text


def _walk_files(root, directory=""):
    base = os.path.realpath(os.path.join(root, directory)) if directory else os.path.realpath(root)
    if os.path.commonpath([os.path.realpath(root), base]) != os.path.realpath(root):
        raise ValueError("مسار غير مسموح")
    for current, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = os.path.join(current, name)
            try:
                if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > MAX_FILE_BYTES:
                    continue
                yield os.path.relpath(path, root).replace(os.sep, "/")
            except OSError:
                continue


def _packages(value):
    if isinstance(value, str):
        value = re.split(r"[,\s]+", value.strip())
    if not isinstance(value, (list, tuple)):
        raise ValueError("أسماء الحزم غير صالحة")
    result = []
    for item in value[:15]:
        name = str(item).strip()
        if not name:
            continue
        if not PACKAGE_RE.fullmatch(name):
            raise ValueError("اسم حزمة غير صالح: %s" % name)
        result.append(name)
    if not result:
        raise ValueError("أدخل حزمة واحدة على الأقل")
    return result


def validate_tool(root, tool, args):
    if tool not in {d["function"]["name"] for d in TOOL_DEFINITIONS}:
        raise ValueError("أداة غير معروفة")
    if not isinstance(args, dict):
        raise ValueError("معاملات الأداة يجب أن تكون كائنًا")
    if tool in {"find_file", "read_file", "write_file", "delete_file", "lint_file", "run_file"}:
        key = "name" if tool == "find_file" else "path"
        if not isinstance(args.get(key), str):
            raise ValueError("اسم الملف مطلوب")
        resolve_path(root, args[key])
        if tool in {"write_file", "run_file"} and os.path.splitext(args[key])[1].lower() not in SAFE_EXTENSIONS:
            raise ValueError("امتداد الملف غير مسموح")
        if tool == "write_file" and not isinstance(args.get("content"), str):
            raise ValueError("محتوى الملف مطلوب")
        if tool == "write_file" and len(args["content"].encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("محتوى الملف كبير جدًا")
        if tool == "run_file" and not args[key].lower().endswith(".py"):
            raise ValueError("يمكن تشغيل ملفات Python فقط")
        if tool in {"read_file", "lint_file", "run_file", "delete_file"} and not os.path.isfile(resolve_path(root, args[key])[0]):
            # Missing files are valid read results; other tools report a clear error.
            if tool != "read_file":
                raise ValueError("الملف غير موجود")
    if tool == "search_files":
        if not isinstance(args.get("query"), str) or not args["query"].strip():
            raise ValueError("نص البحث مطلوب")
        if args.get("filename") is not None and not isinstance(args.get("filename"), str):
            raise ValueError("اسم الملف غير صالح")
    if tool == "list_files" and args.get("directory") not in (None, ""):
        resolve_path(root, args["directory"])
    if tool == "install_package":
        _packages(args.get("packages"))
    if tool == "uninstall_package":
        _packages([args.get("name", "")])
    return args


def execute_tool(root, tool, args, handlers=None):
    """Execute a validated tool. handlers are server-specific run/pip adapters."""
    args = validate_tool(root, tool, args)
    handlers = handlers or {}
    if tool == "find_file":
        name = _rel_path(args["name"])
        direct = resolve_path(root, name)[0]
        matches = []
        if os.path.isfile(direct):
            matches.append(name)
        if "/" not in name:
            for rel in _walk_files(root):
                if os.path.basename(rel) == name and rel not in matches:
                    matches.append(rel)
        return {"ok": True, "exists": bool(matches), "name": name, "matches": matches[:100]}
    if tool == "list_files":
        directory = args.get("directory") or ""
        files = list(_walk_files(root, directory))[:300]
        return {"ok": True, "files": files, "count": len(files)}
    if tool == "search_files":
        query = args["query"]
        pattern = args.get("filename") or "*"
        import fnmatch
        matches = []
        for rel in _walk_files(root):
            if not fnmatch.fnmatch(os.path.basename(rel), pattern) and not fnmatch.fnmatch(rel, pattern):
                continue
            try:
                text = _read_text(os.path.join(root, *rel.split("/")))
            except (OSError, ValueError):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if query.lower() in line.lower():
                    matches.append({"path": rel, "line": number, "text": line.strip()[:300]})
                    if len(matches) >= 60:
                        return {"ok": True, "matches": matches, "truncated": True}
        return {"ok": True, "matches": matches, "count": len(matches)}
    if tool == "read_file":
        path, rel = resolve_path(root, args["path"])
        if not os.path.isfile(path):
            return {"ok": True, "exists": False, "path": rel, "content": ""}
        return {"ok": True, "exists": True, "path": rel, "content": _read_text(path)}
    if tool == "write_file":
        path, rel = resolve_path(root, args["path"])
        if os.path.isdir(path):
            raise ValueError("المسار مجلد وليس ملفًا")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(args["content"])
        return {"ok": True, "written": True, "path": rel, "content": args["content"]}
    if tool == "delete_file":
        path, rel = resolve_path(root, args["path"])
        if not os.path.isfile(path):
            return {"ok": True, "deleted": False, "path": rel, "exists": False}
        os.remove(path)
        return {"ok": True, "deleted": True, "path": rel}
    if tool == "lint_file":
        path, rel = resolve_path(root, args["path"])
        if not os.path.isfile(path):
            return {"ok": True, "exists": False, "path": rel, "errors": []}
        if not rel.lower().endswith(".py"):
            return {"ok": True, "errors": [], "message": "فحص Python فقط لملفات .py"}
        try:
            compile(_read_text(path), path, "exec")
            return {"ok": True, "exists": True, "path": rel, "errors": []}
        except SyntaxError as exc:
            return {"ok": True, "exists": True, "path": rel, "errors": [{
                "line": max(0, (exc.lineno or 1) - 1), "col": max(0, (exc.offset or 1) - 1),
                "msg": exc.msg or "خطأ في الصياغة", "text": (exc.text or "").rstrip(),
            }]}
        except (ValueError, OverflowError) as exc:
            return {"ok": True, "errors": [{"line": 0, "col": 0, "msg": str(exc), "text": ""}]}
    if tool in handlers:
        return handlers[tool](args)
    if tool in SENSITIVE_TOOLS:
        raise ValueError("هذه الأداة تتطلب موفّر تشغيل/حزم خاص بالخادم")
    raise ValueError("أداة غير معروفة")


def project_snapshot(root, limit=120):
    try:
        return [{"path": rel} for rel in list(_walk_files(os.path.realpath(root)))[:limit]]
    except Exception:
        return []


def provider_public_config():
    return [{"id": key, "name": value["name"], "default_model": value["default_model"],
             "key_url": value["key_url"], "docs_url": value["docs_url"]}
            for key, value in PROVIDERS.items()]


def _content_text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, str):
                out.append(part)
            elif isinstance(part, dict):
                out.append(str(part.get("text") or part.get("content") or ""))
        return "".join(out)
    return str(content)


def _call_arguments(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except Exception:
            return value
    return value if value is not None else {}


def _normalise_call(call, index=0):
    if not isinstance(call, dict):
        return None
    function = call.get("function") if isinstance(call.get("function"), dict) else call
    name = function.get("name")
    if not name:
        return None
    args = _call_arguments(function.get("arguments", function.get("args", {})))
    call_id = str(call.get("id") or function.get("id") or ("call_%d" % index))
    return {"id": call_id, "name": str(name), "arguments": args}


def _openai_messages(system, messages):
    result = [{"role": "system", "content": system}]
    for message in messages[:80]:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = _content_text(message.get("content"))
        if role == "user":
            result.append({"role": "user", "content": content})
        elif role == "assistant":
            item = {"role": "assistant", "content": content or None}
            calls = []
            for call in message.get("tool_calls") or []:
                normal = _normalise_call(call)
                if normal:
                    args = normal["arguments"]
                    if not isinstance(args, str):
                        args = json.dumps(args, ensure_ascii=False)
                    calls.append({"id": normal["id"], "type": "function",
                                  "function": {"name": normal["name"], "arguments": args}})
            if calls:
                item["tool_calls"] = calls
            result.append(item)
        elif role == "tool":
            result.append({"role": "tool", "tool_call_id": str(message.get("tool_call_id") or ""),
                           "name": str(message.get("name") or ""), "content": content})
    return result


def _openai_response(data):
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("لم يعِد المزود اختيارًا")
    message = choices[0].get("message") or {}
    calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        normal = _normalise_call(call, index)
        if normal:
            calls.append(normal)
    return {"role": "assistant", "content": _content_text(message.get("content")), "tool_calls": calls}


def _gemini_messages(system, messages):
    # The system prompt is sent separately as system_instruction.
    contents = []
    index = 0
    while index < len(messages[:80]):
        message = messages[index]
        if not isinstance(message, dict):
            index += 1
            continue
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            parts = []
            text = _content_text(message.get("content"))
            if text:
                parts.append({"text": text})
            calls = []
            for call in message.get("tool_calls") or []:
                normal = _normalise_call(call)
                if normal:
                    call_part = {"name": normal["name"], "args": normal["arguments"]}
                    if not isinstance(call_part["args"], dict):
                        try:
                            call_part["args"] = json.loads(call_part["args"])
                        except Exception:
                            call_part["args"] = {"value": call_part["args"]}
                    if normal["id"]:
                        call_part["id"] = normal["id"]
                    parts.append({"functionCall": call_part})
                    calls.append(normal)
            contents.append({"role": "model", "parts": parts})
            responses = []
            for tool_message in messages[index + 1:index + 1 + len(calls)]:
                if not isinstance(tool_message, dict) or tool_message.get("role") != "tool":
                    continue
                response = _call_arguments(tool_message.get("content"))
                if not isinstance(response, dict):
                    response = {"result": response}
                part = {"functionResponse": {"name": str(tool_message.get("name") or calls[len(responses)]["name"]),
                                               "response": response}}
                if tool_message.get("tool_call_id"):
                    part["functionResponse"]["id"] = str(tool_message["tool_call_id"])
                responses.append(part)
            if responses:
                contents.append({"role": "user", "parts": responses})
                index += len(calls)
        elif role == "user":
            contents.append({"role": "user", "parts": [{"text": _content_text(message.get("content"))}]})
        elif role == "assistant":
            contents.append({"role": "model", "parts": [{"text": _content_text(message.get("content"))}]})
        elif role == "tool":
            response = _call_arguments(message.get("content"))
            if not isinstance(response, dict):
                response = {"result": response}
            contents.append({"role": "user", "parts": [{"functionResponse": {
                "name": str(message.get("name") or ""), "response": response,
                "id": str(message.get("tool_call_id") or ""),
            }}]})
        index += 1
    return contents


def _gemini_response(data):
    candidates = data.get("candidates") or []
    if not candidates:
        if data.get("promptFeedback", {}).get("blockReason"):
            raise ProviderError("حجب الطلب: %s" % data["promptFeedback"]["blockReason"])
        raise ProviderError("لم يعِد Gemini بمحتوى")
    parts = candidates[0].get("content", {}).get("parts") or []
    text = []
    calls = []
    for index, part in enumerate(parts):
        if isinstance(part, dict) and part.get("text"):
            text.append(part["text"])
        if isinstance(part, dict) and part.get("functionCall"):
            call = part["functionCall"]
            normal = _normalise_call({"id": call.get("id"), "function": {
                "name": call.get("name"), "arguments": call.get("args", {})}}, index)
            if normal:
                calls.append(normal)
    return {"role": "assistant", "content": "".join(text), "tool_calls": calls}


def _xai_input(system, messages):
    result = [{"role": "system", "content": system}]
    for message in messages[:80]:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "user":
            result.append({"role": "user", "content": _content_text(message.get("content"))})
        elif role == "assistant":
            if _content_text(message.get("content")):
                result.append({"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": _content_text(message.get("content"))}]})
            for call in message.get("tool_calls") or []:
                normal = _normalise_call(call)
                if normal:
                    args = normal["arguments"]
                    if not isinstance(args, str):
                        args = json.dumps(args, ensure_ascii=False)
                    result.append({"type": "function_call", "call_id": normal["id"],
                                   "name": normal["name"], "arguments": args})
        elif role == "tool":
            result.append({"type": "function_call_output", "call_id": str(message.get("tool_call_id") or ""),
                           "output": _content_text(message.get("content"))})
    return result


def _xai_response(data):
    output = data.get("output") or []
    text = []
    calls = []
    for index, item in enumerate(output):
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("text"):
                    text.append(part["text"])
        elif item.get("type") == "function_call":
            normal = _normalise_call({"id": item.get("call_id"), "function": {
                "name": item.get("name"), "arguments": item.get("arguments", {})}}, index)
            if normal:
                calls.append(normal)
    # Some compatible deployments still return a Chat Completion object.
    if not output and data.get("choices"):
        return _openai_response(data)
    return {"role": "assistant", "content": "".join(text), "tool_calls": calls}


def _request_json(url, payload, headers, timeout=45):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers=dict(headers, **{"Content-Type": "application/json"}))
    authorization = str(headers.get("Authorization") or "")
    secret = authorization[7:] if authorization.startswith("Bearer ") else str(headers.get("x-goog-api-key") or "")

    def safe_message(value):
        text = str(value or "فشل طلب المزود")
        return text.replace(secret, "[redacted]") if secret else text

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
            message = data.get("error", {}).get("message") if isinstance(data.get("error"), dict) else data.get("error")
        except Exception:
            message = raw.decode("utf-8", errors="replace")
        raise ProviderError(safe_message(message), exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(safe_message("تعذّر الاتصال بالمزود: %s" % exc), 0)
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        raise ProviderError("استجابة المزود ليست JSON صالحًا")


def _openai_call(url, model, api_key, system, messages, timeout):
    payload = {"model": model, "messages": _openai_messages(system, messages), "tools": TOOL_DEFINITIONS,
               "tool_choice": "auto"}
    data = _request_json(url, payload, {"Authorization": "Bearer " + api_key}, timeout)
    return _openai_response(data)


def _gemini_call(model, api_key, system, messages, timeout):
    url = PROVIDERS["gemini"]["url"].format(model=urllib.parse.quote(model, safe=""))
    payload = {"contents": _gemini_messages(system, messages),
               "system_instruction": {"parts": [{"text": system}]},
               "tools": [{"functionDeclarations": [dict(d["function"]) for d in TOOL_DEFINITIONS]}]}
    data = _request_json(url, payload, {PROVIDERS["gemini"]["api_key_header"]: api_key}, timeout)
    return _gemini_response(data)


def call_provider(provider, model, api_key, messages, system_extra="", timeout=45):
    """Call a provider and return one normalized assistant message.

    No provider key is included in the returned value or in exception messages.
    """
    if provider not in PROVIDERS:
        raise ValueError("مزود غير معروف")
    model = str(model or "").strip()
    api_key = str(api_key or "").strip()
    if not model or not api_key:
        raise ValueError("اختر النموذج وأدخل مفتاح API")
    if len(api_key) > 4096 or len(model) > 200:
        raise ValueError("إعدادات المزود غير صالحة")
    messages = messages if isinstance(messages, list) else []
    system = SYSTEM_PROMPT + (("\n\n" + str(system_extra)) if system_extra else "")
    config = PROVIDERS[provider]
    if config["kind"] == "gemini":
        return _gemini_call(model, api_key, system, messages, timeout)
    if config["kind"] == "xai":
        payload = {"model": model, "input": _xai_input(system, messages),
                   "tools": [{"type": "function", "name": d["function"]["name"],
                              "description": d["function"]["description"],
                              "parameters": d["function"]["parameters"]} for d in TOOL_DEFINITIONS],
                   "tool_choice": "auto"}
        try:
            data = _request_json(config["url"], payload,
                                 {"Authorization": "Bearer " + api_key}, timeout)
            return _xai_response(data)
        except ProviderError as exc:
            # Older xAI accounts/models expose Chat Completions instead of Responses.
            if exc.status not in (400, 404, 405):
                raise
            return _openai_call(config["chat_url"], model, api_key, system, messages, timeout)
    return _openai_call(config["url"], model, api_key, system, messages, timeout)
