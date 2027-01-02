import re
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from io import BytesIO
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet
from xml.sax.saxutils import escape
from docx import Document
from docx.shared import Inches

def load_file(upload):
    data = upload.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Maximum file size is 20 MB.")
    if upload.filename.lower().endswith(".csv"):
        return pd.read_csv(BytesIO(data), nrows=100001)
    return pd.read_excel(BytesIO(data), nrows=100001)

def summarize(df, question):
    """Deterministic analysis over the uploaded data; never invents records or labels."""
    q = (question or "").strip().casefold()
    normalized_question = re.sub(r"[^a-z0-9]+", " ", q).strip()
    matched = []
    if normalized_question:
        for col in df.columns:
            normalized_col = re.sub(r"[^a-z0-9]+", " ", str(col).casefold()).strip()
            if normalized_col and (normalized_col in normalized_question or normalized_col.replace(" ", "") in normalized_question.replace(" ", "")):
                matched.append(col)

    # If the user's wording does not mention an exact column name, still show
    # an honest automatic overview instead of returning an empty page.
    use_automatic = not q or not matched
    result = []
    if use_automatic:
        if q:
            result.append(("Question note", pd.DataFrame({
                "Details": ["No exact column name was found in the question. Showing an automatic overview of the uploaded data instead."]
            })))
        for col in df.columns:
            series = df[col]
            if pd.api.types.is_numeric_dtype(series):
                stats = series.describe().to_frame("value")
                result.append((f"{col} · numeric summary", stats))
            else:
                counts = series.fillna("(missing)").astype(str).value_counts().head(15).to_frame("count")
                result.append((f"{col} · most common values", counts))
        if not result:
            raise ValueError("No columns with analyzable data were found.")
        return result

    numeric = [c for c in matched if pd.api.types.is_numeric_dtype(df[c])]
    groups = [c for c in matched if c not in numeric]
    wants_mean = any(w in normalized_question.split() for w in ["average", "mean", "avg"])
    wants_sum = any(w in normalized_question.split() for w in ["sum", "total"])
    if groups:
        if numeric and (wants_sum or wants_mean):
            agg = "mean" if wants_mean else "sum"
            table = df.groupby(groups, dropna=False)[numeric].agg(agg).reset_index()
            result.append((f"{agg.title()} by " + ", ".join(map(str, groups)), table.head(100)))
        else:
            table = df.groupby(groups, dropna=False).size().reset_index(name="count")
            result.append(("Record count by " + ", ".join(map(str, groups)), table.head(100)))
    if numeric and not (groups and (wants_sum or wants_mean)):
        for col in numeric:
            result.append((f"{col} · numeric summary", df[col].describe().to_frame("value")))
    if not result:
        raise ValueError("The selected columns could not be analyzed.")
    return result

def chart(table):
    numeric = table.select_dtypes(include="number")
    if numeric.empty or table.empty:
        return None
    fig, ax = plt.subplots(figsize=(7, 3.5))
    numeric.iloc[:15, :3].plot(kind="bar", ax=ax)
    ax.set_xlabel("Record / category index")
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=140)
    plt.close(fig)
    return buf.getvalue()

def report(df, filename, results, question, fmt):
    out = BytesIO()
    overview = f"{filename} | {len(df)} rows | {len(df.columns)} columns"
    preview = df.head(5).fillna("").astype(str).to_string(index=False)
    if fmt == "Word":
        doc = Document()
        doc.add_heading("Prism Data Analysis", 0)
        doc.add_paragraph(overview)
        doc.add_heading("Dataset preview", 1)
        doc.add_paragraph(preview)
        doc.add_heading("Requested analysis", 1)
        doc.add_paragraph(question or "Automatic analysis")
        for title, table in results:
            doc.add_heading(title, 2)
            doc.add_paragraph(table.to_string(index=True)[:12000])
            img = chart(table)
            if img:
                doc.add_picture(BytesIO(img), width=Inches(6))
        doc.save(out)
    else:
        styles = getSampleStyleSheet()
        story = [Paragraph("Prism Data Analysis", styles["Title"]), Paragraph(escape(overview), styles["Normal"]), Spacer(1,12), Paragraph("Dataset preview", styles["Heading2"])]
        # Text paragraphs wrap; preview limited to first 8 columns for readability.
        for _, row in df.iloc[:5,:8].iterrows():
            story.append(Paragraph(escape(" | ".join(f"{k}: {v}" for k,v in row.items()))[:1500], styles["Normal"]))
        story += [Paragraph("Requested analysis", styles["Heading2"]), Paragraph(escape(question or "Automatic analysis"), styles["Normal"])]
        for title, table in results:
            story.append(Paragraph(escape(title), styles["Heading2"]))
            for line in table.head(30).to_string().splitlines():
                story.append(Paragraph(escape(line)[:180], styles["Code"]))
            img = chart(table)
            if img:
                story.append(Image(BytesIO(img), width=450, height=225))
        SimpleDocTemplate(out).build(story)
    return out.getvalue()

