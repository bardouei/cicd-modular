"""Single-operator control plane. No Docker socket, repo or pipeline config mounts."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import socket
import sqlite3
import time
import urllib.request
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pyotp
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

DATA = Path(os.getenv("PANEL_DATA", ".state"))
ORIGIN = os.environ.get("PANEL_ORIGIN", "http://127.0.0.1:18292")
SECURE = ORIGIN.startswith("https://")
COOKIE = "__Host-cicd" if SECURE else "dev-cicd"
SOCKET = os.getenv("PANEL_SOCKET", "/run/cicd-dashboard/runner.sock")
STATIC = Path(__file__).parent / "ui/dist"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def derive(password, salt):
    return hashlib.scrypt(
        password.encode(),
        salt=bytes.fromhex(salt),
        n=2**15,
        r=8,
        p=2,
        maxmem=64 * 1024 * 1024,
    ).hex()


@contextmanager
def db():
    con = sqlite3.connect(DATA / "panel.sqlite", timeout=8)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS admin(id INTEGER PRIMARY KEY CHECK(id=1), salt TEXT, hash TEXT, otp TEXT, counter INTEGER);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, expires INTEGER);
        CREATE TABLE IF NOT EXISTS audit(at INTEGER, action TEXT, project TEXT, target TEXT, result TEXT);
        CREATE TABLE IF NOT EXISTS attempts(at INTEGER);
        CREATE TABLE IF NOT EXISTS notices(id TEXT PRIMARY KEY);
        """)


def rpc(**args):
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(8)
            client.connect(SOCKET)
            client.sendall(json.dumps(args).encode() + b"\n")
            data = json.loads(client.makefile("rb").readline(1500000))
    except (OSError, ValueError):
        raise HTTPException(503, "offline") from None
    if "error" in data:
        raise HTTPException(409, data["error"])
    return data


def notify(token, chat):
    for project in rpc(op="summary")["projects"]:
        for row in project["history"][:6]:
            if row["status"] not in ("passed", "failed"):
                continue
            key = project["project"] + "/" + row["id"]
            with db() as c:
                if c.execute("SELECT 1 FROM notices WHERE id=?", (key,)).fetchone():
                    continue
                if (row.get("finished_at") or "") >= NOTIFY_FROM:
                    text = f"{project['repo']} · {row['mode']} · {row['commit'][:8]} · {row['status']}"
                    req = urllib.request.Request(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        data=json.dumps({"chat_id": chat, "text": text}).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=8) as res:
                        if not json.load(res).get("ok"):
                            return
                c.execute("INSERT OR IGNORE INTO notices VALUES (?)", (key,))


NOTIFY_FROM = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


async def alerts():
    while True:
        try:
            await asyncio.to_thread(
                notify, os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
            )
        except Exception:  # noqa: BLE001 - keep the optional notifier running without logging tokens
            print("Notification delivery failed")
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app):
    init()
    task = (
        asyncio.create_task(alerts())
        if all(os.getenv(k) for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
        else None
    )
    yield
    if task:
        task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def guard(req: Request, call_next):
    if req.method != "GET" and (
        req.headers.get("origin") != ORIGIN or req.headers.get("x-panel") != "1"
    ):
        return Response(status_code=403)
    if req.headers.get("sec-fetch-site") == "cross-site" and req.url.path.startswith(
        "/api/"
    ):
        return Response(status_code=403)
    res = await call_next(req)
    res.headers["Cache-Control"] = "no-store"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'"
    )
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["X-Content-Type-Options"] = "nosniff"
    return res


def session(req):
    key = digest(req.cookies.get(COOKIE, ""))
    with db() as c:
        if not c.execute(
            "SELECT 1 FROM sessions WHERE id=? AND expires>?", (key, time.time())
        ).fetchone():
            raise HTTPException(401, "login")
    return key


class Invitation(BaseModel):
    invite: str = Field(default="", max_length=120)


class Login(Invitation):
    password: str = Field(min_length=12, max_length=128)
    code: str = Field(pattern=r"^[0-9]{6}$")


def invited(invite):
    path = DATA / "activation.json"
    if invite and path.is_file():
        data = json.loads(path.read_text())
        if hmac.compare_digest(data["hash"], digest(invite)):
            return data["otp"]
    raise HTTPException(403, "denied")


@app.post("/api/enroll")
def enroll(body: Invitation):
    with db() as c:
        if c.execute("SELECT 1 FROM admin").fetchone():
            raise HTTPException(409, "used")
        return {
            "uri": pyotp.TOTP(invited(body.invite)).provisioning_uri(
                "admin", issuer_name=f"CI/CD Modular ({urlsplit(ORIGIN).netloc})"
            )
        }


@app.post("/api/login")
def login(body: Login, res: Response):
    now = int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM attempts WHERE at<?", (now - 300,))
        if c.execute("SELECT count(*) FROM attempts").fetchone()[0] >= 8:
            raise HTTPException(429, "rate")
        c.execute("INSERT INTO attempts VALUES (?)", (now,))
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        admin = c.execute("SELECT * FROM admin").fetchone()
        secret = admin["otp"] if admin else invited(body.invite)
        salt = admin["salt"] if admin else secrets.token_hex(16)
        password = derive(body.password, salt)
        otp = pyotp.TOTP(secret)
        step = next(
            (
                t
                for t in (now // 30, now // 30 - 1, now // 30 + 1)
                if hmac.compare_digest(otp.at(t * 30), body.code)
            ),
            None,
        )
        if step is None or (
            admin
            and (
                step <= admin["counter"]
                or not hmac.compare_digest(password, admin["hash"])
            )
        ):
            raise HTTPException(401, "denied")
        c.execute(
            "INSERT OR REPLACE INTO admin VALUES (1,?,?,?,?)",
            (salt, password, secret, step),
        )
        token = secrets.token_urlsafe(32)
        c.execute("DELETE FROM attempts")
        c.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        c.execute("INSERT INTO sessions VALUES (?,?)", (digest(token), now + 8 * 3600))
        c.execute("INSERT INTO audit VALUES (?,?,?,?,?)", (now, "login", "", "", "ok"))
    (DATA / "activation.json").unlink(missing_ok=True)
    res.set_cookie(
        COOKIE,
        token,
        max_age=8 * 3600,
        secure=SECURE,
        httponly=True,
        samesite="strict",
        path="/",
    )
    return {"ok": True}


@app.post("/api/logout")
def logout(req: Request, res: Response):
    with db() as c:
        c.execute(
            "DELETE FROM sessions WHERE id=?", (digest(req.cookies.get(COOKIE, "")),)
        )
    res.delete_cookie(COOKIE, secure=SECURE, samesite="strict")
    return {"ok": True}


@app.get("/api/summary")
def summary(req: Request):
    session(req)
    info = rpc(op="summary")
    with db() as c:
        info["audit"] = [
            dict(row)
            for row in c.execute("SELECT * FROM audit ORDER BY rowid DESC LIMIT 70")
        ]
    return info


class Action(BaseModel):
    project: str = Field(pattern="^[a-z][a-z0-9-]{0,49}$")
    op: str = Field(pattern="^(run|rollback)$")
    active: str | None = Field(pattern="^[a-f0-9]{40,64}$")
    target: str = Field(pattern="^[a-f0-9]{40,64}$")


@app.post("/api/action")
def action(req: Request, body: Action):
    session(req)
    result = "rejected"
    try:
        data = rpc(**body.model_dump())
        result = "accepted"
        return data
    finally:
        with db() as c:
            c.execute(
                "INSERT INTO audit VALUES (?,?,?,?,?)",
                (int(time.time()), body.op, body.project, body.target, result),
            )


@app.get("/api/log/{project}/{run}")
def logs(req: Request, project: str, run: str):
    session(req)

    async def stream():
        last = None
        while not await req.is_disconnected():
            try:
                await asyncio.to_thread(session, req)
                row = await asyncio.to_thread(rpc, op="log", project=project, id=run)
            except HTTPException:
                yield "event: unavailable\ndata: {}\n\n"
                return
            if row != last:
                yield "data: " + json.dumps(row) + "\n\n"
                last = row
            else:
                yield ": ping\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/health")
def health():
    return rpc(op="health")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="site")
