import sqlite3
c = sqlite3.connect('instance/shaheera.db')
print("قبل:", [r[1] for r in c.execute("PRAGMA table_info(product_media)")])
c.execute("DROP TABLE IF EXISTS product_media")
c.execute("""
CREATE TABLE product_media (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'image',
  position INTEGER NOT NULL DEFAULT 0
)
""")
c.commit()
print("بعد:", [r[1] for r in c.execute("PRAGMA table_info(product_media)")])