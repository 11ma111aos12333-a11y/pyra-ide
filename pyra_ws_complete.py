"""Safe, pure-stdlib AST analyzer for local workspace Python imports & autocomplete.

Never executes user code: parses workspace .py files with ast.parse (with a small
line-based fallback if a file is mid-edit with a SyntaxError), enforces strict
realpath confinement inside ws_root, and invalidates caches automatically via
(mtime_ns, size).
"""

import ast
import os
import re
import threading

_SKIP_DIRS = frozenset({
    "__pycache__", "sitepkg", "tmp", "cache", "node_modules",
    "venv", ".venv", ".git", ".idea", ".vscode",
    "Android", "DCIM", "Pictures", "Movies", "Music",
    "Notifications", "Ringtones", "Alarms", "Podcasts", "Audiobooks",
})
_MAX_DEPTH = 4
_MAX_MODULES = 300
_MAX_ENTRIES = 600
_MAX_FILE_BYTES = 512 * 1024
_MAX_MOD_NAME_LEN = 160

_CACHE_LOCK = threading.Lock()
_AST_CACHE = {}   # real_path -> (mtime_ns, size, parsed_data)


def is_valid_module_name(name):
    if not name or len(name) > _MAX_MOD_NAME_LEN:
        return False
    parts = name.split(".")
    if len(parts) > 8:
        return False
    return all(bool(p) and p.isidentifier() for p in parts)


def is_valid_attr_path(attr):
    if not attr:
        return True
    if len(attr) > _MAX_MOD_NAME_LEN:
        return False
    parts = attr.split(".")
    if len(parts) > 8:
        return False
    return all(bool(p) and p.isidentifier() for p in parts)


def _inside_root(real_root, candidate):
    try:
        real_cand = os.path.realpath(candidate)
    except Exception:
        return None
    if real_cand == real_root or not real_cand.startswith(real_root + os.sep):
        return None
    return real_cand


def resolve_ws_module(ws_root, mod_name):
    """Return realpath to <mod>.py or <mod>/__init__.py strictly inside ws_root, or None."""
    if not ws_root or not is_valid_module_name(mod_name):
        return None
    try:
        real_root = os.path.realpath(ws_root)
    except Exception:
        return None
    if not os.path.isdir(real_root):
        return None
    parts = mod_name.split(".")
    rel_base = os.path.join(real_root, *parts)
    for candidate in (rel_base + ".py", os.path.join(rel_base, "__init__.py")):
        real_cand = _inside_root(real_root, candidate)
        if real_cand and os.path.isfile(real_cand):
            return real_cand
    return None


def list_ws_modules(ws_root):
    """Return sorted list of importable Python module names inside ws_root."""
    if not ws_root:
        return []
    try:
        real_root = os.path.realpath(ws_root)
    except Exception:
        return []
    if not os.path.isdir(real_root):
        return []

    found = set()
    scanned = [0]

    def _walk(cur_dir, prefix_parts, depth):
        if depth > _MAX_DEPTH or len(found) >= _MAX_MODULES or scanned[0] >= _MAX_ENTRIES:
            return
        try:
            entries = sorted(os.scandir(cur_dir), key=lambda e: e.name.lower())
        except OSError:
            return
        for entry in entries:
            if len(found) >= _MAX_MODULES or scanned[0] >= _MAX_ENTRIES:
                return
            scanned[0] += 1
            nm = entry.name
            if nm.startswith(".") or nm in _SKIP_DIRS:
                continue
            try:
                if entry.is_file(follow_symlinks=False) and nm.endswith(".py"):
                    stem = nm[:-3]
                    if stem == "__init__":
                        continue
                    if stem.isidentifier():
                        found.add(".".join(prefix_parts + [stem]))
                elif entry.is_dir(follow_symlinks=False):
                    if not nm.isidentifier():
                        continue
                    init_py = os.path.join(entry.path, "__init__.py")
                    sub_parts = prefix_parts + [nm]
                    if os.path.isfile(init_py) and _inside_root(real_root, init_py):
                        found.add(".".join(sub_parts))
                        _walk(entry.path, sub_parts, depth + 1)
                    elif depth == 0:
                        # Also allow namespace-style package folders containing .py files
                        try:
                            has_py = any(
                                x.endswith(".py") and not x.startswith(".")
                                for x in os.listdir(entry.path)
                            )
                        except OSError:
                            has_py = False
                        if has_py:
                            _walk(entry.path, sub_parts, depth + 1)
            except OSError:
                continue

    _walk(real_root, [], 0)
    return sorted(found, key=lambda s: (s.lower(), s))


def _target_names(node):
    """Yield assigned identifier names from an assignment target AST node."""
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            yield from _target_names(elt)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


def _self_attr_name(node):
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in ("self", "cls")
    ):
        return node.attr
    return None


def _base_expr_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _base_expr_name(node.value)
        if parent:
            return parent + "." + node.attr
    return None


def _call_callee_name(node):
    if isinstance(node, ast.Call):
        return _base_expr_name(node.func)
    return None


def _format_ast_sig(name, func_node, drop_first=False):
    args = func_node.args
    parts = []
    pos_only = list(getattr(args, "posonlyargs", ()))
    reg_args = list(args.args)
    all_pos = pos_only + reg_args
    defaults = list(args.defaults)
    default_offset = len(all_pos) - len(defaults)
    param_names = []

    def _fmt_arg(a, default_node=None):
        s = a.arg
        if a.annotation is not None:
            try:
                s += ": " + ast.unparse(a.annotation)
            except Exception:
                pass
        if default_node is not None:
            try:
                s += "=" + ast.unparse(default_node)
            except Exception:
                s += "=..."
        return s

    start_idx = 1 if (drop_first and all_pos and all_pos[0].arg in ("self", "cls")) else 0
    for idx in range(start_idx, len(all_pos)):
        a = all_pos[idx]
        d = defaults[idx - default_offset] if idx >= default_offset else None
        parts.append(_fmt_arg(a, d))
        param_names.append(a.arg)
        if pos_only and idx == len(pos_only) - 1:
            parts.append("/")
    if args.vararg is not None:
        parts.append("*" + args.vararg.arg)
        param_names.append(args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(_fmt_arg(a, d))
        param_names.append(a.arg)
    if args.kwarg is not None:
        parts.append("**" + args.kwarg.arg)
        param_names.append(args.kwarg.arg)

    ret = ""
    if getattr(func_node, "returns", None) is not None:
        try:
            ret = " -> " + ast.unparse(func_node.returns)
        except Exception:
            pass
    sig_str = f"{name}({', '.join(parts)}){ret}"
    return {"text": sig_str, "params": param_names}


def _extract_class_info(cls_node):
    members = set()
    methods = {}
    nested_classes = {}
    instance_vars = {}
    bases = []
    for b in cls_node.bases:
        bn = _base_expr_name(b)
        if bn:
            bases.append(bn)
    doc = ""
    try:
        doc = ast.get_docstring(cls_node) or ""
    except Exception:
        doc = ""

    for stmt in cls_node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members.add(stmt.name)
            try:
                fdoc = ast.get_docstring(stmt) or ""
            except Exception:
                fdoc = ""
            drop = True
            for dec in stmt.decorator_list:
                dn = _base_expr_name(dec)
                if dn == "staticmethod":
                    drop = False
                    break
            methods[stmt.name] = {
                "sig": _format_ast_sig(stmt.name, stmt, drop_first=drop),
                "doc": fdoc[:700],
            }
            # Collect self.<attr> assignments inside any method
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        an = _self_attr_name(t)
                        if an:
                            members.add(an)
                            cn = _call_callee_name(sub.value)
                            if cn:
                                instance_vars[an] = cn
                elif isinstance(sub, ast.AnnAssign):
                    an = _self_attr_name(sub.target)
                    if an:
                        members.add(an)
                        ann = _base_expr_name(sub.annotation)
                        if ann:
                            instance_vars[an] = ann
        elif isinstance(stmt, ast.ClassDef):
            members.add(stmt.name)
            nested_classes[stmt.name] = _extract_class_info(stmt)
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                for nm in _target_names(t):
                    members.add(nm)
        elif isinstance(stmt, ast.AnnAssign):
            for nm in _target_names(stmt.target):
                members.add(nm)

    return {
        "members": members,
        "methods": methods,
        "classes": nested_classes,
        "bases": bases,
        "doc": doc[:700],
        "instance_vars": instance_vars,
    }


def _resolve_relative_import(mod_name, is_package, level, target_mod):
    if level <= 0:
        return target_mod or ""
    parts = mod_name.split(".")
    base_parts = parts if is_package else parts[:-1]
    trim = level - 1
    if trim > len(base_parts):
        return ""
    if trim:
        base_parts = base_parts[:-trim]
    if target_mod:
        return ".".join(base_parts + target_mod.split("."))
    return ".".join(base_parts)


def _fallback_regex_parse(src):
    """Best-effort parse for files with temporary SyntaxError while the user types."""
    exports = set()
    classes = {}
    functions = {}
    cur_cls = None
    cls_indent = -1
    for line in src.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if cur_cls is not None and indent <= cls_indent:
            cur_cls = None
        cm = re.match(r"^([ \t]*)class[ \t]+([^\W\d]\w*)\s*(?:\(([^)]*)\))?", line)
        if cm and indent == 0:
            cname = cm.group(2)
            bases = [b.strip() for b in (cm.group(3) or "").split(",") if b.strip()]
            classes[cname] = {
                "members": set(),
                "methods": {},
                "classes": {},
                "bases": bases,
                "doc": "",
                "instance_vars": {},
            }
            exports.add(cname)
            cur_cls = cname
            cls_indent = indent
            continue
        fm = re.match(r"^([ \t]*)(?:async[ \t]+)?def[ \t]+([^\W\d]\w*)[ \t]*\(([^)]*)\)", line)
        if fm:
            fname = fm.group(2)
            if cur_cls is not None and indent > cls_indent:
                classes[cur_cls]["members"].add(fname)
                raw_params = [p.strip().split("=")[0].split(":")[0].strip() for p in fm.group(3).split(",") if p.strip()]
                if raw_params and raw_params[0] in ("self", "cls"):
                    raw_params = raw_params[1:]
                classes[cur_cls]["methods"][fname] = {
                    "sig": {"text": f"{fname}({', '.join(raw_params)})", "params": raw_params},
                    "doc": "",
                }
            elif indent == 0:
                exports.add(fname)
                raw_params = [p.strip().split("=")[0].split(":")[0].strip() for p in fm.group(3).split(",") if p.strip()]
                functions[fname] = {
                    "sig": {"text": f"{fname}({', '.join(raw_params)})", "params": raw_params},
                    "doc": "",
                }
            continue
        if cur_cls is not None and indent > cls_indent:
            sm = re.search(r"\b(?:self|cls)\.([^\W\d]\w*)[ \t]*=", line)
            if sm:
                classes[cur_cls]["members"].add(sm.group(1))
            am = re.match(r"^[ \t]+([^\W\d]\w*)[ \t]*(?::[^=]+)?=", line)
            if am and am.group(1) not in ("self", "cls"):
                classes[cur_cls]["members"].add(am.group(1))
        elif indent == 0:
            am = re.match(r"^([^\W\d]\w*)[ \t]*(?::[^=]+)?=", line)
            if am:
                exports.add(am.group(1))
    return {
        "exports": exports,
        "classes": classes,
        "functions": functions,
        "imports": {},      # alias -> (module, attr_or_none)
        "star_imports": [],
        "instances": {},    # var_name -> callee_expr
    }


def _parse_module_file(real_path, mod_name):
    try:
        st = os.stat(real_path)
    except OSError:
        return None
    if st.st_size > _MAX_FILE_BYTES:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        cached = _AST_CACHE.get(real_path)
        if cached and cached[0] == sig[0] and cached[1] == sig[1]:
            return cached[2]

    try:
        with open(real_path, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
    except OSError:
        return None

    is_pkg = os.path.basename(real_path) == "__init__.py"
    try:
        tree = ast.parse(src, filename=real_path)
        exports = set()
        classes = {}
        functions = {}
        imports = {}
        star_imports = []
        instances = {}

        for stmt in tree.body:
            if isinstance(stmt, ast.ClassDef):
                exports.add(stmt.name)
                classes[stmt.name] = _extract_class_info(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                exports.add(stmt.name)
                try:
                    fdoc = ast.get_docstring(stmt) or ""
                except Exception:
                    fdoc = ""
                functions[stmt.name] = {
                    "sig": _format_ast_sig(stmt.name, stmt, drop_first=False),
                    "doc": fdoc[:700],
                }
            elif isinstance(stmt, ast.Assign):
                callee = _call_callee_name(stmt.value)
                for t in stmt.targets:
                    for nm in _target_names(t):
                        exports.add(nm)
                        if callee:
                            instances[nm] = callee
            elif isinstance(stmt, ast.AnnAssign):
                callee = _call_callee_name(stmt.value) if stmt.value is not None else None
                ann_name = _base_expr_name(stmt.annotation)
                for nm in _target_names(stmt.target):
                    exports.add(nm)
                    if callee:
                        instances[nm] = callee
                    elif ann_name and ann_name[0:1].isupper():
                        instances[nm] = ann_name
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    target_mod = alias.name if alias.asname else alias.name.split(".")[0]
                    exports.add(bound)
                    imports[bound] = (target_mod, None)
            elif isinstance(stmt, ast.ImportFrom):
                base_mod = _resolve_relative_import(mod_name, is_pkg, stmt.level, stmt.module or "")
                if not base_mod:
                    continue
                for alias in stmt.names:
                    if alias.name == "*":
                        star_imports.append(base_mod)
                    else:
                        bound = alias.asname or alias.name
                        exports.add(bound)
                        imports[bound] = (base_mod, alias.name)
            elif isinstance(stmt, ast.If):
                # Support `if TYPE_CHECKING:` or simple guarded defs/imports
                for sub in stmt.body:
                    if isinstance(sub, ast.ClassDef):
                        exports.add(sub.name)
                        classes[sub.name] = _extract_class_info(sub)
                    elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        exports.add(sub.name)
                        functions[sub.name] = {
                            "sig": _format_ast_sig(sub.name, sub, drop_first=False),
                            "doc": (ast.get_docstring(sub) or "")[:700],
                        }
                    elif isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            for nm in _target_names(t):
                                exports.add(nm)
                    elif isinstance(sub, ast.ImportFrom):
                        base_mod = _resolve_relative_import(mod_name, is_pkg, sub.level, sub.module or "")
                        if base_mod:
                            for alias in sub.names:
                                if alias.name != "*":
                                    bound = alias.asname or alias.name
                                    exports.add(bound)
                                    imports[bound] = (base_mod, alias.name)

        data = {
            "exports": exports,
            "classes": classes,
            "functions": functions,
            "imports": imports,
            "star_imports": star_imports,
            "instances": instances,
        }
    except SyntaxError:
        data = _fallback_regex_parse(src)
    except Exception:
        return None

    with _CACHE_LOCK:
        if len(_AST_CACHE) > 256:
            _AST_CACHE.clear()
        _AST_CACHE[real_path] = (sig[0], sig[1], data)
    return data


def _filter_and_sort(names):
    cleaned = [
        n for n in names
        if n and (not n.startswith("_") or (n.startswith("__") and n.endswith("__")))
    ]
    return sorted(set(cleaned), key=lambda s: (s.lower(), s))


def _resolve_class_info(ws_root, mod_name, cls_expr, _visited=None):
    if _visited is None:
        _visited = set()
    key = (mod_name, cls_expr)
    if key in _visited or len(_visited) > 16:
        return None, None
    _visited.add(key)

    real_path = resolve_ws_module(ws_root, mod_name)
    if not real_path:
        return None, None
    data = _parse_module_file(real_path, mod_name)
    if not data:
        return None, None

    parts = cls_expr.split(".")
    head = parts[0]
    rest = parts[1:]

    # Local class in this module
    if head in data["classes"]:
        cinfo = data["classes"][head]
        for p in rest:
            if p in cinfo["classes"]:
                cinfo = cinfo["classes"][p]
            else:
                return None, None
        return cinfo, (mod_name, data)

    # Follow imported class or module re-export
    if head in data["imports"]:
        tgt_mod, tgt_attr = data["imports"][head]
        if tgt_attr:
            next_expr = tgt_attr + ("." + ".".join(rest) if rest else "")
            return _resolve_class_info(ws_root, tgt_mod, next_expr, _visited)
        elif rest:
            return _resolve_class_info(ws_root, tgt_mod, ".".join(rest), _visited)

    # Check star imports
    for smod in data["star_imports"]:
        if resolve_ws_module(ws_root, smod):
            ci, ctx = _resolve_class_info(ws_root, smod, cls_expr, _visited)
            if ci is not None:
                return ci, ctx

    return None, None


def _collect_class_members(ws_root, mod_name, cls_info, mod_data, _visited=None):
    if _visited is None:
        _visited = set()
    out = set(cls_info["members"])
    for base in cls_info.get("bases", ()):
        bkey = (mod_name, base)
        if bkey in _visited or len(_visited) > 16:
            continue
        _visited.add(bkey)
        binfo, bctx = _resolve_class_info(ws_root, mod_name, base, set())
        if binfo is not None and bctx is not None:
            bmod, bdata = bctx
            out.update(_collect_class_members(ws_root, bmod, binfo, bdata, _visited))
    return out


def _submodules_of(ws_root, mod_name):
    """If mod_name is a package dir inside ws_root, return direct child module names."""
    if not ws_root or not is_valid_module_name(mod_name):
        return set()
    real_root = os.path.realpath(ws_root)
    pkg_dir = _inside_root(real_root, os.path.join(real_root, *mod_name.split(".")))
    if not pkg_dir or not os.path.isdir(pkg_dir):
        return set()
    out = set()
    try:
        for entry in os.scandir(pkg_dir):
            nm = entry.name
            if nm.startswith(".") or nm in _SKIP_DIRS:
                continue
            if entry.is_file(follow_symlinks=False) and nm.endswith(".py"):
                stem = nm[:-3]
                if stem != "__init__" and stem.isidentifier():
                    out.add(stem)
            elif entry.is_dir(follow_symlinks=False) and nm.isidentifier():
                if os.path.isfile(os.path.join(entry.path, "__init__.py")):
                    out.add(nm)
    except OSError:
        pass
    return out


def is_ws_module(ws_root, mod_name):
    """True if mod_name resolves to a Python file or package directory inside ws_root."""
    if not ws_root or not is_valid_module_name(mod_name):
        return False
    if resolve_ws_module(ws_root, mod_name) is not None:
        return True
    return bool(_submodules_of(ws_root, mod_name))


def ws_module_members(ws_root, mod_name, attr="", _visited=None):
    """Return (found: bool, members: list[str]).

    found is True whenever mod_name (or mod_name.attr) belongs to ws_root,
    so callers do NOT fall back to importlib.import_module for local files.
    """
    if not ws_root or not is_valid_module_name(mod_name) or not is_valid_attr_path(attr):
        return False, []
    if _visited is None:
        _visited = set()

    # Handle dotted submodule lookup: module=pkg, attr=sub (or pkg.sub + attr=Class)
    if attr:
        parts = attr.split(".")
        for k in range(len(parts), 0, -1):
            sub_mod = mod_name + "." + ".".join(parts[:k])
            if is_ws_module(ws_root, sub_mod):
                rest_attr = ".".join(parts[k:])
                return ws_module_members(ws_root, sub_mod, rest_attr, _visited)

    real_path = resolve_ws_module(ws_root, mod_name)
    submods = _submodules_of(ws_root, mod_name)
    if real_path is None and not submods:
        return False, []

    if real_path is None:
        # Namespace-style directory without __init__.py
        return True, _filter_and_sort(submods) if not attr else []

    data = _parse_module_file(real_path, mod_name)
    if data is None:
        return True, _filter_and_sort(submods) if not attr else []

    if not attr:
        out = set(data["exports"]) | submods
        for smod in data["star_imports"]:
            if smod in _visited or len(_visited) > 12:
                continue
            _visited.add(smod)
            ok, smembers = ws_module_members(ws_root, smod, "", _visited)
            if ok:
                out.update(smembers)
        return True, _filter_and_sort(out)

    # attr is specified: class, nested class, imported class/module, or module-level instance
    vkey = (mod_name, attr)
    if vkey in _visited or len(_visited) > 16:
        return True, []
    _visited.add(vkey)

    parts = attr.split(".")
    head = parts[0]
    rest = parts[1:]

    # Direct class (or nested class)
    if head in data["classes"]:
        cinfo = data["classes"][head]
        for p in rest:
            if p in cinfo["classes"]:
                cinfo = cinfo["classes"][p]
            else:
                return True, []
        return True, _filter_and_sort(_collect_class_members(ws_root, mod_name, cinfo, data, set()))

    # Top-level instance variable: hero = Hero() -> resolve Hero's members
    if head in data["instances"]:
        callee = data["instances"][head]
        cinfo, cctx = _resolve_class_info(ws_root, mod_name, callee, set())
        if cinfo is not None and cctx is not None:
            for p in rest:
                if p in cinfo["classes"]:
                    cinfo = cinfo["classes"][p]
                elif p in cinfo.get("instance_vars", {}):
                    sub_ci, sub_ctx = _resolve_class_info(ws_root, cctx[0], cinfo["instance_vars"][p], set())
                    if sub_ci is None:
                        return True, []
                    cinfo, cctx = sub_ci, sub_ctx
                else:
                    return True, []
            return True, _filter_and_sort(_collect_class_members(ws_root, cctx[0], cinfo, cctx[1], set()))

    # Re-exported import inside this module
    if head in data["imports"]:
        tgt_mod, tgt_attr = data["imports"][head]
        if is_ws_module(ws_root, tgt_mod):
            if tgt_attr:
                next_attr = tgt_attr + ("." + ".".join(rest) if rest else "")
            else:
                next_attr = ".".join(rest)
            return ws_module_members(ws_root, tgt_mod, next_attr, _visited)

    # Check star-imported local modules
    for smod in data["star_imports"]:
        if is_ws_module(ws_root, smod):
            ok, smembers = ws_module_members(ws_root, smod, attr, _visited)
            if ok and smembers:
                return True, smembers

    return True, []


def ws_symbol_signature(ws_root, mod_name, name):
    """Return (found: bool, payload: dict) for a function, class, or method in ws_root."""
    if not ws_root or not is_valid_module_name(mod_name) or not is_valid_attr_path(name):
        return False, None
    real_path = resolve_ws_module(ws_root, mod_name)
    if real_path is None:
        return False, None
    data = _parse_module_file(real_path, mod_name)
    if not data:
        return True, {"module": mod_name, "name": name, "signatures": [], "doc": ""}

    parts = name.split(".")
    if len(parts) == 1:
        sym = parts[0]
        if sym in data["functions"]:
            fn = data["functions"][sym]
            return True, {"module": mod_name, "name": name, "signatures": [fn["sig"]], "doc": fn["doc"]}
        if sym in data["classes"]:
            cinfo = data["classes"][sym]
            init = cinfo["methods"].get("__init__")
            sigs = []
            if init:
                # Present constructor signature using the class name
                raw_sig = init["sig"]["text"]
                if raw_sig.startswith("__init__("):
                    raw_sig = sym + raw_sig[len("__init__"):]
                sigs.append({"text": raw_sig, "params": init["sig"]["params"]})
            return True, {"module": mod_name, "name": name, "signatures": sigs, "doc": cinfo["doc"]}
        if sym in data["imports"]:
            tgt_mod, tgt_attr = data["imports"][sym]
            if is_ws_module(ws_root, tgt_mod) and tgt_attr:
                return ws_symbol_signature(ws_root, tgt_mod, tgt_attr)
        return True, {"module": mod_name, "name": name, "signatures": [], "doc": ""}

    cls_expr = ".".join(parts[:-1])
    meth = parts[-1]
    cinfo, cctx = _resolve_class_info(ws_root, mod_name, cls_expr, set())
    if cinfo is not None:
        if meth in cinfo["methods"]:
            mi = cinfo["methods"][meth]
            return True, {"module": mod_name, "name": name, "signatures": [mi["sig"]], "doc": mi["doc"]}
        # Check base classes for inherited method signature
        for base in cinfo.get("bases", ()):
            binfo, bctx = _resolve_class_info(ws_root, cctx[0], base, set())
            if binfo and meth in binfo["methods"]:
                mi = binfo["methods"][meth]
                return True, {"module": mod_name, "name": name, "signatures": [mi["sig"]], "doc": mi["doc"]}

    return True, {"module": mod_name, "name": name, "signatures": [], "doc": ""}
