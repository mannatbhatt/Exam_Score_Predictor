import urllib.error, urllib.request
import hashlib, hmac, io, json, os, secrets, sqlite3, threading, time
from psycopg_pool import ConnectionPool
import pandas as pd
import pdfplumber
from fastapi import FastAPI, Header, HTTPException, UploadFile, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import model as m
import insights

app = FastAPI()
# DATABASE_URL set: Supabase (Postgres). Not set: local SQLite file.
URL = os.environ.get("DATABASE_URL")
local = None if URL else sqlite3.connect("data.db", check_same_thread=False)
lock = threading.Lock()
# Reuse open connections: making a new one for every query is slow.
pool = ConnectionPool(URL, min_size=1, max_size=4, check=ConnectionPool.check_connection,
                      kwargs={"sslmode": "require", "prepare_threshold": None, "autocommit": True}) if URL else None

def query(sql, args=(), many=False):
    """Run one statement and return its first row, or None."""
    if URL:
        with pool.connection() as con:
            cur = con.execute(sql.replace("?", "%s"), args)
            return (cur.fetchall() if many else cur.fetchone()) if cur.description else None
    with lock:
        cur = local.execute(sql, args)
        row = (cur.fetchall() if many else cur.fetchone()) if cur.description else None
        local.commit()
        return row

blob = "BYTEA" if URL else "BLOB"
for table, columns in {"users": f"email TEXT PRIMARY KEY, name TEXT, salt {blob}, password {blob}",
                       "tokens": "token TEXT PRIMARY KEY, email TEXT, expires DOUBLE PRECISION",
                       "uploads": "email TEXT PRIMARY KEY, filename TEXT, rows TEXT",
                       "roles": "email TEXT PRIMARY KEY, role TEXT", "classes": "teacher TEXT PRIMARY KEY, code TEXT UNIQUE",
  "members": "email TEXT PRIMARY KEY, teacher TEXT, student TEXT, status TEXT", "notes": "id TEXT PRIMARY KEY, teacher TEXT, message TEXT, at DOUBLE PRECISION, seen INTEGER",
  "tasks": "id TEXT PRIMARY KEY, teacher TEXT, student TEXT, note TEXT", "resets": "email TEXT PRIMARY KEY, code TEXT, expires DOUBLE PRECISION, tries INTEGER", "datasets": "email TEXT PRIMARY KEY, data TEXT"}.items():
    query(f"CREATE TABLE IF NOT EXISTS {table}({columns})")
    if URL:  # blocks Supabase's public API; this server still has access
        query(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")

# Once only: accounts made before roles existed become teachers
if not query("SELECT 1 FROM roles WHERE email=?", ("_migrated",)):
    query("INSERT INTO roles SELECT email, 'teacher' FROM users WHERE true ON CONFLICT(email) DO NOTHING")
    query("INSERT INTO roles VALUES(?,?) ON CONFLICT(email) DO NOTHING", ("_migrated", "system"))

class Login(BaseModel):
    email: str = Field(pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")
    password: str = Field(min_length=8, max_length=128)

class Signup(Login):
    name: str = Field(min_length=1, max_length=80)
    role: str = Field("teacher", pattern="^(teacher|student)$")

class Features(BaseModel):
    hours_studied: float = Field(ge=0, le=10)
    attendance: float = Field(ge=40, le=100)
    sleep_hours: float = Field(ge=3, le=10)
    previous_score: float = Field(ge=20, le=100)
    assignments_done: float = Field(ge=0, le=100)

def hashed(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def start_session(email, name):
    token = secrets.token_urlsafe(32)
    query("INSERT INTO tokens VALUES(?,?,?)", (digest(token), email, time.time() + 30 * 86400))
    return {"token": token, "name": name}

def current(authorization: str = Header("")):
    row = query("SELECT u.email, u.name, r.role FROM tokens t JOIN users u USING(email) LEFT JOIN roles r ON r.email=u.email WHERE token=? AND expires>?",
                     (digest(authorization), time.time()))
    if not row:
        raise HTTPException(401, "Please log in again")
    return row

def teacher(u=Depends(current)):
    if u[2] != "teacher":
        raise HTTPException(403, "Your account is waiting for teacher approval.")
    return u

@app.get("/")
def home():
    return FileResponse("static/index.html")

@app.post("/signup")
def signup(b: Signup):
    email, salt = b.email.strip().lower(), secrets.token_bytes(16)
    if query("SELECT 1 FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "That email already has an account. Log in instead.")
    query("INSERT INTO roles VALUES(?,?) ON CONFLICT(email) DO UPDATE SET role=excluded.role", (email, "student" if b.role == "student" else "pending"))
    added = query("INSERT INTO users VALUES(?,?,?,?) ON CONFLICT(email) DO NOTHING RETURNING email",
                  (email, b.name, salt, hashed(b.password, salt)))
    if not added:
        raise HTTPException(409, "That email already has an account. Log in instead.")
    return start_session(email, b.name)

fails = {}  # email: times of recent wrong passwords

@app.post("/login")
def login(b: Login):
    email = b.email.strip().lower()
    row = query("SELECT name, salt, password FROM users WHERE email=?", (email,))
    if not row:
        raise HTTPException(404, "No account uses this email. Create one below.")
    recent = [t for t in fails.get(email, []) if t > time.time() - 900]
    if len(recent) >= 5:
        raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes.")
    if not hmac.compare_digest(row[2], hashed(b.password, row[1])):
        fails[email] = recent + [time.time()]
        raise HTTPException(401, "Incorrect password. Please try again.")
    return start_session(email, row[0])

@app.post("/logout")
def logout(authorization: str = Header("")):
    query("DELETE FROM tokens WHERE token=?", (digest(authorization),))
    return {"ok": True}

def read_table(name, raw):
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "csv":
        return pd.read_csv(io.BytesIO(raw), dtype=str, encoding="utf-8-sig")
    if ext in ("xlsx", "xls"):
        return pd.read_excel(io.BytesIO(raw), dtype=str)
    if ext != "pdf":
        raise ValueError("Use a CSV, Excel or PDF file.")
    rows = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for page in pdf.pages:
            found = [r for t in page.extract_tables() for r in t]
            # PDFs without table borders: split each text line on spaces
            rows += found or [l.replace(",", " ").split() for l in (page.extract_text() or "").splitlines()]
    start = next((i for i, r in enumerate(rows) if str(r[0] if r else "").strip().lower() == "id"), None)
    if start is None:
        raise ValueError("No table starting with an 'id' column was found. Scanned PDFs are not supported.")
    head = rows[start]
    return pd.DataFrame([r for r in rows[start + 1:] if len(r) == len(head) and r != head], columns=head)

def parse(name, raw):
    try:
        d = read_table(name, raw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "That file could not be read.")
    d.columns = [str(c).strip().lower().replace(" ", "_") for c in d.columns]
    missing = [c for c in ["id", *m.FEATURES] if c not in d.columns]
    if missing:
        raise HTTPException(400, "Missing columns: " + ", ".join(missing))
    d = d.dropna(how="all")
    if not 0 < len(d) <= 2000:
        raise HTTPException(400, "The file needs between 1 and 2000 student rows.")
    rows = {}
    for n, r in enumerate(d.to_dict("records"), 1):
        try:
            if pd.isna(r["id"]) or not str(r["id"]).strip():
                raise ValueError
            rows[str(r["id"]).strip()] = Features(**{k: r[k] for k in m.FEATURES}).model_dump()
        except ValueError:
            raise HTTPException(400, f"Student row {n} has a blank or out-of-range value.")
    table = d.fillna("").astype(str)
    return rows, {"columns": list(table.columns), "rows": table.values.tolist()}

# factor: (realistic step, target ceiling, action text)
STEPS = {"hours_studied": (2, 10, "Study {} more hours"), "attendance": (10, 100, "Raise attendance by {} points"),
         "sleep_hours": (1.5, 8, "Sleep {} more hours"), "assignments_done": (20, 100, "Complete {}% more assignments")}

def plan(f):
    now = m.predict(f)["score"]
    options = []
    for k, (step, top, text) in STEPS.items():
        add = round(min(step, top - f[k]), 1)
        if add > 0:
            gain = round(m.predict({**f, k: f[k] + add})["score"] - now, 1)
            if gain > 0:
                options.append((gain, k, add, text.format(f"{add:g}")))
    best = sorted(options, reverse=True)[:2]
    after = m.predict({**f, **{k: f[k] + add for _, k, add, _ in best}})["score"]
    tips = {}
    for k, (step, top, _) in STEPS.items():
        add = round(max(0, min(step, top - f[k])), 1)
        tips[k] = {"now": f[k], "add": add, "gain": round(m.predict({**f, k: f[k] + add})["score"] - now, 1)}
    return {"actions": [{"text": t, "gain": g} for g, _, _, t in best], "expected": after, "tips": tips}

def report(filename, rows):
    out = [{"id": i, **m.predict(f), **insights.student(f), **plan(f), "last": f["previous_score"]} for i, f in rows.items()]
    return {"filename": filename, "error": round(m.MAE, 1), "students": sorted(out, key=lambda s: s["score"])}

@app.post("/upload")
def upload(file: UploadFile, u=Depends(teacher)):
    raw = file.file.read(5_000_001)
    if len(raw) > 5_000_000:
        raise HTTPException(400, "The file is larger than 5 MB.")
    rows, table = parse(file.filename or "", raw)
    query("INSERT INTO uploads VALUES(?,?,?) ON CONFLICT(email) DO UPDATE SET filename=excluded.filename, rows=excluded.rows",
          (u[0], file.filename, json.dumps(rows)))
    query("INSERT INTO datasets VALUES(?,?) ON CONFLICT(email) DO UPDATE SET data=excluded.data",
          (u[0], json.dumps(table)))
    return report(file.filename, rows)

@app.get("/results")
def results(u=Depends(teacher)):
    row = query("SELECT filename, rows FROM uploads WHERE email=?", (u[0],))
    return report(row[0], json.loads(row[1])) if row else None

@app.get("/dataset")
def dataset(u=Depends(teacher)):
    row = query("SELECT data FROM datasets WHERE email=?", (u[0],))
    if not row:
        raise HTTPException(404, "Upload your file again to explore it.")
    table = json.loads(row[0])
    d = pd.DataFrame(table["rows"], columns=table["columns"])
    stats = []
    for i, name in enumerate(d.columns):
        values = pd.to_numeric(d.iloc[:, i].replace("", None), errors="coerce").dropna()
        if name != "id" and len(values):
            stats.append([name, len(values), *[round(float(v), 2) for v in
                          (values.min(), values.mean(), values.median(), values.max())]])
    return {**table, "stats": stats}

write_lock = threading.Lock()

class Join(BaseModel):
    code: str = Field(max_length=20)
    student: str = Field(min_length=1, max_length=40)

class Member(BaseModel):
    email: str
    approve: bool

class Habits(BaseModel):
    hours_studied: float = Field(ge=0, le=10)
    sleep_hours: float = Field(ge=3, le=10)
    assignments_done: float = Field(ge=0, le=100)
    save: bool = False

def student(u=Depends(current)):
    if u[2] != "student":
        raise HTTPException(403, "Students only.")
    return u

def class_rows(owner):
    row = query("SELECT rows FROM uploads WHERE email=?", (owner,))
    return json.loads(row[0]) if row else {}

@app.get("/whoami")
def whoami(u=Depends(current)):
    return {"role": "student" if u[2] == "student" else "teacher"}

@app.get("/class")
def my_class(u=Depends(teacher)):
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    query("INSERT INTO classes VALUES(?,?) ON CONFLICT(teacher) DO NOTHING", (u[0], code))
    rows = class_rows(u[0])
    members = query("SELECT m.email, u.name, m.student, m.status FROM members m JOIN users u USING(email) WHERE m.teacher=?", (u[0],), many=True)
    return {"code": query("SELECT code FROM classes WHERE teacher=?", (u[0],))[0],
            "members": [{"email": e, "name": n, "student": s, "status": t, "known": s in rows} for e, n, s, t in members]}

@app.post("/class")
def decide(m_: Member, u=Depends(teacher)):
    found = query("SELECT student FROM members WHERE email=? AND teacher=?", (m_.email, u[0]))
    if not found:
        raise HTTPException(404, "Request not found.")
    if not m_.approve:
        query("DELETE FROM members WHERE email=? AND teacher=?", (m_.email, u[0]))
    elif query("SELECT 1 FROM members WHERE teacher=? AND student=? AND status='approved' AND email<>?", (u[0], found[0], m_.email)):
        raise HTTPException(409, "Another account already uses this student ID. Remove it first.")
    else:
        query("UPDATE members SET status='approved' WHERE email=? AND teacher=?", (m_.email, u[0]))
    return {"ok": True}

@app.post("/join")
def join(j: Join, u=Depends(student)):
    owner = query("SELECT teacher FROM classes WHERE code=?", (j.code.strip().upper(),))
    if not owner:
        raise HTTPException(404, "That class code was not found.")
    sid = j.student.strip()
    if query("SELECT 1 FROM members WHERE email=? AND status='approved'", (u[0],)):
        raise HTTPException(409, "You are already in a class.")
    if sid not in class_rows(owner[0]):
        raise HTTPException(404, "That student ID is not in this class.")
    with write_lock:
        if query("SELECT 1 FROM members WHERE teacher=? AND student=? AND status='approved'", (owner[0], sid)):
            raise HTTPException(409, "That student ID is already taken. Ask your teacher.")
        query("INSERT INTO members VALUES(?,?,?,'approved') ON CONFLICT(email) DO UPDATE SET teacher=excluded.teacher, student=excluded.student, status='approved'",
              (u[0], owner[0], sid))
    notify(owner[0], f"{u[1]} ({u[0]}) joined as {sid}.")
    return {"ok": True}

def mine(email):
    m_row = query("SELECT teacher, student, status FROM members WHERE email=?", (email,))
    if not m_row:
        return {"status": "none"}, None, None
    owner, sid, status = m_row
    if status != "approved":
        return {"status": "pending"}, None, None
    rows = class_rows(owner)
    if sid not in rows:
        return {"status": "missing", "id": sid}, None, None
    return None, owner, sid

def notify(owner, message):
    query("INSERT INTO notes VALUES(?,?,?,?,0)", (secrets.token_hex(8), owner, message, time.time()))

def card(owner, sid, habits):
    tasks = query("SELECT note FROM tasks WHERE teacher=? AND student=?", (owner, sid), many=True)
    return {"status": "ok", "tasks": [t[0] for t in tasks], "habits": habits, **report("", {sid: habits})["students"][0]}

@app.get("/me")
def me(u=Depends(student)):
    problem, owner, sid = mine(u[0])
    return problem or card(owner, sid, class_rows(owner)[sid])

@app.post("/me")
def update_me(h: Habits, u=Depends(student)):
    with write_lock:
        problem, owner, sid = mine(u[0])
        if problem:
            raise HTTPException(403, "You do not have a class record yet.")
        rows = class_rows(owner)
        changes = h.model_dump(exclude={"save"})
        old = dict(rows[sid])
        rows[sid].update(changes)
        if h.save:
            query("UPDATE uploads SET rows=? WHERE email=?", (json.dumps(rows), owner))
            found = query("SELECT data FROM datasets WHERE email=?", (owner,))
            if found:
                t = json.loads(found[0])
                for r in t["rows"]:
                    if r[t["columns"].index("id")].strip() == sid:
                        for k, v in changes.items():
                            r[t["columns"].index(k)] = f"{v:g}"
                query("UPDATE datasets SET data=? WHERE email=?", (json.dumps(t), owner))
            diff = [f"{k.replace('_', ' ')} {old[k]:g} to {v:g}" for k, v in changes.items() if old[k] != v]
            if diff:
                notify(owner, f"{sid} updated {', '.join(diff)}. Predicted score {m.predict(old)['score']} to {m.predict(rows[sid])['score']}.")
    return card(owner, sid, rows[sid])

class Task(BaseModel):
    student: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1, max_length=300)

@app.get("/notes")
def notes(u=Depends(teacher)):
    found = query("SELECT message, at, seen FROM notes WHERE teacher=? ORDER BY at DESC LIMIT 50", (u[0],), many=True)
    return [{"message": x, "at": at, "seen": seen} for x, at, seen in found]

@app.post("/notes/seen")
def seen(u=Depends(teacher)):
    query("UPDATE notes SET seen=1 WHERE teacher=?", (u[0],))
    return {"ok": True}

@app.get("/tasks")
def tasks(u=Depends(teacher)):
    found = query("SELECT id, student, note FROM tasks WHERE teacher=?", (u[0],), many=True)
    return [{"id": i, "student": s, "note": n} for i, s, n in found]

@app.post("/tasks")
def add_task(t: Task, u=Depends(teacher)):
    query("INSERT INTO tasks VALUES(?,?,?,?)", (secrets.token_hex(8), u[0], t.student, t.note.strip()))
    return {"ok": True}

@app.delete("/tasks/{tid}")
def delete_task(tid: str, u=Depends(teacher)):
    query("DELETE FROM tasks WHERE id=? AND teacher=?", (tid, u[0]))
    return {"ok": True}

sent = {}  # email: times codes were sent

class Forgot(BaseModel):
    email: str

class Reset(Forgot):
    code: str
    password: str = Field(min_length=8, max_length=128)

def send_code(email, code):
    key, sender = os.environ.get("BREVO_API_KEY"), os.environ.get("SENDER_EMAIL")
    if not key or not sender:
        raise HTTPException(503, "Password reset email is not set up yet.")
    body = {"sender": {"name": "Student Support", "email": sender}, "to": [{"email": email}],
            "subject": "Your password reset code",
            "textContent": f"Your code is {code}. It expires in 10 minutes. Ignore this email if you did not ask for it."}
    try:
        urllib.request.urlopen(urllib.request.Request("https://api.brevo.com/v3/smtp/email", json.dumps(body).encode(),
                               {"api-key": key, "Content-Type": "application/json"}), timeout=15)
    except urllib.error.URLError as e:
        print("Email failed:", e)
        raise HTTPException(502, "The email could not be sent. Try again later.")

@app.post("/forgot")
def forgot_password(b: Forgot):
    email, now = b.email.strip().lower(), time.time()
    if not query("SELECT 1 FROM users WHERE email=?", (email,)):
        raise HTTPException(404, "No account uses this email.")
    recent = [t for t in sent.get(email, []) if t > now - 3600]
    if len(recent) >= 5 or (recent and recent[-1] > now - 60):
        raise HTTPException(429, "Please wait before asking for another code.")
    code = f"{secrets.randbelow(10**6):06d}"
    send_code(email, code)
    sent[email] = recent + [now]
    query("INSERT INTO resets VALUES(?,?,?,0) ON CONFLICT(email) DO UPDATE SET code=excluded.code, expires=excluded.expires, tries=0",
          (email, digest(code), now + 600))
    return {"ok": True}

@app.post("/reset")
def reset(b: Reset):
    email = b.email.strip().lower()
    row = query("UPDATE resets SET tries=tries+1 WHERE email=? AND expires>? AND tries<5 RETURNING code", (email, time.time()))
    if not row or not hmac.compare_digest(row[0], digest(b.code.strip())):
        raise HTTPException(400, "That code is wrong or expired.")
    current_salt, current_hash = query("SELECT salt, password FROM users WHERE email=?", (email,))
    if hmac.compare_digest(current_hash, hashed(b.password, current_salt)):
        raise HTTPException(400, "This is your current password. Choose a different one.")
    salt = secrets.token_bytes(16)
    query("UPDATE users SET salt=?, password=? WHERE email=?", (salt, hashed(b.password, salt), email))
    query("DELETE FROM resets WHERE email=?", (email,))
    query("DELETE FROM tokens WHERE email=?", (email,))
    if "fails" in globals():
        fails.pop(email, None)
    return {"ok": True}
