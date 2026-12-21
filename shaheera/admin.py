"""لوحة الإدارة."""
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

import sample_data
from db import notify, one, query, run, transaction
from security import Invalid, admin_required, number, save_media, text
from views import cancel_order, with_items

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.get("/")
@admin_required
def dashboard():
    stats = one("""SELECT (SELECT COUNT(*) FROM users WHERE phone NOT LIKE '0000000000%') users,
      (SELECT COUNT(*) FROM stores WHERE status='approved') stores,
      (SELECT COUNT(*) FROM stores WHERE status='pending') pending,
      (SELECT COUNT(*) FROM products WHERE deleted=0) products,
      (SELECT COUNT(*) FROM orders) orders,
      (SELECT COALESCE(SUM(total),0) FROM orders WHERE status='تم التسليم') sales,
      (SELECT COALESCE(SUM(commission),0) FROM orders WHERE status='تم التسليم') earnings,
      (SELECT COUNT(*) FROM complaints WHERE reply IS NULL) complaints,
      (SELECT value FROM settings WHERE key='commission') rate""")
    by_status = query("SELECT status, COUNT(*) n FROM orders GROUP BY status")
    return render_template("admin/dashboard.html", stats=stats, by_status=by_status)


@bp.post("/commission")
@admin_required
def commission():
    run("UPDATE settings SET value=? WHERE key='commission'", number("rate", "العمولة", 0, 50))
    flash("تم حفظ العمولة، وتُطبّق على الطلبات الجديدة")
    return redirect(url_for("admin.dashboard"))


@bp.get("/users")
@admin_required
def users():
    return render_template("admin/users.html", users=query("SELECT * FROM users ORDER BY id DESC"))


@bp.post("/users/<int:uid>/toggle")
@admin_required
def user_toggle(uid):
    if uid == g.user["id"]:
        abort(400)
    run("UPDATE users SET is_active=1-is_active WHERE id=?", uid)
    return redirect(url_for("admin.users"))


@bp.get("/stores")
@admin_required
def stores():
    return render_template("admin/stores.html", stores=query(
        "SELECT s.*, u.name owner FROM stores s JOIN users u ON u.id=s.user_id ORDER BY s.status='pending' DESC, s.id DESC"))


@bp.post("/stores/<int:sid>/<any(approved,rejected,suspended):status>")
@admin_required
def store_status(sid, status):
    store = one("SELECT * FROM stores WHERE id=?", sid) or abort(404)
    run("UPDATE stores SET status=? WHERE id=?", status, sid)
    words = {"approved": "تمت الموافقة على متجرك", "rejected": "رُفض طلب متجرك، عدّلي البيانات وأعيدي الإرسال",
             "suspended": "تم إيقاف متجرك"}
    notify(store["user_id"], words[status], url_for("merchant.dashboard"))
    return redirect(url_for("admin.stores"))


@bp.get("/products")
@admin_required
def products():
    return render_template("admin/products.html", products=query(
        """SELECT p.*, s.name store_name FROM products p JOIN stores s ON s.id=p.store_id
           WHERE p.deleted=0 ORDER BY p.id DESC"""))


MAX_MEDIA = 8


@bp.route("/products/new", methods=["GET", "POST"])
@bp.route("/products/<int:pid>/edit", methods=["GET", "POST"])
@admin_required
def product_form(pid=None):
    item = None
    if pid:
        item = one("""SELECT p.*, s.name store_name FROM products p JOIN stores s ON s.id=p.store_id
                      WHERE p.id=? AND p.deleted=0""", pid) or abort(404)
    stores = query("SELECT id,name FROM stores WHERE status='approved' ORDER BY name")
    if request.method == "POST":
        category = one("SELECT id FROM categories WHERE id=?", request.form.get("category_id", type=int))
        if not category:
            raise Invalid("اختاري القسم")
        store_id = item["store_id"] if item else None
        if not item:
            store = one("SELECT id FROM stores WHERE id=? AND status='approved'",
                        request.form.get("store_id", type=int))
            if not store:
                raise Invalid("اختاري متجراً معتمداً")
            store_id = store["id"]
        values = [category["id"], text("name", "اسم المنتج", 80),
                  text("description", "الوصف", 1000, False),
                  number("price", "السعر", 250, 100_000_000),
                  number("stock", "الكمية", 0, 100_000)]
        files = [f for f in request.files.getlist("media") if f and f.filename]
        existing = one("SELECT COUNT(*) n FROM product_media WHERE product_id=?", pid)["n"] if item else 0
        if existing + len(files) > MAX_MEDIA:
            raise Invalid(f"الحد الأقصى {MAX_MEDIA} ملفات للمنتج الواحد")
        saved = [save_media(f) for f in files]
        image = item["image"] if item else None
        if not image:
            image = next((name for name, kind, _storage_id in saved if kind == "image"), None)
        if item:
            run("UPDATE products SET category_id=?,name=?,description=?,price=?,stock=?,image=? WHERE id=?",
                *values, image, pid)
            product_id = pid
        else:
            product_id = run("""INSERT INTO products(category_id,name,description,price,stock,image,store_id)
                                VALUES(?,?,?,?,?,?,?)""", *values, image, store_id).lastrowid
        for position, (reference, kind, storage_id) in enumerate(saved, start=existing):
            run("""INSERT INTO product_media(product_id,filename,kind,position,storage_id)
                   VALUES(?,?,?,?,?)""", product_id, reference, kind, position, storage_id)
        flash("تم حفظ التعديلات" if item else "تم إنشاء المنتج")
        return redirect(url_for("admin.products"))
    media = query("SELECT * FROM product_media WHERE product_id=? ORDER BY position, id", pid) if item else []
    return render_template("admin/product_form.html", stores=stores, p=item, media=media)


@bp.post("/products/<int:pid>/media/<int:mid>/delete")
@admin_required
def media_delete(pid, mid):
    m = one("SELECT * FROM product_media WHERE id=? AND product_id=?", mid, pid) or abort(404)
    current_app.extensions["media_storage"].delete(m["filename"], m["storage_id"])
    run("DELETE FROM product_media WHERE id=?", mid)
    run("""UPDATE products SET image=(SELECT filename FROM product_media
           WHERE product_id=? AND kind='image' ORDER BY position LIMIT 1)
           WHERE id=? AND image=?""", pid, pid, m["filename"])
    flash("تم حذف الملف")
    return redirect(url_for("admin.product_form", pid=pid))


@bp.post("/products/<int:pid>/toggle")
@admin_required
def product_toggle(pid):
    run("UPDATE products SET hidden=1-hidden WHERE id=?", pid)
    return redirect(url_for("admin.products"))


@bp.get("/orders")
@admin_required
def orders():
    return render_template("admin/orders.html", cancellable=sample_data.ORDER_STATUSES[:4], orders=with_items(query(
        "SELECT o.*, s.name store_name FROM orders o JOIN stores s ON s.id=o.store_id ORDER BY o.id DESC")))


@bp.post("/orders/<int:oid>/cancel")
@admin_required
def order_cancel(oid):
    with transaction():
        order = one("""SELECT o.*, s.user_id owner FROM orders o JOIN stores s ON s.id=o.store_id
                       WHERE o.id=?""", oid) or abort(404)
        if order["status"] in sample_data.ORDER_STATUSES[:4]:
            cancel_order(oid)
            for uid in (order["user_id"], order["owner"]):
                notify(uid, f"ألغت الإدارة الطلب {oid}", url_for("shop.notifications"))
    return redirect(url_for("admin.orders"))


@bp.get("/complaints")
@admin_required
def complaints():
    return render_template("admin/complaints.html", complaints=query(
        """SELECT c.*, u.name, u.phone FROM complaints c JOIN users u ON u.id=c.user_id
           ORDER BY c.reply IS NOT NULL, c.id DESC"""))


@bp.post("/complaints/<int:cid>")
@admin_required
def complaint_reply(cid):
    complaint = one("SELECT * FROM complaints WHERE id=?", cid) or abort(404)
    run("UPDATE complaints SET reply=? WHERE id=?", text("reply", "الرد", 1000), cid)
    notify(complaint["user_id"], "ردّت الإدارة على شكواكِ", url_for("shop.complaints"))
    return redirect(url_for("admin.complaints"))
