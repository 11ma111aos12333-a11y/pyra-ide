#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency Python 3 introspection helper for PyMo IDE server.ts.

Reads a single JSON command on stdin and prints a single JSON object on stdout.
Uses only Python stdlib + local repo modules (shim_tk, pyra_pypi_top).
"""

import ast
import builtins
import importlib
import importlib.util
import inspect
import json
import os
import pkgutil
import re
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _sig_names(text: str):
    i, j = text.find("("), text.rfind(")")
    if i < 0 or j < 0:
        return []
    inner = text[i + 1 : j]
    parts = re.split(r",(?![^\[\]]*\])", inner)
    names = []
    for p in parts:
        p = p.strip()
        if not p or p in ("/", "*"):
            continue
        m = re.match(r"\*{0,2}\s*([A-Za-z_]\w*)", p)
        if not m:
            continue
        nm = m.group(1)
        if nm not in names:
            names.append(nm)
        if ":" not in p:
            for grp in re.findall(r"\[([^\]]*)\]", p):
                for mm in re.finditer(r"[A-Za-z_]\w*", grp):
                    x = mm.group(0)
                    if x not in names:
                        names.append(x)
    return names


def _signature_info(name: str, obj):
    doc = inspect.getdoc(obj) or ""
    sigs = []
    try:
        sg = inspect.signature(obj)
        plist = list(sg.parameters.values())
        if plist and plist[0].name in ("self", "cls"):
            sg = sg.replace(parameters=plist[1:])
        params = [p.name for p in sg.parameters.values() if p.name not in ("self", "cls")]
        sigs.append({"text": name + str(sg), "params": params})
    except Exception:
        pass
    if not sigs:
        ts = getattr(obj, "__text_signature__", None)
        if ts:
            t = ts.strip()
            t = re.sub(r"\(\s*\$module\s*,?\s*", "(", t)
            t = t.replace("$module, ", "").replace("$module", "")
            if not t.startswith(name):
                t = name + t
            sigs.append({"text": t, "params": _sig_names(t)})
    if not sigs:
        for ln in doc.splitlines()[:8]:
            ln = ln.strip()
            if re.match(rf"^{re.escape(name)}\s*\(", ln):
                ln2 = ln.split("->")[0].split("-->")[0].strip()
                sigs.append({"text": ln2, "params": _sig_names(ln2)})
                if len(sigs) >= 3:
                    break
    return {"signatures": sigs, "doc": doc.strip()[:700]}


def _load_members(module: str, attr: str = ""):
    if module in ("turtle", "tkinter", "Tkinter"):
        try:
            import shim_tk

            kind = "turtle" if module == "turtle" else "tkinter"
            if attr:
                kind += "." + attr
            names = shim_tk.api_names(kind)
            return names or [], None
        except Exception as e:
            return [], str(e)
    if module == "pygame" or module.startswith("pygame."):
        try:
            import shim_pygame

            pg = shim_pygame.install()
            obj = pg
            sub_parts = module.split(".")[1:]
            if attr:
                sub_parts.extend(attr.split("."))
            for part in sub_parts:
                obj = getattr(obj, part)
            names = [
                n
                for n in dir(obj)
                if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))
            ]
            names.sort(key=lambda x: (x.lower(), x))
            return names, None
        except Exception as e:
            return [], str(e) or e.__class__.__name__
    try:
        mod = builtins if module in ("builtins", "__builtins__") else importlib.import_module(module)
        obj = mod
        if attr:
            for part in attr.split("."):
                obj = getattr(obj, part)
        names = [
            n
            for n in dir(obj)
            if not n.startswith("_") or (n.startswith("__") and n.endswith("__"))
        ]
        names.sort(key=lambda x: (x.lower(), x))
        return names, None
    except Exception as e:
        return [], str(e) or e.__class__.__name__


def _translate_syntax_msg(msg: str, is_indent: bool) -> str:
    m = (msg or "").strip()
    low = m.lower()
    if "expected ':'" in low:
        return "ينقص نقطتان رأسيتان (:) في نهاية السطر"
    if "unexpected indent" in low:
        return "مسافة بادئة غير متوقعة في بداية السطر"
    if "expected an indented block" in low:
        return "مطلوب مسافة بادئة (4 مسافات) بعد هذا السطر"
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
        return "خطأ في المسافة البادئة: " + m
    return m or "خطأ في الصياغة"


def _error_span(line_text: str, col: int, end_col: int | None, is_indent: bool):
    n = len(line_text)
    if is_indent:
        ws = len(line_text) - len(line_text.lstrip(" \t"))
        if ws > 0:
            return (0, ws)
        return (0, max(1, min(n, 4)))
    c = max(0, min(col, max(0, n - 1))) if n > 0 else 0
    if end_col is not None and end_col > c:
        return (c, min(n, end_col))
    # حاول تحديد الكلمة أو الرمز الخطأ بدقة
    if n > 0:
        m = re.match(r"[A-Za-z_]\w*|\S+", line_text[c:])
        if m:
            return (c, min(n, c + len(m.group(0))))
    return (c, min(max(n, 1), c + 1))


def _collect_target_names(node, target_set):
    if isinstance(node, ast.Name):
        target_set.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _collect_target_names(elt, target_set)
    elif isinstance(node, ast.Starred):
        _collect_target_names(node.value, target_set)


def _find_undefined_names(tree):
    # لا تُظهر تحذيرات إن استُخدم import * أو exec/eval لتفادي الإنذارات الكاذبة
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                return []
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exec", "eval"):
            return []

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
                col_idx = max(0, node.col_offset or 0)
                end_idx = getattr(node, "end_col_offset", None) or (col_idx + len(node.id))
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


def cmd_lint(req):
    code = str(req.get("code", ""))[:200000]
    errors = []
    try:
        compile(code, "<editor>", "exec")
    except SyntaxError as e:
        is_indent = isinstance(e, (IndentationError, TabError))
        ln = max(0, (e.lineno or 1) - 1)
        lines = code.splitlines()
        line_text = lines[ln] if ln < len(lines) else (e.text or "").rstrip("\r\n")
        raw_col = max(0, (e.offset or 1) - 1)
        raw_end = getattr(e, "end_offset", None)
        end_col = (raw_end - 1) if isinstance(raw_end, int) and raw_end > (e.offset or 1) else None
        fc, tc = _error_span(line_text, raw_col, end_col, is_indent)
        errors.append(
            {
                "line": ln,
                "col": fc,
                "endCol": tc,
                "kind": "indent" if is_indent else "syntax",
                "msg": _translate_syntax_msg(e.msg or "", is_indent),
                "text": (e.text or "").rstrip(),
            }
        )
        return {"ok": True, "errors": errors}
    except (ValueError, OverflowError) as e:
        errors.append({"line": 0, "col": 0, "endCol": 1, "kind": "syntax", "msg": str(e), "text": ""})
        return {"ok": True, "errors": errors}
    except Exception:
        return {"ok": True, "errors": errors}

    # فحص تحذيري محافظ للأسماء غير المعرّفة بعد نجاح التحقق النحوي
    try:
        tree = ast.parse(code, "<editor>")
        errors.extend(_find_undefined_names(tree))
    except Exception:
        pass
    return {"ok": True, "errors": errors}


def cmd_modules(_req):
    names = set(getattr(sys, "stdlib_module_names", ()))
    try:
        for m in pkgutil.iter_modules():
            if m.name and not m.name.startswith("_"):
                names.add(m.name)
    except Exception:
        pass
    for extra in (
        "turtle", "tkinter", "pygame",
        "pygame.display", "pygame.draw", "pygame.event", "pygame.key",
        "pygame.mouse", "pygame.font", "pygame.time", "pygame.image",
        "pygame.transform", "pygame.sprite", "pygame.mixer", "pygame.math",
        "pygame.mask", "pygame.gfxdraw", "pygame.locals", "pygame.constants",
        "pygame.version", "pygame.joystick", "pygame.cursors", "pygame.scrap",
    ):
        names.add(extra)
    return {"ok": True, "modules": sorted(names, key=str.lower)}


def cmd_complete(req):
    modules = str(req.get("modules", "")).strip()
    if modules:
        out = {}
        for name in [x.strip() for x in modules.split(",") if x.strip()][:40]:
            if not re.fullmatch(r"[A-Za-z_][\w.]*", name):
                continue
            members, _err = _load_members(name)
            out[name] = members or []
        return {"ok": True, "modules": out}

    module = str(req.get("module", "")).strip()
    attr = str(req.get("attr", "")).strip()
    if not re.fullmatch(r"[A-Za-z_][\w.]*", module or ""):
        return {"ok": False, "error": "اسم وحدة غير صالح"}
    if attr and not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", attr):
        attr = ""
    members, err = _load_members(module, attr)
    return {
        "ok": True,
        "module": module,
        "attr": attr or None,
        "members": members or [],
        "pending": False,
        "missing": bool(err),
        "error": err if err else None,
    }


def cmd_imports(req):
    names = str(req.get("modules", ""))
    out = {}
    for raw in [x.strip() for x in names.split(",") if x.strip()][:40]:
        if not re.fullmatch(r"[A-Za-z_][\w.]*", raw):
            continue
        top = raw.split(".")[0]
        if top in ("turtle", "tkinter", "Tkinter", "pygame", "builtins", "__future__"):
            out[raw] = {"installed": True, "stdlib": True, "error": None}
            continue
        stdlib = top in getattr(sys, "stdlib_module_names", ())
        try:
            spec = importlib.util.find_spec(top)
            installed = spec is not None
            err = None
        except Exception as e:
            installed = False
            err = str(e) or e.__class__.__name__
        out[raw] = {"installed": installed, "stdlib": stdlib, "error": err}
    return {"ok": True, "modules": out}


def cmd_signature(req):
    module = str(req.get("module", "builtins")).strip() or "builtins"
    name = str(req.get("name", "")).strip()
    if not re.fullmatch(r"[A-Za-z_][\w.]*", module) or not re.fullmatch(r"[A-Za-z_][\w.]*", name):
        return {"ok": False, "error": "اسم غير صالح"}
    try:
        if module == "builtins":
            mod = builtins
        elif module in ("turtle", "tkinter", "Tkinter"):
            import shim_tk as mod
        elif module == "pygame" or module.startswith("pygame."):
            import shim_pygame
            mod = shim_pygame.install()
            for sp in module.split(".")[1:]:
                mod = getattr(mod, sp)
        else:
            mod = importlib.import_module(module)
        obj = mod
        for part in name.split("."):
            obj = getattr(obj, part)
        return {"ok": True, "module": module, "name": name, **_signature_info(name.split(".")[-1], obj)}
    except Exception as e:
        return {"ok": True, "module": module, "name": name, "signatures": [], "doc": "", "error": str(e)}


def cmd_packages(req):
    q = str(req.get("q", "")).strip().lower()
    items = {}
    try:
        for m in pkgutil.iter_modules():
            if m.name and not m.name.startswith("_"):
                items[m.name] = {"name": m.name}
    except Exception:
        pass
    try:
        from importlib import metadata

        for dist in metadata.distributions():
            nm = dist.metadata.get("Name") or ""
            if not nm:
                continue
            items[nm.lower()] = {
                "name": nm,
                "version": dist.version,
                "summary": (dist.metadata.get("Summary") or "")[:100],
            }
    except Exception:
        pass
    out = list(items.values())
    if q:
        out = [p for p in out if q in p["name"].lower() or q in (p.get("summary") or "").lower()]
    out.sort(key=lambda p: p["name"].lower())
    return {"ok": True, "count": len(out), "packages": out[:500]}


def cmd_pypi_popular(_req):
    try:
        from pyra_pypi_top import POPULAR

        return {
            "ok": True,
            "popular": [[n, s, v] for n, s, v in POPULAR],
        }
    except Exception as e:
        return {"ok": True, "popular": [], "error": str(e)}


COMMANDS = {
    "lint": cmd_lint,
    "modules": cmd_modules,
    "complete": cmd_complete,
    "imports": cmd_imports,
    "signature": cmd_signature,
    "packages": cmd_packages,
    "pypi_popular": cmd_pypi_popular,
}


def main():
    raw = sys.stdin.read()
    req = json.loads(raw or "{}")
    cmd = req.get("cmd", "")
    fn = COMMANDS.get(cmd)
    if not fn:
        print(json.dumps({"ok": False, "error": f"unknown command: {cmd}"}, ensure_ascii=False))
        return
    res = fn(req)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
