import sqlite3
import time

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import sample_data
from db import one, run
from security import Invalid, check_password, clean_phone, text

bp = Blueprint("auth", __name__)


def sign_in(user):
    session.clear()
    session["uid"] = user["id"]
    session["stamp"] = user["password_hash"][-16:]


def safe_next():
    target = request.args.get("next", "")
    ok = target.startswith("/") and not target.startswith("//") and "\\" not in target
    return target if ok else url_for("shop.home")


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = text("name", "الاسم", 60)
        phone = clean_phone(request.form.get("phone", ""))
        password = check_password(request.form.get("password", ""))
        governorate = request.form.get("governorate")
        if governorate not in sample_data.GOVERNORATES:
            raise Invalid("اختاري المحافظة")
        try:
            uid = run("INSERT INTO users(name,phone,password_hash,governorate) VALUES(?,?,?,?)",
                      name, phone, generate_password_hash(password), governorate).lastrowid
        except sqlite3.IntegrityError:
            raise Invalid("رقم الهاتف مسجّل مسبقاً")
        sign_in(one("SELECT * FROM users WHERE id=?", uid))
        flash("أهلاً بكِ في شهيرة")
        return redirect(url_for("shop.home"))
    return render_template("auth/register.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = clean_phone(request.form.get("phone", ""))
        # حد للمحاولات: 5 خلال 15 دقيقة لكل رقم
        attempts = current_app.extensions.setdefault("attempts", {})
        recent = [t for t in attempts.get(phone, []) if time.time() - t < 900]
        if len(recent) >= 5:
            raise Invalid("محاولات كثيرة. انتظري 15 دقيقة.")
        user = one("SELECT * FROM users WHERE phone=?", phone)
        if not user or not user["is_active"] or not check_password_hash(user["password_hash"],
                                                                        request.form.get("password", "")):
            attempts[phone] = recent + [time.time()]
            raise Invalid("رقم الهاتف أو كلمة المرور غير صحيحة، أو الحساب موقوف")
        attempts.pop(phone, None)
        sign_in(user)
        return redirect(safe_next())
    return render_template("auth/login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("shop.home"))
