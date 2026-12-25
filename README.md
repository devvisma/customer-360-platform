# Customer 360 Data Integration Platform

**Status:** MVP built and running (Day 1, 25 Dec 2026). **Synthetic data,
AI-assisted scaffold** — built and explained incrementally; results below are
from actually running the pipeline.

Unifies messy CRM, e-commerce and support records into one **golden record**
per customer, then adds RFM segments and a churn-risk flag.

## Results of the current run
- 1,949 source records (CRM 737, e-commerce 689, support 523) → **798 golden
  customers** (1,151 duplicate/overlapping records merged)
- 705 of 798 golden records combine ≥2 sources; 114 had conflicting emails
- 655 buyers scored in RFM over 1,760 orders (₹42.75 lakh synthetic revenue)
- Segments: Champions 119, Potential Loyalists 173, New 100, Loyal 13,
  Needs Attention 118, At Risk 10, Hibernating 122
- Churn risk: high 120, medium 149, low 386
- Data-quality checks: **5/5 PASS**; tests: **4 passed**
- Against hidden ground truth: 0 clusters mix two people; 7 people split into
  two clusters (both keys missing/conflicting) — the known failure mode.

## Architecture
```
generate_sources()   -> data/{crm,ecommerce,support,orders}.csv (messy on purpose)
resolve_identities() -> union-find over normalised email OR phone
golden_records()     -> output/golden_customers.csv (survivorship rules)
rfm_table()          -> output/rfm_segments.csv + segment_summary.csv
quality_checks()     -> output/data_quality_report.md (5 checks)
outputs              -> output/customer360.db (SQLite) + output/dashboard.html
```

## Run it
```bash
pip install pandas pytest
python src/pipeline.py
pytest -q
open output/dashboard.html
```

## Design decisions
- **Deterministic matching first:** normalised email (trim/lowercase) or phone
  (digits, last 10) — explainable and auditable, unlike fuzzy matching.
  Union-find makes matching transitive: A=B by email, B=C by phone ⇒ one customer.
- **Messiness is injected on purpose:** uppercase/whitespace emails, old
  conflicting emails, +91/0 phone formats, name variants, phone-only support
  records, duplicate rows — so resolution does real, verifiable work.
- **Survivorship:** most frequent value wins; CRM name preferred (system of
  record); `emails_seen`/`phones_seen` keep conflicts visible instead of hiding them.
- **RFM:** quintile scores (R inverted), rule-based segments; churn risk from
  recency + frequency + support satisfaction. Orders join through the resolved
  identity, so RFM depends on matching quality — and a test asserts RFM revenue
  equals raw orders revenue exactly.
- SQLite now for portability; tables are plain SQL, ready for PostgreSQL/dbt.

## How to explain this in an interview (60 seconds)
"Three systems each had their own view of the customer, with duplicates and
conflicting emails. I normalised emails and phones, then used union-find so
records linked by either key merge transitively into one golden record, with
survivorship rules picking canonical fields. On top I built RFM segments and a
churn flag. I validated against hidden ground truth: no false merges, and the
only splits were people whose both keys were missing or conflicting — in
production I'd add probabilistic matching on name+city for those, with a
manual-review queue, because a false merge is worse than a split."

Trade-offs to mention: deterministic vs fuzzy matching; shared family phones
can false-merge; survivorship by frequency vs recency; batch vs streaming.

## Roadmap
- [x] 3-source generation, identity resolution, golden records, RFM, churn, DQ, dashboard, tests
- [ ] Probabilistic/fuzzy matching (name + city) + manual-review queue for splits
- [ ] Real public dataset; PostgreSQL + dbt models; Airflow schedule; Docker + CI
- [ ] Streamlit/Power BI profile explorer; SCD Type 2 history of golden records

## Honesty note
Scaffolded with AI assistance on synthetic data; built and explained
incrementally by visma rai. No real customer data is used.
