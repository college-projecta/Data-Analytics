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
    """Deterministic, local analysis. No invented labels or predictions."""
    result = []
    if not question.strip():
        for col in df.columns:
            s = df[col]
            if pd.api.types.is_numeric_dtype(s):
                result.append((str(col), s.describe().to_frame("value")))
            else:
                result.append((str(col), s.fillna("(missing)").astype(str).value_counts().head(15).to_frame("count")))
        return result
    q = question.casefold()
    matched = [c for c in df.columns if str(c).casefold().replace("_"," ") in q]
    if not matched:
        raise ValueError("No column names matched. Include the exact column names in your question.")
    numeric = [c for c in matched if pd.api.types.is_numeric_dtype(df[c])]
    groups = [c for c in matched if c not in numeric]
    if groups:
        if numeric and any(w in q for w in ["sum","total","average","mean"]):
            agg = "mean" if any(w in q for w in ["average","mean"]) else "sum"
            table = df.groupby(groups, dropna=False)[numeric].agg(agg).reset_index()
        else:
            table = df.groupby(groups, dropna=False).size().reset_index(name="count")
        result.append(("Requested grouping", table.head(100)))
    else:
        for c in numeric:
            result.append((str(c), df[c].describe().to_frame("value")))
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

