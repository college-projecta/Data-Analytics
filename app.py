import streamlit as st
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from io import BytesIO
from pathlib import Path
import re
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from xml.sax.saxutils import escape
from docx import Document
from docx.shared import Inches

st.set_page_config(page_title="Prism | Data Studio", page_icon="◈", layout="wide")
st.markdown("""<style>
.stApp{background:radial-gradient(ellipse at 85% 0%,#292064 0%,#10162e 40%,#090e20 85%);color:#f1f4ff}
.hero{padding:2rem;border:1px solid #7467c9;border-radius:24px;background:linear-gradient(135deg,#20294d,#342663);box-shadow:0 16px 50px #080b22;perspective:800px}
.hero h1{font-size:clamp(2rem,5vw,4rem);margin:0;background:linear-gradient(90deg,#fff,#a5b4fc,#d8b4fe);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.hero p{color:#d5dafa;font-size:1.1rem}
.hero{position:relative;overflow:hidden;min-height:180px}
.hero:after{content:"";position:absolute;right:-35px;top:-65px;width:210px;height:210px;border:1px solid #a99aff;border-radius:40px;transform:rotate(32deg) rotateX(35deg);box-shadow:0 0 40px #9278ff55;pointer-events:none}
.cube{float:right;font-size:4rem;transform:rotate(-12deg);color:#b4a2ff;text-shadow:6px 7px 0 #5944ac,12px 14px 20px #080b22;animation:float 4s ease-in-out infinite}
@keyframes float{0%,100%{transform:translateY(0) rotate(-12deg)}50%{transform:translateY(-12px) rotate(4deg)}}
@media(prefers-reduced-motion:reduce){.cube{animation:none}}
[data-testid="stFileUploader"],[data-testid="stTextArea"]{border-radius:16px}
[data-testid="stFileUploader"] section{background:#1b2543;border:1px dashed #9282e8;border-radius:18px}
.stButton button,.stDownloadButton button{border-radius:12px}
[data-testid="stSidebar"]{background:#121a32}
</style><div class="hero"><span class="cube">◈</span><h1>Prism Data Studio</h1><p>Turn your own spreadsheets into visual, downloadable reports.</p></div>""", unsafe_allow_html=True)

# Authentication requires an OIDC provider configured in Streamlit secrets.
if not st.user.is_logged_in:
    st.subheader("Sign in to continue")
    st.write("Use your email identity to access your private analysis workspace.")
    if st.button("Sign in with email provider", type="primary"):
        try:
            st.login()
        except Exception:
            st.error("Sign-in is not configured. Ask the administrator to configure the OIDC provider.")
    st.stop()
with st.sidebar:
    st.write("Signed in:", st.user.get("email", "User"))
    if st.button("Sign out"):
        st.logout()

def load_file(upload):
    if upload.size > 20 * 1024 * 1024:
        raise ValueError("Maximum file size is 20 MB.")
    data = upload.getvalue()
    if upload.name.lower().endswith(".csv"):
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

st.subheader("Your analysis workspace")
upload = st.file_uploader("Upload a CSV or Excel file", type=["csv","xlsx","xls"])
question = st.text_area("Specific analysis (optional)", placeholder="Example: count students by branch and grade. Use exact column names.")
fmt = st.radio("Report format", ["PDF","Word"], horizontal=True)
if st.button("Analyze data", type="primary", disabled=upload is None):
    try:
        with st.spinner("Reading data and generating report..."):
            df = load_file(upload)
            if df.empty or len(df)>100000:
                raise ValueError("Provide a nonempty dataset of at most 100,000 rows.")
            results = summarize(df, question)
            data = report(df, upload.name, results, question, fmt)
        st.success("Analysis complete")
        st.write(f"{len(df)} rows · {len(df.columns)} columns")
        for title, table in results:
            st.subheader(title)
            st.dataframe(table)
            img = chart(table)
            if img:
                st.image(img)
        st.download_button("Download report", data, file_name="analysis."+("docx" if fmt=="Word" else "pdf"), mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document" if fmt=="Word" else "application/pdf")
    except Exception as e:
        st.error(f"Unable to analyze file: {e}")
