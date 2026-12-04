import urllib.parse
import xml.etree.ElementTree as ET
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    VADER_AVAILABLE = True
except ImportError:
    VADER_AVAILABLE = False

# Credit-risk keywords weighted heavily for Indian NBFC / Corporate Bond monitoring
RED_FLAG_KEYWORDS = [
    "default", "downgrade", "negative outlook", "rating watch", "rbi ban",
    "rbi action", "rbi restriction", "penalty", "npa", "gnpa", "stress",
    "delinquency", "liquidity crunch", "insolvency", "fraud", "moratorium",
    "credit cost", "asset quality", "write-off", "delay", "regulatory"
]

POSITIVE_KEYWORDS = [
    "upgrade", "rating upgraded", "fundraise", "capital infusion", "profit rises",
    "net profit jumps", "strong growth", "positive outlook", "healthy", "q2 profit", "q3 profit"
]

# Expected annualized credit-loss haircut (%) by rating tier for risk-adjusted alpha
RATING_RISK_PENALTY = {
    "AAA": 0.05, "AA+": 0.15, "AA": 0.25, "AA-": 0.40,
    "A+": 0.70, "A": 1.00, "A-": 1.35,
    "BBB+": 2.00, "BBB": 2.75, "BBB-": 3.75, "Unrated": 4.50
}


def extract_base_rating(rating_str):
    if not isinstance(rating_str, str):
        return "Unrated"
    for tier in ["AAA", "AA+", "AA-", "AA", "A+", "A-", "A", "BBB+", "BBB-", "BBB"]:
        if tier in rating_str.upper():
            return tier
    return "Unrated"


@st.cache_data(ttl=14400)
def scan_issuer_credit_news(issuers_list):
    """Fetches recent Google News RSS headlines per NBFC issuer & runs NLP credit-risk scoring."""
    analyzer = SentimentIntensityAnalyzer() if VADER_AVAILABLE else None
    results = []

    for issuer in issuers_list:
        clean_name = issuer.split("(")[0].strip()
        query = urllib.parse.quote(f'"{clean_name}" (bond OR rating OR RBI OR NPA OR credit OR results OR NBFC)')
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"

        headlines = []
        red_flags = 0
        pos_flags = 0
        scores = []

        try:
            resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
            if resp.status_code == 200:
                root = ET.fromstring(resp.content)
                items = root.findall(".//item")[:6]
                for item in items:
                    title = item.findtext("title", default="").strip()
                    pub_date = item.findtext("pubDate", default="")[:16]
                    link = item.findtext("link", default="")
                    if not title:
                        continue
                    tl = title.lower()
                    matched_red = [kw for kw in RED_FLAG_KEYWORDS if kw in tl]
                    matched_pos = [kw for kw in POSITIVE_KEYWORDS if kw in tl]
                    red_flags += len(matched_red)
                    pos_flags += len(matched_pos)

                    vader_score = analyzer.polarity_scores(title)["compound"] if analyzer else 0.0
                    # Adjust NLP score strongly if credit-specific red flags appear
                    adj_score = vader_score - (0.35 * len(matched_red)) + (0.20 * len(matched_pos))
                    scores.append(adj_score)
                    headlines.append({
                        "title": title,
                        "date": pub_date,
                        "link": link,
                        "flags": matched_red,
                        "score": adj_score,
                    })
        except Exception:
            pass

        avg_score = float(np.mean(scores)) if scores else 0.0
        if red_flags >= 2 or avg_score <= -0.25:
            signal = "🔴 Credit Watch"
        elif red_flags == 1 or avg_score < -0.05:
            signal = "🟡 Monitor"
        elif headlines:
            signal = "🟢 Stable"
        else:
            signal = "⚪ Quiet (No Recent News)"

        results.append({
            "Issuer": issuer,
            "Credit Signal": signal,
            "NLP Score": round(avg_score, 2),
            "Red-Flag Hits": red_flags,
            "Headlines Found": len(headlines),
            "Top Headline": headlines[0]["title"] if headlines else "No recent credit/rating news",
            "All Headlines": headlines,
        })

    return results


def compute_portfolio_mirr_vs_fd(holdings_df, cashflows_df, ref_date, sb_rate, fd_rate, rollover_rate=11.0):
    """Computes true realized portfolio MIRR under 3 cash reinvestment speeds vs FD benchmark."""
    if holdings_df.empty or cashflows_df.empty:
        return None, pd.DataFrame()

    future_cf = cashflows_df[cashflows_df["Date"] >= ref_date].copy()
    if future_cf.empty:
        return None, pd.DataFrame()

    future_cf["Gross_CF"] = future_cf["Principal Repaid"] + future_cf["Interest Paid (Before TDS deduction)"]
    end_date = future_cf["Date"].max()
    horizon_yrs = max((end_date - ref_date).days / 365.25, 0.1)
    total_curr = holdings_df["Current Value"].sum()

    # Portfolio-level scenarios
    fd_eff = ((1 + (fd_rate / 100.0) / 4) ** 4 - 1) * 100.0
    fd_fv = total_curr * ((1 + (fd_rate / 100.0) / 4) ** (4 * horizon_yrs))

    scenarios = []
    for label, rate_pct in [
        (f"Bonds + Idle Savings ({sb_rate:.2f}%)", sb_rate),
        (f"Benchmark Cumulative FD ({fd_rate:.2f}%)", None),
        (f"Bonds + Sweep FD/RD ({fd_rate:.2f}%)", fd_rate),
        (f"Bonds + Reinvested ({rollover_rate:.1f}%)", rollover_rate),
    ]:
        if rate_pct is None:
            fv = fd_fv
            eff_yield = fd_eff
        else:
            r = rate_pct / 100.0
            yrs_rem = (end_date - future_cf["Date"]).dt.days / 365.25
            fv = (future_cf["Gross_CF"] * ((1 + r) ** yrs_rem)).sum()
            eff_yield = ((fv / total_curr) ** (1 / horizon_yrs) - 1) * 100.0
        profit = fv - total_curr
        scenarios.append({
            "Strategy": label,
            "True Realized Yield (%)": eff_yield,
            "Projected Value (₹)": fv,
            "Pre-Tax Profit (₹)": profit,
            "Alpha vs FD (₹)": profit - (fd_fv - total_curr),
        })

    # Per-ISIN Cash-Drag Audit
    hs_isin = holdings_df.groupby(
        ["Name Of Bond", "ISIN", "Rating", "Principal Repayment Type", "Interest Repayment Type"],
        as_index=False,
    ).agg(
        Current_Value=("Current Value", "sum"),
        Total_Invested=("Total Invested", "sum"),
        YTM=("YTM", lambda s: np.average(s, weights=holdings_df.loc[s.index, "Total Invested"])),
    )

    bond_rows = []
    for _, r in hs_isin.iterrows():
        sub = future_cf[future_cf["ISIN"] == r["ISIN"]]
        if sub.empty or r["Current_Value"] <= 0:
            continue
        mat = sub["Date"].max()
        t_yrs = (mat - ref_date).days / 365.25
        if t_yrs <= 0.05:
            continue
        yrs_rem = (mat - sub["Date"]).dt.days / 365.25
        fv_sb = (sub["Gross_CF"] * ((1 + sb_rate / 100.0) ** yrs_rem)).sum()
        fv_rd = (sub["Gross_CF"] * ((1 + fd_rate / 100.0) ** yrs_rem)).sum()
        mirr_sb = ((fv_sb / r["Current_Value"]) ** (1 / t_yrs) - 1) * 100.0
        mirr_rd = ((fv_rd / r["Current_Value"]) ** (1 / t_yrs) - 1) * 100.0
        drag_bps = max((r["YTM"] - mirr_sb) * 100.0, 0.0)
        risk_pen = RATING_RISK_PENALTY.get(extract_base_rating(r["Rating"]), 2.0)
        risk_adj_alpha = mirr_rd - fd_eff - risk_pen

        bond_rows.append({
            "Bond": r["Name Of Bond"],
            "Rating": r["Rating"],
            "Payout Structure": f"{r['Principal Repayment Type']} / {r['Interest Repayment Type']}",
            "Headline YTM (%)": r["YTM"],
            f"MIRR @ {sb_rate:.1f}% SB (%)": mirr_sb,
            f"MIRR @ {fd_rate:.1f}% RD (%)": mirr_rd,
            "Cash Drag (bps)": drag_bps,
            "Risk-Adj Alpha vs FD (%)": risk_adj_alpha,
        })

    return pd.DataFrame(scenarios), pd.DataFrame(bond_rows).sort_values("Cash Drag (bps)", ascending=False)


def render_ai_analytics_tab(holdings_df, cashflows_df, ref_date, sb_rate, fd_rate, max_issuer_pct):
    """Renders the complete AI Beat-the-FD Analytics Lab tab."""
    st.subheader("🤖 AI & Quant Beat-the-FD Analytics Lab")
    st.caption(
        "Three engines designed to protect and maximize Sandra's spread over Bank FDs: "
        "(1) True MIRR Cash-Drag Detector, (2) Pre-Buy WintWealth Deal Scorer, and (3) Live AI Credit-Risk News Radar."
    )

    # -------------------------------------------------------------------------
    # SECTION 1: TRUE MIRR vs FD BENCHMARK
    # -------------------------------------------------------------------------
    st.markdown("### 1. True Realized Yield (MIRR) vs. Bank FD Benchmark")
    col_s1, col_s2 = st.columns([1, 2])
    with col_s1:
        fd_bench = st.number_input(
            "Compare Against Bank FD Rate (% p.a.)",
            min_value=5.5, max_value=9.5, value=float(fd_rate), step=0.25,
            help="Use 7.25% for IDFC FIRST Bank or 8.00% for Small Finance Banks (ESAF / Ujjivan)."
        )
        rollover_rate = st.number_input(
            "Assumed Future Bond Rollover YTM (%)",
            min_value=8.0, max_value=14.0, value=11.0, step=0.25,
        )

    scen_df, bond_mirr_df = compute_portfolio_mirr_vs_fd(
        holdings_df, cashflows_df, ref_date, sb_rate, fd_bench, rollover_rate
    )

    if scen_df is not None and not scen_df.empty:
        with col_s2:
            colors = ["#ff4b4b", "#94a3b8", "#38bdf8", "#00c853"]
            fig_m = go.Figure(
                go.Bar(
                    x=scen_df["Strategy"],
                    y=scen_df["True Realized Yield (%)"],
                    marker_color=colors,
                    text=[f"{v:.2f}%" for v in scen_df["True Realized Yield (%)"]],
                    textposition="outside",
                )
            )
            fig_m.update_layout(
                title="Portfolio True Realized Yield (%) Depending on Cash Channeling",
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis_title="Effective Annual Yield (%)",
                yaxis=dict(range=[0, scen_df["True Realized Yield (%)"].max() * 1.2]),
                height=340,
            )
            st.plotly_chart(fig_m, use_container_width=True)

        st.dataframe(
            scen_df.style.format({
                "True Realized Yield (%)": "{:.2f}%",
                "Projected Value (₹)": "₹{:,.0f}",
                "Pre-Tax Profit (₹)": "₹{:,.0f}",
                "Alpha vs FD (₹)": "{:+,.0f}",
            }),
            use_container_width=True,
            hide_index=True,
        )

        with st.expander("🔍 Per-Bond Cash-Drag & Risk-Adjusted Alpha Audit", expanded=False):
            st.caption(
                "Bonds with 'Staggered' or 'Every 9M' principal payouts lose 300–500 bps if returned chunks sit in a 2.5% savings account."
            )
            st.dataframe(
                bond_mirr_df.style.format({
                    "Headline YTM (%)": "{:.2f}%",
                    f"MIRR @ {sb_rate:.1f}% SB (%)": "{:.2f}%",
                    f"MIRR @ {fd_bench:.1f}% RD (%)": "{:.2f}%",
                    "Cash Drag (bps)": "{:.0f} bps",
                    "Risk-Adj Alpha vs FD (%)": "{:+.2f}%",
                }),
                use_container_width=True,
                hide_index=True,
            )

    st.divider()

    # -------------------------------------------------------------------------
    # SECTION 2: PRE-BUY "BEAT-THE-FD" AI DEAL EVALUATOR
    # -------------------------------------------------------------------------
    st.markdown("### 2. Pre-Buy 'Beat-the-FD' Deal Evaluator (Test Before Buying on WintWealth)")
    st.caption(
        "Enter any new bond offer from WintWealth to instantly test whether its true post-drag, risk-adjusted return beats your FD benchmark."
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        new_issuer = st.text_input("Issuer Name", value="Share India Securities")
        new_amt = st.number_input("Ticket Size (₹)", min_value=10000, max_value=500000, value=50000, step=10000)
    with c2:
        new_ytm = st.number_input("Headline YTM (%)", min_value=7.0, max_value=16.0, value=11.0, step=0.10)
        new_tenure = st.slider("Tenure (Months)", min_value=3, max_value=48, value=12, step=1)
    with c3:
        new_rating = st.selectbox("Credit Rating", ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-"], index=3)
        new_payout = st.selectbox(
            "Repayment Structure",
            [
                "At Maturity (Cumulative)",
                "Monthly Interest + Bullet Principal",
                "Quarterly Principal (Staggered)",
                "Monthly Principal (Staggered)",
            ],
            index=1,
        )
    with c4:
        reinvest_choice = st.selectbox(
            "Where Will Payouts Go?",
            [f"Sweep FD / RD ({fd_bench:.2f}%)", f"Idle Savings ({sb_rate:.2f}%)"],
            index=0,
        )
        tax_slab = st.selectbox("Tax Slab (%)", [0, 10, 20, 30], index=3)

    # Simulate exact monthly cashflows for the candidate bond
    reinv_r = (fd_bench if "Sweep" in reinvest_choice else sb_rate) / 100.0
    ytm_r = new_ytm / 100.0
    m_rate = (1 + ytm_r) ** (1 / 12) - 1
    t_yrs = new_tenure / 12.0

    cfs = []  # (month_idx, amount)
    if new_payout == "At Maturity (Cumulative)":
        cfs.append((new_tenure, new_amt * ((1 + ytm_r) ** t_yrs)))
    elif new_payout == "Monthly Interest + Bullet Principal":
        monthly_int = new_amt * m_rate
        for m in range(1, new_tenure + 1):
            cfs.append((m, monthly_int + (new_amt if m == new_tenure else 0.0)))
    elif new_payout == "Quarterly Principal (Staggered)":
        quarters = max(new_tenure // 3, 1)
        prin_q = new_amt / quarters
        bal = new_amt
        for m in range(1, new_tenure + 1):
            intr = bal * m_rate
            p_pay = prin_q if (m % 3 == 0 or m == new_tenure) and bal > 1 else 0.0
            p_pay = min(p_pay, bal)
            cfs.append((m, intr + p_pay))
            bal -= p_pay
    else:  # Monthly staggered
        prin_m = new_amt / new_tenure
        bal = new_amt
        for m in range(1, new_tenure + 1):
            intr = bal * m_rate
            cfs.append((m, intr + prin_m))
            bal -= prin_m

    # Terminal value & MIRR
    fv_bond = sum(amt * ((1 + reinv_r) ** ((new_tenure - m) / 12.0)) for m, amt in cfs)
    true_mirr = ((fv_bond / new_amt) ** (1 / t_yrs) - 1) * 100.0
    fd_eff_rate = ((1 + (fd_bench / 100.0) / 4) ** 4 - 1) * 100.0
    fv_fd = new_amt * ((1 + (fd_bench / 100.0) / 4) ** (4 * t_yrs))

    extra_pre_tax = fv_bond - fv_fd
    extra_post_tax = extra_pre_tax * (1 - tax_slab / 100.0)

    # Check portfolio concentration impact
    tot_port = holdings_df["Total Invested"].sum() if not holdings_df.empty else 0.0
    existing_iss = (
        holdings_df[holdings_df["Name Of Bond"].str.lower().str.contains(new_issuer.split()[0].lower(), na=False)]["Total Invested"].sum()
        if not holdings_df.empty and new_issuer.strip()
        else 0.0
    )
    post_conc_pct = ((existing_iss + new_amt) / (tot_port + new_amt) * 100.0) if (tot_port + new_amt) > 0 else 100.0

    # Compute 0-100 AI Alpha Score
    risk_pen = RATING_RISK_PENALTY.get(new_rating, 2.5)
    net_spread = true_mirr - fd_eff_rate
    risk_adj_spread = net_spread - risk_pen

    score = 50
    score += int(min(max(risk_adj_spread * 16, -35), 35))  # Yield-over-FD after credit risk
    if "Staggered" in new_payout:
        score -= 12
    if new_tenure <= 15:
        score += 10  # Reward short duration during RBI rate-hike cycle
    elif new_tenure > 24:
        score -= 10  # Penalize long lock-in while repo rate is rising
    if post_conc_pct > max_issuer_pct:
        score -= 18
    score = int(min(max(score, 0), 100))

    if score >= 70 and extra_pre_tax > 0:
        verdict = "🔥 STRONG BUY — Beats FD cleanly"
        v_color = "#00c853"
    elif score >= 45 and extra_pre_tax > 0:
        verdict = "⚠️ MODERATE / SMALL TICKET — Watch risk or cash drag"
        v_color = "#f59e0b"
    else:
        verdict = "🛑 SKIP — Bank FD offers better risk-adjusted return"
        v_color = "#ff4b4b"

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("AI Beat-FD Score", f"{score} / 100", f"Credit Haircut: -{risk_pen:.2f}%")
    m2.metric("True Realized MIRR", f"{true_mirr:.2f}%", f"vs {fd_eff_rate:.2f}% Eff. FD")
    m3.metric("Extra Post-Tax Profit", f"₹{extra_post_tax:+,.0f}", f"Over {new_tenure} months ({tax_slab}% slab)")
    m4.metric("Post-Buy Issuer Share", f"{post_conc_pct:.1f}%", f"Cap: {max_issuer_pct}%")

    st.markdown(
        f"""
        <div style="background-color:#162032; border-left:5px solid {v_color}; padding:14px 18px; border-radius:8px; margin-top:8px;">
            <span style="font-size:1.15rem; font-weight:700; color:{v_color};">{verdict}</span><br/>
            <span style="color:#cbd5e1; font-size:0.92rem;">
                Pre-tax bond profit: <b>₹{fv_bond - new_amt:,.0f}</b> vs. FD profit: <b>₹{fv_fd - new_amt:,.0f}</b>
                (Drag vs headline YTM: <b>{max(new_ytm - true_mirr, 0):.2f}%</b>).
                Existing exposure to <b>{new_issuer}</b>: <b>₹{existing_iss:,.0f}</b>.
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.divider()

    # -------------------------------------------------------------------------
    # SECTION 3: LIVE AI CREDIT-RISK & ISSUER NEWS RADAR (NLP)
    # -------------------------------------------------------------------------
    st.markdown("### 3. Live AI Credit-Risk & Issuer News Radar (NLP Early Warning)")
    st.caption(
        "Scans Google News for credit downgrades, RBI restrictions, NPA spikes, and MFI sector stress across Sandra's bond issuers."
    )

    if st.button("🛰️ Scan Live Issuer Credit News (AI NLP)", type="primary"):
        issuers = sorted(holdings_df["Name Of Bond"].dropna().unique().tolist()) if not holdings_df.empty else []
        if not issuers:
            st.info("No active issuers found.")
        else:
            with st.spinner(f"Running NLP credit-stress scan across {len(issuers)} issuers..."):
                news_results = scan_issuer_credit_news(issuers)
                news_df = pd.DataFrame(news_results)

                st.dataframe(
                    news_df[["Issuer", "Credit Signal", "NLP Score", "Red-Flag Hits", "Headlines Found", "Top Headline"]],
                    use_container_width=True,
                    hide_index=True,
                )

                # Show expandable headlines for any issuer flagged Watch/Monitor
                flagged = [r for r in news_results if r["Red-Flag Hits"] > 0]
                if flagged:
                    st.warning(f"⚠️ Credit-stress keywords detected for {len(flagged)} issuer(s). Expand below to verify:")
                    for r in flagged:
                        with st.expander(f"{r['Credit Signal']} — {r['Issuer']} ({r['Red-Flag Hits']} keyword hits)"):
                            for h in r["All Headlines"]:
                                flag_str = f" `[{', '.join(h['flags'])}]`" if h["flags"] else ""
                                st.markdown(f"- **{h['date']}** — [{h['title']}]({h['link']}){flag_str}")
                else:
                    st.success("✅ No downgrade, default, or RBI restriction headlines detected across Sandra's current issuers.")
