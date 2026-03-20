import argparse
import os
import sqlite3
import sys
import random
from datetime import datetime, timezone

import requests

DB_PATH = "city_stats.db" # Dashboard ke sath match karne ke liye change kiya
BASE_URL = "https://api.openweathermap.org/data/2.5/air_pollution"
EMBEDDED_API_KEY = "0128d9356553f91bd8594045854b6a75"

def create_pollution_table(db_path: str = DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS pollution (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                aqi INTEGER NOT NULL,
                pm25 REAL,
                co REAL,
                timestamp TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

# --- NEW: Demo Data Function ---
def insert_demo_record(db_path: str = DB_PATH) -> dict:
    """API fail hone par fake data insert karne ke liye"""
    conn = sqlite3.connect(db_path)
    # Thoda variation taaki graph boring na lage
    pollution_row = {
        "aqi": random.randint(1, 4),
        "pm25": round(random.uniform(30.0, 180.0), 2),
        "co": round(random.uniform(200.0, 500.0), 2),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO pollution (aqi, pm25, co, timestamp) VALUES (?, ?, ?, ?)",
        (pollution_row["aqi"], pollution_row["pm25"], pollution_row["co"], pollution_row["timestamp"])
    )
    conn.commit()
    conn.close()
    return pollution_row

def fetch_and_insert_realtime_data(
    api_key: str,
    latitude: float,
    longitude: float,
    db_path: str = DB_PATH,
) -> dict:
    params = {
        "lat": latitude,
        "lon": longitude,
        "appid": api_key,
    }
    response = requests.get(BASE_URL, params=params, timeout=10)
    response.raise_for_status()
    payload = response.json()

    if "list" not in payload or not payload["list"]:
        raise ValueError("No data returned by API.")

    record = payload["list"][0]
    components = record.get("components", {})

    pollution_row = {
        "aqi": int(record["main"]["aqi"]),
        "pm25": float(components.get("pm2_5", 0.0)),
        "co": float(components.get("co", 0.0)),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pollution (aqi, pm25, co, timestamp) VALUES (?, ?, ?, ?)",
            (pollution_row["aqi"], pollution_row["pm25"], pollution_row["co"], pollution_row["timestamp"]),
        )
        conn.commit()
        pollution_row["id"] = cursor.lastrowid
    finally:
        conn.close()

    return pollution_row

def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch pollution data or generate demo data.")
    parser.add_argument("--api-key", default=os.getenv("OPENWEATHER_API_KEY") or EMBEDDED_API_KEY)
    parser.add_argument("--lat", type=float, default=28.6139)
    parser.add_argument("--lon", type=float, default=77.2090)
    parser.add_argument("--db", default=DB_PATH)
    parser.add_argument("--demo", action="store_true", help="Directly insert demo data without API call")
    
    args = parser.parse_args()
    create_pollution_table(args.db)

    # Agar user ne --demo flag diya hai
    if args.demo:
        print("Inserting Demo record...")
        print(insert_demo_record(args.db))
        return

    try:
        inserted = fetch_and_insert_realtime_data(args.api_key, args.lat, args.lon, args.db)
        print("✅ Real-time data saved successfully:")
        print(inserted)
    except Exception as e:
        print(f"⚠️ API/Network Error: {e}")
        print("Falling back to Demo data so the dashboard stays working...")
        print(insert_demo_record(args.db))

if __name__ == "__main__":
    main()