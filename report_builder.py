"""Reference-style, data-grounded PDF and Word report builder for Prism Data Studio."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Image, PageBreak, Table, TableStyle,
    KeepTogether, HRFlowable
)
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.shared import Inches, Pt, RGBColor

from analysis_engine import summarize

NAVY = "#14233F"
TEAL = "#12888A"
RED = "#D44B62"
GOLD = "#E9AF4B"
SLATE = "#626E83"
PALE = "#EEF1F5"
INK = "#18243A"
MAX_VISUALS_PER_DATASET = 6


def _safe(value, limit=90):
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).replace("\x00", "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _num(value, digits=2):
    try:
        number = float(value)
        if not math.isfinite(number):
            return "—"
        if abs(number) >= 1_000_000:
            return f"{number:,.0f}"
        return f"{number:,.{digits}f}"
    except (TypeError, ValueError, OverflowError):
        return _safe(value, 50)


def _detect_dates(df):
    found = {}
    for col in df.columns:
        series = df[col]
        if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
            continue
        if pd.api.types.is_datetime64_any_dtype(series):
            parsed = pd.to_datetime(series, errors="coerce", utc=True)
        else:
            sample = series.dropna().astype(str).head(1500)
            if len(sample) < 4:
                continue
            try:
                parsed_sample = pd.to_datetime(sample, errors="coerce", utc=True, format="mixed")
            except (TypeError, ValueError):
                parsed_sample = pd.to_datetime(sample, errors="coerce", utc=True)
            if parsed_sample.notna().mean() < 0.85 or parsed_sample.nunique() < 3:
                continue
            try:
                parsed = pd.to_datetime(series.astype(str), errors="coerce", utc=True, format="mixed")
            except (TypeError, ValueError):
                parsed = pd.to_datetime(series.astype(str), errors="coerce", utc=True)
        if parsed.notna().sum() >= 4 and parsed.nunique() >= 3:
            found[col] = parsed
    return found


def _target_column(df, categorical, numeric):
    # Avoid calling an arbitrary low-cardinality field (for example, region) a model target.
    # Prefer semantic field names, or an explicitly boolean field.
    priority = ("class", "label", "target", "fraud", "outcome", "status", "result")
    candidates = []
    for col in df.columns:
        vals = df[col].nunique(dropna=True)
        if not (2 <= vals <= min(12, max(3, int(len(df) * 0.1)))):
            continue
        name = re.sub(r"[^a-z0-9]+", "", str(col).casefold())
        score = next((len(priority) - i for i, word in enumerate(priority) if word in name), 0)
        if pd.api.types.is_bool_dtype(df[col]):
            score = max(score, 1)
        if score > 0:
            candidates.append((score, -vals, col))
    if not candidates:
        return None
    return sorted(candidates, key=lambda x: (x[0], x[1]), reverse=True)[0][2]


def _chart(title, caption, draw, figsize=(7.4, 3.5)):
    fig, ax = plt.subplots(figsize=figsize, constrained_layout=True)
    try:
        draw(fig, ax)
        ax.set_title(title, fontsize=13, fontweight="bold", color=NAVY, pad=12)
        ax.grid(axis="y", alpha=0.2)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=95, bbox_inches="tight", facecolor="white")
        return {"title": title, "caption": caption, "image": buf.getvalue()}
    finally:
        plt.close(fig)


def _make_visuals(df, numeric, categorical, dates, target, chart_budget=6):
    visuals = {"balance": [], "amounts": [], "distributions": [], "trends": [], "relationships": [], "categories": []}

    if chart_budget <= 0:
        return visuals
    if target is not None:
        counts = df[target].fillna("(missing)").astype(str).value_counts().head(10)
        if len(counts) >= 2:
            def draw_balance(_fig, ax, counts=counts):
                bars = ax.bar(
                    [_safe(v, 24) for v in counts.index], counts.values,
                    color=[TEAL if i == 0 else RED if i == len(counts)-1 else SLATE for i in range(len(counts))]
                )
                ax.set_ylabel("Records")
                ax.yaxis.set_major_locator(MaxNLocator(integer=True))
                ax.tick_params(axis="x", labelrotation=15)
                total = int(counts.sum())
                for bar, value in zip(bars, counts.values):
                    ax.text(bar.get_x()+bar.get_width()/2, bar.get_height(),
                            f"{int(value):,}\n{value/total:.1%}", ha="center", va="bottom", fontsize=8)
            visuals["balance"].append(_chart(
                f"Distribution of {target}",
                f"The chart shows the number and share of records in each {target} group. A small group may be under-represented; missing values are shown as a separate group.",
                draw_balance
            ))

    numeric_var = [c for c in numeric if df[c].nunique(dropna=True) >= 3]
    numeric_var = sorted(numeric_var, key=lambda c: float(df[c].std()) if pd.notna(df[c].std()) else 0, reverse=True)
    for col in numeric_var[:2]:
        if sum(map(len, visuals.values())) >= chart_budget:
            break
        vals = pd.to_numeric(df[col], errors="coerce").dropna()
        if len(vals) < 4:
            continue
        def draw_hist(_fig, ax, vals=vals, col=col):
            sample = vals.sample(20000, random_state=17) if len(vals) > 20000 else vals
            ax.hist(sample, bins=min(28, max(8, int(math.sqrt(len(sample))))), color=TEAL, edgecolor="white")
            ax.axvline(vals.mean(), color=RED, linestyle="--", linewidth=1.8, label=f"Mean {_num(vals.mean())}")
            ax.axvline(vals.median(), color=NAVY, linestyle=":", linewidth=1.8, label=f"Median {_num(vals.median())}")
            ax.set_xlabel(str(col))
            ax.set_ylabel("Records")
            ax.legend(fontsize=8)
        visuals["distributions"].append(_chart(
            f"Distribution of {col}",
            f"The histogram shows the spread of {col}. The dashed line is the mean and the dotted line is the median. A large gap between them often signals skew; extreme values should be reviewed, not automatically removed.",
            draw_hist
        ))

    if target is not None and numeric_var and sum(map(len, visuals.values())) < chart_budget:
        col = numeric_var[0]
        groups, labels = [], []
        for label, part in df.groupby(target, dropna=False, sort=False):
            values = pd.to_numeric(part[col], errors="coerce").dropna()
            if len(values) >= 3:
                groups.append(values.sample(min(len(values), 12000), random_state=23) if len(values) > 12000 else values)
                labels.append(_safe(label, 20))
            if len(groups) >= 5:
                break
        if len(groups) >= 2:
            def draw_box(_fig, ax, groups=groups, labels=labels):
                ax.boxplot(
                    groups, tick_labels=labels, showfliers=False, patch_artist=True,
                    boxprops={"facecolor": "#8FC7C7", "color": TEAL},
                    medianprops={"color": RED, "linewidth": 2}
                )
                ax.set_ylabel(str(col))
                ax.tick_params(axis="x", labelrotation=15)
            visuals["amounts"].append(_chart(
                f"{col} spread by {target}",
                f"This box plot compares the median and middle 50% of {col} for each {target} group. Whiskers summarize the central spread; extreme points are hidden here to keep the comparison readable.",
                draw_box
            ))

    if dates and sum(map(len, visuals.values())) < chart_budget:
        date_col = next(iter(dates))
        counts = pd.DataFrame({"date": dates[date_col]}).dropna()
        if len(counts) >= 4:
            span = max(1, (counts.date.max() - counts.date.min()).days)
            freq = "ME" if span > 120 else "D"
            counts = counts.set_index("date").resample(freq).size()
            counts = counts[counts > 0].tail(60)
            if len(counts) >= 3:
                def draw_time(_fig, ax, counts=counts):
                    ax.plot(counts.index, counts.values, color=TEAL, marker="o", linewidth=2, markersize=3)
                    ax.set_ylabel("Records")
                    ax.set_xlabel(str(date_col))
                    _fig.autofmt_xdate()
                visuals["trends"].append(_chart(
                    f"Records over time ({date_col})",
                    f"Records are grouped by {'month' if freq == 'ME' else 'day'} using {date_col}. Peaks and drops describe the uploaded period only; they are not a forecast.",
                    draw_time
                ))

    if len(numeric) >= 2 and sum(map(len, visuals.values())) < chart_budget:
        corr = df[numeric[:12]].corr(numeric_only=True)
        pairs = []
        for i, left in enumerate(corr.columns):
            for right in corr.columns[i+1:]:
                value = corr.loc[left, right]
                if pd.notna(value):
                    pairs.append((left, right, float(value)))
        pairs.sort(key=lambda x: abs(x[2]), reverse=True)
        if pairs:
            top = pairs[:10]
            def draw_corr(_fig, ax, top=top):
                labels = [f"{_safe(a, 18)} / {_safe(b, 18)}" for a, b, _ in top][::-1]
                values = [v for _, _, v in top][::-1]
                ax.barh(labels, values, color=[TEAL if v >= 0 else RED for v in values])
                ax.axvline(0, color=NAVY, linewidth=0.8)
                ax.set_xlim(-1, 1)
                ax.set_xlabel("Pearson correlation")
            visuals["relationships"].append(_chart(
                "Strongest numeric correlations",
                "This chart ranks pairs by the absolute Pearson correlation. Values range from -1 to +1. Correlation measures a linear association and does not prove cause and effect.",
                draw_corr
            ))

    cat_options = [c for c in categorical if c != target and 2 <= df[c].nunique(dropna=True) <= 20]
    if cat_options and sum(map(len, visuals.values())) < chart_budget:
        col = cat_options[0]
        counts = df[col].fillna("(missing)").astype(str).value_counts().head(10).sort_values()
        def draw_cat(_fig, ax, counts=counts):
            bars = ax.barh([_safe(v, 28) for v in counts.index], counts.values, color=TEAL)
            ax.set_xlabel("Records")
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
            for bar, value in zip(bars, counts.values):
                ax.text(bar.get_width(), bar.get_y()+bar.get_height()/2, f" {int(value):,}", va="center", fontsize=8)
        visuals["categories"].append(_chart(
            f"Most frequent values in {col}",
            f"The chart compares the ten most common values in {col}. Frequencies are calculated from the uploaded records, including missing values as their own group.",
            draw_cat
        ))

    return visuals


def build_dataset_analysis(filename, df, question="", chart_budget=6):
    rows, col_count = len(df), len(df.columns)
    total_cells = max(1, rows * col_count)
    missing_by_col = df.isna().sum()
    missing_cells = int(missing_by_col.sum())
    duplicate_rows = int(df.duplicated().sum())
    completeness = 100 * (1 - missing_cells / total_cells)
    dates = _detect_dates(df)
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    categorical = [c for c in df.columns if c not in numeric and c not in dates]
    target = _target_column(df, categorical, numeric)

    profile_rows = []
    for col in df.columns:
        series = df[col]
        if col in numeric:
            kind = "Numeric"
        elif col in dates:
            kind = "Date / time"
        elif pd.api.types.is_bool_dtype(series):
            kind = "Boolean"
        else:
            kind = "Category / text"
        samples = " · ".join(_safe(x, 24) for x in series.dropna().head(2).tolist())
        profile_rows.append({
            "Column": _safe(col, 55), "Type": kind,
            "Missing": f"{int(series.isna().sum()):,} ({series.isna().mean():.1%})",
            "Unique": f"{int(series.nunique(dropna=True)):,}", "Example values": samples
        })
    profile = pd.DataFrame(profile_rows)

    numeric_rows, categorical_rows, findings = [], [], []
    for col in numeric[:12]:
        values = pd.to_numeric(df[col], errors="coerce").dropna()
        if values.empty:
            continue
        q1, median, q3 = values.quantile([.25, .5, .75]).tolist()
        iqr = q3 - q1
        outliers = int(((values < q1 - 1.5*iqr) | (values > q3 + 1.5*iqr)).sum()) if iqr > 0 else 0
        numeric_rows.append({
            "Measure": _safe(col, 50), "Count": f"{len(values):,}",
            "Mean": _num(values.mean()), "Median": _num(median),
            "25th pct": _num(q1), "75th pct": _num(q3),
            "Minimum": _num(values.min()), "Maximum": _num(values.max()),
            "IQR outliers": f"{outliers:,}"
        })
        if outliers:
            findings.append(f"{col}: {outliers:,} potential outlier value(s) ({outliers/len(values):.1%}) by the 1.5 × IQR rule. Review these records; an outlier is not automatically an error.")
        skew = values.skew()
        if pd.notna(skew) and abs(skew) >= 1:
            findings.append(f"{col} is strongly skewed ({_num(skew)} skewness); its median may represent a typical value better than its mean.")

    for col in categorical[:10]:
        values = df[col].fillna("(missing)").astype(str)
        counts = values.value_counts()
        if counts.empty:
            continue
        categorical_rows.append({
            "Column": _safe(col, 50), "Unique": f"{values.nunique():,}",
            "Most common": _safe(counts.index[0], 50), "Count": f"{int(counts.iloc[0]):,}",
            "Share": f"{counts.iloc[0]/len(values):.1%}"
        })
        if len(counts) > 1 and counts.iloc[0] / len(values) >= .5:
            findings.append(f"{col}: '{_safe(counts.index[0], 45)}' is the most common value, representing {counts.iloc[0]/len(values):.1%} of records.")

    if missing_cells:
        col = missing_by_col.idxmax()
        pct = missing_by_col.max() / rows
        findings.insert(0, f"{missing_cells:,} cells are missing ({missing_cells/total_cells:.1%} of all cells). {col} has the most missing values ({pct:.1%}).")
    else:
        findings.insert(0, "No missing cells were found in the uploaded dataset.")
    if duplicate_rows:
        findings.append(f"{duplicate_rows:,} fully duplicated rows were detected ({duplicate_rows/rows:.1%} of records). Confirm whether they are valid repeated events or duplicate entries.")
    else:
        findings.append("No fully duplicated rows were detected.")

    class_table = pd.DataFrame()
    if target is not None:
        class_counts = df[target].fillna("(missing)").astype(str).value_counts()
        class_table = pd.DataFrame({
            "Group": class_counts.index, "Records": class_counts.values,
            "Share": [f"{x/class_counts.sum():.1%}" for x in class_counts.values]
        })
        if len(class_counts) >= 2:
            rare = class_counts.index[-1]
            share = class_counts.iloc[-1] / class_counts.sum()
            findings.append(f"{target}: the least frequent group is '{_safe(rare,40)}' ({int(class_counts.iloc[-1]):,} records, {share:.2%}). Consider this imbalance when interpreting overall averages or model accuracy.")

    correlation_rows = []
    if len(numeric) >= 2:
        corr = df[numeric[:30]].corr(numeric_only=True)
        for i, left in enumerate(corr.columns):
            for right in corr.columns[i+1:]:
                val = corr.loc[left, right]
                if pd.notna(val):
                    correlation_rows.append((left, right, float(val)))
        correlation_rows.sort(key=lambda x: abs(x[2]), reverse=True)
        for left, right, val in correlation_rows[:2]:
            if abs(val) >= .5:
                findings.append(f"{left} and {right} have a {'strong' if abs(val)>=.7 else 'moderate'} {'positive' if val>0 else 'negative'} linear association (r = {val:.2f}); this does not establish causation.")
    correlation = pd.DataFrame([
        {"Variable 1": a, "Variable 2": b, "Pearson r": _num(v, 3)}
        for a, b, v in correlation_rows[:15]
    ])

    if dates:
        col, values = next(iter(dates.items()))
        findings.append(f"A date/time field ({col}) was detected, spanning {values.min().strftime('%d %b %Y')} to {values.max().strftime('%d %b %Y')} where parseable.")
    if len(findings) < 4:
        findings.append("No dominant statistical pattern was detected by the standard checks; review the charts and column profile for context.")

    visuals = _make_visuals(df, numeric, categorical, dates, target, chart_budget)
    remaining_visuals = MAX_VISUALS_PER_DATASET
    for group in ("balance", "amounts", "distributions", "trends", "relationships", "categories"):
        visuals[group] = visuals[group][:remaining_visuals]
        remaining_visuals = max(0, remaining_visuals - len(visuals[group]))

    exec_summary = (
        f"{filename} contains {rows:,} records across {col_count:,} fields. "
        f"Overall cell completeness is {completeness:.1f}%; {len(numeric)} numeric and "
        f"{len(categorical)} category/text field(s) were identified. "
        f"The analysis found {duplicate_rows:,} fully duplicated rows and {missing_cells:,} missing cells."
    )
    if target is not None:
        exec_summary += f" {target} was selected as a possible grouping/label field with {df[target].nunique(dropna=True)} observed values."
    metrics = [
        {"value": f"{rows:,}", "label": "Records"},
        {"value": f"{col_count:,}", "label": "Columns"},
        {"value": f"{completeness:.1f}%", "label": "Complete cells"},
        {"value": f"{duplicate_rows:,}", "label": "Duplicate rows"}
    ]
    if target is not None and len(class_table):
        minority = float(class_table.iloc[-1]["Share"].replace("%", ""))
        metrics[2] = {"value": f"{minority:.2f}%", "label": "Smallest group share"}

    recommendations = []
    if missing_cells:
        recommendations.append(f"Review missing values in {missing_by_col.idxmax()} and decide whether to repair, exclude or retain them based on the field's meaning.")
    if duplicate_rows:
        recommendations.append("Check duplicated records before removing them; some event datasets legitimately contain repeated values.")
    if any("outlier" in f for f in findings):
        recommendations.append("Inspect potential outliers in context. Do not remove unusual values solely because they are outside a statistical rule.")
    if target is not None:
        recommendations.append(f"When comparing outcomes by {target}, report per-group counts and class-specific precision/recall rather than relying on overall accuracy alone.")
    if len(numeric) >= 2:
        recommendations.append("Investigate the strongest numeric relationships with domain context; correlation alone does not establish a causal mechanism.")
    if dates:
        recommendations.append("For time-based comparisons, use chronological splits and state the date range covered by each period.")
    if not recommendations:
        recommendations.append("Confirm column definitions and collection methods with the data owner before using these descriptive patterns for decisions.")
    limitations = [
        "This report is generated from the uploaded file only. Column meanings, units and collection methods are not inferred when they are not documented in the data.",
        "Missing values, duplicates and outliers are flags for review; they are not automatically mistakes.",
        "Relationships are descriptive. Correlation does not prove that one variable causes another.",
        "No predictive model was trained and no future values are forecast by this report."
    ]
    question_results = summarize(df, question) if question else []
    return {
        "name": filename, "rows": rows, "columns": col_count, "missing": missing_cells,
        "quality": {"missing_cells": missing_cells, "missing_pct": round(100-completeness, 2),
                    "complete_pct": round(completeness, 2), "duplicates": duplicate_rows},
        "metrics": metrics, "executive_summary": exec_summary, "findings": findings[:10],
        "profile": profile, "numeric_summary": pd.DataFrame(numeric_rows),
        "categorical_summary": pd.DataFrame(categorical_rows), "class_summary": class_table,
        "correlation_summary": correlation, "visuals": visuals,
        "recommendations": recommendations[:6], "limitations": limitations,
        "target": _safe(target, 50) if target is not None else None,
        "numeric_columns": [str(c) for c in numeric], "date_columns": [str(c) for c in dates],
        "question_results": question_results
    }


def _analysis_item(item, question=""):
    if len(item) == 3 and isinstance(item[2], dict) and "executive_summary" in item[2]:
        return item[2]
    if len(item) == 3:
        filename, df, _ = item
    else:
        filename, df = item
    return build_dataset_analysis(filename, df, question)


def _pdf_fonts():
    try:
        root = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        regular, bold = root / "DejaVuSans.ttf", root / "DejaVuSans-Bold.ttf"
        if regular.exists() and "PrismSans" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("PrismSans", str(regular)))
        if bold.exists() and "PrismSans-Bold" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("PrismSans-Bold", str(bold)))
        return (
            "PrismSans" if "PrismSans" in pdfmetrics.getRegisteredFontNames() else "Helvetica",
            "PrismSans-Bold" if "PrismSans-Bold" in pdfmetrics.getRegisteredFontNames() else "Helvetica-Bold"
        )
    except Exception:
        return "Helvetica", "Helvetica-Bold"


def _styles():
    regular, bold = _pdf_fonts()
    s = getSampleStyleSheet()
    s.add(ParagraphStyle(name="PrismBody", parent=s["BodyText"], fontName=regular,
                         fontSize=8.3, leading=11.3, textColor=colors.HexColor(INK), spaceAfter=5))
    s.add(ParagraphStyle(name="PrismSmall", parent=s["BodyText"], fontName=regular,
                         fontSize=6.9, leading=9, textColor=colors.HexColor("#58657A")))
    s.add(ParagraphStyle(name="PrismTitle", parent=s["Title"], fontName=bold,
                         fontSize=21, leading=25, textColor=colors.white, alignment=0))
    s.add(ParagraphStyle(name="PrismSubtitle", parent=s["BodyText"], fontName=regular,
                         fontSize=8.3, leading=11, textColor=colors.HexColor("#E6EAF1")))
    s.add(ParagraphStyle(name="PrismH1", parent=s["Heading1"], fontName=bold,
                         fontSize=14, leading=17, textColor=colors.HexColor(NAVY), spaceBefore=7, spaceAfter=6))
    s.add(ParagraphStyle(name="PrismH2", parent=s["Heading2"], fontName=bold,
                         fontSize=10, leading=12, textColor=colors.HexColor(NAVY), spaceBefore=6, spaceAfter=4))
    s.add(ParagraphStyle(name="PrismTableHead", parent=s["BodyText"], fontName=bold,
                         fontSize=6.8, leading=8.2, textColor=colors.white))
    s.add(ParagraphStyle(name="PrismKpi", parent=s["BodyText"], fontName=bold,
                         fontSize=17, leading=20, textColor=colors.white, alignment=TA_CENTER))
    return s


def _data_table(df, styles, max_rows=30, max_cols=8, widths=None):
    if df is None or df.empty:
        return None
    view = df.head(max_rows).iloc[:, :max_cols]
    data = [[Paragraph(escape(str(c)), styles["PrismTableHead"]) for c in view.columns]]
    for row in view.itertuples(index=False, name=None):
        data.append([Paragraph(escape(_safe(x, 75)), styles["PrismSmall"]) for x in row])
    if widths is None:
        widths = [7.32 * inch / len(view.columns)] * len(view.columns)
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)),
        ("GRID", (0, 0), (-1, -1), .35, colors.HexColor("#D8DEE8")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(PALE)]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4)
    ]))
    return table


def _kpi_cards(metrics, styles):
    palette = [NAVY, TEAL, RED, SLATE]
    cells = []
    for metric in metrics[:4]:
        cells.append(Paragraph(
            f"{escape(str(metric['value']))}<br/><font size='6'>{escape(str(metric['label']))}</font>",
            styles["PrismKpi"]
        ))
    table = Table([cells], colWidths=[1.83*inch]*4, rowHeights=[.72*inch])
    commands = []
    for i, color in enumerate(palette):
        commands.extend([
            ("BACKGROUND", (i, 0), (i, 0), colors.HexColor(color)),
            ("BOX", (i, 0), (i, 0), 1, colors.white), ("VALIGN", (i, 0), (i, 0), "MIDDLE"),
            ("LEFTPADDING", (i, 0), (i, 0), 4), ("RIGHTPADDING", (i, 0), (i, 0), 4)
        ])
    table.setStyle(TableStyle(commands))
    return table


def _banner(title, subtitle, styles):
    table = Table(
        [[Paragraph(escape(title), styles["PrismTitle"])],
         [Paragraph(escape(subtitle), styles["PrismSubtitle"])]],
        colWidths=[7.32*inch], rowHeights=[.65*inch, .38*inch]
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(NAVY)),
        ("LEFTPADDING", (0, 0), (-1, -1), 15), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, -1), (-1, -1), 4, colors.HexColor(GOLD))
    ]))
    return table


def _visual_pairs(visuals, styles):
    out = []
    for i in range(0, len(visuals), 2):
        cards = []
        for visual in visuals[i:i+2]:
            caption = Paragraph(escape(visual["caption"]), styles["PrismSmall"])
            img = Image(BytesIO(visual["image"]), width=3.45*inch, height=1.82*inch)
            cards.append([Paragraph(escape(visual["title"]), styles["PrismH2"]), img, caption])
        while len(cards) < 2:
            cards.append("")
        table = Table([[cards[0], cards[1]]], colWidths=[3.62*inch, 3.62*inch], hAlign="LEFT")
        table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 5)
        ]))
        out.extend([table, Spacer(1, 8)])
    return out


def _page_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor("#929BAB"))
    canvas.drawRightString(A4[0]-.55*inch, .30*inch, f"Page {doc.page}")
    canvas.restoreState()


def _report_title(analyses):
    if len(analyses) != 1:
        return "Data Analysis Report"
    stem = Path(str(analyses[0]["name"])).stem
    stem = re.sub(r"[_-]+", " ", stem).strip()
    lower = stem.casefold()
    if "credit card fraud" in lower:
        return "Credit Card Fraud Analysis"
    if ("covid" in lower or "covid19" in lower) and ("vaccine" in lower or "vaccination" in lower):
        return "COVID-19 Vaccination Report"
    words = stem.title()
    return words if "analysis" in lower or "report" in lower else words + " Analysis Report"


def _evidence_table(analysis):
    items = []
    q = analysis["quality"]
    items.append({"Finding":"Data completeness","Evidence":f"{q['complete_pct']:.1f}% of cells are populated","Confidence":"High: directly computed"})
    items.append({"Finding":"Duplicate rows","Evidence":f"{q['duplicates']:,} fully duplicated rows","Confidence":"High: directly computed"})
    if analysis["target"]:
        counts = analysis["class_summary"]
        if not counts.empty:
            items.append({"Finding":f"Group balance ({analysis['target']})","Evidence":f"{counts.iloc[-1]['Group']}: {counts.iloc[-1]['Share']}","Confidence":"High: direct count"})
    if not analysis["correlation_summary"].empty:
        top = analysis["correlation_summary"].iloc[0]
        items.append({"Finding":"Strongest numeric association","Evidence":f"{top['Variable 1']} / {top['Variable 2']}: r = {top['Pearson r']}","Confidence":"Moderate: linear association only"})
    if any("outlier" in x.casefold() for x in analysis["findings"]):
        items.append({"Finding":"Potential outliers","Evidence":"One or more measures exceed the 1.5 × IQR fences","Confidence":"Moderate: rule-based flag"})
    return pd.DataFrame(items)


def report_many(datasets, question=""):
    """Render reference-style multi-page PDF reports with KPIs, charts, interpretation and evidence."""
    analyses = [_analysis_item(x, question) for x in datasets]
    out = BytesIO()
    styles = _styles()
    report_title = _report_title(analyses)
    subtitle = "Dataset profile, patterns and analytical guidance"
    if len(analyses) > 1:
        subtitle = f"Combined analysis of {len(analyses)} uploaded spreadsheet files"
    story = [_banner(report_title, subtitle, styles), Spacer(1, 13)]

    if len(analyses) == 1:
        metrics = analyses[0]["metrics"]
    else:
        total_rows = sum(x["rows"] for x in analyses)
        total_cols = sum(x["columns"] for x in analyses)
        total_missing = sum(x["missing"] for x in analyses)
        metrics = [
            {"value":f"{len(analyses):,}","label":"Files analysed"},
            {"value":f"{total_rows:,}","label":"Total records"},
            {"value":f"{total_cols:,}","label":"Total columns"},
            {"value":f"{total_missing:,}","label":"Missing cells"}
        ]
    story.extend([_kpi_cards(metrics, styles), Spacer(1, 11), Paragraph("1. Executive summary", styles["PrismH1"])])
    if len(analyses) == 1:
        story.append(Paragraph(escape(analyses[0]["executive_summary"]), styles["PrismBody"]))
    else:
        story.append(Paragraph(
            f"This report combines {len(analyses)} spreadsheets. Each file is analysed independently so that its own structure, quality and findings remain visible.",
            styles["PrismBody"]
        ))
        for a in analyses:
            story.append(Paragraph(f"<b>{escape(a['name'])}:</b> {escape(a['executive_summary'])}", styles["PrismBody"]))
    story.append(Paragraph("2. About the dataset", styles["PrismH1"]))
    if len(analyses) == 1:
        a = analyses[0]
        info = pd.DataFrame([
            {"Item":"Uploaded file","Detail":a["name"]},
            {"Item":"Records and fields","Detail":f"{a['rows']:,} records across {a['columns']:,} fields"},
            {"Item":"Detected data types","Detail":f"{len(a['numeric_columns'])} numeric; {len(a['date_columns'])} date/time; remaining fields categorical or text"},
            {"Item":"Quality","Detail":f"{a['quality']['missing_pct']:.1f}% missing cells; {a['quality']['duplicates']:,} fully duplicated rows"},
            {"Item":"Grouping field","Detail":a["target"] or "No clear low-cardinality label/group field detected"}
        ])
        story.append(_data_table(info, styles, max_rows=8, max_cols=2, widths=[1.55*inch, 5.7*inch]))
        story.append(Paragraph("Column profile", styles["PrismH2"]))
        story.append(_data_table(a["profile"], styles, max_rows=16, max_cols=5))
        if len(a["profile"]) > 16:
            story.append(Paragraph(
                f"Showing 16 of {len(a['profile'])} columns. All columns remain available in the analysis results.",
                styles["PrismSmall"]
            ))
    else:
        info = pd.DataFrame([
            {"File":a["name"],"Rows":f"{a['rows']:,}","Columns":a["columns"],"Completeness":f"{a['quality']['complete_pct']:.1f}%"}
            for a in analyses
        ])
        story.append(_data_table(info, styles, max_rows=25, max_cols=4))
    story.append(PageBreak())

    for idx, a in enumerate(analyses):
        if idx:
            story.append(PageBreak())
        story.append(Paragraph(f"3. Class balance and numeric patterns - {escape(a['name'])}", styles["PrismH1"]))
        if a["class_summary"].empty:
            story.append(Paragraph(
                "No obvious low-cardinality grouping or target field was detected. The charts below describe the main numeric and categorical patterns without assigning a target label.",
                styles["PrismBody"]
            ))
        else:
            story.append(Paragraph(
                f"The field <b>{escape(a['target'])}</b> was selected as a possible class/group field because it contains a small number of distinct values. This is a heuristic selection; confirm it matches the business meaning of the data.",
                styles["PrismBody"]
            ))
            story.append(_data_table(a["class_summary"], styles, max_rows=12, max_cols=3))
        if a["visuals"]["balance"]:
            story.extend(_visual_pairs(a["visuals"]["balance"], styles))
        if a["visuals"]["amounts"]:
            story.extend(_visual_pairs(a["visuals"]["amounts"], styles))
        elif a["visuals"]["distributions"] and not a["target"]:
            story.extend(_visual_pairs(a["visuals"]["distributions"][:2], styles))
        if not a["numeric_summary"].empty:
            story.append(Paragraph("Numeric measures", styles["PrismH2"]))
            story.append(_data_table(a["numeric_summary"], styles, max_rows=12, max_cols=9))
        for finding in a["findings"][:4]:
            story.append(Paragraph("<b>Analysis:</b> " + escape(finding), styles["PrismSmall"]))
        story.append(PageBreak())

        if a["target"] and a["visuals"]["distributions"]:
            story.append(Paragraph("Distribution of numeric measures", styles["PrismH1"]))
            story.extend(_visual_pairs(a["visuals"]["distributions"], styles))
        story.append(Paragraph("4. Trends over time", styles["PrismH1"]))
        if a["visuals"]["trends"]:
            story.extend(_visual_pairs(a["visuals"]["trends"], styles))
        else:
            story.append(Paragraph(
                "No reliable date/time field with enough distinct values was detected. A time trend cannot be inferred from this file.",
                styles["PrismBody"]
            ))
        story.append(Paragraph("5. Which features move together", styles["PrismH1"]))
        if a["visuals"]["relationships"]:
            story.extend(_visual_pairs(a["visuals"]["relationships"], styles))
            story.append(_data_table(a["correlation_summary"], styles, max_rows=10, max_cols=3))
        else:
            story.append(Paragraph(
                "At least two varying numeric fields are needed for a correlation comparison. This dataset does not contain enough eligible numeric columns.",
                styles["PrismBody"]
            ))
        if a["visuals"]["categories"]:
            story.append(Paragraph("Category patterns", styles["PrismH2"]))
            story.extend(_visual_pairs(a["visuals"]["categories"], styles))
        story.append(PageBreak())

        story.append(Paragraph("6. Key findings", styles["PrismH1"]))
        for finding in a["findings"]:
            story.append(Paragraph("• " + escape(finding), styles["PrismBody"]))
        if a["question_results"]:
            story.append(Paragraph("Question-focused analysis", styles["PrismH2"]))
            for question_title, table_df in a["question_results"][:3]:
                story.append(Paragraph(escape(str(question_title)), styles["PrismSmall"]))
                story.append(_data_table(table_df.reset_index(), styles, max_rows=8, max_cols=6))
        story.append(Paragraph("7. Recommended approach", styles["PrismH1"]))
        rec_rows = [[Paragraph("Step", styles["PrismTableHead"]), Paragraph("Recommendation", styles["PrismTableHead"])]]
        for i, rec in enumerate(a["recommendations"], 1):
            rec_rows.append([Paragraph(str(i), styles["PrismSmall"]), Paragraph(escape(rec), styles["PrismSmall"])])
        rec_table = Table(rec_rows, colWidths=[.55*inch, 6.7*inch], repeatRows=1)
        rec_table.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0),colors.HexColor(NAVY)),
            ("GRID",(0,0),(-1,-1),.3,colors.HexColor("#D8DEE8")),
            ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor(PALE)]),
            ("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),5),
            ("RIGHTPADDING",(0,0),(-1,-1),5),("TOPPADDING",(0,0),(-1,-1),4),
            ("BOTTOMPADDING",(0,0),(-1,-1),4)
        ]))
        story.append(rec_table)
        story.append(Paragraph("8. Limitations", styles["PrismH1"]))
        for note in a["limitations"]:
            story.append(Paragraph("• " + escape(note), styles["PrismSmall"]))
        story.append(PageBreak())

        story.append(Paragraph("9. Statistical evidence", styles["PrismH1"]))
        if not a["class_summary"].empty:
            story.append(Paragraph("Group counts and proportions", styles["PrismH2"]))
            story.append(_data_table(a["class_summary"], styles, max_rows=12, max_cols=3))
        if not a["numeric_summary"].empty:
            story.append(Paragraph("Numeric distribution statistics", styles["PrismH2"]))
            story.append(_data_table(a["numeric_summary"], styles, max_rows=12, max_cols=9))
        if not a["categorical_summary"].empty:
            story.append(Paragraph("Most frequent category values", styles["PrismH2"]))
            story.append(_data_table(a["categorical_summary"], styles, max_rows=10, max_cols=5))
        if not a["correlation_summary"].empty:
            story.append(Paragraph("Correlation coefficients", styles["PrismH2"]))
            story.append(_data_table(a["correlation_summary"], styles, max_rows=10, max_cols=3))
        story.append(Paragraph("10. Evidence summary", styles["PrismH1"]))
        evidence = _evidence_table(a)
        story.append(Paragraph(
            "The table below separates directly observed counts from statistical indicators and heuristic flags. Confidence labels describe the strength of the measurement, not the importance of a finding.",
            styles["PrismBody"]
        ))
        story.append(_data_table(evidence, styles, max_rows=12, max_cols=3))
        story.append(Spacer(1, 7))
        story.append(Paragraph("Source and method", styles["PrismH2"]))
        story.append(Paragraph(
            f"Source: uploaded file {escape(a['name'])}. Statistics and visualisations are calculated from this file. No external facts or records were added; no predictive model was trained.",
            styles["PrismSmall"]
        ))

    doc = SimpleDocTemplate(
        out, pagesize=A4, leftMargin=.55*inch, rightMargin=.55*inch,
        topMargin=.42*inch, bottomMargin=.55*inch, title=report_title, author="Prism Data Studio"
    )
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return out.getvalue()


def _word_table(document, df, max_rows=30, max_cols=8):
    if df is None or df.empty:
        return
    view = df.head(max_rows).iloc[:, :max_cols]
    table = document.add_table(rows=1, cols=len(view.columns))
    table.style = "Light Shading Accent 1"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, col in enumerate(view.columns):
        cell = table.rows[0].cells[i]
        cell.text = str(col)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for _, row in view.iterrows():
        cells = table.add_row().cells
        for i, value in enumerate(row.tolist()):
            cells[i].text = _safe(value, 100)
            cells[i].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def report_many_word(datasets, question=""):
    analyses = [_analysis_item(x, question) for x in datasets]
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(.55)
    section.bottom_margin = Inches(.55)
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(9)
    for style in ("Title", "Heading 1", "Heading 2"):
        doc.styles[style].font.color.rgb = RGBColor(20, 35, 63)
    title = _report_title(analyses)
    doc.add_heading(title, 0)
    p = doc.add_paragraph("Dataset profile, patterns and analytical guidance")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_heading("Executive Summary", level=1)
    for a in analyses:
        doc.add_paragraph(a["executive_summary"])
    doc.add_heading("About the Dataset", level=1)
    for a in analyses:
        doc.add_heading(a["name"], level=2)
        _word_table(doc, a["profile"], max_rows=30, max_cols=5)
        doc.add_heading("Key Findings", level=2)
        for item in a["findings"]:
            doc.add_paragraph(item, style="List Bullet")
        doc.add_heading("Numeric Measures", level=2)
        _word_table(doc, a["numeric_summary"], max_rows=20, max_cols=9)
        doc.add_heading("Category Breakdown", level=2)
        _word_table(doc, a["categorical_summary"], max_rows=20, max_cols=5)
        doc.add_heading("Visual Analysis", level=2)
        for group in a["visuals"].values():
            for visual in group:
                doc.add_heading(visual["title"], level=3)
                doc.add_picture(BytesIO(visual["image"]), width=Inches(6.1))
                doc.add_paragraph(visual["caption"])
        doc.add_heading("Recommended Approach", level=2)
        for item in a["recommendations"]:
            doc.add_paragraph(item, style="List Bullet")
        doc.add_heading("Limitations", level=2)
        for item in a["limitations"]:
            doc.add_paragraph(item, style="List Bullet")
        doc.add_heading("Evidence Summary", level=2)
        _word_table(doc, _evidence_table(a), max_rows=12, max_cols=3)
        doc.add_paragraph(f"Source: uploaded file {a['name']}. Values are calculated from the uploaded records; no predictive model was trained.")
    out = BytesIO()
    doc.save(out)
    return out.getvalue()
