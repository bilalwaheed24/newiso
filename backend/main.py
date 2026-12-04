"""VICIdial Client Panel - FastAPI backend.

A panel so non-technical clients can run their dialer.
Runs next to VICIdial; never modifies any VICIdial config files.

Auth: login checks vicidial_users (active only). A signed HMAC token is
stored in an httpOnly, SameSite=Strict cookie (not localStorage).
"""
import os
import time
import json
import hmac
import base64
import hashlib
from datetime import datetime

import pymysql
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

DB_HOST = os.environ["DB_HOST"]
DB_PORT = int(os.environ["DB_PORT"])
DB_NAME = os.environ["DB_NAME"]
DB_USER = os.environ["DB_USER"]
DB_PASS = os.environ["DB_PASS"]
PANEL_DB = os.environ["PANEL_DB"]
JWT_SECRET = os.environ["JWT_SECRET"].encode()
TOKEN_TTL = 8 * 3600  # 8 hours
COOKIE_NAME = "panel_token"

FRONTEND_DIST = os.path.join(BASE_DIR, "frontend", "dist")


def get_conn(database=DB_NAME):
    return pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASS,
        database=database, cursorclass=pymysql.cursors.DictCursor,
        autocommit=True, connect_timeout=5,
    )


# --- minimal signed token (stdlib only, HMAC-SHA256) ---
def make_token(user: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"u": user, "exp": int(time.time()) + TOKEN_TTL}).encode()
    ).decode()
    sig = base64.urlsafe_b64encode(
        hmac.new(JWT_SECRET, payload.encode(), hashlib.sha256).digest()
    ).decode()
    return f"{payload}.{sig}"


def verify_token(token: str):
    try:
        payload, sig = token.split(".")
        expected = base64.urlsafe_b64encode(
            hmac.new(JWT_SECRET, payload.encode(), hashlib.sha256).digest()
        ).decode()
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload))
        if data["exp"] < time.time():
            return None
        return data["u"]
    except Exception:
        return None


def set_auth_cookie(response: Response, token: str):
    # Served over http on the LAN/tunnel, so Secure is off; SameSite=Strict
    # blocks cross-site use of the cookie (basic CSRF mitigation).
    response.set_cookie(
        COOKIE_NAME, token, max_age=TOKEN_TTL, httponly=True,
        samesite="strict", path="/",
    )


app = FastAPI(title="VICIdial Client Panel", version="0.2.0")


def current_user(request: Request) -> str:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = verify_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return user


class LoginIn(BaseModel):
    username: str
    password: str


class ToggleIn(BaseModel):
    active: str  # "Y" or "N"


OWNER_LEVEL = 9
ALL_CAMPAIGNS_TOKEN = "-ALL-CAMPAIGNS-"


def fetch_user(username: str):
    """Return the vicidial_users row for an active user, or None."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user, full_name, user_level, user_group "
                "FROM vicidial_users WHERE user=%s AND active='Y'",
                (username,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def get_user_ctx(username: str):
    """Build the auth context: role + which campaigns this user may see.

    Owner = user_level >= 9 (sees everything). Everyone else is a client and
    sees only the campaigns allowed in their user group
    (vicidial_user_groups.allowed_campaigns). allowed=None means "all".
    """
    row = fetch_user(username)
    if not row:
        return None
    lvl = int(row.get("user_level") or 0)
    role = "owner" if lvl >= OWNER_LEVEL else "client"
    allowed = None  # None == all campaigns
    if role != "owner":
        allowed = set()  # default deny
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT allowed_campaigns FROM vicidial_user_groups "
                    "WHERE user_group=%s",
                    (row.get("user_group"),),
                )
                g = cur.fetchone()
        finally:
            conn.close()
        if g and g.get("allowed_campaigns"):
            tokens = g["allowed_campaigns"].split()
            if ALL_CAMPAIGNS_TOKEN in tokens:
                allowed = None
            else:
                allowed = {t for t in tokens if t and t != "-"}
    return {
        "user": row["user"],
        "full_name": row.get("full_name") or row["user"],
        "user_level": lvl,
        "user_group": row.get("user_group"),
        "role": role,
        "allowed": allowed,
    }


def require_ctx(request: Request) -> dict:
    """Dependency: validate the session cookie and load the user context."""
    user = current_user(request)
    ctx = get_user_ctx(user)
    if not ctx:
        raise HTTPException(status_code=401, detail="User no longer active")
    return ctx


def can_see_campaign(ctx: dict, campaign_id: str) -> bool:
    return ctx["allowed"] is None or campaign_id in ctx["allowed"]


@app.post("/api/login")
def login(body: LoginIn, response: Response):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user, full_name FROM vicidial_users "
                "WHERE user=%s AND pass=%s AND active='Y'",
                (body.username, body.password),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials or inactive user")
    set_auth_cookie(response, make_token(row["user"]))
    return {"user": row["user"], "full_name": row.get("full_name") or row["user"]}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(ctx: dict = Depends(require_ctx)):
    return {"user": ctx["user"], "full_name": ctx["full_name"],
            "user_level": ctx["user_level"], "role": ctx["role"]}


@app.get("/api/campaigns")
def list_campaigns(ctx: dict = Depends(require_ctx)):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT campaign_id, campaign_name, active "
                "FROM vicidial_campaigns ORDER BY campaign_id"
            )
            camps = cur.fetchall()
            cur.execute(
                "SELECT campaign_id, COUNT(*) AS cnt "
                "FROM vicidial_hopper GROUP BY campaign_id"
            )
            hopper = {r["campaign_id"]: r["cnt"] for r in cur.fetchall()}
    finally:
        conn.close()
    # server-side role filter: clients only see their allowed campaigns
    camps = [c for c in camps if can_see_campaign(ctx, c["campaign_id"])]
    for c in camps:
        c["hopper_count"] = int(hopper.get(c["campaign_id"], 0))
    return camps


@app.post("/api/campaigns/{campaign_id}/toggle")
def toggle_campaign(campaign_id: str, body: ToggleIn, request: Request,
                    ctx: dict = Depends(require_ctx)):
    user = ctx["user"]
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="Not allowed for your account")
    new = body.active.upper()
    if new not in ("Y", "N"):
        raise HTTPException(status_code=400, detail="active must be 'Y' or 'N'")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT campaign_id, campaign_name, active "
                "FROM vicidial_campaigns WHERE campaign_id=%s",
                (campaign_id,),
            )
            c = cur.fetchone()
            if not c:
                raise HTTPException(status_code=404, detail="Campaign not found")
            old = c["active"]
            cur.execute(
                "UPDATE vicidial_campaigns SET active=%s WHERE campaign_id=%s",
                (new, campaign_id),
            )
    finally:
        conn.close()

    # audit log in the panel's own DB/table
    try:
        logconn = get_conn(database=PANEL_DB)
        with logconn.cursor() as lc:
            lc.execute(
                "INSERT INTO campaign_toggle_log "
                "(changed_at, panel_user, campaign_id, campaign_name, "
                " old_value, new_value, client_ip) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (datetime.now(), user, campaign_id, c["campaign_name"],
                 old, new, request.client.host if request.client else None),
            )
        logconn.close()
    except Exception as e:
        # never fail the toggle because of logging; surface in response
        return {"campaign_id": campaign_id, "active": new, "old": old,
                "log_warning": str(e)}

    return {"campaign_id": campaign_id, "active": new, "old": old}


# serve the built React frontend (mounted last so /api/* wins)
if os.path.isdir(FRONTEND_DIST):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="static")
