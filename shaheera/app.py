"""SHAHEERA - شهيرة: سوق إلكتروني متعدد التاجرات."""
import os
import secrets
from pathlib import Path

import click
from flask import Flask, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

import db
from media_storage import create_media_storage
import sample_data
import security
from admin import bp as admin_bp
from auth import bp as auth_bp
from merchant import bp as merchant_bp
from views import bp as shop_bp


def secret_key(folder):
    """لا يوجد مفتاح في الكود: من البيئة، أو يُولَّد مرة ويُحفظ خارج المشروع المنشور."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = folder / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip()


def create_app(instance=None):
    app = Flask(__name__)
    folder = Path(instance or app.instance_path)
    (folder / "uploads").mkdir(parents=True, exist_ok=True)
    app.config.update(
        SECRET_KEY=secret_key(folder),
        DATABASE=str(folder / "shaheera.db"),
        UPLOADS=str(folder / "uploads"),
        MAX_CONTENT_LENGTH=51 * 1024 * 1024,
        IMAGEKIT_PRIVATE_KEY=os.environ.get("IMAGEKIT_PRIVATE_KEY"),
        IMAGEKIT_URL_ENDPOINT=os.environ.get("IMAGEKIT_URL_ENDPOINT"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    )
    app.extensions["media_storage"] = create_media_storage(
        folder / "uploads",
        app.config["IMAGEKIT_PRIVATE_KEY"],
        app.config["IMAGEKIT_URL_ENDPOINT"],
    )
    app.teardown_appcontext(db.close_db)
    app.before_request(security.load_user)
    app.before_request(security.check_csrf)
    for blueprint in (shop_bp, auth_bp, merchant_bp, admin_bp):
        app.register_blueprint(blueprint)

    app.jinja_env.globals["csrf_field"] = security.csrf_field

    def media_url(reference):
        if reference and reference.startswith("https://"):
            return reference
        return url_for("shop.upload", name=reference)

    app.jinja_env.globals["media_url"] = media_url
    app.add_template_filter(lambda v: f"{v:,} د.ع", "iqd")

    @app.context_processor
    def shared():
        counts = {"cart": 0, "fav": 0, "notes": 0}
        if g.get("user"):
            uid = g.user["id"]
            counts = db.one("""SELECT (SELECT COALESCE(SUM(qty),0) FROM cart WHERE user_id=?) cart,
                (SELECT COUNT(*) FROM favorites WHERE user_id=?) fav,
                (SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0) notes""", uid, uid, uid)
        fav_ids = {r[0] for r in db.query("SELECT product_id FROM favorites WHERE user_id=?",
                                          g.user["id"] if g.get("user") else 0)}
        return {"categories": db.query("SELECT * FROM categories ORDER BY id"), "counts": counts, "fav_ids": fav_ids,
                "governorates": sample_data.GOVERNORATES}

    @app.errorhandler(security.Invalid)
    def invalid(error):
        flash(str(error))
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url)
                        else url_for("shop.home"))

    messages = {400: "انتهت صلاحية الصفحة. ارجعي وحدّثيها ثم أعيدي المحاولة.", 403: "ليست لديكِ صلاحية لهذه الصفحة.",
                404: "الصفحة غير موجودة.", 413: "الملف أكبر من الحد المسموح."}
    for code, message in messages.items():
        app.register_error_handler(code, lambda _e, c=code, m=message: (render_template("404.html", message=m), c))

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: https://ik.imagekit.io; media-src 'self' https://ik.imagekit.io; style-src 'self' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; form-action 'self'")
        return response

    def ask_password():
        value = click.prompt("كلمة المرور / Password", hide_input=True, confirmation_prompt=True)
        try:
            return generate_password_hash(security.check_password(value))
        except security.Invalid as error:
            raise click.ClickException(str(error))

    def ask_phone():
        try:
            return security.clean_phone(click.prompt("رقم الهاتف / Phone (07XXXXXXXXX)"))
        except security.Invalid as error:
            raise click.ClickException(str(error))

    @app.cli.command("create-admin")
    def create_admin():
        """إنشاء حساب إدارة."""
        name, phone = click.prompt("الاسم / Name"), ask_phone()
        if db.one("SELECT 1 FROM users WHERE phone=?", phone):
            raise click.ClickException("الرقم مسجّل مسبقاً")
        db.run("INSERT INTO users(name,phone,password_hash,governorate,is_admin) VALUES(?,?,?,?,1)",
               name, phone, ask_password(), "بغداد")
        click.echo("تم إنشاء حساب الإدارة")

    @app.cli.command("reset-password")
    def reset_password():
        """تغيير كلمة مرور حساب نسيتها صاحبته."""
        phone = ask_phone()
        if not db.one("SELECT 1 FROM users WHERE phone=?", phone):
            raise click.ClickException("لا يوجد حساب بهذا الرقم")
        db.run("UPDATE users SET password_hash=? WHERE phone=?", ask_password(), phone)
        click.echo("تم تغيير كلمة المرور")

    @app.cli.command("seed-demo")
    def seed_demo():
        """إضافة متاجر ومنتجات تجريبية."""
        click.echo("تمت إضافة البيانات التجريبية" if seed() else "البيانات التجريبية موجودة مسبقاً")

    with app.app_context():
        db.init_db()
        bootstrap()
        add_demo_photos(folder / "uploads")   
    return app


def bootstrap():
    """للاستضافة بلا طرفية: إنشاء الإدارة والبيانات التجريبية من متغيرات البيئة عند كل إقلاع. لا أثر محلياً إن لم تُضبط."""
    phone, password = os.environ.get("ADMIN_PHONE"), os.environ.get("ADMIN_PASSWORD")
    if phone and password:
        phone = security.clean_phone(phone)
        if not db.one("SELECT 1 FROM users WHERE phone=?", phone):
            db.run("INSERT INTO users(name,phone,password_hash,governorate,is_admin) VALUES(?,?,?,?,1)",
                   os.environ.get("ADMIN_NAME", "Admin"), phone,
                   generate_password_hash(security.check_password(password)), "بغداد")
    if os.environ.get("SEED_DEMO") == "1":
        seed()
def add_demo_photos(uploads):
    import shutil
    for f in (Path(__file__).parent / "product_photos").glob("*.jpg"):
        pid = f.name.split(".")[0]
        if not pid.isdigit():
            continue
        row = db.one("SELECT image FROM products WHERE id=?", int(pid))
        if not row:
            continue
        name = f"demo{pid}.jpg"
        if not row["image"]:
            db.run("UPDATE products SET image=? WHERE id=?", name, int(pid))
            db.run("INSERT INTO product_media(product_id,filename,kind,position) VALUES(?,?,?,?)",
                   int(pid), name, "image", 0)
            shutil.copy2(f, uploads / name)

def seed():
    with db.transaction():
        if db.one("SELECT 1 FROM users WHERE phone LIKE '0000000000%'"):
            return False
        ids = {}
        for s in sample_data.STORES:
            # حسابات المتاجر التجريبية لا يمكن الدخول إليها: رقم غير صالح وكلمة مرور عشوائية لا تُحفظ
            uid = db.run("INSERT INTO users(name,phone,password_hash,governorate) VALUES(?,?,?,?)",
                         f"تاجرة تجريبية {s['id']}", f"0000000000{s['id']}",
                         generate_password_hash(secrets.token_urlsafe(32)), s["city"]).lastrowid
            ids[s["id"]] = db.run("INSERT INTO stores(user_id,name,city,about,status) VALUES(?,?,?,?,'approved')",
                                  uid, s["name"], s["city"], s["about"]).lastrowid
        for p in sample_data.PRODUCTS:
            db.run("""INSERT INTO products(store_id,category_id,name,description,price,stock)
                      VALUES(?,(SELECT id FROM categories WHERE slug=?),?,?,?,?)""",
                   ids[p["store_id"]], p["category"], p["name"], p["description"], p["price"], p["stock"])
    return True


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)),
                     debug=os.environ.get("FLASK_DEBUG") == "1")
