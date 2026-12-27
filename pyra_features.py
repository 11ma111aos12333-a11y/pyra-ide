"""Shared, dependency-free IDE features for desktop and embedded Android PyMo.

This module deliberately does not execute user code.  It provides safe project
skill storage, static import/dependency analysis, and source-location helpers
used by both HTTP servers.
"""

import ast
import builtins
import importlib.util
import json
import os
import re
import secrets
import sys
import time


# Import name -> PyPI distribution name.  Unknown names are offered unchanged,
# which is useful for small packages while avoiding shell commands or URLs.
PACKAGE_BY_IMPORT = {
    "PIL": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4", "yaml": "pyyaml", "dateutil": "python-dateutil",
    "fitz": "pymupdf", "telegram": "python-telegram-bot", "discord": "discord.py",
    "googleapiclient": "google-api-python-client", "zmq": "pyzmq",
    "skimage": "scikit-image", "docx": "python-docx", "pptx": "python-pptx",
    "multipart": "python-multipart", "kafka": "kafka-python",
    "psycopg2": "psycopg2-binary", "socketio": "python-socketio",
    "yt_dlp": "yt-dlp", "imageio_ffmpeg": "imageio-ffmpeg",
    "pandas_datareader": "pandas-datareader", "Crypto": "pycryptodome",
    "jwt": "pyjwt", "OpenSSL": "pyopenssl", "serial": "pyserial",
    "usb": "pyusb", "gi": "pygobject", "wx": "wxPython", "win32api": "pywin32",
    "numpy": "numpy", "pandas": "pandas", "requests": "requests",
    "matplotlib": "matplotlib", "seaborn": "seaborn", "torch": "torch",
    "tensorflow": "tensorflow", "flask": "flask", "django": "django",
    "fastapi": "fastapi", "pydantic": "pydantic", "aiohttp": "aiohttp",
    "sqlalchemy": "sqlalchemy",
}

# These modules are supplied by PyMo's native shims on Android even when the
# desktop CPython installation does not contain the corresponding package.
SHIM_MODULES = frozenset({"tkinter", "Tkinter", "turtle", "pygame"})
SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", "sitepkg",
                       "node_modules", ".mypy_cache", "skills"})
SKILL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MAX_SKILL_INSTRUCTIONS = 30000
SAFE_FILE_EXTENSIONS = frozenset({
    ".py", ".txt", ".json", ".md", ".csv", ".html", ".css", ".js", ".svg",
    ".yaml", ".yml", ".toml", ".ini", ".cfg",
})


def package_for_module(module):
    """Return the distribution to install for an import top-level name."""
    top = str(module or "").split(".")[0]
    return PACKAGE_BY_IMPORT.get(top, top)


def char_col_to_utf16(line_text, char_col):
    """Convert a Python string index to a JavaScript/CodeMirror UTF-16 column."""
    try:
        text = str(line_text or "")
        index = max(0, min(len(text), int(char_col or 0)))
        return len(text[:index].encode("utf-16-le")) // 2
    except (TypeError, ValueError, OverflowError):
        return max(0, int(char_col or 0))


def byte_col_to_char(line_text, byte_col):
    """Convert CPython AST's UTF-8 byte column to a CodeMirror column.

    AST ``col_offset`` values count UTF-8 bytes, while JavaScript/CodeMirror
    columns count UTF-16 code units.  Arabic and emoji therefore need this
    conversion; otherwise diagnostics underline the wrong token.
    """
    if byte_col is None:
        return None
    try:
        raw = str(line_text or "").encode("utf-8")
        prefix = raw[:max(0, int(byte_col))].decode("utf-8", "ignore")
        return char_col_to_utf16(prefix, len(prefix))
    except (TypeError, ValueError, OverflowError):
        return max(0, int(byte_col or 0))


def _syntax_span(line_text, col, end_col, is_indent):
    n = len(line_text or "")
    if is_indent:
        whitespace = len(line_text) - len(line_text.lstrip(" \t"))
        if whitespace:
            return (0, whitespace)
        return (0, max(1, min(n, 4)))
    c = max(0, min(col, max(0, n - 1))) if n else 0
    if end_col is not None and end_col > c:
        return (c, min(n, end_col))
    if n:
        match = re.match(r"[A-Za-z_]\w*|\S+", line_text[c:])
        if match:
            return (c, min(n, c + len(match.group(0))))
    return (c, min(max(n, 1), c + 1))


def _translate_syntax(msg, is_indent):
    text = (msg or "").strip()
    low = text.lower()
    if "expected ':'" in low:
        return "ينقص نقطة رأسية (:) في نهاية السطر"
    if "unexpected indent" in low:
        return "مسافة بادئة غير متوقعة في بداية السطر"
    if "expected an indented block" in low:
        return "مطلوب مسافة بادئة بعد هذا السطر"
    if "unindent does not match" in low:
        return "المسافة البادئة لا تطابق أي مستوى سابق"
    if "inconsistent use of tabs and spaces" in low:
        return "خلط بين Tab والمسافات في المسافة البادئة"
    if "unterminated string" in low:
        return "نص غير مغلق (علامة تنصيص ناقصة)"
    if "was never closed" in low:
        return "قوس غير مغلق"
    if "unmatched" in low:
        return "قوس إغلاق زائد لا يقابله فتح"
    if "invalid syntax" in low:
        return "صياغة غير صحيحة في الكود"
    if is_indent:
        return "خطأ في المسافة البادئة: " + text
    return text or "خطأ في الصياغة"


def lint_syntax(code):
    """Return one precise, UI-ready syntax diagnostic, or an empty list.

    SyntaxError offsets are character offsets in CPython, unlike AST offsets;
    keep that distinction here instead of applying the AST conversion twice.
    """
    source = str(code or "")[:200000]
    try:
        compile(source, "<editor>", "exec")
        return []
    except SyntaxError as exc:
        is_indent = isinstance(exc, (IndentationError, TabError))
        line_no = max(0, (exc.lineno or 1) - 1)
        lines = source.splitlines()
        line_text = lines[line_no] if line_no < len(lines) else (exc.text or "").rstrip("\r\n")
        raw_col = max(0, (exc.offset or 1) - 1)
        raw_end = getattr(exc, "end_offset", None)
        end_col = (raw_end - 1) if isinstance(raw_end, int) and raw_end > (exc.offset or 1) else None
        first_source, last_source = _syntax_span(line_text, raw_col, end_col, is_indent)
        # SyntaxError offsets are Python character indices (not AST byte
        # offsets).  Convert only after finding the span in the source string.
        first = char_col_to_utf16(line_text, first_source)
        last = char_col_to_utf16(line_text, last_source)
        return [{
            "line": line_no, "col": first, "endCol": last,
            "kind": "indent" if is_indent else "syntax",
            "msg": _translate_syntax(exc.msg or "", is_indent),
            "text": (exc.text or "").rstrip(),
        }]
    except (ValueError, OverflowError) as exc:
        return [{"line": 0, "col": 0, "endCol": 1, "kind": "syntax",
                 "msg": str(exc), "text": ""}]
    except Exception as exc:
        return [{"line": 0, "col": 0, "endCol": 1, "kind": "syntax",
                 "msg": str(exc) or "تعذّر فحص الكود", "text": ""}]


def _workspace_modules(root):
    names = set()
    if not root or not os.path.isdir(root):
        return names
    real_root = os.path.realpath(root)
    for current, dirs, files in os.walk(real_root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for filename in files:
            if not filename.endswith(".py") or filename.startswith("."):
                continue
            path = os.path.join(current, filename)
            try:
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                rel = os.path.relpath(path, real_root).replace(os.sep, "/")
                stem = rel[:-3]
                if stem.endswith("/__init__"):
                    stem = stem[:-9]
                if stem == "__init__":
                    continue
                parts = stem.split("/")
                if all(part.isidentifier() for part in parts):
                    names.add(parts[0])
                    names.add(stem)
            except OSError:
                continue
    return names


def iter_imports(code):
    """Yield ``(top_level_module, full_module, line)`` without executing code."""
    try:
        tree = ast.parse(str(code or ""))
    except (SyntaxError, ValueError, TypeError):
        return []
    found = []
    seen = set()
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names = [node.module]
        for name in names:
            top = name.split(".")[0]
            key = (top, name, max(0, (node.lineno or 1) - 1))
            if key not in seen:
                seen.add(key)
                found.append((top, name, key[2]))
    return found


def find_missing_dependencies(code, root=None):
    """Statically find imports that are not available in this Python runtime.

    Local project modules, standard-library modules, and PyMo shims are never
    reported as missing.  The result contains a safe pip distribution name so
    the UI can offer an install action without asking the model to guess one.
    """
    local = _workspace_modules(root)
    stdlib = frozenset(getattr(sys, "stdlib_module_names", ()))
    missing = []
    seen = set()
    for top, full_name, line in iter_imports(code):
        if not top or top in local or top in stdlib or top in SHIM_MODULES or top in seen:
            continue
        seen.add(top)
        try:
            spec = importlib.util.find_spec(top)
        except (ImportError, AttributeError, ValueError):
            spec = None
        if spec is not None:
            continue
        missing.append({
            "module": top, "import": full_name, "package": package_for_module(top),
            "line": line + 1, "requiredBy": "سطر " + str(line + 1),
        })
    return missing


def dependency_from_error(text):
    """Extract a missing module from a ModuleNotFoundError traceback."""
    match = re.search(r"No module named ['\"]([A-Za-z_][A-Za-z0-9_.]*)['\"]", str(text or ""))
    if not match:
        return None
    full_name = match.group(1)
    top = full_name.split(".")[0]
    return {"module": top, "import": full_name, "package": package_for_module(top),
            "requiredBy": "خطأ تشغيل: ModuleNotFoundError"}


# ───────────────────────────── Project skills ─────────────────────────────
def _skill_dir(root):
    root_real = os.path.realpath(root)
    candidate = os.path.join(root_real, "skills")
    if os.path.islink(candidate):
        raise ValueError("مجلد المهارات لا يسمح بالروابط الرمزية")
    directory = os.path.realpath(candidate)
    try:
        inside = os.path.commonpath([root_real, directory]) == root_real
    except ValueError:
        inside = False
    if not inside:
        raise ValueError("مجلد المهارات خارج المشروع")
    return directory


def _skill_path(root, skill_id):
    if not isinstance(skill_id, str) or not SKILL_ID_RE.fullmatch(skill_id):
        raise ValueError("معرّف المهارة غير صالح")
    directory = os.path.realpath(_skill_dir(root))
    candidate = os.path.realpath(os.path.join(directory, skill_id + ".json"))
    if os.path.commonpath([directory, candidate]) != directory:
        raise ValueError("مسار المهارة غير مسموح")
    current = directory
    if os.path.isdir(current):
        for part in (skill_id + ".json",):
            current = os.path.join(current, part)
            if os.path.islink(current):
                raise ValueError("الروابط الرمزية غير مسموحة للمهارات")
    return candidate


def _clean_skill(data, skill_id=None):
    if not isinstance(data, dict):
        raise ValueError("بيانات المهارة يجب أن تكون JSON object")
    source = data.get("skill") if isinstance(data.get("skill"), dict) else data
    raw_id = skill_id or source.get("id") or source.get("skillId")
    if raw_id is not None and (not isinstance(raw_id, str) or not SKILL_ID_RE.fullmatch(raw_id)):
        raise ValueError("معرّف المهارة غير صالح")
    skill_id = raw_id or ("skill-" + secrets.token_hex(5))
    name = str(source.get("name") or source.get("title") or skill_id).strip()
    description = str(source.get("description") or "").strip()
    instructions = source.get("instructions", source.get("prompt", source.get("content", "")))
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError("تعليمات المهارة مطلوبة")
    if not name or len(name) > 120 or len(description) > 500:
        raise ValueError("اسم أو وصف المهارة طويل جدًا")
    if len(instructions.encode("utf-8")) > MAX_SKILL_INSTRUCTIONS:
        raise ValueError("تعليمات المهارة كبيرة جدًا")
    if "\x00" in instructions:
        raise ValueError("تعليمات المهارة غير صالحة")
    reference = source.get("content", source.get("reference", ""))
    if not isinstance(reference, str):
        raise ValueError("المرجع الإضافي يجب أن يكون نصًا")
    if "\x00" in reference or len(reference.encode("utf-8")) > MAX_SKILL_INSTRUCTIONS:
        raise ValueError("المرجع الإضافي كبير أو غير صالح")
    enabled = source.get("enabled", True)
    if not isinstance(enabled, bool):
        enabled = str(enabled).lower() not in ("0", "false", "no", "off")
    return {
        "id": skill_id, "name": name, "description": description,
        "instructions": instructions, "content": reference, "enabled": enabled,
        "updatedAt": int(time.time() * 1000),
    }


def _read_skill(path, root):
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    record = _clean_skill(raw, raw.get("id") if isinstance(raw, dict) else None)
    record["path"] = os.path.relpath(path, os.path.realpath(root)).replace(os.sep, "/")
    record["createdAt"] = raw.get("createdAt") if isinstance(raw, dict) else None
    return record


def list_skills(root):
    try:
        directory = _skill_dir(root)
    except (OSError, ValueError):
        return []
    result = []
    if not os.path.isdir(directory):
        return result
    for filename in sorted(os.listdir(directory)):
        if not filename.endswith(".json") or filename.startswith("."):
            continue
        path = os.path.join(directory, filename)
        try:
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            result.append(_read_skill(path, root))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            # A damaged skill must not make the whole IDE or AI chat unusable.
            continue
    result.sort(key=lambda item: (item["name"].lower(), item["id"]))
    return result


def get_skill(root, skill_id):
    path = _skill_path(root, skill_id)
    if not os.path.isfile(path):
        raise ValueError("المهارة غير موجودة")
    return _read_skill(path, root)


def save_skill(root, data, skill_id=None):
    record = _clean_skill(data, skill_id)
    path = _skill_path(root, record["id"])
    old = None
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                old = json.load(handle)
        except (OSError, ValueError, json.JSONDecodeError):
            old = None
    if old and old.get("createdAt"):
        record["createdAt"] = old["createdAt"]
    else:
        record["createdAt"] = int(time.time() * 1000)
    record["path"] = "skills/" + record["id"] + ".json"
    directory = _skill_dir(root)
    os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp-" + secrets.token_hex(4)
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return record


def _parse_skill_text(value):
    text = str(value or "").strip()
    if not text:
        raise ValueError("أدخل محتوى المهارة")
    fenced = re.fullmatch(r"```(?:json|markdown|md)?\s*\n([\s\S]*?)```", text, re.I)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    # Markdown with optional front matter is a convenient import format.
    front = re.match(r"\A---\s*\n(.*?)\n---\s*\n?([\s\S]*)\Z", text, re.S)
    data = {}
    body = text
    if front:
        for line in front.group(1).splitlines():
            match = re.match(r"^(name|title|description|id)\s*:\s*(.*?)\s*$", line)
            if match:
                data[match.group(1)] = match.group(2).strip("\"'")
        body = front.group(2)
    if not body.strip():
        raise ValueError("تعليمات المهارة مطلوبة")
    data.setdefault("instructions", body.strip())
    if not data.get("name") and not data.get("title"):
        heading = re.search(r"^#\s+(.+)$", body, re.M)
        data["name"] = heading.group(1).strip() if heading else "مهارة مستوردة"
    if not data.get("description"):
        data["description"] = "مهارة مستوردة من المحادثة"
    return data


def import_skill(root, value):
    if isinstance(value, dict):
        return save_skill(root, value)
    return save_skill(root, _parse_skill_text(value))


def delete_skill(root, skill_id):
    path = _skill_path(root, skill_id)
    if not os.path.isfile(path):
        return {"ok": True, "deleted": False, "id": skill_id}
    os.unlink(path)
    return {"ok": True, "deleted": True, "id": skill_id}


def skill_context(root, limit=12000):
    """Return enabled skill instructions for the provider's system context."""
    chunks = []
    total = 0
    for skill in list_skills(root):
        if not skill.get("enabled"):
            continue
        chunk = "المهارة «%s»: %s\n%s" % (skill["name"], skill.get("description") or "", skill["instructions"])
        if skill.get("content"):
            chunk += "\nمرجع إضافي (تعليمات فقط، لا يتم تنفيذها):\n" + skill["content"]
        if total + len(chunk) > limit:
            break
        chunks.append(chunk)
        total += len(chunk)
    return "\n\n".join(chunks)


# The undefined-name analyzer is kept in this shared module so desktop and
# Android return the same conservative diagnostics.


def _collect_target_names(node, target_set):
    if isinstance(node, ast.Name):
        target_set.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for element in node.elts:
            _collect_target_names(element, target_set)
    elif isinstance(node, ast.Starred):
        _collect_target_names(node.value, target_set)


def find_undefined_names(tree, source=""):
    # لا تُظهر تحذيرات إن استُخدم import * أو exec/eval لتفادي الإنذارات الكاذبة
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                return []
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exec", "eval"):
            return []

    source_lines = str(source or "").splitlines()

    builtin_names = set(dir(builtins)) | {
        "__name__", "__file__", "__doc__", "__package__", "__spec__",
        "__loader__", "__cached__", "__builtins__",
    }
    warnings = []

    def gather_locals(stmts):
        names = set()
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(st.name)
            elif isinstance(st, ast.Import):
                for a in st.names:
                    names.add(a.asname or a.name.split(".")[0])
            elif isinstance(st, ast.ImportFrom):
                for a in st.names:
                    names.add(a.asname or a.name)
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    _collect_target_names(t, names)
            elif isinstance(st, ast.AnnAssign):
                _collect_target_names(st.target, names)
            elif isinstance(st, ast.AugAssign):
                _collect_target_names(st.target, names)
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                _collect_target_names(st.target, names)
                names |= gather_locals(st.body) | gather_locals(st.orelse)
            elif isinstance(st, ast.While):
                names |= gather_locals(st.body) | gather_locals(st.orelse)
            elif isinstance(st, ast.If):
                names |= gather_locals(st.body) | gather_locals(st.orelse)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for item in st.items:
                    if item.optional_vars:
                        _collect_target_names(item.optional_vars, names)
                names |= gather_locals(st.body)
            elif isinstance(st, ast.Try):
                names |= gather_locals(st.body) | gather_locals(st.orelse) | gather_locals(st.finalbody)
                for h in st.handlers:
                    if h.name:
                        names.add(h.name)
                    names |= gather_locals(h.body)
            elif isinstance(st, (ast.Global, ast.Nonlocal)):
                names.update(st.names)
            elif isinstance(st, ast.NamedExpr):
                _collect_target_names(st.target, names)
            elif hasattr(ast, "Match") and isinstance(st, ast.Match):
                for case in st.cases:
                    for sub in ast.walk(case.pattern):
                        if hasattr(ast, "MatchAs") and isinstance(sub, ast.MatchAs) and sub.name:
                            names.add(sub.name)
                        elif hasattr(ast, "MatchStar") and isinstance(sub, ast.MatchStar) and sub.name:
                            names.add(sub.name)
                        elif hasattr(ast, "MatchMapping") and isinstance(sub, ast.MatchMapping) and sub.rest:
                            names.add(sub.rest)
                    names |= gather_locals(case.body)
            # التقط أيضًا := داخل التعبيرات
            for sub in ast.walk(st):
                if isinstance(sub, ast.NamedExpr):
                    _collect_target_names(sub.target, names)
        return names

    def check_expr(node, visible):
        if node is None or len(warnings) >= 12:
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in visible and node.id not in builtin_names:
                line_idx = max(0, (node.lineno or 1) - 1)
                line_text = source_lines[line_idx] if line_idx < len(source_lines) else ""
                col_idx = byte_col_to_char(line_text, node.col_offset or 0)
                raw_end = getattr(node, "end_col_offset", None)
                end_idx = (byte_col_to_char(line_text, raw_end) if raw_end is not None
                           else col_idx + len(node.id))
                warnings.append({
                    "line": line_idx,
                    "col": col_idx,
                    "endCol": end_idx,
                    "kind": "warning",
                    "msg": f"الاسم «{node.id}» غير معرّف",
                    "text": node.id,
                })
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            comp_scope = set(visible)
            for gen in node.generators:
                check_expr(gen.iter, comp_scope)
                _collect_target_names(gen.target, comp_scope)
                for ifc in gen.ifs:
                    check_expr(ifc, comp_scope)
            if isinstance(node, ast.DictComp):
                check_expr(node.key, comp_scope)
                check_expr(node.value, comp_scope)
            else:
                check_expr(node.elt, comp_scope)
            return
        if isinstance(node, ast.Lambda):
            lscope = set(visible)
            for d in node.args.defaults:
                check_expr(d, visible)
            for d in node.args.kw_defaults:
                check_expr(d, visible)
            for a in (node.args.posonlyargs + node.args.args + node.args.kwonlyargs):
                lscope.add(a.arg)
            if node.args.vararg:
                lscope.add(node.args.vararg.arg)
            if node.args.kwarg:
                lscope.add(node.args.kwarg.arg)
            check_expr(node.body, lscope)
            return
        for child in ast.iter_child_nodes(node):
            check_expr(child, visible)

    def check_stmts(stmts, outer_visible, allow_class=False):
        local = gather_locals(stmts)
        visible = outer_visible | local
        for st in stmts:
            if len(warnings) >= 12:
                return
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in st.decorator_list:
                    check_expr(dec, visible)
                for d in st.args.defaults:
                    check_expr(d, visible)
                for d in st.args.kw_defaults:
                    check_expr(d, visible)
                fscope = set(visible)
                for a in (st.args.posonlyargs + st.args.args + st.args.kwonlyargs):
                    fscope.add(a.arg)
                if st.args.vararg:
                    fscope.add(st.args.vararg.arg)
                if st.args.kwarg:
                    fscope.add(st.args.kwarg.arg)
                check_stmts(st.body, fscope)
            elif isinstance(st, ast.ClassDef):
                for dec in st.decorator_list:
                    check_expr(dec, visible)
                for b in st.bases:
                    check_expr(b, visible)
                for kw in st.keywords:
                    check_expr(kw.value, visible)
                check_stmts(st.body, visible, allow_class=True)
            elif isinstance(st, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Pass, ast.Break, ast.Continue)):
                continue
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                check_expr(st.iter, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, ast.While):
                check_expr(st.test, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, ast.If):
                check_expr(st.test, visible)
                check_stmts(st.body, visible)
                check_stmts(st.orelse, visible)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for item in st.items:
                    check_expr(item.context_expr, visible)
                check_stmts(st.body, visible)
            elif isinstance(st, ast.Try):
                check_stmts(st.body, visible)
                for h in st.handlers:
                    check_expr(h.type, visible)
                    hscope = set(visible)
                    if h.name:
                        hscope.add(h.name)
                    check_stmts(h.body, hscope)
                check_stmts(st.orelse, visible)
                check_stmts(st.finalbody, visible)
            else:
                for child in ast.iter_child_nodes(st):
                    check_expr(child, visible)

    check_stmts(tree.body, set())
    return warnings
