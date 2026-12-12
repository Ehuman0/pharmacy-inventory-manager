# Pharmacy Inventory Manager

A Python web application for pharmaceutical stock control built with **Streamlit**, **SQLite**, and **Pandas**. Designed around pharmacy operational standards including multi-item FEFO cart dispensing, billing receipts, stock adjustments, stock valuation, expiry quarantine verification, and Indian drug schedule compliance.

## Key Features
- **Multi-Item Dispense Cart & Billing Receipts (FEFO):** Add multiple medicines into a single prescription cart under one patient, doctor, and prescription ID; deduct all items via First-Expired, First-Out (FEFO) in one atomic SQLite transaction; enforce mandatory Rx details whenever any Schedule H, H1, or X drug is in the cart; calculate the total MRP bill; and download clean `.txt` or `.csv` receipts.
- **Edit & Stock Adjustment Controls:** Edit registered medicine details and low-stock reorder thresholds in **Add Medicine**, correct typos in existing batch entries in **Batch Inventory**, and log damaged, broken, expired, returned, or audited stock adjustments with mandatory reason notes tracked in a dedicated audit table.
- **Top Navigation Bar:** Dedicated top navigation bar with clear visual active-tab highlighting across Dashboard, Batch Inventory, Add Medicine, Log Stock Batch, Dispense (FEFO), Expiry Alerts, Reports, and Settings.
- **Settings Tab & 3-Mode Theme Switcher (Light, Dark & The Matrix):** Dedicated Settings tab with custom SVG theme symbols -- Sun (Light), Moon (Dark), and a Computer with a Lightning Bolt (The Matrix). *The Matrix* theme applies a green hacker console aesthetic with an animated scrolling green code backdrop, subtle CRT scanlines, monospace typography, and glowing phosphor-green accents.
- **Dashboard Valuation & Alerts:** Real-time KPIs displaying Available Stock Value (cost and MRP basis), Expired Stock Value, usable unit counts, and low-stock reorder alerts.
- **Refined Inventory Search & Scoped A-Z Sidebar:** Literal (regex-safe) search across brand names, generic names, batch numbers, and suppliers paired with an inline Filter panel (schedule, status, supplier, and sorting), plus an A-Z alphabetical sidebar index displayed exclusively on the Batch Inventory tab.
- **Dedicated Expiry Alerts Tab:** Direct numeric days input box for the expiry alert window and a full-inventory double-check search tool that clearly reports expired, expiring-soon, active, or out-of-stock status.
- **One-Click CSV Exports:** Export full inventory, expiry quarantine lists, prescription dispense logs, and stock adjustment audit logs.

## Tech Stack
- **Python 3.10+**
- **Streamlit** (Interactive web dashboard, caching & custom CSS theming)
- **SQLite3** (Indexed relational batch, dispense billing & adjustment audit database with WAL mode)
- **Pandas** (Vectorized status classification, reporting & CSV export)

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

## Run Automated Tests
```bash
python3 -m unittest discover -s tests -v
```

## License
This project is licensed under a **Non-Commercial Software License** -- see the [LICENSE](LICENSE) file for details. Commercial use is prohibited, and the software is provided "as is" without liability.
