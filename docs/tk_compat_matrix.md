# تدقيق توافق Tkinter / ttk في PyMo IDE (الخطوة 0)

## 1. ملخص التدقيق على النسخة v5.5 (`ee97848`)

بعد فحص المستودع فعليًا (`shim_tk.py`، `android/embedded/shim_tk.py`، `server.py`، `android/embedded/pyra_server.py`، `static/index.html`)، تبيّن أن PyMo **يمتلك بالفعل** بنية أساسية جيدة لمحاكاة `tkinter`/`ttk` على WebView (Canvas + HTML DOM)، وليس خاليًا منها كما كان يُظن في النسخ الأقدم:

- **طريقة التصيير**: يبني `shim_tk.py` شجرة widgets في الذاكرة ويبثها كـ JSON بعلامة `@@PYRA-UI@@` إلى المتصفح (`static/index.html` / `android/embedded/web/index.html`).
- **حلقة الأحداث**: يدير `_ui_loop()` جدولة `after()` وأحداث الأزرار/النقر/المدخلات عبر ملف أحداث مؤقت (`PYRA_UI_EVENTS`) مع قفل `_STATE_LOCK`.
- **عدم الانهيار**: يوجد `_NoopProxy` و`__getattr__` في `_Misc` و`tkinter` و`tkinter.ttk`، ويدعم `PYRA_TK_STRICT`.

### الأخطاء الجذرية الفعلية المكتشفة في v5.5
1. **تخريب تخطيط `grid` في الواجهة (`static/index.html`)**: في `_tkLayoutChildren()` لم تكن عناصر غير مرئية أو غير مُدارة (مثل `Scrollbar` أو `Menu` أو `Frame` مساعد لم يُستدعَ له `grid()`) تُستثنى من `packKids`، فكان مجرد إنشاء `Scrollbar` أو `Menu` يُخرج الحاوية كاملةً من CSS Grid! كما لم تكن مجموعات `uniform` و`pad` مدعومة في `_tkGridTemplate()`.
2. **ابتلاع استثناءات دوال `after()` والأحداث بصمت**: في `_run_after_jobs()` و`_ui_loop()` كان `except Exception: pass` يخفي أي خطأ برمجي حقيقي داخل callback (مثل `KeyError`/`ZeroDivisionError`) دون طباعة traceback.
3. **سباق إلغاء `after_cancel()`**: إذا ألغى المؤقت A المؤقت B في نفس اللحظة، كان B ينفذ لأنه نُقل مسبقًا إلى `due_jobs`.
4. **ثغرات `ttk.Style` و`option_add`**: لم يكن `style.configure("Gold.TButton", ...)` يرث من `"TButton"` ولا من `"."`، ولم يكن `option_add` يطابق أنماط الأصناف مثل `*Label.foreground` أو `*TButton.font`.
5. **أخطاء في أدوات P0/P1**:
   - `Listbox.delete(5)` كان يمرر `5` إلى `_tk_index_to_offset("", 5)` فيُرجع `0` ويحذف العنصر الأول!
   - `Text.index()` كان يُرجع `"1.0"` دائمًا، و`TtkTreeview.heading(col, "text")` يُرجع dict بدل نص، و`Treeview.delete()` لا يحذف الأبناء.
   - `Canvas` يفتقر إلى `tag_raise`/`tag_lower` الفعليين، `gettags`، `find_overlapping`/`find_enclosed`/`find_closest`/`find_above`/`find_below`، `scale`، و`tag_bind`، ودعم `dash`/`arrow` في التصيير.
   - `_NoopProxy` لا يدعم التكرار (`__iter__`/`__len__`/`__int__`/`__float__`) فينهار الكود إن حاول المرور بحلقة `for` على نتيجة دالة غير مدعومة.
   - `simpledialog` و`colorchooser` لم تكنا تفتحان نافذة حوار فعلية في المتصفح رغم أن `messagebox` تفعل ذلك.
   - زر إغلاق النافذة العائمة `✕` لم يكن يستدعي `protocol("WM_DELETE_WINDOW", fn)`.
6. **غياب الفحص الساكن لتوافق Tkinter (AST)**: لم يكن `/api/lint` في `server.py` أو `pyra_server.py` يحذّر قبل التشغيل من استدعاءات `filedialog` أو الميزات الجزئية/المفقودة، ولم تكن مصفوفة التوافق معروضة داخل التطبيق.

## 2. مصفوفة التوافق (بعد ترقية نواة P0/P1)

| الفئة | العنصر / الميزة | الحالة | ملاحظة |
|---|---|---|---|
| **النواة (P0)** | `Tk`, `Toplevel`, `Frame`, `LabelFrame`, `Label`, `Button`, `Entry`, `Text`, `ScrolledText` | ✔ مدعوم | مع `config`/`cget`/`__getitem__`/`__setitem__` |
| **النواة (P0)** | `Checkbutton`, `Radiobutton`, `Scale`, `Spinbox`, `Listbox` | ✔ مدعوم | تم إصلاح `Listbox.delete` و`listvariable` |
| **النواة (P0)** | `Scrollbar` | ◐ جزئي | التمرير عبر المتصفح؛ `set`/`get` متاحان |
| **النواة (P0)** | `Menu` | ◐ جزئي | واجهة API كاملة دون انهيار؛ شريط القوائم العلوي جزئي على الهاتف |
| **النواة (P0)** | `PanedWindow` | ◐ جزئي | يدعم `add(weight=...)` وتخطيط أفقي/رأسي |
| **التخطيط (P0)** | `pack`, `grid`, `place`, `columnconfigure`, `rowconfigure` | ✔ مدعوم | يدعم `weight`, `minsize`, `uniform`, `pad`, `sticky`, `span` + إصلاح خلط الأدوات غير المرئية |
| **الأحداث (P0)** | `after`, `after_idle`, `after_cancel`, `after_info`, `bind`, `unbind`, `protocol` | ✔ مدعوم | تم إصلاح سباق `after_cancel` وإظهار استثناءات callbacks و`WM_DELETE_WINDOW` |
| **المتغيرات (P0)** | `StringVar`, `IntVar`, `DoubleVar`, `BooleanVar`, `trace_add`/`trace` | ✔ مدعوم | آمنة مع الخيوط عبر `_STATE_LOCK` |
| **الخيارات (P0)** | `option_add`, `option_get`, `option_clear`, `option_readfile` | ✔ مدعوم | مطابقة أنماط `*Font` و`*Widget.option` |
| **الأنظمة (P0)** | `bell`, `clipboard_*`, `focus_*`, `winfo_*` | ◐ جزئي | `winfo_*` منطقية و`clipboard` داخل التطبيق |
| **ttk (P1)** | `Style` (وراثة `.` ← `TWidget` ← `Custom.TWidget`, `map`, `theme_use`), `Combobox`, `Notebook`, `Treeview`, `Progressbar`, `Separator`, `Spinbox` | ✔ مدعوم | مع إصلاح `heading`/`delete` في `Treeview` |
| **Canvas (P1)** | `create_*`, `move`, `coords`, `delete`, `itemconfig`, `itemcget`, `bbox`, `tag_raise`/`tag_lower`, `gettags`, `find_*`, `scale`, `tag_bind` | ✔ مدعوم | مع رسم `dash`, `arrow`, نص متعدد الأسطر |
| **الوحدات الفرعية** | `messagebox`, `simpledialog`, `colorchooser`, `font`, `scrolledtext` | ✔ مدعوم | نوافذ حوار HTML تفاعلية في المتصفح |
| **الوحدات الفرعية** | `filedialog` | ◐ جزئي | على أندرويد (Scoped Storage) يُرجع مسارًا فارغًا مع تحذير واضح + اقتراح Quick Fix |
| **غير منطقي على الهاتف** | `grab_set_global`, `overrideredirect`, `tk_focusFollowsMouse`, `iconbitmap(.ico)` | ⛔ تجاهل آمن | لا معنى لها على الهاتف وتعمل كـ no-op دون انهيار |

## 3. القرار المعماري الموصى به

- **تضمين Tcl/Tk حقيقي على أندرويد**: غير عملي حاليًا — يتطلب بناء X11/Wayland أو جسر رسم مخصص، يضخّم حجم الـ APK بعشرات الميجابايت، ويصعب تكييفه مع لمس الهاتف وRTL العربية.
- **الاستمرار في الطبقة المحاكاة (`shim_tk.py`) + الفحص الساكن AST + وضعَي Lenient/Strict**:
  - حجم خفيف جدًا، يدعم العربية وRTL طبيعيًا، متكامل مع WebView وHTML/Canvas، ويعمل فورًا على أندرويد والويب.
  - **أوضاع إضافية مستقبلية**: يمكن دعم وضع **Web App** (FastAPI/Flask/HTML داخل WebView) و**Terminal** بجانب **Tkinter Shim**.
