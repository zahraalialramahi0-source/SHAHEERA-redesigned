import re
import secrets
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).parent
PHOTOS = ROOT / "product_photos"
UPLOADS = ROOT / "instance" / "uploads"
DB = ROOT / "instance" / "shaheera.db"


def sniff(path):
    head = path.read_bytes()[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg", "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp", "image"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", "video"
    if head[4:8] == b"ftyp":
        return ("mov" if head[8:12] == b"qt  " else "mp4"), "video"
    return None, None


def main():
    UPLOADS.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB)
    done = 0
    for f in sorted(PHOTOS.iterdir()):
        m = re.match(r"^(\d+)", f.name)
        if not f.is_file() or not m:
            print("تخطي", f.name)
            continue
        pid = int(m.group(1))
        if not db.execute("SELECT 1 FROM products WHERE id=? AND deleted=0", (pid,)).fetchone():
            print("لا يوجد منتج", pid)
            continue
        ext, kind = sniff(f)
        if not ext:
            print("ليس صورة أو فيديو:", f.name)
            continue
        name = f"{secrets.token_hex(16)}.{ext}"
        shutil.copy2(f, UPLOADS / name)
        pos = db.execute("SELECT COUNT(*) FROM product_media WHERE product_id=?", (pid,)).fetchone()[0]
        db.execute("INSERT INTO product_media(product_id,filename,kind,position) VALUES(?,?,?,?)",
                   (pid, name, kind, pos))
        if kind == "image":
            db.execute("UPDATE products SET image=? WHERE id=?", (name, pid))
        print("تم:", f.name, "-> منتج", pid)
        done += 1
    db.commit()
    db.close()
    print("انتهى:", done)


main()