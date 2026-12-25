import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pipeline import (generate_sources, golden_records, norm_email, norm_phone,
                      resolve_identities, rfm_table, segment)


def test_normalisation():
    assert norm_email("  A@Example.COM ") == "a@example.com"
    assert norm_phone("+91 98123 45678") == "9812345678"
    assert norm_phone("09812345678") == "9812345678"
    assert norm_email(None) is None


def test_identity_resolution_merges_conflicting_email_via_phone():
    records = pd.DataFrame([
        {"source": "crm", "source_id": "crm-0", "name": "A Rai",
         "email": "a@example.com", "phone": "9812345678", "city": "Pune"},
        {"source": "ecommerce", "source_id": "e-0", "name": "A. Rai",
         "email": "a@oldmail.example.com", "phone": "+91 98123 45678", "city": "Pune"},
        {"source": "support", "source_id": "s-0", "name": "B Das",
         "email": None, "phone": "9000000001", "city": "Delhi"},
    ])
    resolved = resolve_identities(records)
    assert resolved.loc[0, "customer_id"] == resolved.loc[1, "customer_id"]
    assert resolved.loc[2, "customer_id"] != resolved.loc[0, "customer_id"]


def test_segments():
    assert segment(5, 5) == "Champions"
    assert segment(1, 5) == "At Risk"
    assert segment(1, 1) == "Hibernating"


def test_end_to_end_small():
    crm, ecom, support, orders = generate_sources(n_people=60, seed=7)
    records = pd.concat([crm, ecom, support.drop(columns=["tickets", "satisfaction"])],
                        ignore_index=True)
    resolved = resolve_identities(records)
    golden = golden_records(resolved, support)
    rfm = rfm_table(resolved, orders, golden)
    assert golden["customer_id"].is_unique
    # Fragmentation is possible when both keys are missing/conflicting,
    # but clusters can never exceed the number of source records.
    assert len(golden) <= len(records)
    assert abs(rfm["monetary"].sum() - orders["amount"].sum()) < 0.01
