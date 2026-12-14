import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import get_conn, init_db
from app.generator import build_trip_items, default_bags_for_trip
from app.weather import fetch_trip_weather

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="FamilyPack", version="1.0.0")


@app.on_event("startup")
def startup_event():
    init_db()


# ---------- Pydantic Models ----------


class PersonCreate(BaseModel):
    name: str
    role: str = "Family"
    age_group: str = "adult"  # adult, child, toddler, baby
    color: str = "#2563eb"


class CatalogItemCreate(BaseModel):
    name: str
    category: str = "General"
    owner_scope: str = "person"  # person, shared, house
    person_id: Optional[int] = None
    age_group: str = "all"
    qty_rule: str = "fixed"
    qty_value: int = 1
    laundry_capped: bool = False
    weather_trigger: str = ""
    optional_tag: str = ""
    transport_mode: str = ""
    lodging_type: str = ""
    stage: str = "early"
    must_be_carry_on: bool = False
    notes: str = ""


class TripCreate(BaseModel):
    name: str
    destination: str
    start_date: str
    end_date: str
    transport_mode: str = "car"  # car, fly_carry_on, fly_checked
    lodging_type: str = "hotel"  # hotel, rental, camping, family
    laundry_available: bool = False
    optional_tags: List[str] = Field(default_factory=list)
    traveler_ids: List[int] = Field(default_factory=list)


class BagCreate(BaseModel):
    name: str
    bag_type: str = "checked"  # checked, carry_on, personal, car
    color: str = "#475569"
    owner_name: str = "Shared"


class TripItemCreate(BaseModel):
    name: str
    category: str = "Custom"
    person_id: Optional[int] = None
    person_name: str = "Shared"
    quantity: int = 1
    stage: str = "early"
    must_be_carry_on: bool = False
    notes: str = ""
    save_to_catalog: bool = False


class TripItemUpdate(BaseModel):
    is_packed: Optional[bool] = None
    bag_id: Optional[int] = None
    clear_bag: bool = False
    quantity: Optional[int] = None
    notes: Optional[str] = None
    unused_after_trip: Optional[bool] = None


class PostTripReview(BaseModel):
    unused_item_ids: List[int] = Field(default_factory=list)
    forgotten_items: List[Dict[str, Any]] = Field(default_factory=list)
    mark_completed: bool = True


# ---------- API Routes ----------


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/people")
def list_people():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM people WHERE active = 1 ORDER BY id").fetchall()
        return [dict(r) for r in rows]


@app.post("/api/people")
def create_person(payload: PersonCreate):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO people (name, role, age_group, color) VALUES (?, ?, ?, ?)",
            (payload.name.strip(), payload.role.strip(), payload.age_group, payload.color),
        )
        row = conn.execute("SELECT * FROM people WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


@app.put("/api/people/{person_id}")
def update_person(person_id: int, payload: PersonCreate):
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE people SET name = ?, role = ?, age_group = ?, color = ? WHERE id = ?",
            (payload.name.strip(), payload.role.strip(), payload.age_group, payload.color, person_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Person not found")
        row = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
        return dict(row)


@app.delete("/api/people/{person_id}")
def delete_person(person_id: int):
    with get_conn() as conn:
        conn.execute("UPDATE people SET active = 0 WHERE id = ?", (person_id,))
        return {"deleted": True}


@app.get("/api/catalog")
def list_catalog():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM catalog_items ORDER BY category, name").fetchall()
        return [dict(r) for r in rows]


@app.post("/api/catalog")
def create_catalog_item(payload: CatalogItemCreate):
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO catalog_items (
                name, category, owner_scope, person_id, age_group, qty_rule,
                qty_value, laundry_capped, weather_trigger, optional_tag,
                transport_mode, lodging_type, stage, must_be_carry_on, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name.strip(),
                payload.category,
                payload.owner_scope,
                payload.person_id,
                payload.age_group,
                payload.qty_rule,
                payload.qty_value,
                int(payload.laundry_capped),
                payload.weather_trigger,
                payload.optional_tag,
                payload.transport_mode,
                payload.lodging_type,
                payload.stage,
                int(payload.must_be_carry_on),
                payload.notes,
            ),
        )
        row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


@app.delete("/api/catalog/{item_id}")
def delete_catalog_item(item_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM catalog_items WHERE id = ?", (item_id,))
        return {"deleted": True}


@app.get("/api/trips")
def list_trips():
    with get_conn() as conn:
        trips = conn.execute("SELECT * FROM trips ORDER BY start_date DESC, id DESC").fetchall()
        out = []
        for t in trips:
            td = dict(t)
            stats = conn.execute(
                "SELECT COUNT(*) AS total, SUM(is_packed) AS packed FROM trip_items WHERE trip_id = ?",
                (td["id"],),
            ).fetchone()
            td["total_items"] = stats["total"] or 0
            td["packed_items"] = stats["packed"] or 0
            td["optional_tags"] = json.loads(td["optional_tags_json"] or "[]")
            td["traveler_ids"] = json.loads(td["traveler_ids_json"] or "[]")
            td["weather"] = json.loads(td["weather_json"] or "{}")
            out.append(td)
        return out


@app.post("/api/trips")
async def create_trip(payload: TripCreate):
    try:
        s_d = date.fromisoformat(payload.start_date)
        e_d = date.fromisoformat(payload.end_date)
        days = max(1, (e_d - s_d).days + 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid start_date or end_date (use YYYY-MM-DD)")

    weather = await fetch_trip_weather(payload.destination, payload.start_date, payload.end_date)

    with get_conn() as conn:
        if payload.traveler_ids:
            placeholders = ",".join("?" for _ in payload.traveler_ids)
            travelers = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM people WHERE id IN ({placeholders}) ORDER BY id",
                    payload.traveler_ids,
                ).fetchall()
            ]
        else:
            travelers = [dict(r) for r in conn.execute("SELECT * FROM people WHERE active = 1 ORDER BY id").fetchall()]

        traveler_ids = [t["id"] for t in travelers]
        cur = conn.execute(
            """
            INSERT INTO trips (
                name, destination, start_date, end_date, days, transport_mode,
                lodging_type, laundry_available, optional_tags_json,
                traveler_ids_json, weather_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name.strip() or payload.destination.strip(),
                payload.destination.strip(),
                payload.start_date,
                payload.end_date,
                days,
                payload.transport_mode,
                payload.lodging_type,
                int(payload.laundry_available),
                json.dumps(payload.optional_tags),
                json.dumps(traveler_ids),
                json.dumps(weather),
            ),
        )
        trip_id = cur.lastrowid

        # Create default bags
        default_bags = default_bags_for_trip(payload.transport_mode, travelers)
        first_carry_on_id = None
        for b in default_bags:
            bcur = conn.execute(
                "INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name) VALUES (?, ?, ?, ?, ?)",
                (trip_id, b["name"], b["bag_type"], b["color"], b["owner_name"]),
            )
            if first_carry_on_id is None and b["bag_type"] in ("carry_on", "personal"):
                first_carry_on_id = bcur.lastrowid

        # Generate items
        catalog = [dict(r) for r in conn.execute("SELECT * FROM catalog_items").fetchall()]
        items = build_trip_items(
            catalog=catalog,
            travelers=travelers,
            days=days,
            transport_mode=payload.transport_mode,
            lodging_type=payload.lodging_type,
            laundry_available=payload.laundry_available,
            optional_tags=payload.optional_tags,
            weather_triggers=weather.get("triggers", []),
            default_carry_on_bag_id=first_carry_on_id,
        )

        for it in items:
            conn.execute(
                """
                INSERT INTO trip_items (
                    trip_id, catalog_item_id, name, category, person_id, person_name,
                    quantity, stage, is_packed, bag_id, is_contingency, must_be_carry_on, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    it["catalog_item_id"],
                    it["name"],
                    it["category"],
                    it["person_id"],
                    it["person_name"],
                    it["quantity"],
                    it["stage"],
                    it["bag_id"],
                    it["is_contingency"],
                    it["must_be_carry_on"],
                    it["notes"],
                ),
            )

    return get_trip_detail(trip_id)


@app.get("/api/trips/{trip_id}")
def get_trip_detail(trip_id: int):
    with get_conn() as conn:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        td = dict(trip)
        td["optional_tags"] = json.loads(td["optional_tags_json"] or "[]")
        td["traveler_ids"] = json.loads(td["traveler_ids_json"] or "[]")
        td["weather"] = json.loads(td["weather_json"] or "{}")

        bags = [dict(r) for r in conn.execute("SELECT * FROM trip_bags WHERE trip_id = ? ORDER BY id", (trip_id,)).fetchall()]
        items = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ti.*, tb.name AS bag_name, tb.bag_type AS bag_type, tb.color AS bag_color
                FROM trip_items ti
                LEFT JOIN trip_bags tb ON ti.bag_id = tb.id
                WHERE ti.trip_id = ?
                ORDER BY ti.is_contingency DESC, ti.stage, ti.category, ti.person_name, ti.name
                """,
                (trip_id,),
            ).fetchall()
        ]
        td["bags"] = bags
        td["items"] = items
        return td


@app.delete("/api/trips/{trip_id}")
def delete_trip(trip_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
        return {"deleted": True}


@app.post("/api/trips/{trip_id}/refresh-weather")
async def refresh_trip_weather(trip_id: int):
    with get_conn() as conn:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        td = dict(trip)

    weather = await fetch_trip_weather(td["destination"], td["start_date"], td["end_date"])

    with get_conn() as conn:
        conn.execute("UPDATE trips SET weather_json = ? WHERE id = ?", (json.dumps(weather), trip_id))
        # Check if new weather triggers warrant adding items not yet on this trip
        traveler_ids = json.loads(td["traveler_ids_json"] or "[]")
        if traveler_ids:
            placeholders = ",".join("?" for _ in traveler_ids)
            travelers = [
                dict(r)
                for r in conn.execute(f"SELECT * FROM people WHERE id IN ({placeholders})", traveler_ids).fetchall()
            ]
        else:
            travelers = []

        existing_keys = {
            (r["catalog_item_id"], r["person_id"])
            for r in conn.execute(
                "SELECT catalog_item_id, person_id FROM trip_items WHERE trip_id = ? AND catalog_item_id IS NOT NULL",
                (trip_id,),
            ).fetchall()
        }
        catalog = [dict(r) for r in conn.execute("SELECT * FROM catalog_items WHERE weather_trigger != ''").fetchall()]
        candidates = build_trip_items(
            catalog=catalog,
            travelers=travelers,
            days=td["days"],
            transport_mode=td["transport_mode"],
            lodging_type=td["lodging_type"],
            laundry_available=bool(td["laundry_available"]),
            optional_tags=json.loads(td["optional_tags_json"] or "[]"),
            weather_triggers=weather.get("triggers", []),
        )
        added = 0
        for it in candidates:
            key = (it["catalog_item_id"], it["person_id"])
            if key not in existing_keys:
                conn.execute(
                    """
                    INSERT INTO trip_items (
                        trip_id, catalog_item_id, name, category, person_id, person_name,
                        quantity, stage, is_packed, bag_id, is_contingency, must_be_carry_on, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, 0, ?, ?)
                    """,
                    (
                        trip_id,
                        it["catalog_item_id"],
                        it["name"],
                        it["category"],
                        it["person_id"],
                        it["person_name"],
                        it["quantity"],
                        it["stage"],
                        it["must_be_carry_on"],
                        it["notes"],
                    ),
                )
                added += 1

    detail = get_trip_detail(trip_id)
    detail["newly_added_weather_items"] = added
    return detail


@app.post("/api/trips/{trip_id}/bags")
def add_bag(trip_id: int, payload: BagCreate):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name) VALUES (?, ?, ?, ?, ?)",
            (trip_id, payload.name.strip(), payload.bag_type, payload.color, payload.owner_name),
        )
        row = conn.execute("SELECT * FROM trip_bags WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


@app.delete("/api/trips/{trip_id}/bags/{bag_id}")
def delete_bag(trip_id: int, bag_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM trip_bags WHERE id = ? AND trip_id = ?", (bag_id, trip_id))
        return {"deleted": True}


@app.post("/api/trips/{trip_id}/items")
def add_trip_item(trip_id: int, payload: TripItemCreate):
    with get_conn() as conn:
        cat_id = None
        if payload.save_to_catalog:
            ccur = conn.execute(
                """
                INSERT INTO catalog_items (
                    name, category, owner_scope, person_id, age_group, qty_rule,
                    qty_value, stage, must_be_carry_on, notes
                ) VALUES (?, ?, ?, ?, 'all', 'fixed', ?, ?, ?, ?)
                """,
                (
                    payload.name.strip(),
                    payload.category,
                    "person" if payload.person_id else "shared",
                    payload.person_id,
                    payload.quantity,
                    payload.stage,
                    int(payload.must_be_carry_on),
                    payload.notes,
                ),
            )
            cat_id = ccur.lastrowid

        cur = conn.execute(
            """
            INSERT INTO trip_items (
                trip_id, catalog_item_id, name, category, person_id, person_name,
                quantity, stage, is_packed, must_be_carry_on, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                trip_id,
                cat_id,
                payload.name.strip(),
                payload.category,
                payload.person_id,
                payload.person_name,
                payload.quantity,
                payload.stage,
                int(payload.must_be_carry_on),
                payload.notes,
            ),
        )
        row = conn.execute("SELECT * FROM trip_items WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


@app.patch("/api/trips/{trip_id}/items/{item_id}")
def update_trip_item(trip_id: int, item_id: int, payload: TripItemUpdate):
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found")

        is_packed = int(payload.is_packed) if payload.is_packed is not None else existing["is_packed"]
        bag_id = None if payload.clear_bag else (payload.bag_id if payload.bag_id is not None else existing["bag_id"])
        quantity = payload.quantity if payload.quantity is not None else existing["quantity"]
        notes = payload.notes if payload.notes is not None else existing["notes"]
        unused = (
            int(payload.unused_after_trip)
            if payload.unused_after_trip is not None
            else existing["unused_after_trip"]
        )

        warning = None
        if bag_id is not None and existing["must_be_carry_on"]:
            bag = conn.execute("SELECT bag_type, name FROM trip_bags WHERE id = ?", (bag_id,)).fetchone()
            if bag and bag["bag_type"] == "checked":
                warning = f"Heads up: '{existing['name']}' is flagged for Carry-On, but you assigned it to checked bag '{bag['name']}'."

        conn.execute(
            """
            UPDATE trip_items
            SET is_packed = ?, bag_id = ?, quantity = ?, notes = ?, unused_after_trip = ?
            WHERE id = ? AND trip_id = ?
            """,
            (is_packed, bag_id, quantity, notes, unused, item_id, trip_id),
        )
        row = conn.execute(
            """
            SELECT ti.*, tb.name AS bag_name, tb.bag_type AS bag_type, tb.color AS bag_color
            FROM trip_items ti
            LEFT JOIN trip_bags tb ON ti.bag_id = tb.id
            WHERE ti.id = ?
            """,
            (item_id,),
        ).fetchone()
        res = dict(row)
        res["warning"] = warning
        return res


@app.delete("/api/trips/{trip_id}/items/{item_id}")
def delete_trip_item(trip_id: int, item_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id))
        return {"deleted": True}


@app.post("/api/trips/{trip_id}/review")
def review_trip(trip_id: int, payload: PostTripReview):
    with get_conn() as conn:
        for item_id in payload.unused_item_ids:
            row = conn.execute(
                "SELECT catalog_item_id FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id)
            ).fetchone()
            conn.execute("UPDATE trip_items SET unused_after_trip = 1 WHERE id = ?", (item_id,))
            if row and row["catalog_item_id"]:
                conn.execute(
                    "UPDATE catalog_items SET unused_count = unused_count + 1 WHERE id = ?",
                    (row["catalog_item_id"],),
                )

        for fg in payload.forgotten_items:
            name = (fg.get("name") or "").strip()
            if name:
                conn.execute(
                    """
                    INSERT INTO catalog_items (name, category, owner_scope, age_group, qty_rule, qty_value, notes)
                    VALUES (?, ?, ?, 'all', 'fixed', 1, 'Added from post-trip feedback')
                    """,
                    (name, fg.get("category", "General"), fg.get("owner_scope", "shared")),
                )

        if payload.mark_completed:
            conn.execute("UPDATE trips SET status = 'completed' WHERE id = ?", (trip_id,))

    return {"reviewed": True}


@app.post("/api/trips/{trip_id}/duplicate")
def duplicate_trip(trip_id: int):
    with get_conn() as conn:
        src = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not src:
            raise HTTPException(status_code=404, detail="Trip not found")
        cur = conn.execute(
            """
            INSERT INTO trips (
                name, destination, start_date, end_date, days, transport_mode,
                lodging_type, laundry_available, optional_tags_json,
                traveler_ids_json, weather_json, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
            """,
            (
                f"{src['name']} (Copy)",
                src["destination"],
                src["start_date"],
                src["end_date"],
                src["days"],
                src["transport_mode"],
                src["lodging_type"],
                src["laundry_available"],
                src["optional_tags_json"],
                src["traveler_ids_json"],
                src["weather_json"],
            ),
        )
        new_id = cur.lastrowid

        bag_map: Dict[int, int] = {}
        for b in conn.execute("SELECT * FROM trip_bags WHERE trip_id = ?", (trip_id,)).fetchall():
            bcur = conn.execute(
                "INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name) VALUES (?, ?, ?, ?, ?)",
                (new_id, b["name"], b["bag_type"], b["color"], b["owner_name"]),
            )
            bag_map[b["id"]] = bcur.lastrowid

        for it in conn.execute("SELECT * FROM trip_items WHERE trip_id = ?", (trip_id,)).fetchall():
            conn.execute(
                """
                INSERT INTO trip_items (
                    trip_id, catalog_item_id, name, category, person_id, person_name,
                    quantity, stage, is_packed, bag_id, is_contingency, must_be_carry_on, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    it["catalog_item_id"],
                    it["name"],
                    it["category"],
                    it["person_id"],
                    it["person_name"],
                    it["quantity"],
                    it["stage"],
                    bag_map.get(it["bag_id"]) if it["is_contingency"] else None,
                    it["is_contingency"],
                    it["must_be_carry_on"],
                    it["notes"],
                ),
            )
    return get_trip_detail(new_id)


# ---------- Static & PWA Routes ----------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/manifest.json")
def manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")
