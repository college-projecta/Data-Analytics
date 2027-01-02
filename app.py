from flask import Flask, request, render_template_string, send_file
from io import BytesIO
import base64
from analysis_engine import load_file, summarize, report, chart

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 21 * 1024 * 1024
PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Prism Data Studio</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui;color:#f1f0ff;background:radial-gradient(ellipse at 80% 0%,#49377e,#151a36 50%,#080e20);min-height:100vh}main{max-width:1050px;margin:auto;padding:24px}.hero,.panel{background:linear-gradient(145deg,#30375c,#1c2341);border:1px solid #7469a8;border-radius:24px;padding:24px;margin:18px 0;box-shadow:0 16px 40px #05081788}.hero{perspective:700px;overflow:hidden}h1{font-size:clamp(2.2rem,6vw,4.5rem);margin:0;color:#e3dcff}h2{margin-top:0}.cube{float:right;font-size:5rem;color:#bca9ff;text-shadow:7px 8px #55429a;animation:float 4s ease-in-out infinite;transform-style:preserve-3d}@keyframes float{0%,100%{transform:rotateY(-25deg) rotateZ(-12deg) translateY(0)}50%{transform:rotateY(25deg) rotateZ(8deg) translateY(-12px)}}button,select,input,textarea{font:inherit;border-radius:12px;padding:12px;max-width:100%}button{background:#8068e9;color:white;border:0;cursor:pointer;margin:8px 4px 8px 0}input,textarea,select{background:#11182e;color:white;border:1px solid #8177af;margin:8px 0}textarea{width:100%}table{border-collapse:collapse;display:block;overflow:auto;max-width:100%}td,th{padding:8px;border:1px solid #655c99}img{max-width:100%}.muted{color:#c6c4de}@media(prefers-reduced-motion:reduce){.cube{animation:none}}
</style></head><body><main><section class="hero"><span class="cube">◈</span><h1>Prism Data Studio</h1><p>Upload. Analyze. Visualize.</p></section>
<section class="panel"><h2>Analyze your data</h2><p class="muted">CSV or Excel • up to 20 MB • no account required</p>
{% if error %}<p role="alert">{{error}}</p>{% endif %}
<form method="post" enctype="multipart/form-data" action="/analyze"><label>Choose CSV or Excel file<br><input type="file" name="file" accept=".csv,.xlsx,.xls" required></label>
<p><label>Optional question<textarea name="question" placeholder="Total sales by region"></textarea></label></p>
<label>Report format <select name="format"><option>PDF</option><option>Word</option></select></label><br>
<button name="action" value="preview">Analyze data</button><button name="action" value="download">Download report</button></form>
<p class="muted">Files are processed for this request and are not saved by the app. To download, select the file again after viewing results.</p></section>
{% if overview %}<section class="panel"><h2>Results</h2><p>{{overview}}</p>{% for title,table,img in results %}<h3>{{title}}</h3>{{table|safe}}{% if img %}<img src="data:image/png;base64,{{img}}">{% endif %}{% endfor %}</section>{% endif %}
</main></body></html>"""
@app.get("/")
def home():
    return render_template_string(PAGE)
@app.get("/healthz")
def health():
    return "ok", 200
@app.post("/analyze")
def analyze():
    f = request.files.get("file")
    if not f or not f.filename or not f.filename.lower().endswith((".csv",".xlsx",".xls")):
        return render_template_string(PAGE,error="Choose a CSV or Excel file."), 400
    try:
        df = load_file(f)
        if df.empty or len(df)>100000: raise ValueError("Provide 1–100,000 rows.")
        question = request.form.get("question","")[:2000]
        results = summarize(df, question)
        if request.form.get("action") == "download":
            fmt = request.form.get("format","PDF")
            data = report(df, f.filename, results, question, fmt)
            return send_file(BytesIO(data), as_attachment=True, download_name="analysis."+("docx" if fmt=="Word" else "pdf"))
        display = []
        for title, table in results:
            img = chart(table)
            display.append((title, table.head(100).to_html(escape=True), base64.b64encode(img).decode() if img else None))
        return render_template_string(PAGE, overview=f"{len(df)} rows | {len(df.columns)} columns", results=display)
    except Exception:
        return render_template_string(PAGE,error="Unable to analyze this file. Check the file and column names."), 400
