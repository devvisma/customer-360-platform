"""Customer 360 Data Integration Platform (MVP, synthetic data).

Three messy sources (CRM, e-commerce, support) -> identity resolution
(union-find over normalised email / phone) -> golden records -> RFM
segments + churn-risk flags -> CSVs, SQLite, HTML dashboard, DQ report.
"""
from __future__ import annotations

import html
import random
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA, OUT = ROOT / "data", ROOT / "output"
AS_OF = date(2026, 12, 25)

FIRST = ["Aarav", "Ananya", "Arjun", "Diya", "Kabir", "Meera", "Rohan", "Priya",
         "Vikram", "Sneha", "Aditya", "Kavya", "Rahul", "Isha", "Nikhil", "Divya",
         "Varun", "Anjali", "Karan", "Pooja", "Manish", "Riya", "Sanjay", "Neha"]
LAST = ["Sharma", "Rai", "Patel", "Reddy", "Nair", "Iyer", "Khan", "Das",
        "Mehta", "Rao", "Singh", "Kulkarni", "Menon", "Gupta", "Shetty", "Verma"]
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Chennai", "Hyderabad", "Pune", "Kolkata", "Jaipur"]


# ---------------------------------------------------------------- generation
def generate_sources(n_people: int = 800, seed: int = 42):
    """Synthetic 'true' people, then messy per-source views of them."""
    rng = random.Random(seed)
    people = []
    for i in range(n_people):
        fn, ln = rng.choice(FIRST), rng.choice(LAST)
        people.append({
            "person": i, "name": f"{fn} {ln}",
            "email": f"{fn.lower()}.{ln.lower()}{i}@example.com",
            "phone": f"98{rng.randint(10000000, 99999999)}",
            "city": rng.choice(CITIES),
        })

    def messy(p, source):
        email, phone, name = p["email"], p["phone"], p["name"]
        r = rng.random()
        if r < 0.15:
            email = email.upper()
        elif r < 0.25:
            email = f" {email} "
        elif r < 0.32:  # conflicting / old email, same phone keeps the link
            email = email.replace("@example.com", "@oldmail.example.com")
        if rng.random() < 0.4:
            phone = f"+91 {phone[:5]} {phone[5:]}"
        elif rng.random() < 0.2:
            phone = f"0{phone}"
        if rng.random() < 0.15:
            name = name.upper()
        elif rng.random() < 0.1:
            name = f"{name.split()[0][0]}. {name.split()[1]}"
        if source == "support" and rng.random() < 0.2:
            email = None  # phone-only support records
        if source == "crm" and rng.random() < 0.08:
            phone = None
        return name, email, phone

    def sample(source, frac, dupes):
        rows = []
        chosen = [p for p in people if rng.random() < frac]
        chosen += [rng.choice(people) for _ in range(dupes)]  # duplicate rows
        for j, p in enumerate(chosen):
            name, email, phone = messy(p, source)
            rows.append({"source": source, "source_id": f"{source}-{j}",
                         "name": name, "email": email, "phone": phone,
                         "city": p["city"] if rng.random() > 0.1 else None,
                         "_person": p["person"]})  # ground truth, dropped later
        return rows

    crm = pd.DataFrame(sample("crm", 0.85, 60))
    ecom = pd.DataFrame(sample("ecommerce", 0.80, 45))
    support = pd.DataFrame(sample("support", 0.60, 30))
    support["tickets"] = [rng.randint(1, 6) for _ in range(len(support))]
    support["satisfaction"] = [rng.randint(1, 5) for _ in range(len(support))]

    # Orders hang off e-commerce records (so RFM needs identity resolution).
    orders = []
    buyers = ecom.drop_duplicates("_person")
    for _, row in buyers.iterrows():
        for _ in range(rng.choices([1, 2, 3, 5, 8], weights=[3, 3, 2, 1, 1])[0]):
            orders.append({
                "order_id": f"ORD-{len(orders)}", "source_id": row["source_id"],
                "order_date": AS_OF - timedelta(days=rng.randint(0, 540)),
                "amount": round(rng.lognormvariate(7.6, 0.7), 2),
            })
    return crm, ecom, support, pd.DataFrame(orders)


# ----------------------------------------------------------- identity resolution
def norm_email(v):
    return v.strip().lower() if isinstance(v, str) and v.strip() else None


def norm_phone(v):
    if not isinstance(v, str):
        return None
    digits = re.sub(r"\D", "", v)
    return digits[-10:] if len(digits) >= 10 else None


class UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def resolve_identities(records: pd.DataFrame) -> pd.DataFrame:
    """Union records sharing a normalised email OR phone (deterministic rules)."""
    df = records.reset_index(drop=True).copy()
    df["email_n"] = df["email"].map(norm_email)
    df["phone_n"] = df["phone"].map(norm_phone)
    uf = UnionFind(len(df))
    for col in ("email_n", "phone_n"):
        seen = {}
        for i, key in enumerate(df[col]):
            if key is None:
                continue
            if key in seen:
                uf.union(seen[key], i)
            else:
                seen[key] = i
    roots = [uf.find(i) for i in range(len(df))]
    # Stable customer ids ordered by first appearance of each cluster.
    order = {r: f"CUST-{n:04d}" for n, r in enumerate(dict.fromkeys(roots))}
    df["customer_id"] = [order[r] for r in roots]
    return df


def _mode(values):
    vals = [v for v in values if isinstance(v, str) and v.strip()]
    return Counter(vals).most_common(1)[0][0] if vals else None


def golden_records(resolved: pd.DataFrame, support: pd.DataFrame) -> pd.DataFrame:
    """Survivorship: most frequent value wins; CRM name preferred."""
    sup = support.set_index("source_id")
    rows = []
    for cid, g in resolved.groupby("customer_id"):
        crm_names = g.loc[g.source == "crm", "name"]
        sup_rows = [sup.loc[s] for s in g.source_id if s in sup.index]
        rows.append({
            "customer_id": cid,
            "name": _mode(crm_names) or _mode(g["name"]),
            "email": _mode(g["email_n"]),
            "phone": _mode(g["phone_n"]),
            "city": _mode(g["city"]),
            "sources": ",".join(sorted(g["source"].unique())),
            "source_records": len(g),
            "emails_seen": g["email_n"].nunique(),
            "phones_seen": g["phone_n"].nunique(),
            "support_tickets": int(sum(r["tickets"] for r in sup_rows)),
            "avg_satisfaction": (round(float(pd.Series(
                [r["satisfaction"] for r in sup_rows]).mean()), 2) if sup_rows else None),
        })
    return pd.DataFrame(rows).sort_values("customer_id").reset_index(drop=True)


# ------------------------------------------------------------------- RFM/churn
def _quintile(s: pd.Series, invert: bool = False) -> pd.Series:
    ranks = s.rank(method="first", pct=True)
    score = (ranks * 5).clip(upper=5).astype(int).clip(lower=1)
    return 6 - score if invert else score


def segment(r, f):
    if r >= 4 and f >= 4:
        return "Champions"
    if r <= 2 and f >= 3:
        return "At Risk"
    if f >= 4:
        return "Loyal"
    if r >= 4 and f >= 2:
        return "Potential Loyalists"
    if r >= 4:
        return "New Customers"
    if r <= 2:
        return "Hibernating"
    return "Needs Attention"


def rfm_table(resolved, orders, golden):
    link = resolved.set_index("source_id")["customer_id"]
    o = orders.copy()
    o["customer_id"] = o["source_id"].map(link)
    o["order_date"] = pd.to_datetime(o["order_date"])
    agg = o.groupby("customer_id").agg(
        last_order=("order_date", "max"), frequency=("order_id", "count"),
        monetary=("amount", "sum")).reset_index()
    agg["recency_days"] = (pd.Timestamp(AS_OF) - agg["last_order"]).dt.days
    agg["R"] = _quintile(agg["recency_days"], invert=True)
    agg["F"] = _quintile(agg["frequency"])
    agg["M"] = _quintile(agg["monetary"])
    agg["segment"] = [segment(r, f) for r, f in zip(agg.R, agg.F)]
    sat = golden.set_index("customer_id")["avg_satisfaction"]
    agg["churn_risk"] = [
        "high" if (d > 270 and f >= 2) or (d > 180 and (sat.get(c) or 5) <= 2)
        else "medium" if d > 180 else "low"
        for c, d, f in zip(agg.customer_id, agg.recency_days, agg.frequency)]
    return agg.sort_values("monetary", ascending=False).reset_index(drop=True)


# -------------------------------------------------------------------- outputs
def quality_checks(resolved, golden, rfm, orders):
    checks = [
        ("every source record assigned a customer_id",
         resolved["customer_id"].notna().all()),
        ("golden customer_id unique", golden["customer_id"].is_unique),
        ("every golden record has email or phone",
         (golden["email"].notna() | golden["phone"].notna()).all()),
        ("RFM monetary total == orders total",
         abs(rfm["monetary"].sum() - orders["amount"].sum()) < 0.01),
        ("every buyer has an RFM segment", rfm["segment"].notna().all()),
    ]
    return [(name, bool(ok)) for name, ok in checks]


def dashboard(golden, rfm, checks, stats):
    seg = rfm.groupby("segment").agg(customers=("customer_id", "count"),
                                      revenue=("monetary", "sum")).reset_index()
    seg = seg.sort_values("revenue", ascending=False)
    max_rev = seg["revenue"].max()
    bars = "".join(
        f"<tr><td>{html.escape(s)}</td><td>{c}</td><td>₹{r:,.0f}</td>"
        f"<td><div style='background:#2563eb;height:14px;width:{r/max_rev*220:.0f}px'></div></td></tr>"
        for s, c, r in zip(seg.segment, seg.customers, seg.revenue))
    cards = "".join(f"<div class=card><b>{v}</b><span>{k}</span></div>"
                    for k, v in stats.items())
    dq = "".join(f"<li>{'✅' if ok else '❌'} {html.escape(n)}</li>" for n, ok in checks)
    return f"""<!doctype html><meta charset=utf-8><title>Customer 360</title>
<style>body{{font-family:system-ui;margin:2rem;color:#111}} .row{{display:flex;gap:1rem;flex-wrap:wrap}}
.card{{border:1px solid #ddd;border-radius:12px;padding:1rem 1.4rem;display:flex;flex-direction:column}}
.card b{{font-size:1.6rem}} table{{border-collapse:collapse}} td,th{{padding:.4rem .8rem;border-bottom:1px solid #eee}}</style>
<h1>Customer 360 — golden records &amp; RFM (synthetic data)</h1>
<div class=row>{cards}</div>
<h2>RFM segments</h2><table><tr><th>Segment</th><th>Customers</th><th>Revenue</th><th></th></tr>{bars}</table>
<h2>Data-quality checks</h2><ul>{dq}</ul>
<p>Identity resolution: union-find over normalised email/phone across CRM, e-commerce and support.</p>"""


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    crm, ecom, support, orders = generate_sources()
    for name, df in [("crm", crm), ("ecommerce", ecom), ("support", support)]:
        df.drop(columns=["_person"]).to_csv(DATA / f"{name}.csv", index=False)
    orders.to_csv(DATA / "orders.csv", index=False)

    records = pd.concat([crm, ecom, support.drop(columns=["tickets", "satisfaction"])],
                        ignore_index=True)
    resolved = resolve_identities(records)
    golden = golden_records(resolved, support)
    rfm = rfm_table(resolved, orders, golden)
    checks = quality_checks(resolved, golden, rfm, orders)

    resolved.drop(columns=["_person"]).to_csv(OUT / "resolved_records.csv", index=False)
    golden.to_csv(OUT / "golden_customers.csv", index=False)
    rfm.to_csv(OUT / "rfm_segments.csv", index=False)
    rfm.groupby("segment").agg(customers=("customer_id", "count"),
                                revenue=("monetary", "sum"),
                                avg_recency_days=("recency_days", "mean")).round(1) \
        .to_csv(OUT / "segment_summary.csv")
    with sqlite3.connect(OUT / "customer360.db") as con:
        golden.to_sql("golden_customers", con, if_exists="replace", index=False)
        rfm.astype({"last_order": str}).to_sql("rfm_segments", con,
                                               if_exists="replace", index=False)
    stats = {
        "source records": len(records), "golden customers": len(golden),
        "duplicates merged": len(records) - len(golden),
        "buyers (RFM)": len(rfm), "orders": len(orders),
        "high churn risk": int((rfm.churn_risk == "high").sum()),
    }
    (OUT / "dashboard.html").write_text(dashboard(golden, rfm, checks, stats))
    report = ["# Data-quality report (synthetic data)", ""] + \
        [f"- {'PASS' if ok else 'FAIL'}: {n}" for n, ok in checks] + \
        ["", f"Stats: {stats}"]
    (OUT / "data_quality_report.md").write_text("\n".join(report) + "\n")
    print(stats)
    print("segments:", rfm.segment.value_counts().to_dict())
    print("checks:", checks)
    assert all(ok for _, ok in checks), "data-quality check failed"


if __name__ == "__main__":
    main()
