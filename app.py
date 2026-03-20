from flask import Flask, render_template, jsonify, request
import requests
from datetime import datetime, timedelta, timezone
import os

app = Flask(__name__)
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY", "").strip()
WAQI_TOKEN = os.getenv("WAQI_TOKEN", "").strip()


def _day_range(end_day: datetime, days: int):
    start_day = end_day - timedelta(days=days - 1)
    return [start_day + timedelta(days=i) for i in range(days)]


def _pm25_to_us_aqi(pm25: float) -> int:
    # EPA PM2.5 concentration breakpoints (ug/m3) to US AQI.
    breakpoints = [
        (0.0, 12.0, 0, 50),
        (12.1, 35.4, 51, 100),
        (35.5, 55.4, 101, 150),
        (55.5, 150.4, 151, 200),
        (150.5, 250.4, 201, 300),
        (250.5, 350.4, 301, 400),
        (350.5, 500.4, 401, 500),
    ]

    c = max(0.0, min(float(pm25), 500.4))
    c = int(c * 10) / 10.0  # AQI calc expects concentration truncated to 1 decimal.

    for c_low, c_high, i_low, i_high in breakpoints:
        if c_low <= c <= c_high:
            aqi = ((i_high - i_low) / (c_high - c_low)) * (c - c_low) + i_low
            return int(round(aqi))

    return 500


def _fetch_waqi_latest(lat: float, lon: float):
    if not WAQI_TOKEN:
        return None

    url = f"https://api.waqi.info/feed/geo:{lat};{lon}/?token={WAQI_TOKEN}"
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    payload = response.json()

    if payload.get("status") != "ok":
        return None

    data = payload.get("data", {})
    aqi = data.get("aqi")
    if aqi is None:
        return None

    iaqi = data.get("iaqi", {})
    pm25 = iaqi.get("pm25", {}).get("v")
    co = iaqi.get("co", {}).get("v")

    return {
        "aqi": int(float(aqi)),
        "pm25": float(pm25) if pm25 is not None else None,
        "co": float(co) if co is not None else None,
        "source": "WAQI station data",
    }


def _fetch_open_meteo_air_quality(lat: float, lon: float, days: int):
    url = "https://air-quality-api.open-meteo.com/v1/air-quality"
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "us_aqi,pm2_5,carbon_monoxide",
        "hourly": "us_aqi,pm2_5,carbon_monoxide",
        "timezone": "auto",
        "past_days": days,
        "forecast_days": 1,
    }

    response = requests.get(url, params=params, timeout=12)
    response.raise_for_status()
    payload = response.json()
    hourly = payload.get("hourly", {})

    times = hourly.get("time", [])
    aqi_values = hourly.get("us_aqi", [])
    pm25_values = hourly.get("pm2_5", [])
    co_values = hourly.get("carbon_monoxide", [])

    if not times or not aqi_values or not pm25_values:
        return None

    utc_offset_seconds = int(payload.get("utc_offset_seconds", 0) or 0)
    now_local_naive = (datetime.now(timezone.utc) + timedelta(seconds=utc_offset_seconds)).replace(tzinfo=None)

    def _parse_ts(ts: str):
        normalized = ts.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is not None:
            parsed = (parsed + timedelta(seconds=utc_offset_seconds)).replace(tzinfo=None)
        return parsed

    latest_idx = None
    for i in range(len(times) - 1, -1, -1):
        if i >= len(aqi_values) or i >= len(pm25_values):
            continue
        if aqi_values[i] is None or pm25_values[i] is None:
            continue
        try:
            ts_dt = _parse_ts(times[i])
        except ValueError:
            continue
        # Pick the most recent observed hour, not a future forecast hour.
        if ts_dt <= now_local_naive:
            latest_idx = i
            break

    if latest_idx is None:
        for i in range(len(times) - 1, -1, -1):
            if i < len(aqi_values) and i < len(pm25_values) and aqi_values[i] is not None and pm25_values[i] is not None:
                latest_idx = i
                break

    if latest_idx is None:
        return None

    current = payload.get("current", {})
    current_aqi = current.get("us_aqi")
    current_pm25 = current.get("pm2_5")
    current_co = current.get("carbon_monoxide")

    if current_aqi is not None and current_pm25 is not None:
        latest_aqi = int(round(float(current_aqi)))
        latest_pm25 = round(float(current_pm25), 2)
        latest_co = round(float(current_co) / 1000.0, 2) if current_co is not None else 0.0
    else:
        latest_aqi = int(round(float(aqi_values[latest_idx])))
        latest_pm25 = round(float(pm25_values[latest_idx]), 2)
        latest_co = None
        if latest_idx < len(co_values) and co_values[latest_idx] is not None:
            latest_co = round(float(co_values[latest_idx]) / 1000.0, 2)
        else:
            latest_co = 0.0

    day_buckets = {}
    for i, ts in enumerate(times):
        if i >= len(pm25_values):
            continue
        pm = pm25_values[i]
        if pm is None:
            continue
        co_ug = co_values[i] if i < len(co_values) else None
        try:
            day_key = _parse_ts(ts).date()
        except ValueError:
            continue
        if day_key > now_local_naive.date():
            # Keep historical charts strictly non-future.
            continue
        if day_key not in day_buckets:
            day_buckets[day_key] = {"pm25": [], "co": []}
        day_buckets[day_key]["pm25"].append(float(pm))
        if co_ug is not None:
            day_buckets[day_key]["co"].append(float(co_ug) / 1000.0)

    sorted_days = sorted(day_buckets.keys())[-days:]
    history_labels = [d.strftime('%d %b') for d in sorted_days]
    history_pm25 = []
    history_co = []
    for day in sorted_days:
        pm_list = day_buckets[day]["pm25"]
        co_list = day_buckets[day]["co"]
        pm_avg = round(sum(pm_list) / len(pm_list), 2) if pm_list else latest_pm25
        co_avg = round(sum(co_list) / len(co_list), 2) if co_list else latest_co
        history_pm25.append(pm_avg)
        history_co.append(co_avg)

    while len(history_labels) < days:
        fill_day = (sorted_days[0] - timedelta(days=1)) if sorted_days else datetime.now().date()
        sorted_days = [fill_day] + sorted_days
        history_labels = [d.strftime('%d %b') for d in sorted_days]
        history_pm25 = [history_pm25[0] if history_pm25 else latest_pm25] + history_pm25
        history_co = [history_co[0] if history_co else latest_co] + history_co

    prediction_aqi = latest_aqi
    for j in range(latest_idx + 1, min(len(aqi_values), latest_idx + 25)):
        if aqi_values[j] is not None:
            prediction_aqi = int(round(float(aqi_values[j])))
            break

    return {
        "latest": {"aqi": latest_aqi, "pm25": latest_pm25, "co": latest_co},
        "prediction": prediction_aqi,
        "history": {"labels": history_labels[-days:], "pm25": history_pm25[-days:], "co": history_co[-days:]},
        "meta": {
            "lat": round(float(payload.get("latitude", lat)), 4),
            "lon": round(float(payload.get("longitude", lon)), 4),
            "source": "Open-Meteo air quality",
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        },
    }

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/insights')
def insights():
    return render_template('insights.html')

@app.route('/api/search_location')
def search_location():
    query = request.args.get('q', '').strip()

    if not query:
        return jsonify({"error": "City name is required."}), 400

    geocode_url = "https://geocoding-api.open-meteo.com/v1/search"
    params = {
        "name": query,
        "limit": 5,
        "language": "en",
        "format": "json",
    }

    try:
        response = requests.get(geocode_url, params=params, timeout=10)
        response.raise_for_status()
        geocode_payload = response.json()
        locations = geocode_payload.get("results", [])

        if not locations:
            return jsonify({"error": "City not found."}), 404

        query_l = query.lower()

        def _location_score(item):
            name = str(item.get("name", "")).lower()
            country = str(item.get("country_code", "")).upper()
            population = float(item.get("population", 0) or 0)
            score = 0.0
            if name == query_l:
                score += 6.0
            if query_l in name:
                score += 2.0
            if country == "IN":
                score += 4.0
            score += min(population / 1_000_000.0, 5.0)
            return score

        loc = max(locations, key=_location_score)
        city_name = loc.get("name", query.title())
        country = loc.get("country_code", "")
        state = loc.get("admin1")
        display_name = f"{city_name}, {state}, {country}" if state else f"{city_name}, {country}"

        return jsonify({
            "name": display_name.strip().strip(','),
            "lat": str(loc["latitude"]),
            "lon": str(loc["longitude"]),
            "source": "Open-Meteo Geocoding",
        })
    except requests.RequestException:
        return jsonify({"error": "Unable to search city right now. Please try again."}), 503

@app.route('/api/data')
def api_data():
    try:
        lat = float(request.args.get('lat', '28.7531'))
        lon = float(request.args.get('lon', '79.1706'))
        days = max(1, min(int(request.args.get('days', 7)), 30))
    except ValueError:
        return jsonify({"error": "Invalid lat/lon/days parameters."}), 400

    try:
        open_meteo_payload = _fetch_open_meteo_air_quality(lat, lon, days)
        if open_meteo_payload:
            return jsonify(open_meteo_payload)
    except Exception:
        # Fall back to OpenWeather when Open-Meteo is unavailable.
        pass

    if not OPENWEATHER_API_KEY:
        return jsonify({"error": "Open-Meteo data unavailable and OpenWeather fallback key is not configured."}), 503

    current_url = "https://api.openweathermap.org/data/2.5/air_pollution"
    current_params = {
        "lat": lat,
        "lon": lon,
        "appid": OPENWEATHER_API_KEY,
    }

    try:
        current_response = requests.get(current_url, params=current_params, timeout=10)
        current_response.raise_for_status()
        current_payload = current_response.json()

        if "list" not in current_payload or not current_payload["list"]:
            raise ValueError("No current pollution data returned by API.")

        current_record = current_payload["list"][0]
        components = current_record.get("components", {})
        real_pm25 = round(float(components.get("pm2_5", 0.0)), 2)
        real_co = round(float(components.get("co", 0.0)) / 1000.0, 2)
        display_aqi = _pm25_to_us_aqi(real_pm25)
        source_name = "OpenWeather modeled grid data"

        # Optional station-based override for closer match with public AQ dashboards.
        try:
            waqi_latest = _fetch_waqi_latest(lat, lon)
            if waqi_latest:
                display_aqi = waqi_latest["aqi"]
                if waqi_latest["pm25"] is not None:
                    real_pm25 = round(float(waqi_latest["pm25"]), 2)
                if waqi_latest["co"] is not None:
                    real_co = round(float(waqi_latest["co"]), 2)
                source_name = waqi_latest["source"]
        except Exception:
            # Keep OpenWeather values if WAQI request fails.
            pass

        now_utc = datetime.now(timezone.utc)
        # Use fully completed UTC days for stable trend lines.
        end_day = datetime(now_utc.year, now_utc.month, now_utc.day, tzinfo=timezone.utc) - timedelta(days=1)
        start_day = end_day - timedelta(days=days - 1)
        history_url = "https://api.openweathermap.org/data/2.5/air_pollution/history"
        history_params = {
            "lat": lat,
            "lon": lon,
            "start": int(start_day.timestamp()),
            "end": int((end_day + timedelta(days=1) - timedelta(seconds=1)).timestamp()),
            "appid": OPENWEATHER_API_KEY,
        }

        history_response = requests.get(history_url, params=history_params, timeout=10)
        history_response.raise_for_status()
        history_payload = history_response.json()
        history_records = history_payload.get("list", [])

        grouped = {}
        for rec in history_records:
            rec_dt = datetime.fromtimestamp(rec.get("dt", 0), tz=timezone.utc)
            day_key = datetime(rec_dt.year, rec_dt.month, rec_dt.day, tzinfo=timezone.utc)
            if day_key not in grouped:
                grouped[day_key] = {"pm25": [], "co": []}
            rec_components = rec.get("components", {})
            grouped[day_key]["pm25"].append(float(rec_components.get("pm2_5", 0.0)))
            grouped[day_key]["co"].append(float(rec_components.get("co", 0.0)) / 1000.0)

        target_days = _day_range(end_day, days)
        history_labels = [d.strftime('%d %b') for d in target_days]
        history_pm25 = []
        history_co = []
        for day in target_days:
            day_points = grouped.get(day)
            if day_points and day_points["pm25"] and day_points["co"]:
                pm25_val = round(sum(day_points["pm25"]) / len(day_points["pm25"]), 2)
                co_val = round(sum(day_points["co"]) / len(day_points["co"]), 2)
            elif history_pm25 and history_co:
                # Forward-fill to keep charts stable when API misses a day bucket.
                pm25_val = history_pm25[-1]
                co_val = history_co[-1]
            else:
                pm25_val = real_pm25
                co_val = real_co
            history_pm25.append(pm25_val)
            history_co.append(co_val)

    except Exception as e:
        return jsonify({"error": f"OpenWeather API failure: {e}"}), 503

    last_points = history_pm25[-3:] if len(history_pm25) >= 3 else history_pm25
    baseline = sum(last_points) / max(len(last_points), 1)
    prediction = round(baseline * 1.02, 2)

    return jsonify({
        "latest": {"aqi": display_aqi, "pm25": real_pm25, "co": real_co},
        "prediction": prediction,
        "history": {"labels": history_labels, "pm25": history_pm25, "co": history_co},
        "meta": {
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "source": source_name,
            "updated_utc": datetime.now(timezone.utc).isoformat(),
        }
    })

if __name__ == '__main__':
    app.run(debug=True, port=5000)