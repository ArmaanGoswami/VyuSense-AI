import sqlite3
import time
import random
from datetime import datetime

DB_PATH = "city_stats.db"

def inject_test_data():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Check if table exists
    cursor.execute('''CREATE TABLE IF NOT EXISTS pollution 
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                      city TEXT, aqi INTEGER, pm25 REAL, co REAL, timestamp TEXT)''')
    
    print("🚀 Starting Live Data Injection... (Press Ctrl+C to stop)")
    
    try:
        base_pm = 80.0
        while True:
            # Simulation: Pollution thoda thoda badh raha hai (Rising Trend)
            base_pm += random.uniform(0.5, 2.0) 
            aqi = int(base_pm * 1.1)
            co = round(random.uniform(1.1, 1.8), 2)
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            cursor.execute("INSERT INTO pollution (city, aqi, pm25, co, timestamp) VALUES (?, ?, ?, ?, ?)",
                           ('Chandigarh', aqi, round(base_pm, 2), co, now))
            conn.commit()
            
            print(f"✅ Data Sent: PM2.5={round(base_pm, 2)} | Time={now}")
            time.sleep(3) # Har 3 second mein data bhejega
            
    except KeyboardInterrupt:
        print("\n🛑 Injection Stopped.")
        conn.close()

if __name__ == "__main__":
    inject_test_data()