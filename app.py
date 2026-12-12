from datetime import date, timedelta
import streamlit as st
import database as db

st.set_page_config(page_title="Pharmacy Inventory Manager", page_icon="💊", layout="wide")
db.init_db()

st.title("💊 Pharmacy Inventory Manager")
st.caption("FEFO Batch Tracking • Regulatory Schedule Validation • Reorder & Expiry Alerts")

alert_window = st.sidebar.slider("Expiry Alert Window (Days)", min_value=15, max_value=120, value=60, step=15)

inventory_df = db.get_inventory_df(alert_days=alert_window)
low_stock_df = db.get_low_stock_df()
medicines_df = db.get_medicines()

tab_dash, tab_inv, tab_dispense, tab_reports = st.tabs(
    ["Dashboard & Alerts", "Inventory & Stock In", "Dispense (FEFO)", "Reports & Export"]
)

# --- TAB 1: DASHBOARD ---
with tab_dash:
    active_units = int(inventory_df.loc[inventory_df["status"].isin(["Active", "Expiring Soon"]), "quantity"].sum()) if not inventory_df.empty else 0
    expiring_batches = inventory_df[inventory_df["status"] == "Expiring Soon"]
    expired_batches = inventory_df[inventory_df["status"] == "Expired"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Usable Stock Units", active_units)
    c2.metric("Low-Stock Medicines", len(low_stock_df))
    c3.metric(f"Expiring Within {alert_window} Days", len(expiring_batches))
    c4.metric("Expired Batches (Quarantine)", len(expired_batches))

    st.divider()
    col_left, col_right = st.columns(2)

    with col_left:
        st.subheader("Low-Stock Reorder Alerts")
        if low_stock_df.empty:
            st.success("All medicines are above reorder thresholds.")
        else:
            st.dataframe(low_stock_df, use_container_width=True, hide_index=True)

    with col_right:
        st.subheader("Expiry & Quarantine Alerts")
        alerts_df = inventory_df[inventory_df["status"].isin(["Expired", "Expiring Soon"])]
        if alerts_df.empty:
            st.success("No expired or soon-to-expire batches.")
        else:
            st.dataframe(
                alerts_df[["medicine_name", "batch_number", "expiry_date", "quantity", "status"]],
                use_container_width=True,
                hide_index=True,
            )

# --- TAB 2: INVENTORY & STOCK IN ---
with tab_inv:
    st.subheader("Current Batch Inventory")
    f1, f2 = st.columns(2)
    schedule_filter = f1.multiselect(
        "Filter by Schedule",
        options=["OTC", "Schedule H", "Schedule H1", "Schedule X"],
        default=["OTC", "Schedule H", "Schedule H1", "Schedule X"],
    )
    status_filter = f2.multiselect(
        "Filter by Status",
        options=["Active", "Expiring Soon", "Expired", "Out of Stock"],
        default=["Active", "Expiring Soon", "Expired"],
    )

    if not inventory_df.empty:
        filtered = inventory_df[
            inventory_df["schedule"].isin(schedule_filter) & inventory_df["status"].isin(status_filter)
        ]
        st.dataframe(filtered.drop(columns=["batch_id"]), use_container_width=True, hide_index=True)
    else:
        st.info("No batch records found.")

    st.divider()
    form_col1, form_col2 = st.columns(2)

    with form_col1:
        st.subheader("Register New Medicine")
        with st.form("add_medicine_form", clear_on_submit=True):
            med_name = st.text_input("Brand Name", placeholder="e.g., Azithral 500")
            generic_name = st.text_input("Generic Name", placeholder="e.g., Azithromycin 500mg")
            schedule = st.selectbox("Regulatory Schedule", ["OTC", "Schedule H", "Schedule H1", "Schedule X"])
            reorder_level = st.number_input("Low-Stock Reorder Threshold", min_value=1, value=20)
            unit = st.selectbox("Unit", ["Strips", "Bottles", "Vials", "Tubes", "Boxes"])
            submitted_med = st.form_submit_button("Save Medicine")

            if submitted_med:
                if not med_name.strip() or not generic_name.strip():
                    st.error("Brand name and generic name are required.")
                else:
                    ok, msg = db.add_medicine(med_name, generic_name, schedule, reorder_level, unit)
                    st.success(msg) if ok else st.error(msg)
                    if ok:
                        st.rerun()

    with form_col2:
        st.subheader("Log Incoming Stock Batch")
        if medicines_df.empty:
            st.info("Register a medicine first before logging batches.")
        else:
            med_options = {f"{row['name']} ({row['schedule']})": row["id"] for _, row in medicines_df.iterrows()}
            with st.form("add_batch_form", clear_on_submit=True):
                selected_label = st.selectbox("Select Medicine", list(med_options.keys()))
                batch_no = st.text_input("Batch Number", placeholder="e.g., AZ-2026X")
                expiry_dt = st.date_input("Expiry Date", value=date.today() + timedelta(days=365))
                qty = st.number_input("Quantity", min_value=1, value=50)
                cost_price = st.number_input("Cost Price (INR)", min_value=0.0, value=50.0, step=1.0)
                mrp = st.number_input("MRP (INR)", min_value=0.0, value=75.0, step=1.0)
                supplier = st.text_input("Supplier Name", placeholder="e.g., MedLine Distributors")
                purchase_dt = st.date_input("Purchase Date", value=date.today())
                submitted_batch = st.form_submit_button("Add Stock Batch")

                if submitted_batch:
                    if not batch_no.strip() or not supplier.strip():
                        st.error("Batch number and supplier name are required.")
                    else:
                        ok, msg = db.add_batch(
                            med_options[selected_label],
                            batch_no,
                            expiry_dt.isoformat(),
                            qty,
                            cost_price,
                            mrp,
                            supplier,
                            purchase_dt.isoformat(),
                        )
                        st.success(msg) if ok else st.error(msg)
                        if ok:
                            st.rerun()

# --- TAB 3: DISPENSE (FEFO) ---
with tab_dispense:
    st.subheader("Dispense Medicine (Automatic FEFO Deduction)")
    if medicines_df.empty:
        st.info("No medicines available.")
    else:
        med_lookup = {row["name"]: row for _, row in medicines_df.iterrows()}
        chosen_name = st.selectbox("Medicine to Dispense", list(med_lookup.keys()))
        chosen_med = med_lookup[chosen_name]
        med_id = int(chosen_med["id"])
        med_schedule = chosen_med["schedule"]

        usable_batches = inventory_df[
            (inventory_df["medicine_name"] == chosen_name)
            & (inventory_df["status"].isin(["Active", "Expiring Soon"]))
        ]
        available_qty = int(usable_batches["quantity"].sum()) if not usable_batches.empty else 0

        info_col1, info_col2 = st.columns(2)
        info_col1.info(f"**Regulatory Class:** {med_schedule} | **Usable Stock:** {available_qty} {chosen_med['unit']}")
        if not usable_batches.empty:
            next_batch = usable_batches.iloc[0]
            info_col2.info(f"**Next FEFO Batch:** {next_batch['batch_number']} (Expires {next_batch['expiry_date']})")
        else:
            info_col2.warning("No non-expired stock available for this medicine.")

        requires_rx = med_schedule in ("Schedule H", "Schedule H1", "Schedule X")
        if requires_rx:
            st.warning(f"{med_schedule} drug selected — Patient Name, Prescribing Doctor, and Prescription ID are required.")

        with st.form("dispense_form", clear_on_submit=True):
            disp_qty = st.number_input("Quantity to Dispense", min_value=1, value=1)
            patient_name = st.text_input("Patient Name" + (" *" if requires_rx else " (Optional)"))
            doctor_name = st.text_input("Prescribing Doctor" + (" *" if requires_rx else " (Optional)"))
            rx_id = st.text_input("Prescription ID" + (" *" if requires_rx else " (Optional)"))
            submit_dispense = st.form_submit_button("Dispense via FEFO")

            if submit_dispense:
                ok, msg = db.dispense_medicine(med_id, disp_qty, patient_name, doctor_name, rx_id)
                st.success(msg) if ok else st.error(msg)
                if ok:
                    st.rerun()

# --- TAB 4: REPORTS & EXPORT ---
with tab_reports:
    st.subheader("Dispensing & Prescription Audit Log")
    logs_df = db.get_dispense_logs_df()
    if logs_df.empty:
        st.info("No dispensing transactions logged yet.")
    else:
        st.dataframe(logs_df, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Export Reports (CSV)")
    dl1, dl2, dl3 = st.columns(3)

    dl1.download_button(
        label="Download Full Inventory CSV",
        data=inventory_df.to_csv(index=False).encode("utf-8"),
        file_name=f"pharmacy_inventory_{date.today().isoformat()}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl2.download_button(
        label="Download Expiry & Quarantine CSV",
        data=inventory_df[inventory_df["status"].isin(["Expired", "Expiring Soon"])].to_csv(index=False).encode("utf-8"),
        file_name=f"expiry_alerts_{date.today().isoformat()}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    dl3.download_button(
        label="Download Dispense Audit Log CSV",
        data=logs_df.to_csv(index=False).encode("utf-8"),
        file_name=f"dispense_audit_{date.today().isoformat()}.csv",
        mime="text/csv",
        use_container_width=True,
    )
