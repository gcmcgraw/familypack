import math
from typing import Any, Dict, List, Optional


def compute_quantity(qty_rule: str, qty_value: int, days: int, laundry_available: bool, laundry_capped: bool) -> int:
    effective_days = min(days, 6) if (laundry_available and laundry_capped) else days
    effective_days = max(1, effective_days)

    if qty_rule == "fixed":
        return max(1, qty_value)
    if qty_rule == "per_day":
        return max(1, effective_days * max(1, qty_value))
    if qty_rule == "days_plus_1":
        return max(2, effective_days + max(1, qty_value))
    if qty_rule == "half_days":
        return max(1, math.ceil(effective_days / 2) * max(1, qty_value))
    if qty_rule == "toddler_2x":
        return max(2, effective_days * 2)
    if qty_rule == "diapers":
        # 6 diapers per day + 6 travel/delay buffer
        return (days * 6) + 6
    return max(1, qty_value)


def matches_age_group(item_age_group: str, person_age_group: str) -> bool:
    if item_age_group == "all":
        return True
    if item_age_group == "kid":
        return person_age_group in ("child", "toddler", "baby")
    return item_age_group == person_age_group


def default_bags_for_trip(transport_mode: str, travelers: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Creates sensible default bags with icons, short tag codes, and physical description slots."""
    bags: List[Dict[str, str]] = []
    toddlers = [t for t in travelers if t["age_group"] in ("toddler", "baby")]
    has_toddler = len(toddlers) > 0
    toddler_owner = ", ".join(t["name"] for t in toddlers) if toddlers else "Toddler"
    has_child = any(t["age_group"] == "child" for t in travelers)

    if transport_mode == "fly_checked":
        bags.append(
            {
                "name": "Checked Suitcase #1",
                "bag_type": "checked",
                "color": "#334155",
                "owner_name": "Shared",
                "icon": "🧳",
                "tag_code": "CHK-1",
                "notes": "Main checked suitcase (edit to add color/ribbon)",
            }
        )
        bags.append(
            {
                "name": "Checked Suitcase #2",
                "bag_type": "checked",
                "color": "#475569",
                "owner_name": "Shared",
                "icon": "🧳",
                "tag_code": "CHK-2",
                "notes": "Secondary checked suitcase",
            }
        )
        co_idx = 1
        for t in travelers:
            if t["age_group"] == "adult":
                bags.append(
                    {
                        "name": f"{t['name']}'s Carry-On",
                        "bag_type": "carry_on",
                        "color": t["color"],
                        "owner_name": t["name"],
                        "icon": "💼",
                        "tag_code": f"CO-{co_idx}",
                        "notes": "Overhead bin carry-on",
                    }
                )
                co_idx += 1
        if has_toddler:
            bags.append(
                {
                    "name": "Diaper / Toddler Backpack",
                    "bag_type": "personal",
                    "color": "#059669",
                    "owner_name": toddler_owner,
                    "icon": "🍼",
                    "tag_code": "DIAPER",
                    "notes": "Under-seat toddler essentials",
                }
            )
        if has_child:
            bags.append(
                {
                    "name": "Kids' Carry-On Backpack",
                    "bag_type": "personal",
                    "color": "#7c3aed",
                    "owner_name": "Kids",
                    "icon": "🎒",
                    "tag_code": "KIDS",
                    "notes": "Under-seat activities, tablet & snacks",
                }
            )
    elif transport_mode == "fly_carry_on":
        co_idx = 1
        for t in travelers:
            if t["age_group"] in ("adult", "child"):
                bags.append(
                    {
                        "name": f"{t['name']}'s Carry-On",
                        "bag_type": "carry_on",
                        "color": t["color"],
                        "owner_name": t["name"],
                        "icon": "💼" if t["age_group"] == "adult" else "🎒",
                        "tag_code": f"CO-{co_idx}",
                        "notes": "Carry-on bag",
                    }
                )
                co_idx += 1
        if has_toddler:
            bags.append(
                {
                    "name": "Diaper / Toddler Backpack",
                    "bag_type": "personal",
                    "color": "#059669",
                    "owner_name": toddler_owner,
                    "icon": "🍼",
                    "tag_code": "DIAPER",
                    "notes": "Under-seat toddler essentials",
                }
            )
    else:
        # Road trip / Car
        bags.append(
            {
                "name": "Main Family Suitcase",
                "bag_type": "car",
                "color": "#334155",
                "owner_name": "Shared",
                "icon": "🧳",
                "tag_code": "TRUNK-1",
                "notes": "Main trunk suitcase",
            }
        )
        bags.append(
            {
                "name": "Kids' Clothes Bag",
                "bag_type": "car",
                "color": "#7c3aed",
                "owner_name": "Kids",
                "icon": "🎒",
                "tag_code": "KIDS",
                "notes": "Kids' clothes duffel/bag",
            }
        )
        bags.append(
            {
                "name": "Car Cabin / Snacks Bag",
                "bag_type": "personal",
                "color": "#d97706",
                "owner_name": "Shared",
                "icon": "🚗",
                "tag_code": "CABIN",
                "notes": "Keep within reach in cabin",
            }
        )
        if has_toddler:
            bags.append(
                {
                    "name": "Diaper / Toddler Bag",
                    "bag_type": "personal",
                    "color": "#059669",
                    "owner_name": toddler_owner,
                    "icon": "🍼",
                    "tag_code": "DIAPER",
                    "notes": "Accessible in car cabin",
                }
            )

    return bags


def build_trip_items(
    catalog: List[Dict[str, Any]],
    travelers: List[Dict[str, Any]],
    days: int,
    transport_mode: str,
    lodging_type: str,
    laundry_available: bool,
    optional_tags: List[str],
    weather_triggers: List[str],
    default_carry_on_bag_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Evaluates master catalog against trip parameters, weather, and travelers.
    Also generates Air-Travel Overnight Delay Contingency items when flying with checked bags.
    """
    generated: List[Dict[str, Any]] = []
    traveler_age_groups = {t["age_group"] for t in travelers}
    optional_set = set(optional_tags)
    weather_set = set(weather_triggers)

    for item in catalog:
        if item["weather_trigger"] and item["weather_trigger"] not in weather_set:
            continue
        if item["optional_tag"] and item["optional_tag"] not in optional_set:
            continue
        tm = item["transport_mode"]
        if tm:
            if tm == "fly_any" and transport_mode not in ("fly_carry_on", "fly_checked"):
                continue
            elif tm != "fly_any" and tm != transport_mode:
                continue
        if item["lodging_type"] and item["lodging_type"] != lodging_type:
            continue

        scope = item["owner_scope"]

        if scope == "house":
            generated.append(
                {
                    "catalog_item_id": item["id"],
                    "name": item["name"],
                    "category": item["category"],
                    "person_id": None,
                    "person_name": "House Prep",
                    "quantity": 1,
                    "stage": "house_prep",
                    "is_contingency": 0,
                    "must_be_carry_on": 0,
                    "notes": item["notes"],
                    "bag_id": None,
                }
            )
            continue

        if scope == "shared":
            if item["age_group"] != "all":
                if not any(matches_age_group(item["age_group"], ag) for ag in traveler_age_groups):
                    continue
            qty = compute_quantity(
                item["qty_rule"], item["qty_value"], days, laundry_available, bool(item["laundry_capped"])
            )
            generated.append(
                {
                    "catalog_item_id": item["id"],
                    "name": item["name"],
                    "category": item["category"],
                    "person_id": None,
                    "person_name": "Shared",
                    "quantity": qty,
                    "stage": item["stage"],
                    "is_contingency": 0,
                    "must_be_carry_on": item["must_be_carry_on"],
                    "notes": item["notes"],
                    "bag_id": None,
                }
            )
            continue

        for person in travelers:
            if item["person_id"] is not None and item["person_id"] != person["id"]:
                continue
            if not matches_age_group(item["age_group"], person["age_group"]):
                continue
            qty = compute_quantity(
                item["qty_rule"], item["qty_value"], days, laundry_available, bool(item["laundry_capped"])
            )
            generated.append(
                {
                    "catalog_item_id": item["id"],
                    "name": item["name"],
                    "category": item["category"],
                    "person_id": person["id"],
                    "person_name": person["name"],
                    "quantity": qty,
                    "stage": item["stage"],
                    "is_contingency": 0,
                    "must_be_carry_on": item["must_be_carry_on"],
                    "notes": item["notes"],
                    "bag_id": None,
                }
            )

    # Air Travel Overnight Delay Contingency (when flying with checked luggage)
    if transport_mode == "fly_checked":
        for person in travelers:
            if person["age_group"] in ("toddler", "baby"):
                desc = "1 complete spare outfit, 1 pajama, 24hr diapers & wipes, comfort item (overnight delay backup)"
            else:
                desc = "1 complete spare outfit + underwear & socks in carry-on (overnight delay backup)"
            generated.append(
                {
                    "catalog_item_id": None,
                    "name": f"Carry-On Delay Contingency Kit ({person['name']})",
                    "category": "Carry-On Contingency",
                    "person_id": person["id"],
                    "person_name": person["name"],
                    "quantity": 1,
                    "stage": "early",
                    "is_contingency": 1,
                    "must_be_carry_on": 1,
                    "notes": desc,
                    "bag_id": default_carry_on_bag_id,
                }
            )

    return generated
