"""Generate the synthetic sample dataset (fictional companies; for demonstration only)."""

from pathlib import Path

import numpy as np
import pandas as pd

rng = np.random.default_rng(42)
companies = [
    ("NovaMind Labs", "Foundation Models", "North America"),
    ("Quanta Silicon", "AI Chips", "Asia-Pacific"),
    ("Helix Analytics", "Enterprise AI", "Europe"),
    ("Orbital Vision", "Computer Vision", "North America"),
    ("Lingua Systems", "Foundation Models", "Europe"),
    ("Aether Robotics", "Robotics", "Asia-Pacific"),
    ("Cortex Cloud", "AI Infrastructure", "North America"),
    ("Sentinel AI", "Enterprise AI", "Asia-Pacific"),
]
growth = {"Foundation Models": 0.65, "AI Chips": 0.45, "Enterprise AI": 0.30,
          "Computer Vision": 0.15, "Robotics": 0.20, "AI Infrastructure": 0.40}
rows = []
for name, segment, region in companies:
    revenue = rng.uniform(40, 400)
    for year in range(2020, 2026):
        revenue *= 1 + growth[segment] + rng.normal(0, 0.08)
        funding = revenue * rng.uniform(0.3, 1.2)
        rows.append({
            "year": year, "company": name, "segment": segment, "region": region,
            "revenue_musd": round(revenue, 1),
            "funding_musd": round(funding, 1),
            "rnd_spend_musd": round(revenue * rng.uniform(0.15, 0.35), 1),
            "employees": int(revenue * rng.uniform(3, 6)),
            "model_releases": int(rng.poisson(2 + (year - 2020))),
            "enterprise_adoption_pct": round(min(95, 10 + (year - 2020) * 9 + rng.normal(0, 4)), 1),
        })
df = pd.DataFrame(rows)
df.loc[(df.company == "Orbital Vision") & (df.year == 2023), "funding_musd"] *= 9  # deliberate anomaly
df.loc[[5, 17, 30], "rnd_spend_musd"] = np.nan  # missing values to exercise profiling
out = Path(__file__).resolve().parents[1] / "sample_data"
df.to_csv(out / "ai_industry_2020_2025.csv", index=False)
df.to_excel(out / "ai_industry_2020_2025.xlsx", index=False)
print(df.shape)
