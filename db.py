"""
db.py — Database Interface for Product Rates AI (Supabase PostgreSQL + SQLite Fallback).
Provides fast canonical lookup, safe validation, atomic upsert, and scan tracking.
"""

import os
import re
import json
import sqlite3
import datetime
from typing import Dict, Any, Optional

try:
    from supabase import create_client, Client
    HAS_SUPABASE = True
except ImportError:
    HAS_SUPABASE = False
    Client = Any

# Environment configuration
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", os.getenv("SUPABASE_KEY", "")).strip()

_supabase_client: Optional[Any] = None
SQLITE_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "products.db")


def get_db_client() -> Optional[Any]:
    """Returns a singleton Supabase client if configured."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

    if not HAS_SUPABASE or not SUPABASE_URL or not SUPABASE_KEY:
        return None

    try:
        _supabase_client = create_client(SUPABASE_URL, SUPABASE_KEY)
        return _supabase_client
    except Exception as e:
        print(f"[db] Error initializing Supabase client: {e}")
        return None


def _init_sqlite_db():
    """Initializes local SQLite database if Supabase is not configured."""
    try:
        conn = sqlite3.connect(SQLITE_DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id TEXT PRIMARY KEY,
                normalized_key TEXT NOT NULL UNIQUE,
                brand TEXT NOT NULL,
                product_name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                category TEXT,
                overall_rating REAL,
                buy_recommendation TEXT,
                quick_summary TEXT,
                best_for TEXT,
                not_recommended_for TEXT,
                pros TEXT,
                cons TEXT,
                good_points TEXT,
                things_to_know TEXT,
                skin_types TEXT,
                contains TEXT,
                ingredients TEXT,
                ingredients_to_watch TEXT,
                hero_ingredients TEXT,
                possible_allergens TEXT,
                pregnancy TEXT,
                safe_for_children TEXT,
                daily_use TEXT,
                final_verdict TEXT,
                confidence INTEGER DEFAULT 0,
                analysis_json TEXT NOT NULL,
                scan_count INTEGER DEFAULT 1,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sqlite_normalized_name ON products(normalized_name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sqlite_brand ON products(brand)")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[db] Error initializing SQLite database: {e}")


_init_sqlite_db()


def generate_normalized_key(brand: str, product_name: str) -> str:
    """
    Generates canonical lookup key:
    "Cetaphil", "Gentle Skin Cleanser 118 ML" -> "cetaphil:gentle_skin_cleanser"
    Preserves meaningful variants (SPF 50, Vitamin C, 2% Salicylic Acid, etc.).
    Strips trailing ellipses and truncated dots (... / …).
    """
    clean_b = (brand or "").strip().lower()
    clean_p = (product_name or "").strip()

    # Strip trailing ellipses / dots / incomplete words
    clean_p = re.sub(r'[\.\s\…]+$', '', clean_p)

    if clean_b == "unknown":
        clean_b = ""

    # If brand name is repeated at the start of product_name, strip it out from product_name
    if clean_b and clean_p.lower().startswith(clean_b + " "):
        clean_p = clean_p[len(clean_b):].strip()

    # Clean volume/packaging units while keeping variant info
    clean_p = re.sub(r'\b\d+(\.\d+)?\s*(ml|g|gm|kg|fl\s*oz|oz|l)\b', '', clean_p, flags=re.IGNORECASE)
    clean_p = re.sub(r'\b(net\s*wt|net\s*vol|pack\s*of\s*\d+|for\s+normal\s+to\s+dry\s+skin|all\s+skin\s+types)\b', '', clean_p, flags=re.IGNORECASE)
    clean_p = clean_p.strip().lower()

    if not clean_b and clean_p:
        parts = clean_p.split(None, 1)
        if len(parts) == 2:
            clean_b = parts[0]
            clean_p = parts[1]

    # Normalize punctuation and whitespace into underscore
    b_key = re.sub(r'[^\w]', '', clean_b)
    p_key = re.sub(r'[^\w\s]', '', clean_p)
    p_key = re.sub(r'\s+', '_', p_key.strip())

    return f"{b_key}:{p_key}".strip(":")


def generate_normalized_name(brand: str, product_name: str) -> str:
    """
    Generates normalized full name:
    "Cetaphil", "Gentle Skin Cleanser 118 ML" -> "cetaphil gentle skin cleanser"
    """
    clean_b = (brand or "").strip().lower()
    clean_p = (product_name or "").strip().lower()

    # Strip trailing ellipses / dots
    clean_p = re.sub(r'[\.\s\…]+$', '', clean_p)

    if clean_b == "unknown":
        clean_b = ""

    if clean_b and clean_p.startswith(clean_b + " "):
        full = clean_p
    else:
        full = f"{clean_b} {clean_p}".strip()

    full = re.sub(r'\b\d+(\.\d+)?\s*(ml|g|gm|kg|fl\s*oz|oz|l)\b', '', full, flags=re.IGNORECASE)
    full = re.sub(r'\b(net\s*wt|net\s*vol|pack\s*of\s*\d+|for\s+normal\s+to\s+dry\s+skin|all\s+skin\s+types)\b', '', full, flags=re.IGNORECASE)
    full = re.sub(r'[^\w\s]', '', full)
    return re.sub(r'\s+', ' ', full).strip()


def find_product_in_db(brand: str, product_name: str) -> Optional[Dict[str, Any]]:
    """
    Searches Supabase or local SQLite for an existing product using prioritized matching:
    1. Exact or prefix canonical key (e.g. "streaxprofessional:vitariche_gloss_hair_ser")
    2. Normalized full name
    3. Safe brand equality + product name prefix match
    """
    if not product_name or (brand and brand.lower() == "unknown") or product_name.lower() == "unknown":
        return None

    canonical_key = generate_normalized_key(brand, product_name)
    normalized_name = generate_normalized_name(brand, product_name)

    client = get_db_client()

    if client:
        try:
            # Match 1: Exact or prefix canonical key
            res = client.table("products").select("*").ilike("normalized_key", f"{canonical_key}%").limit(1).execute()
            if res.data and len(res.data) > 0:
                item = res.data[0]
                _increment_scan_count_async(item["id"], item.get("scan_count", 1))
                return item.get("analysis_json") or item

            # Match 2: Normalized full name
            res = client.table("products").select("*").ilike("normalized_name", f"{normalized_name}%").limit(1).execute()
            if res.data and len(res.data) > 0:
                item = res.data[0]
                _increment_scan_count_async(item["id"], item.get("scan_count", 1))
                return item.get("analysis_json") or item

            # Match 3: Conservative Brand Match with product prefix
            clean_b = (brand or "").strip().lower()
            if clean_b:
                res = client.table("products").select("*").ilike("brand", clean_b).limit(10).execute()
                if res.data:
                    clean_p = re.sub(r'[\.\s\…]+$', '', product_name.strip().lower())
                    for record in res.data:
                        rec_p = str(record.get("product_name", "")).strip().lower()
                        if rec_p == clean_p or (len(clean_p) > 5 and (clean_p in rec_p or rec_p in clean_p)):
                            _increment_scan_count_async(record["id"], record.get("scan_count", 1))
                            return record.get("analysis_json") or record
        except Exception as e:
            print(f"[db] Supabase search exception: {e}")

    # Fallback to local SQLite DB
    try:
        conn = sqlite3.connect(SQLITE_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Match 1: Exact or prefix canonical key (e.g. "streaxprofessional:vitariche_gloss_hair_ser%")
        cursor.execute("""
            SELECT * FROM products
            WHERE normalized_key = ?
               OR normalized_key LIKE ?
               OR ? LIKE (normalized_key || '%')
            LIMIT 1
        """, (canonical_key, f"{canonical_key}%", canonical_key))
        row = cursor.fetchone()
        if row:
            rec = dict(row)
            _increment_scan_count_sqlite(conn, rec["id"], rec.get("scan_count", 1))
            conn.close()
            return json.loads(rec["analysis_json"])

        # Match 2: Normalized full name prefix
        cursor.execute("""
            SELECT * FROM products
            WHERE normalized_name = ?
               OR normalized_name LIKE ?
               OR ? LIKE (normalized_name || '%')
            LIMIT 1
        """, (normalized_name, f"{normalized_name}%", normalized_name))
        row = cursor.fetchone()
        if row:
            rec = dict(row)
            _increment_scan_count_sqlite(conn, rec["id"], rec.get("scan_count", 1))
            conn.close()
            return json.loads(rec["analysis_json"])

        # Match 3: Conservative Brand Match with product prefix
        clean_b = (brand or "").strip().lower()
        if clean_b:
            cursor.execute("SELECT * FROM products WHERE LOWER(brand) = ? LIMIT 10", (clean_b,))
            rows = cursor.fetchall()
            clean_p = re.sub(r'[\.\s\…]+$', '', product_name.strip().lower())
            for r in rows:
                rec = dict(r)
                rec_p = str(rec.get("product_name", "")).strip().lower()
                if rec_p == clean_p or (len(clean_p) > 5 and (clean_p in rec_p or rec_p in clean_p)):
                    _increment_scan_count_sqlite(conn, rec["id"], rec.get("scan_count", 1))
                    conn.close()
                    return json.loads(rec["analysis_json"])

        conn.close()
    except Exception as e:
        print(f"[db] SQLite search exception: {e}")

    return None


def save_product_to_db(analysis_data: Dict[str, Any]) -> bool:
    """
    Validates analysis result and saves/upserts to Supabase PostgreSQL or SQLite.
    Prevents saving invalid, empty, or 'Unknown' product entries.
    """
    if not isinstance(analysis_data, dict):
        return False

    brand = str(analysis_data.get("brand", "")).strip()
    product_name = str(analysis_data.get("product_name", "")).strip()

    if not brand or not product_name:
        return False
    if brand.lower() == "unknown" or product_name.lower() == "unknown":
        return False
    if len(product_name) < 2:
        return False

    canonical_key = generate_normalized_key(brand, product_name)
    normalized_name = generate_normalized_name(brand, product_name)

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    client = get_db_client()

    if client:
        record = {
            "normalized_key": canonical_key,
            "brand": brand,
            "product_name": product_name,
            "normalized_name": normalized_name,
            "category": analysis_data.get("category", ""),
            "overall_rating": analysis_data.get("overall_rating", 0),
            "buy_recommendation": analysis_data.get("buy_recommendation", ""),
            "quick_summary": analysis_data.get("quick_summary", ""),
            "best_for": analysis_data.get("best_for", []),
            "not_recommended_for": analysis_data.get("not_recommended_for", []),
            "pros": analysis_data.get("pros", []),
            "cons": analysis_data.get("cons", []),
            "good_points": analysis_data.get("good_points", []),
            "things_to_know": analysis_data.get("things_to_know", []),
            "skin_types": analysis_data.get("skin_types", {}),
            "contains": analysis_data.get("contains", {}),
            "ingredients": analysis_data.get("ingredients", []),
            "ingredients_to_watch": analysis_data.get("ingredients_to_watch", []),
            "hero_ingredients": analysis_data.get("hero_ingredients", []),
            "possible_allergens": analysis_data.get("possible_allergens", []),
            "pregnancy": analysis_data.get("pregnancy", ""),
            "safe_for_children": analysis_data.get("safe_for_children", ""),
            "daily_use": analysis_data.get("daily_use", ""),
            "final_verdict": analysis_data.get("final_verdict", ""),
            "confidence": analysis_data.get("confidence", 0),
            "analysis_json": analysis_data,
            "updated_at": now_iso
        }
        try:
            client.table("products").upsert(record, on_conflict="normalized_key").execute()
            print(f"[db] Successfully saved product to Supabase: {canonical_key}")
            return True
        except Exception as e:
            print(f"[db] Supabase save exception: {e}")

    # Fallback / Local SQLite save
    try:
        conn = sqlite3.connect(SQLITE_DB_PATH)
        cursor = conn.cursor()
        rec_id = canonical_key

        cursor.execute("""
            INSERT INTO products (
                id, normalized_key, brand, product_name, normalized_name,
                category, overall_rating, buy_recommendation, quick_summary,
                best_for, not_recommended_for, pros, cons, good_points, things_to_know,
                skin_types, contains, ingredients, ingredients_to_watch, hero_ingredients,
                possible_allergens, pregnancy, safe_for_children, daily_use, final_verdict,
                confidence, analysis_json, scan_count, created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?
            ) ON CONFLICT(normalized_key) DO UPDATE SET
                brand=excluded.brand,
                product_name=excluded.product_name,
                normalized_name=excluded.normalized_name,
                category=excluded.category,
                overall_rating=excluded.overall_rating,
                buy_recommendation=excluded.buy_recommendation,
                quick_summary=excluded.quick_summary,
                analysis_json=excluded.analysis_json,
                updated_at=excluded.updated_at
        """, (
            rec_id, canonical_key, brand, product_name, normalized_name,
            str(analysis_data.get("category", "")),
            float(analysis_data.get("overall_rating", 0)),
            str(analysis_data.get("buy_recommendation", "")),
            str(analysis_data.get("quick_summary", "")),
            json.dumps(analysis_data.get("best_for", [])),
            json.dumps(analysis_data.get("not_recommended_for", [])),
            json.dumps(analysis_data.get("pros", [])),
            json.dumps(analysis_data.get("cons", [])),
            json.dumps(analysis_data.get("good_points", [])),
            json.dumps(analysis_data.get("things_to_know", [])),
            json.dumps(analysis_data.get("skin_types", {})),
            json.dumps(analysis_data.get("contains", {})),
            json.dumps(analysis_data.get("ingredients", [])),
            json.dumps(analysis_data.get("ingredients_to_watch", [])),
            json.dumps(analysis_data.get("hero_ingredients", [])),
            json.dumps(analysis_data.get("possible_allergens", [])),
            str(analysis_data.get("pregnancy", "")),
            str(analysis_data.get("safe_for_children", "")),
            str(analysis_data.get("daily_use", "")),
            str(analysis_data.get("final_verdict", "")),
            int(analysis_data.get("confidence", 0)),
            json.dumps(analysis_data),
            now_iso, now_iso
        ))
        conn.commit()
        conn.close()
        print(f"[db] Successfully saved product to database: {canonical_key}")
        return True
    except Exception as e:
        print(f"[db] SQLite save exception: {e}")
        return False


def _increment_scan_count_async(record_id: str, current_count: int = 1):
    """Increments the scan counter in Supabase."""
    try:
        client = get_db_client()
        if client and record_id:
            client.table("products").update({
                "scan_count": (current_count or 1) + 1,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat()
            }).eq("id", record_id).execute()
    except Exception:
        pass


def _increment_scan_count_sqlite(conn: sqlite3.Connection, record_id: str, current_count: int = 1):
    """Increments the scan counter in SQLite."""
    try:
        cursor = conn.cursor()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        cursor.execute("UPDATE products SET scan_count = ?, updated_at = ? WHERE id = ?", ((current_count or 1) + 1, now_iso, record_id))
        conn.commit()
    except Exception:
        pass
