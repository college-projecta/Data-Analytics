import os
from io import BytesIO
from flask import Flask, render_template_string, request, redirect, url_for, session, send_file, abort
from authlib.integrations.flask_client import OAuth
from werkzeug.middleware.proxy_fix import ProxyFix
import pandas as pd
from analysis_engine import load_file, summarize, report, chart
import base64
import psycopg
from werkzeug.security import generate_password_hash, check_password_hash
import re

def db():
    return psycopg.connect(os.environ["DATABASE_URL"])

def init_db():
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS accounts (email TEXT PRIMARY KEY, password_hash TEXT NOT NULL)")


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SESSION_SECRET") or os.urandom(32)
app.config.update(MAX_CONTENT_LENGTH=21*1024*1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SECURE=os.environ.get("LOCAL_DEV") != "1",
                  SESSION_COOKIE_SAMESITE="Lax")
oauth = OAuth(app)
if os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"):
    oauth.register("google", client_id=os.environ["GOOGLE_CLIENT_ID"], client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
                   server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
                   client_kwargs={"scope":"openid email profile"})
if os.getenv("GITHUB_CLIENT_ID") and os.getenv("GITHUB_CLIENT_SECRET"):
    oauth.register("github", client_id=os.environ["GITHUB_CLIENT_ID"], client_secret=os.environ["GITHUB_CLIENT_SECRET"],
                   authorize_url="https://github.com/login/oauth/authorize",
                   access_token_url="https://github.com/login/oauth/access_token",
                   api_base_url="https://api.github.com/", client_kwargs={"scope":"read:user user:email"})

PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Prism Data Studio</title>
<style>body{font-family:system-ui;background:radial-gradient(ellipse at top right,#423178,#11172f 50%,#090e20);color:#f3f4ff;min-height:100vh;margin:0}main{max-width:950px;margin:auto;padding:24px}.hero,.panel{background:linear-gradient(135deg,#252d50,#222047);border:1px solid #655c99;border-radius:22px;padding:24px;margin:18px 0;box-shadow:0 15px 40px #070a1c88}.hero h1{font-size:clamp(2rem,6vw,4rem);margin:0;color:#d9d1ff}.cube{float:right;font-size:4rem;color:#a995ff;text-shadow:6px 7px #54449a;transform:rotate(-12deg)}a,button{display:inline-block;background:#7864dc;color:white;border:0;border-radius:12px;padding:12px 18px;margin:6px 4px 6px 0;text-decoration:none;font-size:1rem;cursor:pointer}a.github{background:#30364a}input,textarea,select{box-sizing:border-box;max-width:100%;padding:12px;margin:8px 0;border-radius:10px;background:#141b34;color:white;border:1px solid #8177af}textarea{width:100%}table{border-collapse:collapse;display:block;overflow:auto}td,th{padding:8px;border:1px solid #655c99}img{max-width:100%}.muted{color:#c6c4de}form{margin:0}</style></head><body><main><div class="hero"><span class="cube">◈</span><h1>Prism Data Studio</h1><p>Analyze your spreadsheets. Visualize results. Export reports.</p></div>
{% if error %}<p role="alert">{{error}}</p>{% endif %}
{% if not user %}<div class="panel"><h2>Sign in to continue</h2><form method="post" action="/account/login"><input type="hidden" name="csrf" value="{{csrf}}"><label>Email<br><input type="email" name="email" required autocomplete="email"></label><br><label>Password<br><input type="password" name="password" required autocomplete="current-password"></label><br><button>Continue</button><button formaction="/account/register">Register</button></form><p>OR</p><a href="/login/google">Continue with Google</a><a class="github" href="/login/github">Continue with GitHub</a></div>
{% else %}<div class="panel"><p>Signed in: {{user}}</p><form action="/logout" method="post"><input type="hidden" name="csrf" value="{{csrf}}"><button>Sign out</button></form></div>
<div class="panel"><h2>Analysis workspace</h2><form action="/analyze" method="post" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{csrf}}"><label>Upload CSV or Excel (max 20 MB)<br><input type="file" name="file" accept=".csv,.xlsx,.xls" required></label><p><label>Optional analysis question<textarea name="question" placeholder="Total sales by region"></textarea></label></p><label>Report format <select name="format"><option>PDF</option><option>Word</option></select></label><br><button>Analyze data</button></form></div>
{% if results %}<div class="panel"><h2>Results</h2><p>{{overview}}</p>{% for title,table,img in results %}<h3>{{title}}</h3>{{table|safe}}{% if img %}<img src="data:image/png;base64,{{img}}">{% endif %}{% endfor %}<p>To export, submit the analysis using your preferred format.</p></div>{% endif %}
{% endif %}</main></body></html>"""
def page(error=None, **kw):
    import secrets
    if "csrf" not in session: session["csrf"] = secrets.token_urlsafe(32)
    return render_template_string(PAGE, user=session.get("user"), csrf=session["csrf"], error=error, **kw)

def csrf_check():
    import hmac
    if not session.get("csrf") or not hmac.compare_digest(session["csrf"], request.form.get("csrf","")): abort(403)

@app.get("/")
def home(): return page()

@app.get("/login/<provider>")
def login(provider):
    if provider not in ("google","github"): abort(404)
    client = oauth.create_client(provider)
    if not client: return page("This sign-in provider is not configured yet.")
    return client.authorize_redirect(url_for("callback", provider=provider, _external=True))

@app.get("/auth/<provider>/callback")
def callback(provider):
    if provider not in ("google","github"): abort(404)
    client = oauth.create_client(provider)
    if not client: abort(400)
    try:
        token = client.authorize_access_token()
        if provider == "google":
            info = token.get("userinfo")
            if not info or not info.get("sub"): raise ValueError("Missing identity")
            ident = "google:" + str(info["sub"])
            display = info.get("email") or info.get("name") or ident
        else:
            response = client.get("user", token=token)
            response.raise_for_status()
            info = response.json()
            ident = "github:" + str(info["id"])
            display = info.get("login") or ident
        session.clear()
        session["identity"] = ident
        session["user"] = display
        return redirect(url_for("home"))
    except Exception:
        return page("Sign-in failed. Please try again or contact the administrator."), 400

@app.post("/logout")
def logout():
    csrf_check()
    session.clear()
    return redirect(url_for("home"))

@app.post("/analyze")
def analyze():
    if not session.get("identity"): abort(401)
    csrf_check()
    f = request.files.get("file")
    if not f or not f.filename or not f.filename.lower().endswith((".csv",".xlsx",".xls")):
        return page("Please upload a CSV or Excel file."), 400
    try:
        df = load_file(f)
        if df.empty or len(df)>100000: raise ValueError("Provide 1–100,000 rows.")
        question = request.form.get("question","")[:2000]
        results = summarize(df, question)
        fmt = request.form.get("format","PDF")
        data = report(df, f.filename, results, question, fmt)
        return send_file(BytesIO(data), as_attachment=True, download_name="analysis."+("docx" if fmt=="Word" else "pdf"))
    except Exception as e:
        return page("Unable to analyze file: "+str(e)), 400

@app.post("/account/<action>")
def account(action):
    csrf_check()
    if action not in ("login", "register"): abort(404)
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or not 8 <= len(password) <= 128:
        return page("Enter a valid email and a password of 8–128 characters."), 400
    if not os.getenv("DATABASE_URL"):
        return page("Email accounts are not configured yet."), 503
    try:
        init_db()
        with db() as conn:
            if action == "register":
                conn.execute("INSERT INTO accounts (email, password_hash) VALUES (%s,%s)", (email, generate_password_hash(password)))
                return page("Account created. Please sign in.")
            row = conn.execute("SELECT password_hash FROM accounts WHERE email=%s", (email,)).fetchone()
        if not row or not check_password_hash(row[0], password):
            return page("Invalid email or password."), 401
        session.clear()
        session["identity"] = "email:" + email
        session["user"] = email
        return redirect(url_for("home"))
    except psycopg.errors.UniqueViolation:
        return page("Unable to register this email."), 400
    except psycopg.Error:
        return page("Account service unavailable."), 503

@app.get("/healthz")
def health(): return "ok", 200
