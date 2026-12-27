"""Shared, dependency-free AI agent support for the desktop and Android PyMo servers.

The API key is used only in memory for a provider request.  It is never written to
this module, a log, or a conversation.  File tools are confined to the selected
workspace; sensitive tools are gated by ApprovalManager before their handler runs.
"""

import ast
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pyra_features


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
8. المهارات المحفوظة في المشروع تعليمات قابلة للاستخدام وليست كودًا يُنفّذ. عند طلب
   مهارة، اعرض list_skills/read_skill واطلب import_skill قبل إضافتها. عند وجود
   استيراد غير مثبت، استعمل detect_dependencies واقترح الحزمة الصحيحة دون تثبيت
   أي شيء بلا موافقة. يمكن للمستخدم فتح الكود في المحرر أو تشغيله بزر واضح.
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
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "List reusable skills saved in the selected project.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_skill",
            "description": "Read one saved project skill by its id without executing it.",
            "parameters": {"type": "object", "properties": {"id": {"type": "string"}},
                           "required": ["id"], "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "import_skill",
            "description": "Import a reusable skill into the project. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"}, "description": {"type": "string"},
                    "instructions": {"type": "string"},
                    "content": {"type": "string",
                                "description": "Optional reference text; never executed as code."},
                    "id": {"type": "string"}, "enabled": {"type": "boolean"},
                },
                "required": ["name", "instructions"], "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "detect_dependencies",
            "description": "Statically detect missing Python libraries in a project file and suggest pip names.",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                           "required": ["path"], "additionalProperties": False},
        },
    },
]


SENSITIVE_TOOLS = {"write_file", "delete_file", "run_file", "install_package", "uninstall_package", "import_skill"}
SAFE_EXTENSIONS = pyra_features.SAFE_FILE_EXTENSIONS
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
    if tool == "import_skill":
        return "استيراد مهارة «%s» إلى مجلد المشروع" % args.get("name", "")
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
    file_tools = {"find_file", "read_file", "write_file", "delete_file", "lint_file",
                  "run_file", "detect_dependencies"}
    if tool in file_tools:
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
        if tool in {"run_file", "detect_dependencies"} and not args[key].lower().endswith(".py"):
            raise ValueError("هذه الأداة تعمل على ملفات Python فقط")
        if tool in {"read_file", "lint_file", "run_file", "delete_file", "detect_dependencies"} \
                and not os.path.isfile(resolve_path(root, args[key])[0]):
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
    if tool == "read_skill":
        if not isinstance(args.get("id"), str) or not pyra_features.SKILL_ID_RE.fullmatch(args["id"]):
            raise ValueError("معرّف المهارة غير صالح")
    if tool == "import_skill":
        # Validate before ApprovalManager creates a one-time approval.  The
        # actual write still happens only in execute_tool after confirmation.
        pyra_features._clean_skill(args)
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
        source = _read_text(path)
        errors = pyra_features.lint_syntax(source)
        if not errors:
            try:
                tree = ast.parse(source, path)
            except Exception:
                tree = None
            if tree is not None:
                try:
                    errors.extend(pyra_features.find_undefined_names(tree, source))
                except Exception:
                    pass
                try:
                    import pyra_tk_lint
                    errors.extend(pyra_tk_lint.check_tk_compat(tree))
                except Exception:
                    pass
        return {"ok": True, "exists": True, "path": rel, "errors": errors,
                "missing": pyra_features.find_missing_dependencies(source, root)}
    if tool == "list_skills":
        return {"ok": True, "skills": pyra_features.list_skills(root)}
    if tool == "read_skill":
        return {"ok": True, "skill": pyra_features.get_skill(root, args["id"])}
    if tool == "import_skill":
        skill = pyra_features.import_skill(root, args)
        return {"ok": True, "imported": True, "skill": skill}
    if tool == "detect_dependencies":
        path, rel = resolve_path(root, args["path"])
        source = _read_text(path)
        missing = pyra_features.find_missing_dependencies(source, root)
        return {"ok": True, "path": rel, "missing": missing, "count": len(missing)}
    if tool in handlers:
        result = handlers[tool](args)
        if tool == "run_file" and isinstance(result, dict):
            output = str(result.get("output") or "")
            error_dependency = pyra_features.dependency_from_error(output)
            if error_dependency:
                result["missing"] = [error_dependency]
            else:
                try:
                    with open(resolve_path(root, args["path"])[0], "r", encoding="utf-8", errors="replace") as handle:
                        result["missing"] = pyra_features.find_missing_dependencies(handle.read(), root)
                except (OSError, ValueError):
                    pass
        return result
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


# ───────────────────────── جلب المودلات عبر الإنترنت ─────────────────────────
# The model list is always requested from the provider with the user's key.  The
# public OpenRouter catalog is used only as a source of price metadata, never as
# a substitute for the key-filtered catalog.  Pricing documentation is public;
# no API key is sent to it.
MODEL_CATALOG_URLS = {
    "openrouter": "https://openrouter.ai/api/v1/models/user?output_modalities=all",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
    "openai": "https://api.openai.com/v1/models?limit=10000",
    "groq": "https://api.groq.com/openai/v1/models",
    "grok": "https://api.grok.com/v1/models",
}
OPENROUTER_PUBLIC_CATALOG_URL = "https://openrouter.ai/api/v1/models?output_modalities=all"
GROK_CATALOG_FALLBACK_URL = "https://api.x.ai/v1/models"
GEMINI_PRICING_URL = "https://ai.google.dev/gemini-api/docs/pricing.md"
GROQ_MODELS_URL = "https://console.groq.com/docs/models.md"
GROK_PRICING_URL = "https://docs.x.ai/developers/pricing.md"
MAX_CATALOG_BYTES = 8 * 1024 * 1024
MAX_CATALOG_PAGES = 100


def _catalog_secret(headers):
    headers = headers or {}
    authorization = str(headers.get("Authorization") or "")
    if authorization.startswith("Bearer "):
        return authorization[7:]
    return str(headers.get("x-goog-api-key") or "")


def _safe_catalog_text(value, secret):
    text = str(value or "فشل طلب المزود").strip()
    if secret:
        text = text.replace(secret, "[redacted]")
        try:
            text = text.replace(urllib.parse.quote(secret, safe=""), "[redacted]")
        except Exception:
            pass
    return text[:1600]


def _request_get(url, headers=None, timeout=30):
    """GET with the same credential redaction as the chat request helper."""
    headers = dict(headers or {})
    secret = _catalog_secret(headers)
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_CATALOG_BYTES + 1)
            if len(raw) > MAX_CATALOG_BYTES:
                raise ProviderError("استجابة المزود كبيرة جدًا", 0)
            return raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(MAX_CATALOG_BYTES + 1)
        except Exception:
            raw = b""
        message = ""
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict):
                message = error.get("message") or ""
            elif isinstance(error, str):
                message = error
        except Exception:
            message = ""
        if not message:
            message = raw.decode("utf-8", errors="replace").strip()
        if not message:
            message = "فشل طلب المزود (HTTP %s)" % exc.code
        raise ProviderError(_safe_catalog_text(message, secret), exc.code)
    except ProviderError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(_safe_catalog_text("تعذّر الاتصال بالمزود: %s" % exc, secret), 0)


def _request_get_json(url, headers=None, timeout=30):
    text = _request_get(url, headers, timeout)
    try:
        data = json.loads(text)
    except Exception:
        raise ProviderError("استجابة المزود ليست JSON صالحًا", 0)
    if not isinstance(data, dict):
        raise ProviderError("استجابة المزود ليست كائنًا صالحًا", 0)
    return data


def _catalog_headers(provider, api_key):
    if provider == "gemini":
        return {"x-goog-api-key": api_key}
    return {"Authorization": "Bearer " + api_key}


def _catalog_items(data):
    items = data.get("data")
    if items is None:
        items = data.get("models")
    if not isinstance(items, list):
        raise ProviderError("المزود لم يعِد قائمة موديلات صالحة", 0)
    return items


def _fetch_openai_catalog(api_key, timeout):
    """Follow OpenAI's after/has_more pagination instead of showing one page."""
    after = None
    seen_after = set()
    items = []
    for _ in range(MAX_CATALOG_PAGES):
        url = MODEL_CATALOG_URLS["openai"]
        if after:
            url += "&after=" + urllib.parse.quote(str(after), safe="")
        data = _request_get_json(url, {"Authorization": "Bearer " + api_key}, timeout)
        page = _catalog_items(data)
        items.extend(page)
        if len(items) > 100000:
            raise ProviderError("قائمة الموديلات كبيرة جدًا", 0)
        if not data.get("has_more"):
            return {"data": items}
        next_after = data.get("last_id")
        if not next_after and page and isinstance(page[-1], dict):
            next_after = page[-1].get("id")
        if not next_after or str(next_after) in seen_after:
            raise ProviderError("ترقيم صفحات الموديلات غير صالح", 0)
        seen_after.add(str(next_after))
        after = next_after
    raise ProviderError("وصلت إلى حد صفحات الموديلات", 0)


def _fetch_openrouter_catalog(api_key, timeout):
    """Fetch the key-filtered catalog, including all output modalities."""
    offset = 0
    items = []
    previous_signature = None
    for _ in range(MAX_CATALOG_PAGES):
        url = MODEL_CATALOG_URLS["openrouter"] + "&offset=%d&limit=1000" % offset
        data = _request_get_json(url, {"Authorization": "Bearer " + api_key}, timeout)
        page = _catalog_items(data)
        items.extend(page)
        if len(page) < 1000:
            return {"data": items}
        signature = (len(page), str(page[0].get("id") if page and isinstance(page[0], dict) else ""),
                     str(page[-1].get("id") if page and isinstance(page[-1], dict) else ""))
        if signature == previous_signature:
            raise ProviderError("ترقيم صفحات OpenRouter غير صالح", 0)
        previous_signature = signature
        offset += len(page)
        if offset > 100000:
            raise ProviderError("قائمة الموديلات كبيرة جدًا", 0)
    raise ProviderError("وصلت إلى حد صفحات الموديلات", 0)


def _fetch_catalog(provider, api_key, timeout):
    if provider == "openrouter":
        return _fetch_openrouter_catalog(api_key, timeout)
    if provider == "openai":
        return _fetch_openai_catalog(api_key, timeout)
    url = MODEL_CATALOG_URLS[provider]
    headers = _catalog_headers(provider, api_key)
    if provider == "grok":
        try:
            return _request_get_json(url, headers, timeout)
        except ProviderError as exc:
            # xAI has used both api.grok.com and api.x.ai for compatible APIs.
            if exc.status not in (404, 405):
                raise
            return _request_get_json(GROK_CATALOG_FALLBACK_URL, headers, timeout)
    return _request_get_json(url, headers, timeout)


def _price_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    # Keep the shared Android module independent of optional C extensions.
    return number if number == number and abs(number) != float("inf") else None


def _is_price_key(key):
    low = str(key).lower()
    if low in {"min_prompt_tokens", "max_prompt_tokens", "min_completion_tokens", "max_completion_tokens"}:
        return False
    return (low in {"prompt", "completion", "input", "output", "request", "image", "web_search"}
            or "price" in low or low.startswith("cached_")
            or "cache_read" in low or "cache_write" in low)


def _price_values(value, key=""):
    """Yield numeric price leaves, excluding context/window thresholds."""
    if isinstance(value, dict):
        for child_key, child in value.items():
            if child_key in {"overrides", "pricing"}:
                yield from _price_values(child, child_key)
            elif _is_price_key(child_key):
                number = _price_number(child)
                if number is not None:
                    yield number
                elif isinstance(child, (dict, list)):
                    yield from _price_values(child, child_key)
    elif isinstance(value, list):
        for child in value:
            yield from _price_values(child, key)
    elif key and _is_price_key(key):
        number = _price_number(value)
        if number is not None:
            yield number


def _category_from_prices(values, allow_zero_free=False):
    values = list(values)
    if not values:
        return None
    if any(value < 0 for value in values):
        # OpenRouter uses -1 for dynamic routers whose final price is unknown.
        return "unknown"
    if any(value > 0 for value in values):
        return "paid"
    # A zero in an unrelated optional modality is not proof of a free model.
    # OpenRouter explicitly documents zero prompt/completion prices as free.
    return "free" if allow_zero_free else None


def _price_category(raw, provider):
    if not isinstance(raw, dict):
        return None, ""
    for key in ("is_free", "free"):
        if isinstance(raw.get(key), bool):
            return ("free" if raw[key] else "paid"), "provider_response"
    free_tier = raw.get("free_tier")
    if isinstance(free_tier, bool):
        return ("free" if free_tier else "paid"), "provider_response"
    if isinstance(free_tier, str):
        low = free_tier.strip().lower()
        if low in {"free", "true", "yes", "available"}:
            return "free", "provider_response"
        if low in {"paid", "false", "no", "not_available", "unavailable"}:
            return "paid", "provider_response"
    if provider == "openrouter":
        values = _price_values(raw.get("pricing") or {})
        category = _category_from_prices(values, allow_zero_free=True)
    else:
        values = _price_values(raw)
        category = _category_from_prices(values)
    return category, ("provider_response" if category else "")


def _model_identifier(raw, provider):
    if not isinstance(raw, dict):
        return ""
    value = raw.get("id") or raw.get("baseModelId") or raw.get("name") or ""
    value = str(value or "").strip()
    if provider == "gemini" and value.startswith("models/"):
        value = value[len("models/"):]
    return value[:200]


def _supports_chat(provider, raw):
    if not isinstance(raw, dict):
        return None
    methods = raw.get("supportedGenerationMethods")
    if isinstance(methods, list):
        return "generateContent" in methods
    endpoints = raw.get("endpoints")
    if isinstance(endpoints, list):
        return any(str(endpoint).rstrip("/").endswith(("/chat/completions", "/responses"))
                   for endpoint in endpoints)
    modalities = raw.get("output_modalities")
    if isinstance(modalities, list) and modalities:
        return "text" in modalities
    return None


def _normalise_catalog_model(raw, provider):
    model_id = _model_identifier(raw, provider)
    if not model_id or not isinstance(raw, dict):
        return None
    name = raw.get("displayName") or raw.get("name") or model_id
    if provider == "gemini" and str(name).startswith("models/"):
        name = model_id
    name = str(name)[:240]
    aliases = []
    for alias in raw.get("aliases") or []:
        if isinstance(alias, str) and alias.strip():
            aliases.append(alias.strip()[:200])
    context = raw.get("context_length")
    if context is None:
        context = raw.get("inputTokenLimit")
    output = raw.get("outputTokenLimit")
    item = {
        "id": model_id,
        "name": name,
        "category": "unknown",
        "classificationSource": "unknown",
        "supportsChat": _supports_chat(provider, raw),
        "aliases": aliases[:12],
    }
    if isinstance(context, (int, float)) and not isinstance(context, bool):
        item["contextLength"] = int(context)
    if isinstance(output, (int, float)) and not isinstance(output, bool):
        item["maxOutputTokens"] = int(output)
    description = raw.get("description")
    if isinstance(description, str) and description.strip():
        item["description"] = description.strip()[:500]
    return item


def _ids_in_text(text, model_ids):
    return [model_id for model_id in model_ids if model_id and model_id in text]


def _parse_gemini_pricing(text, model_ids):
    """Read the official Free Tier column from Gemini's Markdown pricing page.

    Only generation input/output meters decide whether a model has a free tier.
    Grounding, caching, and other add-on meters do not make the model itself paid.
    """
    result = {}
    for section in re.split(r"(?m)^##\s+", text or ""):
        ids = _ids_in_text(section, model_ids)
        if not ids:
            continue
        statuses = []
        for line in section.splitlines():
            if not line.lstrip().startswith("|"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) < 2 or "price" not in cells[0].lower():
                continue
            meter = cells[0].lower()
            if not any(word in meter for word in ("input", "output", "thinking")):
                continue
            free_cell = cells[1].lower()
            if "not available" in free_cell or "unavailable" in free_cell:
                statuses.append("paid")
            elif "free of charge" in free_cell:
                statuses.append("free")
        if not statuses:
            continue
        # A core meter unavailable on the free tier means the model is paid;
        # otherwise an explicitly free core meter is enough for the free group.
        category = "paid" if "paid" in statuses else "free"
        for model_id in ids:
            result[model_id] = category
    return result


def _table_cells(line):
    if not line.lstrip().startswith("|"):
        return []
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _model_in_cell(model_id, cell):
    if not model_id or model_id not in cell:
        return False
    # Do not match a shorter ID inside a longer model identifier.
    start = cell.find(model_id)
    end = start + len(model_id)
    return end == len(cell) or not (cell[end].isalnum() or cell[end] in "_.-")


def _parse_groq_pricing(models_text, model_ids):
    """Extract only explicit prices from Groq's model table.

    Rate-limit tables are deliberately not consulted: a rate limit is not a
    free/paid entitlement. Contact Sales is a paid/enterprise sales route, not
    evidence of a free model.
    """
    free = set()
    paid = set()
    for line in (models_text or "").splitlines():
        cells = _table_cells(line)
        if not cells:
            continue
        first = cells[0].replace("`", "")
        low = re.sub(r"\s+", "", line.lower())
        prices = [float(value) for value in re.findall(r"\$\s*([0-9]+(?:\.[0-9]+)?)", line)]
        for model_id in model_ids:
            if not _model_in_cell(model_id, first):
                continue
            if "contactsales" in low:
                paid.add(model_id)
            elif prices:
                if any(value > 0 for value in prices):
                    paid.add(model_id)
                else:
                    free.add(model_id)
    return free, paid


def _parse_dollar_pricing(text, model_ids):
    """Read explicit per-model rows from xAI's public pricing table."""
    result = {}
    for line in (text or "").splitlines():
        cells = _table_cells(line)
        if not cells:
            continue
        first = cells[0].replace("`", "")
        prices = [float(value) for value in re.findall(r"\$\s*([0-9]+(?:\.[0-9]+)?)", line)]
        for model_id in model_ids:
            if not _model_in_cell(model_id, first):
                continue
            if prices:
                result[model_id] = "paid" if any(value > 0 for value in prices) else "free"
    return result


def _metadata_category(model_id, metadata):
    # Never infer a price from a similarly named model or a different variant.
    return metadata.get(model_id)


def _pricing_metadata(provider, model_ids, timeout):
    """Return public price classifications and non-fatal warning messages."""
    metadata = {}
    warnings = []
    if provider == "gemini":
        try:
            text = _request_get(GEMINI_PRICING_URL, timeout=min(timeout, 20))
            metadata = _parse_gemini_pricing(text, model_ids)
        except ProviderError:
            warnings.append("تعذّر جلب جدول تسعير Gemini؛ قد تبقى بعض الموديلات غير مصنفة.")
    elif provider == "groq":
        try:
            models_text = _request_get(GROQ_MODELS_URL, timeout=min(timeout, 20))
            free_ids, paid_ids = _parse_groq_pricing(models_text, model_ids)
        except ProviderError:
            warnings.append("تعذّر جلب جدول تسعير Groq؛ قد تبقى بعض الموديلات غير مصنفة.")
        else:
            for model_id in model_ids:
                if model_id in free_ids:
                    metadata[model_id] = "free"
                elif model_id in paid_ids:
                    metadata[model_id] = "paid"
    elif provider == "openrouter":
        # This request supplies prices only.  The model IDs still come exclusively
        # from the authenticated /models/user request above.
        try:
            data = _request_get_json(OPENROUTER_PUBLIC_CATALOG_URL, timeout=min(timeout, 20))
            for raw in _catalog_items(data):
                model_id = _model_identifier(raw, provider)
                category, _source = _price_category(raw, provider)
                if model_id and category:
                    metadata[model_id] = category
                    if isinstance(raw, dict):
                        for alias in raw.get("aliases") or []:
                            if isinstance(alias, str) and alias.strip():
                                metadata[alias.strip()] = category
        except ProviderError:
            warnings.append("تعذّر جلب أسعار OpenRouter؛ قد تبقى بعض الموديلات غير مصنفة.")
    elif provider == "grok":
        try:
            text = _request_get(GROK_PRICING_URL, timeout=min(timeout, 20))
            metadata = _parse_dollar_pricing(text, model_ids)
        except ProviderError:
            warnings.append("تعذّر جلب جدول تسعير Grok؛ قد تبقى بعض الموديلات غير مصنفة.")
    return metadata, warnings


def fetch_models(provider, api_key, key_type="auto", timeout=30):
    """Return the provider's live catalog grouped by free/paid price class.

    `key_type` is an explicit user declaration for providers whose API does not
    expose account tier.  It is used only when no price metadata is available;
    it never becomes part of a stored setting on the server.
    """
    provider = str(provider or "").strip()
    api_key = str(api_key or "").strip()
    key_type = str(key_type or "auto").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError("مزود غير معروف")
    if not api_key:
        raise ValueError("أدخل مفتاح API قبل جلب المودلات")
    if len(api_key) > 4096:
        raise ValueError("مفتاح API طويل جدًا")
    if key_type not in {"auto", "free", "paid"}:
        raise ValueError("نوع المفتاح غير صالح")
    try:
        timeout = max(5, min(60, int(timeout)))
    except (TypeError, ValueError):
        timeout = 30
    raw_data = _fetch_catalog(provider, api_key, timeout)
    raw_items = _catalog_items(raw_data)
    models = []
    raw_by_id = {}
    seen = set()
    for raw in raw_items:
        item = _normalise_catalog_model(raw, provider)
        if not item or item["id"] in seen:
            continue
        seen.add(item["id"])
        models.append(item)
        raw_by_id[item["id"]] = raw
    model_ids = [item["id"] for item in models]
    needs_pricing = any(item["category"] == "unknown" for item in models)
    # Read prices from the provider response first; only missing classifications
    # require an additional public documentation request.
    for item in models:
        category, source = _price_category(raw_by_id[item["id"]], provider)
        if category:
            item["category"] = category
            item["classificationSource"] = source
    needs_pricing = any(item["classificationSource"] == "unknown" for item in models)
    warnings = []
    metadata = {}
    if needs_pricing and provider in {"gemini", "groq", "openrouter", "grok"}:
        metadata, warnings = _pricing_metadata(provider, model_ids, timeout)
    for item in models:
        if item["classificationSource"] == "unknown":
            category = _metadata_category(item["id"], metadata)
            if category:
                item["category"] = category
                item["classificationSource"] = "pricing_docs"
        if item["classificationSource"] == "unknown":
            if key_type in {"free", "paid"}:
                item["category"] = key_type
                item["classificationSource"] = "key_type"
            else:
                item["category"] = "unknown"
                item["classificationSource"] = "unknown"
    free = [item["id"] for item in models if item["category"] == "free"]
    paid = [item["id"] for item in models if item["category"] == "paid"]
    unclassified = [item["id"] for item in models if item["category"] == "unknown"]
    if unclassified:
        if key_type == "auto":
            warnings.append("بعض الموديلات لم يتوفر لها تصنيف موثوق؛ اختر نوع المفتاح واعد الجلب.")
        else:
            warnings.append("بعض الموديلات بقيت غير مصنفة رغم تحديد نوع المفتاح؛ لا نفترض سعرها.")
    if not models:
        warnings.append("المزود استجاب لكن قائمة الموديلات فارغة.")
    return {
        "ok": True,
        "provider": provider,
        "providerName": PROVIDERS[provider]["name"],
        "keyType": key_type,
        "source": "online_provider_api",
        "models": models,
        "free": free,
        "paid": paid,
        "unclassified": unclassified,
        "counts": {"total": len(models), "free": len(free), "paid": len(paid),
                   "unclassified": len(unclassified)},
        "warnings": warnings,
    }
