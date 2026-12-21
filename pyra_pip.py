#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pyra_pip.py — مدير حزم Python نقي (stdlib فقط) كبديل احتياطي عند غياب أداة pip.

يدعم:
- install <pkg>[==ver|>=ver|...] (مع تنزيل الاعتماديات من PyPI JSON API والتحقق من SHA-256)
- uninstall <pkg> (إزالة آمنة عبر ملف RECORD داخل sitepkg فقط)
- list (عرض الحزم المثبتة في sitepkg)
- show <pkg> (عرض بيانات حزمة مثبتة)
- --version / -V

ضوابط الأمان:
- التحقق الصارم من أسماء الحزم وفق PEP 503.
- السماح فقط بالاتصال بـ https://pypi.org و https://files.pythonhosted.org مع منع التحويل لنطاقات أخرى.
- فك ضغط wheels بأمان (منع Zip Slip والروابط الرمزية والملفات الضخمة).
- التحقق من بصمة SHA-256 قبل فك الضغط.
- تقييم شروط requires_dist بأمان دون استخدام eval.
"""

import hashlib
import io
import json
import os
import platform
import re
import shutil
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from email import message_from_string
from email.parser import HeaderParser

VERSION = "1.0.0-pymo"
_ALLOWED_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})
_PKG_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._\-]{0,98}[A-Za-z0-9])?$")
_REQ_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)(?:\[([^\]]*)\])?\s*([^;]*?)(?:;\s*(.*))?$"
)
_SPEC_RE = re.compile(r"^(===|==|!=|<=|>=|~=|<>|<|>)\s*([A-Za-z0-9][A-Za-z0-9._\-+!*]*)$")
_MAX_WHEEL_BYTES = 25 * 1024 * 1024      # 25 MB per wheel
_MAX_EXTRACT_BYTES = 100 * 1024 * 1024   # 100 MB extracted per wheel
_MAX_MEMBERS = 6000
_MAX_PKGS = 40
_META_TIMEOUT = 15
_DL_TIMEOUT = 35
_UA = f"PyMo-PurePip/{VERSION} (Python {sys.version.split()[0]})"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_allowed_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _assert_allowed_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"مخطط رابط غير مسموح به: {parsed.scheme}")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise ValueError(f"مضيف غير مسموح به: {host}")


def _build_opener():
    return urllib.request.build_opener(_SafeRedirectHandler())


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def validate_pkg_name(name: str) -> str:
    n = name.strip()
    if not _PKG_NAME_RE.match(n):
        raise ValueError(f"اسم حزمة غير صالح: {name}")
    return n


def parse_version_tuple(ver: str):
    """تحويل مبسط وآمن لرقم الإصدار للمقارنة."""
    parts = []
    # تجاهل pre/post/local عند المقارنة الأولية مع الاحتفاظ بالترتيب الرقمي
    cleaned = ver.split("+", 1)[0]
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", cleaned.strip())
    if not m:
        return (0,), (0, cleaned)
    nums = tuple(int(x) for x in m.group(1).split("."))
    suffix = m.group(2).strip().lower()
    if not suffix:
        tag = (2, "")
    elif suffix.startswith(("a", "b", "rc", "pre", "dev")):
        tag = (0, suffix)
    else:
        tag = (1, suffix)
    return nums, tag


def _cmp_versions(a: str, b: str) -> int:
    na, ta = parse_version_tuple(a)
    nb, tb = parse_version_tuple(b)
    mlen = max(len(na), len(nb))
    na = na + (0,) * (mlen - len(na))
    nb = nb + (0,) * (mlen - len(nb))
    if na != nb:
        return -1 if na < nb else 1
    if ta != tb:
        return -1 if ta < tb else 1
    return 0


def version_matches(ver: str, spec_str: str) -> bool:
    if not spec_str or not spec_str.strip():
        return True
    s = spec_str.strip().strip("()")
    for clause in s.split(","):
        clause = clause.strip()
        if not clause:
            continue
        m = _SPEC_RE.match(clause)
        if not m:
            continue
        op, target = m.group(1), m.group(2)
        if "*" in target:
            prefix = target.split("*", 1)[0].rstrip(".")
            matched = ver == prefix or ver.startswith(prefix + ".")
            if op in ("==", "==="):
                if not matched:
                    return False
            elif op == "!=":
                if matched:
                    return False
            continue
        cmp_val = _cmp_versions(ver, target)
        if op in ("==", "==="):
            if cmp_val != 0:
                return False
        elif op in ("!=", "<>"):
            if cmp_val == 0:
                return False
        elif op == ">=":
            if cmp_val < 0:
                return False
        elif op == "<=":
            if cmp_val > 0:
                return False
        elif op == ">":
            if cmp_val <= 0:
                return False
        elif op == "<":
            if cmp_val >= 0:
                return False
        elif op == "~=":
            if cmp_val < 0:
                return False
            t_nums = parse_version_tuple(target)[0]
            v_nums = parse_version_tuple(ver)[0]
            if len(t_nums) >= 2:
                if v_nums[: len(t_nums) - 1] != t_nums[: len(t_nums) - 1]:
                    return False
    return True


def _eval_marker(marker: str) -> bool:
    """تقييم آمن ومبسط لشروط البيئة في requires_dist بدون eval."""
    if not marker or not marker.strip():
        return True
    text = marker.strip()
    if "extra" in text:
        return False

    env = {
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "python_full_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "sys_platform": sys.platform,
        "os_name": os.name,
        "platform_system": platform.system(),
        "platform_machine": platform.machine(),
        "implementation_name": sys.implementation.name,
        "platform_python_implementation": platform.python_implementation(),
    }

    def eval_atom(atom: str) -> bool:
        a = atom.strip().strip("()")
        m = re.match(
            r"""^(['"]?)([A-Za-z0-9_.\-]+)\1\s*(==|!=|<=|>=|<|>|in|not\s+in)\s*(['"])([^'"]*)\4$""",
            a,
        )
        if not m:
            return True
        lhs_is_lit = bool(m.group(1))
        lhs_raw, op, rhs = m.group(2), re.sub(r"\s+", " ", m.group(3)), m.group(5)
        lhs = lhs_raw if lhs_is_lit else env.get(lhs_raw, "")
        if lhs_raw in ("python_version", "python_full_version"):
            c = _cmp_versions(lhs, rhs)
            return {
                "==": c == 0, "!=": c != 0, ">=": c >= 0,
                "<=": c <= 0, ">": c > 0, "<": c < 0,
            }.get(op, True)
        if op == "==":
            return lhs == rhs
        if op == "!=":
            return lhs != rhs
        if op == "in":
            return lhs in rhs
        if op == "not in":
            return lhs not in rhs
        if op == ">=":
            return lhs >= rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        if op == "<":
            return lhs < rhs
        return True

    # دعم or ثم and (الأولوية القياسية)
    for or_part in re.split(r"\s+or\s+", text):
        and_parts = re.split(r"\s+and\s+", or_part)
        if all(eval_atom(p) for p in and_parts):
            return True
    return False


def parse_requirement(raw: str):
    """يعيد (name, spec, marker) أو None إذا كان الإدخال غير صالح."""
    s = (raw or "").strip()
    if not s or s.startswith("#"):
        return None
    m = _REQ_RE.match(s)
    if not m:
        return None
    name = m.group(1).strip()
    if not _PKG_NAME_RE.match(name):
        return None
    spec = (m.group(3) or "").strip()
    marker = (m.group(4) or "").strip()
    return (name, spec, marker)


def _fetch_json(url: str, opener=None):
    _assert_allowed_url(url)
    op = opener or _build_opener()
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with op.open(req, timeout=_META_TIMEOUT) as resp:
        data = resp.read(16 * 1024 * 1024)
    return json.loads(data.decode("utf-8"))


def _download_bytes(url: str, max_bytes: int = _MAX_WHEEL_BYTES, opener=None) -> bytes:
    _assert_allowed_url(url)
    op = opener or _build_opener()
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    chunks = []
    total = 0
    with op.open(req, timeout=_DL_TIMEOUT) as resp:
        while True:
            buf = resp.read(65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError("حجم الحزمة يتجاوز الحد المسموح به (25 MB)")
            chunks.append(buf)
    return b"".join(chunks)


def _select_wheel(urls_list: list):
    """يختار أفضل wheel متوافق (يفضّل pure-Python py3-none-any)."""
    best = None
    best_score = -1
    py_ver = f"cp{sys.version_info.major}{sys.version_info.minor}"
    py_maj = f"py{sys.version_info.major}"
    machine = platform.machine().lower()
    is_linux = sys.platform.startswith("linux")

    for item in urls_list:
        if item.get("packagetype") != "bdist_wheel":
            continue
        if item.get("yanked"):
            continue
        fn = str(item.get("filename") or "")
        if not fn.endswith(".whl"):
            continue
        stem = fn[:-4]
        parts = stem.split("-")
        if len(parts) < 5:
            continue
        py_tag, abi_tag, plat_tag = parts[-3], parts[-2], parts[-1]
        py_tags = py_tag.split(".")
        abi_tags = abi_tag.split(".")
        plat_tags = plat_tag.split(".")

        score = -1
        if "any" in plat_tags and "none" in abi_tags and (py_maj in py_tags or "py3" in py_tags):
            score = 100
        elif is_linux and (py_ver in py_tags or "abi3" in abi_tags):
            arch_match = False
            for pt in plat_tags:
                if ("manylinux" in pt or pt.startswith("linux_")) and (
                    machine in pt or (machine in ("x86_64", "amd64") and "x86_64" in pt)
                    or (machine in ("aarch64", "arm64") and "aarch64" in pt)
                ):
                    arch_match = True
                    break
            if arch_match and (py_ver in abi_tags or "abi3" in abi_tags):
                score = 60 if py_ver in abi_tags else 50
        if score > best_score:
            best_score = score
            best = item
    return best


def _extract_wheel_safe(wheel_bytes: bytes, sitepkg: str, expected_sha256: str = "") -> list:
    """يتحقق من SHA-256 ويفك ضغط ملف wheel بأمان داخل sitepkg فقط."""
    if expected_sha256:
        actual = hashlib.sha256(wheel_bytes).hexdigest().lower()
        if actual != expected_sha256.lower():
            raise ValueError("فشل التحقق من سلامة الملف (SHA-256 غير مطابق)")

    sitepkg_real = os.path.realpath(sitepkg)
    os.makedirs(sitepkg_real, exist_ok=True)
    installed_rel = []
    total_bytes = 0

    with zipfile.ZipFile(io.BytesIO(wheel_bytes), "r") as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_MEMBERS:
            raise ValueError("عدد الملفات داخل الحزمة كبير جداً")

        for info in infos:
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError(f"مسار غير آمن داخل الحزمة: {name}")
            # منع الروابط الرمزية
            mode = (info.external_attr >> 16)
            if stat.S_ISLNK(mode):
                raise ValueError(f"رابط رمزي غير مسموح به داخل الحزمة: {name}")

            # معالجة مجلد *.data/ (نقبل purelib و platlib فقط)
            rel_out = name
            first_part = name.split("/", 1)[0]
            if first_part.endswith(".data"):
                segs = name.split("/", 2)
                if len(segs) < 3 or segs[1] not in ("purelib", "platlib"):
                    continue
                rel_out = segs[2]
                if not rel_out or ".." in rel_out.split("/"):
                    continue

            dest = os.path.realpath(os.path.join(sitepkg_real, rel_out))
            if not dest.startswith(sitepkg_real + os.sep):
                raise ValueError(f"محاولة كتابة خارج مجلد الحزم: {rel_out}")

            total_bytes += info.file_size
            if total_bytes > _MAX_EXTRACT_BYTES:
                raise ValueError("الحجم بعد فك الضغط يتجاوز الحد المسموح به (100 MB)")

            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            installed_rel.append(os.path.relpath(dest, sitepkg_real).replace(os.sep, "/"))

    return installed_rel


def list_installed(sitepkg: str) -> list:
    """يعيد قائمة [{name, version, dist_info}] للحزم المثبتة في sitepkg."""
    out = []
    if not os.path.isdir(sitepkg):
        return out
    for entry in sorted(os.listdir(sitepkg)):
        if not entry.endswith(".dist-info"):
            continue
        di = os.path.join(sitepkg, entry)
        meta_fp = os.path.join(di, "METADATA")
        if not os.path.isfile(meta_fp):
            continue
        try:
            with open(meta_fp, "r", encoding="utf-8", errors="replace") as f:
                msg = HeaderParser().parse(f)
            nm = (msg.get("Name") or "").strip()
            ver = (msg.get("Version") or "").strip()
            if nm:
                out.append({"name": nm, "version": ver, "dist_info": di, "meta": msg})
        except Exception:
            continue
    return out


def _installed_map(sitepkg: str) -> dict:
    return {normalize_name(item["name"]): item for item in list_installed(sitepkg)}


def _read_dist_requires(dist_info: str) -> list:
    meta_fp = os.path.join(dist_info, "METADATA")
    if not os.path.isfile(meta_fp):
        return []
    try:
        with open(meta_fp, "r", encoding="utf-8", errors="replace") as f:
            msg = message_from_string(f.read())
        return msg.get_all("Requires-Dist") or []
    except Exception:
        return []


def uninstall_package(pkg_name: str, sitepkg: str, push) -> int:
    norm = normalize_name(validate_pkg_name(pkg_name))
    installed = _installed_map(sitepkg)
    info = installed.get(norm)
    if not info:
        push("err", f"الحزمة غير مثبّتة في sitepkg: {pkg_name}\n")
        return 1
    di = info["dist_info"]
    sitepkg_real = os.path.realpath(sitepkg)
    record_fp = os.path.join(di, "RECORD")
    removed = 0
    if os.path.isfile(record_fp):
        with open(record_fp, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                rel = line.split(",", 1)[0].strip()
                if not rel or rel.startswith("/"):
                    continue
                target = os.path.realpath(os.path.join(sitepkg_real, rel))
                if target.startswith(sitepkg_real + os.sep) and os.path.isfile(target):
                    try:
                        os.remove(target)
                        removed += 1
                    except OSError:
                        pass
    if os.path.isdir(di) and os.path.realpath(di).startswith(sitepkg_real + os.sep):
        shutil.rmtree(di, ignore_errors=True)
    # تنظيف المجلدات الفارغة
    for root, dirs, files in os.walk(sitepkg_real, topdown=False):
        if root == sitepkg_real:
            continue
        if not dirs and not files:
            try:
                os.rmdir(root)
            except OSError:
                pass
    push("out", f"✓ تم إلغاء تثبيت {info['name']} ({info['version']}) — حُذف {removed} ملف.\n")
    return 0


def _choose_release(meta_json: dict, spec: str):
    """يعيد (version, urls_list) وفق قيد الإصدار، أو None."""
    latest_ver = str((meta_json.get("info") or {}).get("version") or "")
    releases = meta_json.get("releases") or {}
    if (not spec or version_matches(latest_ver, spec)) and latest_ver in releases:
        w = _select_wheel(releases[latest_ver])
        if w:
            return latest_ver, releases[latest_ver], w

    # البحث في الإصدارات السابقة بترتيب تنازلي
    candidates = [v for v in releases.keys() if version_matches(v, spec)]
    candidates.sort(key=parse_version_tuple, reverse=True)
    for v in candidates[:25]:
        w = _select_wheel(releases[v])
        if w:
            return v, releases[v], w
    return None


def install_packages(raw_specs: list, sitepkg: str, push, upgrade: bool = False) -> int:
    os.makedirs(sitepkg, exist_ok=True)
    opener = _build_opener()
    installed = _installed_map(sitepkg)
    queue = []
    seen = set()

    for r in raw_specs:
        parsed = parse_requirement(r)
        if not parsed:
            push("err", f"اسم أو صيغة حزمة غير صالحة: {r}\n")
            return 1
        name, spec, _ = parsed
        queue.append((name, spec, True))

    count = 0
    while queue:
        name, spec, is_root = queue.pop(0)
        norm = normalize_name(name)
        if norm in seen:
            continue
        if count >= _MAX_PKGS:
            push("err", "تم تجاوز الحد الأقصى لعدد الاعتماديات في عملية واحدة.\n")
            return 1
        seen.add(norm)

        existing = installed.get(norm)
        if existing and not (upgrade and is_root) and version_matches(existing["version"], spec):
            if is_root:
                push("out", f"✓ الحزمة {existing['name']} ({existing['version']}) مثبّتة مسبقًا.\n")
            # تأكد من استكمال اعتمادياتها لو كانت ناقصة
            for dep_raw in _read_dist_requires(existing["dist_info"]):
                dep = parse_requirement(dep_raw)
                if dep and _eval_marker(dep[2]) and normalize_name(dep[0]) not in seen:
                    queue.append((dep[0], dep[1], False))
            continue

        push("out", f"جاري جلب بيانات {name}{' ' + spec if spec else ''} من PyPI...\n")
        meta_url = f"https://pypi.org/pypi/{urllib.parse.quote(norm)}/json"
        try:
            meta_json = _fetch_json(meta_url, opener=opener)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                push("err", f"الحزمة غير موجودة على PyPI: {name}\n")
            else:
                push("err", f"فشل الاتصال بـ PyPI ({e.code}) للحزمة: {name}\n")
            return 1
        except Exception as e:
            push("err", f"تعذّر جلب بيانات {name}: {e}\n")
            return 1

        chosen = _choose_release(meta_json, spec)
        if not chosen:
            push("err", f"لا يوجد wheel متوافق مع هذه البيئة للحزمة: {name} {spec}\n")
            return 1
        ver, _, whl = chosen
        whl_name = whl["filename"]
        whl_url = whl["url"]
        sha256 = str((whl.get("digests") or {}).get("sha256") or "")

        push("out", f"تنزيل {whl_name}...\n")
        try:
            data = _download_bytes(whl_url, opener=opener)
            # إزالة النسخة القديمة عند الترقية
            if existing:
                uninstall_package(existing["name"], sitepkg, lambda *_: None)
            files = _extract_wheel_safe(data, sitepkg, expected_sha256=sha256)
            count += 1
        except Exception as e:
            push("err", f"فشل تثبيت {name}=={ver}: {e}\n")
            return 1

        push("out", f"✓ تم تثبيت {name}=={ver} ({len(files)} ملف).\n")
        installed = _installed_map(sitepkg)

        # إضافة الاعتماديات
        info = installed.get(norm)
        if info:
            for dep_raw in _read_dist_requires(info["dist_info"]):
                dep = parse_requirement(dep_raw)
                if not dep:
                    continue
                d_name, d_spec, d_marker = dep
                if not _eval_marker(d_marker):
                    continue
                d_norm = normalize_name(d_name)
                if d_norm not in seen:
                    queue.append((d_name, d_spec, False))

    return 0


def run_cli(args: list, sitepkg: str, push) -> int:
    """واجهة بديلة لـ pip تدعم install / uninstall / list / show / --version."""
    if not args or args[0] in ("--help", "-h", "help"):
        push(
            "out",
            "الأوامر المدعومة (وضع PyMo النقي بدون pip):\n"
            "  pip --version\n"
            "  pip list\n"
            "  pip show <pkg>\n"
            "  pip install <pkg> [pkg2 ...]\n"
            "  pip uninstall <pkg>\n",
        )
        return 0

    sub = args[0].lower()
    if sub in ("--version", "-V"):
        push("out", f"pip {VERSION} (Pure-Python PyPI fallback — Python {sys.version.split()[0]})\n")
        return 0

    if sub == "list":
        pkgs = list_installed(sitepkg)
        if not pkgs:
            push("out", "لا توجد حزم مثبّتة في sitepkg بعد.\n")
            return 0
        push("out", "الحزمة                     الإصدار\n")
        push("out", "-------------------------  ----------\n")
        for p in pkgs:
            push("out", f"{p['name']:<25}  {p['version']}\n")
        return 0

    if sub == "show":
        if len(args) < 2:
            push("err", "الاستخدام: pip show <اسم_الحزمة>\n")
            return 1
        norm = normalize_name(args[1])
        info = _installed_map(sitepkg).get(norm)
        if not info:
            push("err", f"الحزمة غير مثبّتة: {args[1]}\n")
            return 1
        msg = info["meta"]
        push("out", f"Name: {info['name']}\nVersion: {info['version']}\n")
        summary = (msg.get("Summary") or "").strip()
        if summary:
            push("out", f"Summary: {summary}\n")
        push("out", f"Location: {sitepkg}\n")
        return 0

    if sub == "uninstall":
        pkgs = [a for a in args[1:] if not a.startswith("-")]
        if not pkgs:
            push("err", "الاستخدام: pip uninstall <اسم_الحزمة>\n")
            return 1
        rc = 0
        for p in pkgs:
            if uninstall_package(p, sitepkg, push) != 0:
                rc = 1
        return rc

    if sub == "install":
        upgrade = False
        pkgs = []
        skip_next = False
        for a in args[1:]:
            if skip_next:
                skip_next = False
                continue
            if a in ("-U", "--upgrade"):
                upgrade = True
                continue
            if a in ("-t", "--target", "-i", "--index-url", "--extra-index-url", "--only-binary"):
                skip_next = True
                continue
            if a.startswith("-"):
                continue
            pkgs.append(a)
        if not pkgs:
            push("err", "الاستخدام: pip install <اسم_الحزمة>\n")
            return 1
        return install_packages(pkgs, sitepkg, push, upgrade=upgrade)

    push("err", f"الأمر pip {sub} غير مدعوم في الوضع النقي (المدعوم: install, uninstall, list, show, --version).\n")
    return 1
