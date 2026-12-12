import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
import database as db


class TestPharmacyInventoryDatabase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_path = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, "test_pharmacy.db")
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self._orig_path
        self._tmpdir.cleanup()

    def test_seed_data_and_valuation_math(self):
        inv = db.get_inventory_df(alert_days=60)
        self.assertEqual(len(inv), 7)
        val = db.get_stock_valuation(inv)
        self.assertEqual(val["available_cost"], 8336.0)
        self.assertEqual(val["available_mrp"], 12220.0)
        self.assertEqual(val["expired_cost"], 624.0)
        self.assertEqual(val["expired_mrp"], 864.0)
        self.assertEqual(val["expiring_soon_cost"], 2136.0)
        self.assertEqual(val["expiring_soon_mrp"], 3060.0)

    def test_indexes_created(self):
        with db.db_session(write=False) as conn:
            idx_names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
        self.assertIn("idx_batches_med_exp", idx_names)
        self.assertIn("idx_dispense_receipt", idx_names)
        self.assertIn("idx_adjustments_batch", idx_names)

    def test_case_insensitive_duplicate_medicine_prevention(self):
        ok, msg = db.add_medicine("dolo 650", "Paracetamol", "OTC", 20, "Strips")
        self.assertFalse(ok)
        self.assertIn("already exists", msg)

        meds = db.get_medicines()
        gly_id = int(meds.loc[meds["name"] == "Glycomet 500", "id"].iloc[0])
        ok2, msg2 = db.update_medicine(gly_id, "dolo 650", "Metformin", "Schedule H", 40, "Strips")
        self.assertFalse(ok2)
        self.assertIn("already exists", msg2)

    def test_validation_invalid_dates_schedule_and_foreign_key(self):
        ok, _ = db.add_medicine("ValidMed", "Gen", "InvalidSched", 10, "Strips")
        self.assertFalse(ok)

        ok, msg = db.add_batch(9999, "B-1", (date.today() + timedelta(days=90)).isoformat(), 10, 5.0, 10.0, "Sup", date.today().isoformat())
        self.assertFalse(ok)
        self.assertIn("does not exist", msg)

        meds = db.get_medicines()
        dolo_id = int(meds.loc[meds["name"] == "Dolo 650", "id"].iloc[0])
        ok, msg = db.add_batch(dolo_id, "B-BADDATE", "not-a-date", 10, 5.0, 10.0, "Sup", date.today().isoformat())
        self.assertFalse(ok)
        self.assertIn("Invalid Expiry Date", msg)

        ok, msg = db.add_batch(dolo_id, "B-ZERO", (date.today() + timedelta(days=90)).isoformat(), 0, 5.0, 10.0, "Sup", date.today().isoformat())
        self.assertFalse(ok)

    def test_fefo_multi_item_cart_atomicity_and_unique_receipts(self):
        meds = db.get_medicines()
        dolo_id = int(meds.loc[meds["name"] == "Dolo 650", "id"].iloc[0])
        gly_id = int(meds.loc[meds["name"] == "Glycomet 500", "id"].iloc[0])

        # 1. Missing Rx on scheduled cart rolls back entire transaction
        ok, _, rec = db.dispense_cart(
            [{"medicine_id": dolo_id, "quantity": 5}, {"medicine_id": gly_id, "quantity": 2}],
            patient_name="",
            doctor_name="",
            prescription_id="",
        )
        self.assertFalse(ok)
        self.assertIsNone(rec)
        inv = db.get_inventory_df()
        self.assertEqual(int(inv.loc[inv["batch_number"] == "DL-2025A", "quantity"].iloc[0]), 18)

        # 2. Stock shortage on second item rolls back first item too
        ok, _, rec = db.dispense_cart(
            [{"medicine_id": dolo_id, "quantity": 5}, {"medicine_id": gly_id, "quantity": 999}],
            patient_name="Rohan",
            doctor_name="Dr. Sen",
            prescription_id="RX-01",
        )
        self.assertFalse(ok)
        self.assertIsNone(rec)
        inv = db.get_inventory_df()
        self.assertEqual(int(inv.loc[inv["batch_number"] == "DL-2025A", "quantity"].iloc[0]), 18)

        # 3. Valid multi-item cart splits Dolo across two FEFO batches
        ok1, _, rec1 = db.dispense_cart(
            [{"medicine_id": dolo_id, "quantity": 20}, {"medicine_id": gly_id, "quantity": 3}],
            patient_name="Rohan Verma",
            doctor_name="Dr. A. Sen",
            prescription_id="RX-2026-09",
        )
        self.assertTrue(ok1)
        self.assertEqual(rec1["grand_total_mrp"], 812.0)
        self.assertEqual(rec1["total_units"], 23)
        self.assertEqual(len(rec1["items"]), 3)

        # 4. Immediate second checkout in same second must produce distinct receipt_id
        ok2, _, rec2 = db.dispense_cart([{"medicine_id": dolo_id, "quantity": 1}])
        self.assertTrue(ok2)
        self.assertNotEqual(rec1["receipt_id"], rec2["receipt_id"])

    def test_expired_stock_blocked_in_fefo_and_preview(self):
        meds = db.get_medicines()
        taxim_id = int(meds.loc[meds["name"] == "Taxim-O 200", "id"].iloc[0])
        inv = db.get_inventory_df()

        # Taxim has 8 expired (TX-404) + 30 active (TX-512); requesting 31 must fail
        ok_mem, avail_mem, _, _ = db.preview_fefo_from_df(inv, taxim_id, 31)
        ok_db, avail_db, _, _ = db.preview_fefo_allocation(taxim_id, 31)
        self.assertFalse(ok_mem)
        self.assertFalse(ok_db)
        self.assertEqual(avail_mem, 30)
        self.assertEqual(avail_db, 30)

        ok_disp, msg, _ = db.dispense_cart(
            [{"medicine_id": taxim_id, "quantity": 31}],
            patient_name="Test",
            doctor_name="Dr. X",
            prescription_id="RX-9",
        )
        self.assertFalse(ok_disp)
        self.assertIn("Insufficient non-expired stock", msg)

    def test_edit_medicine_edit_batch_and_stock_adjustments(self):
        meds = db.get_medicines()
        gly_id = int(meds.loc[meds["name"] == "Glycomet 500", "id"].iloc[0])

        ok, _ = db.update_medicine(gly_id, "Glycomet 500 SR", "Metformin 500mg SR", "Schedule H", 50, "Strips")
        self.assertTrue(ok)

        inv = db.get_inventory_df()
        gl_batch_id = int(inv.loc[inv["batch_number"] == "GL-778", "batch_id"].iloc[0])

        ok, _ = db.update_batch(
            gl_batch_id,
            "GL-778-CORR",
            (date.today() + timedelta(days=320)).isoformat(),
            70,
            28.0,
            45.0,
            "Apex Pharma Ltd",
            (date.today() - timedelta(days=15)).isoformat(),
        )
        self.assertTrue(ok)

        # Reject invalid adjustment type, blank reason, and over-deduction
        self.assertFalse(db.adjust_batch_stock(gl_batch_id, "UnknownType", 1, "Note")[0])
        self.assertFalse(db.adjust_batch_stock(gl_batch_id, "Damaged / Broken", 2, "  ")[0])
        self.assertFalse(db.adjust_batch_stock(gl_batch_id, "Damaged / Broken", 999, "Too many")[0])

        # Valid deduction and valid audit surplus
        self.assertTrue(db.adjust_batch_stock(gl_batch_id, "Damaged / Broken", 4, "Damaged blister pack")[0])
        self.assertTrue(db.adjust_batch_stock(gl_batch_id, "Audit Surplus (+)", 2, "Found 2 extra strips")[0])

        inv_after = db.get_inventory_df()
        self.assertEqual(int(inv_after.loc[inv_after["batch_id"] == gl_batch_id, "quantity"].iloc[0]), 68)
        adj_df = db.get_stock_adjustments_df()
        self.assertEqual(len(adj_df), 2)
        self.assertEqual(int(adj_df.iloc[0]["quantity_change"]), 2)
        self.assertEqual(int(adj_df.iloc[1]["quantity_change"]), -4)

    def test_legacy_v4_database_migration(self):
        legacy_path = os.path.join(self._tmpdir.name, "legacy_v4.db")
        with sqlite3.connect(legacy_path) as conn:
            conn.execute("""
                CREATE TABLE medicines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    generic_name TEXT NOT NULL,
                    schedule TEXT NOT NULL,
                    reorder_level INTEGER NOT NULL DEFAULT 20,
                    unit TEXT NOT NULL DEFAULT 'Strips'
                )
            """)
            conn.execute("""
                CREATE TABLE batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medicine_id INTEGER NOT NULL,
                    batch_number TEXT NOT NULL,
                    expiry_date TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    cost_price REAL NOT NULL,
                    mrp REAL NOT NULL,
                    supplier_name TEXT NOT NULL,
                    purchase_date TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE dispense_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medicine_id INTEGER NOT NULL,
                    batch_number TEXT NOT NULL,
                    quantity_dispensed INTEGER NOT NULL,
                    patient_name TEXT,
                    doctor_name TEXT,
                    prescription_id TEXT,
                    dispensed_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO medicines (name, generic_name, schedule, reorder_level, unit) "
                "VALUES ('LegacyMed', 'Gen', 'OTC', 10, 'Strips')"
            )
            conn.commit()

        db.DB_PATH = legacy_path
        db.init_db()

        with db.db_session(write=False) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(dispense_logs)").fetchall()}
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertTrue({"receipt_id", "unit_mrp", "line_total"}.issubset(cols))
        self.assertIn("stock_adjustments", tables)


if __name__ == "__main__":
    unittest.main()
