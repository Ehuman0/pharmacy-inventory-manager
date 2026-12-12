import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import pandas as pd

DB_PATH = "pharmacy_inventory.db"

VALID_SCHEDULES = ("OTC", "Schedule H", "Schedule H1", "Schedule X")
CONTROLLED_SCHEDULES = ("Schedule H", "Schedule H1", "Schedule X")
VALID_ADJUSTMENT_TYPES = (
    "Damaged / Broken",
    "Expired Write-Off",
    "Supplier Return",
    "Audit Shrinkage",
    "Audit Surplus (+)",
)


def get_connection(autocommit=False):
    """Create a configured SQLite connection with foreign keys and busy timeout."""
    conn = sqlite3.connect(
        DB_PATH,
        timeout=10.0,
        isolation_level=None if autocommit else "",
    )
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def db_session(write=False):
    """Context manager that guarantees connection closure and clean transactions."""
    conn = get_connection(autocommit=write)
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.execute("COMMIT")
    except Exception:
        if write and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _validate_iso_date(value, field_label):
    if not isinstance(value, str) or not value.strip():
        return False, f"{field_label} is required in YYYY-MM-DD format."
    try:
        parsed = date.fromisoformat(value.strip())
        return True, parsed.isoformat()
    except ValueError:
        return False, f"Invalid {field_label} '{value}'. Expected YYYY-MM-DD."


def _migrate_schema(conn):
    """Safely upgrade older SQLite databases without losing existing records."""
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(dispense_logs)")
    existing_cols = {row[1] for row in cursor.fetchall()}

    if "receipt_id" not in existing_cols:
        cursor.execute("ALTER TABLE dispense_logs ADD COLUMN receipt_id TEXT NOT NULL DEFAULT ''")
    if "unit_mrp" not in existing_cols:
        cursor.execute("ALTER TABLE dispense_logs ADD COLUMN unit_mrp REAL NOT NULL DEFAULT 0.0")
    if "line_total" not in existing_cols:
        cursor.execute("ALTER TABLE dispense_logs ADD COLUMN line_total REAL NOT NULL DEFAULT 0.0")


def _create_indexes(conn):
    """Create indexes to optimize FEFO sorting, low-stock grouping, and audit queries."""
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_batches_med_exp ON batches(medicine_id, expiry_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dispense_med ON dispense_logs(medicine_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dispense_receipt ON dispense_logs(receipt_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_adjustments_batch ON stock_adjustments(batch_id)"
    )


def init_db():
    conn = get_connection(autocommit=True)
    try:
        # Enable WAL mode for better concurrent read/write stability
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("BEGIN IMMEDIATE")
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
                receipt_id TEXT NOT NULL DEFAULT '',
                medicine_id INTEGER NOT NULL,
                batch_number TEXT NOT NULL,
                quantity_dispensed INTEGER NOT NULL,
                unit_mrp REAL NOT NULL DEFAULT 0.0,
                line_total REAL NOT NULL DEFAULT 0.0,
                patient_name TEXT,
                doctor_name TEXT,
                prescription_id TEXT,
                dispensed_at TEXT NOT NULL,
                FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stock_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER,
                medicine_name TEXT NOT NULL,
                batch_number TEXT NOT NULL,
                adjustment_type TEXT NOT NULL,
                quantity_change INTEGER NOT NULL,
                previous_quantity INTEGER NOT NULL,
                new_quantity INTEGER NOT NULL,
                reason TEXT NOT NULL,
                adjusted_at TEXT NOT NULL,
                FOREIGN KEY (batch_id) REFERENCES batches(id) ON DELETE SET NULL
            )
        """)

        _migrate_schema(conn)
        _create_indexes(conn)

        cursor.execute("SELECT COUNT(*) FROM medicines")
        if cursor.fetchone()[0] == 0:
            _seed_sample_data(conn)

        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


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
    clean_name = (name or "").strip()
    clean_generic = (generic_name or "").strip()
    clean_unit = (unit or "").strip()

    if not clean_name or not clean_generic:
        return False, "Brand name and generic name are required."
    if not clean_unit:
        return False, "Unit is required."
    if schedule not in VALID_SCHEDULES:
        return False, f"Invalid regulatory schedule '{schedule}'."
    if int(reorder_level) < 1:
        return False, "Reorder threshold must be at least 1."

    try:
        with db_session(write=True) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM medicines WHERE LOWER(name) = LOWER(?)",
                (clean_name,),
            )
            existing = cursor.fetchone()
            if existing:
                return False, f"Medicine '{existing[0]}' already exists."

            cursor.execute(
                """
                INSERT INTO medicines (name, generic_name, schedule, reorder_level, unit)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_name, clean_generic, schedule, int(reorder_level), clean_unit),
            )
        return True, f"Medicine '{clean_name}' added."
    except sqlite3.IntegrityError as exc:
        return False, f"Could not add medicine: {exc}"


def update_medicine(medicine_id, name, generic_name, schedule, reorder_level, unit):
    clean_name = (name or "").strip()
    clean_generic = (generic_name or "").strip()
    clean_unit = (unit or "").strip()

    if not clean_name or not clean_generic:
        return False, "Brand name and generic name are required."
    if not clean_unit:
        return False, "Unit is required."
    if schedule not in VALID_SCHEDULES:
        return False, f"Invalid regulatory schedule '{schedule}'."
    if int(reorder_level) < 1:
        return False, "Reorder threshold must be at least 1."

    try:
        with db_session(write=True) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM medicines WHERE LOWER(name) = LOWER(?) AND id != ?",
                (clean_name, int(medicine_id)),
            )
            duplicate = cursor.fetchone()
            if duplicate:
                return False, f"Another medicine named '{duplicate[0]}' already exists."

            cursor.execute(
                """
                UPDATE medicines
                SET name = ?, generic_name = ?, schedule = ?, reorder_level = ?, unit = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    clean_generic,
                    schedule,
                    int(reorder_level),
                    clean_unit,
                    int(medicine_id),
                ),
            )
            if cursor.rowcount == 0:
                return False, "Medicine not found."
        return True, f"Updated medicine '{clean_name}' (Reorder Threshold: {int(reorder_level)} {clean_unit})."
    except sqlite3.IntegrityError as exc:
        return False, f"Could not update medicine: {exc}"


def add_batch(medicine_id, batch_number, expiry_date, quantity, cost_price, mrp, supplier_name, purchase_date):
    clean_batch = (batch_number or "").strip()
    clean_supplier = (supplier_name or "").strip()

    if not clean_batch or not clean_supplier:
        return False, "Batch number and supplier name are required."
    if int(quantity) <= 0:
        return False, "Incoming batch quantity must be greater than zero."
    if float(cost_price) < 0 or float(mrp) < 0:
        return False, "Cost price and MRP cannot be negative."

    ok_exp, exp_iso = _validate_iso_date(expiry_date, "Expiry Date")
    if not ok_exp:
        return False, exp_iso
    ok_pur, pur_iso = _validate_iso_date(purchase_date, "Purchase Date")
    if not ok_pur:
        return False, pur_iso

    try:
        with db_session(write=True) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM medicines WHERE id = ?", (int(medicine_id),))
            if not cursor.fetchone():
                return False, "Selected medicine does not exist."

            cursor.execute(
                """
                INSERT INTO batches (
                    medicine_id, batch_number, expiry_date, quantity,
                    cost_price, mrp, supplier_name, purchase_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(medicine_id),
                    clean_batch,
                    exp_iso,
                    int(quantity),
                    round(float(cost_price), 2),
                    round(float(mrp), 2),
                    clean_supplier,
                    pur_iso,
                ),
            )
        return True, f"Batch '{clean_batch}' added to inventory."
    except sqlite3.IntegrityError:
        return False, f"Batch '{clean_batch}' already exists for this medicine."


def update_batch(batch_id, batch_number, expiry_date, quantity, cost_price, mrp, supplier_name, purchase_date):
    clean_batch = (batch_number or "").strip()
    clean_supplier = (supplier_name or "").strip()

    if not clean_batch or not clean_supplier:
        return False, "Batch number and supplier name are required."
    if int(quantity) < 0 or float(cost_price) < 0 or float(mrp) < 0:
        return False, "Quantity, cost price, and MRP cannot be negative."

    ok_exp, exp_iso = _validate_iso_date(expiry_date, "Expiry Date")
    if not ok_exp:
        return False, exp_iso
    ok_pur, pur_iso = _validate_iso_date(purchase_date, "Purchase Date")
    if not ok_pur:
        return False, pur_iso

    try:
        with db_session(write=True) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE batches
                SET batch_number = ?, expiry_date = ?, quantity = ?,
                    cost_price = ?, mrp = ?, supplier_name = ?, purchase_date = ?
                WHERE id = ?
                """,
                (
                    clean_batch,
                    exp_iso,
                    int(quantity),
                    round(float(cost_price), 2),
                    round(float(mrp), 2),
                    clean_supplier,
                    pur_iso,
                    int(batch_id),
                ),
            )
            if cursor.rowcount == 0:
                return False, "Batch not found."
        return True, f"Updated batch '{clean_batch}' successfully."
    except sqlite3.IntegrityError:
        return False, f"Batch number '{clean_batch}' already exists for this medicine."


def adjust_batch_stock(batch_id, adjustment_type, quantity, reason):
    qty = int(quantity)
    if adjustment_type not in VALID_ADJUSTMENT_TYPES:
        return False, f"Invalid adjustment type '{adjustment_type}'."
    if qty <= 0:
        return False, "Adjustment quantity must be greater than zero."
    if not reason or not reason.strip():
        return False, "A reason note is required for every stock adjustment."

    is_addition = adjustment_type == "Audit Surplus (+)"
    qty_delta = qty if is_addition else -qty
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with db_session(write=True) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT b.quantity, b.batch_number, m.name, m.unit
            FROM batches b
            JOIN medicines m ON b.medicine_id = m.id
            WHERE b.id = ?
            """,
            (int(batch_id),),
        )
        row = cursor.fetchone()
        if not row:
            return False, "Batch not found."

        prev_qty, batch_no, med_name, unit = row
        new_qty = prev_qty + qty_delta
        if new_qty < 0:
            return (
                False,
                f"Cannot deduct {qty} {unit} from batch {batch_no} ({med_name}); only {prev_qty} {unit} in stock.",
            )

        cursor.execute("UPDATE batches SET quantity = ? WHERE id = ?", (new_qty, int(batch_id)))
        cursor.execute(
            """
            INSERT INTO stock_adjustments (
                batch_id, medicine_name, batch_number, adjustment_type,
                quantity_change, previous_quantity, new_quantity, reason, adjusted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(batch_id),
                med_name,
                batch_no,
                adjustment_type,
                qty_delta,
                prev_qty,
                new_qty,
                reason.strip(),
                timestamp,
            ),
        )

    sign_str = f"+{qty}" if is_addition else f"-{qty}"
    return (
        True,
        f"Recorded {adjustment_type} ({sign_str} {unit}) on {med_name} [{batch_no}]. "
        f"Quantity updated: {prev_qty} -> {new_qty} {unit}.",
    )


def preview_fefo_from_df(inventory_df, medicine_id, quantity):
    """Compute FEFO batch breakdown and estimated MRP in memory without extra DB queries."""
    qty_needed = int(quantity)
    if inventory_df.empty:
        return False, 0, [], 0.0

    usable = inventory_df[
        (inventory_df["medicine_id"] == int(medicine_id))
        & (inventory_df["status"].isin(["Active", "Expiring Soon"]))
        & (inventory_df["quantity"] > 0)
    ].sort_values(by=["expiry_date", "batch_id"], ascending=[True, True])

    total_available = int(usable["quantity"].sum()) if not usable.empty else 0
    if qty_needed <= 0 or total_available < qty_needed:
        return False, total_available, [], 0.0

    remaining = qty_needed
    allocations = []
    est_total = 0.0
    for row in usable.itertuples(index=False):
        if remaining == 0:
            break
        take = min(remaining, int(row.quantity))
        unit_mrp = float(row.mrp)
        line_amt = round(take * unit_mrp, 2)
        allocations.append(
            {
                "batch_number": row.batch_number,
                "expiry_date": row.expiry_date,
                "quantity": take,
                "unit_mrp": unit_mrp,
                "line_total": line_amt,
            }
        )
        est_total = round(est_total + line_amt, 2)
        remaining -= take

    return True, total_available, allocations, est_total


def preview_fefo_allocation(medicine_id, quantity):
    """Return FEFO batch breakdown and estimated MRP total directly from SQLite."""
    qty_needed = int(quantity)
    today_str = date.today().isoformat()

    with db_session(write=False) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT batch_number, expiry_date, quantity, mrp
            FROM batches
            WHERE medicine_id = ? AND quantity > 0 AND expiry_date >= ?
            ORDER BY expiry_date ASC, id ASC
            """,
            (int(medicine_id), today_str),
        )
        batches = cursor.fetchall()

    total_available = sum(b[2] for b in batches)
    if qty_needed <= 0 or total_available < qty_needed:
        return False, total_available, [], 0.0

    remaining = qty_needed
    allocations = []
    est_total = 0.0
    for batch_no, exp_date, batch_qty, mrp in batches:
        if remaining == 0:
            break
        take = min(remaining, batch_qty)
        line_amt = round(take * float(mrp), 2)
        allocations.append(
            {
                "batch_number": batch_no,
                "expiry_date": exp_date,
                "quantity": take,
                "unit_mrp": float(mrp),
                "line_total": line_amt,
            }
        )
        est_total = round(est_total + line_amt, 2)
        remaining -= take

    return True, total_available, allocations, est_total


def dispense_cart(cart_items, patient_name="", doctor_name="", prescription_id=""):
    """Atomically dispense multiple medicines via FEFO under one unique receipt and transaction."""
    if not cart_items:
        return False, "Dispense cart is empty. Add at least one medicine first.", None

    consolidated = {}
    for item in cart_items:
        mid = int(item["medicine_id"])
        qty = int(item["quantity"])
        if qty <= 0:
            return False, "Every cart item must have a quantity greater than zero.", None
        consolidated[mid] = consolidated.get(mid, 0) + qty

    today_str = date.today().isoformat()
    now_dt = datetime.now()
    timestamp = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    receipt_id = f"RX-{now_dt.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"

    conn = get_connection(autocommit=True)
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")

        med_records = {}
        scheduled_meds = []
        for mid in consolidated:
            cursor.execute(
                "SELECT id, name, generic_name, schedule, unit FROM medicines WHERE id = ?",
                (mid,),
            )
            row = cursor.fetchone()
            if not row:
                cursor.execute("ROLLBACK")
                return False, f"Medicine ID {mid} not found.", None
            med_records[mid] = {
                "id": row[0],
                "name": row[1],
                "generic_name": row[2],
                "schedule": row[3],
                "unit": row[4],
            }
            if row[3] in CONTROLLED_SCHEDULES:
                scheduled_meds.append(f"{row[1]} ({row[3]})")

        requires_rx = len(scheduled_meds) > 0
        if requires_rx:
            if not ((patient_name or "").strip() and (doctor_name or "").strip() and (prescription_id or "").strip()):
                cursor.execute("ROLLBACK")
                return (
                    False,
                    f"Cart contains scheduled medicine(s): {', '.join(scheduled_meds)}. "
                    "Patient name, prescribing doctor, and prescription ID are mandatory.",
                    None,
                )

        clean_patient = (patient_name or "").strip() or "Walk-in"
        clean_doctor = (doctor_name or "").strip() or "N/A"
        clean_rx = (prescription_id or "").strip() or "OTC"

        billed_lines = []
        grand_total_mrp = 0.0
        total_units = 0

        for mid, qty_to_dispense in consolidated.items():
            med = med_records[mid]
            cursor.execute(
                """
                SELECT id, batch_number, quantity, expiry_date, mrp
                FROM batches
                WHERE medicine_id = ? AND quantity > 0 AND expiry_date >= ?
                ORDER BY expiry_date ASC, id ASC
                """,
                (mid, today_str),
            )
            batches = cursor.fetchall()
            total_available = sum(b[2] for b in batches)

            if total_available < qty_to_dispense:
                cursor.execute("ROLLBACK")
                return (
                    False,
                    f"Insufficient non-expired stock for {med['name']}. "
                    f"Requested: {qty_to_dispense}, Available: {total_available}. Transaction cancelled.",
                    None,
                )

            remaining = qty_to_dispense
            for batch_id, batch_no, batch_qty, exp_date, mrp in batches:
                if remaining == 0:
                    break
                deduct = min(remaining, batch_qty)
                unit_mrp = float(mrp)
                line_total = round(deduct * unit_mrp, 2)

                cursor.execute(
                    "UPDATE batches SET quantity = quantity - ? WHERE id = ?",
                    (deduct, batch_id),
                )
                cursor.execute(
                    """
                    INSERT INTO dispense_logs (
                        receipt_id, medicine_id, batch_number, quantity_dispensed,
                        unit_mrp, line_total, patient_name, doctor_name,
                        prescription_id, dispensed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        receipt_id,
                        mid,
                        batch_no,
                        deduct,
                        unit_mrp,
                        line_total,
                        clean_patient,
                        clean_doctor,
                        clean_rx,
                        timestamp,
                    ),
                )

                billed_lines.append(
                    {
                        "medicine_name": med["name"],
                        "generic_name": med["generic_name"],
                        "schedule": med["schedule"],
                        "batch_number": batch_no,
                        "expiry_date": exp_date,
                        "quantity": deduct,
                        "unit": med["unit"],
                        "unit_mrp": unit_mrp,
                        "line_total": line_total,
                    }
                )
                grand_total_mrp = round(grand_total_mrp + line_total, 2)
                total_units += deduct
                remaining -= deduct

        cursor.execute("COMMIT")

        receipt_data = {
            "receipt_id": receipt_id,
            "dispensed_at": timestamp,
            "patient_name": clean_patient,
            "doctor_name": clean_doctor,
            "prescription_id": clean_rx,
            "requires_rx": requires_rx,
            "items": billed_lines,
            "medicine_count": len(consolidated),
            "total_units": total_units,
            "grand_total_mrp": grand_total_mrp,
        }
        return (
            True,
            f"Receipt {receipt_id}: Dispensed {total_units} unit(s) across {len(consolidated)} medicine(s) "
            f"via FEFO. Total Bill (MRP): INR {grand_total_mrp:,.2f}.",
            receipt_data,
        )
    except Exception as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return False, f"Dispense transaction failed: {exc}", None
    finally:
        conn.close()


def dispense_medicine(medicine_id, quantity, patient_name="", doctor_name="", prescription_id=""):
    """Single-medicine convenience wrapper around dispense_cart."""
    ok, msg, _ = dispense_cart(
        [{"medicine_id": int(medicine_id), "quantity": int(quantity)}],
        patient_name=patient_name,
        doctor_name=doctor_name,
        prescription_id=prescription_id,
    )
    return ok, msg


def get_medicines():
    with db_session(write=False) as conn:
        return pd.read_sql_query("SELECT * FROM medicines ORDER BY name COLLATE NOCASE ASC", conn)


def get_inventory_df(alert_days=60):
    today = date.today()
    soon_cutoff = (today + timedelta(days=int(alert_days))).isoformat()
    today_str = today.isoformat()

    query = """
        SELECT
            b.id AS batch_id,
            m.id AS medicine_id,
            m.name AS medicine_name,
            m.generic_name,
            m.schedule,
            b.batch_number,
            b.expiry_date,
            b.quantity,
            m.unit,
            b.cost_price,
            b.mrp,
            ROUND(b.quantity * b.cost_price, 2) AS stock_value,
            ROUND(b.quantity * b.mrp, 2) AS mrp_value,
            ROUND(((b.mrp - b.cost_price) / NULLIF(b.mrp, 0)) * 100, 1) AS margin_pct,
            b.supplier_name,
            b.purchase_date
        FROM batches b
        JOIN medicines m ON b.medicine_id = m.id
        ORDER BY b.expiry_date ASC, b.id ASC
    """
    with db_session(write=False) as conn:
        df = pd.read_sql_query(query, conn)

    if df.empty:
        df["status"] = pd.Series(dtype="object")
        return df

    # Vectorized status classification (avoids slow row-by-row Python apply)
    status = pd.Series("Active", index=df.index, dtype="object")
    status.loc[df["expiry_date"] <= soon_cutoff] = "Expiring Soon"
    status.loc[df["expiry_date"] < today_str] = "Expired"
    status.loc[df["quantity"] == 0] = "Out of Stock"
    df["status"] = status
    return df


def get_stock_valuation(inventory_df):
    if inventory_df.empty:
        return {
            "available_cost": 0.0,
            "available_mrp": 0.0,
            "expired_cost": 0.0,
            "expired_mrp": 0.0,
            "expiring_soon_cost": 0.0,
            "expiring_soon_mrp": 0.0,
        }

    avail_mask = inventory_df["status"].isin(["Active", "Expiring Soon"])
    expired_mask = inventory_df["status"] == "Expired"
    soon_mask = inventory_df["status"] == "Expiring Soon"

    return {
        "available_cost": round(float(inventory_df.loc[avail_mask, "stock_value"].sum()), 2),
        "available_mrp": round(float(inventory_df.loc[avail_mask, "mrp_value"].sum()), 2),
        "expired_cost": round(float(inventory_df.loc[expired_mask, "stock_value"].sum()), 2),
        "expired_mrp": round(float(inventory_df.loc[expired_mask, "mrp_value"].sum()), 2),
        "expiring_soon_cost": round(float(inventory_df.loc[soon_mask, "stock_value"].sum()), 2),
        "expiring_soon_mrp": round(float(inventory_df.loc[soon_mask, "mrp_value"].sum()), 2),
    }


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
        ORDER BY active_stock ASC, m.name COLLATE NOCASE ASC
    """
    with db_session(write=False) as conn:
        return pd.read_sql_query(query, conn, params=(today_str,))


def get_dispense_logs_df():
    query = """
        SELECT
            d.dispensed_at,
            d.receipt_id,
            m.name AS medicine_name,
            m.schedule,
            d.batch_number,
            d.quantity_dispensed,
            d.unit_mrp,
            d.line_total,
            d.patient_name,
            d.doctor_name,
            d.prescription_id
        FROM dispense_logs d
        JOIN medicines m ON d.medicine_id = m.id
        ORDER BY d.id DESC
    """
    with db_session(write=False) as conn:
        return pd.read_sql_query(query, conn)


def get_stock_adjustments_df():
    query = """
        SELECT
            adjusted_at,
            medicine_name,
            batch_number,
            adjustment_type,
            quantity_change,
            previous_quantity,
            new_quantity,
            reason
        FROM stock_adjustments
        ORDER BY id DESC
    """
    with db_session(write=False) as conn:
        return pd.read_sql_query(query, conn)
