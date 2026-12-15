from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.core.config import settings

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

-- 1. FLOWER CATALOG
CREATE TABLE IF NOT EXISTS flowers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    old_price INTEGER NOT NULL DEFAULT 0,
    price INTEGER NOT NULL DEFAULT 0,
    has_price INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    components_text TEXT NOT NULL DEFAULT '',
    tags_text TEXT NOT NULL DEFAULT '',
    primary_flower_type TEXT NOT NULL DEFAULT '',
    arrangement_type TEXT NOT NULL DEFAULT 'bouquet', -- bouquet | basket | box | stand | pot
    color TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT '',
    is_funeral INTEGER NOT NULL DEFAULT 0,
    prep_minutes INTEGER NOT NULL DEFAULT 45,
    is_active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_flowers_active_price ON flowers(is_active, has_price, price);
CREATE INDEX IF NOT EXISTS idx_flowers_filters ON flowers(is_active, is_funeral, primary_flower_type, arrangement_type, color);

-- Full-Text Search (FTS5) synced with flowers
CREATE VIRTUAL TABLE IF NOT EXISTS flowers_fts USING fts5(
    flower_id UNINDEXED,
    name,
    components_text,
    tags_text,
    description,
    tokenize='unicode61 remove_diacritics 0'
);

CREATE TRIGGER IF NOT EXISTS trg_flowers_ai AFTER INSERT ON flowers BEGIN
    INSERT INTO flowers_fts(flower_id, name, components_text, tags_text, description)
    VALUES (new.id, new.name, new.components_text, new.tags_text, new.description);
END;

CREATE TRIGGER IF NOT EXISTS trg_flowers_ad AFTER DELETE ON flowers BEGIN
    DELETE FROM flowers_fts WHERE flower_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS trg_flowers_au AFTER UPDATE ON flowers BEGIN
    DELETE FROM flowers_fts WHERE flower_id = old.id;
    INSERT INTO flowers_fts(flower_id, name, components_text, tags_text, description)
    VALUES (new.id, new.name, new.components_text, new.tags_text, new.description);
END;

-- 2. FRESH FLOWER INVENTORY (MATERIALS & RECIPES)
CREATE TABLE IF NOT EXISTS flower_materials (
    material_code TEXT PRIMARY KEY,
    material_name TEXT NOT NULL UNIQUE,
    unit TEXT NOT NULL DEFAULT 'stem',
    stock_qty INTEGER NOT NULL DEFAULT 0,
    reserved_qty INTEGER NOT NULL DEFAULT 0,
    min_threshold INTEGER NOT NULL DEFAULT 10,
    shelf_life_hours INTEGER NOT NULL DEFAULT 72,
    last_restocked_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS product_recipes (
    flower_id TEXT NOT NULL,
    material_code TEXT NOT NULL,
    qty_required INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (flower_id, material_code),
    FOREIGN KEY (flower_id) REFERENCES flowers(id) ON DELETE CASCADE,
    FOREIGN KEY (material_code) REFERENCES flower_materials(material_code) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS inventory_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_code TEXT NOT NULL,
    order_id TEXT,
    movement_type TEXT NOT NULL, -- RESTOCK | RESERVE | RELEASE | DEDUCT | SPOILAGE | PREORDER
    qty_change INTEGER NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (material_code) REFERENCES flower_materials(material_code)
);

-- 3. CUSTOMER CRM
CREATE TABLE IF NOT EXISTS customers (
    phone TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    default_address TEXT DEFAULT '',
    saved_addresses_json TEXT NOT NULL DEFAULT '[]',
    total_orders INTEGER NOT NULL DEFAULT 0,
    total_spent INTEGER NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT 'STANDARD', -- STANDARD | SILVER | GOLD | VIP
    favorite_flowers_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS customer_occasions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL,
    occasion_name TEXT NOT NULL,
    occasion_date TEXT NOT NULL, -- MM-DD
    recipient_name TEXT DEFAULT '',
    last_reminded_year INTEGER,
    FOREIGN KEY (phone) REFERENCES customers(phone) ON DELETE CASCADE
);

-- 4. REAL-TIME ORDERS, PAYMENTS & PRE-ORDER PROCUREMENT
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    session_id TEXT DEFAULT '',
    phone TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    delivery_address TEXT NOT NULL,
    shipping_zone TEXT NOT NULL DEFAULT 'inner_central',
    delivery_type TEXT NOT NULL DEFAULT 'STANDARD', -- STANDARD | EXPRESS
    delivery_date TEXT NOT NULL, -- DD/MM/YYYY
    delivery_time TEXT NOT NULL, -- HH:MM
    card_message TEXT DEFAULT '',
    subtotal INTEGER NOT NULL DEFAULT 0,
    shipping_fee INTEGER NOT NULL DEFAULT 0,
    discount_amount INTEGER NOT NULL DEFAULT 0,
    total_amount INTEGER NOT NULL DEFAULT 0,
    payment_method TEXT NOT NULL DEFAULT 'VIETQR', -- VIETQR | COD
    payment_status TEXT NOT NULL DEFAULT 'UNPAID', -- UNPAID | COD_UNPAID | PAID | EXPIRED | REFUNDED
    order_status TEXT NOT NULL DEFAULT 'PENDING_PAYMENT',
    is_preorder INTEGER NOT NULL DEFAULT 0, -- 0: giao từ kho sẵn | 1: đặt trước >= 3 ngày
    hold_expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (phone) REFERENCES customers(phone)
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(order_status, payment_status);
CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders(phone);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    flower_id TEXT NOT NULL,
    flower_name TEXT NOT NULL,
    unit_price INTEGER NOT NULL DEFAULT 0,
    quantity INTEGER NOT NULL DEFAULT 1,
    line_total INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL DEFAULT 'VIETQR',
    amount INTEGER NOT NULL,
    transfer_content TEXT NOT NULL,
    qr_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | PAID | EXPIRED | CANCELLED
    transaction_ref TEXT DEFAULT '',
    expires_at TEXT,
    paid_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS order_status_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS preorder_import_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    material_code TEXT NOT NULL,
    qty_needed INTEGER NOT NULL,
    delivery_date TEXT NOT NULL, -- YYYY-MM-DD
    import_by_date TEXT NOT NULL, -- YYYY-MM-DD (ngày giao - 1 ngày)
    status TEXT NOT NULL DEFAULT 'PENDING_IMPORT', -- PENDING_IMPORT | IMPORTED | CANCELLED
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
    FOREIGN KEY (material_code) REFERENCES flower_materials(material_code)
);

CREATE INDEX IF NOT EXISTS idx_preorder_import_status_date
ON preorder_import_requests(status, import_by_date);

-- 5. AFTERCARE QUEUE
CREATE TABLE IF NOT EXISTS aftercare_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    task_type TEXT NOT NULL, -- CARE_GUIDE_24H | REVIEW_3D | OCCASION_REMINDER
    scheduled_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | SENT | CANCELLED
    message_payload TEXT NOT NULL DEFAULT '',
    sent_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_aftercare_due ON aftercare_tasks(status, scheduled_at);

-- 6. HUMAN HANDOFF & SUPPORT TICKETS
CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    phone TEXT DEFAULT '',
    customer_name TEXT DEFAULT '',
    category TEXT NOT NULL DEFAULT 'HUMAN_AGENT', -- COMPLAINT | CUSTOM_DESIGN | HUMAN_AGENT | OTHER
    priority TEXT NOT NULL DEFAULT 'NORMAL',      -- HIGH | NORMAL
    order_id TEXT DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'OPEN',          -- OPEN | IN_PROGRESS | RESOLVED | CLOSED
    assigned_staff TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_support_tickets_status
ON support_tickets(status, priority, created_at);

CREATE INDEX IF NOT EXISTS idx_support_tickets_session
ON support_tickets(session_id, status);

CREATE TABLE IF NOT EXISTS support_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    sender_role TEXT NOT NULL, -- CUSTOMER | STAFF | SYSTEM
    sender_name TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (ticket_id) REFERENCES support_tickets(ticket_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_support_messages_ticket
ON support_messages(ticket_id, id);

"""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or settings.sqlite_db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        if immediate:
            conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    with db_session(db_path, immediate=True) as conn:
        conn.executescript(SCHEMA_SQL)

        # Migration tự động cho file flora.db đã tạo trước đó
        order_cols = {r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if "is_preorder" not in order_cols:
            conn.execute("ALTER TABLE orders ADD COLUMN is_preorder INTEGER NOT NULL DEFAULT 0;")

        pay_cols = {r["name"] for r in conn.execute("PRAGMA table_info(payments)").fetchall()}
        if "expires_at" not in pay_cols:
            conn.execute("ALTER TABLE payments ADD COLUMN expires_at TEXT;")