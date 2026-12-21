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


IMAGE_MAX = 3 * 1024 * 1024
VIDEO_MAX = 50 * 1024 * 1024
NOT_VIDEO_BRANDS = {b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif"}


def sniff_media(head):
    """يرجع (الامتداد، النوع) من محتوى الملف نفسه."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg", "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp", "image"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", "video"
    if head[4:8] == b"ftyp" and head[8:12] not in NOT_VIDEO_BRANDS:
        return ("mov" if head[8:12] == b"qt  " else "mp4"), "video"
    return None, None


def save_media(file, allow_video=True):
    """يحفظ صورة أو فيديو بعد فحص المحتوى. يرجع (الاسم، النوع) أو (None, None)."""
    if not file or not file.filename:
        return None, None
    stream = file.stream
    head = stream.read(16)
    stream.seek(0)
    ext, kind = sniff_media(head)
    if not ext or (kind == "video" and not allow_video):
        raise Invalid("الملف يجب أن يكون صورة (PNG, JPG, WEBP) أو فيديو (MP4, MOV, WEBM)")

    limit = IMAGE_MAX if kind == "image" else VIDEO_MAX
    name = f"{secrets.token_hex(16)}.{ext}"
    path = Path(current_app.config["UPLOADS"]) / name
    size = 0
    try:
        with open(path, "wb") as out:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise Invalid(f"حجم الملف أكبر من {limit // (1024 * 1024)} ميغابايت")
                out.write(chunk)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return name, kind


def save_image(file):
    name, _ = save_media(file, allow_video=False)
    return name
