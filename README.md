# Pharmacy Inventory Manager

A Python web application for pharmaceutical stock control built with **Streamlit**, **SQLite**, and **Pandas**. Designed around pharmacy operational standards including FEFO batch dispensing, expiry quarantine alerts, and Indian drug schedule compliance.

## Key Features
- **FEFO (First-Expired, First-Out) Dispensing:** Automatically deducts usable stock from the earliest-expiring non-expired batch and blocks dispensing of expired inventory.
- **Regulatory Schedule Enforcement:** Classifies drugs into `OTC`, `Schedule H`, `Schedule H1`, and `Schedule X`, enforcing mandatory patient, doctor, and prescription ID logging for scheduled drugs.
- **Expiry & Reorder Alerts:** Configurable expiry alert window (15–120 days) and per-medicine minimum reorder thresholds.
- **Supplier & Margin Tracking:** Records batch numbers, supplier invoices, cost price, MRP, and calculated profit margins.
- **One-Click CSV Exports:** Export full inventory, expiry quarantine lists, and prescription audit logs.

## Tech Stack
- **Python 3.10+**
- **Streamlit** (Interactive web dashboard)
- **SQLite3** (Relational batch & audit database)
- **Pandas** (Data reporting & CSV export)

## Run Locally

### macOS / Linux
```bash
git clone https://github.com/<your-username>/pharmacy-inventory-manager.git
cd pharmacy-inventory-manager
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

### Windows
```powershell
git clone https://github.com/<your-username>/pharmacy-inventory-manager.git
cd pharmacy-inventory-manager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## License
This project is licensed under a **Non-Commercial Software License** — see the [LICENSE](LICENSE) file for details. Commercial use is prohibited, and the software is provided "as is" without liability.
