"""Pandas-based dataset tools.

All numbers that reach the report originate here. The LLM only chooses *which*
operations to run (via AnalysisPlan); every value is computed by Pandas and every
column reference is validated against the real dataset first.
"""

from __future__ import annotations

import logging
import math
import re
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.schemas.agent_outputs import AnalysisPlan  # noqa: E402

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
_TIME_NAME = re.compile(r"(year|date|month|quarter|period|time|fy)", re.I)
_CHART_COLORS = ["#1E3A8A", "#C9A227", "#3B82F6", "#0F172A", "#64748B", "#93C5FD"]


class DatasetError(ValueError):
    """Raised for invalid, empty or unreadable datasets."""


# ------------------------------------------------------------------ formatting
def fmt_num(value: float) -> str:
    """Canonical number format used in findings (the reviewer matches against it)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "n/a"
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.2f}"


def fmt_pct(value: float) -> str:
    return f"{value:+.1f}%"


def _py(value: Any) -> Any:
    """Convert numpy/pandas scalars to JSON-safe Python values."""
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return None if math.isnan(float(value)) or math.isinf(float(value)) else float(value)
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if value is pd.NaT:
        return None
    return value


# ------------------------------------------------------------------ loading
def load_dataset(path: Path, max_rows: int = 200_000) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise DatasetError(f"Unsupported file type '{suffix}'. Use CSV or Excel (.xlsx/.xls).")
    if not path.exists() or path.stat().st_size == 0:
        raise DatasetError("The uploaded file is empty.")
    try:
        if suffix == ".csv":
            df = pd.read_csv(path, nrows=max_rows + 1, encoding_errors="replace", on_bad_lines="skip")
        else:
            df = pd.read_excel(path, nrows=max_rows + 1)  # values only; formulas/macros are not executed
    except Exception as exc:
        raise DatasetError(f"Could not parse the file: {type(exc).__name__}: {str(exc)[:160]}") from exc
    if len(df) > max_rows:
        raise DatasetError(f"Dataset exceeds the {max_rows:,}-row limit.")
    df.columns = [str(col).strip() or f"column_{i}" for i, col in enumerate(df.columns)]
    df = df.dropna(how="all").dropna(axis=1, how="all")
    if df.empty or df.shape[1] == 0:
        raise DatasetError("The dataset contains no data rows.")
    return df


# ------------------------------------------------------------------ profiling
def _column_kind(name: str, series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "categorical"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    if pd.api.types.is_numeric_dtype(series):
        non_null = series.dropna()
        if (
            _TIME_NAME.search(name)
            and len(non_null)
            and pd.api.types.is_integer_dtype(non_null.round())
            and (non_null % 1 == 0).all()
            and non_null.between(1900, 2100).all()
        ):
            return "time_like"
        return "numeric"
    non_null = series.dropna().astype(str)
    if _TIME_NAME.search(name) and len(non_null):
        parsed = pd.to_datetime(non_null.head(200), errors="coerce", format="mixed")
        if parsed.notna().mean() > 0.8:
            return "datetime"
    unique_ratio = series.nunique(dropna=True) / max(len(series), 1)
    return "text" if unique_ratio > 0.5 and series.nunique() > 50 else "categorical"


def profile_dataset(df: pd.DataFrame, name: str = "dataset") -> dict[str, Any]:
    columns = []
    for col in df.columns:
        series = df[col]
        missing = int(series.isna().sum())
        columns.append(
            {
                "name": col,
                "dtype": str(series.dtype),
                "kind": _column_kind(col, series),
                "missing": missing,
                "missing_pct": round(missing / len(df) * 100, 2),
                "unique": int(series.nunique(dropna=True)),
                "sample": [_py(v) for v in series.dropna().head(3).tolist()],
            }
        )
    numeric_cols = [c["name"] for c in columns if c["kind"] == "numeric"]
    numeric_summary = {}
    if numeric_cols:
        desc = df[numeric_cols].describe().T
        for col, row in desc.iterrows():
            numeric_summary[col] = {stat: _py(round(float(val), 4)) for stat, val in row.items()}
    preview = df.head(10).astype(object).where(df.head(10).notna(), None)
    return {
        "dataset_name": name,
        "rows": int(len(df)),
        "column_count": int(df.shape[1]),
        "columns": columns,
        "numeric_summary": numeric_summary,
        "duplicate_rows": int(df.duplicated().sum()),
        "total_missing": int(df.isna().sum().sum()),
        "preview": [{k: _py(v) for k, v in rec.items()} for rec in preview.to_dict("records")],
    }


def profile_for_prompt(profile: dict[str, Any]) -> str:
    lines = [f"rows={profile['rows']}, columns={profile['column_count']}"]
    for col in profile["columns"]:
        lines.append(
            f"- {col['name']} ({col['kind']}, dtype={col['dtype']}, unique={col['unique']}, "
            f"missing={col['missing_pct']}%) e.g. {col['sample']}"
        )
    return "\n".join(lines)


# ------------------------------------------------------------------ analysis
def _time_axis(df: pd.DataFrame, column: str, kind: str) -> pd.Series:
    if kind == "datetime":
        return pd.to_datetime(df[column], errors="coerce", format="mixed")
    return df[column]


def _save_chart(fig: plt.Figure, out_dir: Path | None, name: str) -> str | None:
    if out_dir is None:
        plt.close(fig)
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.png"
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path.name


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50]


def run_analysis(
    df: pd.DataFrame,
    plan: AnalysisPlan,
    profile: dict[str, Any],
    chart_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute the analysis plan with Pandas. Returns JSON-safe results."""
    kinds = {c["name"]: c["kind"] for c in profile["columns"]}
    numeric = {n for n, k in kinds.items() if k == "numeric"}
    groupable = {n for n, k in kinds.items() if k in ("categorical", "time_like")}
    time_cols = {n for n, k in kinds.items() if k in ("datetime", "time_like")}
    warnings: list[str] = []
    findings: list[str] = []
    charts: list[dict[str, Any]] = []

    # Missing values & duplicates
    missing_cols = [c for c in profile["columns"] if c["missing"] > 0]
    if missing_cols:
        worst = max(missing_cols, key=lambda c: c["missing_pct"])
        findings.append(
            f"{len(missing_cols)} column(s) contain missing values; the highest is "
            f"'{worst['name']}' with {fmt_num(worst['missing'])} missing ({worst['missing_pct']:.2f}%)."
        )
    else:
        findings.append("No missing values were found in any column.")
    if profile["duplicate_rows"]:
        findings.append(f"The dataset contains {fmt_num(profile['duplicate_rows'])} duplicate row(s).")

    # Aggregations
    aggregations = []
    for spec in plan.aggregations[:6]:
        if spec.group_by not in groupable or (spec.agg != "count" and spec.metric not in numeric):
            warnings.append(f"Skipped aggregation {spec.agg}({spec.metric}) by {spec.group_by}: invalid columns.")
            continue
        grouped = df.groupby(spec.group_by, dropna=True)[spec.metric].agg(spec.agg).sort_values(ascending=False)
        top = grouped.head(spec.top_n)
        total = float(grouped.sum()) if spec.agg in ("sum", "count") else None
        rows = [{"group": str(k), "value": _py(round(float(v), 4))} for k, v in top.items()]
        title = f"{spec.agg.title()} of {spec.metric} by {spec.group_by}"
        fig, ax = plt.subplots(figsize=(7, 3.6))
        ax.barh([r["group"] for r in rows][::-1], [r["value"] for r in rows][::-1], color=_CHART_COLORS[0])
        ax.set_title(title)
        ax.set_xlabel(spec.metric)
        image = _save_chart(fig, chart_dir, f"agg_{_slug(title)}")
        aggregations.append({"title": title, **spec.model_dump(), "rows": rows, "total": _py(total)})
        charts.append({"type": "bar", "title": title, "x": [r["group"] for r in rows],
                       "y": [r["value"] for r in rows], "x_label": spec.group_by,
                       "y_label": spec.metric, "image": image})
        if rows:
            leader = rows[0]
            text = f"By {spec.group_by}, '{leader['group']}' has the highest {spec.agg} of {spec.metric}: {fmt_num(leader['value'])}"
            if total:
                share = leader["value"] / total * 100 if total else 0
                text += f" ({share:.1f}% of the total {fmt_num(round(total, 4))})"
            findings.append(text + ".")

    # Trends
    trends = []
    for spec in plan.trends[:4]:
        if spec.time_column not in time_cols or spec.metric not in numeric:
            warnings.append(f"Skipped trend of {spec.metric} over {spec.time_column}: invalid columns.")
            continue
        axis = _time_axis(df, spec.time_column, kinds[spec.time_column])
        frame = pd.DataFrame({"t": axis, "v": df[spec.metric]}).dropna()
        if kinds[spec.time_column] == "datetime":
            frame["t"] = frame["t"].dt.to_period("M" if frame["t"].dt.year.nunique() <= 2 else "Y").astype(str)
        series = frame.groupby("t")["v"].agg(spec.agg).sort_index()
        if len(series) < 2:
            warnings.append(f"Trend of {spec.metric}: fewer than two periods.")
            continue
        first, last = float(series.iloc[0]), float(series.iloc[-1])
        change = ((last - first) / abs(first) * 100) if first else None
        periods = len(series) - 1
        cagr = ((last / first) ** (1 / periods) - 1) * 100 if first > 0 and last > 0 else None
        peak_label = str(series.idxmax())
        title = f"{spec.agg.title()} of {spec.metric} over {spec.time_column}"
        points = [{"period": str(k), "value": _py(round(float(v), 4))} for k, v in series.items()]
        fig, ax = plt.subplots(figsize=(7, 3.4))
        ax.plot([p["period"] for p in points], [p["value"] for p in points], marker="o", color=_CHART_COLORS[0])
        ax.set_title(title)
        ax.set_ylabel(spec.metric)
        ax.tick_params(axis="x", rotation=45)
        image = _save_chart(fig, chart_dir, f"trend_{_slug(title)}")
        trends.append({"title": title, **spec.model_dump(), "points": points,
                       "first": _py(round(first, 4)), "last": _py(round(last, 4)),
                       "pct_change": _py(round(change, 2)) if change is not None else None,
                       "cagr_pct": _py(round(cagr, 2)) if cagr is not None else None,
                       "peak_period": peak_label})
        charts.append({"type": "line", "title": title, "x": [p["period"] for p in points],
                       "y": [p["value"] for p in points], "x_label": spec.time_column,
                       "y_label": spec.metric, "image": image})
        text = (f"{spec.agg.title()} of {spec.metric} moved from {fmt_num(round(first, 4))} "
                f"({points[0]['period']}) to {fmt_num(round(last, 4))} ({points[-1]['period']})")
        if change is not None:
            text += f", a change of {fmt_pct(change)}"
        if cagr is not None:
            text += f" (compound annual growth {cagr:.1f}% per period)"
        findings.append(text + f"; the peak period was {peak_label}.")

    # Correlations
    correlation: dict[str, Any] = {}
    corr_cols = [c for c in plan.correlation_columns if c in numeric][:8]
    if len(corr_cols) >= 2:
        matrix = df[corr_cols].corr(numeric_only=True).round(3)
        pairs = []
        for i, a in enumerate(corr_cols):
            for b in corr_cols[i + 1:]:
                value = matrix.loc[a, b]
                if not pd.isna(value):
                    pairs.append({"a": a, "b": b, "r": float(value)})
        pairs.sort(key=lambda p: abs(p["r"]), reverse=True)
        correlation = {"columns": corr_cols,
                       "matrix": {a: {b: _py(matrix.loc[a, b]) for b in corr_cols} for a in corr_cols},
                       "strongest_pairs": pairs[:5]}
        for pair in pairs[:2]:
            strength = "strong" if abs(pair["r"]) >= 0.7 else "moderate" if abs(pair["r"]) >= 0.4 else "weak"
            direction = "positive" if pair["r"] > 0 else "negative"
            findings.append(f"'{pair['a']}' and '{pair['b']}' show a {strength} {direction} correlation (r = {pair['r']:.3f}).")
    elif plan.correlation_columns:
        warnings.append("Correlation skipped: fewer than two valid numeric columns.")

    # Anomalies (IQR rule)
    anomalies = []
    for col in [c for c in plan.anomaly_columns if c in numeric][:6]:
        values = df[col].dropna()
        if len(values) < 8:
            continue
        q1, q3 = values.quantile(0.25), values.quantile(0.75)
        iqr = q3 - q1
        if iqr == 0:
            continue
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        outliers = df[(df[col] < low) | (df[col] > high)]
        if len(outliers):
            examples = outliers.head(5).astype(object).where(outliers.head(5).notna(), None)
            anomalies.append({"column": col, "count": int(len(outliers)),
                              "lower_bound": _py(round(float(low), 4)), "upper_bound": _py(round(float(high), 4)),
                              "examples": [{k: _py(v) for k, v in r.items()} for r in examples.to_dict("records")]})
            findings.append(
                f"{fmt_num(len(outliers))} outlier(s) detected in '{col}' outside the IQR range "
                f"[{fmt_num(round(float(low), 2))}, {fmt_num(round(float(high), 2))}]."
            )

    if not (aggregations or trends or correlation):
        warnings.append("No valid analyses could be run from the plan; only the profile is available.")

    return {
        "aggregations": aggregations,
        "trends": trends,
        "correlation": correlation,
        "anomalies": anomalies,
        "charts": charts,
        "key_findings": findings,
        "warnings": warnings,
    }
