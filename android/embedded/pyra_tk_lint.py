"""
pyra_tk_lint.py — محلل AST ساكن لتوافق tkinter/ttk في PyMo IDE.

لا ينفّذ كود المستخدم أبدًا؛ يمسح استدعاءات tkinter/ttk/filedialog/canvas ويعيد
تحذيرات توافق (partial / missing / na) مع اقتراح إصلاح سريع (Quick Fix).
"""

import ast

# قاعدة بيانات التوافق الساكن: مفتاح → (المستوى، الرسالة، اقتراح الحل)
# المستويات: "info" | "warn"
_MODULE_CALL_RULES = {
    "filedialog.askopenfilename": (
        "warn",
        "filedialog.askopenfilename غير مدعوم مباشرة على أندرويد (Scoped Storage)",
        "استخدم مسارًا نسبيًا داخل مجلد المشروع أو input() لطلب اسم الملف",
    ),
    "filedialog.askopenfilenames": (
        "warn",
        "filedialog.askopenfilenames غير مدعوم مباشرة على أندرويد",
        "اقرأ الملفات من مجلد المشروع عبر os.listdir('.')",
    ),
    "filedialog.asksaveasfilename": (
        "warn",
        "filedialog.asksaveasfilename غير مدعوم مباشرة على أندرويد",
        "احفظ الملف مباشرة داخل مجلد المشروع (مثال: open('output.txt', 'w'))",
    ),
    "filedialog.askdirectory": (
        "warn",
        "filedialog.askdirectory غير مدعوم مباشرة على أندرويد",
        "استخدم os.getcwd() كمجلد عمل افتراضي",
    ),
}

_METHOD_RULES = {
    "grab_set_global": (
        "warn",
        "grab_set_global لا معنى له على شاشات الهاتف",
        "يمكن إزالته أو استخدام grab_set() داخل النافذة الحالية فقط",
    ),
    "overrideredirect": (
        "warn",
        "overrideredirect غير مؤثر داخل نافذة WebView على الهاتف",
        "تجاهله بأمان؛ نافذة PyMo تدير الإطار تلقائيًا",
    ),
    "tk_focusFollowsMouse": (
        "warn",
        "tk_focusFollowsMouse مخصص لمؤشر الفأرة على سطح المكتب",
        "لا حاجة له على شاشات اللمس",
    ),
    "iconbitmap": (
        "warn",
        "iconbitmap (.ico) غير مدعوم على أندرويد",
        "يمكن حذفه بأمان أو استخدام عنوان واضح للنافذة عبر title()",
    ),
    "option_readfile": (
        "warn",
        "option_readfile غير مدعوم حاليًا؛ يُتجاهل بأمان",
        "استخدم option_add('*Font', ...) أو ttk.Style().configure(...) بدل ملف خارجي",
    ),
    "wm_iconbitmap": (
        "warn",
        "wm_iconbitmap (.ico) غير مدعوم على أندرويد",
        "يمكن حذفه بأمان دون التأثير على عمل التطبيق",
    ),
    "wait_visibility": (
        "warn",
        "wait_visibility يُنفَّذ فورًا في PyMo كإجراء آمن",
        "يمكن استخدام update_idletasks() عند الحاجة لتحديث الواجهة",
    ),
    "post": (
        "warn",
        "Menu.post غير مدعوم كقائمة منبثقة أصلية على الهاتف",
        "استخدم Button أو ttk.Combobox أو Toplevel كبديل أوضح للمس",
    ),
    "tk_popup": (
        "warn",
        "Menu.tk_popup غير مدعوم كقائمة سياق أصلية على الهاتف",
        "استخدم نافذة Toplevel أو أزرار إجراءات مرئية",
    ),
    "scan_mark": (
        "warn",
        "Canvas.scan_mark غير مدعوم حاليًا في المتصفح",
        "استخدم أحداث التمرير أو أزرار تحريك بسيطة",
    ),
    "scan_dragto": (
        "warn",
        "Canvas.scan_dragto غير مدعوم حاليًا في المتصفح",
        "استخدم أحداث <B1-Motion> أو canvas.move() بدلًا منه",
    ),
}

_IMPORT_HINTS = {
    "tkinter.tix": (
        "warn",
        "tkinter.tix مهملة وغير مدعومة على أندرويد",
        "استبدلها بعناصر tkinter.ttk الحديثة (Notebook, Treeview, Combobox)",
    ),
    "tkinter.dnd": (
        "warn",
        "tkinter.dnd غير مدعومة على أندرويد",
        "استخدم أحداث اللمس/السحب على Canvas إن لزم",
    ),
}

# أسماء عناصر tk/ttk المدعومة بالكامل لتفادي ضجيج غير ضروري
_TK_COMPAT_OK_WIDGETS = {
    "Tk", "Toplevel", "Frame", "LabelFrame", "Labelframe", "Label", "Button",
    "Entry", "Text", "Canvas", "Listbox", "Scrollbar", "Checkbutton",
    "Radiobutton", "Scale", "Spinbox", "Menu", "Message", "PanedWindow",
    "Combobox", "Notebook", "Treeview", "Progressbar", "Separator", "Style",
    "ScrolledText", "PhotoImage", "Font",
}


def check_tk_compat(tree):
    """يمسح شجرة AST ويعيد قائمة تحذيرات توافق tkinter/ttk."""
    if tree is None:
        return []
    uses_tk = False
    fd_aliases = set()
    tk_aliases = set()
    direct_fd_funcs = {}
    warnings = []
    seen = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                asname = alias.asname or name.split(".")[-1]
                if name in ("tkinter", "Tkinter"):
                    uses_tk = True
                    tk_aliases.add(asname)
                elif name == "tkinter.filedialog":
                    uses_tk = True
                    fd_aliases.add(asname)
                elif name.startswith("tkinter."):
                    uses_tk = True
                    if name in _IMPORT_HINTS:
                        sev, msg, fix = _IMPORT_HINTS[name]
                        key = (node.lineno, name)
                        if key not in seen:
                            seen.add(key)
                            warnings.append({
                                "line": max(0, (node.lineno or 1) - 1),
                                "col": max(0, getattr(node, "col_offset", 0)),
                                "endCol": max(1, getattr(node, "end_col_offset", getattr(node, "col_offset", 0) + len(name))),
                                "kind": "tk_compat",
                                "severity": sev,
                                "msg": f"توافق PyMo: {msg} — الحل: {fix}",
                                "quickFix": fix,
                            })
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod in ("tkinter", "Tkinter"):
                uses_tk = True
                for alias in node.names:
                    if alias.name == "filedialog":
                        fd_aliases.add(alias.asname or "filedialog")
            elif mod == "tkinter.filedialog":
                uses_tk = True
                for alias in node.names:
                    direct_fd_funcs[alias.asname or alias.name] = alias.name
            elif mod in _IMPORT_HINTS:
                uses_tk = True
                sev, msg, fix = _IMPORT_HINTS[mod]
                key = (node.lineno, mod)
                if key not in seen:
                    seen.add(key)
                    warnings.append({
                        "line": max(0, (node.lineno or 1) - 1),
                        "col": max(0, getattr(node, "col_offset", 0)),
                        "endCol": max(1, getattr(node, "end_col_offset", getattr(node, "col_offset", 0) + len(mod))),
                        "kind": "tk_compat",
                        "severity": sev,
                        "msg": f"توافق PyMo: {msg} — الحل: {fix}",
                        "quickFix": fix,
                    })
            elif mod.startswith("tkinter."):
                uses_tk = True

    if not uses_tk:
        return warnings

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        rule_hit = None
        if isinstance(func, ast.Name) and func.id in direct_fd_funcs:
            orig = direct_fd_funcs[func.id]
            rule_hit = _MODULE_CALL_RULES.get(f"filedialog.{orig}")
        elif isinstance(func, ast.Attribute):
            attr = func.attr
            # filedialog.askopenfilename(...) أو tk.filedialog.askopenfilename(...)
            if isinstance(func.value, ast.Name) and func.value.id in fd_aliases:
                rule_hit = _MODULE_CALL_RULES.get(f"filedialog.{attr}")
            elif (isinstance(func.value, ast.Attribute)
                  and func.value.attr == "filedialog"
                  and isinstance(func.value.value, ast.Name)
                  and func.value.value.id in tk_aliases):
                rule_hit = _MODULE_CALL_RULES.get(f"filedialog.{attr}")
            elif attr in _METHOD_RULES:
                rule_hit = _METHOD_RULES[attr]
            # تحذير لطيف عند استخدام ttk.Style().theme_use('vista'/'xpnative'/'aqua')
            elif attr == "theme_use" and node.args and isinstance(node.args[0], ast.Constant):
                th = str(node.args[0].value).lower()
                if th in ("vista", "xpnative", "winnative", "aqua"):
                    rule_hit = (
                        "warn",
                        f"ثيم ttk '{th}' خاص بنظام سطح المكتب ولن يطابق شكله على أندرويد",
                        "استخدم 'clam' أو 'default' أو خصّص الألوان عبر Style.configure()",
                    )
        if rule_hit:
            sev, msg, fix = rule_hit
            ln = max(0, (getattr(node, "lineno", 1) or 1) - 1)
            col = max(0, getattr(func, "col_offset", 0))
            end_col = getattr(func, "end_col_offset", None) or (col + 12)
            key = (ln, col, msg)
            if key in seen:
                continue
            seen.add(key)
            warnings.append({
                "line": ln,
                "col": col,
                "endCol": max(col + 1, end_col),
                "kind": "tk_compat",
                "severity": sev,
                "msg": f"توافق PyMo: {msg} — الحل: {fix}",
                "quickFix": fix,
            })

    warnings.sort(key=lambda x: (x["line"], x["col"]))
    return warnings
