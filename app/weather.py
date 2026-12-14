from datetime import date, timedelta
from typing import Any, Dict, List
import httpx


async def fetch_trip_weather(destination: str, start_str: str, end_str: str) -> Dict[str, Any]:
    """
    Fetches geocoding and weather from Open-Meteo (free, no API key required).
    Uses live forecast if the trip ends within 16 days; otherwise averages the
    same calendar window from the prior 2 years via Open-Meteo's archive API.
    """
    result: Dict[str, Any] = {
        "destination_resolved": destination,
        "available": False,
        "is_historical_estimate": False,
        "max_temp_f": None,
        "min_temp_f": None,
        "rain_days": 0,
        "max_precip_prob": 0,
        "temp_swing_f": 0,
        "triggers": [],
        "recommendations": [],
        "summary": "Weather data unavailable (offline or location not found).",
    }

    if not destination.strip():
        return result

    try:
        start_d = date.fromisoformat(start_str)
        end_d = date.fromisoformat(end_str)
        if end_d < start_d:
            end_d = start_d
    except ValueError:
        return result

    today = date.today()
    days_until_end = (end_d - today).days

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # 1. Geocode destination
            geo_resp = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": destination, "count": 1, "language": "en", "format": "json"},
            )
            geo_resp.raise_for_status()
            geo_data = geo_resp.json()
            results = geo_data.get("results") or []
            if not results:
                return result

            place = results[0]
            lat = place["latitude"]
            lon = place["longitude"]
            resolved_parts = [place.get("name", destination)]
            if place.get("admin1"):
                resolved_parts.append(place["admin1"])
            if place.get("country_code"):
                resolved_parts.append(place["country_code"])
            result["destination_resolved"] = ", ".join(resolved_parts)

            highs: List[float] = []
            lows: List[float] = []
            precip_probs: List[float] = []
            rain_days = 0

            # 2. Forecast (within 16 days) vs Historical Archive (>16 days)
            if 0 <= days_until_end <= 15 and start_d >= today - timedelta(days=1):
                fc_start = max(start_d, today)
                fc_resp = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
                        "temperature_unit": "fahrenheit",
                        "timezone": "auto",
                        "start_date": fc_start.isoformat(),
                        "end_date": end_d.isoformat(),
                    },
                )
                fc_resp.raise_for_status()
                daily = fc_resp.json().get("daily", {})
                highs = [v for v in (daily.get("temperature_2m_max") or []) if v is not None]
                lows = [v for v in (daily.get("temperature_2m_min") or []) if v is not None]
                precip_probs = [v for v in (daily.get("precipitation_probability_max") or []) if v is not None]
                precip_sums = [v for v in (daily.get("precipitation_sum") or []) if v is not None]
                for idx in range(max(len(precip_probs), len(precip_sums))):
                    prob = precip_probs[idx] if idx < len(precip_probs) else 0
                    ps = precip_sums[idx] if idx < len(precip_sums) else 0
                    if prob >= 40 or ps >= 1.5:
                        rain_days += 1
                result["is_historical_estimate"] = False
            else:
                # Historical average from previous 2 years
                result["is_historical_estimate"] = True
                span_days = min((end_d - start_d).days, 21)
                for years_back in (1, 2):
                    try:
                        hist_start = start_d.replace(year=today.year - years_back)
                    except ValueError:
                        hist_start = start_d.replace(year=today.year - years_back, day=28)
                    hist_end = hist_start + timedelta(days=span_days)
                    arch_resp = await client.get(
                        "https://archive-api.open-meteo.com/v1/archive",
                        params={
                            "latitude": lat,
                            "longitude": lon,
                            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
                            "temperature_unit": "fahrenheit",
                            "timezone": "auto",
                            "start_date": hist_start.isoformat(),
                            "end_date": hist_end.isoformat(),
                        },
                    )
                    if arch_resp.status_code == 200:
                        daily = arch_resp.json().get("daily", {})
                        highs.extend([v for v in (daily.get("temperature_2m_max") or []) if v is not None])
                        lows.extend([v for v in (daily.get("temperature_2m_min") or []) if v is not None])
                        p_sums = [v for v in (daily.get("precipitation_sum") or []) if v is not None]
                        rain_days += sum(1 for ps in p_sums if ps >= 2.0)
                rain_days = round(rain_days / 2)

            if highs and lows:
                max_f = round(max(highs))
                min_f = round(min(lows))
                swing_f = max_f - min_f
                max_prob = round(max(precip_probs)) if precip_probs else (50 if rain_days > 0 else 10)

                triggers = []
                recs = []
                if max_f >= 78:
                    triggers.append("hot")
                    recs.append(f"Warm highs up to {max_f}°F — pack shorts, breathable tops, sun hats, and sunscreen.")
                if min_f <= 55:
                    triggers.append("cool")
                    recs.append(f"Cool lows down to {min_f}°F — pack light jackets or hoodies and long pants.")
                if min_f <= 38:
                    triggers.append("freezing")
                    recs.append(f"Cold/freezing lows near {min_f}°F — pack heavy coats, hats, gloves, and warm layers.")
                if rain_days >= 1 or max_prob >= 40:
                    triggers.append("rain")
                    recs.append(f"Rain likely (~{rain_days} day(s)) — pack rain jackets, umbrellas, and waterproof shoes.")
                if swing_f >= 25:
                    triggers.append("temp_swing")
                    recs.append(f"Wide {swing_f}°F temperature swing — pack easy layers for mornings and evenings.")

                if not recs:
                    recs.append(f"Mild weather ({min_f}°F–{max_f}°F) — standard comfortable layers should work well.")

                prefix = "Typical historical weather" if result["is_historical_estimate"] else "Live forecast"
                result.update(
                    {
                        "available": True,
                        "max_temp_f": max_f,
                        "min_temp_f": min_f,
                        "rain_days": rain_days,
                        "max_precip_prob": max_prob,
                        "temp_swing_f": swing_f,
                        "triggers": triggers,
                        "recommendations": recs,
                        "summary": f"{prefix}: {min_f}°F – {max_f}°F"
                        + (f", ~{rain_days} rainy day(s)" if rain_days else ", mostly dry"),
                    }
                )
    except Exception:
        pass

    return result
