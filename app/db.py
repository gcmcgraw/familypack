import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", "/data/familypack.db")


def get_db_path() -> str:
    return os.environ.get("DB_PATH", DB_PATH)


@contextmanager
def get_conn():
    path = get_db_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _parse_seed_people(raw: str):
    """
    Parses optional SEED_PEOPLE env var:
    Format: "Name:Role:age_group:#hexcolor,Name2:Role2:age_group:#hexcolor"
    """
    entries = []
    for chunk in (raw or "").split(","):
        parts = [p.strip() for p in chunk.split(":")]
        if len(parts) >= 1 and parts[0]:
            name = parts[0]
            role = parts[1] if len(parts) > 1 and parts[1] else "Family"
            age_group = parts[2] if len(parts) > 2 and parts[2] in ("adult", "child", "toddler", "baby") else "adult"
            color = parts[3] if len(parts) > 3 and parts[3].startswith("#") else "#2563eb"
            entries.append((name, role, age_group, color))
    return entries


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str):
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS people (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'Family',
                age_group TEXT NOT NULL DEFAULT 'adult', -- adult, child, toddler, baby
                color TEXT NOT NULL DEFAULT '#2563eb',
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS catalog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General',
                owner_scope TEXT NOT NULL DEFAULT 'person', -- person, shared, house
                person_id INTEGER NULL REFERENCES people(id) ON DELETE SET NULL,
                age_group TEXT NOT NULL DEFAULT 'all', -- all, adult, child, toddler, kid
                qty_rule TEXT NOT NULL DEFAULT 'fixed', -- fixed, per_day, days_plus_1, half_days, toddler_2x, diapers
                qty_value INTEGER NOT NULL DEFAULT 1,
                laundry_capped INTEGER NOT NULL DEFAULT 0,
                weather_trigger TEXT NOT NULL DEFAULT '', -- '', hot, cool, freezing, rain, temp_swing
                optional_tag TEXT NOT NULL DEFAULT '', -- '', swim, hiking, fancy, snow, work, baby_gear
                transport_mode TEXT NOT NULL DEFAULT '', -- '', fly_any, fly_carry_on, fly_checked, car
                lodging_type TEXT NOT NULL DEFAULT '', -- '', hotel, rental, camping, family
                stage TEXT NOT NULL DEFAULT 'early', -- early, last_minute, house_prep
                must_be_carry_on INTEGER NOT NULL DEFAULT 0,
                unused_count INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                destination TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                days INTEGER NOT NULL,
                transport_mode TEXT NOT NULL DEFAULT 'car',
                lodging_type TEXT NOT NULL DEFAULT 'hotel',
                laundry_available INTEGER NOT NULL DEFAULT 0,
                optional_tags_json TEXT NOT NULL DEFAULT '[]',
                traveler_ids_json TEXT NOT NULL DEFAULT '[]',
                weather_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'active', -- active, completed
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS trip_bags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                bag_type TEXT NOT NULL DEFAULT 'checked', -- checked, carry_on, personal, car
                color TEXT NOT NULL DEFAULT '#475569',
                owner_name TEXT NOT NULL DEFAULT '',
                icon TEXT NOT NULL DEFAULT '🧳',
                tag_code TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS trip_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                catalog_item_id INTEGER NULL REFERENCES catalog_items(id) ON DELETE SET NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General',
                person_id INTEGER NULL REFERENCES people(id) ON DELETE SET NULL,
                person_name TEXT NOT NULL DEFAULT 'Shared',
                quantity INTEGER NOT NULL DEFAULT 1,
                stage TEXT NOT NULL DEFAULT 'early', -- early, last_minute, house_prep
                is_packed INTEGER NOT NULL DEFAULT 0,
                bag_id INTEGER NULL REFERENCES trip_bags(id) ON DELETE SET NULL,
                is_contingency INTEGER NOT NULL DEFAULT 0,
                must_be_carry_on INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                unused_after_trip INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS trip_item_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_item_id INTEGER NOT NULL REFERENCES trip_items(id) ON DELETE CASCADE,
                bag_id INTEGER NOT NULL REFERENCES trip_bags(id) ON DELETE CASCADE,
                quantity INTEGER NOT NULL DEFAULT 1,
                UNIQUE(trip_item_id, bag_id)
            );
            """
        )

        # Idempotent schema migrations for upgrading existing v1 databases in place
        _ensure_column(conn, "trips", "version", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "trip_bags", "icon", "TEXT NOT NULL DEFAULT '🧳'")
        _ensure_column(conn, "trip_bags", "tag_code", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "trip_bags", "notes", "TEXT NOT NULL DEFAULT ''")

        # Migrate any legacy single-bag assignments into trip_item_allocations
        legacy_rows = conn.execute(
            """
            SELECT ti.id, ti.bag_id, ti.quantity
            FROM trip_items ti
            LEFT JOIN trip_item_allocations a ON a.trip_item_id = ti.id
            WHERE ti.bag_id IS NOT NULL AND a.id IS NULL
            """
        ).fetchall()
        for r in legacy_rows:
            conn.execute(
                "INSERT OR IGNORE INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                (r["id"], r["bag_id"], max(1, r["quantity"])),
            )

        # Optional env-based traveler seeding (never hardcodes personal names in git)
        count = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        if count == 0:
            seed_people = _parse_seed_people(os.environ.get("SEED_PEOPLE", ""))
            if seed_people:
                conn.executemany(
                    "INSERT INTO people (name, role, age_group, color) VALUES (?, ?, ?, ?)",
                    seed_people,
                )

        # Seed master catalog if empty
        cat_count = conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
        if cat_count == 0:
            seed_catalog = [
                # Clothing - Core
                ("Underwear", "Clothing", "person", None, "adult", "days_plus_1", 1, 1, "", "", "", "", "early", 0, ""),
                ("Underwear", "Clothing", "person", None, "child", "days_plus_1", 2, 1, "", "", "", "", "early", 0, "Extra pair for kids"),
                ("Socks", "Clothing", "person", None, "all", "days_plus_1", 1, 1, "", "", "", "", "early", 0, ""),
                ("Shirts / Tops", "Clothing", "person", None, "adult", "per_day", 1, 1, "", "", "", "", "early", 0, ""),
                ("Shirts / Tops", "Clothing", "person", None, "child", "days_plus_1", 1, 1, "", "", "", "", "early", 0, ""),
                ("Toddler Outfits (Top + Bottom)", "Clothing", "person", None, "toddler", "toddler_2x", 1, 1, "", "", "", "", "early", 0, "2 outfits/day for spills"),
                ("Pants / Bottoms", "Clothing", "person", None, "adult", "half_days", 1, 1, "", "", "", "", "early", 0, ""),
                ("Pants / Bottoms", "Clothing", "person", None, "child", "per_day", 1, 1, "", "", "", "", "early", 0, ""),
                ("Pajamas", "Clothing", "person", None, "all", "half_days", 1, 1, "", "", "", "", "early", 0, ""),
                ("Comfortable Walking Shoes", "Clothing", "person", None, "all", "fixed", 1, 0, "", "", "", "", "early", 0, ""),
                # Weather-Triggered Clothing
                ("Shorts / Lightweight Bottoms", "Clothing", "person", None, "all", "half_days", 1, 1, "hot", "", "", "", "early", 0, "Warm forecast"),
                ("Sun Hat / Baseball Cap", "Clothing", "person", None, "all", "fixed", 1, 0, "hot", "", "", "", "early", 0, "Warm forecast"),
                ("Sunglasses", "Accessories", "person", None, "adult", "fixed", 1, 0, "hot", "", "", "", "early", 0, ""),
                ("Light Jacket / Hoodie", "Outerwear", "person", None, "all", "fixed", 1, 0, "cool", "", "", "", "early", 0, "Cooler temps expected"),
                ("Extra Layering Sweater", "Outerwear", "person", None, "all", "fixed", 1, 0, "temp_swing", "", "", "", "early", 0, "Wide day/night temperature swing"),
                ("Heavy Winter Coat", "Outerwear", "person", None, "all", "fixed", 1, 0, "freezing", "", "", "", "early", 0, "Freezing forecast"),
                ("Warm Beanie & Gloves", "Outerwear", "person", None, "all", "fixed", 1, 0, "freezing", "", "", "", "early", 0, ""),
                ("Thermal Base Layers", "Clothing", "person", None, "all", "half_days", 1, 1, "freezing", "", "", "", "early", 0, ""),
                ("Rain Jacket / Poncho", "Outerwear", "person", None, "all", "fixed", 1, 0, "rain", "", "", "", "early", 0, "Rain in forecast"),
                ("Compact Umbrella", "Shared Gear", "shared", None, "all", "fixed", 2, 0, "rain", "", "", "", "early", 0, "Rain in forecast"),
                # Toiletries & Health
                ("Toothbrush & Toothpaste", "Toiletries", "person", None, "all", "fixed", 1, 0, "", "", "", "", "last_minute", 0, ""),
                ("Deodorant & Personal Toiletries", "Toiletries", "person", None, "adult", "fixed", 1, 0, "", "", "", "", "early", 0, ""),
                ("Hairbrush & Hair Ties", "Toiletries", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "early", 0, ""),
                ("Daily Medications", "Health", "person", None, "all", "fixed", 1, 0, "", "", "", "", "last_minute", 1, "Always keep in carry-on"),
                ("Family First-Aid Kit & Kid Fever Meds", "Health", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "early", 1, "Band-aids, fever reducer, thermometer"),
                ("Sunscreen", "Health", "shared", None, "all", "fixed", 1, 0, "hot", "", "", "", "early", 0, ""),
                # Toddler Essentials
                ("Diapers", "Toddler Gear", "person", None, "toddler", "diapers", 1, 0, "", "", "", "", "early", 0, "6/day + 6 buffer"),
                ("Baby Wipes (Packs)", "Toddler Gear", "person", None, "toddler", "half_days", 1, 0, "", "", "", "", "early", 1, "Keep 1 pack in diaper bag"),
                ("Diaper Rash Cream", "Toddler Gear", "person", None, "toddler", "fixed", 1, 0, "", "", "", "", "early", 1, ""),
                ("Sippy Cup / Toddler Water Bottle", "Toddler Gear", "person", None, "toddler", "fixed", 2, 0, "", "", "", "", "last_minute", 1, ""),
                ("Sleep Sack & Lovey", "Toddler Gear", "person", None, "toddler", "fixed", 1, 0, "", "", "", "", "last_minute", 1, "Never put lovey in checked bag"),
                ("Portable Sound Machine", "Toddler Gear", "person", None, "toddler", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                ("Bibs & Toddler Utensils", "Toddler Gear", "person", None, "toddler", "fixed", 3, 0, "", "", "", "", "early", 0, ""),
                ("Stroller / Carrier", "Toddler Gear", "shared", None, "toddler", "fixed", 1, 0, "", "", "", "", "last_minute", 1, "Gate-check if flying"),
                # Child Essentials
                ("Kid Tablet + Charger + Headphones", "Electronics", "person", None, "child", "fixed", 1, 0, "", "", "", "", "last_minute", 1, "Download offline games/shows"),
                ("Kid Water Bottle", "Accessories", "person", None, "child", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                ("Books / Coloring / Travel Activities", "Entertainment", "person", None, "child", "fixed", 1, 0, "", "", "", "", "early", 1, ""),
                # Adult Essentials
                ("Wallet, Driver's License / IDs", "Documents", "person", None, "adult", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                ("Phone + Charging Cable", "Electronics", "person", None, "adult", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                ("Glasses / Contacts & Solution", "Personal", "person", None, "adult", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                # Shared Family Gear
                ("Multi-Port USB Charger / Power Strip", "Electronics", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "early", 1, ""),
                ("Portable Power Bank", "Electronics", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "last_minute", 1, "Must be in carry-on when flying"),
                ("Travel Laundry Bag", "Shared Gear", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "early", 0, ""),
                ("Stain Remover Pen & Ziploc Bags", "Shared Gear", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "early", 0, ""),
                ("Travel Snacks (Family)", "Food", "shared", None, "all", "fixed", 1, 0, "", "", "", "", "last_minute", 1, ""),
                # Optional Tags: Swim
                ("Swimsuit", "Swim", "person", None, "all", "fixed", 2, 0, "", "swim", "", "", "early", 0, ""),
                ("Swim Diapers", "Swim", "person", None, "toddler", "per_day", 2, 0, "", "swim", "", "", "early", 0, ""),
                ("Goggles / Floaties", "Swim", "person", None, "kid", "fixed", 1, 0, "", "swim", "", "", "early", 0, ""),
                ("Flip-Flops / Water Shoes", "Swim", "person", None, "all", "fixed", 1, 0, "", "swim", "", "", "early", 0, ""),
                ("Wet Bag for Swimsuits", "Swim", "shared", None, "all", "fixed", 1, 0, "", "swim", "", "", "early", 0, ""),
                ("Pool / Beach Towels", "Swim", "shared", None, "all", "fixed", 4, 0, "", "swim", "", "", "early", 0, ""),
                # Optional Tags: Hiking, Fancy, Snow, Work, Baby Gear
                ("Hiking Boots / Trail Shoes", "Hiking", "person", None, "all", "fixed", 1, 0, "", "hiking", "", "", "early", 0, ""),
                ("Daypack & Bug Spray", "Hiking", "shared", None, "all", "fixed", 1, 0, "", "hiking", "", "", "early", 0, ""),
                ("Dressy Outfit & Shoes", "Fancy Dinner", "person", None, "all", "fixed", 1, 0, "", "fancy", "", "", "early", 0, ""),
                ("Snow Pants & Snow Boots", "Snow/Ski", "person", None, "all", "fixed", 1, 0, "", "snow", "", "", "early", 0, ""),
                ("Work Laptop + Charger", "Work", "person", None, "adult", "fixed", 1, 0, "", "work", "", "", "last_minute", 1, ""),
                ("Pack-n-Play & Fitted Sheet", "Toddler Gear", "shared", None, "toddler", "fixed", 1, 0, "", "baby_gear", "", "", "early", 0, ""),
                # Transport Modifiers
                ("TSA 3-1-1 Quart Liquid Bags", "Air Travel", "shared", None, "all", "fixed", 2, 0, "", "", "fly_any", "", "early", 1, "Liquids <= 3.4oz / 100ml"),
                ("Boarding Passes / Birth Certificates (Kids)", "Documents", "shared", None, "all", "fixed", 1, 0, "", "", "fly_any", "", "last_minute", 1, ""),
                ("Earplugs / Gum / Toddler Snacks for Takeoff", "Air Travel", "shared", None, "all", "fixed", 1, 0, "", "", "fly_any", "", "last_minute", 1, "Helps with ear pressure"),
                ("Car Seats / Booster Seats Check", "Road Trip", "shared", None, "kid", "fixed", 1, 0, "", "", "car", "", "last_minute", 0, ""),
                ("Car Phone Mount & 12V Car Charger", "Road Trip", "shared", None, "all", "fixed", 1, 0, "", "", "car", "", "last_minute", 0, ""),
                ("Road Trip Cooler, Paper Towels & Trash Bag", "Road Trip", "shared", None, "all", "fixed", 1, 0, "", "", "car", "", "last_minute", 0, ""),
                # Lodging Modifiers
                ("Coffee, Filters & Laundry Pods", "Lodging", "shared", None, "all", "fixed", 1, 0, "", "", "", "rental", "early", 0, "Vacation rental starter kit"),
                ("Tent, Sleeping Bags & Headlamps", "Camping", "shared", None, "all", "fixed", 1, 0, "", "", "", "camping", "early", 0, ""),
                # Pre-Departure House Checklist
                ("Take out trash & clear fridge perishables", "House Prep", "house", None, "all", "fixed", 1, 0, "", "", "", "", "house_prep", 0, ""),
                ("Adjust thermostat & check windows/locks", "House Prep", "house", None, "all", "fixed", 1, 0, "", "", "", "", "house_prep", 0, ""),
                ("Pause mail / notify neighbor / pet care", "House Prep", "house", None, "all", "fixed", 1, 0, "", "", "", "", "house_prep", 0, ""),
                ("Download offline movies & games for kids", "House Prep", "house", None, "all", "fixed", 1, 0, "", "", "", "", "house_prep", 0, ""),
            ]
            conn.executemany(
                """
                INSERT INTO catalog_items (
                    name, category, owner_scope, person_id, age_group, qty_rule,
                    qty_value, laundry_capped, weather_trigger, optional_tag,
                    transport_mode, lodging_type, stage, must_be_carry_on, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                seed_catalog,
            )
