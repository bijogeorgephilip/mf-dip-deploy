import json
import os
import re
from datetime import datetime
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pytz
import streamlit as st

# Safe import for the AI Analytics module so the app never crashes if ai_analytics.py isn't committed yet
try:
    from ai_analytics import render_ai_analytics_tab
    AI_MODULE_AVAILABLE = True
except ImportError:
    AI_MODULE_AVAILABLE = False

# --- APP CONFIGURATION ---
st.set_page_config(
    page_title="Sandra's Bond & Cashflow Terminal",
    page_icon="🏦",
    layout="wide",
)

# --- PREMIUM DARK TERMINAL CSS ---
st.markdown(
    """
    <style>
    .stApp {
        background-color: #0b0e14;
        background-image:
            linear-gradient(rgba(255, 255, 255, 0.03) 1px, transparent 1px),
            linear-gradient(90deg, rgba(255, 255, 255, 0.03) 1px, transparent 1px);
        background-size: 30px 30px;
        color: #e2e8f0;
        font-family: 'Inter', sans-serif;
    }
    h1, h2, h3 { color: #f8fafc !important; font-weight: 600; text-shadow: 0px 2px 4px rgba(0,0,0,0.5); }
    div[data-testid="stMetricValue"] { color: #ffffff; font-size: 1.75rem; font-weight: 700; }
    div[data-testid="stMetricDelta"] { font-size: 0.9rem; font-weight: 600; }
    .stTabs [data-baseweb="tab-list"] { gap: 16px; background-color: transparent; }
    .stTabs [data-baseweb="tab"] { height: 48px; color: #64748b; font-size: 0.98rem; border-bottom: 2px solid transparent; }
    .stTabs [aria-selected="true"] { color: #e2e8f0 !important; border-bottom: 2px solid #38bdf8 !important; }
    .stDataFrame { background-color: rgba(30, 41, 59, 0.85); border-radius: 8px; padding: 8px; border: 1px solid #334155; }
    .alert-card {
        background-color: rgba(30, 41, 59, 0.9);
        border-left: 4px solid #38bdf8;
        border-radius: 8px;
        padding: 16px 20px;
        margin: 10px 0;
    }
    .payout-card {
        background-color: #162032;
        border: 1px solid #334155;
        border-top: 4px solid #38bdf8;
        border-radius: 10px;
        padding: 14px 16px;
        margin-bottom: 8px;
        min-height: 138px;
    }
    .payout-card-principal {
        border-top: 4px solid #00c853;
        background-color: #132524;
    }
    .payout-date { font-size: 0.95rem; color: #94a3b8; font-weight: 600; }
    .payout-days {
        display: inline-block;
        font-size: 0.78rem;
        padding: 2px 8px;
        border-radius: 999px;
        background-color: rgba(56, 189, 248, 0.15);
        color: #38bdf8;
        font-weight: 600;
        margin-left: 6px;
    }
    .payout-amt { font-size: 1.65rem; color: #f8fafc; font-weight: 700; margin: 6px 0 4px 0; }
    .payout-bonds { font-size: 0.85rem; color: #cbd5e1; line-height: 1.3; }
    .payout-tag { font-size: 0.78rem; color: #00c853; font-weight: 600; margin-top: 4px; }
    .repay-banner {
        background-color: rgba(0, 200, 83, 0.10);
        border: 1px solid rgba(0, 200, 83, 0.35);
        border-radius: 10px;
        padding: 16px 20px;
        margin: 8px 0 14px 0;
    }
    .repay-banner-warn {
        background-color: rgba(245, 158, 11, 0.12);
        border: 1px solid rgba(245, 158, 11, 0.45);
        border-radius: 10px;
        padding: 16px 20px;
        margin: 8px 0 14px 0;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
METADATA_FILE = os.path.join(BASE_DIR, "bond_metadata.json")


def get_ist_today():
    return pd.Timestamp(datetime.now(pytz.timezone("Asia/Kolkata")).date())


def find_repo_excel_files():
    """Finds WintWealth Excel files in data/, Data/, or repo root automatically."""
    found = []
    for folder in ["data", "Data", "DATA", ""]:
        search_dir = os.path.join(BASE_DIR, folder) if folder else BASE_DIR
        if os.path.isdir(search_dir):
            for fname in sorted(os.listdir(search_dir), reverse=True):
                if fname.lower().endswith((".xlsx", ".xls")) and not fname.startswith("~$"):
                    found.append(os.path.join(search_dir, fname))
        if found:
            break
    masters = [p for p in found if "master" in os.path.basename(p).lower()]
    return [masters[0]] if masters else found


def load_bond_metadata():
    if os.path.exists(METADATA_FILE):
        try:
            with open(METADATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def is_valid_isin(series):
    return series.astype(str).str.strip().str.match(r"^IN[A-Z0-9]{10}$", na=False)


def clean_numeric(df, cols):
    for c in cols:
        if c in df.columns:
            df[c] = (
                df[c]
                .astype(str)
                .str.replace(",", "", regex=False)
                .str.replace("%", "", regex=False)
                .str.replace("-", "0", regex=False)
                .str.strip()
            )
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    return df


def extract_report_date(xls_obj):
    """Reads WintWealth's 'Date of report generation' footer if present."""
    for sheet_name in xls_obj.sheet_names:
        try:
            raw = pd.read_excel(xls_obj, sheet_name=sheet_name, header=None)
            for _, row in raw.iterrows():
                row_str = " ".join(str(v) for v in row.values if pd.notna(v))
                if "Date of report generation" in row_str:
                    match = re.search(r"(\d{2}/\d{2}/\d{4})", row_str)
                    if match:
                        return pd.to_datetime(match.group(1), format="%d/%m/%Y")
        except Exception:
            continue
    return None


def parse_wintwealth_files(uploaded_files):
    """Parses either a single WintWealth Master Report or multiple individual Excel reports."""
    sheets_map = {}
    detected_report_date = None

    for file_obj in uploaded_files:
        try:
            xls = pd.ExcelFile(file_obj)
            if detected_report_date is None:
                detected_report_date = extract_report_date(xls)
            for sheet_name in xls.sheet_names:
                raw_df = pd.read_excel(xls, sheet_name=sheet_name, header=7)
                if sheet_name not in sheets_map or len(raw_df) > len(sheets_map[sheet_name]):
                    sheets_map[sheet_name] = raw_df
        except Exception as e:
            st.error(f"Error reading Excel file: {e}")

    holdings_df = pd.DataFrame()
    cashflows_df = pd.DataFrame()
    investments_df = pd.DataFrame()
    repayments_df = pd.DataFrame()

    # 1. Holding Statement
    if "Holding Statement" in sheets_map:
        df = sheets_map["Holding Statement"].copy()
        if "ISIN" in df.columns:
            df = df[is_valid_isin(df["ISIN"])].copy()
            num_cols = [
                "Units",
                "YTM",
                "Current Value",
                "Upcoming Sell Value",
                "Upcoming interest",
                "Upcoming Principal",
                "Total Invested",
                "Total Sold",
                "Principal Repaid till Date",
                "Interest Paid (Before TDS Deduction) till Date",
                "Interest Paid (After TDS Deduction) till Date",
                "TDS Deducted till Date",
            ]
            df = clean_numeric(df, num_cols)
            df["Maturity Date"] = pd.to_datetime(df["Maturity Date"], format="%d-%m-%Y", dayfirst=True, errors="coerce")
            holdings_df = df.reset_index(drop=True)

    # 2. Upcoming Cashflow Statement (Left 10 columns hold granular schedule)
    if "Upcoming Cashflow Statement" in sheets_map:
        df = sheets_map["Upcoming Cashflow Statement"].iloc[:, :10].copy()
        if "ISIN" in df.columns:
            df = df[is_valid_isin(df["ISIN"])].copy()
            num_cols = [
                "Amount in Bank",
                "Principal Repaid",
                "Interest Paid (After TDS deduction)",
                "Interest Paid (Before TDS deduction)",
                "TDS",
                "Sell Value",
            ]
            df = clean_numeric(df, num_cols)
            df["Date"] = pd.to_datetime(df["Date"], format="%d-%m-%Y", dayfirst=True, errors="coerce")
            df = df.sort_values("Date").reset_index(drop=True)
            cashflows_df = df

    # 3. Investment Summary Report
    if "Investment Summary Report" in sheets_map:
        df = sheets_map["Investment Summary Report"].copy()
        if "ISIN" in df.columns:
            df = df[is_valid_isin(df["ISIN"])].copy()
            num_cols = ["No. Of Units", "Invested Amount", "Face Value", "Acquisition Cost*", "XIRR"]
            df = clean_numeric(df, num_cols)
            df["Date of Investment"] = pd.to_datetime(df["Date of Investment"], format="%d/%m/%Y", dayfirst=True, errors="coerce")
            df["Maturity Date"] = pd.to_datetime(df["Maturity Date"], format="%d/%m/%Y", dayfirst=True, errors="coerce")
            investments_df = df.reset_index(drop=True)

    # 4. Repayment Summary Report
    if "Repayment Summary Report" in sheets_map:
        df = sheets_map["Repayment Summary Report"].copy()
        if "ISIN" in df.columns:
            df = df[is_valid_isin(df["ISIN"])].copy()
            num_cols = [
                "No. Of Units",
                "Amount in Bank",
                "Principal Repaid",
                "Interest Paid (Before TDS Deduction)",
                "Interest Paid (After TDS Deduction)",
                "TDS Deducted",
            ]
            df = clean_numeric(df, num_cols)
            df["Date"] = pd.to_datetime(df["Date"], format="%d/%m/%Y", dayfirst=True, errors="coerce")
            repayments_df = df.sort_values("Date", ascending=False).reset_index(drop=True)

    return holdings_df, cashflows_df, investments_df, repayments_df, detected_report_date


def enrich_with_metadata(df, metadata, isin_col="ISIN"):
    if df.empty:
        return df
    df = df.copy()
    df["Category"] = df[isin_col].map(lambda x: metadata.get(str(x).strip(), {}).get("category", "Uncategorized"))
    df["Security"] = df[isin_col].map(lambda x: metadata.get(str(x).strip(), {}).get("security", "NCD"))
    df["Rating"] = df[isin_col].map(lambda x: metadata.get(str(x).strip(), {}).get("rating", "Unrated"))
    df["Rating Agency"] = df[isin_col].map(lambda x: metadata.get(str(x).strip(), {}).get("agency", "-"))
    return df


def compute_repayment_health(holdings_df, cashflows_df, repayments_df, report_as_of):
    """
    Computes portfolio-wide and issuer-level On-Time Repayment %.
    Uses a 3-day grace period relative to report_as_of to account for weekends/bank holidays.
    """
    grace_cutoff = report_as_of - pd.Timedelta(days=3)
    overdue_df = (
        cashflows_df[cashflows_df["Date"] < grace_cutoff].copy()
        if not cashflows_df.empty
        else pd.DataFrame()
    )

    paid_count = len(repayments_df)
    overdue_count = len(overdue_df)
    total_due_so_far = paid_count + overdue_count
    on_time_pct = (paid_count / total_due_so_far * 100.0) if total_due_so_far > 0 else 100.0

    received_amt = repayments_df["Amount in Bank"].sum() if not repayments_df.empty else 0.0
    upcoming_amt = cashflows_df["Amount in Bank"].sum() if not cashflows_df.empty else 0.0
    lifecycle_total = received_amt + upcoming_amt
    lifecycle_pct = (received_amt / lifecycle_total * 100.0) if lifecycle_total > 0 else 0.0

    issuers = set()
    if not holdings_df.empty:
        issuers.update(holdings_df["Name Of Bond"].dropna().unique())
    if not repayments_df.empty:
        issuers.update(repayments_df["Name Of Bond"].dropna().unique())

    rows = []
    for issuer in sorted(issuers):
        rec_sub = repayments_df[repayments_df["Name Of Bond"] == issuer] if not repayments_df.empty else pd.DataFrame()
        ov_sub = overdue_df[overdue_df["Name Of Bond"] == issuer] if not overdue_df.empty else pd.DataFrame()
        up_sub = (
            cashflows_df[(cashflows_df["Name Of Bond"] == issuer) & (cashflows_df["Date"] >= report_as_of)]
            if not cashflows_df.empty
            else pd.DataFrame()
        )

        rec_cnt = len(rec_sub)
        ov_cnt = len(ov_sub)
        up_cnt = len(up_sub)
        rec_net = rec_sub["Amount in Bank"].sum() if not rec_sub.empty else 0.0
        next_date = up_sub["Date"].min() if not up_sub.empty else pd.NaT

        if rec_cnt + ov_cnt > 0:
            rate = (rec_cnt / (rec_cnt + ov_cnt)) * 100.0
            status = "✅ 100% On Time" if ov_cnt == 0 else f"⚠️ {ov_cnt} Delayed"
        else:
            rate = None
            status = "🕒 Awaiting 1st Payout"

        rows.append(
            {
                "Issuer": issuer,
                "Paid On Time": rec_cnt,
                "Overdue": ov_cnt,
                "Upcoming": up_cnt,
                "On-Time %": rate,
                "Net Received": rec_net,
                "Next Payout": next_date.strftime("%d-%b-%Y") if pd.notna(next_date) else "-",
                "Status": status,
            }
        )

    scorecard_df = pd.DataFrame(rows)
    return {
        "paid_count": paid_count,
        "overdue_count": overdue_count,
        "on_time_pct": on_time_pct,
        "received_amt": received_amt,
        "lifecycle_total": lifecycle_total,
        "lifecycle_pct": lifecycle_pct,
        "overdue_df": overdue_df,
        "scorecard_df": scorecard_df,
    }


def rating_color(val):
    if not isinstance(val, str):
        return ""
    if "AA" in val or "AAA" in val:
        return "color: #00c853; font-weight: 700;"
    if "A" in val and "BBB" not in val:
        return "color: #38bdf8; font-weight: 700;"
    if "BBB+" in val or "BBB " in val or val.endswith("BBB"):
        return "color: #f59e0b; font-weight: 700;"
    if "BBB-" in val:
        return "color: #ff4b4b; font-weight: 700;"
    return "color: #94a3b8;"


def status_color(val):
    if not isinstance(val, str):
        return ""
    if "100%" in val:
        return "color: #00c853; font-weight: 700;"
    if "Delayed" in val:
        return "color: #ff4b4b; font-weight: 700;"
    return "color: #94a3b8;"


def format_countdown(days):
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if days < 0:
        return f"{abs(days)}d ago"
    return f"In {days} days"


def main():
    st.title("🏦 Sandra's Bond & Cashflow Terminal")
    st.caption("Day-by-Day Upcoming Payouts, On-Time Repayment Tracker, AI Beat-the-FD Lab & Sweep FD / RD Planner")

    # --- SIDEBAR: DATA UPLOAD & SETTINGS ---
    with st.sidebar:
        st.header("📂 Data Source")
        uploaded_files = st.file_uploader(
            "Upload WintWealth Excel Report(s)",
            type=["xlsx", "xls"],
            accept_multiple_files=True,
            help="Upload WintWealth_Master_Report_*.xlsx OR individual Holding/Cashflow Excel files.",
        )

        files_to_parse = []
        if uploaded_files:
            files_to_parse = uploaded_files
            st.success(f"Loaded {len(uploaded_files)} uploaded file(s)")
        else:
            repo_files = find_repo_excel_files()
            if repo_files:
                files_to_parse = repo_files
                names = ", ".join(os.path.basename(p) for p in repo_files)
                st.info(f"Auto-loaded from Git: `{names}`")

        st.divider()
        st.header("⚙️ Optimizer Parameters")
        ref_date_mode = st.radio(
            "Reference Date for Upcoming Windows",
            ["Today (IST)", "Report Date / Custom"],
            index=0,
        )
        custom_picked_date = None
        if ref_date_mode == "Report Date / Custom":
            custom_picked_date = st.date_input("Select Reference Date", value=datetime(2026, 12, 4))

        max_issuer_pct = st.slider("Single Issuer Concentration Alert (%)", 10, 40, 20, 5)
        sweep_threshold = st.number_input("Sweep FD Trigger Balance (₹)", min_value=5000, max_value=200000, value=25000, step=5000)
        sb_rate = st.number_input("Savings Bank Rate (%)", min_value=2.0, max_value=5.0, value=2.5, step=0.25)
        fd_rate = st.number_input("Sweep FD / RD Rate (%)", min_value=5.0, max_value=9.5, value=7.25, step=0.25)

    if not files_to_parse:
        st.warning(
            "👈 Upload Sandra's **WintWealth Master Report (.xlsx)** in the sidebar (or commit it to the `data/` folder in Git) to launch the terminal."
        )
        st.stop()

    metadata = load_bond_metadata()
    holdings_df, cashflows_df, investments_df, repayments_df, report_date = parse_wintwealth_files(files_to_parse)

    if holdings_df.empty and cashflows_df.empty:
        st.error("Could not find valid WintWealth tables in the uploaded file(s). Please upload the standard WintWealth Master Report or Holding/Cashflow Excel.")
        st.stop()

    holdings_df = enrich_with_metadata(holdings_df, metadata)
    cashflows_df = enrich_with_metadata(cashflows_df, metadata)

    # Determine Reference Date & Report As-Of Date
    ist_today = get_ist_today()
    report_as_of = report_date if report_date is not None else ist_today
    ref_date = pd.Timestamp(custom_picked_date) if custom_picked_date is not None else ist_today

    # --- CORE KPI CALCULATIONS ---
    total_invested = holdings_df["Total Invested"].sum() if not holdings_df.empty else 0.0
    current_value = holdings_df["Current Value"].sum() if not holdings_df.empty else 0.0
    weighted_ytm = (
        (holdings_df["YTM"] * holdings_df["Total Invested"]).sum() / total_invested
        if total_invested > 0
        else 0.0
    )
    simple_ytm = holdings_df["YTM"].mean() if not holdings_df.empty else 0.0

    health = compute_repayment_health(holdings_df, cashflows_df, repayments_df, report_as_of)

    future_cf = cashflows_df[cashflows_df["Date"] >= ref_date].copy() if not cashflows_df.empty else pd.DataFrame()
    inflow_30d = future_cf[future_cf["Date"] <= ref_date + pd.Timedelta(days=30)]["Amount in Bank"].sum() if not future_cf.empty else 0.0
    total_upcoming_net = future_cf["Amount in Bank"].sum() if not future_cf.empty else 0.0
    total_upcoming_int_net = future_cf["Interest Paid (After TDS deduction)"].sum() if not future_cf.empty else 0.0

    # --- TOP 5 KPI METRICS ---
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total Invested", f"₹{total_invested:,.0f}", f"Curr: ₹{current_value:,.0f}")
    k2.metric("Weighted Avg YTM", f"{weighted_ytm:.2f}%", f"Simple Avg: {simple_ytm:.2f}%")
    k3.metric(
        "On-Time Repayments",
        f"{health['on_time_pct']:.1f}%",
        f"{health['paid_count']} Paid • {health['overdue_count']} Overdue",
    )
    k4.metric("Next 30 Days Inflow", f"₹{inflow_30d:,.0f}", f"From {ref_date.strftime('%d %b %Y')}")
    k5.metric("Total Upcoming Net", f"₹{total_upcoming_net:,.0f}", f"Net Int: ₹{total_upcoming_int_net:,.0f}")

    # --- CONCENTRATION ALERT CHECK ---
    if not holdings_df.empty and total_invested > 0:
        issuer_conc = holdings_df.groupby("Name Of Bond")["Total Invested"].sum() / total_invested * 100
        over_limit = issuer_conc[issuer_conc > max_issuer_pct]
        if not over_limit.empty:
            alerts_str = ", ".join([f"**{k}** ({v:.1f}%)" for k, v in over_limit.items()])
            st.warning(f"⚠️ **Issuer Concentration Alert (>{max_issuer_pct}% cap):** {alerts_str}")

    st.divider()

    # --- MAIN TABS ---
    tab_day, tab_ai, tab_month, tab_ytm, tab_opt, tab_tax, tab_meta = st.tabs(
        [
            "💸 Next Payouts & On-Time %",
            "🤖 AI Beat-the-FD Lab",
            "📅 Monthly Cashflow",
            "📊 YTM, Ratings & Categories",
            "🏦 Sweep FD & RD Optimizer",
            "📜 Past Payouts & TDS",
            "⚙️ Edit Ratings",
        ]
    )

    # =========================================================================
    # TAB 1: DAY-BY-DAY PAYOUTS & ON-TIME TRACK RECORD
    # =========================================================================
    with tab_day:
        if future_cf.empty:
            st.info("No upcoming payouts found after the selected reference date.")
        else:
            daily_all = (
                future_cf.groupby("Date", as_index=False)
                .agg(
                    Net_Bank=("Amount in Bank", "sum"),
                    Principal=("Principal Repaid", "sum"),
                    Net_Interest=("Interest Paid (After TDS deduction)", "sum"),
                    Bonds=("Name Of Bond", lambda x: ", ".join(dict.fromkeys(x))),
                    Payout_Count=("ISIN", "count"),
                )
                .sort_values("Date")
                .reset_index(drop=True)
            )
            daily_all["Days_Away"] = (daily_all["Date"] - ref_date).dt.days

            # 1A. NEXT 4 EXACT PAYOUT DAY CARDS
            st.subheader("🔔 Next Coming Credits (Day-by-Day)")
            next_cards = daily_all.head(4)
            card_cols = st.columns(len(next_cards))

            for idx, (_, row) in enumerate(next_cards.iterrows()):
                is_principal = row["Principal"] > 0
                card_cls = "payout-card payout-card-principal" if is_principal else "payout-card"
                countdown = format_countdown(int(row["Days_Away"]))
                type_badge = (
                    f"Principal ₹{row['Principal']:,.0f} + Interest ₹{row['Net_Interest']:,.0f}"
                    if is_principal
                    else "Monthly / Coupon Interest (Post-TDS)"
                )
                card_cols[idx].markdown(
                    f"""
                    <div class="{card_cls}">
                        <div class="payout-date">
                            {row['Date'].strftime('%a, %d %b %Y')}
                            <span class="payout-days">{countdown}</span>
                        </div>
                        <div class="payout-amt">₹{row['Net_Bank']:,.2f}</div>
                        <div class="payout-bonds"><b>{row['Bonds']}</b></div>
                        <div class="payout-tag">{type_badge}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            st.write("")

            # 1B. INTERACTIVE DAY-BY-DAY BAR CHART
            ctrl1, ctrl2 = st.columns([2, 3])
            with ctrl1:
                window_choice = st.radio(
                    "Show Payout Days For:",
                    ["Next 30 Days", "Next 60 Days", "Next 90 Days", "Next 180 Days"],
                    index=1,
                    horizontal=True,
                )
            days_map = {
                "Next 30 Days": 30,
                "Next 60 Days": 60,
                "Next 90 Days": 90,
                "Next 180 Days": 180,
            }
            win_days = days_map[window_choice]
            daily_win = daily_all[daily_all["Days_Away"] <= win_days].copy()

            with ctrl2:
                st.markdown(
                    f"""
                    <div style="text-align:right; padding-top:10px; color:#cbd5e1;">
                        <b>{len(daily_win)} payout days</b> in {window_choice.lower()} totaling
                        <span style="color:#00c853; font-size:1.25rem; font-weight:700;">₹{daily_win['Net_Bank'].sum():,.2f}</span>
                        (Principal: ₹{daily_win['Principal'].sum():,.0f} | Net Interest: ₹{daily_win['Net_Interest'].sum():,.0f})
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            if daily_win.empty:
                st.info(f"No payouts scheduled in the {window_choice.lower()}.")
            else:
                daily_win["Date_Label"] = daily_win["Date"].dt.strftime("%d %b '%y")

                fig_daily = go.Figure()
                fig_daily.add_trace(
                    go.Bar(
                        x=daily_win["Date_Label"],
                        y=daily_win["Net_Interest"],
                        name="Net Interest (Post-TDS)",
                        marker_color="#38bdf8",
                        customdata=daily_win[["Bonds", "Net_Bank", "Days_Away"]],
                        hovertemplate=(
                            "<b>%{x}</b> (In %{customdata[2]} days)<br>"
                            "Bonds: %{customdata[0]}<br>"
                            "Net Interest: ₹%{y:,.2f}<br>"
                            "Day Total: ₹%{customdata[1]:,.2f}<extra></extra>"
                        ),
                    )
                )
                fig_daily.add_trace(
                    go.Bar(
                        x=daily_win["Date_Label"],
                        y=daily_win["Principal"],
                        name="Principal Repaid",
                        marker_color="#00c853",
                        customdata=daily_win[["Bonds", "Net_Bank", "Days_Away"]],
                        hovertemplate=(
                            "<b>%{x}</b> (In %{customdata[2]} days)<br>"
                            "Bonds: %{customdata[0]}<br>"
                            "Principal: ₹%{y:,.2f}<br>"
                            "Day Total: ₹%{customdata[1]:,.2f}<extra></extra>"
                        ),
                    )
                )
                fig_daily.add_trace(
                    go.Scatter(
                        x=daily_win["Date_Label"],
                        y=daily_win["Net_Bank"],
                        mode="text",
                        text=[f"₹{v:,.0f}" for v in daily_win["Net_Bank"]],
                        textposition="top center",
                        textfont=dict(color="#f8fafc", size=12),
                        showlegend=False,
                        hoverinfo="skip",
                    )
                )
                max_val = daily_win["Net_Bank"].max()
                fig_daily.update_layout(
                    barmode="stack",
                    title=f"Exact Payouts by Day ({window_choice})",
                    template="plotly_dark",
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    xaxis_title="Exact Credit Date",
                    yaxis_title="Amount Coming to Bank (₹)",
                    yaxis=dict(range=[0, max_val * 1.18]),
                    hovermode="x unified",
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                )
                st.plotly_chart(fig_daily, use_container_width=True)

                # 1C. SIMPLE "WHICH DAY -> WHAT AMOUNT" TABLE
                st.subheader(f"🗓️ Simple Day-by-Day Credit Schedule ({window_choice})")
                simple_tbl = daily_win[
                    ["Date", "Days_Away", "Net_Bank", "Net_Interest", "Principal", "Bonds"]
                ].copy()
                simple_tbl["When"] = simple_tbl["Days_Away"].apply(format_countdown)
                simple_tbl["Date"] = simple_tbl["Date"].dt.strftime("%a, %d-%b-%Y")
                simple_tbl = simple_tbl.rename(
                    columns={
                        "Net_Bank": "Total to Bank (₹)",
                        "Net_Interest": "Net Interest (₹)",
                        "Principal": "Principal (₹)",
                        "Bonds": "Paying Bond(s)",
                    }
                )[["Date", "When", "Total to Bank (₹)", "Net Interest (₹)", "Principal (₹)", "Paying Bond(s)"]]

                st.dataframe(
                    simple_tbl.style.format(
                        {
                            "Total to Bank (₹)": "₹{:,.2f}",
                            "Net Interest (₹)": "₹{:,.2f}",
                            "Principal (₹)": "₹{:,.2f}",
                        }
                    ),
                    use_container_width=True,
                    hide_index=True,
                )

        st.divider()

        # 1D. REPAYMENT RELIABILITY & ON-TIME PERCENTAGE SCORECARD
        st.subheader("✅ Repayment Track Record & On-Time Percentage")

        banner_cls = "repay-banner" if health["overdue_count"] == 0 else "repay-banner-warn"
        headline_icon = "✅" if health["overdue_count"] == 0 else "⚠️"
        st.markdown(
            f"""
            <div class="{banner_cls}">
                <span style="font-size:1.25rem; font-weight:700; color:#f8fafc;">
                    {headline_icon} {health['on_time_pct']:.1f}% Repayments On Time
                </span>
                <span style="color:#cbd5e1; margin-left:12px;">
                    <b>{health['paid_count']}</b> of <b>{health['paid_count'] + health['overdue_count']}</b> due payouts received on schedule
                    (<b>{health['overdue_count']}</b> overdue as of report date {report_as_of.strftime('%d %b %Y')})
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        p1, p2 = st.columns([2, 1])
        with p1:
            st.caption(
                f"On-Time Reliability Score ({health['paid_count']} received / {health['paid_count'] + health['overdue_count']} due)"
            )
            st.progress(min(max(health["on_time_pct"] / 100.0, 0.0), 1.0))
        with p2:
            st.caption(
                f"Portfolio Cashflow Collected So Far: **₹{health['received_amt']:,.0f}** of **₹{health['lifecycle_total']:,.0f}** (**{health['lifecycle_pct']:.2f}%**)"
            )
            st.progress(min(max(health["lifecycle_pct"] / 100.0, 0.0), 1.0))

        if not health["scorecard_df"].empty:
            st.dataframe(
                health["scorecard_df"]
                .style.format(
                    {
                        "On-Time %": "{:.1f}%",
                        "Net Received": "₹{:,.2f}",
                    },
                    na_rep="—",
                )
                .map(status_color, subset=["Status"]),
                use_container_width=True,
                hide_index=True,
            )

    # =========================================================================
    # TAB 2: AI BEAT-THE-FD ANALYTICS LAB
    # =========================================================================
    with tab_ai:
        if AI_MODULE_AVAILABLE:
            render_ai_analytics_tab(
                holdings_df,
                cashflows_df,
                ref_date,
                sb_rate,
                fd_rate,
                max_issuer_pct,
            )
        else:
            st.warning(
                "⚠️ `ai_analytics.py` was not found in your repository. "
                "Add `ai_analytics.py` (and `requests` + `vaderSentiment` in `requirements.txt`) to unlock the AI Beat-the-FD Lab."
            )

    # =========================================================================
    # TAB 3: MONTHLY CASHFLOW OVERVIEW
    # =========================================================================
    with tab_month:
        if future_cf.empty:
            st.info("No upcoming cashflows found after the selected reference date.")
        else:
            f_col1, f_col2, f_col3 = st.columns(3)
            with f_col1:
                horizon = st.selectbox(
                    "Filter Time Horizon",
                    ["All Upcoming", "Next 30 Days", "Next 60 Days", "Next 90 Days", "Next 180 Days", "Next 365 Days"],
                )
            with f_col2:
                issuers = ["All Issuers"] + sorted(future_cf["Name Of Bond"].unique().tolist())
                sel_issuer = st.selectbox("Filter by Issuer", issuers)
            with f_col3:
                tx_types = ["All Types"] + sorted(future_cf["Transactiontype"].dropna().unique().tolist())
                sel_type = st.selectbox("Filter by Payout Type", tx_types)

            filtered_cf = future_cf.copy()
            horizon_days = {
                "Next 30 Days": 30,
                "Next 60 Days": 60,
                "Next 90 Days": 90,
                "Next 180 Days": 180,
                "Next 365 Days": 365,
            }
            if horizon in horizon_days:
                filtered_cf = filtered_cf[filtered_cf["Date"] <= ref_date + pd.Timedelta(days=horizon_days[horizon])]
            if sel_issuer != "All Issuers":
                filtered_cf = filtered_cf[filtered_cf["Name Of Bond"] == sel_issuer]
            if sel_type != "All Types":
                filtered_cf = filtered_cf[filtered_cf["Transactiontype"] == sel_type]

            s1, s2, s3, s4 = st.columns(4)
            s1.metric("Filtered Net Bank Credit", f"₹{filtered_cf['Amount in Bank'].sum():,.2f}")
            s2.metric("Principal Maturing", f"₹{filtered_cf['Principal Repaid'].sum():,.2f}")
            s3.metric("Net Interest (Post-TDS)", f"₹{filtered_cf['Interest Paid (After TDS deduction)'].sum():,.2f}")
            s4.metric("TDS Deducted (10%)", f"₹{filtered_cf['TDS'].sum():,.2f}")

            monthly_cf = filtered_cf.copy()
            monthly_cf["Month_Sort"] = monthly_cf["Date"].dt.to_period("M")
            monthly_grp = (
                monthly_cf.groupby("Month_Sort", as_index=False)
                .agg(
                    {
                        "Principal Repaid": "sum",
                        "Interest Paid (After TDS deduction)": "sum",
                        "Amount in Bank": "sum",
                    }
                )
                .sort_values("Month_Sort")
            )
            monthly_grp["Month"] = monthly_grp["Month_Sort"].dt.strftime("%b %Y")

            fig_cf = go.Figure()
            fig_cf.add_trace(
                go.Bar(
                    x=monthly_grp["Month"],
                    y=monthly_grp["Interest Paid (After TDS deduction)"],
                    name="Net Interest (Post-TDS)",
                    marker_color="#38bdf8",
                )
            )
            fig_cf.add_trace(
                go.Bar(
                    x=monthly_grp["Month"],
                    y=monthly_grp["Principal Repaid"],
                    name="Principal Repaid",
                    marker_color="#00c853",
                )
            )
            fig_cf.update_layout(
                barmode="stack",
                title="Monthly Upcoming Cashflow Breakdown (Principal vs. Net Interest)",
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis_title="Amount in Bank (₹)",
                hovermode="x unified",
            )
            st.plotly_chart(fig_cf, use_container_width=True)

            st.subheader("📋 Granular Per-Tranche Payout Schedule")
            display_cf = filtered_cf[
                [
                    "Date",
                    "Name Of Bond",
                    "ISIN",
                    "Rating",
                    "Category",
                    "Transactiontype",
                    "Principal Repaid",
                    "Interest Paid (Before TDS deduction)",
                    "TDS",
                    "Interest Paid (After TDS deduction)",
                    "Amount in Bank",
                ]
            ].copy()
            display_cf["Days Away"] = (display_cf["Date"] - ref_date).dt.days
            display_cf["Date"] = display_cf["Date"].dt.strftime("%d-%b-%Y")

            st.dataframe(
                display_cf.style.format(
                    {
                        "Principal Repaid": "₹{:,.2f}",
                        "Interest Paid (Before TDS deduction)": "₹{:,.2f}",
                        "TDS": "₹{:,.2f}",
                        "Interest Paid (After TDS deduction)": "₹{:,.2f}",
                        "Amount in Bank": "₹{:,.2f}",
                    }
                ).map(rating_color, subset=["Rating"]),
                use_container_width=True,
                hide_index=True,
            )

    # =========================================================================
    # TAB 4: YTM, RATINGS & BOND CATEGORIES
    # =========================================================================
    with tab_ytm:
        if holdings_df.empty:
            st.info("No Holding Statement found in the uploaded file(s).")
        else:
            h_df = holdings_df.copy()
            h_df["Days to Maturity"] = (h_df["Maturity Date"] - ref_date).dt.days
            h_df["Portfolio Weight (%)"] = (h_df["Total Invested"] / total_invested) * 100

            c_left, c_mid, c_right = st.columns(3)

            with c_left:
                rat_grp = h_df.groupby("Rating", as_index=False)["Total Invested"].sum()
                fig_rat = px.pie(
                    rat_grp,
                    values="Total Invested",
                    names="Rating",
                    hole=0.48,
                    title="Allocation by Credit Rating",
                    color_discrete_sequence=px.colors.qualitative.Set2,
                )
                fig_rat.update_layout(
                    template="plotly_dark",
                    paper_bgcolor="rgba(0,0,0,0)",
                    margin=dict(t=40, b=10, l=10, r=10),
                )
                fig_rat.update_traces(textposition="inside", textinfo="percent+label")
                st.plotly_chart(fig_rat, use_container_width=True)

            with c_mid:
                cat_grp = h_df.groupby("Category", as_index=False)["Total Invested"].sum()
                fig_cat = px.pie(
                    cat_grp,
                    values="Total Invested",
                    names="Category",
                    hole=0.48,
                    title="Allocation by Bond Category",
                    color_discrete_sequence=px.colors.qualitative.Prism,
                )
                fig_cat.update_layout(
                    template="plotly_dark",
                    paper_bgcolor="rgba(0,0,0,0)",
                    margin=dict(t=40, b=10, l=10, r=10),
                )
                fig_cat.update_traces(textposition="inside", textinfo="percent+label")
                st.plotly_chart(fig_cat, use_container_width=True)

            with c_right:
                iss_grp = h_df.groupby("Name Of Bond", as_index=False)["Total Invested"].sum()
                fig_iss = px.pie(
                    iss_grp,
                    values="Total Invested",
                    names="Name Of Bond",
                    hole=0.48,
                    title="Issuer Exposure",
                    color_discrete_sequence=px.colors.qualitative.Pastel,
                )
                fig_iss.update_layout(
                    template="plotly_dark",
                    paper_bgcolor="rgba(0,0,0,0)",
                    margin=dict(t=40, b=10, l=10, r=10),
                )
                fig_iss.update_traces(textposition="inside", textinfo="percent+label")
                st.plotly_chart(fig_iss, use_container_width=True)

            fig_ytm = px.scatter(
                h_df,
                x="Maturity Date",
                y="YTM",
                size="Total Invested",
                color="Rating",
                hover_name="Name Of Bond",
                hover_data=["ISIN", "Category", "Total Invested", "Days to Maturity"],
                title="Individual Bond YTM vs. Maturity Date (Bubble Size = Invested Capital)",
                template="plotly_dark",
            )
            fig_ytm.add_hline(
                y=weighted_ytm,
                line_dash="dash",
                line_color="#38bdf8",
                annotation_text=f"Weighted Avg YTM: {weighted_ytm:.2f}%",
            )
            fig_ytm.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig_ytm, use_container_width=True)

            st.subheader("📑 Individual Bond & Tranche Metrics")
            show_cols = [
                "Name Of Bond",
                "ISIN",
                "Rating",
                "Category",
                "Security",
                "Units",
                "Total Invested",
                "Current Value",
                "Portfolio Weight (%)",
                "YTM",
                "Maturity Date",
                "Days to Maturity",
                "Interest Repayment Type",
                "Principal Repayment Type",
            ]
            disp_h = h_df[show_cols].sort_values("Maturity Date").copy()
            disp_h["Maturity Date"] = disp_h["Maturity Date"].dt.strftime("%d-%b-%Y")

            st.dataframe(
                disp_h.style.format(
                    {
                        "Units": "{:.0f}",
                        "Total Invested": "₹{:,.2f}",
                        "Current Value": "₹{:,.2f}",
                        "Portfolio Weight (%)": "{:.1f}%",
                        "YTM": "{:.2f}%",
                    }
                ).map(rating_color, subset=["Rating"]),
                use_container_width=True,
                hide_index=True,
            )

    # =========================================================================
    # TAB 5: SWEEP FD & RD OPTIMIZER
    # =========================================================================
    with tab_opt:
        st.subheader("🏦 Sweep FD & Recurring Deposit (RD) Optimization Engine")
        st.caption(
            "Separates predictable monthly coupon interest from lump-sum principal maturities so Sandra can size an automated RD and sweep idle spikes into higher-yield FDs."
        )

        if future_cf.empty:
            st.info("Upload Upcoming Cashflow data to generate Sweep FD & RD recommendations.")
        else:
            next_12m = future_cf[future_cf["Date"] <= ref_date + pd.Timedelta(days=365)].copy()
            next_12m["Month_Period"] = next_12m["Date"].dt.to_period("M")

            m_summary = (
                next_12m.groupby("Month_Period", as_index=False)
                .agg(
                    {
                        "Interest Paid (After TDS deduction)": "sum",
                        "Principal Repaid": "sum",
                        "Amount in Bank": "sum",
                    }
                )
                .sort_values("Month_Period")
            )
            m_summary["Month"] = m_summary["Month_Period"].dt.strftime("%b %Y")
            m_summary["Sweepable Surplus (>Trigger)"] = (m_summary["Amount in Bank"] - sweep_threshold).clip(lower=0.0)
            m_summary["Recommended Action"] = m_summary.apply(
                lambda r: (
                    "Auto-Sweep FD + Reinvest Principal"
                    if r["Principal Repaid"] > 0
                    else ("Sweep Surplus to MOD/FD" if r["Amount in Bank"] >= sweep_threshold else "Feed Monthly RD / Hold")
                ),
                axis=1,
            )

            min_monthly_int = m_summary["Interest Paid (After TDS deduction)"].min() if not m_summary.empty else 0.0
            avg_monthly_int = m_summary["Interest Paid (After TDS deduction)"].mean() if not m_summary.empty else 0.0
            safe_rd_amount = int((min_monthly_int // 500) * 500)

            next_12m["DayOfMonth"] = next_12m["Date"].dt.day
            latest_payout_day = int(next_12m["DayOfMonth"].max()) if not next_12m.empty else 25
            recommended_rd_day = min(max(latest_payout_day + 2, 25), 28)

            total_12m_inflow = m_summary["Amount in Bank"].sum()
            avg_idle_pool = total_12m_inflow / 2.0
            annual_drag = avg_idle_pool * ((fd_rate - sb_rate) / 100.0)

            o1, o2, o3, o4 = st.columns(4)
            o1.metric("Min Monthly Net Interest", f"₹{min_monthly_int:,.0f}", f"Avg: ₹{avg_monthly_int:,.0f}/mo")
            o2.metric("Safe Auto-RD Size", f"₹{safe_rd_amount:,}/mo", f"Debit on {recommended_rd_day}th of month")
            o3.metric("12-Mo Principal Maturities", f"₹{m_summary['Principal Repaid'].sum():,.0f}", "Requires Sweep FD / Re-buy")
            o4.metric("Est. Annual Cash-Drag Saved", f"₹{annual_drag:,.0f}/yr", f"{fd_rate:.2f}% RD/FD vs {sb_rate:.2f}% SB")

            st.markdown(
                f"""
                <div class="alert-card">
                    <strong>💡 Actionable Bank Setup for Sandra:</strong><br/>
                    1. <b>Monthly RD Standing Instruction:</b> Set a recurring deposit of <b>₹{safe_rd_amount:,}/month</b> debited on the <b>{recommended_rd_day}th</b> of every month (after all 1st–{latest_payout_day}th bond coupons have settled).<br/>
                    2. <b>Auto-Sweep / MOD Threshold:</b> Enable Auto-Sweep FD above <b>₹{sweep_threshold:,}</b> so lump-sum principal repayments immediately earn <b>{fd_rate:.2f}%</b> instead of sitting idle at <b>{sb_rate:.2f}%</b> until you pick the next bond.
                </div>
                """,
                unsafe_allow_html=True,
            )

            st.dataframe(
                m_summary[
                    [
                        "Month",
                        "Interest Paid (After TDS deduction)",
                        "Principal Repaid",
                        "Amount in Bank",
                        "Sweepable Surplus (>Trigger)",
                        "Recommended Action",
                    ]
                ].style.format(
                    {
                        "Interest Paid (After TDS deduction)": "₹{:,.2f}",
                        "Principal Repaid": "₹{:,.2f}",
                        "Amount in Bank": "₹{:,.2f}",
                        "Sweepable Surplus (>Trigger)": "₹{:,.2f}",
                    }
                ),
                use_container_width=True,
                hide_index=True,
            )

    # =========================================================================
    # TAB 6: PAST REPAYMENTS & TAX / TDS LEDGER
    # =========================================================================
    with tab_tax:
        col_tax1, col_tax2 = st.columns(2)
        with col_tax1:
            st.subheader("✅ Repayments Already Received")
            if repayments_df.empty:
                st.info("No past repayments recorded yet.")
            else:
                r1, r2, r3 = st.columns(3)
                r1.metric("Net Interest Credited", f"₹{repayments_df['Interest Paid (After TDS Deduction)'].sum():,.2f}")
                r2.metric("Gross Interest", f"₹{repayments_df['Interest Paid (Before TDS Deduction)'].sum():,.2f}")
                r3.metric("TDS Deducted (26AS)", f"₹{repayments_df['TDS Deducted'].sum():,.2f}")

                rep_disp = repayments_df.copy()
                rep_disp["Date"] = rep_disp["Date"].dt.strftime("%d-%b-%Y")
                st.dataframe(
                    rep_disp.style.format(
                        {
                            "Amount in Bank": "₹{:,.2f}",
                            "Principal Repaid": "₹{:,.2f}",
                            "Interest Paid (Before TDS Deduction)": "₹{:,.2f}",
                            "Interest Paid (After TDS Deduction)": "₹{:,.2f}",
                            "TDS Deducted": "₹{:,.2f}",
                        }
                    ),
                    use_container_width=True,
                    hide_index=True,
                )

        with col_tax2:
            st.subheader("🧾 Purchase Ledger & ITR Acquisition Cost")
            if investments_df.empty:
                st.info("No Investment Summary Report sheet found.")
            else:
                total_acq_cost = investments_df["Acquisition Cost*"].sum()
                st.metric(
                    "Deductible Acquisition Cost (Accrued Interest Paid)",
                    f"₹{total_acq_cost:,.2f}",
                    help="Per WintWealth tax rules, accrued interest paid at purchase can be offset against first coupon interest when filing ITR.",
                )
                inv_disp = investments_df[
                    [
                        "Date of Investment",
                        "Bond Name",
                        "ISIN",
                        "No. Of Units",
                        "Invested Amount",
                        "Face Value",
                        "Acquisition Cost*",
                        "XIRR",
                    ]
                ].copy()
                inv_disp["Date of Investment"] = inv_disp["Date of Investment"].dt.strftime("%d-%b-%Y")
                st.dataframe(
                    inv_disp.style.format(
                        {
                            "Invested Amount": "₹{:,.2f}",
                            "Face Value": "₹{:,.0f}",
                            "Acquisition Cost*": "₹{:,.2f}",
                            "XIRR": "{:.2f}%",
                        }
                    ),
                    use_container_width=True,
                    hide_index=True,
                )

    # =========================================================================
    # TAB 7: METADATA EDITOR (RATINGS & CATEGORIES)
    # =========================================================================
    with tab_meta:
        st.subheader("⚙️ Manage Credit Ratings & Bond Categories")
        st.caption(
            "Edit ratings or categories below when Sandra buys new bonds, then download `bond_metadata.json` and commit it to GitHub."
        )

        meta_rows = []
        seen_isins = set()
        for isin, info in metadata.items():
            seen_isins.add(isin)
            meta_rows.append(
                {
                    "ISIN": isin,
                    "Issuer": info.get("issuer", ""),
                    "Rating": info.get("rating", "Unrated"),
                    "Agency": info.get("agency", ""),
                    "Category": info.get("category", "Uncategorized"),
                    "Security": info.get("security", "Senior Secured NCD"),
                }
            )

        if not holdings_df.empty:
            for _, row in holdings_df[["ISIN", "Name Of Bond"]].drop_duplicates().iterrows():
                if row["ISIN"] not in seen_isins:
                    meta_rows.append(
                        {
                            "ISIN": row["ISIN"],
                            "Issuer": row["Name Of Bond"],
                            "Rating": "Unrated",
                            "Agency": "-",
                            "Category": "Uncategorized",
                            "Security": "Senior Secured NCD",
                        }
                    )

        edited_df = st.data_editor(pd.DataFrame(meta_rows), num_rows="dynamic", use_container_width=True)

        updated_meta = {}
        for _, r in edited_df.iterrows():
            isin_key = str(r.get("ISIN", "")).strip()
            if isin_key:
                updated_meta[isin_key] = {
                    "issuer": str(r.get("Issuer", "")).strip(),
                    "category": str(r.get("Category", "")).strip(),
                    "security": str(r.get("Security", "")).strip(),
                    "rating": str(r.get("Rating", "")).strip(),
                    "agency": str(r.get("Agency", "")).strip(),
                }

        st.download_button(
            label="💾 Download Updated bond_metadata.json for Git",
            data=json.dumps(updated_meta, indent=4),
            file_name="bond_metadata.json",
            mime="application/json",
        )


if __name__ == "__main__":
    main()
