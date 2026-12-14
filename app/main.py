import asyncio
import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import get_conn, init_db
from app.generator import build_trip_items, default_bags_for_trip
from app.weather import fetch_trip_weather

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="FamilyPack", version="2.0.0")


# ---------- Lightweight Live Sync (SSE Broker) ----------


class TripEventBroker:
    def __init__(self):
        self._subs: Dict[int, Set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, trip_id: int) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._subs[trip_id].add(q)
        return q

    def unsubscribe(self, trip_id: int, q: asyncio.Queue):
        if trip_id in self._subs:
            self._subs[trip_id].discard(q)
            if not self._subs[trip_id]:
                del self._subs[trip_id]

    def publish(self, trip_id: int, payload: Dict[str, Any]):
        for q in list(self._subs.get(trip_id, ())):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass


broker = TripEventBroker()


def bump_trip_version(conn, trip_id: int, reason: str = "trip_updated") -> int:
    conn.execute("UPDATE trips SET version = version + 1 WHERE id = ?", (trip_id,))
    row = conn.execute("SELECT version FROM trips WHERE id = ?", (trip_id,)).fetchone()
    ver = row["version"] if row else 1
    broker.publish(trip_id, {"event": reason, "version": ver, "trip_id": trip_id})
    return ver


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
    icon: str = "🧳"
    tag_code: str = ""
    notes: str = ""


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


class AllocationEntry(BaseModel):
    bag_id: int
    quantity: int


class AllocationsUpdate(BaseModel):
    allocations: List[AllocationEntry] = Field(default_factory=list)


class PostTripReview(BaseModel):
    unused_item_ids: List[int] = Field(default_factory=list)
    forgotten_items: List[Dict[str, Any]] = Field(default_factory=list)
    mark_completed: bool = True


# ---------- Helpers ----------


def _hydrate_trip_item(conn, item_id: int) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM trip_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Item not found")
    item = dict(row)
    allocs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT a.bag_id, a.quantity,
                   b.name AS bag_name, b.bag_type, b.color AS bag_color,
                   b.icon AS bag_icon, b.tag_code AS bag_tag_code
            FROM trip_item_allocations a
            JOIN trip_bags b ON b.id = a.bag_id
            WHERE a.trip_item_id = ? AND a.quantity > 0
            ORDER BY b.id
            """,
            (item_id,),
        ).fetchall()
    ]
    allocated_qty = sum(a["quantity"] for a in allocs)
    item["allocations"] = allocs
    item["allocated_qty"] = allocated_qty
    item["carry_on_violation"] = bool(
        item["must_be_carry_on"] and any(a["bag_type"] == "checked" for a in allocs)
    )
    # Keep convenience legacy fields populated for single-bag readers
    if len(allocs) == 1:
        item["bag_id"] = allocs[0]["bag_id"]
        item["bag_name"] = allocs[0]["bag_name"]
        item["bag_type"] = allocs[0]["bag_type"]
        item["bag_color"] = allocs[0]["bag_color"]
    else:
        item["bag_id"] = allocs[0]["bag_id"] if allocs else None
        item["bag_name"] = allocs[0]["bag_name"] if allocs else None
        item["bag_type"] = allocs[0]["bag_type"] if allocs else None
        item["bag_color"] = allocs[0]["bag_color"] if allocs else None
    return item


# ---------- API Routes ----------


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "2.0.0"}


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
                traveler_ids_json, weather_json, version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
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
                """
                INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name, icon, tag_code, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (trip_id, b["name"], b["bag_type"], b["color"], b["owner_name"], b["icon"], b["tag_code"], b["notes"]),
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
            icur = conn.execute(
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
            if it["bag_id"] is not None:
                conn.execute(
                    "INSERT INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                    (icur.lastrowid, it["bag_id"], max(1, it["quantity"])),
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
        raw_items = conn.execute(
            """
            SELECT * FROM trip_items
            WHERE trip_id = ?
            ORDER BY is_contingency DESC, stage, category, person_name, name
            """,
            (trip_id,),
        ).fetchall()

        alloc_rows = conn.execute(
            """
            SELECT a.trip_item_id, a.bag_id, a.quantity,
                   b.name AS bag_name, b.bag_type, b.color AS bag_color,
                   b.icon AS bag_icon, b.tag_code AS bag_tag_code
            FROM trip_item_allocations a
            JOIN trip_bags b ON b.id = a.bag_id
            JOIN trip_items ti ON ti.id = a.trip_item_id
            WHERE ti.trip_id = ? AND a.quantity > 0
            ORDER BY b.id
            """,
            (trip_id,),
        ).fetchall()

        allocs_by_item: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for ar in alloc_rows:
            d = dict(ar)
            tid = d.pop("trip_item_id")
            allocs_by_item[tid].append(d)

        items = []
        for r in raw_items:
            it = dict(r)
            allocs = allocs_by_item.get(it["id"], [])
            it["allocations"] = allocs
            it["allocated_qty"] = sum(a["quantity"] for a in allocs)
            it["carry_on_violation"] = bool(
                it["must_be_carry_on"] and any(a["bag_type"] == "checked" for a in allocs)
            )
            if allocs:
                it["bag_id"] = allocs[0]["bag_id"]
                it["bag_name"] = allocs[0]["bag_name"]
                it["bag_type"] = allocs[0]["bag_type"]
                it["bag_color"] = allocs[0]["bag_color"]
            else:
                it["bag_id"] = None
                it["bag_name"] = None
                it["bag_type"] = None
                it["bag_color"] = None
            items.append(it)

        td["bags"] = bags
        td["items"] = items
        return td


@app.get("/api/trips/{trip_id}/events")
async def trip_events(trip_id: int, request: Request):
    """Lightweight Server-Sent Events stream for multi-user live sync."""
    with get_conn() as conn:
        row = conn.execute("SELECT version FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Trip not found")
        initial_version = row["version"]

    queue = broker.subscribe(trip_id)

    async def event_stream():
        try:
            yield f"data: {json.dumps({'event': 'connected', 'version': initial_version, 'trip_id': trip_id})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.unsubscribe(trip_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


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
        bump_trip_version(conn, trip_id, "weather_refreshed")

    detail = get_trip_detail(trip_id)
    detail["newly_added_weather_items"] = added
    return detail


@app.post("/api/trips/{trip_id}/bags")
def add_bag(trip_id: int, payload: BagCreate):
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name, icon, tag_code, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trip_id,
                payload.name.strip(),
                payload.bag_type,
                payload.color,
                payload.owner_name.strip() or "Shared",
                payload.icon.strip() or "🧳",
                payload.tag_code.strip().upper()[:16],
                payload.notes.strip(),
            ),
        )
        bump_trip_version(conn, trip_id, "bag_added")
        row = conn.execute("SELECT * FROM trip_bags WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


@app.put("/api/trips/{trip_id}/bags/{bag_id}")
def update_bag(trip_id: int, bag_id: int, payload: BagCreate):
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE trip_bags
            SET name = ?, bag_type = ?, color = ?, owner_name = ?, icon = ?, tag_code = ?, notes = ?
            WHERE id = ? AND trip_id = ?
            """,
            (
                payload.name.strip(),
                payload.bag_type,
                payload.color,
                payload.owner_name.strip() or "Shared",
                payload.icon.strip() or "🧳",
                payload.tag_code.strip().upper()[:16],
                payload.notes.strip(),
                bag_id,
                trip_id,
            ),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Bag not found")
        bump_trip_version(conn, trip_id, "bag_updated")
        row = conn.execute("SELECT * FROM trip_bags WHERE id = ?", (bag_id,)).fetchone()
        return dict(row)


@app.delete("/api/trips/{trip_id}/bags/{bag_id}")
def delete_bag(trip_id: int, bag_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM trip_bags WHERE id = ? AND trip_id = ?", (bag_id, trip_id))
        bump_trip_version(conn, trip_id, "bag_deleted")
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
                max(1, payload.quantity),
                payload.stage,
                int(payload.must_be_carry_on),
                payload.notes,
            ),
        )
        bump_trip_version(conn, trip_id, "item_added")
        return _hydrate_trip_item(conn, cur.lastrowid)


@app.put("/api/trips/{trip_id}/items/{item_id}/allocations")
def update_item_allocations(trip_id: int, item_id: int, payload: AllocationsUpdate):
    """Assigns or splits an item's quantity across one or more bags."""
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found")

        valid_bag_ids = {
            r["id"] for r in conn.execute("SELECT id FROM trip_bags WHERE trip_id = ?", (trip_id,)).fetchall()
        }

        conn.execute("DELETE FROM trip_item_allocations WHERE trip_item_id = ?", (item_id,))
        total_alloc = 0
        first_bag_id = None
        for entry in payload.allocations:
            if entry.quantity > 0 and entry.bag_id in valid_bag_ids:
                conn.execute(
                    "INSERT INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                    (item_id, entry.bag_id, entry.quantity),
                )
                total_alloc += entry.quantity
                if first_bag_id is None:
                    first_bag_id = entry.bag_id

        is_packed = 1 if total_alloc >= existing["quantity"] else 0
        conn.execute(
            "UPDATE trip_items SET is_packed = ?, bag_id = ? WHERE id = ?",
            (is_packed, first_bag_id, item_id),
        )
        bump_trip_version(conn, trip_id, "allocations_updated")

        hydrated = _hydrate_trip_item(conn, item_id)
        warning = None
        if hydrated["carry_on_violation"]:
            checked_names = ", ".join(a["bag_name"] for a in hydrated["allocations"] if a["bag_type"] == "checked")
            warning = f"Heads up: '{existing['name']}' is flagged Carry-On Only, but has items in checked bag(s): {checked_names}."
        hydrated["warning"] = warning
        return hydrated


@app.patch("/api/trips/{trip_id}/items/{item_id}")
def update_trip_item(trip_id: int, item_id: int, payload: TripItemUpdate):
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found")

        quantity = max(1, payload.quantity) if payload.quantity is not None else existing["quantity"]
        notes = payload.notes if payload.notes is not None else existing["notes"]
        unused = (
            int(payload.unused_after_trip)
            if payload.unused_after_trip is not None
            else existing["unused_after_trip"]
        )
        is_packed = int(payload.is_packed) if payload.is_packed is not None else existing["is_packed"]

        if payload.clear_bag:
            conn.execute("DELETE FROM trip_item_allocations WHERE trip_item_id = ?", (item_id,))
            conn.execute("UPDATE trip_items SET bag_id = NULL WHERE id = ?", (item_id,))
        elif payload.bag_id is not None:
            # Allocate remaining unallocated quantity into the chosen active bag
            cur_alloc_row = conn.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS s FROM trip_item_allocations WHERE trip_item_id = ?",
                (item_id,),
            ).fetchone()
            already = cur_alloc_row["s"] or 0
            remaining = max(0, quantity - already)
            if remaining > 0:
                existing_for_bag = conn.execute(
                    "SELECT quantity FROM trip_item_allocations WHERE trip_item_id = ? AND bag_id = ?",
                    (item_id, payload.bag_id),
                ).fetchone()
                if existing_for_bag:
                    conn.execute(
                        "UPDATE trip_item_allocations SET quantity = ? WHERE trip_item_id = ? AND bag_id = ?",
                        (existing_for_bag["quantity"] + remaining, item_id, payload.bag_id),
                    )
                else:
                    conn.execute(
                        "INSERT INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                        (item_id, payload.bag_id, remaining),
                    )
            elif already == 0:
                conn.execute(
                    "INSERT INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                    (item_id, payload.bag_id, quantity),
                )
            conn.execute("UPDATE trip_items SET bag_id = ? WHERE id = ?", (payload.bag_id, item_id))

        conn.execute(
            """
            UPDATE trip_items
            SET is_packed = ?, quantity = ?, notes = ?, unused_after_trip = ?
            WHERE id = ? AND trip_id = ?
            """,
            (is_packed, quantity, notes, unused, item_id, trip_id),
        )
        bump_trip_version(conn, trip_id, "item_updated")

        hydrated = _hydrate_trip_item(conn, item_id)
        warning = None
        if hydrated["carry_on_violation"]:
            checked_names = ", ".join(a["bag_name"] for a in hydrated["allocations"] if a["bag_type"] == "checked")
            warning = f"Heads up: '{existing['name']}' is flagged Carry-On Only, but has items in checked bag(s): {checked_names}."
        hydrated["warning"] = warning
        return hydrated


@app.delete("/api/trips/{trip_id}/items/{item_id}")
def delete_trip_item(trip_id: int, item_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM trip_items WHERE id = ? AND trip_id = ?", (item_id, trip_id))
        bump_trip_version(conn, trip_id, "item_deleted")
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
        bump_trip_version(conn, trip_id, "trip_reviewed")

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
                traveler_ids_json, weather_json, status, version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 1)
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
                """
                INSERT INTO trip_bags (trip_id, name, bag_type, color, owner_name, icon, tag_code, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id, b["name"], b["bag_type"], b["color"], b["owner_name"], b["icon"], b["tag_code"], b["notes"]),
            )
            bag_map[b["id"]] = bcur.lastrowid

        for it in conn.execute("SELECT * FROM trip_items WHERE trip_id = ?", (trip_id,)).fetchall():
            mapped_bag = bag_map.get(it["bag_id"]) if it["is_contingency"] else None
            icur = conn.execute(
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
                    mapped_bag,
                    it["is_contingency"],
                    it["must_be_carry_on"],
                    it["notes"],
                ),
            )
            if mapped_bag is not None:
                conn.execute(
                    "INSERT INTO trip_item_allocations (trip_item_id, bag_id, quantity) VALUES (?, ?, ?)",
                    (icur.lastrowid, mapped_bag, max(1, it["quantity"])),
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
