import string
import urllib.parse
from datetime import date, timedelta
import pandas as pd
import streamlit as st
import database as db

# --- CONSTANTS ---
TABS = [
    ("Dashboard", 1.00),
    ("Batch Inventory", 1.35),
    ("Add Medicine", 1.15),
    ("Log Stock Batch", 1.35),
    ("Dispense (FEFO)", 1.35),
    ("Expiry Alerts", 1.18),
    ("Reports", 0.90),
    ("Settings", 0.95),
]

DEFAULT_SCHEDULES = list(db.VALID_SCHEDULES)
DEFAULT_STATUSES = ["Active", "Expiring Soon", "Expired"]
UNIT_OPTIONS = ["Strips", "Bottles", "Vials", "Tubes", "Boxes"]
ADJUSTMENT_TYPES = list(db.VALID_ADJUSTMENT_TYPES)

CURRENCY_COLS = {
    "cost_price",
    "mrp",
    "stock_value",
    "mrp_value",
    "unit_mrp",
    "line_total",
    "Est. MRP (INR)",
}
PERCENT_COLS = {"margin_pct"}


# --- CACHED INITIALIZATION & DATA ACCESS ---
@st.cache_resource
def ensure_database_initialized(db_path):
    db.init_db()
    return db_path


@st.cache_data(show_spinner=False)
def load_inventory_cached(db_version, alert_days, today_iso):
    return db.get_inventory_df(alert_days=alert_days)


@st.cache_data(show_spinner=False)
def load_medicines_cached(db_version):
    return db.get_medicines()


@st.cache_data(show_spinner=False)
def load_low_stock_cached(db_version, today_iso):
    return db.get_low_stock_df()


@st.cache_data(show_spinner=False)
def load_dispense_logs_cached(db_version):
    return db.get_dispense_logs_df()


@st.cache_data(show_spinner=False)
def load_adjustments_cached(db_version):
    return db.get_stock_adjustments_df()


def mark_db_mutated(success_msg=None):
    st.session_state.db_version += 1
    if success_msg:
        st.session_state.flash_success = success_msg


# --- SESSION STATE & CALLBACKS ---
def init_session_state():
    defaults = {
        "active_tab": "Dashboard",
        "app_theme": "Dark",
        "alert_window": 60,
        "selected_letter": "ALL",
        "inv_search_query": "",
        "inv_schedule_filter": list(DEFAULT_SCHEDULES),
        "inv_status_filter": list(DEFAULT_STATUSES),
        "inv_supplier_filter": [],
        "inv_sort_by": "Expiry Date (Earliest First)",
        "dispense_cart": [],
        "last_receipt": None,
        "flash_success": None,
        "db_version": 0,
        "checkout_rev": 0,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def switch_tab(tab_name):
    st.session_state.active_tab = tab_name


def set_theme(theme_name):
    st.session_state.app_theme = theme_name


def sync_alert_window():
    st.session_state.alert_window = int(st.session_state.expiry_window_input)


def select_alphabet(letter):
    st.session_state.selected_letter = letter
    st.session_state.active_tab = "Batch Inventory"


def select_sidebar_medicine(med_name):
    st.session_state.inv_search_query = med_name
    st.session_state.active_tab = "Batch Inventory"


def reset_inventory_filters():
    st.session_state.selected_letter = "ALL"
    st.session_state.inv_search_query = ""
    st.session_state.inv_schedule_filter = list(DEFAULT_SCHEDULES)
    st.session_state.inv_status_filter = list(DEFAULT_STATUSES)
    st.session_state.inv_supplier_filter = []
    st.session_state.inv_sort_by = "Expiry Date (Earliest First)"


def remove_cart_item(medicine_id):
    st.session_state.dispense_cart = [
        item for item in st.session_state.dispense_cart if int(item["medicine_id"]) != int(medicine_id)
    ]


def clear_dispense_cart():
    st.session_state.dispense_cart = []


def dismiss_last_receipt():
    st.session_state.last_receipt = None


def format_inr(amount):
    return f"INR {amount:,.2f}"


def parse_iso_date(date_str):
    try:
        return date.fromisoformat(str(date_str))
    except ValueError:
        return date.today()


# --- PURE FILTER / RECEIPT HELPERS (TESTABLE WITHOUT STREAMLIT RUNTIME) ---
def filter_inventory_df(
    inventory_df,
    selected_letter="ALL",
    schedules=None,
    statuses=None,
    suppliers=None,
    search_query="",
    sort_by="Expiry Date (Earliest First)",
):
    if inventory_df.empty:
        return inventory_df.copy()

    filtered = inventory_df.copy()

    if selected_letter and selected_letter != "ALL":
        filtered = filtered[
            filtered["medicine_name"].str.upper().str.startswith(selected_letter)
        ]

    if schedules is not None:
        filtered = filtered[filtered["schedule"].isin(schedules)]

    if statuses is not None:
        filtered = filtered[filtered["status"].isin(statuses)]

    if suppliers:
        filtered = filtered[filtered["supplier_name"].isin(suppliers)]

    q = (search_query or "").strip().lower()
    if q:
        mask = (
            filtered["medicine_name"].str.lower().str.contains(q, na=False, regex=False)
            | filtered["generic_name"].str.lower().str.contains(q, na=False, regex=False)
            | filtered["batch_number"].str.lower().str.contains(q, na=False, regex=False)
            | filtered["supplier_name"].str.lower().str.contains(q, na=False, regex=False)
        )
        filtered = filtered[mask]

    sort_map = {
        "Expiry Date (Earliest First)": ("expiry_date", True),
        "Medicine Name (A-Z)": ("medicine_name", True),
        "Medicine Name (Z-A)": ("medicine_name", False),
        "Quantity (Low to High)": ("quantity", True),
        "Quantity (High to Low)": ("quantity", False),
        "Stock Value (High to Low)": ("stock_value", False),
    }
    sort_col, ascending = sort_map.get(sort_by, ("expiry_date", True))
    return filtered.sort_values(by=sort_col, ascending=ascending)


def search_expiry_matches(inventory_df, query):
    """Find literal matches across all batches for accurate expiry double-check reporting."""
    q = (query or "").strip().lower()
    if not q or inventory_df.empty:
        return inventory_df.iloc[0:0]
    mask = (
        inventory_df["medicine_name"].str.lower().str.contains(q, na=False, regex=False)
        | inventory_df["generic_name"].str.lower().str.contains(q, na=False, regex=False)
        | inventory_df["batch_number"].str.lower().str.contains(q, na=False, regex=False)
    )
    return inventory_df[mask]


def build_receipt_text(receipt):
    lines = [
        "================================================================",
        "                  PHARMACY INVENTORY MANAGER                    ",
        "                 DISPENSING & MRP BILL RECEIPT                  ",
        "================================================================",
        f"Receipt ID      : {receipt['receipt_id']}",
        f"Date & Time     : {receipt['dispensed_at']}",
        f"Patient Name    : {receipt['patient_name']}",
        f"Prescribing Dr. : {receipt['doctor_name']}",
        f"Prescription ID : {receipt['prescription_id']}",
        "----------------------------------------------------------------",
        f"{'Medicine':<20} {'Batch':<10} {'Exp':<10} {'Qty':>4} {'MRP':>8} {'Total':>9}",
        "----------------------------------------------------------------",
    ]
    for item in receipt["items"]:
        med_label = str(item["medicine_name"])[:19]
        batch_label = str(item["batch_number"])[:9]
        lines.append(
            f"{med_label:<20} {batch_label:<10} {item['expiry_date']:<10} "
            f"{item['quantity']:>4} {item['unit_mrp']:>8.2f} {item['line_total']:>9.2f}"
        )
    lines.extend(
        [
            "----------------------------------------------------------------",
            f"Total Medicines : {receipt['medicine_count']}",
            f"Total Units     : {receipt['total_units']}",
            f"GRAND TOTAL MRP : INR {receipt['grand_total_mrp']:,.2f}",
            "================================================================",
            "Dispensed via FEFO (First-Expired, First-Out) protocol.",
            "Educational / Demonstration receipt -- not a tax invoice.",
        ]
    )
    return "\n".join(lines) + "\n"


def build_receipt_csv(receipt):
    rows = [
        {
            "receipt_id": receipt["receipt_id"],
            "dispensed_at": receipt["dispensed_at"],
            "patient_name": receipt["patient_name"],
            "doctor_name": receipt["doctor_name"],
            "prescription_id": receipt["prescription_id"],
            "medicine_name": item["medicine_name"],
            "generic_name": item["generic_name"],
            "schedule": item["schedule"],
            "batch_number": item["batch_number"],
            "expiry_date": item["expiry_date"],
            "quantity": item["quantity"],
            "unit": item["unit"],
            "unit_mrp_inr": item["unit_mrp"],
            "line_total_inr": item["line_total"],
        }
        for item in receipt["items"]
    ]
    return pd.DataFrame(rows).to_csv(index=False).encode("utf-8")


# --- SVG ICON HELPERS (ZERO EMOJIS) ---
def svg_data_uri(svg_markup):
    return "data:image/svg+xml," + urllib.parse.quote(svg_markup.strip())


def sun_svg_markup(color, size=18):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="4.5"/>'
        '<line x1="12" y1="2" x2="12" y2="4.5"/>'
        '<line x1="12" y1="19.5" x2="12" y2="22"/>'
        '<line x1="4.22" y1="4.22" x2="6" y2="6"/>'
        '<line x1="18" y1="18" x2="19.78" y2="19.78"/>'
        '<line x1="2" y1="12" x2="4.5" y2="12"/>'
        '<line x1="19.5" y1="12" x2="22" y2="12"/>'
        '<line x1="4.22" y1="19.78" x2="6" y2="18"/>'
        '<line x1="18" y1="6" x2="19.78" y2="4.22"/>'
        "</svg>"
    )


def moon_svg_markup(color, size=18):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
        "</svg>"
    )


def matrix_computer_bolt_svg_markup(color, size=19):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>'
        '<line x1="12" y1="17" x2="12" y2="21"/>'
        '<line x1="8" y1="21" x2="16" y2="21"/>'
        f'<polygon points="13.2 5.4 9.5 10.5 12.1 10.5 10.8 14.6 14.5 9.5 11.9 9.5 13.2 5.4" '
        f'fill="{color}" stroke="{color}" stroke-width="0.9"/>'
        "</svg>"
    )


def build_search_svg(color):
    return svg_data_uri(
        f"""
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24"
             fill="none" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="11" cy="11" r="8"/>
          <line x1="21" y1="21" x2="16.65" y2="16.65"/>
        </svg>
        """
    )


def build_matrix_code_overlay_svg():
    return svg_data_uri(
        """
        <svg xmlns="http://www.w3.org/2000/svg" width="520" height="420" viewBox="0 0 520 420">
          <g font-family="Courier New, monospace" font-size="11" fill="#00ff41">
            <text x="12" y="22" opacity="0.16">0x00FF41 :: INIT_FEFO_ENGINE(mode=STRICT) // 10110010</text>
            <text x="26" y="42" opacity="0.10">if (batch.expiry &lt; sys.date): quarantine(batch.id)</text>
            <text x="12" y="62" opacity="0.14">SELECT id, batch_no, qty FROM batches ORDER BY exp ASC;</text>
            <text x="34" y="82" opacity="0.09">01001101 01000001 01010100 01010010 01001001 01011000</text>
            <text x="16" y="104" opacity="0.15">[OK] KERNEL::PHARMA_INV_NODE_04 &gt;&gt; SYNC COMPLETE</text>
            <text x="42" y="124" opacity="0.10">for slot in range(0x00, 0xFF): verify_schedule(H1, X)</text>
            <text x="10" y="146" opacity="0.13">MEM_VAL: 0x7A9C :: ACTIVE_STOCK_CHECKSUM == VERIFIED</text>
            <text x="28" y="168" opacity="0.09">11010011 00101101 10011010 01100110 11100010 00011101</text>
            <text x="14" y="190" opacity="0.16">&gt; EXEC audit_stream --fefo --rx-lock --no-expired</text>
            <text x="38" y="212" opacity="0.10">while (remaining &gt; 0): deduct(min(rem, batch.qty))</text>
            <text x="18" y="234" opacity="0.14">0x4A2F :: TRACE_ROUTE // DISPENSE_LEDGER.COMMIT()</text>
            <text x="22" y="256" opacity="0.09">00110110 10101100 01110001 11001010 01010111 10010011</text>
            <text x="12" y="278" opacity="0.15">ALERT_WINDOW::SCAN(status IN ['EXPIRED', 'SOON'])</text>
            <text x="44" y="300" opacity="0.10">return {cost_basis: sum(q*c), mrp_basis: sum(q*m)}</text>
            <text x="16" y="322" opacity="0.14">SYS.CONSOLE // GREEN_PHOSPHOR_PROTOCOL :: ENGAGED</text>
            <text x="30" y="344" opacity="0.09">10100101 01101110 11010001 00111010 10001111 01000011</text>
            <text x="12" y="366" opacity="0.16">&gt; DAEMON_WATCHDOG: PRAGMA foreign_keys = ON; [ALIVE]</text>
            <text x="36" y="388" opacity="0.10">0x9F11 :: INDEX_ALPHA[A..Z] -&gt; POINTER_LOCKED</text>
            <text x="18" y="410" opacity="0.13">01110000 01101000 01100001 01110010 01101101 01100001</text>
          </g>
        </svg>
        """
    )


# --- CACHED THEME CSS ENGINE (LIGHT, DARK, THE MATRIX) ---
@st.cache_data(show_spinner=False)
def build_theme_css(theme_name, show_sidebar):
    is_light = theme_name == "Light"
    is_dark = theme_name == "Dark"
    is_matrix = theme_name == "The Matrix"

    if is_light:
        bg_main = "#f8fafc"
        bg_sidebar = "#ffffff"
        bg_surface = "#ffffff"
        bg_nav = "#eef2f6"
        bg_input = "#ffffff"
        text_primary = "#0f172a"
        text_secondary = "#475569"
        accent = "#0284c7"
        accent_hover = "#0369a1"
        accent_text = "#ffffff"
        border_color = "#cbd5e1"
        btn_bg = "#ffffff"
        btn_text = "#0f172a"
        btn_hover_bg = "#e2e8f0"
        font_family = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
        search_icon_color = "#475569"
        extra_css = ""
    elif is_dark:
        bg_main = "#0e1117"
        bg_sidebar = "#161b22"
        bg_surface = "#161b22"
        bg_nav = "#161b22"
        bg_input = "#0d1117"
        text_primary = "#f1f5f9"
        text_secondary = "#94a3b8"
        accent = "#2563eb"
        accent_hover = "#1d4ed8"
        accent_text = "#ffffff"
        border_color = "#30363d"
        btn_bg = "#21262d"
        btn_text = "#e2e8f0"
        btn_hover_bg = "#30363d"
        font_family = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
        search_icon_color = "#94a3b8"
        extra_css = ""
    else:
        bg_main = "#020904"
        bg_sidebar = "rgba(2, 13, 6, 0.96)"
        bg_surface = "rgba(3, 18, 8, 0.90)"
        bg_nav = "rgba(2, 20, 9, 0.92)"
        bg_input = "#031108"
        text_primary = "#b8ffc8"
        text_secondary = "#4ade80"
        accent = "#00ff41"
        accent_hover = "#22ff5e"
        accent_text = "#021406"
        border_color = "rgba(0, 255, 65, 0.36)"
        btn_bg = "rgba(3, 22, 10, 0.92)"
        btn_text = "#7dff9e"
        btn_hover_bg = "rgba(0, 255, 65, 0.16)"
        font_family = "'JetBrains Mono', 'Fira Code', 'SF Mono', 'Consolas', 'Courier New', monospace"
        search_icon_color = "#00ff41"
        code_overlay_uri = build_matrix_code_overlay_svg()
        extra_css = f"""
            @keyframes matrixCodeScroll {{
                0% {{ background-position: 0 0, 0 0, 0 0; }}
                100% {{ background-position: 0 420px, 0 0, 0 0; }}
            }}
            @keyframes matrixCursorBlink {{
                0%, 49% {{ opacity: 1; }}
                50%, 100% {{ opacity: 0; }}
            }}
            [data-testid="stAppViewContainer"] {{
                background-color: #020904 !important;
                background-image:
                    url("{code_overlay_uri}"),
                    repeating-linear-gradient(
                        0deg,
                        rgba(0, 255, 65, 0.03) 0px,
                        rgba(0, 255, 65, 0.03) 1px,
                        transparent 1px,
                        transparent 3px
                    ),
                    radial-gradient(circle at 50% 18%, rgba(0, 255, 65, 0.10), rgba(2, 9, 4, 0.96) 72%) !important;
                background-repeat: repeat, repeat, no-repeat !important;
                animation: matrixCodeScroll 24s linear infinite !important;
            }}
            h1, h2, h3 {{
                color: #00ff41 !important;
                text-shadow: 0 0 10px rgba(0, 255, 65, 0.45) !important;
                letter-spacing: 0.03em;
            }}
            [data-testid="stMetric"] {{
                background-color: rgba(2, 18, 8, 0.90) !important;
                border: 1px solid rgba(0, 255, 65, 0.42) !important;
                box-shadow: 0 0 14px rgba(0, 255, 65, 0.10), inset 0 0 18px rgba(0, 255, 65, 0.04) !important;
            }}
            [data-testid="stMetricValue"] {{
                color: #00ff41 !important;
                text-shadow: 0 0 8px rgba(0, 255, 65, 0.40) !important;
            }}
            [data-testid="stDataFrame"],
            [data-testid="stForm"],
            [data-testid="stExpander"] {{
                background-color: rgba(2, 16, 7, 0.90) !important;
                border: 1px solid rgba(0, 255, 65, 0.36) !important;
                border-radius: 10px !important;
                box-shadow: 0 0 14px rgba(0, 255, 65, 0.08) !important;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-anchor) {{
                box-shadow: 0 0 18px rgba(0, 255, 65, 0.14) !important;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-anchor) button[kind="primary"] {{
                background-color: rgba(0, 255, 65, 0.20) !important;
                color: #e6ffec !important;
                border: 1px solid #00ff41 !important;
                border-bottom: 3px solid #00ff41 !important;
                box-shadow: 0 0 14px rgba(0, 255, 65, 0.38) !important;
                text-shadow: 0 0 6px rgba(0, 255, 65, 0.65) !important;
            }}
            .matrix-status-bar {{
                display: inline-flex;
                align-items: center;
                gap: 8px;
                padding: 4px 12px;
                margin-top: -0.25rem;
                margin-bottom: 0.75rem;
                border: 1px solid rgba(0, 255, 65, 0.45);
                border-radius: 6px;
                background: rgba(0, 255, 65, 0.08);
                color: #00ff41;
                font-size: 0.78rem;
                letter-spacing: 0.06em;
                text-shadow: 0 0 6px rgba(0, 255, 65, 0.45);
            }}
            .matrix-cursor {{
                display: inline-block;
                width: 8px;
                height: 13px;
                background: #00ff41;
                box-shadow: 0 0 6px #00ff41;
                animation: matrixCursorBlink 1s steps(2, start) infinite;
            }}
        """

    sidebar_visibility_css = (
        ""
        if show_sidebar
        else """
            section[data-testid="stSidebar"],
            div[data-testid="collapsedControl"],
            div[data-testid="stSidebarCollapsedControl"] {
                display: none !important;
            }
        """
    )

    sun_btn_color = accent_text if is_light else ("#00ff41" if is_matrix else "#e2e8f0")
    moon_btn_color = accent_text if is_dark else ("#00ff41" if is_matrix else "#334155")
    matrix_btn_color = "#021406" if is_matrix else ("#0284c7" if is_light else "#22c55e")

    sun_uri = svg_data_uri(sun_svg_markup(sun_btn_color, size=16))
    moon_uri = svg_data_uri(moon_svg_markup(moon_btn_color, size=16))
    matrix_uri = svg_data_uri(matrix_computer_bolt_svg_markup(matrix_btn_color, size=17))
    search_uri = build_search_svg(search_icon_color)

    return f"""
        <style>
            html, body, [data-testid="stAppViewContainer"], [data-testid="stSidebar"],
            .stMarkdown, .stTextInput, .stNumberInput, .stSelectbox, .stMultiSelect,
            .stButton button, [data-testid="stMetric"] {{
                font-family: {font_family} !important;
            }}

            [data-testid="stAppViewContainer"] {{
                background-color: {bg_main} !important;
                color: {text_primary} !important;
            }}

            [data-testid="stHeader"] {{
                background-color: transparent !important;
            }}

            [data-testid="stSidebar"] {{
                background-color: {bg_sidebar} !important;
                border-right: 1px solid {border_color} !important;
            }}

            [data-testid="stSidebar"] * {{
                color: {text_primary};
            }}

            h1, h2, h3, h4, label, p, span {{
                color: {text_primary};
            }}

            [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * {{
                color: {text_secondary} !important;
            }}

            [data-testid="stMetric"] {{
                background-color: {bg_surface};
                border: 1px solid {border_color};
                border-radius: 10px;
                padding: 0.85rem 1rem;
            }}
            [data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {{
                color: {text_secondary} !important;
            }}
            [data-testid="stMetricValue"] {{
                color: {text_primary} !important;
            }}

            .stButton button, .stDownloadButton button, [data-testid="stFormSubmitButton"] button,
            [data-testid="stPopover"] > button {{
                background-color: {btn_bg} !important;
                color: {btn_text} !important;
                border: 1px solid {border_color} !important;
                border-radius: 8px !important;
                transition: all 0.15s ease-in-out !important;
            }}
            .stButton button:hover, .stDownloadButton button:hover, [data-testid="stFormSubmitButton"] button:hover,
            [data-testid="stPopover"] > button:hover {{
                background-color: {btn_hover_bg} !important;
                border-color: {accent} !important;
            }}
            .stButton button[kind="primary"], [data-testid="stFormSubmitButton"] button[kind="primary"] {{
                background-color: {accent} !important;
                color: {accent_text} !important;
                border: 1px solid {accent} !important;
            }}
            .stButton button[kind="primary"] *, [data-testid="stFormSubmitButton"] button[kind="primary"] * {{
                color: {accent_text} !important;
            }}
            .stButton button[kind="primary"]:hover, [data-testid="stFormSubmitButton"] button[kind="primary"]:hover {{
                background-color: {accent_hover} !important;
            }}

            input, textarea, [data-baseweb="input"], [data-baseweb="select"] > div {{
                background-color: {bg_input} !important;
                color: {text_primary} !important;
                border-color: {border_color} !important;
            }}
            [data-baseweb="popover"] > div, [data-testid="stPopoverBody"] {{
                background-color: {bg_surface} !important;
                border: 1px solid {border_color} !important;
                color: {text_primary} !important;
            }}
            [data-testid="stForm"], [data-testid="stExpander"] {{
                background-color: {bg_surface};
                border: 1px solid {border_color};
                border-radius: 10px;
            }}
            [data-testid="stForm"] {{
                padding: 1rem;
            }}

            div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-anchor) {{
                background-color: {bg_nav} !important;
                border: 1px solid {border_color} !important;
                border-radius: 12px !important;
                padding: 0.50rem 0.65rem 0.55rem 0.65rem !important;
                margin-bottom: 1.15rem !important;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-anchor) button {{
                border-radius: 8px !important;
                font-weight: 600 !important;
                font-size: 0.82rem !important;
                padding: 0.45rem 0.35rem !important;
                white-space: nowrap !important;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-anchor) button[kind="primary"] {{
                box-shadow: 0 2px 8px rgba(0, 0, 0, 0.20) !important;
                border-bottom: 3px solid {accent_text} !important;
            }}

            .theme-card-header {{
                display: flex;
                align-items: center;
                justify-content: space-between;
                margin-bottom: 0.45rem;
            }}
            .theme-card-title {{
                display: inline-flex;
                align-items: center;
                gap: 10px;
                font-size: 1.05rem;
                font-weight: 700;
                color: {text_primary};
            }}
            .theme-active-badge {{
                font-size: 0.72rem;
                font-weight: 700;
                text-transform: uppercase;
                letter-spacing: 0.05em;
                padding: 2px 8px;
                border-radius: 999px;
                background-color: {accent};
                color: {accent_text};
            }}
            .theme-card-desc {{
                font-size: 0.86rem;
                color: {text_secondary};
                min-height: 2.7rem;
                margin-bottom: 0.75rem;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.theme-card-active) {{
                background-color: {bg_surface} !important;
                border: 2px solid {accent} !important;
                border-radius: 12px !important;
                padding: 0.9rem 1rem !important;
            }}
            div[data-testid="stVerticalBlockBorderWrapper"]:has(.theme-card-inactive) {{
                background-color: {bg_surface} !important;
                border: 1px solid {border_color} !important;
                border-radius: 12px !important;
                padding: 0.9rem 1rem !important;
            }}

            div[data-testid="stElementContainer"]:has(.theme-icon-sun) + div button,
            div.element-container:has(.theme-icon-sun) + div button {{
                background-image: url("{sun_uri}") !important;
                background-repeat: no-repeat !important;
                background-position: 14px center !important;
                background-size: 16px 16px !important;
                padding-left: 34px !important;
                font-weight: 600 !important;
            }}
            div[data-testid="stElementContainer"]:has(.theme-icon-moon) + div button,
            div.element-container:has(.theme-icon-moon) + div button {{
                background-image: url("{moon_uri}") !important;
                background-repeat: no-repeat !important;
                background-position: 14px center !important;
                background-size: 16px 16px !important;
                padding-left: 34px !important;
                font-weight: 600 !important;
            }}
            div[data-testid="stElementContainer"]:has(.theme-icon-matrix) + div button,
            div.element-container:has(.theme-icon-matrix) + div button {{
                background-image: url("{matrix_uri}") !important;
                background-repeat: no-repeat !important;
                background-position: 14px center !important;
                background-size: 17px 17px !important;
                padding-left: 35px !important;
                font-weight: 600 !important;
            }}

            div[data-testid="stElementContainer"]:has(.search-box-anchor) + div input[type="text"],
            div.element-container:has(.search-box-anchor) + div input[type="text"] {{
                background-image: url("{search_uri}") !important;
                background-repeat: no-repeat !important;
                background-position: 12px center !important;
                background-size: 16px 16px !important;
                padding-left: 38px !important;
            }}

            section[data-testid="stSidebar"] button {{
                padding: 0.25rem 0.2rem !important;
                font-size: 0.82rem !important;
                min-height: 2rem !important;
            }}

            {sidebar_visibility_css}
            {extra_css}
        </style>
    """


def style_dataframe_for_theme(df, theme):
    """Apply clean numeric formatting and theme colors without 6-decimal float artifacts."""
    fmt = {}
    for col in df.columns:
        if col in CURRENCY_COLS:
            fmt[col] = "{:,.2f}"
        elif col in PERCENT_COLS:
            fmt[col] = "{:.1f}%"

    if theme == "The Matrix":
        props = {"background-color": "#041208", "color": "#9effb5", "border-color": "#0f3d1e"}
    elif theme == "Light":
        props = {"background-color": "#ffffff", "color": "#0f172a"}
    else:
        props = {"background-color": "#111827", "color": "#e2e8f0"}

    styler = df.style.set_properties(**props)
    if fmt:
        styler = styler.format(fmt, na_rep="-")
    return styler


def render_dataframe(df):
    if df.empty:
        st.dataframe(df, use_container_width=True, hide_index=True)
        return
    try:
        st.dataframe(
            style_dataframe_for_theme(df, st.session_state.app_theme),
            use_container_width=True,
            hide_index=True,
        )
    except Exception:
        st.dataframe(df, use_container_width=True, hide_index=True)


# --- MODULAR TAB RENDERERS ---
def render_dashboard_tab(inventory_df, valuation, low_stock_df):
    active_units = (
        int(inventory_df.loc[inventory_df["status"].isin(["Active", "Expiring Soon"]), "quantity"].sum())
        if not inventory_df.empty
        else 0
    )
    expiring_batches = inventory_df[inventory_df["status"] == "Expiring Soon"]
    expired_batches = inventory_df[inventory_df["status"] == "Expired"]

    st.subheader("Stock Valuation Overview")
    v1, v2, v3 = st.columns(3)
    v1.metric(
        "Available Stock Value (Cost)",
        format_inr(valuation["available_cost"]),
        delta=f"MRP Value: {format_inr(valuation['available_mrp'])}",
        delta_color="off",
    )
    v2.metric(
        "Expired Stock Value (Cost)",
        format_inr(valuation["expired_cost"]),
        delta=f"MRP Value: {format_inr(valuation['expired_mrp'])}",
        delta_color="inverse" if valuation["expired_cost"] > 0 else "off",
    )
    v3.metric(
        f"Expiring Within {st.session_state.alert_window}d Value",
        format_inr(valuation["expiring_soon_cost"]),
        delta=f"MRP Value: {format_inr(valuation['expiring_soon_mrp'])}",
        delta_color="off",
    )

    st.subheader("Operational Metrics")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Usable Stock Units", active_units)
    m2.metric("Low-Stock Medicines", len(low_stock_df))
    m3.metric(f"Expiring Within {st.session_state.alert_window} Days", len(expiring_batches))
    m4.metric("Expired Batches (Quarantine)", len(expired_batches))

    st.divider()
    col_left, col_right = st.columns(2)

    with col_left:
        st.subheader("Low-Stock Reorder Alerts")
        if low_stock_df.empty:
            st.success("All medicines are above reorder thresholds.")
        else:
            render_dataframe(low_stock_df)

    with col_right:
        st.subheader("Expiry & Quarantine Snapshot")
        alerts_df = inventory_df[inventory_df["status"].isin(["Expired", "Expiring Soon"])]
        if alerts_df.empty:
            st.success("No expired or soon-to-expire batches.")
        else:
            render_dataframe(
                alerts_df[["medicine_name", "batch_number", "expiry_date", "quantity", "stock_value", "status"]]
            )
            st.button(
                "Open Full Expiry Alerts Tab",
                key="dash_to_expiry",
                on_click=switch_tab,
                args=("Expiry Alerts",),
            )


def render_inventory_sidebar(medicines_df):
    with st.sidebar:
        st.subheader("Inventory A-Z Index")
        st.caption("Select a starting letter to filter medicines in Batch Inventory.")

        med_names = sorted(medicines_df["name"].tolist(), key=str.lower) if not medicines_df.empty else []
        available_letters = {name[0].upper() for name in med_names if name and name[0].isalpha()}

        # Auto-recover if a previously selected letter no longer has medicines after rename
        if st.session_state.selected_letter != "ALL" and st.session_state.selected_letter not in available_letters:
            st.session_state.selected_letter = "ALL"

        st.button(
            f"All Medicines ({len(med_names)})",
            key="alpha_btn_ALL",
            type="primary" if st.session_state.selected_letter == "ALL" else "secondary",
            use_container_width=True,
            on_click=select_alphabet,
            args=("ALL",),
        )

        alphabet = list(string.ascii_uppercase)
        cols_per_row = 5
        for row_start in range(0, len(alphabet), cols_per_row):
            row_letters = alphabet[row_start : row_start + cols_per_row]
            cols = st.columns(cols_per_row)
            for col, letter in zip(cols, row_letters):
                has_items = letter in available_letters
                is_selected = st.session_state.selected_letter == letter
                col.button(
                    letter,
                    key=f"alpha_btn_{letter}",
                    type="primary" if is_selected else "secondary",
                    disabled=not has_items,
                    use_container_width=True,
                    on_click=select_alphabet,
                    args=(letter,),
                )

        st.divider()
        if st.session_state.selected_letter == "ALL":
            st.markdown("**Medicines by Letter**")
            if not available_letters:
                st.caption("No medicines registered yet.")
            else:
                for letter in sorted(available_letters):
                    letter_meds = [m for m in med_names if m[0].upper() == letter]
                    st.markdown(f"**{letter}** ({len(letter_meds)}): {', '.join(letter_meds)}")
        else:
            chosen_letter = st.session_state.selected_letter
            letter_meds = [m for m in med_names if m[0].upper() == chosen_letter]
            st.markdown(f"**Starting with '{chosen_letter}' ({len(letter_meds)})**")
            for med in letter_meds:
                st.button(
                    med,
                    key=f"sidebar_med_{med}",
                    use_container_width=True,
                    on_click=select_sidebar_medicine,
                    args=(med,),
                )


def render_batch_inventory_tab(inventory_df, medicines_df):
    render_inventory_sidebar(medicines_df)

    st.subheader("Current Batch Inventory")

    all_suppliers = (
        sorted(inventory_df["supplier_name"].dropna().unique().tolist())
        if not inventory_df.empty
        else []
    )
    # Prevent StreamlitAPIException if a selected supplier was renamed/removed
    st.session_state.inv_supplier_filter = [
        s for s in st.session_state.inv_supplier_filter if s in all_suppliers
    ]

    search_col, filter_col, reset_col = st.columns([5.2, 1.4, 1.1])

    with search_col:
        st.markdown('<span class="search-box-anchor"></span>', unsafe_allow_html=True)
        search_query = st.text_input(
            "Search Inventory",
            key="inv_search_query",
            placeholder="Search by brand name, generic name, batch number, or supplier...",
            label_visibility="collapsed",
        )

    active_filter_count = 0
    if set(st.session_state.inv_schedule_filter) != set(DEFAULT_SCHEDULES):
        active_filter_count += 1
    if set(st.session_state.inv_status_filter) != set(DEFAULT_STATUSES):
        active_filter_count += 1
    if st.session_state.inv_supplier_filter:
        active_filter_count += 1
    if st.session_state.inv_sort_by != "Expiry Date (Earliest First)":
        active_filter_count += 1

    filter_btn_label = f"Filters ({active_filter_count})" if active_filter_count > 0 else "Filters"

    with filter_col:
        with st.popover(filter_btn_label, use_container_width=True):
            st.markdown("**Filter & Sort Inventory**")
            st.multiselect(
                "Regulatory Schedule",
                options=DEFAULT_SCHEDULES,
                key="inv_schedule_filter",
            )
            st.multiselect(
                "Batch Status",
                options=["Active", "Expiring Soon", "Expired", "Out of Stock"],
                key="inv_status_filter",
            )
            st.multiselect(
                "Supplier (leave empty for all)",
                options=all_suppliers,
                key="inv_supplier_filter",
            )
            st.selectbox(
                "Sort By",
                options=[
                    "Expiry Date (Earliest First)",
                    "Medicine Name (A-Z)",
                    "Medicine Name (Z-A)",
                    "Quantity (Low to High)",
                    "Quantity (High to Low)",
                    "Stock Value (High to Low)",
                ],
                key="inv_sort_by",
            )

    with reset_col:
        st.button(
            "Reset",
            key="reset_inv_filters",
            use_container_width=True,
            on_click=reset_inventory_filters,
        )

    context_parts = []
    if st.session_state.selected_letter != "ALL":
        context_parts.append(f"Alphabet: **{st.session_state.selected_letter}**")
    if search_query.strip():
        context_parts.append(f"Search: **{search_query.strip()}**")
    if st.session_state.inv_supplier_filter:
        context_parts.append(f"Suppliers: **{', '.join(st.session_state.inv_supplier_filter)}**")
    if context_parts:
        st.caption("Active view: " + " | ".join(context_parts))

    if inventory_df.empty:
        st.info("No batch records found. Use the 'Log Stock Batch' tab to add stock.")
        return

    filtered = filter_inventory_df(
        inventory_df,
        selected_letter=st.session_state.selected_letter,
        schedules=st.session_state.inv_schedule_filter,
        statuses=st.session_state.inv_status_filter,
        suppliers=st.session_state.inv_supplier_filter,
        search_query=search_query,
        sort_by=st.session_state.inv_sort_by,
    )

    if filtered.empty:
        st.warning("No inventory batches match your current search and filter criteria.")
    else:
        st.caption(
            f"Showing **{len(filtered)}** batch(es) | "
            f"Filtered Stock Value (Cost): **{format_inr(filtered['stock_value'].sum())}**"
        )
        display_cols = [c for c in filtered.columns if c not in ("batch_id", "medicine_id")]
        render_dataframe(filtered[display_cols])

    # --- EDIT BATCH & STOCK ADJUSTMENT CONTROLS ---
    st.divider()
    st.subheader("Edit Batch & Stock Adjustment Controls")
    st.caption("Correct typos in batch records or log damaged, broken, returned, or audited stock with a reason note.")

    batch_rows_by_id = {int(row["batch_id"]): row for _, row in inventory_df.iterrows()}
    batch_ids = list(batch_rows_by_id.keys())
    rev = st.session_state.db_version

    def format_batch_option(bid):
        r = batch_rows_by_id[bid]
        return (
            f"{r['medicine_name']} | Batch {r['batch_number']} | "
            f"Qty: {r['quantity']} {r['unit']} | Exp: {r['expiry_date']} ({r['status']})"
        )

    edit_col, adj_col = st.columns(2)

    with edit_col:
        with st.expander("Edit Batch Entry (Correct Typos / Details)", expanded=False):
            bid = st.selectbox(
                "Select Batch to Edit",
                options=batch_ids,
                format_func=format_batch_option,
                key="select_batch_to_edit",
            )
            b_row = batch_rows_by_id[bid]

            # Include db_version (rev) in keys so fields always reflect latest DB state
            with st.form(f"edit_batch_form_{bid}_{rev}"):
                ed_batch_no = st.text_input(
                    "Batch Number",
                    value=str(b_row["batch_number"]),
                    key=f"ed_batch_no_{bid}_{rev}",
                )
                ed_expiry = st.date_input(
                    "Expiry Date",
                    value=parse_iso_date(b_row["expiry_date"]),
                    key=f"ed_expiry_{bid}_{rev}",
                )
                ed_qty = st.number_input(
                    f"Quantity ({b_row['unit']})",
                    min_value=0,
                    value=int(b_row["quantity"]),
                    step=1,
                    key=f"ed_qty_{bid}_{rev}",
                )
                c_price_col, mrp_col = st.columns(2)
                ed_cost = c_price_col.number_input(
                    "Cost Price (INR)",
                    min_value=0.0,
                    value=float(b_row["cost_price"]),
                    step=1.0,
                    key=f"ed_cost_{bid}_{rev}",
                )
                ed_mrp = mrp_col.number_input(
                    "MRP (INR)",
                    min_value=0.0,
                    value=float(b_row["mrp"]),
                    step=1.0,
                    key=f"ed_mrp_{bid}_{rev}",
                )
                ed_supplier = st.text_input(
                    "Supplier Name",
                    value=str(b_row["supplier_name"]),
                    key=f"ed_supplier_{bid}_{rev}",
                )
                ed_purchase = st.date_input(
                    "Purchase Date",
                    value=parse_iso_date(b_row["purchase_date"]),
                    key=f"ed_purchase_{bid}_{rev}",
                )
                save_batch_btn = st.form_submit_button("Save Batch Changes", type="primary")

                if save_batch_btn:
                    ok, msg = db.update_batch(
                        bid,
                        ed_batch_no,
                        ed_expiry.isoformat(),
                        ed_qty,
                        ed_cost,
                        ed_mrp,
                        ed_supplier,
                        ed_purchase.isoformat(),
                    )
                    if ok:
                        mark_db_mutated(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    with adj_col:
        with st.expander("Log Stock Adjustment (Damaged / Broken / Return)", expanded=False):
            aid = st.selectbox(
                "Select Batch to Adjust",
                options=batch_ids,
                format_func=format_batch_option,
                key="select_batch_to_adjust",
            )
            a_row = batch_rows_by_id[aid]
            curr_qty = int(a_row["quantity"])

            st.caption(
                f"Selected: **{a_row['medicine_name']}** | Batch **{a_row['batch_number']}** | "
                f"Current Stock: **{curr_qty} {a_row['unit']}**"
            )

            with st.form(f"stock_adjust_form_{aid}_{rev}", clear_on_submit=True):
                adj_type = st.selectbox(
                    "Adjustment Type",
                    ADJUSTMENT_TYPES,
                    key=f"adj_type_{aid}_{rev}",
                )
                adj_qty = st.number_input(
                    f"Adjustment Quantity ({a_row['unit']})",
                    min_value=1,
                    value=1,
                    step=1,
                    key=f"adj_qty_{aid}_{rev}",
                )
                adj_reason = st.text_area(
                    "Reason Note *",
                    placeholder="e.g., 3 strips broken during shelf restocking, or returned expired pack to supplier...",
                    height=90,
                    key=f"adj_reason_{aid}_{rev}",
                )
                submit_adj = st.form_submit_button("Record Stock Adjustment", type="primary")

                if submit_adj:
                    ok, msg = db.adjust_batch_stock(aid, adj_type, adj_qty, adj_reason)
                    if ok:
                        mark_db_mutated(msg)
                        st.rerun()
                    else:
                        st.error(msg)


def render_add_medicine_tab(medicines_df):
    st.subheader("Medicine Catalog Management")
    st.caption("Register new medicines or edit existing medicine details and low-stock reorder thresholds.")

    form_col, catalog_col = st.columns([1.1, 1.4])
    rev = st.session_state.db_version

    with form_col:
        st.markdown("**Register New Medicine**")
        with st.form("add_medicine_form", clear_on_submit=True):
            med_name = st.text_input("Brand Name", placeholder="e.g., Azithral 500")
            generic_name = st.text_input("Generic Name", placeholder="e.g., Azithromycin 500mg")
            schedule = st.selectbox("Regulatory Schedule", DEFAULT_SCHEDULES)
            reorder_level = st.number_input("Low-Stock Reorder Threshold", min_value=1, value=20)
            unit = st.selectbox("Unit", UNIT_OPTIONS)
            submitted_med = st.form_submit_button("Save Medicine", type="primary")

            if submitted_med:
                ok, msg = db.add_medicine(med_name, generic_name, schedule, reorder_level, unit)
                if ok:
                    mark_db_mutated(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if not medicines_df.empty:
            st.divider()
            with st.expander("Edit Existing Medicine / Reorder Threshold", expanded=False):
                med_rows_by_id = {int(row["id"]): row for _, row in medicines_df.iterrows()}
                med_ids = list(med_rows_by_id.keys())

                def format_med_option(mid_opt):
                    r = med_rows_by_id[mid_opt]
                    return f"{r['name']} ({r['schedule']} | Reorder: {r['reorder_level']} {r['unit']})"

                mid = st.selectbox(
                    "Select Medicine to Edit",
                    options=med_ids,
                    format_func=format_med_option,
                    key="select_med_to_edit",
                )
                m_row = med_rows_by_id[mid]

                sched_idx = (
                    DEFAULT_SCHEDULES.index(m_row["schedule"])
                    if m_row["schedule"] in DEFAULT_SCHEDULES
                    else 0
                )
                unit_choices = list(UNIT_OPTIONS)
                if m_row["unit"] not in unit_choices:
                    unit_choices.append(m_row["unit"])
                unit_idx = unit_choices.index(m_row["unit"])

                with st.form(f"edit_medicine_form_{mid}_{rev}"):
                    ed_med_name = st.text_input(
                        "Brand Name",
                        value=str(m_row["name"]),
                        key=f"ed_med_name_{mid}_{rev}",
                    )
                    ed_generic = st.text_input(
                        "Generic Name",
                        value=str(m_row["generic_name"]),
                        key=f"ed_generic_{mid}_{rev}",
                    )
                    ed_schedule = st.selectbox(
                        "Regulatory Schedule",
                        DEFAULT_SCHEDULES,
                        index=sched_idx,
                        key=f"ed_sched_{mid}_{rev}",
                    )
                    ed_reorder = st.number_input(
                        "Low-Stock Reorder Threshold",
                        min_value=1,
                        value=int(m_row["reorder_level"]),
                        step=1,
                        key=f"ed_reorder_{mid}_{rev}",
                    )
                    ed_unit = st.selectbox(
                        "Unit",
                        unit_choices,
                        index=unit_idx,
                        key=f"ed_unit_{mid}_{rev}",
                    )
                    submit_med_edit = st.form_submit_button("Update Medicine", type="primary")

                    if submit_med_edit:
                        ok, msg = db.update_medicine(
                            mid,
                            ed_med_name,
                            ed_generic,
                            ed_schedule,
                            ed_reorder,
                            ed_unit,
                        )
                        if ok:
                            mark_db_mutated(msg)
                            st.rerun()
                        else:
                            st.error(msg)

    with catalog_col:
        st.markdown("**Registered Medicine Catalog**")
        if medicines_df.empty:
            st.info("No medicines registered yet.")
        else:
            render_dataframe(medicines_df.drop(columns=["id"]))


def render_log_batch_tab(inventory_df, medicines_df):
    st.subheader("Log Incoming Stock Batch")
    st.caption("Record a new supplier batch with expiry date, cost price, and MRP.")

    if medicines_df.empty:
        st.info("Register a medicine first in the 'Add Medicine' tab before logging batches.")
        return

    form_col, recent_col = st.columns([1.1, 1.4])
    med_rows_by_id = {int(row["id"]): row for _, row in medicines_df.iterrows()}
    med_ids = list(med_rows_by_id.keys())

    with form_col:
        with st.form("add_batch_form", clear_on_submit=True):
            selected_med_id = st.selectbox(
                "Select Medicine",
                options=med_ids,
                format_func=lambda mid: f"{med_rows_by_id[mid]['name']} ({med_rows_by_id[mid]['schedule']})",
            )
            batch_no = st.text_input("Batch Number", placeholder="e.g., AZ-2026X")
            expiry_dt = st.date_input("Expiry Date", value=date.today() + timedelta(days=365))
            qty = st.number_input("Quantity", min_value=1, value=50)
            cost_price = st.number_input("Cost Price (INR)", min_value=0.0, value=50.0, step=1.0)
            mrp = st.number_input("MRP (INR)", min_value=0.0, value=75.0, step=1.0)
            supplier = st.text_input("Supplier Name", placeholder="e.g., MedLine Distributors")
            purchase_dt = st.date_input("Purchase Date", value=date.today())
            submitted_batch = st.form_submit_button("Add Stock Batch", type="primary")

            if submitted_batch:
                ok, msg = db.add_batch(
                    selected_med_id,
                    batch_no,
                    expiry_dt.isoformat(),
                    qty,
                    cost_price,
                    mrp,
                    supplier,
                    purchase_dt.isoformat(),
                )
                if ok:
                    mark_db_mutated(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with recent_col:
        st.markdown("**Recent Purchase Batches**")
        if inventory_df.empty:
            st.info("No batches recorded yet.")
        else:
            recent_df = inventory_df.sort_values(by="purchase_date", ascending=False)
            render_dataframe(
                recent_df[
                    [
                        "medicine_name",
                        "batch_number",
                        "quantity",
                        "expiry_date",
                        "stock_value",
                        "supplier_name",
                        "purchase_date",
                    ]
                ]
            )


def render_dispense_tab(inventory_df, medicines_df):
    st.subheader("Dispense Prescription Cart (Atomic FEFO & MRP Billing)")
    st.caption("Build a multi-medicine prescription cart, deduct all items via FEFO in one transaction, and download a receipt.")

    if medicines_df.empty:
        st.info("No medicines available.")
        return

    med_by_id = {int(row["id"]): row for _, row in medicines_df.iterrows()}
    med_ids = list(med_by_id.keys())

    # Remove any orphaned cart entries if a medicine no longer exists
    st.session_state.dispense_cart = [
        item for item in st.session_state.dispense_cart if int(item["medicine_id"]) in med_by_id
    ]

    add_col, cart_col = st.columns([1.05, 1.35])

    # --- LEFT: ADD ITEM TO CART ---
    with add_col:
        st.markdown("**1. Add Medicine to Cart**")
        med_id = st.selectbox(
            "Select Medicine",
            options=med_ids,
            format_func=lambda mid: med_by_id[mid]["name"],
            key="cart_select_med_id",
        )
        chosen_med = med_by_id[med_id]
        chosen_name = chosen_med["name"]
        med_schedule = chosen_med["schedule"]

        usable_batches = inventory_df[
            (inventory_df["medicine_id"] == med_id)
            & (inventory_df["status"].isin(["Active", "Expiring Soon"]))
        ]
        available_qty = int(usable_batches["quantity"].sum()) if not usable_batches.empty else 0
        in_cart_qty = sum(
            int(item["quantity"])
            for item in st.session_state.dispense_cart
            if int(item["medicine_id"]) == med_id
        )
        remaining_addable = max(0, available_qty - in_cart_qty)

        st.info(
            f"**Schedule:** {med_schedule} | **Usable Stock:** {available_qty} {chosen_med['unit']} "
            f"| **In Cart:** {in_cart_qty}"
        )

        if not usable_batches.empty:
            next_batch = usable_batches.iloc[0]
            st.caption(
                f"Next FEFO Batch: **{next_batch['batch_number']}** "
                f"(Expires {next_batch['expiry_date']} | MRP: {format_inr(float(next_batch['mrp']))})"
            )
        else:
            st.warning("No non-expired stock available for this medicine.")

        add_qty = st.number_input(
            f"Quantity to Add ({chosen_med['unit']})",
            min_value=1,
            value=1,
            step=1,
            key="cart_add_qty",
        )

        if available_qty > 0:
            can_preview, _, allocs, est_amt = db.preview_fefo_from_df(
                inventory_df, med_id, in_cart_qty + int(add_qty)
            )
            if can_preview:
                batch_summary = ", ".join(f"{a['batch_number']} x{a['quantity']}" for a in allocs)
                st.caption(
                    f"FEFO preview (total {in_cart_qty + int(add_qty)} {chosen_med['unit']}): "
                    f"{batch_summary} | Est. MRP: **{format_inr(est_amt)}**"
                )
            else:
                st.caption(
                    f"Requested total ({in_cart_qty + int(add_qty)}) exceeds usable stock ({available_qty})."
                )

        if st.button(
            "Add to Prescription Cart",
            key="btn_add_to_cart",
            type="primary",
            disabled=remaining_addable == 0,
            use_container_width=True,
        ):
            if int(add_qty) > remaining_addable:
                st.error(
                    f"Only {remaining_addable} additional {chosen_med['unit']} of {chosen_name} available."
                )
            else:
                updated = False
                for item in st.session_state.dispense_cart:
                    if int(item["medicine_id"]) == med_id:
                        item["quantity"] = int(item["quantity"]) + int(add_qty)
                        updated = True
                        break
                if not updated:
                    st.session_state.dispense_cart.append(
                        {"medicine_id": med_id, "quantity": int(add_qty)}
                    )
                st.rerun()

    # --- RIGHT: CART SUMMARY & ATOMIC CHECKOUT ---
    with cart_col:
        hdr_left, hdr_right = st.columns([3, 1])
        hdr_left.markdown("**2. Active Prescription Cart**")
        if st.session_state.dispense_cart:
            hdr_right.button(
                "Clear Cart",
                key="btn_clear_cart",
                use_container_width=True,
                on_click=clear_dispense_cart,
            )

        if not st.session_state.dispense_cart:
            st.info("Your dispense cart is empty. Add one or more medicines on the left to build a prescription bill.")
        else:
            cart_rows = []
            cart_est_total = 0.0
            cart_total_units = 0
            scheduled_in_cart = []
            cart_has_shortage = False

            for item in st.session_state.dispense_cart:
                mid = int(item["medicine_id"])
                qty = int(item["quantity"])
                med = med_by_id[mid]
                ok_prev, avail_now, allocs, line_est = db.preview_fefo_from_df(inventory_df, mid, qty)
                if not ok_prev:
                    cart_has_shortage = True
                    batch_str = f"Insufficient stock (Avail: {avail_now})"
                else:
                    batch_str = ", ".join(f"{a['batch_number']} ({a['quantity']})" for a in allocs)

                if med["schedule"] in db.CONTROLLED_SCHEDULES:
                    scheduled_in_cart.append(f"{med['name']} ({med['schedule']})")

                cart_est_total = round(cart_est_total + line_est, 2)
                cart_total_units += qty
                cart_rows.append(
                    {
                        "medicine_id": mid,
                        "Medicine": med["name"],
                        "Schedule": med["schedule"],
                        "Qty": qty,
                        "Unit": med["unit"],
                        "FEFO Batches": batch_str,
                        "Est. MRP (INR)": line_est,
                    }
                )

            cart_df = pd.DataFrame(cart_rows)
            render_dataframe(cart_df.drop(columns=["medicine_id"]))

            rm_c1, rm_c2 = st.columns([3, 1.3], vertical_alignment="bottom")
            remove_ids = [r["medicine_id"] for r in cart_rows]
            remove_labels = {
                r["medicine_id"]: f"{r['Medicine']} ({r['Qty']} {r['Unit']})" for r in cart_rows
            }
            to_remove_id = rm_c1.selectbox(
                "Remove Item from Cart",
                options=remove_ids,
                format_func=lambda rid: remove_labels[rid],
                key="cart_remove_select",
            )
            rm_c2.button(
                "Remove Item",
                key="btn_remove_cart_item",
                use_container_width=True,
                on_click=remove_cart_item,
                args=(to_remove_id,),
            )

            b1, b2, b3 = st.columns(3)
            b1.metric("Medicines in Cart", len(cart_rows))
            b2.metric("Total Units", cart_total_units)
            b3.metric("Estimated Bill (MRP)", format_inr(cart_est_total))

            requires_rx = len(scheduled_in_cart) > 0
            if requires_rx:
                st.warning(
                    f"Scheduled medicine(s) in cart: {', '.join(scheduled_in_cart)} -- "
                    "Patient Name, Prescribing Doctor, and Prescription ID are required."
                )

            if cart_has_shortage:
                st.error("One or more items exceed currently available non-expired stock. Remove or adjust them before checkout.")

            # checkout_rev clears form inputs ONLY after a successful checkout
            crev = st.session_state.checkout_rev
            with st.form(f"dispense_cart_checkout_form_{crev}", clear_on_submit=False):
                patient_name = st.text_input(
                    "Patient Name" + (" *" if requires_rx else " (Optional)"),
                    key=f"chk_patient_{crev}",
                )
                doctor_name = st.text_input(
                    "Prescribing Doctor" + (" *" if requires_rx else " (Optional)"),
                    key=f"chk_doctor_{crev}",
                )
                rx_id = st.text_input(
                    "Prescription ID" + (" *" if requires_rx else " (Optional)"),
                    key=f"chk_rx_{crev}",
                )
                submit_checkout = st.form_submit_button(
                    "Checkout & Dispense All via FEFO",
                    type="primary",
                    disabled=cart_has_shortage,
                )

                if submit_checkout:
                    ok, msg, receipt = db.dispense_cart(
                        st.session_state.dispense_cart,
                        patient_name=patient_name,
                        doctor_name=doctor_name,
                        prescription_id=rx_id,
                    )
                    if ok:
                        st.session_state.dispense_cart = []
                        st.session_state.last_receipt = receipt
                        st.session_state.checkout_rev += 1
                        mark_db_mutated(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    # --- LATEST RECEIPT & DOWNLOAD PANEL ---
    if st.session_state.last_receipt:
        receipt = st.session_state.last_receipt
        st.divider()
        r_hdr, r_btn = st.columns([4, 1])
        r_hdr.subheader(f"Dispense Receipt & Bill Summary ({receipt['receipt_id']})")
        r_btn.button(
            "Dismiss Receipt",
            key="btn_dismiss_receipt",
            use_container_width=True,
            on_click=dismiss_last_receipt,
        )

        rc1, rc2, rc3, rc4 = st.columns(4)
        rc1.metric("Grand Total (MRP)", format_inr(receipt["grand_total_mrp"]))
        rc2.metric("Total Units Dispensed", receipt["total_units"])
        rc3.metric("Patient", receipt["patient_name"])
        rc4.metric("Prescription ID", receipt["prescription_id"])

        st.caption(
            f"Dispensed At: **{receipt['dispensed_at']}** | "
            f"Prescribing Doctor: **{receipt['doctor_name']}**"
        )

        receipt_items_df = pd.DataFrame(receipt["items"])
        render_dataframe(
            receipt_items_df[
                [
                    "medicine_name",
                    "schedule",
                    "batch_number",
                    "expiry_date",
                    "quantity",
                    "unit",
                    "unit_mrp",
                    "line_total",
                ]
            ]
        )

        dl_txt, dl_csv = st.columns(2)
        dl_txt.download_button(
            label="Download Text Receipt (.txt)",
            data=build_receipt_text(receipt).encode("utf-8"),
            file_name=f"{receipt['receipt_id']}.txt",
            mime="text/plain",
            use_container_width=True,
        )
        dl_csv.download_button(
            label="Download CSV Receipt (.csv)",
            data=build_receipt_csv(receipt),
            file_name=f"{receipt['receipt_id']}.csv",
            mime="text/csv",
            use_container_width=True,
        )


def render_expiry_alerts_tab(inventory_df, valuation):
    st.subheader("Expiry Alert Window & Expired Medicine Check")

    win_col, note_col = st.columns([1.4, 3.0], vertical_alignment="bottom")
    with win_col:
        st.number_input(
            "Expiry Alert Window (Days)",
            min_value=1,
            max_value=3650,
            value=int(st.session_state.alert_window),
            step=1,
            key="expiry_window_input",
            on_change=sync_alert_window,
            help="Enter the number of days ahead to flag batches as Expiring Soon.",
        )
    with note_col:
        st.caption(
            f"Batches expiring within the next **{st.session_state.alert_window} day(s)** "
            "are flagged as Expiring Soon across both this tab and the Dashboard."
        )

    expired_df = inventory_df[inventory_df["status"] == "Expired"]
    expiring_soon_df = inventory_df[inventory_df["status"] == "Expiring Soon"]
    alerts_all_df = inventory_df[inventory_df["status"].isin(["Expired", "Expiring Soon"])]

    e1, e2, e3, e4 = st.columns(4)
    e1.metric("Expired Batches", len(expired_df))
    e2.metric("Expired Stock Value (Cost)", format_inr(valuation["expired_cost"]))
    e3.metric(f"Expiring Within {st.session_state.alert_window} Days", len(expiring_soon_df))
    e4.metric("Expiring Soon Value (Cost)", format_inr(valuation["expiring_soon_cost"]))

    st.divider()
    st.markdown("**Double-Check Expired or Expiring Medicines**")

    exp_search_col, exp_filter_col = st.columns([4.5, 1.8])
    with exp_search_col:
        st.markdown('<span class="search-box-anchor"></span>', unsafe_allow_html=True)
        exp_query = st.text_input(
            "Search Expired Medicines",
            key="expiry_search_query",
            placeholder="Type medicine name, generic name, or batch number to double-check expiry status...",
            label_visibility="collapsed",
        )
    with exp_filter_col:
        exp_status_choice = st.selectbox(
            "Alert Filter",
            options=["All Alerts (Expired + Expiring Soon)", "Expired Only", "Expiring Soon Only"],
            label_visibility="collapsed",
        )

    if exp_status_choice == "Expired Only":
        display_alerts = expired_df.copy()
    elif exp_status_choice == "Expiring Soon Only":
        display_alerts = expiring_soon_df.copy()
    else:
        display_alerts = alerts_all_df.copy()

    if exp_query.strip():
        display_alerts = search_expiry_matches(display_alerts, exp_query)

        if display_alerts.empty:
            # Check full inventory across ALL statuses for an accurate verification message
            all_matches = search_expiry_matches(inventory_df, exp_query)
            if not all_matches.empty:
                status_counts = all_matches["status"].value_counts().to_dict()
                summary = ", ".join(f"{cnt} {st_name}" for st_name, cnt in status_counts.items())
                earliest_active = all_matches.loc[
                    all_matches["status"].isin(["Active", "Expiring Soon"]), "expiry_date"
                ].min()
                extra_exp = (
                    f" Earliest non-expired expiry: {earliest_active}."
                    if pd.notna(earliest_active)
                    else ""
                )
                if "Expired" in status_counts or "Expiring Soon" in status_counts:
                    st.warning(
                        f"No match under '{exp_status_choice}' for '{exp_query.strip()}', "
                        f"but found in other statuses: {summary}.{extra_exp}"
                    )
                else:
                    st.success(
                        f"Verified clear for '{exp_query.strip()}': no expired or expiring-soon batches found "
                        f"({summary}).{extra_exp}"
                    )
            else:
                st.info(f"No batches found matching '{exp_query.strip()}' in expiry alerts or active inventory.")
        else:
            exp_hits = int((display_alerts["status"] == "Expired").sum())
            soon_hits = int((display_alerts["status"] == "Expiring Soon").sum())
            st.warning(
                f"Match found for '{exp_query.strip()}': {exp_hits} Expired batch(es), "
                f"{soon_hits} Expiring Soon batch(es)."
            )

    if not display_alerts.empty:
        render_dataframe(
            display_alerts[
                [
                    "medicine_name",
                    "generic_name",
                    "batch_number",
                    "expiry_date",
                    "quantity",
                    "unit",
                    "stock_value",
                    "mrp_value",
                    "supplier_name",
                    "status",
                ]
            ]
        )
    elif not exp_query.strip():
        st.success("No expired or soon-to-expire batches in the selected alert window.")


def render_reports_tab(inventory_df, logs_df, adjustments_df):
    st.subheader("Dispensing & Prescription Audit Log")
    if logs_df.empty:
        st.info("No dispensing transactions logged yet.")
    else:
        render_dataframe(logs_df)

    st.divider()
    st.subheader("Stock Adjustment Audit Log")
    if adjustments_df.empty:
        st.info("No stock adjustments recorded yet. Log damaged, broken, or audited stock in Batch Inventory.")
    else:
        render_dataframe(adjustments_df)

    st.divider()
    st.subheader("Export Reports (CSV)")
    dl1, dl2, dl3, dl4 = st.columns(4)
    today_iso = date.today().isoformat()

    dl1.download_button(
        label="Full Inventory CSV",
        data=inventory_df.to_csv(index=False).encode("utf-8"),
        file_name=f"pharmacy_inventory_{today_iso}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl2.download_button(
        label="Expiry & Quarantine CSV",
        data=inventory_df[inventory_df["status"].isin(["Expired", "Expiring Soon"])]
        .to_csv(index=False)
        .encode("utf-8"),
        file_name=f"expiry_alerts_{today_iso}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl3.download_button(
        label="Dispense Audit CSV",
        data=logs_df.to_csv(index=False).encode("utf-8"),
        file_name=f"dispense_audit_{today_iso}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl4.download_button(
        label="Stock Adjustments CSV",
        data=adjustments_df.to_csv(index=False).encode("utf-8"),
        file_name=f"stock_adjustments_{today_iso}.csv",
        mime="text/csv",
        use_container_width=True,
    )


def render_settings_tab(inventory_df, medicines_df):
    st.subheader("Settings")
    st.caption("Customize the visual appearance and interface theme for Pharmacy Inventory Manager.")

    st.markdown("### Appearance & Theme")
    current_theme = st.session_state.app_theme

    sun_card_color = "#0284c7" if current_theme == "Light" else ("#00ff41" if current_theme == "The Matrix" else "#f59e0b")
    moon_card_color = "#2563eb" if current_theme == "Dark" else ("#00ff41" if current_theme == "The Matrix" else "#475569")
    matrix_card_color = "#00ff41" if current_theme == "The Matrix" else "#16a34a"

    theme_cards = [
        {
            "name": "Light",
            "anchor": "theme-icon-sun",
            "svg": sun_svg_markup(sun_card_color, size=22),
            "desc": "Bright, clean clinical workspace with crisp contrast and slate-blue highlights.",
        },
        {
            "name": "Dark",
            "anchor": "theme-icon-moon",
            "svg": moon_svg_markup(moon_card_color, size=22),
            "desc": "Low-glare charcoal interface designed for comfortable extended counter sessions.",
        },
        {
            "name": "The Matrix",
            "anchor": "theme-icon-matrix",
            "svg": matrix_computer_bolt_svg_markup(matrix_card_color, size=23),
            "desc": "Green hacker console with scrolling code backdrop, CRT scanlines, and phosphor-green accents.",
        },
    ]

    theme_cols = st.columns(3)
    for col, card in zip(theme_cols, theme_cards):
        is_selected = current_theme == card["name"]
        badge_html = '<span class="theme-active-badge">Active</span>' if is_selected else ""
        card_state_class = "theme-card-active" if is_selected else "theme-card-inactive"

        with col:
            with st.container(border=True):
                st.markdown(
                    f'<span class="{card_state_class}"></span>'
                    f'<div class="theme-card-header">'
                    f'  <span class="theme-card-title">{card["svg"]}<span>{card["name"]}</span></span>'
                    f'  {badge_html}'
                    f'</div>'
                    f'<div class="theme-card-desc">{card["desc"]}</div>',
                    unsafe_allow_html=True,
                )
                st.markdown(f'<span class="{card["anchor"]}"></span>', unsafe_allow_html=True)
                st.button(
                    f"{card['name']} (Selected)" if is_selected else f"Apply {card['name']}",
                    key=f"settings_theme_{card['name']}",
                    type="primary" if is_selected else "secondary",
                    use_container_width=True,
                    on_click=set_theme,
                    args=(card["name"],),
                )

    st.divider()
    st.markdown("### System Summary")
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Active Theme", current_theme)
    s2.metric("Expiry Alert Window", f"{st.session_state.alert_window} Days")
    s3.metric("Registered Medicines", len(medicines_df))
    s4.metric("Total Stock Batches", len(inventory_df))


# --- APPLICATION ENTRYPOINT ---
def main():
    st.set_page_config(
        page_title="Pharmacy Inventory Manager",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    ensure_database_initialized(db.DB_PATH)
    init_session_state()

    active_tab = st.session_state.active_tab
    show_inventory_sidebar = active_tab == "Batch Inventory"

    st.markdown(
        build_theme_css(st.session_state.app_theme, show_sidebar=show_inventory_sidebar),
        unsafe_allow_html=True,
    )

    st.title("Pharmacy Inventory Manager")
    st.caption("FEFO Batch Tracking | Multi-Item Dispense Cart | Stock Valuation | Audit Adjustments")
    if st.session_state.app_theme == "The Matrix":
        st.markdown(
            '<div class="matrix-status-bar">'
            '<span>CONSOLE_MODE :: THE_MATRIX // FEFO_ENGINE_ONLINE</span>'
            '<span class="matrix-cursor"></span>'
            '</div>',
            unsafe_allow_html=True,
        )

    # Dedicated Top Navigation Bar
    with st.container(border=True):
        st.markdown('<span class="top-nav-anchor"></span>', unsafe_allow_html=True)
        nav_cols = st.columns([weight for _, weight in TABS])
        for col, (tab_name, _) in zip(nav_cols, TABS):
            is_active = active_tab == tab_name
            label = tab_name
            if tab_name == "Dispense (FEFO)" and st.session_state.dispense_cart:
                label = f"Dispense ({len(st.session_state.dispense_cart)})"
            col.button(
                label,
                key=f"top_nav_{tab_name}",
                type="primary" if is_active else "secondary",
                use_container_width=True,
                on_click=switch_tab,
                args=(tab_name,),
            )

    if st.session_state.flash_success:
        st.success(st.session_state.flash_success)
        st.session_state.flash_success = None

    # Load only the datasets required by the active tab (cached per db_version)
    db_ver = st.session_state.db_version
    today_iso = date.today().isoformat()
    alert_days = st.session_state.alert_window

    if active_tab == "Dashboard":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        valuation = db.get_stock_valuation(inventory_df)
        low_stock_df = load_low_stock_cached(db_ver, today_iso)
        render_dashboard_tab(inventory_df, valuation, low_stock_df)
    elif active_tab == "Batch Inventory":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        medicines_df = load_medicines_cached(db_ver)
        render_batch_inventory_tab(inventory_df, medicines_df)
    elif active_tab == "Add Medicine":
        medicines_df = load_medicines_cached(db_ver)
        render_add_medicine_tab(medicines_df)
    elif active_tab == "Log Stock Batch":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        medicines_df = load_medicines_cached(db_ver)
        render_log_batch_tab(inventory_df, medicines_df)
    elif active_tab == "Dispense (FEFO)":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        medicines_df = load_medicines_cached(db_ver)
        render_dispense_tab(inventory_df, medicines_df)
    elif active_tab == "Expiry Alerts":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        valuation = db.get_stock_valuation(inventory_df)
        render_expiry_alerts_tab(inventory_df, valuation)
    elif active_tab == "Reports":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        logs_df = load_dispense_logs_cached(db_ver)
        adjustments_df = load_adjustments_cached(db_ver)
        render_reports_tab(inventory_df, logs_df, adjustments_df)
    elif active_tab == "Settings":
        inventory_df = load_inventory_cached(db_ver, alert_days, today_iso)
        medicines_df = load_medicines_cached(db_ver)
        render_settings_tab(inventory_df, medicines_df)


if __name__ == "__main__":
    main()
