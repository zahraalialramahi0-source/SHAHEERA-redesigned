"""وضع التاجرة: المتجر والمنتجات والطلبات والأرباح."""
import sqlite3
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

import sample_data
from db import notify, one, query, run, transaction
from security import Invalid, login_required, number, save_media, text
from views import cancel_order, with_items

bp = Blueprint("merchant", __name__, url_prefix="/merchant")
FLOW = sample_data.ORDER_STATUSES[:5]
MAX_MEDIA = 8


def next_statuses(status):
    """الخطوة التالية فقط، والإلغاء مسموح قبل الشحن."""
    if status not in FLOW or status == FLOW[-1]:
        return []
    i = FLOW.index(status)
    return [FLOW[i + 1]] + (["ملغي"] if i < FLOW.index("تم الشحن") else [])


def my_store():
    return one("SELECT * FROM stores WHERE user_id=?", g.user["id"])


def approved_store():
    store = my_store()
    if not store or store["status"] != "approved":
        abort(403)
    return store


@bp.route("/", methods=["GET", "POST"])
@login_required
def dashboard():
    store = my_store()
    if request.method == "POST":  # إنشاء المتجر أو تعديله
        name, about = text("name", "اسم المتجر", 60), text("about", "الوصف", 300, False)
        city = request.form.get("city")
        if city not in sample_data.GOVERNORATES:
            raise Invalid("اختاري المحافظة")
        try:
            if not store:
                run("INSERT INTO stores(user_id,name,city,about) VALUES(?,?,?,?)", g.user["id"], name, city, about)
            else:  # المرفوض يعود للمراجعة، وبقية الحالات تبقى كما هي
                run("""UPDATE stores SET name=?, city=?, about=?,
                       status=CASE status WHEN 'rejected' THEN 'pending' ELSE status END WHERE id=?""",
                    name, city, about, store["id"])
        except sqlite3.IntegrityError:
            raise Invalid("اسم المتجر مستخدم")
        if not store or store["status"] == "rejected":
            for admin in query("SELECT id FROM users WHERE is_admin=1"):
                notify(admin["id"], f"طلب متجر جديد: {name}", url_for("admin.stores"))
        flash("تم حفظ المتجر")
        return redirect(url_for("merchant.dashboard"))
    if not store or store["status"] != "approved":
        return render_template("merchant/store_form.html", store=store)
    stats = one("""SELECT COUNT(*) orders, COALESCE(SUM(CASE status WHEN 'تم التسليم' THEN total END),0) sales,
        COALESCE(SUM(CASE status WHEN 'تم التسليم' THEN total-commission END),0) net FROM orders WHERE store_id=?""",
                store["id"])
    orders = with_items(query("SELECT * FROM orders WHERE store_id=? ORDER BY id DESC", store["id"]))
    products = query("SELECT * FROM products WHERE store_id=? AND deleted=0 ORDER BY id DESC", store["id"])
    return render_template("merchant/dashboard.html", store=store, stats=stats, orders=orders,
                           products=products, next_statuses=next_statuses)


@bp.route("/product", methods=["GET", "POST"])
@bp.route("/product/<int:pid>", methods=["GET", "POST"])
@login_required
def product(pid=None):
    store = approved_store()
    item = None
    if pid:
        item = one("SELECT * FROM products WHERE id=? AND store_id=? AND deleted=0", pid, store["id"]) or abort(404)
    if request.method == "POST":
        category = one("SELECT id FROM categories WHERE id=?", request.form.get("category_id", type=int))
        if not category:
            raise Invalid("اختاري القسم")
        values = [category["id"], text("name", "اسم المنتج", 80), text("description", "الوصف", 1000, False),
                  number("price", "السعر", 250, 100_000_000), number("stock", "الكمية", 0, 100_000)]

        files = [f for f in request.files.getlist("media") if f and f.filename]
        existing = one("SELECT COUNT(*) n FROM product_media WHERE product_id=?", pid)["n"] if item else 0
        if existing + len(files) > MAX_MEDIA:
            raise Invalid(f"الحد الأقصى {MAX_MEDIA} ملفات للمنتج الواحد")
        saved = [save_media(f) for f in files]

        image = item["image"] if item else None
        if not image:  # أول صورة ترفعينها تصير الصورة الرئيسية
            image = next((name for name, kind, _storage_id in saved if kind == "image"), None)

        if item:
            run("UPDATE products SET category_id=?,name=?,description=?,price=?,stock=?,image=? WHERE id=?",
                *values, image, pid)
            product_id = pid
        else:
            product_id = run("""INSERT INTO products(category_id,name,description,price,stock,image,store_id)
                                VALUES(?,?,?,?,?,?,?)""", *values, image, store["id"]).lastrowid
        for pos, (name, kind, storage_id) in enumerate(saved, start=existing):
            run("INSERT INTO product_media(product_id,filename,kind,position,storage_id) VALUES(?,?,?,?,?)",
                product_id, name, kind, pos, storage_id)
        flash("تم حفظ المنتج")
        return redirect(url_for("merchant.dashboard"))
    media = query("SELECT * FROM product_media WHERE product_id=? ORDER BY position, id", pid) if item else []
    return render_template("merchant/product_form.html", p=item, media=media)


@bp.post("/product/<int:pid>/delete")
@login_required
def product_delete(pid):
    store = approved_store()
    # حذف منطقي حتى تبقى الطلبات السابقة سليمة
    if not run("UPDATE products SET deleted=1 WHERE id=? AND store_id=?", pid, store["id"]).rowcount:
        abort(404)
    run("DELETE FROM cart WHERE product_id=?", pid)
    flash("تم حذف المنتج")
    return redirect(url_for("merchant.dashboard"))


@bp.post("/product/<int:pid>/media/<int:mid>/delete")
@login_required
def media_delete(pid, mid):
    store = approved_store()
    m = one("""SELECT m.* FROM product_media m JOIN products p ON p.id=m.product_id
               WHERE m.id=? AND p.id=? AND p.store_id=?""", mid, pid, store["id"]) or abort(404)
    current_app.extensions["media_storage"].delete(m["filename"], m["storage_id"])
    run("DELETE FROM product_media WHERE id=?", mid)
    run("""UPDATE products SET image=(SELECT filename FROM product_media
           WHERE product_id=? AND kind='image' ORDER BY position LIMIT 1)
           WHERE id=? AND image=?""", pid, pid, m["filename"])
    flash("تم حذف الملف")
    return redirect(url_for("merchant.product", pid=pid))


@bp.post("/orders/<int:oid>/status")
@login_required
def order_status(oid):
    store = approved_store()
    with transaction():
        order = one("SELECT * FROM orders WHERE id=? AND store_id=?", oid, store["id"]) or abort(404)
        status = request.form.get("status")
        if status not in next_statuses(order["status"]):
            raise Invalid("لا يمكن الانتقال إلى هذه الحالة")
        if status == "ملغي":
            cancel_order(oid)
        else:
            run("UPDATE orders SET status=? WHERE id=?", status, oid)
        notify(order["user_id"], f"طلبك {oid}: {status}", url_for("shop.orders"))
    return redirect(url_for("merchant.dashboard"))