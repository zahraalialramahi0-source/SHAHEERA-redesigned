"""اختبار من البداية للنهاية على قاعدة بيانات مؤقتة."""
import io
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import db
from app import create_app, seed
from media_storage import ImageKitMediaStorage

PASSWORD = "test-only-" + "x" * 8  # لقاعدة اختبار مؤقتة فقط
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(self.tmp.name)
        with self.app.app_context():
            seed()
            db.run("INSERT INTO users(name,phone,password_hash,governorate,is_admin) VALUES('Admin',?,?,?,1)",
                   "07700000000", generate_password_hash(PASSWORD), "بغداد")

    def tearDown(self):
        self.tmp.cleanup()

    def sql(self, statement, *args):
        with self.app.app_context():
            return [tuple(r) for r in db.query(statement, *args)]

    def post(self, client, url, **data):
        with client.session_transaction() as s:
            s.setdefault("csrf", "t")
            token = s["csrf"]
        return client.post(url, data={"csrf": token, **data}, follow_redirects=True)

    def register(self, phone, name="زبونة"):
        client = self.app.test_client()
        res = self.post(client, "/register", name=name, phone=phone, password=PASSWORD, governorate="بغداد")
        self.assertEqual(res.status_code, 200)
        return client

    def admin(self):
        client = self.app.test_client()
        self.post(client, "/login", phone="07700000000", password=PASSWORD)
        return client

    def merchant(self):
        """تاجرة بمتجر معتمد ومنتج واحد بكمية 3."""
        client = self.register("07711111111", "تاجرة")
        self.post(client, "/merchant/", name="متجر الاختبار", city="بغداد", about="")
        sid = self.sql("SELECT id FROM stores WHERE name='متجر الاختبار'")[0][0]
        self.post(self.admin(), f"/admin/stores/{sid}/approved")
        self.post(client, "/merchant/product", name="شال اختبار", category_id="1", price="٢٠٠٠٠", stock="3",
                  description="", media=(io.BytesIO(PNG), "a.png"))
        return client, self.sql("SELECT id FROM products WHERE name='شال اختبار'")[0][0]

    def buy(self, client, pid, qty=1):
        for _ in range(qty):
            self.post(client, f"/cart/add/{pid}")
        self.post(client, "/account", full_name="سارة", phone="07722222222", governorate="بغداد", details="الكرادة")
        aid = self.sql("SELECT id FROM addresses ORDER BY id DESC")[0][0]
        return self.post(client, "/checkout", address_id=aid)


class ShopTest(Base):
    def test_full_order_cycle(self):
        seller, pid = self.merchant()
        buyer = self.register("07722222222")
        self.buy(buyer, pid, 2)
        oid, total, commission, status = self.sql("SELECT id,total,commission,status FROM orders")[0]
        self.assertEqual((total, commission, status), (40000, 4000, "جديد"))
        self.assertEqual(self.sql("SELECT stock FROM products WHERE id=?", pid), [(1,)])
        self.assertIn("طلب جديد", seller.get("/notifications").get_data(as_text=True))
        self.assertEqual(self.post(buyer, f"/products/{pid}/review", rating="5").status_code, 403)
        self.post(seller, f"/merchant/orders/{oid}/status", status="تم التسليم")  # قفزة ممنوعة
        self.assertEqual(self.sql("SELECT status FROM orders"), [("جديد",)])
        for step in ("قيد التأكيد", "قيد التجهيز", "تم الشحن", "تم التسليم"):
            self.post(seller, f"/merchant/orders/{oid}/status", status=step)
        self.assertEqual(self.sql("SELECT status FROM orders"), [("تم التسليم",)])
        self.assertIn("36,000", seller.get("/merchant/").get_data(as_text=True))
        self.post(buyer, f"/products/{pid}/review", rating="5", comment="<script>x</script>")
        page = buyer.get(f"/products/{pid}").get_data(as_text=True)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>x", page)

    def test_cancel_restores_stock_and_no_oversell(self):
        _, pid = self.merchant()
        first, second = self.register("07722222222"), self.register("07733333333")
        self.post(second, f"/cart/add/{pid}")
        self.buy(first, pid, 3)
        self.buy(second, pid, 0)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), [(1,)])
        self.post(first, f"/orders/{self.sql('SELECT id FROM orders')[0][0]}/cancel")
        self.assertEqual(self.sql("SELECT stock FROM products WHERE id=?", pid), [(3,)])

    def test_permissions_and_csrf(self):
        seller, pid = self.merchant()
        buyer = self.register("07722222222")
        self.assertEqual(buyer.get("/admin/").status_code, 403)
        self.assertEqual(buyer.get(f"/merchant/product/{pid}").status_code, 403)
        self.assertEqual(self.app.test_client().get("/admin/").status_code, 302)
        self.assertEqual(buyer.post(f"/cart/add/{pid}").status_code, 400)
        self.assertEqual(self.post(seller, "/merchant/product/1").status_code, 404)  # منتج متجر آخر
        self.assertEqual(self.post(seller, "/merchant/product/1/delete").status_code, 404)

    def test_image_validation(self):
        seller, pid = self.merchant()
        image = self.sql("SELECT image FROM products WHERE id=?", pid)[0][0]
        res = seller.get(f"/uploads/{image}")
        self.assertEqual(res.status_code, 200)
        res.close()
        self.post(seller, "/merchant/product", name="ملف مزيف", category_id="1", price="1000", stock="1",
                  media=(io.BytesIO(b"<svg onload=alert(1)>"), "a.png"))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM products WHERE name='ملف مزيف'"), [(0,)])

    def test_admin_can_create_product_with_local_image(self):
        self.merchant()
        sid = self.sql("SELECT id FROM stores WHERE name='متجر الاختبار'")[0][0]
        admin = self.admin()
        response = self.post(admin, "/admin/products/new", store_id=str(sid), category_id="1",
                             name="منتج الإدارة", price="1200", stock="2",
                             media=(io.BytesIO(PNG), "admin.png"))
        self.assertEqual(response.request.path, "/admin/products")
        product_id, image = self.sql("SELECT id,image FROM products WHERE name='منتج الإدارة'")[0]
        media = self.sql("SELECT filename,kind,storage_id FROM product_media WHERE product_id=?", product_id)[0]
        self.assertEqual((image, media[0], media[1], media[2]), (media[0], media[0], "image", None))
        self.assertTrue((Path(self.tmp.name) / "uploads" / image).is_file())
        page = self.app.test_client().get(f"/products/{product_id}").get_data(as_text=True)
        self.assertIn(f"/uploads/{image}", page)
        self.assertEqual(self.register("07722222222").get("/admin/products/new").status_code, 403)

    def test_admin_can_edit_product(self):
        self.merchant()
        sid = self.sql("SELECT id FROM stores WHERE name='متجر الاختبار'")[0][0]
        admin = self.admin()
        self.post(admin, "/admin/products/new", store_id=str(sid), category_id="1",
                  name="قبل", price="1200", stock="2", media=(io.BytesIO(PNG), "a.png"))
        pid = self.sql("SELECT id FROM products WHERE name='قبل'")[0][0]
        self.assertEqual(admin.get(f"/admin/products/{pid}/edit").status_code, 200)
        response = self.post(admin, f"/admin/products/{pid}/edit", category_id="1", name="بعد",
                             price="3000", stock="7", description="وصف",
                             media=(io.BytesIO(PNG), "b.png"))
        self.assertEqual(response.request.path, "/admin/products")
        self.assertEqual(self.sql("SELECT name,price,stock,store_id FROM products WHERE id=?", pid),
                         [("بعد", 3000, 7, sid)])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM product_media WHERE product_id=?", pid), [(2,)])
        mid = self.sql("SELECT id FROM product_media WHERE product_id=? ORDER BY id", pid)[0][0]
        self.post(admin, f"/admin/products/{pid}/media/{mid}/delete")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM product_media WHERE product_id=?", pid), [(1,)])
        self.assertIn("بعد", admin.get("/admin/products").get_data(as_text=True))

    def test_imagekit_storage_upload_and_delete(self):
        uploaded_files = []
        def upload(**kwargs):
            uploaded_files.append(kwargs)
            return SimpleNamespace(url="https://ik.example/shaheera/products/photo.png", file_id="remote-file-id")

        fake_files = SimpleNamespace(
            upload=upload,
            delete=lambda file_id: deleted.append(file_id),
        )
        deleted = []
        with patch("imagekitio.ImageKit", return_value=SimpleNamespace(files=fake_files)) as imagekit:
            storage = ImageKitMediaStorage("private-key", "https://ik.example")
            reference, storage_id = storage.save(PNG, "photo.png")
            storage.delete(reference, storage_id)
        imagekit.assert_called_once_with(private_key="private-key")
        self.assertEqual(reference, "https://ik.example/shaheera/products/photo.png")
        self.assertEqual(deleted, ["remote-file-id"])
        self.assertEqual(uploaded_files[0]["file"], PNG)
        self.assertEqual(uploaded_files[0]["folder"], "/shaheera/products")

    def test_accounts(self):
        client = self.register("07722222222")
        self.assertNotEqual(self.sql("SELECT password_hash FROM users WHERE phone='07722222222'")[0][0], PASSWORD)
        self.post(client, "/logout")
        self.assertEqual(client.get("/orders").status_code, 302)
        res = self.post(client, "/login?next=//evil.example", phone="07722222222", password=PASSWORD)
        self.assertEqual(res.request.path, "/")
        for _ in range(5):
            self.post(client, "/login", phone="07744444444", password="wrong-wrong")
        page = self.post(client, "/login", phone="07744444444", password="wrong-wrong").get_data(as_text=True)
        self.assertIn("محاولات كثيرة", page)

    def test_admin_actions(self):
        _, pid = self.merchant()
        buyer, admin = self.register("07722222222"), self.admin()
        self.post(buyer, "/complaints", body="تأخر الرد")
        self.post(admin, "/admin/complaints/1", reply="نتابع الموضوع")
        self.assertIn("نتابع الموضوع", buyer.get("/complaints").get_data(as_text=True))
        self.post(admin, "/admin/commission", rate="15")
        self.buy(buyer, pid)
        self.assertEqual(self.sql("SELECT commission FROM orders"), [(3000,)])
        self.post(admin, f"/admin/products/{pid}/toggle")
        self.assertEqual(buyer.get(f"/products/{pid}").status_code, 404)
        uid = self.sql("SELECT id FROM users WHERE phone='07722222222'")[0][0]
        self.post(admin, f"/admin/users/{uid}/toggle")
        self.assertEqual(buyer.get("/orders").status_code, 302)

    def test_every_page_and_link(self):
        seller, pid = self.merchant()
        self.buy(self.register("07722222222"), pid)
        for client in (self.app.test_client(), seller, self.admin()):
            seen, queue = set(), ["/"]
            while queue:
                url = queue.pop()
                if url in seen:
                    continue
                seen.add(url)
                res = client.get(url)
                self.assertIn(res.status_code, (200, 302), url)
                if res.mimetype == "text/html":
                    queue += [u.replace("&amp;", "&").split("#")[0] for u in
                              re.findall(r'href="(/[^"]*)"', res.get_data(as_text=True))]
                res.close()
            self.assertGreater(len(seen), 15)


if __name__ == "__main__":
    unittest.main()
