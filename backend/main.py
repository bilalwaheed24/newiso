"""VICIdial Client Panel - FastAPI backend (v0.1).

A minimal panel so non-technical clients can run their dialer.
This version: login + campaigns list + on/off switch + audit log.
Runs next to VICIdial; never modifies any VICIdial files.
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
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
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


app = FastAPI(title="VICIdial Client Panel", version="0.1.0")
security = HTTPBearer(auto_error=False)


def current_user(cred: HTTPAuthorizationCredentials = Depends(security)) -> str:
    if cred is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = verify_token(cred.credentials)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


class LoginIn(BaseModel):
    username: str
    password: str


class ToggleIn(BaseModel):
    active: str  # "Y" or "N"


@app.post("/api/login")
def login(body: LoginIn):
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
    return {"token": make_token(row["user"]), "user": row["user"],
            "full_name": row.get("full_name") or row["user"]}


@app.get("/api/me")
def me(user: str = Depends(current_user)):
    return {"user": user}


@app.get("/api/campaigns")
def list_campaigns(user: str = Depends(current_user)):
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
    for c in camps:
        c["hopper_count"] = int(hopper.get(c["campaign_id"], 0))
    return camps


@app.post("/api/campaigns/{campaign_id}/toggle")
def toggle_campaign(campaign_id: str, body: ToggleIn, request: Request,
                    user: str = Depends(current_user)):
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
