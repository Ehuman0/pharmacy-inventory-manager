import sqlite3
from datetime import date, datetime, timedelta
import pandas as pd

DB_PATH = "pharmacy_inventory.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS medicines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                generic_name TEXT NOT NULL,
                schedule TEXT NOT NULL CHECK(schedule IN ('OTC', 'Schedule H', 'Schedule H1', 'Schedule X')),
                reorder_level INTEGER NOT NULL DEFAULT 20,
                unit TEXT NOT NULL DEFAULT 'Strips'
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                medicine_id INTEGER NOT NULL,
                batch_number TEXT NOT NULL,
                expiry_date TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity >= 0),
                cost_price REAL NOT NULL CHECK(cost_price >= 0),
                mrp REAL NOT NULL CHECK(mrp >= 0),
                supplier_name TEXT NOT NULL,
                purchase_date TEXT NOT NULL,
                FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE,
                UNIQUE(medicine_id, batch_number)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS dispense_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                medicine_id INTEGER NOT NULL,
                batch_number TEXT NOT NULL,
                quantity_dispensed INTEGER NOT NULL,
                patient_name TEXT,
                doctor_name TEXT,
                prescription_id TEXT,
                dispensed_at TEXT NOT NULL,
                FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE
            )
        """)

        cursor.execute("SELECT COUNT(*) FROM medicines")
        if cursor.fetchone()[0] == 0:
            _seed_sample_data(conn)

        conn.commit()


def _seed_sample_data(conn):
    today = date.today()
    sample_medicines = [
        ("Dolo 650", "Paracetamol 650mg", "OTC", 30, "Strips"),
        ("Augmentin 625 Duo", "Amoxicillin + Clavulanic Acid", "Schedule H", 25, "Strips"),
        ("Taxim-O 200", "Cefixime 200mg", "Schedule H1", 20, "Strips"),
        ("Restyl 0.5", "Alprazolam 0.5mg", "Schedule X", 15, "Strips"),
        ("Glycomet 500", "Metformin 500mg", "Schedule H", 40, "Strips"),
    ]

    cursor = conn.cursor()
    cursor.executemany(
        "INSERT INTO medicines (name, generic_name, schedule, reorder_level, unit) VALUES (?, ?, ?, ?, ?)",
        sample_medicines,
    )

    cursor.execute("SELECT id, name FROM medicines")
    med_map = {name: mid for mid, name in cursor.fetchall()}

    sample_batches = [
        # Two batches of Dolo 650 to demonstrate FEFO ordering
        (med_map["Dolo 650"], "DL-2025A", (today + timedelta(days=25)).isoformat(), 18, 22.0, 34.0, "MedLine Distributors", (today - timedelta(days=120)).isoformat()),
        (med_map["Dolo 650"], "DL-2026B", (today + timedelta(days=240)).isoformat(), 60, 22.5, 34.0, "MedLine Distributors", (today - timedelta(days=15)).isoformat()),
        # Expiring soon + low stock
        (med_map["Augmentin 625 Duo"], "AG-901", (today + timedelta(days=45)).isoformat(), 12, 145.0, 204.0, "Apex Pharma Supply", (today - timedelta(days=90)).isoformat()),
        # Already expired batch to trigger expired alert
        (med_map["Taxim-O 200"], "TX-404", (today - timedelta(days=10)).isoformat(), 8, 78.0, 108.0, "CarePlus Wholesale", (today - timedelta(days=380)).isoformat()),
        (med_map["Taxim-O 200"], "TX-512", (today + timedelta(days=180)).isoformat(), 30, 80.0, 110.0, "CarePlus Wholesale", (today - timedelta(days=30)).isoformat()),
        # Schedule X controlled drug
        (med_map["Restyl 0.5"], "RS-110", (today + timedelta(days=150)).isoformat(), 10, 35.0, 52.0, "Eastern Drug House", (today - timedelta(days=45)).isoformat()),
        # Healthy stock
        (med_map["Glycomet 500"], "GL-778", (today + timedelta(days=300)).isoformat(), 75, 28.0, 44.0, "Apex Pharma Supply", (today - timedelta(days=20)).isoformat()),
    ]

    cursor.executemany(
        """
        INSERT INTO batches (
            medicine_id, batch_number, expiry_date, quantity,
            cost_price, mrp, supplier_name, purchase_date
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sample_batches,
    )


def add_medicine(name, generic_name, schedule, reorder_level, unit):
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO medicines (name, generic_name, schedule, reorder_level, unit)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name.strip(), generic_name.strip(), schedule, int(reorder_level), unit.strip()),
            )
            conn.commit()
        return True, f"Medicine '{name}' added."
    except sqlite3.IntegrityError:
        return False, f"Medicine '{name}' already exists."


def add_batch(medicine_id, batch_number, expiry_date, quantity, cost_price, mrp, supplier_name, purchase_date):
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO batches (
                    medicine_id, batch_number, expiry_date, quantity,
                    cost_price, mrp, supplier_name, purchase_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(medicine_id),
                    batch_number.strip(),
                    expiry_date,
                    int(quantity),
                    float(cost_price),
                    float(mrp),
                    supplier_name.strip(),
                    purchase_date,
                ),
            )
            conn.commit()
        return True, f"Batch '{batch_number}' added to inventory."
    except sqlite3.IntegrityError:
        return False, f"Batch '{batch_number}' already exists for this medicine."


def dispense_medicine(medicine_id, quantity, patient_name="", doctor_name="", prescription_id=""):
    qty_to_dispense = int(quantity)
    if qty_to_dispense <= 0:
        return False, "Dispense quantity must be greater than zero."

    today_str = date.today().isoformat()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name, schedule FROM medicines WHERE id = ?", (medicine_id,))
        row = cursor.fetchone()
        if not row:
            return False, "Medicine not found."

        med_name, schedule = row
        if schedule in ("Schedule H", "Schedule H1", "Schedule X"):
            if not (patient_name.strip() and doctor_name.strip() and prescription_id.strip()):
                return False, f"{med_name} is {schedule}. Patient name, doctor name, and prescription ID are mandatory."

        # FEFO: fetch non-expired batches sorted by earliest expiry date first
        cursor.execute(
            """
            SELECT id, batch_number, quantity, expiry_date
            FROM batches
            WHERE medicine_id = ? AND quantity > 0 AND expiry_date >= ?
            ORDER BY expiry_date ASC
            """,
            (medicine_id, today_str),
        )
        batches = cursor.fetchall()
        total_available = sum(b[2] for b in batches)

        if total_available < qty_to_dispense:
            return False, f"Insufficient non-expired stock for {med_name}. Available: {total_available}."

        remaining = qty_to_dispense
        used_batches = []

        for batch_id, batch_no, batch_qty, exp_date in batches:
            if remaining == 0:
                break
            deduct = min(remaining, batch_qty)
            cursor.execute(
                "UPDATE batches SET quantity = quantity - ? WHERE id = ?",
                (deduct, batch_id),
            )
            cursor.execute(
                """
                INSERT INTO dispense_logs (
                    medicine_id, batch_number, quantity_dispensed,
                    patient_name, doctor_name, prescription_id, dispensed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    medicine_id,
                    batch_no,
                    deduct,
                    patient_name.strip() or "Walk-in",
                    doctor_name.strip() or "N/A",
                    prescription_id.strip() or "OTC",
                    timestamp,
                ),
            )
            used_batches.append(f"{batch_no} ({deduct} units, exp {exp_date})")
            remaining -= deduct

        conn.commit()
        return True, f"Dispensed {qty_to_dispense} units of {med_name} via FEFO: {', '.join(used_batches)}."


def get_medicines():
    with get_connection() as conn:
        return pd.read_sql_query("SELECT * FROM medicines ORDER BY name ASC", conn)


def get_inventory_df(alert_days=60):
    today = date.today()
    soon_cutoff = (today + timedelta(days=alert_days)).isoformat()
    today_str = today.isoformat()

    query = """
        SELECT
            b.id AS batch_id,
            m.name AS medicine_name,
            m.generic_name,
            m.schedule,
            b.batch_number,
            b.expiry_date,
            b.quantity,
            m.unit,
            b.cost_price,
            b.mrp,
            ROUND(((b.mrp - b.cost_price) / NULLIF(b.mrp, 0)) * 100, 1) AS margin_pct,
            b.supplier_name,
            b.purchase_date
        FROM batches b
        JOIN medicines m ON b.medicine_id = m.id
        ORDER BY b.expiry_date ASC
    """
    with get_connection() as conn:
        df = pd.read_sql_query(query, conn)

    if df.empty:
        df["status"] = pd.Series(dtype="object")
        return df

    def classify_status(row):
        if row["quantity"] == 0:
            return "Out of Stock"
        if row["expiry_date"] < today_str:
            return "Expired"
        if row["expiry_date"] <= soon_cutoff:
            return "Expiring Soon"
        return "Active"

    df["status"] = df.apply(classify_status, axis=1)
    return df


def get_low_stock_df():
    today_str = date.today().isoformat()
    query = """
        SELECT
            m.name AS medicine_name,
            m.generic_name,
            m.schedule,
            COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0) AS active_stock,
            m.reorder_level,
            m.unit
        FROM medicines m
        LEFT JOIN batches b ON m.id = b.medicine_id
        GROUP BY m.id
        HAVING active_stock <= m.reorder_level
        ORDER BY active_stock ASC
    """
    with get_connection() as conn:
        return pd.read_sql_query(query, conn, params=(today_str,))


def get_dispense_logs_df():
    query = """
        SELECT
            d.dispensed_at,
            m.name AS medicine_name,
            m.schedule,
            d.batch_number,
            d.quantity_dispensed,
            d.patient_name,
            d.doctor_name,
            d.prescription_id
        FROM dispense_logs d
        JOIN medicines m ON d.medicine_id = m.id
        ORDER BY d.id DESC
    """
    with get_connection() as conn:
        return pd.read_sql_query(query, conn)
