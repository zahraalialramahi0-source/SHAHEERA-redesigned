"""صفحات الزبونة."""
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_from_directory, url_for)

import sample_data
from db import notify, one, query, run, transaction
from security import Invalid, clean_phone, login_required, number, text

bp = Blueprint("shop", __name__)

# ما يظهر للعامة: منتج غير محذوف ولا مخفي، من متجر معتمد وصاحبته غير موقوفة
VISIBLE = "p.deleted=0 AND p.hidden=0 AND s.status='approved' AND u.is_active=1"
PRODUCTS = """SELECT p.*, s.name store_name, s.city store_city, c.slug category,
  (SELECT ROUND(AVG(rating),1) FROM reviews WHERE product_id=p.id) rating
  FROM products p JOIN stores s ON s.id=p.store_id JOIN users u ON u.id=s.user_id
  JOIN categories c ON c.id=p.category_id WHERE """ + VISIBLE
STORES = "SELECT s.* FROM stores s JOIN users u ON u.id=s.user_id WHERE s.status='approved' AND u.is_active=1"


def product_or_404(pid):
    return one(PRODUCTS + " AND p.id=?", pid) or abort(404)


def back(default="shop.home"):
    ref = request.referrer or ""
    return redirect(ref if ref.startswith(request.host_url) else url_for(default))


@bp.get("/")
def home():
    return render_template("store/home.html", products=query(PRODUCTS + " ORDER BY p.id DESC LIMIT 8"),
                           stores=query(STORES + " ORDER BY s.id LIMIT 8"))


@bp.get("/products")
def products():
    q = request.args.get("q", "").strip()[:100]
    category = request.args.get("category", "")
    max_price = request.args.get("max_price", type=int)
    sort = request.args.get("sort", "")
    sql, args = PRODUCTS, []
    if q:
        sql += " AND (instr(lower(p.name),lower(?)) OR instr(lower(p.description),lower(?)) OR instr(lower(s.name),lower(?)))"
        args += [q, q, q]
    if category:
        sql += " AND c.slug=?"
        args.append(category)
    if max_price is not None:
        sql += " AND p.price<=?"
        args.append(max(0, min(max_price, 10**12)))
    order = {"cheap": "p.price", "costly": "p.price DESC", "rating": "rating DESC"}.get(sort, "p.id DESC")
    return render_template("store/products.html", products=query(f"{sql} ORDER BY {order}", *args),
                           q=q, category=category, max_price=max_price, sort=sort)


@bp.get("/products/<int:pid>")
def product(pid):
    item = product_or_404(pid)
    reviews = query("""SELECT r.*, u.name FROM reviews r JOIN users u ON u.id=r.user_id
                       WHERE r.product_id=? ORDER BY r.id DESC""", pid)
    can_review = g.user and one("""SELECT 1 FROM orders o JOIN order_items i ON i.order_id=o.id
        WHERE o.user_id=? AND i.product_id=? AND o.status='تم التسليم'""", g.user["id"], pid)
    return render_template("store/product.html", p=item, reviews=reviews, can_review=can_review)


@bp.post("/products/<int:pid>/review")
@login_required
def review(pid):
    product_or_404(pid)
    if not one("""SELECT 1 FROM orders o JOIN order_items i ON i.order_id=o.id
                  WHERE o.user_id=? AND i.product_id=? AND o.status='تم التسليم'""", g.user["id"], pid):
        abort(403)
    run("""INSERT INTO reviews(user_id,product_id,rating,comment) VALUES(?,?,?,?)
           ON CONFLICT(user_id,product_id) DO UPDATE SET rating=excluded.rating, comment=excluded.comment""",
        g.user["id"], pid, number("rating", "التقييم", 1, 5), text("comment", "التعليق", 500, False))
    flash("تم حفظ تقييمك")
    return redirect(url_for("shop.product", pid=pid))


@bp.get("/stores")
def stores():
    return render_template("store/stores.html", stores=query(STORES + " ORDER BY s.name"))


@bp.get("/stores/<int:sid>")
def store(sid):
    item = one(STORES + " AND s.id=?", sid) or abort(404)
    return render_template("store/store.html", store=item,
                           products=query(PRODUCTS + " AND s.id=? ORDER BY p.id DESC", sid))


@bp.get("/uploads/<name>")
def upload(name):
    return send_from_directory(current_app.config["UPLOADS"], name)


@bp.post("/favorites/<int:pid>")
@login_required
def favorite(pid):
    product_or_404(pid)
    if not run("DELETE FROM favorites WHERE user_id=? AND product_id=?", g.user["id"], pid).rowcount:
        run("INSERT INTO favorites VALUES(?,?)", g.user["id"], pid)
    return back()


@bp.get("/favorites")
@login_required
def favorites():
    sql = PRODUCTS + " AND p.id IN (SELECT product_id FROM favorites WHERE user_id=?)"
    return render_template("store/favorites.html", products=query(sql, g.user["id"]))


@bp.post("/cart/add/<int:pid>")
@login_required
def cart_add(pid):
    item = product_or_404(pid)
    store_owner = one("SELECT user_id FROM stores WHERE id=?", item["store_id"])["user_id"]
    if store_owner == g.user["id"]:
        raise Invalid("لا يمكنكِ الشراء من متجرك")
    row = one("SELECT qty FROM cart WHERE user_id=? AND product_id=?", g.user["id"], pid)
    qty = (row["qty"] if row else 0) + 1
    if qty > item["stock"]:
        raise Invalid("لا توجد كمية إضافية من هذا المنتج")
    run("""INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,product_id) DO UPDATE SET qty=excluded.qty""",
        g.user["id"], pid, qty)
    flash("أضيف إلى السلة")
    return back()


@bp.post("/cart/update/<int:pid>")
@login_required
def cart_update(pid):
    qty = number("qty", "الكمية", 0, 999)
    if qty:
        run("UPDATE cart SET qty=? WHERE user_id=? AND product_id=?", qty, g.user["id"], pid)
    else:
        run("DELETE FROM cart WHERE user_id=? AND product_id=?", g.user["id"], pid)
    return redirect(url_for("shop.cart"))


def cart_lines():
    return query(f"""SELECT p.id, p.name, p.price, p.stock, p.store_id, c.qty, ({VISIBLE}) available, s.user_id owner
        FROM cart c JOIN products p ON p.id=c.product_id JOIN stores s ON s.id=p.store_id
        JOIN users u ON u.id=s.user_id WHERE c.user_id=?""", g.user["id"])


@bp.get("/cart")
@login_required
def cart():
    lines = cart_lines()
    return render_template("store/cart.html", lines=lines, total=sum(r["price"] * r["qty"] for r in lines),
                           addresses=query("SELECT * FROM addresses WHERE user_id=? AND deleted=0", g.user["id"]))


@bp.post("/checkout")
@login_required
def checkout():
    address = one("SELECT * FROM addresses WHERE id=? AND user_id=? AND deleted=0",
                  request.form.get("address_id", type=int), g.user["id"])
    if not address:
        raise Invalid("أضيفي عنوان التوصيل واختاريه")
    with transaction():
        lines = cart_lines()
        if not lines:
            raise Invalid("سلتك فارغة")
        rate = int(one("SELECT value FROM settings WHERE key='commission'")["value"])
        by_store = {}
        for line in lines:
            if not line["available"] or line["qty"] > line["stock"]:
                raise Invalid(f"«{line['name']}» غير متوفر بالكمية المطلوبة. عدّلي السلة.")
            by_store.setdefault(line["store_id"], []).append(line)
        for store_id, items in by_store.items():  # طلب مستقل لكل متجر
            total = sum(i["price"] * i["qty"] for i in items)
            oid = run("""INSERT INTO orders(user_id,store_id,full_name,phone,governorate,details,total,commission)
                         VALUES(?,?,?,?,?,?,?,?)""", g.user["id"], store_id, address["full_name"], address["phone"],
                      address["governorate"], address["details"], total, total * rate // 100).lastrowid
            for i in items:
                run("INSERT INTO order_items(order_id,product_id,name,price,qty) VALUES(?,?,?,?,?)",
                    oid, i["id"], i["name"], i["price"], i["qty"])
                run("UPDATE products SET stock=stock-? WHERE id=?", i["qty"], i["id"])
            notify(items[0]["owner"], f"طلب جديد رقم {oid}", url_for("merchant.dashboard"))
        run("DELETE FROM cart WHERE user_id=?", g.user["id"])
    flash("تم إرسال طلبك. الدفع عند الاستلام.")
    return redirect(url_for("shop.orders"))


def with_items(orders):
    return [dict(o, items=query("SELECT * FROM order_items WHERE order_id=?", o["id"])) for o in orders]


def cancel_order(order_id):
    """يُستدعى داخل معاملة: يلغي الطلب ويعيد الكميات للمخزون."""
    run("UPDATE orders SET status='ملغي' WHERE id=?", order_id)
    for item in query("SELECT * FROM order_items WHERE order_id=?", order_id):
        run("UPDATE products SET stock=stock+? WHERE id=?", item["qty"], item["product_id"])


@bp.get("/orders")
@login_required
def orders():
    rows = query("""SELECT o.*, s.name store_name FROM orders o JOIN stores s ON s.id=o.store_id
                    WHERE o.user_id=? ORDER BY o.id DESC""", g.user["id"])
    return render_template("store/orders.html", orders=with_items(rows), statuses=sample_data.ORDER_STATUSES)


@bp.post("/orders/<int:oid>/cancel")
@login_required
def order_cancel(oid):
    with transaction():
        order = one("""SELECT o.*, s.user_id owner FROM orders o JOIN stores s ON s.id=o.store_id
                       WHERE o.id=? AND o.user_id=?""", oid, g.user["id"]) or abort(404)
        if order["status"] not in sample_data.ORDER_STATUSES[:2]:
            raise Invalid("لا يمكن إلغاء الطلب بعد بدء تجهيزه")
        cancel_order(oid)
        notify(order["owner"], f"ألغت الزبونة الطلب {oid}", url_for("merchant.dashboard"))
    return redirect(url_for("shop.orders"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        governorate = request.form.get("governorate")
        if governorate not in sample_data.GOVERNORATES:
            raise Invalid("اختاري المحافظة")
        run("INSERT INTO addresses(user_id,full_name,phone,governorate,details) VALUES(?,?,?,?,?)",
            g.user["id"], text("full_name", "الاسم", 60), clean_phone(request.form.get("phone", "")),
            governorate, text("details", "العنوان", 300))
        flash("تم حفظ العنوان")
        return back("shop.account")
    return render_template("account/account.html",
                           addresses=query("SELECT * FROM addresses WHERE user_id=? AND deleted=0", g.user["id"]))


@bp.post("/addresses/<int:aid>/delete")
@login_required
def address_delete(aid):
    run("UPDATE addresses SET deleted=1 WHERE id=? AND user_id=?", aid, g.user["id"])
    return redirect(url_for("shop.account"))


@bp.route("/complaints", methods=["GET", "POST"])
@login_required
def complaints():
    uid = g.user["id"]
    mine = """SELECT o.id FROM orders o JOIN stores s ON s.id=o.store_id WHERE o.user_id=? OR s.user_id=?"""
    if request.method == "POST":
        order_id = request.form.get("order_id", type=int)
        if order_id and order_id not in [r["id"] for r in query(mine, uid, uid)]:
            abort(403)
        run("INSERT INTO complaints(user_id,order_id,body) VALUES(?,?,?)", uid, order_id or None,
            text("body", "نص الشكوى", 1000))
        for admin in query("SELECT id FROM users WHERE is_admin=1"):
            notify(admin["id"], "شكوى جديدة", url_for("admin.complaints"))
        flash("وصلت شكواكِ إلى الإدارة")
        return redirect(url_for("shop.complaints"))
    return render_template("account/complaints.html", orders=query(mine + " ORDER BY o.id DESC", uid, uid),
                           complaints=query("SELECT * FROM complaints WHERE user_id=? ORDER BY id DESC", uid))


@bp.get("/notifications")
@login_required
def notifications():
    rows = query("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 50", g.user["id"])
    run("UPDATE notifications SET is_read=1 WHERE user_id=?", g.user["id"])
    return render_template("account/notifications.html", notes=rows)
