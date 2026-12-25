# Data-quality report (synthetic data)

- PASS: every source record assigned a customer_id
- PASS: golden customer_id unique
- PASS: every golden record has email or phone
- PASS: RFM monetary total == orders total
- PASS: every buyer has an RFM segment

Stats: {'source records': 1949, 'golden customers': 798, 'duplicates merged': 1151, 'buyers (RFM)': 655, 'orders': 1760, 'high churn risk': 120}
