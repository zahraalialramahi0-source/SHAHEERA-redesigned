"""الجلسات، حماية CSRF، الصلاحيات، والتحقق من المدخلات."""
import re
import secrets
from functools import wraps
from pathlib import Path

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from markupsafe import Markup

from db import one

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "0123456789" * 2)


class Invalid(ValueError):
    """خطأ إدخال تُعرض رسالته للمستخدمة."""


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(32)
    return session["csrf"]


def csrf_field():
    return Markup('<input type="hidden" name="csrf" value="{}">').format(csrf_token())


def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        g.user = one("SELECT * FROM users WHERE id=? AND is_active=1", uid)
        # تغيير كلمة المرور يُنهي كل الجلسات القديمة
        if not g.user or session.get("stamp") != g.user["password_hash"][-16:]:
            session.clear()
            g.user = None


def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf", "").encode()
        if not session.get("csrf") or not secrets.compare_digest(sent, session["csrf"].encode()):
            abort(400)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            flash("سجّلي الدخول أولاً")
            back = request.path if request.method == "GET" else None
            return redirect(url_for("auth.login", next=back))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not g.user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def text(name, label, maximum=100, required=True):
    value = request.form.get(name, "").strip()
    if required and not value:
        raise Invalid(f"حقل {label} مطلوب")
    if len(value) > maximum:
        raise Invalid(f"حقل {label} أطول من {maximum} حرف")
    return value


def number(name, label, low, high):
    raw = request.form.get(name, "").strip().translate(DIGITS)
    if not re.fullmatch(r"[0-9]{1,10}", raw) or not low <= int(raw) <= high:
        raise Invalid(f"{label} يجب أن يكون رقماً بين {low:,} و{high:,}")
    return int(raw)


def clean_phone(value):
    value = value.strip().translate(DIGITS).replace(" ", "")
    if not re.fullmatch(r"07[0-9]{9}", value):
        raise Invalid("رقم الهاتف يبدأ بـ 07 ويتكون من 11 رقماً")
    return value


def check_password(value):
    if not 8 <= len(value) <= 128:
        raise Invalid("كلمة المرور من 8 إلى 128 حرفاً")
    return value


def save_image(file):
    """يفحص محتوى الملف نفسه لا امتداده، ويحفظه باسم عشوائي."""
    if not file or not file.filename:
        return None
    data = file.read(3 * 1024 * 1024 + 1)
    if len(data) > 3 * 1024 * 1024:
        raise Invalid("حجم الصورة أكبر من 3 ميغابايت")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = "webp"
    else:
        raise Invalid("الصورة يجب أن تكون PNG أو JPG أو WEBP")
    name = f"{secrets.token_hex(16)}.{ext}"
    (Path(current_app.config["UPLOADS"]) / name).write_bytes(data)
    return name
