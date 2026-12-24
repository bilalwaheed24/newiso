"""VICIdial Client Panel - FastAPI backend.

A panel so non-technical clients can run their dialer.
Runs next to VICIdial; never modifies any VICIdial config files.

Auth: login checks vicidial_users (active only). A signed HMAC token is
stored in an httpOnly, SameSite=Strict cookie (not localStorage).
"""
import os
import io
import csv
import re
import time
import json
import uuid
import hmac
import base64
import hashlib
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import pymysql
from dotenv import load_dotenv
from fastapi import (FastAPI, HTTPException, Depends, Request, Response,
                     UploadFile, File, Form)
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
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
TOKEN_TTL = 8 * 3600  # 8 hours (session timeout)
COOKIE_NAME = "panel_token"
# Set COOKIE_SECURE=1 in .env for production (HTTPS via the Apache proxy); keep
# 0 for direct-http LAN/tunnel testing or the cookie won't be sent.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
# Login rate limit: after LOGIN_MAX_FAILS failures from one IP, lock it for
# LOGIN_LOCK_SECS.
LOGIN_MAX_FAILS = int(os.environ.get("LOGIN_MAX_FAILS", "5"))
LOGIN_LOCK_SECS = int(os.environ.get("LOGIN_LOCK_SECS", "900"))
# A username lock is shorter than an IP lock: anyone can type 5 wrong passwords for a manager,
# so it must not keep that manager out for long. The owner can also unlock at once.
LOGIN_USER_LOCK_SECS = int(os.environ.get("LOGIN_USER_LOCK_SECS", "300"))
# Apache sets X-Panel-Proxy to this secret and X-Real-IP to the real client address.
# Only a request carrying the secret may tell us its client IP (an SSH tunnel to 127.0.0.1:8080 cannot).
PROXY_SECRET = os.environ.get("PANEL_PROXY_SECRET", "")

# Lead import (Non-Agent API) config
VICI_API_URL = os.environ.get("VICI_API_URL", "http://127.0.0.1/vicidial/non_agent_api.php")
PANEL_API_USER = os.environ.get("PANEL_API_USER", "")
PANEL_API_PASS = os.environ.get("PANEL_API_PASS", "")
BATCH_THRESHOLD = int(os.environ.get("BATCH_THRESHOLD", "5000"))
# Large (batch) imports stay blocked until the DNC pre-filter is tested on the
# VM. Flip to "1" in .env once verified; the code path is already in place.
BATCH_IMPORTS_ENABLED = os.environ.get("BATCH_IMPORTS_ENABLED", "0") == "1"
RECORDINGS_DIR = os.environ.get("RECORDINGS_DIR", "/var/spool/asterisk/monitorDONE")

FRONTEND_DIST = os.path.join(BASE_DIR, "frontend", "dist")
BADROWS_DIR = os.path.join(tempfile.gettempdir(), "panel_badrows")
os.makedirs(BADROWS_DIR, exist_ok=True)

# lead fields the panel can map from a CSV (phone_number is required)
LEAD_FIELDS = [
    "phone_number", "first_name", "last_name", "title", "address1",
    "address2", "city", "state", "postal_code", "email", "alt_phone",
    "vendor_lead_code", "comments",
]
# header aliases for auto-mapping (normalized header -> lead field)
HEADER_ALIASES = {
    "phone": "phone_number", "phonenumber": "phone_number", "phone_number": "phone_number",
    "mobile": "phone_number", "cell": "phone_number", "number": "phone_number",
    "firstname": "first_name", "first_name": "first_name", "fname": "first_name", "first": "first_name",
    "lastname": "last_name", "last_name": "last_name", "lname": "last_name", "last": "last_name",
    "title": "title", "address": "address1", "address1": "address1", "address2": "address2",
    "city": "city", "state": "state", "province": "state",
    "zip": "postal_code", "zipcode": "postal_code", "postal": "postal_code", "postal_code": "postal_code", "postcode": "postal_code",
    "email": "email", "altphone": "alt_phone", "alt_phone": "alt_phone",
    "vendorleadcode": "vendor_lead_code", "vendor_lead_code": "vendor_lead_code",
    "comments": "comments", "notes": "comments",
}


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
    # httpOnly + SameSite=Strict (CSRF mitigation). Secure is on in production
    # (COOKIE_SECURE=1, HTTPS via the Apache proxy) and off for http testing.
    response.set_cookie(
        COOKIE_NAME, token, max_age=TOKEN_TTL, httponly=True,
        samesite="strict", secure=COOKIE_SECURE, path="/",
    )


# --- login rate limit + security log ---
_login_fails = {}  # ip -> (count, first_fail_epoch)


TRUSTED_PROXIES = {"127.0.0.1", "::1"}


def _client_ip(request):
    """The real client IP. Apache (on this host) overwrites X-Real-IP with %{REMOTE_ADDR}s and sends the
    proxy secret; anything else that reaches 127.0.0.1:8080 directly (an SSH tunnel, a local script) is
    taken as the peer address, whatever headers it sends. X-Forwarded-For is never trusted."""
    if not (request and request.client):
        return "unknown"
    peer = request.client.host
    if peer in TRUSTED_PROXIES and PROXY_SECRET:
        given = request.headers.get("x-panel-proxy", "")
        real = request.headers.get("x-real-ip", "").strip()
        if given and hmac.compare_digest(given, PROXY_SECRET) and re.fullmatch(r"[0-9a-fA-F:.]{3,45}", real):
            return real
    return peer


def _lock_secs(key):
    return LOGIN_USER_LOCK_SECS if key.startswith("user:") else LOGIN_LOCK_SECS


def login_locked(key):
    rec = _login_fails.get(key)
    if not rec:
        return False
    count, first = rec
    if time.time() - first > _lock_secs(key):
        _login_fails.pop(key, None)
        return False
    return count >= LOGIN_MAX_FAILS


def current_lockouts():
    out = []
    for key, (count, first) in list(_login_fails.items()):
        if login_locked(key):
            left = int(_lock_secs(key) - (time.time() - first))
            out.append({"kind": "user" if key.startswith("user:") else "ip", "value": key.split(":", 1)[1] if key.startswith("user:") else key,
                        "failures": count, "seconds_left": max(0, left)})
    return out


def login_record_fail(key):
    """Count a failure for an IP or "user:<name>" key; True when this failure starts a lockout."""
    count, first = _login_fails.get(key, (0, time.time()))
    if time.time() - first > _lock_secs(key):
        count, first = 0, time.time()
    _login_fails[key] = (count + 1, first)
    return count + 1 == LOGIN_MAX_FAILS


def login_reset(ip, user=None):
    _login_fails.pop(ip, None)
    if user:
        _login_fails.pop("user:" + user.lower(), None)


def pass_hash_enabled():
    """True when VICIdial keeps passwords hashed (then vicidial_users.pass is empty and a plain compare would always fail)."""
    try:
        conn = get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT pass_hash_enabled AS h FROM system_settings LIMIT 1")
            r = cur.fetchone()
        conn.close()
        return str((r or {}).get("h") or "0") == "1"
    except Exception:
        return False


def security_log(action, target, request, detail=None):
    """Record a security-relevant event (failed login, denied access) to the
    change log under area 'security'. Never logs secrets."""
    log_change("-", "security", action, target, new=detail, request=request)


# API docs are off unless PANEL_API_DOCS=1 (they list every route to anyone, signed in or not).
_DOCS = os.environ.get("PANEL_API_DOCS", "0") == "1"
app = FastAPI(title="VICIdial Client Panel", version="0.9.0",
              docs_url="/docs" if _DOCS else None, redoc_url=None, openapi_url="/openapi.json" if _DOCS else None)


@app.exception_handler(HTTPException)
def _security_exception_handler(request: Request, exc: HTTPException):
    # record authorization denials (403) to the security log, then respond as usual
    if exc.status_code == 403:
        try:
            security_log("access_denied", str(request.url.path)[:120], request)
        except Exception:
            pass
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail},
                        headers=getattr(exc, "headers", None))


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
# Below this level a user is an agent: the panel only lets them set their own password.
CLIENT_MIN_LEVEL = int(os.getenv("CLIENT_MIN_LEVEL", "7"))
# Routes an agent, or anyone who must change their password first, may still call.
_PW_ONLY_PATHS = {"/api/me", "/api/me/password", "/api/logout"}
ALL_CAMPAIGNS_TOKEN = "-ALL-CAMPAIGNS-"
def _server_tz():
    tz = os.environ.get("PANEL_SERVER_TZ", "")
    if not tz:
        try:
            tz = os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
        except Exception:
            tz = "UTC"
    return tz


SERVER_TZ = _server_tz()   # VICIdial stores local server time without a zone; this is that zone


def valid_tz(tz):
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        return bool(re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}", tz))
    except Exception:
        return False


def display_tz(ctx):
    """Time zone the screens show times in: the client's own, else the owner default, else the server's."""
    if ctx.get("role") == "client":
        try:
            conn = get_conn(database=PANEL_DB)
            with conn.cursor() as cur:
                cur.execute("SELECT timezone FROM client_limits WHERE user_group=%s", (ctx["user_group"],))
                r = cur.fetchone()
            conn.close()
            if r and r.get("timezone"):
                return r["timezone"]
        except Exception:
            pass
    return get_setting("display_tz", "") or SERVER_TZ


# Groups that are never a client, whatever their settings.
NON_CLIENT_GROUPS = {"ADMIN", "---ALL---"}
# VICIdial system in-groups: never shown to a client.
SYSTEM_INGROUPS = {"AGENTDIRECT", "AGENTDIRECT_CHAT", "localtransfer"}


def client_registered(user_group):
    """A client group is one the owner set up (it has a client_limits row)."""
    if not user_group or user_group in NON_CLIENT_GROUPS:
        return False
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS x FROM client_limits WHERE user_group=%s", (user_group,))
            r = cur.fetchone()
        conn.close()
        return bool(r)
    except Exception:
        return False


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
    role = "owner" if lvl >= OWNER_LEVEL else ("client" if lvl >= CLIENT_MIN_LEVEL else "agent")
    allowed = None  # None == all campaigns (owner only)
    blocked = None
    if role == "agent":
        allowed = set()  # agents see no campaign data in the panel
    elif role != "owner":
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
        tokens = ((g or {}).get("allowed_campaigns") or "").split()
        grp = row.get("user_group") or ""
        if grp in NON_CLIENT_GROUPS or ALL_CAMPAIGNS_TOKEN in tokens:
            # a client login must never inherit "all campaigns"
            blocked = (f"This login is in group {grp}, which can see all campaigns, so it cannot be used as a "
                       "client login. Ask the owner to move it into a client group.")
        elif not client_registered(grp):
            blocked = (f"Group {grp} is not set up as a client yet. Ask the owner to add it in Owner area -> Clients.")
        else:
            allowed = {t for t in tokens if t and t != "-"}
    return {
        "user": row["user"],
        "full_name": row.get("full_name") or row["user"],
        "user_level": lvl,
        "user_group": row.get("user_group"),
        "role": role,
        "allowed": allowed,
        "blocked": blocked,
    }


def require_ctx(request: Request) -> dict:
    """Dependency: validate the session cookie and load the user context."""
    user = current_user(request)
    ctx = get_user_ctx(user)
    if not ctx:
        raise HTTPException(status_code=401, detail="User no longer active")
    if ctx.get("blocked") and request.url.path != "/api/logout":
        raise HTTPException(status_code=403, detail=ctx["blocked"])
    if request.url.path not in _PW_ONLY_PATHS:
        # enforced on the server, not only in the browser
        if must_change_password(ctx["user"]):
            raise HTTPException(status_code=403, detail="Please set a new password first.")
        if ctx["role"] == "agent":
            raise HTTPException(status_code=403,
                                detail="This panel is for team managers. Agents can only change their password here.")
        if ctx["role"] == "client" and client_is_disabled(ctx["user_group"]):
            raise HTTPException(status_code=403, detail="This account is turned off. Please contact your account manager.")
    return ctx


def can_see_campaign(ctx: dict, campaign_id: str) -> bool:
    return ctx["allowed"] is None or campaign_id in ctx["allowed"]


def _same_value(old, new):
    """True if old and new mean the same thing (so the change is a no-op).

    Compares numerically when both look like numbers (so 3 and 3.0 match),
    otherwise as trimmed strings.
    """
    if old is None or new is None:
        return False
    try:
        return float(old) == float(new)
    except (TypeError, ValueError):
        return str(old).strip() == str(new).strip()


def _is_test_request(request):
    """True only for the test suites on the server itself: header X-Panel-Test must carry the proxy secret,
    so a client can never hide its own changes."""
    try:
        given = request.headers.get("x-panel-test", "") if request is not None else ""
        return bool(PROXY_SECRET and given and hmac.compare_digest(given, PROXY_SECRET))
    except Exception:
        return False


def log_change(user, area, action, target=None, old=None, new=None, request=None):
    """Write a row to the unified panel change log (never raises)."""
    try:
        # skip no-op changes where the value did not actually change (e.g. 3 -> 3.0)
        if _same_value(old, new):
            return
        ip = _client_ip(request) if request else None
        row = (datetime.now(), user, area, action, target,
               None if old is None else str(old)[:255], None if new is None else str(new)[:255], ip)
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            if _is_test_request(request):   # automated test suites: kept in the log, hidden from client History
                cur.execute("INSERT INTO change_log (changed_at, panel_user, area, action, target, old_value, new_value, "
                            "client_ip, source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'test')", row)
            else:
                cur.execute("INSERT INTO change_log (changed_at, panel_user, area, action, "
                            "target, old_value, new_value, client_ip) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)
        conn.close()
    except Exception:
        pass


def get_setting(key, default=None):
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT svalue FROM panel_settings WHERE skey=%s", (key,))
            r = cur.fetchone()
        conn.close()
        return r["svalue"] if r else default
    except Exception:
        return default


def set_setting(key, value, user):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO panel_settings (skey, svalue, updated_at, updated_by) "
                "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "svalue=VALUES(svalue), updated_at=VALUES(updated_at), updated_by=VALUES(updated_by)",
                (key, str(value), datetime.now(), user))
    finally:
        conn.close()


def record_login(user, request):
    """Remember when and from where a user last signed in (panel DB)."""
    try:
        ip = _client_ip(request) if request else None
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO user_login (panel_user, last_login, last_ip) "
                "VALUES (%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "last_login=VALUES(last_login), last_ip=VALUES(last_ip)",
                (user, datetime.now(), ip))
        conn.close()
    except Exception:
        pass


def must_change_password(user):
    """True if this user must change their password before using the panel."""
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM force_pw_change WHERE panel_user=%s", (user,))
            r = cur.fetchone()
        conn.close()
        return bool(r)
    except Exception:
        return False


def set_force_pw_change(user, on=True):
    """Flag (or clear) that a user must change their password on next login."""
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            if on:
                cur.execute("INSERT IGNORE INTO force_pw_change (panel_user, created_at) "
                            "VALUES (%s,%s)", (user, datetime.now()))
            else:
                cur.execute("DELETE FROM force_pw_change WHERE panel_user=%s", (user,))
        conn.close()
    except Exception:
        pass


def get_logins(users):
    """Return {user: {last_login, last_ip}} for the given users (panel DB)."""
    out = {}
    if not users:
        return out
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(users))
            cur.execute(
                "SELECT panel_user, last_login, last_ip FROM user_login "
                "WHERE panel_user IN (" + ph + ")", list(users))
            for r in cur.fetchall():
                out[r["panel_user"]] = {
                    "last_login": r["last_login"].isoformat(sep=" ") if r["last_login"] else None,
                    "last_ip": r["last_ip"]}
        conn.close()
    except Exception:
        pass
    return out


def campaign_sql(ctx: dict, col: str = "campaign_id"):
    """Return (sql_fragment, params) restricting a query to allowed campaigns."""
    allowed = ctx["allowed"]
    if allowed is None:
        return "", []
    if not allowed:
        return " AND 1=0", []
    ph = ",".join(["%s"] * len(allowed))
    return f" AND {col} IN ({ph})", list(allowed)


@app.post("/api/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = _client_ip(request)
    uname = (body.username or "").strip()[:40]
    if login_locked(ip) or login_locked("user:" + uname.lower()):
        security_log("login_locked", uname, request, detail=f"ip={ip}")
        raise HTTPException(status_code=429,
                            detail="Too many failed attempts. Please wait a few minutes and try again.")
    if pass_hash_enabled():
        security_log("login_unsupported", uname, request, detail="VICIdial password hashing is on")
        raise HTTPException(status_code=503, detail="This dialer stores passwords hashed (VICIdial pass_hash_enabled=1). "
                                                    "The panel cannot check hashed passwords yet, so sign-in is off. Tell your account manager.")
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
        for key in (ip, "user:" + uname.lower()):
            if login_record_fail(key):
                security_log("lockout_started", uname, request, detail=f"{'ip ' + ip if key == ip else 'user'} locked for {_lock_secs(key) // 60} min")
        security_log("login_failed", uname, request, detail=f"ip={ip}")
        raise HTTPException(status_code=401, detail="Wrong username or password, or this account is turned off.")
    ctx = get_user_ctx(row["user"])
    if ctx and ctx.get("blocked"):
        security_log("login_refused", row["user"], request, detail=f"group={ctx['user_group']}")
        raise HTTPException(status_code=403, detail=ctx["blocked"])
    login_reset(ip, row["user"])
    set_auth_cookie(response, make_token(row["user"]))
    record_login(row["user"], request)
    return {"user": ctx["user"], "full_name": ctx["full_name"],
            "user_level": ctx["user_level"], "role": ctx["role"],
            "user_group": ctx["user_group"],
            "must_change_password": must_change_password(ctx["user"])}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(ctx: dict = Depends(require_ctx)):
    return {"user": ctx["user"], "full_name": ctx["full_name"],
            "user_level": ctx["user_level"], "role": ctx["role"],
            "user_group": ctx["user_group"], "group_name": _group_name(ctx["user_group"]),
            "server_tz": SERVER_TZ, "display_tz": display_tz(ctx),
            "must_change_password": must_change_password(ctx["user"])}


def _group_name(g):
    try:
        conn = get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT group_name FROM vicidial_user_groups WHERE user_group=%s", (g,))
            r = cur.fetchone()
        conn.close()
        return (r or {}).get("group_name") or g
    except Exception:
        return g


class TzIn(BaseModel):
    display_tz: str


@app.put("/api/owner/timezone")
def owner_set_tz(body: TzIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change this.")
    if not valid_tz(body.display_tz):
        raise HTTPException(status_code=400, detail="Unknown time zone. Use a name like America/New_York or Asia/Karachi.")
    old = get_setting("display_tz", "") or SERVER_TZ
    set_setting("display_tz", body.display_tz, ctx["user"])
    log_change(ctx["user"], "owner", "display_tz", "panel", old=old, new=body.display_tz, request=request)
    return {"ok": True, "display_tz": body.display_tz}


class SelfPassIn(BaseModel):
    new_password: str


@app.post("/api/me/password")
def change_own_password(body: SelfPassIn, request: Request,
                        ctx: dict = Depends(require_ctx)):
    """A user changes their own password (used for the forced first-login change)."""
    validate_password(body.new_password, ctx["user"])
    out = vici_api("update_user", {"agent_user": ctx["user"],
                                   "agent_pass": body.new_password})
    if not out.startswith("SUCCESS"):
        raise HTTPException(status_code=400, detail=out.split(":", 1)[-1].strip()[:160])
    set_force_pw_change(ctx["user"], False)
    log_change(ctx["user"], "users", "change_own_password", ctx["user"],
               new="(changed)", request=request)
    return {"ok": True}


def all_campaign_settings():
    """campaign_id -> {locked, dial_min, dial_max} from the panel DB."""
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, locked, dial_min, dial_max FROM campaign_settings")
            return {r["campaign_id"]: {
                "locked": bool(r["locked"]),
                "dial_min": float(r["dial_min"]) if r["dial_min"] is not None else None,
                "dial_max": float(r["dial_max"]) if r["dial_max"] is not None else None,
            } for r in cur.fetchall()}
    finally:
        conn.close()


def _to_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


@app.get("/api/campaigns")
def list_campaigns(ctx: dict = Depends(require_ctx)):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT campaign_id, campaign_name, active, auto_dial_level "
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
    settings = all_campaign_settings()
    # server-side role filter: clients only see their allowed campaigns
    camps = [c for c in camps if can_see_campaign(ctx, c["campaign_id"])]
    _arch = archived_ids("campaign")
    if ctx["role"] != "owner":
        camps = [c for c in camps if c["campaign_id"] not in _arch]
    for c in camps:
        c["archived"] = c["campaign_id"] in _arch
    for c in camps:
        s = settings.get(c["campaign_id"], {})
        c["hopper_count"] = int(hopper.get(c["campaign_id"], 0))
        c["auto_dial_level"] = _to_float(c.get("auto_dial_level"))
        c["locked"] = s.get("locked", False)
        c["dial_min"] = s.get("dial_min")
        c["dial_max"] = s.get("dial_max")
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
    if ctx["role"] != "owner" and campaign_id in archived_ids("campaign"):
        raise HTTPException(status_code=403, detail="This campaign is archived. Ask your account manager to restore it.")
    # locked campaigns can only be toggled by the owner
    if ctx["role"] != "owner" and all_campaign_settings().get(campaign_id, {}).get("locked"):
        raise HTTPException(status_code=403, detail="This campaign is locked by the owner")
    # Client Panel v1: a client may not start a campaign that would dial nothing (no list on / no leads left)
    if ctx["role"] != "owner" and new == "Y" and _client_api is not None:
        pf = _client_api.campaign_preflight(campaign_id, ctx)
        if not pf["can_start"]:
            raise HTTPException(status_code=409, detail=pf["refused"])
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

    # legacy dedicated log
    try:
        logconn = get_conn(database=PANEL_DB)
        with logconn.cursor() as lc:
            lc.execute(
                "INSERT INTO campaign_toggle_log "
                "(changed_at, panel_user, campaign_id, campaign_name, "
                " old_value, new_value, client_ip) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (datetime.now(), user, campaign_id, c["campaign_name"],
                 old, new, _client_ip(request)),
            )
        logconn.close()
    except Exception:
        pass
    # unified change log
    log_change(user, "campaigns", "toggle", campaign_id, old=old, new=new, request=request)
    return {"campaign_id": campaign_id, "active": new, "old": old}


class DialLevelIn(BaseModel):
    level: float


@app.post("/api/campaigns/{campaign_id}/dial-level")
def set_dial_level(campaign_id: str, body: DialLevelIn, request: Request,
                   ctx: dict = Depends(require_ctx)):
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="Not allowed for your account")
    level = round(float(body.level), 2)
    s = all_campaign_settings().get(campaign_id, {})
    if ctx["role"] == "owner":
        if not (1.0 <= level <= 10.0):
            raise HTTPException(status_code=400, detail="Dial level must be 1.0 - 10.0")
    else:
        if s.get("locked"):
            raise HTTPException(status_code=403, detail="This campaign is locked by the owner")
        dmin, dmax = s.get("dial_min"), s.get("dial_max")
        if dmin is None or dmax is None:
            raise HTTPException(status_code=403,
                                detail="The owner has not enabled dial-level changes for this campaign")
        if not (dmin <= level <= dmax):
            raise HTTPException(status_code=400,
                                detail=f"Dial level must be between {dmin} and {dmax}")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT auto_dial_level FROM vicidial_campaigns WHERE campaign_id=%s",
                        (campaign_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Campaign not found")
            old = row["auto_dial_level"]
            cur.execute("UPDATE vicidial_campaigns SET auto_dial_level=%s WHERE campaign_id=%s",
                        (str(level), campaign_id))
    finally:
        conn.close()
    log_change(ctx["user"], "campaigns", "dial_level", campaign_id,
               old=old, new=level, request=request)
    return {"campaign_id": campaign_id, "auto_dial_level": level}


# ---------------------------------------------------------------------------
# Real-time dashboard (read-only, polled every 5s)
# Agent buckets: READY->ready; PAUSED->paused; INCALL/QUEUE/CLOSER/MQUEUE
# refined via the agent's auto_call: LIVE->on call, DISCONNECT/BUSY->dead call,
# none->wrap-up (dispositioning).
# ---------------------------------------------------------------------------
STATUS_WORD = {"ready": "Ready", "on_call": "On call", "paused": "Paused",
               "wrapup": "Wrap-up", "dead_call": "Dead call"}


@app.get("/api/realtime")
def realtime(ctx: dict = Depends(require_ctx), campaign: str = "", user_group: str = ""):
    # optional narrowing filters (still inside the user's allowed scope)
    base_cf, base_cp = campaign_sql(ctx)
    extra_cf, extra_cp = "", []
    if campaign and can_see_campaign(ctx, campaign):
        extra_cf, extra_cp = " AND campaign_id = %s", [campaign]
    cf = base_cf + extra_cf
    cp = base_cp + extra_cp

    stuck_min = _to_float(get_setting("stuck_minutes", "10"), 10.0)
    stuck_secs = stuck_min * 60
    sl_secs = int(_to_float(get_setting("service_level_seconds", "20"), 20.0))

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # agents (+ full name, + their current auto_call status)
            cur.execute(
                "SELECT la.user, la.campaign_id, la.status, la.calls_today, la.pause_code, "
                "GREATEST(0, UNIX_TIMESTAMP()-UNIX_TIMESTAMP(la.last_state_change)) AS secs, "
                "vu.full_name, vu.user_group, ac.status AS call_status "
                "FROM vicidial_live_agents la "
                "LEFT JOIN vicidial_users vu ON vu.user = la.user "
                "LEFT JOIN vicidial_auto_calls ac ON ac.uniqueid = la.uniqueid "
                "WHERE 1=1" + cf.replace("campaign_id", "la.campaign_id"), cp,
            )
            agents = cur.fetchall()
            # inbound handled today per agent (closer log)
            cur.execute(
                "SELECT user, COUNT(*) AS c FROM vicidial_closer_log "
                "WHERE call_date >= CURDATE()" + cf + " GROUP BY user", cp)
            inbound_today = {r["user"]: int(r["c"]) for r in cur.fetchall()}
            # calls waiting (inbound, not yet connected)
            cur.execute(
                "SELECT campaign_id, phone_number, callerid, "
                "GREATEST(0, UNIX_TIMESTAMP()-UNIX_TIMESTAMP(call_time)) AS wait "
                "FROM vicidial_auto_calls WHERE call_type='IN' "
                "AND status IN ('LIVE','RINGING')" + cf + " ORDER BY wait DESC", cp)
            waiting_rows = cur.fetchall()
            # pause code names
            cur.execute("SELECT pause_code, pause_code_name FROM vicidial_pause_codes")
            pause_names = {r["pause_code"]: r["pause_code_name"] for r in cur.fetchall()}
            # campaigns (visible)
            cur.execute("SELECT campaign_id, campaign_name, active, auto_dial_level FROM vicidial_campaigns")
            camps = [c for c in cur.fetchall()
                     if can_see_campaign(ctx, c["campaign_id"])
                     and (not campaign or c["campaign_id"] == campaign)]
            # hopper per campaign
            cur.execute("SELECT campaign_id, COUNT(*) AS cnt FROM vicidial_hopper"
                        " WHERE 1=1" + cf + " GROUP BY campaign_id", cp)
            hopper = {r["campaign_id"]: int(r["cnt"]) for r in cur.fetchall()}
            # dialable (NEW leads in each campaign's active lists)
            cur.execute(
                "SELECT vl2.campaign_id AS campaign_id, COUNT(*) AS cnt "
                "FROM vicidial_list v JOIN vicidial_lists vl2 ON v.list_id=vl2.list_id "
                "WHERE v.status='NEW' AND vl2.active='Y'" +
                cf.replace("campaign_id", "vl2.campaign_id") + " GROUP BY vl2.campaign_id", cp)
            dialable = {r["campaign_id"]: int(r["cnt"]) for r in cur.fetchall()}
            # active lists per campaign (to tell "list inactive" vs "no new leads")
            cur.execute("SELECT campaign_id, SUM(active='Y') AS active_lists FROM vicidial_lists"
                        " WHERE 1=1" + cf + " GROUP BY campaign_id", cp)
            active_lists = {r["campaign_id"]: int(r["active_lists"] or 0) for r in cur.fetchall()}
            # today per campaign (calls / answered / dropped)
            cur.execute(
                "SELECT campaign_id, COUNT(*) AS calls, SUM(length_in_sec>0) AS answered, "
                "SUM(status='DROP') AS dropped FROM vicidial_log "
                "WHERE call_date >= CURDATE()" + cf + " GROUP BY campaign_id", cp)
            log_today = {r["campaign_id"]: r for r in cur.fetchall()}
            # inbound service level today (answered within sl_secs, avg wait, abandoned)
            cur.execute(
                "SELECT COUNT(*) AS total, SUM(status='DROP') AS abandoned, "
                "SUM(length_in_sec>0) AS answered, "
                "SUM(length_in_sec>0 AND queue_seconds<=%s) AS within_sl, "
                "AVG(queue_seconds) AS avg_wait FROM vicidial_closer_log "
                "WHERE call_date >= CURDATE()" + cf, [sl_secs] + cp)
            sl = cur.fetchone() or {}
            # calls today by hour, per campaign
            cur.execute(
                "SELECT campaign_id, HOUR(call_date) AS h, COUNT(*) AS c "
                "FROM vicidial_log WHERE call_date >= CURDATE()" + cf +
                " GROUP BY campaign_id, HOUR(call_date)", cp)
            by_hour = {}
            for r in cur.fetchall():
                by_hour.setdefault(r["campaign_id"], [0] * 24)[int(r["h"])] = int(r["c"])
    finally:
        conn.close()

    answered = int(sl.get("answered") or 0)
    abandoned = int(sl.get("abandoned") or 0)
    within_sl = int(sl.get("within_sl") or 0)
    sl_denom = answered + abandoned
    inbound = {
        "service_level_seconds": sl_secs,
        "answered": answered,
        "abandoned": abandoned,
        "within_sl": within_sl,
        "service_level_pct": round(within_sl / sl_denom * 100, 1) if sl_denom else 100.0,
        "avg_wait_secs": round(float(sl.get("avg_wait") or 0), 1),
    }

    # --- agent buckets ---
    def bucketize(a):
        s = (a["status"] or "").upper()
        if s == "READY":
            return "ready"
        if s == "PAUSED":
            return "paused"
        cs = (a["call_status"] or "")
        if cs == "LIVE":
            return "on_call"
        if cs in ("DISCONNECT", "BUSY"):
            return "dead_call"
        if cs == "":
            return "wrapup"
        return "on_call"

    counters = {"logged_in": 0, "ready": 0, "on_call": 0, "paused": 0,
                "wrapup": 0, "dead_call": 0, "calls_waiting": len(waiting_rows)}
    agent_list = []
    for a in agents:
        if user_group and a["user_group"] != user_group:
            continue
        b = bucketize(a)
        secs = int(a["secs"] or 0)
        stuck = b in ("paused", "dead_call") and secs > stuck_secs
        color = {"ready": "green", "on_call": "blue", "paused": "yellow",
                 "wrapup": "blue", "dead_call": "red"}[b]
        if stuck:
            color = "red"
        counters["logged_in"] += 1
        counters[b] += 1
        agent_list.append({
            "user": a["user"], "full_name": a["full_name"] or a["user"],
            "status_word": STATUS_WORD[b], "bucket": b, "color": color,
            "secs_in_status": secs, "stuck": stuck,
            "campaign_id": a["campaign_id"],
            "calls_today": int(a["calls_today"] or 0),
            "inbound_today": inbound_today.get(a["user"], 0),
            "pause_code": a["pause_code"] if b == "paused" else None,
            "pause_name": pause_names.get(a["pause_code"]) if b == "paused" else None,
        })

    # agents logged in per campaign
    agents_per_camp = {}
    for a in agent_list:
        agents_per_camp[a["campaign_id"]] = agents_per_camp.get(a["campaign_id"], 0) + 1

    # --- campaign health strip ---
    strip = []
    for c in sorted(camps, key=lambda x: x["campaign_id"]):
        cid = c["campaign_id"]
        lg = log_today.get(cid, {})
        calls = int(lg.get("calls") or 0)
        answered = int(lg.get("answered") or 0)
        dropped = int(lg.get("dropped") or 0)
        dropped_pct = round((dropped / calls * 100), 1) if calls else 0.0
        hop = hopper.get(cid, 0)
        dial = dialable.get(cid, 0)
        alists = active_lists.get(cid, 0)
        logged = agents_per_camp.get(cid, 0)
        warnings = []
        if hop == 0:
            if c["active"] != "Y":
                reason = "campaign off"
            elif alists == 0:
                reason = "list inactive"
            elif dial == 0:
                reason = "no new leads"
            else:
                reason = "hopper not loaded yet"
            warnings.append(f"Hopper empty ({reason})")
        if dropped_pct > 3:
            warnings.append(f"Dropped calls {dropped_pct}%, above the 3% limit")
        if c["active"] == "Y" and logged == 0:
            warnings.append("No agents logged in")
        strip.append({
            "campaign_id": cid, "campaign_name": c["campaign_name"],
            "active": c["active"], "dial_level": _to_float(c["auto_dial_level"]),
            "hopper": hop, "dialable": dial, "calls": calls, "answered": answered,
            "dropped_pct": dropped_pct, "agents_logged_in": logged,
            "hours": by_hour.get(cid, [0] * 24),
            "warnings": warnings,
        })

    # --- top alerts (things that need attention right now) ---
    alerts = []
    for s in strip:
        if s["active"] == "Y" and s["agents_logged_in"] == 0:
            alerts.append({"level": "red",
                           "text": f"No agents logged in on {s['campaign_name']}",
                           "fix": "Agents sign in on the agent screen with their phone login. Bots count only while they are on.",
                           "go": "remote", "go_label": "Bots"})
        if s["active"] == "Y" and s["dialable"] < 100:
            alerts.append({"level": "yellow",
                           "text": f"Low dialable leads on {s['campaign_name']} ({s['dialable']})",
                           "fix": "Turn on a list that has new leads, upload more leads, or reset a list. The hopper refills within a minute.",
                           "go": "leads", "go_label": "Leads"})
    for a in agent_list:
        if a["stuck"]:
            mins = int(a["secs_in_status"] // 60)
            why = "paused" if a["bucket"] == "paused" else "on a dead call"
            alerts.append({"level": "red",
                           "text": f"{a['full_name']} {why} {mins}m (over the {int(stuck_min)}m limit)",
                           "fix": "Check with the agent. A call that is really over can be ended on the agent screen."})

    waiting = [{"queue": w["campaign_id"],
                "wait_secs": int(w["wait"] or 0),
                "caller": w["phone_number"] or w["callerid"] or "unknown"}
               for w in waiting_rows]

    now = datetime.now().astimezone()
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "tz": display_tz(ctx), "server_tz": SERVER_TZ,
        "stuck_minutes": stuck_min,
        "counters": counters,
        "inbound": inbound,
        "alerts": alerts,
        "campaigns": strip,
        "agents": agent_list,
        "waiting": waiting,
    }


@app.get("/api/realtime/agent/{username}")
def realtime_agent(username: str, ctx: dict = Depends(require_ctx)):
    """Today's detail for one agent: login time, pause/talk/calls, pause reasons."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id FROM vicidial_live_agents WHERE user=%s", (username,))
            r = cur.fetchone()
            camp = r["campaign_id"] if r else None
            if camp is None:
                cur.execute("SELECT campaign_id FROM vicidial_agent_log WHERE user=%s "
                            "AND event_time >= CURDATE() ORDER BY agent_log_id DESC LIMIT 1",
                            (username,))
                r = cur.fetchone()
                camp = r["campaign_id"] if r else None
            if ctx["allowed"] is not None and (camp is None or not can_see_campaign(ctx, camp)):
                raise HTTPException(status_code=403, detail="Not allowed for your account")
            cur.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(talk_sec),0) AS talk, "
                "COALESCE(SUM(pause_sec),0) AS pause, COALESCE(SUM(wait_sec),0) AS wait "
                "FROM vicidial_agent_log WHERE user=%s AND event_time >= CURDATE()", (username,))
            tot = cur.fetchone() or {}
            cur.execute("SELECT MIN(event_date) AS first_login FROM vicidial_user_log "
                        "WHERE user=%s AND event='LOGIN' AND event_date >= CURDATE()", (username,))
            lg = cur.fetchone() or {}
            cur.execute(
                "SELECT sub_status AS code, COALESCE(SUM(pause_sec),0) AS sec, COUNT(*) AS n "
                "FROM vicidial_agent_log WHERE user=%s AND event_time >= CURDATE() "
                "AND pause_sec>0 GROUP BY sub_status ORDER BY sec DESC", (username,))
            prows = cur.fetchall()
            cur.execute("SELECT pause_code, pause_code_name FROM vicidial_pause_codes")
            pnames = {r["pause_code"]: r["pause_code_name"] for r in cur.fetchall()}
            cur.execute("SELECT full_name FROM vicidial_users WHERE user=%s", (username,))
            fn = cur.fetchone()
    finally:
        conn.close()
    fl = lg.get("first_login")
    return {
        "user": username, "full_name": (fn or {}).get("full_name") or username,
        "campaign_id": camp,
        "login_time": fl.isoformat(sep=" ") if fl else None,
        "calls_today": int(tot.get("calls") or 0),
        "talk_sec": int(tot.get("talk") or 0),
        "pause_sec": int(tot.get("pause") or 0),
        "wait_sec": int(tot.get("wait") or 0),
        "pause_reasons": [{"code": p["code"] or "—",
                           "name": pnames.get(p["code"], p["code"] or "—"),
                           "pause_sec": int(p["sec"] or 0), "count": int(p["n"])}
                          for p in prows],
    }


# ---------------------------------------------------------------------------
# Calls & recordings (read-only history; recordings streamed via the backend)
# ---------------------------------------------------------------------------

def _san_date(s, default):
    if not s:
        return default
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    return default


def _call_filters(ctx, phone, agent, status, dfrom, dto):
    where = ["call_date >= %s", "call_date < %s + INTERVAL 1 DAY"]
    params = [dfrom, dto]
    if phone:
        where.append("phone_number LIKE %s")
        params.append(re.sub(r"\D", "", phone) + "%")
    if agent:
        where.append("user = %s")
        params.append(agent)
    if status:
        where.append("status = %s")
        params.append(status)
    cf, cp = campaign_sql(ctx)
    sql = " AND ".join(where) + cf
    return sql, params + cp


@app.get("/api/call_statuses")
def call_statuses(ctx: dict = Depends(require_ctx)):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, status_name FROM vicidial_statuses ORDER BY status")
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/api/calls")
def api_calls(ctx: dict = Depends(require_ctx), phone: str = "", agent: str = "",
              status: str = "", date_from: str = "", date_to: str = "",
              src: str = "ALL", page: int = 1, page_size: int = 50):
    from datetime import date, timedelta
    dto = _san_date(date_to, date.today().isoformat())
    dfrom = _san_date(date_from, (date.today() - timedelta(days=7)).isoformat())
    page = max(1, int(page))
    page_size = min(200, max(1, int(page_size)))
    offset = (page - 1) * page_size
    src = src if src in ("ALL", "OUT", "IN") else "ALL"

    wsql, params = _call_filters(ctx, phone, agent, status, dfrom, dto)
    out_sel = ("SELECT 'OUT' AS src, uniqueid, lead_id, campaign_id, call_date, "
               "length_in_sec, status, phone_number, user FROM vicidial_log WHERE " + wsql)
    in_sel = ("SELECT 'IN' AS src, uniqueid, lead_id, campaign_id, call_date, "
              "length_in_sec, status, phone_number, user FROM vicidial_closer_log WHERE " + wsql)

    parts, qparams, cparams = [], [], []
    if src in ("ALL", "OUT"):
        parts.append(out_sel); qparams += params; cparams += params
    if src in ("ALL", "IN"):
        parts.append(in_sel); qparams += params; cparams += params
    union = " UNION ALL ".join(parts)

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM (" + union + ") t ORDER BY call_date DESC "
                "LIMIT %s OFFSET %s", qparams + [page_size, offset],
            )
            rows = cur.fetchall()
            # total
            count_parts = []
            if src in ("ALL", "OUT"):
                count_parts.append("(SELECT COUNT(*) FROM vicidial_log WHERE " + wsql + ")")
            if src in ("ALL", "IN"):
                count_parts.append("(SELECT COUNT(*) FROM vicidial_closer_log WHERE " + wsql + ")")
            cur.execute("SELECT " + " + ".join(count_parts) + " AS total", cparams)
            total = int(cur.fetchone()["total"])
            # recording counts for this page's leads
            rec_count = {}
            lead_ids = list({r["lead_id"] for r in rows if r["lead_id"]})
            if lead_ids:
                ph = ",".join(["%s"] * len(lead_ids))
                cur.execute(
                    "SELECT lead_id, COUNT(*) AS c FROM recording_log "
                    "WHERE lead_id IN (" + ph + ") GROUP BY lead_id", lead_ids,
                )
                rec_count = {r["lead_id"]: int(r["c"]) for r in cur.fetchall()}
            cur.execute("SELECT campaign_id, campaign_name FROM vicidial_campaigns")
            names = {r["campaign_id"]: r["campaign_name"] for r in cur.fetchall()}
            cur.execute("SELECT status, status_name FROM vicidial_statuses")
            status_names = {r["status"]: r["status_name"] for r in cur.fetchall()}
    finally:
        conn.close()

    for r in rows:
        r["campaign_name"] = names.get(r["campaign_id"], r["campaign_id"])
        r["status_name"] = status_names.get(r["status"], r["status"])
        r["call_date"] = r["call_date"].isoformat(sep=" ") if r["call_date"] else None
        r["recordings"] = rec_count.get(r["lead_id"], 0)
    return {"total": total, "page": page, "page_size": page_size,
            "date_from": dfrom, "date_to": dto, "rows": rows}


def lead_campaign(lead_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT vl2.campaign_id AS campaign_id FROM vicidial_list vl "
                "JOIN vicidial_lists vl2 ON vl.list_id = vl2.list_id "
                "WHERE vl.lead_id = %s", (lead_id,),
            )
            row = cur.fetchone()
            return row["campaign_id"] if row else None
    finally:
        conn.close()


def authorize_lead(ctx, lead_id):
    """Clients may only touch leads in a campaign they can see. If the lead's
    campaign can't be determined, clients are denied; owners are allowed."""
    camp = lead_campaign(lead_id)
    if ctx["allowed"] is None:        # owner
        return
    if camp is None or not can_see_campaign(ctx, camp):
        raise HTTPException(status_code=403, detail="Not allowed for your account")


@app.get("/api/recordings")
def api_recordings(ctx: dict = Depends(require_ctx), lead_id: int | None = None, phone: str = "",
                   campaign: str = "", date_from: str = "", date_to: str = "", limit: int = 100):
    """Recordings of one lead, or a search by phone / campaign / dates (newest first, at most 500)."""
    limit = min(500, max(1, int(limit)))
    if lead_id is not None:
        authorize_lead(ctx, lead_id)
        where, args = "r.lead_id=%s", [lead_id]
    else:
        dfrom = _san_date(date_from, (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d"))
        dto = _san_date(date_to, datetime.now().strftime("%Y-%m-%d"))
        where, args = "r.start_time >= %s AND r.start_time < %s + INTERVAL 1 DAY", [dfrom, dto]
        if campaign:
            if not can_see_campaign(ctx, campaign):
                raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
            where += " AND l.campaign_id=%s"; args.append(campaign)
        frag, fargs = campaign_sql(ctx, "l.campaign_id")
        where += frag; args += fargs
        digits = re.sub(r"\D", "", phone)
        if digits:
            where += " AND vl.phone_number LIKE %s"; args.append(digits + "%")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT r.recording_id, r.filename, r.location, r.length_in_sec, r.start_time, r.user, r.lead_id, "
                "vl.phone_number, l.campaign_id FROM recording_log r "
                "LEFT JOIN vicidial_list vl ON vl.lead_id=r.lead_id LEFT JOIN vicidial_lists l ON l.list_id=vl.list_id "
                f"WHERE {where} ORDER BY r.start_time DESC LIMIT %s", args + [limit],
            )
            recs = cur.fetchall()
    finally:
        conn.close()
    if ctx["allowed"] is not None:   # clients: never a recording whose campaign is unknown
        recs = [r for r in recs if r["campaign_id"] and can_see_campaign(ctx, r["campaign_id"])]
    for r in recs:
        r["start_time"] = r["start_time"].isoformat(sep=" ") if r["start_time"] else None
        r["available"] = recording_path(r["location"], r["filename"]) is not None
    return recs


def recording_path(location, filename):
    """Resolve the on-disk recording path, safely, or None if missing."""
    rel = ""
    marker = "/RECORDINGS/"
    try:
        p = urllib.parse.urlparse(location or "").path
    except Exception:
        p = ""
    if marker in p:
        rel = p.split(marker, 1)[1]
    if not rel and filename:
        rel = "MP3/" + filename + "-all.mp3"
    rel = rel.lstrip("/")
    base = os.path.realpath(RECORDINGS_DIR)
    full = os.path.realpath(os.path.join(base, rel))
    if full != base and not full.startswith(base + os.sep):
        return None  # path traversal guard
    return full if os.path.isfile(full) else None


def _serve_recording(recording_id, ctx, download):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT lead_id, filename, location FROM recording_log "
                "WHERE recording_id=%s", (recording_id,),
            )
            rec = cur.fetchone()
    finally:
        conn.close()
    if not rec:
        raise HTTPException(status_code=404, detail="Recording not found")
    authorize_lead(ctx, rec["lead_id"])
    path = recording_path(rec["location"], rec["filename"])
    if not path:
        raise HTTPException(status_code=404,
                            detail="Recording file is not stored on this VM (metadata only)")
    name = os.path.basename(path)
    headers = {"Content-Disposition":
               f'{"attachment" if download else "inline"}; filename="{name}"'}
    return FileResponse(path, media_type="audio/mpeg", headers=headers)


@app.get("/api/recording/{recording_id}")
def recording_play(recording_id: int, ctx: dict = Depends(require_ctx)):
    return _serve_recording(recording_id, ctx, download=False)


@app.get("/api/recording/{recording_id}/download")
def recording_download(recording_id: int, ctx: dict = Depends(require_ctx)):
    return _serve_recording(recording_id, ctx, download=True)


# ---------------------------------------------------------------------------
# Reports & export (read-only aggregation + CSV download)
# ---------------------------------------------------------------------------

def _report_filter(ctx, campaign, dfrom, dto):
    where = ["call_date >= %s", "call_date < %s + INTERVAL 1 DAY"]
    params = [dfrom, dto]
    if campaign:
        # a specific campaign was asked for: refuse it outright if the user may
        # not see it, instead of silently falling back to their own campaigns.
        if not can_see_campaign(ctx, campaign):
            raise HTTPException(status_code=403, detail="Not allowed for your account")
        where.append("campaign_id = %s")
        params.append(campaign)
        return " AND ".join(where), params
    # no specific campaign -> restrict to all campaigns the user may see
    cf, cp = campaign_sql(ctx)
    return " AND ".join(where) + cf, params + cp


@app.get("/api/reports/agents")
def report_agents(ctx: dict = Depends(require_ctx), campaign: str = "",
                  date_from: str = "", date_to: str = ""):
    from datetime import date, timedelta
    dto = _san_date(date_to, date.today().isoformat())
    dfrom = _san_date(date_from, (date.today() - timedelta(days=7)).isoformat())
    wsql, params = _report_filter(ctx, campaign, dfrom, dto)

    agents = {}       # user -> {calls, talk_sec, sales}
    outcomes = {}     # status -> count

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            for t in ("vicidial_log", "vicidial_closer_log"):
                cur.execute(
                    f"SELECT user, COUNT(*) AS calls, COALESCE(SUM(length_in_sec),0) AS talk, "
                    f"SUM(status='SALE') AS sales FROM {t} WHERE " + wsql + " GROUP BY user",
                    params)
                for r in cur.fetchall():
                    a = agents.setdefault(r["user"], {"calls": 0, "talk_sec": 0, "sales": 0})
                    a["calls"] += int(r["calls"])
                    a["talk_sec"] += int(r["talk"] or 0)
                    a["sales"] += int(r["sales"] or 0)
                cur.execute(
                    f"SELECT status, COUNT(*) AS c FROM {t} WHERE " + wsql + " GROUP BY status",
                    params)
                for r in cur.fetchall():
                    outcomes[r["status"]] = outcomes.get(r["status"], 0) + int(r["c"])
            cur.execute("SELECT status, status_name FROM vicidial_statuses")
            names = {r["status"]: r["status_name"] for r in cur.fetchall()}
    finally:
        conn.close()

    # VDAD/VDCL are VICIdial's internal auto-dialer accounts, not real agents.
    AUTO_DIALER = {"VDAD", "VDCL"}
    agent_list = sorted(
        ([{"user": u, "auto_dialer": u in AUTO_DIALER,
           "label": ("Auto-dialer" if u in AUTO_DIALER else u), **v}
          for u, v in agents.items()]),
        key=lambda x: x["calls"], reverse=True)
    outcome_list = sorted(
        [{"status": s, "status_name": names.get(s, s), "count": c}
         for s, c in outcomes.items()],
        key=lambda x: x["count"], reverse=True)
    totals = {
        "calls": sum(a["calls"] for a in agent_list),
        "talk_sec": sum(a["talk_sec"] for a in agent_list),
        "sales": sum(a["sales"] for a in agent_list),
        "agents": sum(1 for a in agent_list if not a["auto_dialer"]),
    }
    return {"date_from": dfrom, "date_to": dto, "totals": totals,
            "agents": agent_list, "outcomes": outcome_list}


@app.get("/api/reports/export")
def report_export(request: Request, ctx: dict = Depends(require_ctx), campaign: str = "",
                  statuses: str = "", date_from: str = "", date_to: str = "",
                  src: str = "ALL"):
    from datetime import date, timedelta
    dto = _san_date(date_to, date.today().isoformat())
    dfrom = _san_date(date_from, (date.today() - timedelta(days=7)).isoformat())
    wsql, params = _report_filter(ctx, campaign, dfrom, dto)
    status_list = [s.strip() for s in statuses.split(",") if s.strip()]
    if status_list:
        ph = ",".join(["%s"] * len(status_list))
        wsql += f" AND status IN ({ph})"
        params = params + status_list
    src = src if src in ("ALL", "OUT", "IN") else "ALL"

    selects = []
    if src in ("ALL", "OUT"):
        selects.append(("OUT", "vicidial_log"))
    if src in ("ALL", "IN"):
        selects.append(("IN", "vicidial_closer_log"))

    def rows():
        header = ["call_date", "type", "campaign_id", "phone_number",
                  "agent", "status", "length_in_sec"]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        yield buf.getvalue(); buf.seek(0); buf.truncate(0)
        for src_tag, table in selects:
            c = pymysql.connect(
                host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASS,
                database=DB_NAME, cursorclass=pymysql.cursors.SSCursor,
                connect_timeout=5)
            try:
                cur = c.cursor()
                cur.execute(
                    f"SELECT call_date, campaign_id, phone_number, user, status, "
                    f"length_in_sec FROM {table} WHERE " + wsql +
                    " ORDER BY call_date", params)
                for row in cur:
                    w.writerow([row[0], src_tag, row[1], row[2], row[3], row[4], row[5]])
                    yield buf.getvalue(); buf.seek(0); buf.truncate(0)
            finally:
                c.close()

    fname = f"calls_{dfrom}_{dto}.csv"
    # record what was actually exported: scope, call type, statuses and range
    scope = campaign or ("ALL" if ctx["role"] == "owner" else "MY-CAMPAIGNS")
    log_change(ctx["user"], "reports", "export",
               f"campaign={scope} type={src} {dfrom}..{dto}",
               new=f"statuses={statuses or 'all'}", request=request)
    return StreamingResponse(rows(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ---------------------------------------------------------------------------
# Users: list / add / disable / reset password / assign   (writes via API)
# Owner: per-group agent limits
# ---------------------------------------------------------------------------
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-]{2,20}$")
PASS_RE = re.compile(r"^[A-Za-z0-9_\-]{8,20}$")


def validate_password(password, username):
    """Reject weak passwords: too short, bad chars, or equal to the user id."""
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    if not PASS_RE.match(password):
        raise HTTPException(status_code=400, detail="Password: 8-20 letters, digits, _ or -")
    if username and password.lower() == username.lower():
        raise HTTPException(status_code=400, detail="Password cannot be the same as the user ID")
# System / privileged accounts the panel must never list or modify:
# the api user, VICIdial's internal dialer users, and anyone level >= 8.
INTERNAL_USERS = {"panel_api", "VDAD", "VDCL"}
MANAGE_MAX_LEVEL = 7  # panel can only ever touch agents up to this level


def is_protected_user(row):
    return (row["user"] in INTERNAL_USERS
            or int(row.get("user_level") or 0) > MANAGE_MAX_LEVEL)


class UserIn(BaseModel):
    user: str
    password: str
    full_name: str
    user_level: int = 1
    user_group: str = ""
    email: str = ""
    mobile: str = ""


class PassIn(BaseModel):
    password: str


class AssignIn(BaseModel):
    user_group: str = ""
    user_level: int = 0


class LimitIn(BaseModel):
    user_group: str
    max_agents: int


def get_group_limit(user_group):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT max_agents FROM agent_limits WHERE user_group=%s",
                        (user_group,))
            r = cur.fetchone()
            return int(r["max_agents"]) if r else None
    finally:
        conn.close()


def count_agents_in_group(user_group):
    """THE agent count (used for limits, Getting started and the owner's client list):
    active logins below manager level (1-6) in the group. The manager (level 7-8) and
    system users are not agents."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user, user_level FROM vicidial_users "
                "WHERE user_group=%s AND active='Y' AND user_level < %s",
                (user_group, CLIENT_MIN_LEVEL),
            )
            return sum(1 for r in cur.fetchall() if not is_protected_user(r))
    finally:
        conn.close()


def fetch_target_user(username):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user, full_name, user_level, user_group, active "
                "FROM vicidial_users WHERE user=%s", (username,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def can_manage(ctx, target):
    """Can this panel user manage the target vicidial_users row?"""
    # never manage system users or anyone level >= 8 (applies to owner too)
    if is_protected_user(target):
        return False
    if ctx["role"] == "owner":
        return True
    # client: only own group, agents only
    return target["user_group"] == ctx["user_group"]


@app.get("/api/users")
def list_users(ctx: dict = Depends(require_ctx)):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if ctx["role"] == "owner":
                cur.execute(
                    "SELECT user, full_name, user_level, user_group, active, "
                    "email, mobile_number FROM vicidial_users ORDER BY user_group, user")
            else:
                cur.execute(
                    "SELECT user, full_name, user_level, user_group, active, "
                    "email, mobile_number FROM vicidial_users WHERE user_group=%s ORDER BY user",
                    (ctx["user_group"],))
            # never expose system users or level >= 8 accounts
            rows = [r for r in cur.fetchall() if not is_protected_user(r)]
    finally:
        conn.close()
    # merge last-login time/IP recorded by the panel (panel DB)
    logins = get_logins([r["user"] for r in rows])
    for r in rows:
        li = logins.get(r["user"], {})
        r["last_login"] = li.get("last_login")
        r["last_ip"] = li.get("last_ip")
    return rows


@app.get("/api/user_groups")
def user_groups(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        return [{"user_group": ctx["user_group"]}]
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_group, group_name FROM vicidial_user_groups ORDER BY user_group")
            return cur.fetchall()
    finally:
        conn.close()


@app.post("/api/users")
def add_user(body: UserIn, request: Request, ctx: dict = Depends(require_ctx)):
    uname = body.user.strip()
    if not USERNAME_RE.match(uname):
        raise HTTPException(status_code=400, detail="Username: 2-20 letters/digits/_/-")
    validate_password(body.password, uname)
    if not body.full_name.strip():
        raise HTTPException(status_code=400, detail="Full name is required")

    if ctx["role"] == "owner":
        group = body.user_group.strip() or ctx["user_group"]
        level = int(body.user_level or 1)
        if level < 1 or level > MANAGE_MAX_LEVEL:
            raise HTTPException(status_code=400, detail=f"User level must be 1-{MANAGE_MAX_LEVEL}")
    else:
        group = ctx["user_group"]      # clients add only into their own group
        level = 1                       # and only agents

    # group must exist
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM vicidial_user_groups WHERE user_group=%s", (group,))
            if cur.fetchone()["c"] == 0:
                raise HTTPException(status_code=400, detail="User group does not exist")
    finally:
        conn.close()

    # enforce per-group agent limit
    limit = get_group_limit(group)
    if limit is not None and count_agents_in_group(group) >= limit:
        raise HTTPException(status_code=409,
                            detail=f"Agent limit reached for group {group} (max {limit})")

    out = vici_api("add_user", {
        "agent_user": uname, "agent_pass": body.password,
        "agent_user_level": str(level), "agent_full_name": body.full_name.strip(),
        "agent_user_group": group,
    })
    if not out.startswith("SUCCESS"):
        raise HTTPException(status_code=400, detail=out.split(":", 1)[-1].strip()[:160])
    # optional contact details (best-effort; separate writes so a bad value
    # doesn't block the account creation above). email is a VICIdial API field;
    # mobile_number is NOT an update_user API field, so set it directly via a
    # column-scoped UPDATE grant on vicidial_users(mobile_number).
    if body.email.strip():
        try:
            vici_api("update_user", {"agent_user": uname, "email": body.email.strip()[:100]})
        except Exception:
            pass
    if body.mobile.strip():
        try:
            conn = get_conn()
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_users SET mobile_number=%s WHERE user=%s",
                            (body.mobile.strip()[:20], uname))
            conn.close()
        except Exception:
            pass
    # new agents must choose their own password on first login
    set_force_pw_change(uname, True)
    log_change(ctx["user"], "users", "add", uname,
               new=f"level={level},group={group}", request=request)
    return {"ok": True, "user": uname, "user_group": group, "user_level": level}


def _update_user_guarded(ctx, username, request, action, extra, old=None, new=None):
    target = fetch_target_user(username)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not can_manage(ctx, target):
        raise HTTPException(status_code=403, detail="Not allowed for your account")
    out = vici_api("update_user", {"agent_user": username, **extra})
    if not out.startswith("SUCCESS"):
        raise HTTPException(status_code=400, detail=out.split(":", 1)[-1].strip()[:160])
    log_change(ctx["user"], "users", action, username, old=old, new=new, request=request)
    return out


@app.post("/api/users/{username}/disable")
def disable_user(username: str, request: Request, ctx: dict = Depends(require_ctx)):
    if username == ctx["user"]:
        raise HTTPException(status_code=400, detail="You cannot disable yourself")
    _update_user_guarded(ctx, username, request, "disable", {"active": "N"},
                         old="Y", new="N")
    return {"ok": True, "user": username, "active": "N"}


@app.post("/api/users/{username}/enable")
def enable_user(username: str, request: Request, ctx: dict = Depends(require_ctx)):
    _update_user_guarded(ctx, username, request, "enable", {"active": "Y"},
                         old="N", new="Y")
    return {"ok": True, "user": username, "active": "Y"}


@app.post("/api/users/{username}/reset-password")
def reset_password(username: str, body: PassIn, request: Request,
                   ctx: dict = Depends(require_ctx)):
    if username == ctx["user"]:
        raise HTTPException(status_code=400, detail="You cannot reset your own password here")
    validate_password(body.password, username)
    _update_user_guarded(ctx, username, request, "reset_password",
                         {"agent_pass": body.password}, new="(changed)")
    return {"ok": True, "user": username}


@app.post("/api/users/{username}/assign")
def assign_user(username: str, body: AssignIn, request: Request,
                ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can reassign users")
    extra, new = {}, []
    if body.user_group.strip():
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS c FROM vicidial_user_groups WHERE user_group=%s",
                            (body.user_group.strip(),))
                if cur.fetchone()["c"] == 0:
                    raise HTTPException(status_code=400, detail="User group does not exist")
        finally:
            conn.close()
        extra["agent_user_group"] = body.user_group.strip()
        new.append(f"group={body.user_group.strip()}")
    if body.user_level and 1 <= int(body.user_level) <= MANAGE_MAX_LEVEL:
        extra["agent_user_level"] = str(int(body.user_level))
        new.append(f"level={int(body.user_level)}")
    if not extra:
        raise HTTPException(status_code=400, detail="Nothing to change")
    _update_user_guarded(ctx, username, request, "assign", extra, new=",".join(new))
    return {"ok": True, "user": username}


@app.get("/api/owner/agent-limits")
def get_agent_limits(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_group, group_name FROM vicidial_user_groups ORDER BY user_group")
            groups = cur.fetchall()
            cur.execute(
                "SELECT user_group, COUNT(*) AS c FROM vicidial_users "
                "WHERE active='Y' AND user_level < %s GROUP BY user_group",
                (OWNER_LEVEL,))
            counts = {r["user_group"]: int(r["c"]) for r in cur.fetchall()}
    finally:
        conn.close()
    lconn = get_conn(database=PANEL_DB)
    try:
        with lconn.cursor() as cur:
            cur.execute("SELECT user_group, max_agents FROM agent_limits")
            limits = {r["user_group"]: int(r["max_agents"]) for r in cur.fetchall()}
    finally:
        lconn.close()
    return [{"user_group": g["user_group"], "group_name": g["group_name"],
             "current_agents": counts.get(g["user_group"], 0),
             "max_agents": limits.get(g["user_group"])} for g in groups]


@app.put("/api/owner/agent-limits")
def set_agent_limit(body: LimitIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    if body.max_agents < 0:
        raise HTTPException(status_code=400, detail="max_agents must be >= 0")
    old = get_group_limit(body.user_group)
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_limits (user_group, max_agents, updated_at, updated_by) "
                "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "max_agents=VALUES(max_agents), updated_at=VALUES(updated_at), "
                "updated_by=VALUES(updated_by)",
                (body.user_group, body.max_agents, datetime.now(), ctx["user"]),
            )
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "set_agent_limit", body.user_group,
               old=old, new=body.max_agents, request=request)
    return {"ok": True, "user_group": body.user_group, "max_agents": body.max_agents}


class CampaignSettingIn(BaseModel):
    campaign_id: str
    locked: bool = False
    dial_min: float | None = None
    dial_max: float | None = None


@app.get("/api/owner/campaign-settings")
def get_campaign_settings(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, campaign_name, auto_dial_level "
                        "FROM vicidial_campaigns ORDER BY campaign_id")
            camps = cur.fetchall()
    finally:
        conn.close()
    s = all_campaign_settings()
    return [{"campaign_id": c["campaign_id"], "campaign_name": c["campaign_name"],
             "auto_dial_level": _to_float(c["auto_dial_level"]),
             "locked": s.get(c["campaign_id"], {}).get("locked", False),
             "dial_min": s.get(c["campaign_id"], {}).get("dial_min"),
             "dial_max": s.get(c["campaign_id"], {}).get("dial_max")} for c in camps]


@app.put("/api/owner/campaign-settings")
def set_campaign_settings(body: CampaignSettingIn, request: Request,
                          ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    dmin, dmax = body.dial_min, body.dial_max
    if (dmin is None) != (dmax is None):
        raise HTTPException(status_code=400, detail="Set both min and max, or neither")
    if dmin is not None:
        if not (1.0 <= dmin <= 10.0 and 1.0 <= dmax <= 10.0) or dmin > dmax:
            raise HTTPException(status_code=400, detail="Dial min/max must be 1.0-10.0 and min<=max")
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO campaign_settings (campaign_id, locked, dial_min, dial_max, updated_at, updated_by) "
                "VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "locked=VALUES(locked), dial_min=VALUES(dial_min), dial_max=VALUES(dial_max), "
                "updated_at=VALUES(updated_at), updated_by=VALUES(updated_by)",
                (body.campaign_id, 1 if body.locked else 0, dmin, dmax,
                 datetime.now(), ctx["user"]),
            )
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "campaign_settings", body.campaign_id,
               new=f"locked={body.locked},dial={dmin}-{dmax}", request=request)
    return {"ok": True, "campaign_id": body.campaign_id}


class SettingIn(BaseModel):
    stuck_minutes: float
    service_level_seconds: int = 20


@app.get("/api/owner/settings")
def get_owner_settings(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    return {"stuck_minutes": _to_float(get_setting("stuck_minutes", "10"), 10.0),
            "service_level_seconds": int(_to_float(get_setting("service_level_seconds", "20"), 20.0))}


@app.put("/api/owner/settings")
def put_owner_settings(body: SettingIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    if not (1 <= body.stuck_minutes <= 120):
        raise HTTPException(status_code=400, detail="stuck_minutes must be 1-120")
    if not (1 <= body.service_level_seconds <= 600):
        raise HTTPException(status_code=400, detail="service_level_seconds must be 1-600")
    old = get_setting("stuck_minutes", "10")
    old_sl = get_setting("service_level_seconds", "20")
    set_setting("stuck_minutes", body.stuck_minutes, ctx["user"])
    set_setting("service_level_seconds", body.service_level_seconds, ctx["user"])
    log_change(ctx["user"], "owner", "set_stuck_minutes", "realtime",
               old=old, new=body.stuck_minutes, request=request)
    if str(old_sl) != str(body.service_level_seconds):
        log_change(ctx["user"], "owner", "set_service_level", "realtime",
                   old=old_sl, new=body.service_level_seconds, request=request)
    return {"ok": True, "stuck_minutes": body.stuck_minutes,
            "service_level_seconds": body.service_level_seconds}


@app.get("/api/owner/change-log")
def owner_change_log(ctx: dict = Depends(require_ctx), area: str = "",
                     page: int = 1, page_size: int = 50, user: str = "", client: str = "",
                     action: str = "", date_from: str = "", date_to: str = "", q: str = ""):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Owner only")
    page = max(1, int(page))
    page_size = min(200, max(1, int(page_size)))
    offset = (page - 1) * page_size
    conds, params = [], []
    if area:
        conds.append("area=%s"); params.append(area)
    if user:
        conds.append("panel_user=%s"); params.append(user)
    if action:
        conds.append("action=%s"); params.append(action)
    if date_from and _san_date(date_from, ""):
        conds.append("changed_at >= %s"); params.append(date_from)
    if date_to and _san_date(date_to, ""):
        conds.append("changed_at < %s + INTERVAL 1 DAY"); params.append(date_to)
    if client:
        c2 = get_conn()
        try:
            with c2.cursor() as cur:
                cur.execute("SELECT user FROM vicidial_users WHERE user_group=%s", (client,))
                members = [r["user"] for r in cur.fetchall()]
        finally:
            c2.close()
        camps = sorted(group_campaigns(client) or [])
        alt = ["target LIKE %s"]; params_c = [f"%{client}%"]
        if members:
            alt.append("panel_user IN (" + ",".join(["%s"] * len(members)) + ")"); params_c += members
        for cid in camps:
            alt.append("target LIKE %s"); params_c.append(f"%{cid}%")
        conds.append("(" + " OR ".join(alt) + ")"); params += params_c
    if q:
        conds.append("(target LIKE %s OR old_value LIKE %s OR new_value LIKE %s OR panel_user LIKE %s OR client_ip LIKE %s)")
        params += [f"%{q}%"] * 5
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM change_log" + where, params)
            total = int(cur.fetchone()["c"])
            cur.execute(
                "SELECT changed_at, panel_user, area, action, target, old_value, "
                "new_value, client_ip FROM change_log" + where +
                " ORDER BY id DESC LIMIT %s OFFSET %s", params + [page_size, offset])
            rows = cur.fetchall()
    finally:
        conn.close()
    for r in rows:
        r["changed_at"] = r["changed_at"].isoformat(sep=" ") if r["changed_at"] else None
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT area FROM change_log ORDER BY area")
            areas = [r["area"] for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT action FROM change_log ORDER BY action")
            actions = [r["action"] for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT panel_user FROM change_log ORDER BY panel_user")
            users = [r["panel_user"] for r in cur.fetchall()]
    finally:
        conn.close()
    return {"total": total, "page": page, "page_size": page_size, "rows": rows,
            "filters": {"areas": areas, "actions": actions, "users": users, "clients": registered_client_groups()}}


# ---------------------------------------------------------------------------
# Leads: lists overview, CSV preview, import (add_lead API / batch fallback)
# ---------------------------------------------------------------------------

def norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").strip().lower())


def clean_phone(raw: str) -> str:
    """Return digits-only phone, or '' if it fails basic validation (7-15)."""
    digits = re.sub(r"\D", "", raw or "")
    if 7 <= len(digits) <= 15:
        return digits
    return ""


def visible_lists(ctx: dict):
    """Lists whose campaign the user may see, with counts and hopper warning."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT list_id, list_name, campaign_id, active, list_lastcalldate "
                "FROM vicidial_lists ORDER BY list_id"
            )
            _arch_l = archived_ids("list")
            lists = [l for l in cur.fetchall()
                     if can_see_campaign(ctx, l["campaign_id"])
                     and (ctx["role"] == "owner" or str(l["list_id"]) not in _arch_l)]
            ids = [l["list_id"] for l in lists]
            counts = {}
            if ids:
                placeholders = ",".join(["%s"] * len(ids))
                cur.execute(
                    "SELECT list_id, COUNT(*) AS total, "
                    "SUM(status='NEW') AS new_cnt "
                    "FROM vicidial_list WHERE list_id IN (" + placeholders + ") "
                    "GROUP BY list_id", ids,
                )
                counts = {r["list_id"]: r for r in cur.fetchall()}
            cur.execute(
                "SELECT campaign_id, COUNT(*) AS cnt FROM vicidial_hopper "
                "GROUP BY campaign_id"
            )
            hopper = {r["campaign_id"]: int(r["cnt"]) for r in cur.fetchall()}
            cur.execute("SELECT campaign_id, active, campaign_name FROM vicidial_campaigns")
            crows = cur.fetchall()
            camp_active = {r["campaign_id"]: r["active"] for r in crows}
            camp_name = {r["campaign_id"]: r["campaign_name"] for r in crows}
    finally:
        conn.close()

    out = []
    for l in lists:
        cnt = counts.get(l["list_id"], {})
        total = int(cnt.get("total") or 0)
        new_cnt = int(cnt.get("new_cnt") or 0)
        hop = hopper.get(l["campaign_id"], 0)
        # a list whose campaign no longer exists (orphan). Only owners ever reach
        # this: clients are filtered out above by can_see_campaign.
        campaign_missing = l["campaign_id"] not in camp_active
        warn = None
        if campaign_missing:
            warn = f"Campaign {l['campaign_id']} does not exist"
        elif hop == 0:
            reasons = []
            if camp_active.get(l["campaign_id"]) != "Y":
                reasons.append("campaign is off")
            if l["active"] != "Y":
                reasons.append("list is off")
            if new_cnt == 0:
                reasons.append("no new leads")
            warn = "Nothing queued to dial (hopper empty)" + (": " + ", ".join(reasons) if reasons else "")
        lcd = l.get("list_lastcalldate")
        # treat VICIdial's zero/epoch placeholder as "never called"
        last_call = (lcd.isoformat(sep=" ")
                     if lcd and getattr(lcd, "year", 0) > 1970 else None)
        out.append({
            "list_id": l["list_id"], "list_name": l["list_name"],
            "campaign_id": l["campaign_id"],
            "campaign_name": camp_name.get(l["campaign_id"], l["campaign_id"]),
            "active": l["active"],
            "total_leads": total, "new_leads": new_cnt,
            "hopper_count": hop, "last_call_date": last_call,
            "campaign_missing": campaign_missing, "warning": warn,
            "archived": str(l["list_id"]) in _arch_l,
        })
    return out


def get_list(list_id: str):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT list_id, list_name, campaign_id, active "
                "FROM vicidial_lists WHERE list_id=%s", (list_id,),
            )
            return cur.fetchone()
    finally:
        conn.close()


@app.get("/api/lists")
def api_lists(ctx: dict = Depends(require_ctx)):
    return visible_lists(ctx)


@app.get("/api/leads/search")
def leads_search(ctx: dict = Depends(require_ctx), q: str = "", limit: int = 50):
    """Search leads by phone or name, only within the user's visible lists."""
    q = (q or "").strip()
    if len(q) < 2:
        raise HTTPException(status_code=400, detail="Enter at least 2 characters to search")
    limit = min(200, max(1, int(limit)))
    cf, cp = campaign_sql(ctx, "vls.campaign_id")
    digits = re.sub(r"\D", "", q)
    conds, params = [], []
    if digits:
        conds.append("vl.phone_number LIKE %s"); params.append(digits + "%")
    conds.append("vl.first_name LIKE %s"); params.append("%" + q + "%")
    conds.append("vl.last_name LIKE %s"); params.append("%" + q + "%")
    where = "(" + " OR ".join(conds) + ")"
    sql = ("SELECT vl.lead_id, vl.list_id, vls.campaign_id, vl.phone_number, "
           "vl.first_name, vl.last_name, vl.status, vl.called_count, "
           "vl.last_local_call_time FROM vicidial_list vl "
           "JOIN vicidial_lists vls ON vl.list_id = vls.list_id "
           "WHERE " + where + cf + " ORDER BY vl.lead_id DESC LIMIT %s")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params + cp + [limit])
            rows = cur.fetchall()
            cur.execute("SELECT status, status_name FROM vicidial_statuses")
            snames = {r["status"]: r["status_name"] for r in cur.fetchall()}
            cur.execute("SELECT campaign_id, campaign_name FROM vicidial_campaigns")
            cnames = {r["campaign_id"]: r["campaign_name"] for r in cur.fetchall()}
    finally:
        conn.close()
    for r in rows:
        r["status_name"] = snames.get(r["status"], r["status"])
        r["campaign_name"] = cnames.get(r["campaign_id"], r["campaign_id"])
        lt = r.get("last_local_call_time")
        r["last_local_call_time"] = (lt.isoformat(sep=" ")
                                     if lt and getattr(lt, "year", 0) > 1970 else None)
    return {"query": q, "count": len(rows), "rows": rows}


@app.get("/api/leads/{lead_id}/history")
def lead_history(lead_id: int, ctx: dict = Depends(require_ctx)):
    """Call history (outbound + inbound) for one lead the user may see."""
    authorize_lead(ctx, lead_id)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 'OUT' AS src, uniqueid, campaign_id, call_date, "
                "length_in_sec, status, user FROM vicidial_log WHERE lead_id=%s "
                "UNION ALL "
                "SELECT 'IN' AS src, uniqueid, campaign_id, call_date, "
                "length_in_sec, status, user FROM vicidial_closer_log WHERE lead_id=%s "
                "ORDER BY call_date DESC LIMIT 500", (lead_id, lead_id))
            rows = cur.fetchall()
            cur.execute("SELECT status, status_name FROM vicidial_statuses")
            snames = {r["status"]: r["status_name"] for r in cur.fetchall()}
    finally:
        conn.close()
    for r in rows:
        r["status_name"] = snames.get(r["status"], r["status"])
        r["call_date"] = r["call_date"].isoformat(sep=" ") if r["call_date"] else None
    return {"lead_id": lead_id, "count": len(rows), "rows": rows}


def parse_csv(raw: bytes):
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    rows = list(reader)
    return headers, rows


def suggest_mapping(headers):
    mapping = {}
    for h in headers:
        tgt = HEADER_ALIASES.get(norm_header(h))
        if tgt and tgt not in mapping.values():
            mapping[h] = tgt
    return mapping


@app.post("/api/leads/preview")
async def leads_preview(file: UploadFile = File(...),
                        ctx: dict = Depends(require_ctx)):
    raw = await file.read()
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 50 MB)")
    headers, rows = parse_csv(raw)
    if not headers:
        raise HTTPException(status_code=400, detail="Could not read CSV headers")
    return {
        "headers": headers,
        "total_rows": len(rows),
        "sample": rows[:10],
        "suggested_mapping": suggest_mapping(headers),
        "lead_fields": LEAD_FIELDS,
        "batch_threshold": BATCH_THRESHOLD,
    }


def vici_api(function, extra):
    """Call the VICIdial Non-Agent API as the api-only panel_api user."""
    data = {"source": "panel", "user": PANEL_API_USER, "pass": PANEL_API_PASS,
            "function": function}
    data.update({k: v for k, v in extra.items() if v not in (None, "")})
    enc = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(VICI_API_URL, data=enc)
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 (fixed localhost URL)
        return r.read().decode(errors="replace").strip()


def vici_add_lead(list_id, fields, duplicate_check, dnc_check="Y",
                  campaign_dnc_check="N", campaign_id=None):
    # dnc_check=Y screens the global DNC; campaign_dnc_check=Y screens the
    # campaign DNC. The campaign DNC check is only honoured when campaign_id is
    # sent, so pass it whenever campaign_dnc_check is on.
    extra = {"list_id": list_id, "duplicate_check": duplicate_check,
             "dnc_check": dnc_check, "campaign_dnc_check": campaign_dnc_check}
    if campaign_id:
        extra["campaign_id"] = campaign_id
    extra.update(fields)
    return vici_api("add_lead", extra)


def campaign_dnc_flags(campaign_id):
    """(use_internal_dnc, use_campaign_dnc) for a campaign ('Y'/'N'/'AREACODE')."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT use_internal_dnc, use_campaign_dnc "
                        "FROM vicidial_campaigns WHERE campaign_id=%s", (campaign_id,))
            r = cur.fetchone()
    finally:
        conn.close()
    if not r:
        return ("Y", "N")
    return (r["use_internal_dnc"] or "Y", r["use_campaign_dnc"] or "N")


def dnc_matches(phone, campaign_id, check_campaign):
    """True if phone is on the global DNC (or the campaign DNC when asked)."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vicidial_dnc WHERE phone_number=%s LIMIT 1", (phone,))
            if cur.fetchone():
                return True
            if check_campaign and campaign_id:
                cur.execute("SELECT 1 FROM vicidial_campaign_dnc "
                            "WHERE phone_number=%s AND campaign_id=%s LIMIT 1",
                            (phone, campaign_id))
                if cur.fetchone():
                    return True
    finally:
        conn.close()
    return False


def batch_insert(list_id, mapped_rows, campaign_id=None, check_campaign_dnc=False):
    """Direct INSERT into vicidial_list (used only above BATCH_THRESHOLD).

    Runs the same checks as the API path: phone format (done by caller),
    duplicates in file (done by caller), duplicates already in the list, and
    DNC screening (global vicidial_dnc + campaign vicidial_campaign_dnc).
    Returns (added, dups, dnc_skipped) where dnc_skipped is the list of
    mapped rows rejected because the number is on a DNC list.
    """
    conn = get_conn()
    existing = set()
    dnc_global = set()
    dnc_camp = set()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT phone_number FROM vicidial_list WHERE list_id=%s",
                (list_id,),
            )
            existing = {r["phone_number"] for r in cur.fetchall()}
            cur.execute("SELECT phone_number FROM vicidial_dnc")
            dnc_global = {r["phone_number"] for r in cur.fetchall()}
            if check_campaign_dnc and campaign_id:
                cur.execute("SELECT phone_number FROM vicidial_campaign_dnc "
                            "WHERE campaign_id=%s", (campaign_id,))
                dnc_camp = {r["phone_number"] for r in cur.fetchall()}
    finally:
        conn.close()

    to_insert, dups, dnc_skipped = [], 0, []
    cols = ["list_id", "phone_number", "first_name", "last_name", "title",
            "address1", "address2", "city", "state", "postal_code", "email",
            "alt_phone", "vendor_lead_code", "comments"]
    for m in mapped_rows:
        if m["phone_number"] in dnc_global or m["phone_number"] in dnc_camp:
            dnc_skipped.append(m)
            continue
        if m["phone_number"] in existing:
            dups += 1
            continue
        existing.add(m["phone_number"])
        to_insert.append(tuple(m.get(c, "") if c != "list_id" else list_id
                               for c in cols))
    added = 0
    if to_insert:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                sql = ("INSERT INTO vicidial_list (" + ",".join(cols) + ", "
                       "status, source_id, entry_date, gmt_offset_now, called_count) "
                       "VALUES (" + ",".join(["%s"] * len(cols)) +
                       ", 'NEW', 'panel-batch', NOW(), 0, 0)")
                for i in range(0, len(to_insert), 1000):
                    chunk = to_insert[i:i + 1000]
                    cur.executemany(sql, chunk)
                    added += len(chunk)
        finally:
            conn.close()
    return added, dups, dnc_skipped


@app.post("/api/leads/import")
async def leads_import(request: Request,
                       file: UploadFile = File(...),
                       list_id: str = Form(...),
                       mapping: str = Form(...),
                       duplicate_check: str = Form("DUPLIST"),
                       ctx: dict = Depends(require_ctx)):
    list_id = re.sub(r"\D", "", list_id)
    lst = get_list(list_id)
    if not lst:
        raise HTTPException(status_code=404, detail="List not found")
    if not can_see_campaign(ctx, lst["campaign_id"]):
        raise HTTPException(status_code=403, detail="List not allowed for your account")
    try:
        colmap = json.loads(mapping)  # {csv_header: lead_field}
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid mapping")
    phone_src = [h for h, f in colmap.items() if f == "phone_number"]
    if not phone_src:
        raise HTTPException(status_code=400, detail="You must map a phone number column")
    phone_src = phone_src[0]

    raw = await file.read()
    headers, rows = parse_csv(raw)
    total = len(rows)

    mapped_valid, bad_rows = [], []
    seen = set()
    for idx, row in enumerate(rows, start=2):  # row 1 is the header
        phone = clean_phone(row.get(phone_src, ""))
        if not phone:
            bad_rows.append((idx, row, "invalid phone number"))
            continue
        if phone in seen:
            bad_rows.append((idx, row, "duplicate phone in file"))
            continue
        seen.add(phone)
        m = {"phone_number": phone}
        for h, f in colmap.items():
            if f != "phone_number" and f in LEAD_FIELDS:
                m[f] = (row.get(h) or "").strip()
        m["_src_idx"] = idx
        m["_row"] = row
        mapped_valid.append(m)

    # DNC screening: always screen global DNC; screen campaign DNC when the
    # campaign uses it.
    use_internal, use_camp = campaign_dnc_flags(lst["campaign_id"])
    camp_dnc = "Y" if str(use_camp).upper().startswith("Y") else "N"

    added = duplicates = errored = 0
    use_batch = total > BATCH_THRESHOLD
    if use_batch:
        if not BATCH_IMPORTS_ENABLED:
            raise HTTPException(status_code=400, detail=(
                f"Large imports are temporarily disabled (over {BATCH_THRESHOLD} "
                "rows). Please split the file into smaller files."))
        added, duplicates, dnc_skipped = batch_insert(
            list_id, mapped_valid, campaign_id=lst["campaign_id"],
            check_campaign_dnc=(camp_dnc == "Y"))
        for m in dnc_skipped:
            bad_rows.append((m["_src_idx"], m["_row"], "DNC"))
    else:
        for m in mapped_valid:
            fields = {k: v for k, v in m.items() if k in LEAD_FIELDS}
            try:
                out = vici_add_lead(list_id, fields, duplicate_check,
                                    dnc_check="Y", campaign_dnc_check=camp_dnc,
                                    campaign_id=lst["campaign_id"])
            except Exception as e:
                errored += 1
                bad_rows.append((m["_src_idx"], m["_row"], f"API error: {e}"))
                continue
            if out.startswith("SUCCESS"):
                added += 1
            elif "DUPLICATE" in out.upper():
                duplicates += 1
            elif "DNC" in out.upper():
                bad_rows.append((m["_src_idx"], m["_row"], "DNC"))
            else:
                errored += 1
                reason = out.split(":", 1)[-1].strip()[:120] or "rejected"
                bad_rows.append((m["_src_idx"], m["_row"], reason))

    # within-file duplicates already counted in bad_rows; fold into the count
    file_dups = sum(1 for b in bad_rows if b[2] == "duplicate phone in file")
    duplicates += file_dups
    bad_rows = [b for b in bad_rows if b[2] != "duplicate phone in file"]

    token = None
    if bad_rows:
        token = uuid.uuid4().hex
        path = os.path.join(BADROWS_DIR, token + ".csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["_row_number", "_reason"] + (headers or []))
            for (idx, row, reason) in bad_rows:
                w.writerow([idx, reason] + [row.get(h, "") for h in (headers or [])])

    log_change(ctx["user"], "leads", "import", f"list={list_id}",
               new=f"added={added} duplicates={duplicates} bad={len(bad_rows)} of {total}", request=request)
    return {
        "list_id": list_id, "total_rows": total,
        "added": added, "duplicates": duplicates,
        "bad_rows": len(bad_rows),
        "method": "batch" if use_batch else "api",
        "batch_used": use_batch,
        "batch_threshold": BATCH_THRESHOLD,
        "bad_rows_token": token,
    }


class SingleLeadIn(BaseModel):
    list_id: str
    duplicate_check: str = "DUPLIST"
    fields: dict = {}


@app.post("/api/leads/add")
def leads_add_one(body: SingleLeadIn, request: Request, ctx: dict = Depends(require_ctx)):
    """Add one lead by hand, with the same checks as a CSV import row."""
    list_id = re.sub(r"\D", "", body.list_id)
    lst = get_list(list_id)
    if not lst:
        raise HTTPException(status_code=404, detail="List not found")
    if not can_see_campaign(ctx, lst["campaign_id"]):
        raise HTTPException(status_code=403, detail="List not allowed for your account")
    phone = clean_phone(str(body.fields.get("phone_number", "")))
    if not phone:
        raise HTTPException(status_code=400, detail="Enter a valid phone number (7-15 digits)")
    fields = {"phone_number": phone}
    for k, v in body.fields.items():
        if k != "phone_number" and k in LEAD_FIELDS:
            fields[k] = str(v or "").strip()
    dup = body.duplicate_check if body.duplicate_check in ("DUPLIST", "DUPCAMP", "DUPLALL") else "DUPLIST"
    _ui, use_camp = campaign_dnc_flags(lst["campaign_id"])
    camp_dnc = "Y" if str(use_camp).upper().startswith("Y") else "N"
    try:
        out = vici_add_lead(list_id, fields, dup, dnc_check="Y",
                            campaign_dnc_check=camp_dnc, campaign_id=lst["campaign_id"])
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Dialer API error: {e}")
    if out.startswith("SUCCESS"):
        log_change(ctx["user"], "leads", "add_one", f"list={list_id}",
                   new=f"phone={phone}", request=request)
        return {"ok": True, "result": "added", "detail": out[:160]}
    if "DUPLICATE" in out.upper():
        return {"ok": False, "result": "duplicate", "detail": out[:160]}
    reason = out.split(":", 1)[-1].strip()[:160] or "rejected"
    # a DNC rejection (once DNC screening is on) surfaces here too
    raise HTTPException(status_code=400, detail=reason)


@app.get("/api/leads/badrows/{token}")
def leads_badrows(token: str, ctx: dict = Depends(require_ctx)):
    token = re.sub(r"[^0-9a-f]", "", token)
    path = os.path.join(BADROWS_DIR, token + ".csv")
    if not token or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type="text/csv",
                        filename="bad_rows.csv")


# ---------------------------------------------------------------------------
# Do-Not-Call (DNC): global (owner only) and campaign-level (client, own only)
# ---------------------------------------------------------------------------
class DncIn(BaseModel):
    scope: str = "campaign"      # "global" or "campaign"
    campaign_id: str = ""
    phone: str = ""


def _dnc_check_access(ctx, scope, campaign_id):
    if scope == "global":
        if ctx["role"] != "owner":
            raise HTTPException(status_code=403,
                                detail="Only the owner can manage the global DNC list")
        return
    if not campaign_id:
        raise HTTPException(status_code=400, detail="campaign_id is required for campaign DNC")
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="Not allowed for your account")


def _dnc_audit(phone, campaign_id, action, user):
    try:
        conn = get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO vicidial_dnc_log (phone_number, campaign_id, action, "
                "action_date, user) VALUES (%s,%s,%s,NOW(),%s)",
                (phone, campaign_id or "", action, (user or "")[:20]))
        conn.close()
    except Exception:
        pass


@app.get("/api/dnc")
def dnc_list(ctx: dict = Depends(require_ctx), scope: str = "campaign",
             campaign_id: str = "", q: str = "", limit: int = 200):
    limit = min(1000, max(1, int(limit)))
    digits = re.sub(r"\D", "", q)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if scope == "global":
                if ctx["role"] != "owner":
                    raise HTTPException(status_code=403,
                                        detail="Only the owner can view the global DNC list")
                if digits:
                    cur.execute("SELECT phone_number FROM vicidial_dnc WHERE phone_number "
                                "LIKE %s ORDER BY phone_number LIMIT %s", (digits + "%", limit))
                else:
                    cur.execute("SELECT phone_number FROM vicidial_dnc "
                                "ORDER BY phone_number LIMIT %s", (limit,))
                rows = [{"phone_number": r["phone_number"], "campaign_id": None}
                        for r in cur.fetchall()]
            else:
                _dnc_check_access(ctx, "campaign", campaign_id)
                if digits:
                    cur.execute("SELECT phone_number, campaign_id FROM vicidial_campaign_dnc "
                                "WHERE campaign_id=%s AND phone_number LIKE %s "
                                "ORDER BY phone_number LIMIT %s", (campaign_id, digits + "%", limit))
                else:
                    cur.execute("SELECT phone_number, campaign_id FROM vicidial_campaign_dnc "
                                "WHERE campaign_id=%s ORDER BY phone_number LIMIT %s",
                                (campaign_id, limit))
                rows = cur.fetchall()
    finally:
        conn.close()
    return {"scope": scope, "campaign_id": campaign_id or None,
            "count": len(rows), "rows": rows}


@app.post("/api/dnc")
def dnc_add(body: DncIn, request: Request, ctx: dict = Depends(require_ctx)):
    _dnc_check_access(ctx, body.scope, body.campaign_id)
    phone = clean_phone(body.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Enter a valid phone number (7-15 digits)")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if body.scope == "global":
                cur.execute("INSERT IGNORE INTO vicidial_dnc (phone_number) VALUES (%s)", (phone,))
            else:
                cur.execute("INSERT IGNORE INTO vicidial_campaign_dnc (phone_number, campaign_id) "
                            "VALUES (%s,%s)", (phone, body.campaign_id))
        conn.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not add to DNC: {e}")
    tgt = "global" if body.scope == "global" else body.campaign_id
    _dnc_audit(phone, "" if body.scope == "global" else body.campaign_id, "add", ctx["user"])
    log_change(ctx["user"], "dnc", "add", tgt, new=phone, request=request)
    return {"ok": True}


@app.post("/api/dnc/remove")
def dnc_remove(body: DncIn, request: Request, ctx: dict = Depends(require_ctx)):
    _dnc_check_access(ctx, body.scope, body.campaign_id)
    phone = clean_phone(body.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Enter a valid phone number")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if body.scope == "global":
                cur.execute("DELETE FROM vicidial_dnc WHERE phone_number=%s", (phone,))
            else:
                cur.execute("DELETE FROM vicidial_campaign_dnc WHERE phone_number=%s "
                            "AND campaign_id=%s", (phone, body.campaign_id))
        conn.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not remove from DNC: {e}")
    tgt = "global" if body.scope == "global" else body.campaign_id
    _dnc_audit(phone, "" if body.scope == "global" else body.campaign_id, "delete", ctx["user"])
    log_change(ctx["user"], "dnc", "remove", tgt, old=phone, request=request)
    return {"ok": True}


@app.post("/api/dnc/upload")
async def dnc_upload(request: Request, file: UploadFile = File(...),
                     scope: str = Form("campaign"), campaign_id: str = Form(""),
                     ctx: dict = Depends(require_ctx)):
    _dnc_check_access(ctx, scope, campaign_id)
    raw = await file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 20 MB)")
    headers, rows = parse_csv(raw)
    phcol = None
    for h in (headers or []):
        if HEADER_ALIASES.get(norm_header(h)) == "phone_number":
            phcol = h
            break
    if phcol is None and headers:
        phcol = headers[0]
    seen, to_add = set(), []
    for row in rows:
        ph = clean_phone(row.get(phcol, "")) if phcol else ""
        if not ph or ph in seen:
            continue
        seen.add(ph)
        to_add.append(ph)
    added = 0
    if to_add:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                if scope == "global":
                    cur.executemany("INSERT IGNORE INTO vicidial_dnc (phone_number) VALUES (%s)",
                                    [(p,) for p in to_add])
                else:
                    cur.executemany("INSERT IGNORE INTO vicidial_campaign_dnc "
                                    "(phone_number, campaign_id) VALUES (%s,%s)",
                                    [(p, campaign_id) for p in to_add])
                added = cur.rowcount
        finally:
            conn.close()
    tgt = "global" if scope == "global" else campaign_id
    log_change(ctx["user"], "dnc", "upload", tgt, new=f"{added} numbers", request=request)
    return {"ok": True, "added": added, "total_rows": len(rows),
            "skipped_or_duplicate": len(rows) - added}


# ---------------------------------------------------------------------------
# Remote agents (bots) — read-only.  NOTE: column names assume the standard
# VICIdial vicidial_remote_agents schema (user_start, number_of_lines,
# campaign_id, status, closer_campaigns). VERIFY on deploy and adjust if the
# installed schema differs. The 7-day chart is per campaign (calls on the
# agent's campaign), since remote-agent call attribution is campaign-based.
# ---------------------------------------------------------------------------
@app.get("/api/remote_agents")
def remote_agents(ctx: dict = Depends(require_ctx)):
    from datetime import date, timedelta
    cf, cp = campaign_sql(ctx, "campaign_id")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT remote_agent_id, user_start, number_of_lines, campaign_id, status, "
                "closer_campaigns FROM vicidial_remote_agents WHERE 1=1" + cf +
                " ORDER BY user_start", cp)
            agents = cur.fetchall()
            cur.execute("SELECT campaign_id, campaign_name FROM vicidial_campaigns")
            cnames = {r["campaign_id"]: r["campaign_name"] for r in cur.fetchall()}
            camps = list({a["campaign_id"] for a in agents if a["campaign_id"]})
            series = {}
            if camps:
                ph = ",".join(["%s"] * len(camps))
                cur.execute(
                    "SELECT campaign_id, DATE(call_date) d, COUNT(*) c FROM ("
                    "SELECT campaign_id, call_date FROM vicidial_log "
                    "WHERE call_date >= CURDATE() - INTERVAL 6 DAY AND campaign_id IN (" + ph + ") "
                    "UNION ALL "
                    "SELECT campaign_id, call_date FROM vicidial_closer_log "
                    "WHERE call_date >= CURDATE() - INTERVAL 6 DAY AND campaign_id IN (" + ph + ") "
                    ") t GROUP BY campaign_id, DATE(call_date)", camps + camps)
                for r in cur.fetchall():
                    series.setdefault(r["campaign_id"], {})[r["d"].isoformat()] = int(r["c"])
    finally:
        conn.close()
    days = [(date.today() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    out = []
    for a in agents:
        cs = series.get(a["campaign_id"], {})
        out.append({
            "id": a["remote_agent_id"],
            "user": a["user_start"],
            "lines": a["number_of_lines"],
            "status": a["status"],
            "campaign_id": a["campaign_id"],
            "campaign_name": cnames.get(a["campaign_id"], a["campaign_id"]),
            "in_groups": a.get("closer_campaigns") or "",
            "chart": [{"date": d, "calls": cs.get(d, 0)} for d in days],
        })
    owner = ctx["role"] == "owner"
    cl = {} if owner else client_limits(ctx["user_group"])
    lim = None if owner else cl.get("max_bot_lines")
    can_toggle = owner or bool(cl.get("allow_bot_toggle"))
    can_lines = owner or lim is not None
    note = None
    if not owner:
        if not out:
            note = "No bot is assigned to your campaigns yet. Your account manager assigns bots."
        elif not can_toggle and not can_lines:
            note = "Your account manager has not allowed bot changes for your account yet (bot on/off and line changes are off)."
        elif not can_toggle:
            note = f"You can change bot lines (up to {lim} in total). Turning bots on/off is not allowed for your account."
        elif not can_lines:
            note = "You can turn bots on and off. Changing the number of lines is not allowed for your account."
    return {"count": len(out), "days": days, "agents": out, "max_bot_lines": lim,
            "can_change": can_toggle or can_lines, "can_toggle": can_toggle, "can_change_lines": can_lines, "note": note}


# ---------------------------------------------------------------------------
# B2: list on/off, lead edit, campaign card
# ---------------------------------------------------------------------------
class ListActiveIn(BaseModel):
    active: str  # "Y" or "N"


@app.post("/api/lists/{list_id}/active")
def set_list_active(list_id: str, body: ListActiveIn, request: Request,
                    ctx: dict = Depends(require_ctx)):
    list_id = re.sub(r"\D", "", list_id)
    lst = get_list(list_id)
    if not lst:
        raise HTTPException(status_code=404, detail="This list was not found.")
    if not can_see_campaign(ctx, lst["campaign_id"]):
        raise HTTPException(status_code=403, detail="This list is not part of your account.")
    new = (body.active or "").upper()
    if new not in ("Y", "N"):
        raise HTTPException(status_code=400, detail="Choose on or off.")
    if ctx["role"] != "owner" and all_campaign_settings().get(lst["campaign_id"], {}).get("locked"):
        raise HTTPException(status_code=403,
                            detail="This campaign is locked by the owner, so its lists cannot be changed.")
    if ctx["role"] != "owner" and (str(lst["list_id"]) in archived_ids("list") or lst["campaign_id"] in archived_ids("campaign")):
        raise HTTPException(status_code=403, detail="This list is archived. Ask your account manager to restore it.")
    old = lst["active"]
    if old != new:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_lists SET active=%s WHERE list_id=%s", (new, list_id))
        finally:
            conn.close()
        log_change(ctx["user"], "lists", "toggle", f"list={list_id}", old=old, new=new, request=request)
    return {"list_id": int(list_id), "active": new, "old": old, "changed": old != new}


LEAD_EDIT_LIMITS = {"first_name": 30, "last_name": 30}


def lead_row(lead_id: int):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT lead_id, list_id, phone_number, first_name, last_name, status "
                        "FROM vicidial_list WHERE lead_id=%s", (lead_id,))
            return cur.fetchone()
    finally:
        conn.close()


def lead_statuses(campaign_id: str):
    """Statuses a lead may be set to: system + this campaign's selectable statuses."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, status_name FROM vicidial_statuses WHERE selectable='Y' "
                        "UNION SELECT status, status_name FROM vicidial_campaign_statuses "
                        "WHERE campaign_id=%s AND selectable='Y' ORDER BY status", (campaign_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    # NEW is not selectable in VICIdial but is the normal "call again" state
    if not any(r["status"] == "NEW" for r in rows):
        rows.insert(0, {"status": "NEW", "status_name": "New lead (call again)"})
    return rows


def _lead_for_ctx(lead_id: int, ctx: dict):
    lead = lead_row(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="This lead was not found.")
    lst = get_list(str(lead["list_id"]))
    if not lst or not can_see_campaign(ctx, lst["campaign_id"]):
        raise HTTPException(status_code=403, detail="This lead is not part of your account.")
    return lead, lst


@app.get("/api/leads/{lead_id}")
def lead_get(lead_id: int, ctx: dict = Depends(require_ctx)):
    lead, lst = _lead_for_ctx(lead_id, ctx)
    return {**lead, "campaign_id": lst["campaign_id"], "statuses": lead_statuses(lst["campaign_id"])}


class LeadEditIn(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    phone_number: str | None = None
    status: str | None = None


@app.put("/api/leads/{lead_id}")
def lead_edit(lead_id: int, body: LeadEditIn, request: Request, ctx: dict = Depends(require_ctx)):
    """Edit name, phone or status with the same checks as adding a lead."""
    lead, lst = _lead_for_ctx(lead_id, ctx)
    changes = {}
    for k, lim in LEAD_EDIT_LIMITS.items():
        v = getattr(body, k)
        if v is not None:
            v = v.strip()
            if len(v) > lim:
                raise HTTPException(status_code=400, detail=f"{k.replace('_', ' ').capitalize()} can be at most {lim} letters.")
            if v != (lead.get(k) or ""):
                changes[k] = v
    if body.phone_number is not None:
        phone = clean_phone(body.phone_number)
        if not phone:
            raise HTTPException(status_code=400, detail="Enter a valid phone number (7-15 digits).")
        if phone != lead["phone_number"]:
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM vicidial_list WHERE list_id=%s AND phone_number=%s "
                                "AND lead_id<>%s LIMIT 1", (lead["list_id"], phone, lead_id))
                    dup = cur.fetchone()
            finally:
                conn.close()
            if dup:
                raise HTTPException(status_code=409, detail="This phone number is already in this list.")
            _ui, use_camp = campaign_dnc_flags(lst["campaign_id"])
            if dnc_matches(phone, lst["campaign_id"], str(use_camp).upper().startswith("Y")):
                raise HTTPException(status_code=400, detail="This number is on the Do Not Call list.")
            changes["phone_number"] = phone
    if body.status is not None:
        st = body.status.strip().upper()
        if st != lead["status"]:
            if st not in {r["status"] for r in lead_statuses(lst["campaign_id"])}:
                raise HTTPException(status_code=400, detail="Choose a status from the list.")
            changes["status"] = st
    if not changes:
        return {"ok": True, "changed": False, "lead": lead}
    cols = ", ".join(f"{k}=%s" for k in changes)   # keys come only from the fixed set above
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE vicidial_list SET {cols} WHERE lead_id=%s", (*changes.values(), lead_id))
    finally:
        conn.close()
    log_change(ctx["user"], "leads", "edit", f"lead={lead_id}",
               old=", ".join(f"{k}={lead.get(k)}" for k in changes),
               new=", ".join(f"{k}={v}" for k, v in changes.items()), request=request)
    return {"ok": True, "changed": True, "lead": {**lead, **changes}}


@app.get("/api/campaigns/{campaign_id}/card")
def campaign_card(campaign_id: str, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner" and campaign_id in archived_ids("campaign"):
        raise HTTPException(status_code=404, detail="This campaign is archived.")
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, campaign_name, active FROM vicidial_campaigns "
                        "WHERE campaign_id=%s", (campaign_id,))
            camp = cur.fetchone()
            if not camp:
                raise HTTPException(status_code=404, detail="This campaign was not found.")
            last = None
            for t in ("vicidial_log", "vicidial_closer_log"):
                cur.execute(f"SELECT call_date FROM {t} WHERE campaign_id=%s "
                            "ORDER BY call_date DESC LIMIT 1", (campaign_id,))
                r = cur.fetchone()
                if r and r["call_date"] and (last is None or r["call_date"] > last):
                    last = r["call_date"]
            per_day = {}
            for t in ("vicidial_log", "vicidial_closer_log"):
                cur.execute(f"SELECT DATE(call_date) AS d, COUNT(*) AS c FROM {t} "
                            "WHERE campaign_id=%s AND call_date >= CURDATE() - INTERVAL 6 DAY "
                            "GROUP BY DATE(call_date)", (campaign_id,))
                for r in cur.fetchall():
                    per_day[str(r["d"])] = per_day.get(str(r["d"]), 0) + int(r["c"])
    finally:
        conn.close()
    today = datetime.now().date()
    days = [(today - timedelta(days=i)) for i in range(6, -1, -1)]
    chart = [{"date": str(d), "calls": per_day.get(str(d), 0)} for d in days]
    lists = [{"list_id": l["list_id"], "list_name": l["list_name"], "active": l["active"],
              "total_leads": l["total_leads"], "new_leads": l["new_leads"]}
             for l in visible_lists(ctx) if l["campaign_id"] == campaign_id]
    return {"campaign_id": camp["campaign_id"], "campaign_name": camp["campaign_name"],
            "active": camp["active"],
            "last_call": last.isoformat(sep=" ") if last else None,
            "calls_today": chart[-1]["calls"], "chart": chart, "lists": lists}


# ---------------------------------------------------------------------------
# B3a: calling hours (read-only) and pause reasons
# ---------------------------------------------------------------------------
_DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]


def _hhmm(v):
    v = int(v or 0)
    return f"{v // 100:02d}:{v % 100:02d}"


def _camp_change_allowed(ctx, campaign_id):
    """Client may change settings of a campaign only if it is theirs and not locked."""
    if not campaign_id or not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    if ctx["role"] != "owner" and all_campaign_settings().get(campaign_id, {}).get("locked"):
        raise HTTPException(status_code=403, detail="This campaign is locked by the owner.")
    if ctx["role"] != "owner" and campaign_id in archived_ids("campaign"):
        raise HTTPException(status_code=403, detail="This campaign is archived.")


@app.get("/api/campaigns/{campaign_id}/calling-hours")
def calling_hours(campaign_id: str, ctx: dict = Depends(require_ctx)):
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT local_call_time FROM vicidial_campaigns WHERE campaign_id=%s", (campaign_id,))
            c = cur.fetchone()
            if not c:
                raise HTTPException(status_code=404, detail="This campaign was not found.")
            cur.execute("SELECT * FROM vicidial_call_times WHERE call_time_id=%s", (c["local_call_time"],))
            ct = cur.fetchone()
    finally:
        conn.close()
    if not ct:
        return {"call_time_id": c["local_call_time"], "name": c["local_call_time"], "days": [],
                "note": "Calling hours are not set up for this campaign. Ask your account manager."}
    days = []
    for d in _DAYS:
        start, stop = int(ct.get(f"ct_{d}_start") or 0), int(ct.get(f"ct_{d}_stop") or 0)
        if start == 0 and stop == 0:                   # VICIdial: 0/0 = use the default hours
            start, stop = int(ct["ct_default_start"] or 0), int(ct["ct_default_stop"] or 0)
        if start >= stop:
            text = "No calls"
        elif start == 0 and stop >= 2400:
            text = "All day"
        else:
            text = f"{_hhmm(start)} - {_hhmm(stop)}"
        days.append({"day": d.capitalize(), "start": _hhmm(start), "stop": _hhmm(min(stop, 2400)), "text": text})
    return {"call_time_id": ct["call_time_id"], "name": ct.get("call_time_name") or ct["call_time_id"],
            "days": days,
            "note": "Times are in each customer's own local time. Only the owner can change them."}


class PauseIn(BaseModel):
    campaign_id: str
    pause_code: str = ""
    pause_code_name: str = ""
    billable: str = "NO"


_BILLABLE = {"NO", "YES", "HALF"}


def _pause_rows(where, params):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, pause_code, pause_code_name, billable FROM vicidial_pause_codes "
                        "WHERE " + where + " ORDER BY campaign_id, pause_code", params)
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/api/pause-codes")
def pause_codes(ctx: dict = Depends(require_ctx), campaign: str = ""):
    if campaign:
        if not can_see_campaign(ctx, campaign):
            raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
        return _pause_rows("campaign_id=%s", [campaign])
    cf, cp = campaign_sql(ctx)
    return _pause_rows("1=1" + cf, cp)


def _pause_validate(body: PauseIn, need_code=True):
    code = re.sub(r"[^A-Z0-9]", "", (body.pause_code or "").upper())
    name = (body.pause_code_name or "").strip()
    if need_code and not (1 <= len(code) <= 6):
        raise HTTPException(status_code=400, detail="The short code must be 1-6 letters or digits.")
    if not (1 <= len(name) <= 30):
        raise HTTPException(status_code=400, detail="The reason name must be 1-30 characters.")
    bill = (body.billable or "NO").upper()
    if bill not in _BILLABLE:
        raise HTTPException(status_code=400, detail="Paid time must be No, Yes or Half.")
    return code, name, bill


@app.post("/api/pause-codes")
def pause_add(body: PauseIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, body.campaign_id)
    code, name, bill = _pause_validate(body)
    if _pause_rows("campaign_id=%s AND pause_code=%s", [body.campaign_id, code]):
        raise HTTPException(status_code=409, detail="This campaign already has a pause reason with that code.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO vicidial_pause_codes (pause_code, pause_code_name, billable, campaign_id) "
                        "VALUES (%s,%s,%s,%s)", (code, name, bill, body.campaign_id))
    finally:
        conn.close()
    log_change(ctx["user"], "pause_codes", "add", f"{body.campaign_id}/{code}", new=f"{name} ({bill})", request=request)
    return {"ok": True, "campaign_id": body.campaign_id, "pause_code": code, "pause_code_name": name, "billable": bill}


@app.put("/api/pause-codes/{campaign_id}/{code}")
def pause_edit(campaign_id: str, code: str, body: PauseIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, campaign_id)
    old = _pause_rows("campaign_id=%s AND pause_code=%s", [campaign_id, code])
    if not old:
        raise HTTPException(status_code=404, detail="This pause reason was not found.")
    _c, name, bill = _pause_validate(body, need_code=False)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_pause_codes SET pause_code_name=%s, billable=%s "
                        "WHERE campaign_id=%s AND pause_code=%s", (name, bill, campaign_id, code))
    finally:
        conn.close()
    log_change(ctx["user"], "pause_codes", "edit", f"{campaign_id}/{code}",
               old=f"{old[0]['pause_code_name']} ({old[0]['billable']})", new=f"{name} ({bill})", request=request)
    return {"ok": True}


@app.delete("/api/pause-codes/{campaign_id}/{code}")
def pause_delete(campaign_id: str, code: str, request: Request, ctx: dict = Depends(require_ctx)):
    """Delete in the portal = archive: agents stop seeing it; the owner can restore it."""
    return archive_item(ArchiveIn(kind="pause_code", item_id=f"{campaign_id}/{code}"), request, ctx)



# ---------------------------------------------------------------------------
# B3b: redial ("call again") rules within owner limits, and list reset
# ---------------------------------------------------------------------------
# plain-word rule -> the VICIdial statuses it covers
REDIAL_RULES = [
    ("busy", "Busy", ["B", "AB"]),
    ("no_answer", "No answer", ["NA", "N"]),
    ("machine", "Answering machine", ["A", "AA", "AM", "AL"]),
]
REDIAL_MAX_HOURS = 12          # vicidial_lead_recycle.attempt_delay is a smallint (seconds)
REDIAL_HARD_MAX_ATTEMPTS = 10


def redial_limits(campaign_id):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT redial_min_hours, redial_max_attempts FROM campaign_settings "
                        "WHERE campaign_id=%s", (campaign_id,))
            r = cur.fetchone()
    finally:
        conn.close()
    if not r or r["redial_min_hours"] is None or r["redial_max_attempts"] is None:
        return None
    return {"min_hours": float(r["redial_min_hours"]), "max_attempts": int(r["redial_max_attempts"])}


def _recycle_rows(campaign_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT recycle_id, status, attempt_delay, attempt_maximum, active "
                        "FROM vicidial_lead_recycle WHERE campaign_id=%s", (campaign_id,))
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/api/campaigns/{campaign_id}/redial")
def redial_get(campaign_id: str, ctx: dict = Depends(require_ctx)):
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    lim = redial_limits(campaign_id)
    locked = all_campaign_settings().get(campaign_id, {}).get("locked", False)
    by_status = {r["status"]: r for r in _recycle_rows(campaign_id)}
    rules = []
    for key, label, statuses in REDIAL_RULES:
        r = next((by_status[s] for s in statuses if s in by_status), None)
        rules.append({"key": key, "label": label,
                      "active": bool(r and r["active"] == "Y"),
                      "hours": round(int(r["attempt_delay"]) / 3600, 1) if r else (lim["min_hours"] if lim else 1.0),
                      "attempts": int(r["attempt_maximum"]) if r else 1})
    owner = ctx["role"] == "owner"
    return {"rules": rules, "limits": lim, "editable": owner or (lim is not None and not locked),
            "note": None if owner or lim else "The owner has not turned on call-again rules for this campaign yet."}


class RedialRuleIn(BaseModel):
    key: str
    active: bool = False
    hours: float = 1.0
    attempts: int = 1


class RedialIn(BaseModel):
    rules: list[RedialRuleIn]


@app.put("/api/campaigns/{campaign_id}/redial")
def redial_set(campaign_id: str, body: RedialIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, campaign_id)
    owner = ctx["role"] == "owner"
    lim = redial_limits(campaign_id)
    if not owner and lim is None:
        raise HTTPException(status_code=403, detail="The owner has not turned on call-again rules for this campaign yet.")
    min_h = lim["min_hours"] if (lim and not owner) else 0.1
    max_a = lim["max_attempts"] if (lim and not owner) else REDIAL_HARD_MAX_ATTEMPTS
    known = {k: (label, st) for k, label, st in REDIAL_RULES}
    plan = []
    for r in body.rules:
        if r.key not in known:
            raise HTTPException(status_code=400, detail="Unknown call-again rule.")
        label = known[r.key][0]
        if r.active:
            if not (min_h <= r.hours <= REDIAL_MAX_HOURS):
                raise HTTPException(status_code=400, detail=f"{label}: wait between {min_h:g} and {REDIAL_MAX_HOURS} hours.")
            if not (1 <= r.attempts <= max_a):
                raise HTTPException(status_code=400, detail=f"{label}: call again 1 to {max_a} times.")
        plan.append((r, known[r.key][1]))
    existing = {x["status"]: x for x in _recycle_rows(campaign_id)}
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            for r, statuses in plan:
                delay = int(round(r.hours * 3600))
                for st in statuses:
                    if st in existing:
                        cur.execute("UPDATE vicidial_lead_recycle SET attempt_delay=%s, attempt_maximum=%s, active=%s "
                                    "WHERE recycle_id=%s",
                                    (delay, r.attempts, "Y" if r.active else "N", existing[st]["recycle_id"]))
                    elif r.active:
                        cur.execute("INSERT INTO vicidial_lead_recycle (campaign_id, status, attempt_delay, attempt_maximum, active) "
                                    "VALUES (%s,%s,%s,%s,'Y')", (campaign_id, st, delay, r.attempts))
    finally:
        conn.close()
    log_change(ctx["user"], "redial", "set", campaign_id,
               new="; ".join(f"{r.key}={'on' if r.active else 'off'}/{r.hours:g}h/{r.attempts}x" for r, _ in plan),
               request=request)
    return redial_get(campaign_id, ctx)


class RedialLimitIn(BaseModel):
    campaign_id: str
    min_hours: float | None = None
    max_attempts: int | None = None


@app.put("/api/owner/redial-limits")
def owner_redial_limits(body: RedialLimitIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change this.")
    if (body.min_hours is None) != (body.max_attempts is None):
        raise HTTPException(status_code=400, detail="Set both the shortest wait and the most tries, or neither.")
    if body.min_hours is not None:
        if not (0.1 <= body.min_hours <= REDIAL_MAX_HOURS) or not (1 <= body.max_attempts <= REDIAL_HARD_MAX_ATTEMPTS):
            raise HTTPException(status_code=400, detail=f"Shortest wait 0.1-{REDIAL_MAX_HOURS} hours, most tries 1-{REDIAL_HARD_MAX_ATTEMPTS}.")
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO campaign_settings (campaign_id, redial_min_hours, redial_max_attempts, updated_at, updated_by) "
                        "VALUES (%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE redial_min_hours=VALUES(redial_min_hours), "
                        "redial_max_attempts=VALUES(redial_max_attempts), updated_at=VALUES(updated_at), updated_by=VALUES(updated_by)",
                        (body.campaign_id, body.min_hours, body.max_attempts, datetime.now(), ctx["user"]))
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "redial_limits", body.campaign_id,
               new=f"min_hours={body.min_hours},max_attempts={body.max_attempts}", request=request)
    return {"ok": True, "limits": redial_limits(body.campaign_id)}


def list_resets_per_day():
    try:
        return max(0, int(get_setting("list_resets_per_day", "1")))
    except (TypeError, ValueError):
        return 1


def _resets_today(list_id):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM list_reset_log WHERE list_id=%s AND reset_at >= CURDATE()", (list_id,))
            return int(cur.fetchone()["c"])
    finally:
        conn.close()


@app.post("/api/lists/{list_id}/reset")
def list_reset(list_id: str, request: Request, ctx: dict = Depends(require_ctx)):
    """Make every lead in a list callable again (VICIdial 'reset lead-called-status')."""
    list_id = re.sub(r"\D", "", list_id)
    lst = get_list(list_id)
    if not lst:
        raise HTTPException(status_code=404, detail="This list was not found.")
    _camp_change_allowed(ctx, lst["campaign_id"])
    limit = list_resets_per_day()
    if ctx["role"] != "owner" and _resets_today(list_id) >= limit:
        raise HTTPException(status_code=429, detail=(
            "This list was already reset today. You can reset it again tomorrow." if limit
            else "Resetting lists is turned off. Ask your account manager."))
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            n = cur.execute("UPDATE vicidial_list SET called_since_last_reset='N' WHERE list_id=%s", (list_id,))
    finally:
        conn.close()
    pc = get_conn(database=PANEL_DB)
    try:
        with pc.cursor() as cur:
            cur.execute("INSERT INTO list_reset_log (list_id, reset_at, panel_user) VALUES (%s,%s,%s)",
                        (list_id, datetime.now(), ctx["user"]))
    finally:
        pc.close()
    log_change(ctx["user"], "lists", "reset", f"list={list_id}", new=f"{n} leads callable again", request=request)
    return {"ok": True, "list_id": int(list_id), "leads_reset": n,
            "resets_left_today": None if ctx["role"] == "owner" else max(0, limit - _resets_today(list_id))}



# ---------------------------------------------------------------------------
# B3c: agent stats, time sheet, copy user
# ---------------------------------------------------------------------------
MAX_REPORT_DAYS = 93


def _agent_range(ctx, campaign, date_from, date_to, col="event_time"):
    from datetime import date as _date
    dto = _san_date(date_to, _date.today().isoformat())
    dfrom = _san_date(date_from, (_date.today() - timedelta(days=6)).isoformat())
    d1, d2 = datetime.strptime(dfrom, "%Y-%m-%d"), datetime.strptime(dto, "%Y-%m-%d")
    if d1 > d2:
        raise HTTPException(status_code=400, detail="The start date must be before the end date.")
    if (d2 - d1).days > MAX_REPORT_DAYS:
        raise HTTPException(status_code=400, detail=f"Choose at most {MAX_REPORT_DAYS} days.")
    where = [f"{col} >= %s", f"{col} < %s + INTERVAL 1 DAY"]
    params = [dfrom, dto]
    if campaign:
        if not can_see_campaign(ctx, campaign):
            raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
        where.append("campaign_id = %s"); params.append(campaign)
        return dfrom, dto, " AND ".join(where), params
    cf, cp = campaign_sql(ctx)
    return dfrom, dto, " AND ".join(where) + cf, params + cp


@app.get("/api/reports/agent-stats")
def agent_stats(ctx: dict = Depends(require_ctx), campaign: str = "", date_from: str = "", date_to: str = ""):
    dfrom, dto, w, p = _agent_range(ctx, campaign, date_from, date_to)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user, SUM(lead_id > 0) AS calls, "
                        "COALESCE(SUM(talk_sec),0) - COALESCE(SUM(dead_sec),0) AS talk, "
                        "COALESCE(SUM(pause_sec),0) AS pause, COALESCE(SUM(wait_sec),0) AS wait, "
                        "COALESCE(SUM(dispo_sec),0) AS wrap FROM vicidial_agent_log WHERE " + w +
                        " GROUP BY user", p)
            agents = {r["user"]: {"user": r["user"], "calls": int(r["calls"] or 0), "talk_sec": max(0, int(r["talk"] or 0)),
                                  "pause_sec": int(r["pause"] or 0), "wait_sec": int(r["wait"] or 0),
                                  "wrapup_sec": int(r["wrap"] or 0), "outcomes": {}, "recordings": 0}
                      for r in cur.fetchall()}
            cur.execute("SELECT user, status, COUNT(*) AS c FROM vicidial_agent_log WHERE " + w +
                        " AND lead_id > 0 AND status IS NOT NULL AND status <> '' GROUP BY user, status", p)
            for r in cur.fetchall():
                if r["user"] in agents:
                    agents[r["user"]]["outcomes"][r["status"]] = int(r["c"])
            if agents:
                ph = ",".join(["%s"] * len(agents))
                cur.execute("SELECT r.user, COUNT(*) AS c FROM recording_log r WHERE r.start_time >= %s "
                            "AND r.start_time < %s + INTERVAL 1 DAY AND r.user IN (" + ph + ") "
                            "AND r.lead_id IN (SELECT lead_id FROM vicidial_agent_log WHERE " + w + " AND lead_id > 0) "
                            "GROUP BY r.user", [dfrom, dto, *agents.keys(), *p])
                for r in cur.fetchall():
                    agents[r["user"]]["recordings"] = int(r["c"])
                cur.execute("SELECT user, full_name FROM vicidial_users WHERE user IN (" + ph + ")", list(agents.keys()))
                names = {r["user"]: r["full_name"] for r in cur.fetchall()}
            else:
                names = {}
            cur.execute("SELECT status, status_name FROM vicidial_statuses")
            snames = {r["status"]: r["status_name"] for r in cur.fetchall()}
    finally:
        conn.close()
    rows = []
    for a in sorted(agents.values(), key=lambda x: x["calls"], reverse=True):
        if a["user"] in ("VDAD", "VDCL"):
            continue
        a["full_name"] = names.get(a["user"], a["user"])
        a["outcomes"] = [{"status": s, "status_name": snames.get(s, s), "count": c}
                         for s, c in sorted(a["outcomes"].items(), key=lambda kv: -kv[1])]
        rows.append(a)
    return {"date_from": dfrom, "date_to": dto, "agents": rows}


@app.get("/api/reports/timesheet")
def timesheet(ctx: dict = Depends(require_ctx), campaign: str = "", date_from: str = "", date_to: str = ""):
    dfrom, dto, w, p = _agent_range(ctx, campaign, date_from, date_to, col="event_date")
    _f, _t, wa, pa = _agent_range(ctx, campaign, date_from, date_to, col="event_time")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user, DATE(event_date) AS d, MIN(IF(event='LOGIN', event_date, NULL)) AS first_in, "
                        "MAX(IF(event='LOGOUT', event_date, NULL)) AS last_out FROM vicidial_user_log WHERE " + w +
                        " AND event IN ('LOGIN','LOGOUT') GROUP BY user, DATE(event_date)", p)
            days = {(r["user"], str(r["d"])): {"user": r["user"], "date": str(r["d"]),
                                               "first_login": r["first_in"].strftime("%H:%M") if r["first_in"] else None,
                                               "last_logout": r["last_out"].strftime("%H:%M") if r["last_out"] else None,
                                               "logged_in_sec": 0, "talk_sec": 0}
                    for r in cur.fetchall()}
            cur.execute("SELECT user, DATE(event_time) AS d, "
                        "COALESCE(SUM(pause_sec),0)+COALESCE(SUM(wait_sec),0)+COALESCE(SUM(talk_sec),0)+COALESCE(SUM(dispo_sec),0) AS t, "
                        "COALESCE(SUM(talk_sec),0) - COALESCE(SUM(dead_sec),0) AS talk "
                        "FROM vicidial_agent_log WHERE " + wa + " GROUP BY user, DATE(event_time)", pa)
            for r in cur.fetchall():
                k = (r["user"], str(r["d"]))
                row = days.setdefault(k, {"user": r["user"], "date": str(r["d"]), "first_login": None,
                                          "last_logout": None, "logged_in_sec": 0, "talk_sec": 0})
                row["logged_in_sec"] = int(r["t"] or 0)
                row["talk_sec"] = max(0, int(r["talk"] or 0))
    finally:
        conn.close()
    rows = sorted((r for r in days.values() if r["user"] not in ("VDAD", "VDCL")),
                  key=lambda r: (r["date"], r["user"]), reverse=True)
    return {"date_from": dfrom, "date_to": dto, "rows": rows,
            "note": "First sign-in and last sign-out come from the dialer's login log. Hours count time signed in to a campaign."}


class CopyUserIn(BaseModel):
    user: str
    password: str
    full_name: str


@app.post("/api/users/{username}/copy")
def copy_user(username: str, body: CopyUserIn, request: Request, ctx: dict = Depends(require_ctx)):
    """New agent with the same settings (group, level, campaigns) as an existing one."""
    src = fetch_target_user(username)
    if not src or not can_manage(ctx, src):
        raise HTTPException(status_code=403, detail="You can only copy agents in your own team.")
    if ctx["role"] != "owner" and int(src.get("user_level") or 0) >= CLIENT_MIN_LEVEL:
        raise HTTPException(status_code=403, detail="You can copy agents, not managers.")
    new = (body.user or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,20}", new):
        raise HTTPException(status_code=400, detail="Username: 2-20 letters, digits, _ or -.")
    if not body.full_name.strip():
        raise HTTPException(status_code=400, detail="Full name is required.")
    if fetch_target_user(new):
        raise HTTPException(status_code=409, detail="That username is already taken.")
    validate_password(body.password, new)
    limit = get_group_limit(src["user_group"])
    if limit is not None and count_agents_in_group(src["user_group"]) >= limit:
        raise HTTPException(status_code=409, detail=f"Your team already has the most agents allowed ({limit}).")
    try:
        out = vici_api("copy_user", {"agent_user": new, "agent_pass": body.password,
                                     "agent_full_name": body.full_name.strip(), "source_user": src["user"]})
    except Exception:
        raise HTTPException(status_code=502, detail="The dialer did not answer. Please try again in a minute.")
    if not out.startswith("SUCCESS"):
        raise HTTPException(status_code=400, detail="The dialer refused to copy this user. Please check the details.")
    set_force_pw_change(new, True)
    log_change(ctx["user"], "users", "copy", new, old=f"from={src['user']}", new=f"group={src['user_group']}", request=request)
    return {"ok": True, "user": new, "user_group": src["user_group"], "copied_from": src["user"]}



# ---------------------------------------------------------------------------
# M1: client campaign page (settings in plain words)
# ---------------------------------------------------------------------------
LIST_ORDER = {"newest": "DOWN", "oldest": "UP", "random": "RANDOM"}
LIST_ORDER_BACK = {v: k for k, v in LIST_ORDER.items()}
DIAL_METHOD_WORDS = {
    "MANUAL": "Manual: agents dial one number at a time.",
    "RATIO": "Automatic: the dialer calls several numbers per free agent (the dial level).",
    "ADAPT_HARD_LIMIT": "Automatic: the dialer adjusts its speed and never goes over the dropped-call limit.",
    "ADAPT_TAPERED": "Automatic: the dialer adjusts its speed, strict early in the day, looser later.",
    "ADAPT_AVERAGE": "Automatic: the dialer adjusts its speed to keep dropped calls near the target.",
    "INBOUND_MAN": "Inbound calls, and agents can also dial by hand.",
}


def campaign_lock_flags(campaign_id):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT locked, lock_dial_statuses FROM campaign_settings WHERE campaign_id=%s", (campaign_id,))
            r = cur.fetchone()
    finally:
        conn.close()
    return {"locked": bool(r and r["locked"]), "lock_dial_statuses": bool(r and r["lock_dial_statuses"])}


def _is_dnc_status(st, name):
    """Do-Not-Call results must never be offered as 'call again'."""
    return (st or "").upper().startswith("DNC") or "do not call" in (name or "").lower()


def campaign_status_choices(campaign_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, status_name FROM vicidial_statuses "
                        "UNION SELECT status, status_name FROM vicidial_campaign_statuses WHERE campaign_id=%s "
                        "ORDER BY status", (campaign_id,))
            return [r for r in cur.fetchall() if not _is_dnc_status(r["status"], r["status_name"])]
    finally:
        conn.close()


@app.get("/api/campaigns/{campaign_id}/page")
def campaign_page(campaign_id: str, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner" and campaign_id in archived_ids("campaign"):
        raise HTTPException(status_code=404, detail="This campaign is archived.")
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, campaign_name, campaign_description, active, auto_dial_level, "
                        "dial_method, dial_statuses, lead_order, campaign_script FROM vicidial_campaigns "
                        "WHERE campaign_id=%s", (campaign_id,))
            c = cur.fetchone()
            if not c:
                raise HTTPException(status_code=404, detail="This campaign was not found.")
            script = None
            if c["campaign_script"]:
                cur.execute("SELECT script_name FROM vicidial_scripts WHERE script_id=%s", (c["campaign_script"],))
                r = cur.fetchone()
                script = (r["script_name"] if r else None) or c["campaign_script"]
            cur.execute("SELECT a.user, u.full_name, SUM(a.lead_id > 0) AS calls FROM vicidial_agent_log a "
                        "LEFT JOIN vicidial_users u ON u.user=a.user WHERE a.campaign_id=%s "
                        "AND a.event_time >= CURDATE() GROUP BY a.user, u.full_name", (campaign_id,))
            today = {r["user"]: {"user": r["user"], "full_name": r["full_name"] or r["user"],
                                 "calls": int(r["calls"] or 0), "status": "Signed out"} for r in cur.fetchall()}
            cur.execute("SELECT l.user, l.status, u.full_name FROM vicidial_live_agents l "
                        "LEFT JOIN vicidial_users u ON u.user=l.user WHERE l.campaign_id=%s", (campaign_id,))
            words = {"READY": "Waiting for a call", "INCALL": "On a call", "PAUSED": "Paused", "QUEUE": "On a call",
                     "CLOSER": "Waiting for a call", "MQUEUE": "On a call"}
            for r in cur.fetchall():
                a = today.setdefault(r["user"], {"user": r["user"], "full_name": r["full_name"] or r["user"], "calls": 0})
                a["status"] = words.get(r["status"], r["status"].title())
    finally:
        conn.close()
    flags = campaign_lock_flags(campaign_id)
    s = all_campaign_settings().get(campaign_id, {})
    chosen = set((c["dial_statuses"] or "").split()) - {"-"}
    owner = ctx["role"] == "owner"
    return {
        "campaign_id": c["campaign_id"], "campaign_name": c["campaign_name"],
        "campaign_description": c["campaign_description"] or "", "active": c["active"],
        "auto_dial_level": _to_float(c["auto_dial_level"]), "dial_min": s.get("dial_min"), "dial_max": s.get("dial_max"),
        "dial_method": c["dial_method"],
        "dial_method_words": DIAL_METHOD_WORDS.get(c["dial_method"], c["dial_method"]),
        "list_order": LIST_ORDER_BACK.get(c["lead_order"], "custom"), "list_order_raw": c["lead_order"],
        "dial_statuses": [{"status": r["status"], "status_name": r["status_name"], "checked": r["status"] in chosen}
                          for r in campaign_status_choices(campaign_id)],
        "script": script,
        "agents_today": sorted(today.values(), key=lambda a: -a["calls"]),
        "lists": [{"list_id": l["list_id"], "list_name": l["list_name"], "active": l["active"],
                   "total_leads": l["total_leads"], "new_leads": l["new_leads"]}
                  for l in visible_lists(ctx) if l["campaign_id"] == campaign_id],
        "locked": flags["locked"], "dial_statuses_locked": flags["lock_dial_statuses"],
        "can_edit": owner or not flags["locked"],
        "can_edit_dial_statuses": owner or not (flags["locked"] or flags["lock_dial_statuses"]),
    }


class CampaignPageIn(BaseModel):
    campaign_name: str | None = None
    campaign_description: str | None = None
    list_order: str | None = None
    dial_statuses: list[str] | None = None


@app.put("/api/campaigns/{campaign_id}/page")
def campaign_page_save(campaign_id: str, body: CampaignPageIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, campaign_id)
    cur_page = campaign_page(campaign_id, ctx)
    changes = {}
    if body.campaign_name is not None:
        v = body.campaign_name.strip()
        if not (2 <= len(v) <= 40):
            raise HTTPException(status_code=400, detail="The campaign name must be 2-40 characters.")
        if v != cur_page["campaign_name"]:
            changes["campaign_name"] = v
    if body.campaign_description is not None:
        v = body.campaign_description.strip()
        if len(v) > 255:
            raise HTTPException(status_code=400, detail="The description can be at most 255 characters.")
        if v != cur_page["campaign_description"]:
            changes["campaign_description"] = v
    if body.list_order is not None:
        if body.list_order not in LIST_ORDER:
            raise HTTPException(status_code=400, detail="Choose newest first, oldest first or random.")
        if LIST_ORDER[body.list_order] != cur_page["list_order_raw"]:
            changes["lead_order"] = LIST_ORDER[body.list_order]
    if body.dial_statuses is not None:
        if not cur_page["can_edit_dial_statuses"]:
            raise HTTPException(status_code=403, detail="The owner has locked who gets called again for this campaign.")
        allowed = {s["status"] for s in cur_page["dial_statuses"]}
        want = []
        for st in body.dial_statuses:
            st = (st or "").strip().upper()
            if st not in allowed:
                raise HTTPException(status_code=400, detail="Choose only from the listed call results.")
            if st not in want:
                want.append(st)
        if not want:
            raise HTTPException(status_code=400, detail="Choose at least one call result, for example New leads.")
        new_val = " " + " ".join(want) + " -"
        if set(want) != {s["status"] for s in cur_page["dial_statuses"] if s["checked"]}:
            changes["dial_statuses"] = new_val
    if not changes:
        return {"ok": True, "changed": False, "page": cur_page}
    cols = ", ".join(f"{k}=%s" for k in changes)        # keys only from the fixed set above
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE vicidial_campaigns SET {cols} WHERE campaign_id=%s", (*changes.values(), campaign_id))
    finally:
        conn.close()
    log_change(ctx["user"], "campaigns", "settings", campaign_id,
               old="; ".join(f"{k}={cur_page.get(k, cur_page.get('list_order_raw') if k == 'lead_order' else '')}" for k in changes)[:255],
               new="; ".join(f"{k}={v}" for k, v in changes.items())[:255], request=request)
    return {"ok": True, "changed": True, "page": campaign_page(campaign_id, ctx)}


class LockDialStatusesIn(BaseModel):
    campaign_id: str
    locked: bool


@app.put("/api/owner/lock-dial-statuses")
def owner_lock_dial_statuses(body: LockDialStatusesIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change this.")
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO campaign_settings (campaign_id, lock_dial_statuses, updated_at, updated_by) "
                        "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE lock_dial_statuses=VALUES(lock_dial_statuses), "
                        "updated_at=VALUES(updated_at), updated_by=VALUES(updated_by)",
                        (body.campaign_id, 1 if body.locked else 0, datetime.now(), ctx["user"]))
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "lock_dial_statuses", body.campaign_id, new=str(body.locked), request=request)
    return {"ok": True, "campaign_id": body.campaign_id, "locked": body.locked}



# ---------------------------------------------------------------------------
# Client limits (owner sets per client group) and M2: client creates a list
# ---------------------------------------------------------------------------
def client_limits(user_group):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM client_limits WHERE user_group=%s", (user_group,))
            r = cur.fetchone()
    finally:
        conn.close()
    lim = {"max_campaigns": None, "max_lists": None, "list_id_min": None, "list_id_max": None,
           "allowed_templates": [], "disabled": False, "max_bot_lines": None, "allow_bot_toggle": False,
           "timezone": None, "registered": bool(r)}
    if r:
        lim.update({"max_campaigns": r["max_campaigns"], "max_lists": r["max_lists"],
                    "list_id_min": r["list_id_min"], "list_id_max": r["list_id_max"],
                    "allowed_templates": (r["allowed_templates"] or "").split(),
                    "disabled": bool(r["disabled"]), "max_bot_lines": r.get("max_bot_lines"),
                    "allow_bot_toggle": bool(r.get("allow_bot_toggle")), "timezone": r.get("timezone")})
    lim["max_agents"] = get_group_limit(user_group)
    return lim


def group_campaigns(user_group):
    """Campaign IDs a client group may use (None = all)."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT allowed_campaigns FROM vicidial_user_groups WHERE user_group=%s", (user_group,))
            g = cur.fetchone()
    finally:
        conn.close()
    toks = ((g or {}).get("allowed_campaigns") or "").split()
    if ALL_CAMPAIGNS_TOKEN in toks:
        return None
    return {t for t in toks if t and t != "-"}


def count_client_lists(campaigns):
    if not campaigns:
        return 0
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            ph = ",".join(["%s"] * len(campaigns))
            cur.execute("SELECT list_id FROM vicidial_lists WHERE campaign_id IN (" + ph + ")", list(campaigns))
            ids = [r["list_id"] for r in cur.fetchall()]
    finally:
        conn.close()
    archived = archived_ids("list")
    return sum(1 for i in ids if str(i) not in archived)


def archived_ids(kind):
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT item_id FROM archived_items WHERE kind=%s", (kind,))
            out = {r["item_id"] for r in cur.fetchall()}
        conn.close()
        return out
    except Exception:
        return set()


@app.get("/api/owner/clients")
def owner_clients(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can see this.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_group, group_name, allowed_campaigns FROM vicidial_user_groups ORDER BY user_group")
            groups = cur.fetchall()
    finally:
        conn.close()
    out = []
    for g in groups:
        if g["user_group"] == "ADMIN":
            continue
        camps = group_campaigns(g["user_group"])
        reg = client_registered(g["user_group"]) and camps is not None
        out.append({"user_group": g["user_group"], "group_name": g["group_name"],
                    "registered": reg, "all_campaigns": camps is None,
                    "readiness": client_readiness(g["user_group"]) if reg else None,
                    "allowed_campaigns": sorted(camps) if camps is not None else ["(all)"],
                    "limits": client_limits(g["user_group"]),
                    "agents": count_agents_in_group(g["user_group"]),
                    "lists": count_client_lists(camps) if camps is not None else None})
    return out


class ClientLimitsIn(BaseModel):
    timezone: str | None = None
    allow_bot_toggle: bool | None = None
    max_bot_lines: int | None = None
    max_campaigns: int | None = None
    max_lists: int | None = None
    list_id_min: int | None = None
    list_id_max: int | None = None
    allowed_templates: list[str] | None = None


@app.put("/api/owner/clients/{user_group}/limits")
def owner_set_client_limits(user_group: str, body: ClientLimitsIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change this.")
    if user_group in NON_CLIENT_GROUPS or group_campaigns(user_group) is None:
        raise HTTPException(status_code=400, detail=f"Group {user_group} can see all campaigns, so it cannot be a client. "
                                                    "Give it a fixed list of campaigns in VICIdial first.")
    for k in ("max_campaigns", "max_lists", "max_bot_lines"):
        v = getattr(body, k)
        if v is not None and not (0 <= v <= 1000):
            raise HTTPException(status_code=400, detail=f"{k.replace('_', ' ')} must be 0-1000.")
    sent = body.model_fields_set
    cur_lim = client_limits(user_group)
    lo = body.list_id_min if "list_id_min" in sent else cur_lim["list_id_min"]
    hi = body.list_id_max if "list_id_max" in sent else cur_lim["list_id_max"]
    if body.timezone is not None and body.timezone != "" and not valid_tz(body.timezone):
        raise HTTPException(status_code=400, detail="Unknown time zone. Use a name like America/New_York or Asia/Karachi.")
    if (lo is None) != (hi is None):
        raise HTTPException(status_code=400, detail="Set both ends of the list number range, or neither.")
    if lo is not None:
        if not (1000 <= lo <= hi <= 9999999999):
            raise HTTPException(status_code=400, detail="List numbers: from at least 1000, and from must not be above to.")
        conn = get_conn(database=PANEL_DB)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT user_group FROM client_limits WHERE user_group<>%s AND list_id_min IS NOT NULL "
                            "AND list_id_min <= %s AND list_id_max >= %s", (user_group, hi, lo))
                clash = cur.fetchone()
        finally:
            conn.close()
        if clash:
            raise HTTPException(status_code=409, detail=f"That range overlaps the range of client {clash['user_group']}.")
    known = {t["template_id"] for t in templates_all()}
    if body.allowed_templates is not None:
        bad = [t for t in body.allowed_templates if t not in known]
        if bad:
            raise HTTPException(status_code=400, detail=f"Unknown template(s): {' '.join(bad)}.")
    # only the fields that were sent change; the rest keep their value
    vals = {"list_id_min": lo, "list_id_max": hi}
    for k in ("max_campaigns", "max_lists", "max_bot_lines"):
        if k in sent:
            vals[k] = getattr(body, k)
    if "allowed_templates" in sent:
        vals["allowed_templates"] = " ".join(sorted(set(body.allowed_templates or []))) or None
    if "allow_bot_toggle" in sent:
        vals["allow_bot_toggle"] = 1 if body.allow_bot_toggle else 0
    if "timezone" in sent:
        vals["timezone"] = body.timezone or None
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cols = list(vals)
            cur.execute("INSERT INTO client_limits (user_group, " + ", ".join(cols) + ", updated_at, updated_by) VALUES (%s, "
                        + ", ".join(["%s"] * len(cols)) + ", %s, %s) ON DUPLICATE KEY UPDATE "
                        + ", ".join(f"{c}=VALUES({c})" for c in cols) + ", updated_at=VALUES(updated_at), updated_by=VALUES(updated_by)",
                        [user_group] + [vals[c] for c in cols] + [datetime.now(), ctx["user"]])
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "client_limits", user_group,
               new=", ".join(f"{k}={v}" for k, v in vals.items() if k in sent or k.startswith("list_id"))[:250], request=request)
    return {"ok": True, "user_group": user_group, "limits": client_limits(user_group)}


class NewListIn(BaseModel):
    campaign_id: str
    list_name: str
    list_description: str = ""
    list_id: int | None = None      # owner only


def _pick_list_id(ctx, body):
    """Owner: the given number. Client: next free number in its range, within max lists."""
    if ctx["role"] == "owner":
        if not body.list_id or body.list_id < 1000:
            raise HTTPException(status_code=400, detail="Give a list number of 1000 or more.")
        list_id = body.list_id
        if get_list(str(list_id)):
            raise HTTPException(status_code=409, detail="That list number is already used.")
    else:
        lim = client_limits(ctx["user_group"])
        if lim["list_id_min"] is None:
            raise HTTPException(status_code=403, detail="The owner has not set list numbers for your account yet. Ask your account manager.")
        if lim["max_lists"] is not None and count_client_lists(group_campaigns(ctx["user_group"]) or set()) >= lim["max_lists"]:
            raise HTTPException(status_code=409, detail=f"You already have the most lists allowed ({lim['max_lists']}). Archive a list you no longer use first.")
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT list_id FROM vicidial_lists WHERE list_id BETWEEN %s AND %s ORDER BY list_id",
                            (lim["list_id_min"], lim["list_id_max"]))
                used = {int(r["list_id"]) for r in cur.fetchall()}
        finally:
            conn.close()
        list_id = next((i for i in range(int(lim["list_id_min"]), int(lim["list_id_max"]) + 1) if i not in used), None)
        if list_id is None:
            raise HTTPException(status_code=409, detail="All list numbers for your account are used. Ask your account manager for more.")
    return list_id


@app.post("/api/lists")
def list_create(body: NewListIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, body.campaign_id)
    name = (body.list_name or "").strip()
    if not (2 <= len(name) <= 30):
        raise HTTPException(status_code=400, detail="The list name must be 2-30 characters.")
    desc = (body.list_description or "").strip()[:255]
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vicidial_campaigns WHERE campaign_id=%s", (body.campaign_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="This campaign was not found.")
    finally:
        conn.close()
    list_id = _pick_list_id(ctx, body)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO vicidial_lists (list_id, list_name, campaign_id, active, list_description, list_changedate) "
                        "VALUES (%s,%s,%s,'N',%s,NOW())", (list_id, name, body.campaign_id, desc))
    finally:
        conn.close()
    log_change(ctx["user"], "lists", "create", f"list={list_id}", new=f"{name} in {body.campaign_id} (off)", request=request)
    return {"ok": True, "list_id": list_id, "list_name": name, "campaign_id": body.campaign_id, "active": "N"}



# ---------------------------------------------------------------------------
# M3: owner creates a whole client in one step; owner turns a client off / on
# ---------------------------------------------------------------------------
def client_is_disabled(user_group):
    try:
        conn = get_conn(database=PANEL_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT disabled FROM client_limits WHERE user_group=%s", (user_group,))
            r = cur.fetchone()
        conn.close()
        return bool(r and r["disabled"])
    except Exception:
        return False


class NewManagerIn(BaseModel):
    user: str
    full_name: str
    password: str


class NewClientIn(BaseModel):
    user_group: str
    group_name: str
    allowed_campaigns: list[str] = []
    max_agents: int | None = None
    max_campaigns: int | None = None
    max_lists: int | None = None
    list_id_min: int | None = None
    list_id_max: int | None = None
    allowed_templates: list[str] = []
    timezone: str | None = None
    allow_bot_toggle: bool = False
    max_bot_lines: int | None = None
    manager: NewManagerIn


@app.post("/api/owner/clients")
def owner_new_client(body: NewClientIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can create clients.")
    g = (body.user_group or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_]{2,20}", g) or g in ("ADMIN", "---ALL---"):
        raise HTTPException(status_code=400, detail="Client ID: 2-20 capital letters, digits or _.")
    gname = (body.group_name or "").strip()
    if not (2 <= len(gname) <= 40):
        raise HTTPException(status_code=400, detail="Client name: 2-40 characters.")
    m = body.manager
    mu = (m.user or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,20}", mu):
        raise HTTPException(status_code=400, detail="Manager username: 2-20 letters, digits, _ or -.")
    if not m.full_name.strip():
        raise HTTPException(status_code=400, detail="Manager full name is required.")
    validate_password(m.password, mu)
    camps = []
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vicidial_user_groups WHERE user_group=%s", (g,))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="A client with that ID already exists.")
            if fetch_target_user(mu):
                raise HTTPException(status_code=409, detail="That manager username is already taken.")
            for cid in body.allowed_campaigns:
                cur.execute("SELECT campaign_id FROM vicidial_campaigns WHERE campaign_id=%s", (cid,))
                if not cur.fetchone():
                    raise HTTPException(status_code=400, detail=f"Campaign {cid} does not exist.")
                camps.append(cid)
    finally:
        conn.close()
    # C3: every limit must be decided when the client is made (no "not set" left behind)
    missing = [lbl for lbl, v in (("at least one campaign", camps), ("max agents", body.max_agents),
                                   ("max campaigns", body.max_campaigns), ("max lists", body.max_lists),
                                   ("list numbers from/to", body.list_id_min if body.list_id_max is not None else None),
                                   ("time zone", body.timezone)) if v in (None, [], "")]
    if missing:
        raise HTTPException(status_code=400, detail="Please fill in: " + ", ".join(missing) + ".")
    if not valid_tz(body.timezone):
        raise HTTPException(status_code=400, detail="Unknown time zone. Use a name like America/New_York or Asia/Karachi.")
    if not (0 <= body.max_agents <= 1000):
        raise HTTPException(status_code=400, detail="Max agents must be 0-1000.")
    # validates limits (ranges, overlap) before anything is written
    lim_body = ClientLimitsIn(max_campaigns=body.max_campaigns, max_lists=body.max_lists,
                              list_id_min=body.list_id_min, list_id_max=body.list_id_max,
                              allowed_templates=body.allowed_templates, timezone=body.timezone,
                              allow_bot_toggle=body.allow_bot_toggle, max_bot_lines=body.max_bot_lines)
    if (lim_body.list_id_min is None) != (lim_body.list_id_max is None) or (
            lim_body.list_id_min is not None and not (1000 <= lim_body.list_id_min <= lim_body.list_id_max)):
        raise HTTPException(status_code=400, detail="List numbers: from at least 1000, and from must not be above to.")
    done = []
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO vicidial_user_groups (user_group, group_name, allowed_campaigns) VALUES (%s,%s,%s)",
                            (g, gname, (" " + " ".join(camps) + " -") if camps else " -"))
        finally:
            conn.close()
        done.append("client group")
        owner_set_client_limits(g, lim_body, request, ctx)
        if body.max_agents is not None:
            pc = get_conn(database=PANEL_DB)
            try:
                with pc.cursor() as cur:
                    cur.execute("INSERT INTO agent_limits (user_group, max_agents, updated_at, updated_by) VALUES (%s,%s,%s,%s) "
                                "ON DUPLICATE KEY UPDATE max_agents=VALUES(max_agents), updated_at=VALUES(updated_at), "
                                "updated_by=VALUES(updated_by)", (g, body.max_agents, datetime.now(), ctx["user"]))
            finally:
                pc.close()
        done.append("limits")
        out = vici_api("add_user", {"agent_user": mu, "agent_pass": m.password, "agent_user_level": "7",
                                    "agent_full_name": m.full_name.strip(), "agent_user_group": g})
        if not out.startswith("SUCCESS"):
            raise HTTPException(status_code=400, detail="The dialer refused to create the manager login.")
        done.append("manager login")
        set_force_pw_change(mu, True)
    except HTTPException as e:
        raise HTTPException(status_code=e.status_code,
                            detail=f"{e.detail} Already done: {', '.join(done) or 'nothing'}.")
    except Exception:
        raise HTTPException(status_code=502, detail=f"Something went wrong. Already done: {', '.join(done) or 'nothing'}.")
    log_change(ctx["user"], "owner", "new_client", g,
               new=f"campaigns={' '.join(camps)}, manager={mu}, agents={body.max_agents}", request=request)
    return {"ok": True, "user_group": g, "manager": mu, "allowed_campaigns": camps,
            "note": "The manager must choose a new password at the first sign-in."}


def _set_client_disabled(g, on, user):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO client_limits (user_group, disabled, updated_at, updated_by) VALUES (%s,%s,%s,%s) "
                        "ON DUPLICATE KEY UPDATE disabled=VALUES(disabled), updated_at=VALUES(updated_at), "
                        "updated_by=VALUES(updated_by)", (g, 1 if on else 0, datetime.now(), user))
    finally:
        conn.close()


@app.post("/api/owner/clients/{user_group}/disable")
def owner_disable_client(user_group: str, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can do this.")
    if user_group in ("ADMIN", ctx["user_group"]):
        raise HTTPException(status_code=400, detail="You cannot turn off your own group.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vicidial_user_groups WHERE user_group=%s", (user_group,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="This client was not found.")
            cur.execute("SELECT user, user_level FROM vicidial_users WHERE user_group=%s AND active='Y'", (user_group,))
            users = [r["user"] for r in cur.fetchall() if int(r["user_level"] or 0) <= MANAGE_MAX_LEVEL]
    finally:
        conn.close()
    camps = group_campaigns(user_group)
    if camps is None:
        raise HTTPException(status_code=400, detail="This group may use all campaigns, so it cannot be turned off here.")
    _set_client_disabled(user_group, True, ctx["user"])
    pc = get_conn(database=PANEL_DB)
    try:
        with pc.cursor() as cur:
            cur.execute("DELETE FROM client_disable_log WHERE user_group=%s", (user_group,))
            for u in users:
                cur.execute("INSERT INTO client_disable_log (user_group, kind, item_id, at) VALUES (%s,'user',%s,%s)",
                            (user_group, u, datetime.now()))
    finally:
        pc.close()
    off_users = []
    for u in users:
        if vici_api("update_user", {"agent_user": u, "active": "N"}).startswith("SUCCESS"):
            off_users.append(u)
    off_camps = []
    if camps:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                for cid in camps:
                    if cur.execute("UPDATE vicidial_campaigns SET active='N' WHERE campaign_id=%s AND active='Y'", (cid,)):
                        off_camps.append(cid)
        finally:
            conn.close()
    log_change(ctx["user"], "owner", "disable_client", user_group,
               new=f"logins off: {' '.join(off_users) or '-'}; campaigns off: {' '.join(off_camps) or '-'}", request=request)
    return {"ok": True, "user_group": user_group, "logins_off": off_users, "campaigns_off": off_camps,
            "failed_logins": sorted(set(users) - set(off_users))}


@app.post("/api/owner/clients/{user_group}/enable")
def owner_enable_client(user_group: str, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can do this.")
    pc = get_conn(database=PANEL_DB)
    try:
        with pc.cursor() as cur:
            cur.execute("SELECT item_id FROM client_disable_log WHERE user_group=%s AND kind='user'", (user_group,))
            users = [r["item_id"] for r in cur.fetchall()]
    finally:
        pc.close()
    on_users = [u for u in users if vici_api("update_user", {"agent_user": u, "active": "Y"}).startswith("SUCCESS")]
    _set_client_disabled(user_group, False, ctx["user"])
    pc = get_conn(database=PANEL_DB)
    try:
        with pc.cursor() as cur:
            cur.execute("DELETE FROM client_disable_log WHERE user_group=%s", (user_group,))
    finally:
        pc.close()
    log_change(ctx["user"], "owner", "enable_client", user_group, new=f"logins on: {' '.join(on_users) or '-'}", request=request)
    return {"ok": True, "user_group": user_group, "logins_on": on_users,
            "note": "Campaigns stay off. The client turns them on when ready."}



# ---------------------------------------------------------------------------
# T1/T2: campaign templates (owner) and new / copied campaigns (client within limits)
# ---------------------------------------------------------------------------
# tables copied with a campaign (campaign_id column); the campaign row itself is copied first
CAMPAIGN_CHILD_TABLES = ["vicidial_campaign_statuses", "vicidial_campaign_hotkeys",
                         "vicidial_pause_codes", "vicidial_lead_recycle"]
_NO_COPY_COLS = {"vicidial_lead_recycle": {"recycle_id"}}


def _copy_campaign(src_id, new_id, overrides):
    """Copy a VICIdial campaign row and its child rows to new_id (no leads, no lists)."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM vicidial_campaigns WHERE campaign_id=%s", (src_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="The source campaign was not found.")
            row = {**row, **overrides, "campaign_id": new_id}
            cols = list(row.keys())
            cur.execute("INSERT INTO vicidial_campaigns (" + ",".join(f"`{c}`" for c in cols) + ") VALUES (" +
                        ",".join(["%s"] * len(cols)) + ")", [row[c] for c in cols])
            cur.execute("INSERT IGNORE INTO vicidial_campaign_stats (campaign_id) VALUES (%s)", (new_id,))
            for t in CAMPAIGN_CHILD_TABLES:
                cur.execute(f"SELECT * FROM {t} WHERE campaign_id=%s", (src_id,))
                for r in cur.fetchall():
                    r = {k: v for k, v in r.items() if k not in _NO_COPY_COLS.get(t, set())}
                    r["campaign_id"] = new_id
                    cs = list(r.keys())
                    cur.execute(f"INSERT INTO {t} (" + ",".join(f"`{c}`" for c in cs) + ") VALUES (" +
                                ",".join(["%s"] * len(cs)) + ")", [r[c] for c in cs])
    finally:
        conn.close()


def _copy_dial_range(src_id, new_id, user):
    """A new campaign gets the owner's dial range of the template/source campaign (not its lock)."""
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT dial_min, dial_max, redial_min_hours, redial_max_attempts FROM campaign_settings WHERE campaign_id=%s", (src_id,))
            r = cur.fetchone()
            if r:
                cur.execute("INSERT INTO campaign_settings (campaign_id, locked, dial_min, dial_max, redial_min_hours, redial_max_attempts, "
                            "updated_at, updated_by) VALUES (%s,0,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE dial_min=VALUES(dial_min), "
                            "dial_max=VALUES(dial_max), redial_min_hours=VALUES(redial_min_hours), redial_max_attempts=VALUES(redial_max_attempts)",
                            (new_id, r["dial_min"], r["dial_max"], r["redial_min_hours"], r["redial_max_attempts"], datetime.now(), user))
    finally:
        conn.close()


def _campaign_exists(cid):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM vicidial_campaigns WHERE campaign_id=%s", (cid,))
            return bool(cur.fetchone())
    finally:
        conn.close()


def _add_campaign_to_group(user_group, cid):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT allowed_campaigns FROM vicidial_user_groups WHERE user_group=%s", (user_group,))
            g = cur.fetchone()
            toks = [t for t in ((g or {}).get("allowed_campaigns") or "").split() if t and t != "-"]
            if ALL_CAMPAIGNS_TOKEN in toks or cid in toks:
                return
            toks.append(cid)
            cur.execute("UPDATE vicidial_user_groups SET allowed_campaigns=%s WHERE user_group=%s",
                        (" " + " ".join(toks) + " -", user_group))
    finally:
        conn.close()


def templates_all():
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT template_id, name, source_campaign_id, notes, created_at, created_by "
                        "FROM campaign_templates ORDER BY template_id")
            rows = cur.fetchall()
    finally:
        conn.close()
    archived = archived_ids("template")
    for r in rows:
        r["archived"] = r["template_id"] in archived
        r["created_at"] = r["created_at"].isoformat(sep=" ") if r["created_at"] else None
    return rows


def _tpl_campaign_id(tid):
    return "T" + tid


class TemplateIn(BaseModel):
    template_id: str
    name: str
    source_campaign_id: str
    notes: str = ""


@app.get("/api/owner/templates")
def owner_templates(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can see templates.")
    return templates_all()


@app.post("/api/owner/templates")
def owner_template_create(body: TemplateIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can create templates.")
    tid = (body.template_id or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_]{2,7}", tid):
        raise HTTPException(status_code=400, detail="Template ID: 2-7 capital letters, digits or _.")
    if not (2 <= len(body.name.strip()) <= 40):
        raise HTTPException(status_code=400, detail="Template name: 2-40 characters.")
    if any(t["template_id"] == tid for t in templates_all()) or _campaign_exists(_tpl_campaign_id(tid)):
        raise HTTPException(status_code=409, detail="That template ID is already used.")
    if not _campaign_exists(body.source_campaign_id):
        raise HTTPException(status_code=404, detail="The source campaign was not found.")
    # snapshot: an inactive VICIdial campaign that no client group can see
    _copy_campaign(body.source_campaign_id, _tpl_campaign_id(tid),
                   {"active": "N", "campaign_name": f"TEMPLATE {body.name.strip()}"[:40],
                    "campaign_description": f"Panel template {tid} from {body.source_campaign_id}"})
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO campaign_templates (template_id, name, source_campaign_id, notes, created_at, created_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", (tid, body.name.strip(), body.source_campaign_id,
                                                       (body.notes or "").strip()[:255], datetime.now(), ctx["user"]))
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "template_create", tid, new=f"from {body.source_campaign_id}", request=request)
    return {"ok": True, "template_id": tid, "campaign_id": _tpl_campaign_id(tid)}


@app.get("/api/templates")
def client_templates(ctx: dict = Depends(require_ctx)):
    """Templates this account may start a campaign from: names only, no settings."""
    rows = [t for t in templates_all() if not t["archived"]]
    if ctx["role"] != "owner":
        allowed = set(client_limits(ctx["user_group"])["allowed_templates"])
        rows = [t for t in rows if t["template_id"] in allowed]
    return [{"template_id": t["template_id"], "name": t["name"]} for t in rows]


def _count_client_campaigns(user_group):
    camps = group_campaigns(user_group) or set()
    archived = archived_ids("campaign")
    return sum(1 for c in camps if c not in archived and _campaign_exists(c))


def _next_client_campaign_id(user_group):
    base = re.sub(r"[^A-Z0-9]", "", user_group.upper())[:4] or "C"
    for n in range(1, 10000):
        cid = f"{base}{n:0{8 - len(base)}d}"[:8] if len(base) + len(str(n)) <= 8 else None
        if cid and not _campaign_exists(cid):
            return cid
    raise HTTPException(status_code=409, detail="No free campaign ID is left for your account.")


class NewCampaignIn(BaseModel):
    template_id: str | None = None
    source_campaign_id: str | None = None   # for copy
    campaign_id: str | None = None          # owner only
    campaign_name: str
    campaign_description: str = ""
    list_order: str | None = None
    dial_statuses: list[str] | None = None
    user_group: str | None = None           # owner: which client gets it
    # Client Panel v1 wizard (all optional)
    local_call_time: str | None = None      # one of the standard call times
    dial_level: float | None = None         # only inside the owner's range of the source campaign
    calls_with: str | None = None           # "Remote agents (AI bots)" / "Users only" / "Remote agents + users"
    use_list_id: int | None = None          # move one of the client's own lists (must be off) to the new campaign


WIZARD_CALL_TIMES = {"9am-9pm", "24hours", "9am-5pm", "12pm-9pm"}
WIZARD_CALLS_WITH = {"Remote agents (AI bots)", "Users only", "Remote agents + users"}


def _create_campaign(ctx, src_id, body: NewCampaignIn, request, action):
    owner = ctx["role"] == "owner"
    name = (body.campaign_name or "").strip()
    if not (2 <= len(name) <= 40):
        raise HTTPException(status_code=400, detail="The campaign name must be 2-40 characters.")
    group = (body.user_group or "").strip() if owner else ctx["user_group"]
    if not owner:
        lim = client_limits(group)
        if lim["max_campaigns"] is not None and _count_client_campaigns(group) >= lim["max_campaigns"]:
            raise HTTPException(status_code=409, detail=f"You already have the most campaigns allowed ({lim['max_campaigns']}). Archive one you no longer use first.")
        cid = _client_api.suggest_campaign_id(name)
    else:
        cid = (body.campaign_id or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9_]{2,8}", cid):
            raise HTTPException(status_code=400, detail="Campaign ID: 2-8 capital letters, digits or _.")
        if _campaign_exists(cid):
            raise HTTPException(status_code=409, detail="That campaign ID is already used.")
    over = {"active": "N", "campaign_name": name, "campaign_description": (body.campaign_description or "").strip()[:255]}
    if body.list_order is not None:
        if body.list_order not in LIST_ORDER:
            raise HTTPException(status_code=400, detail="Choose newest first, oldest first or random.")
        over["lead_order"] = LIST_ORDER[body.list_order]
    if body.dial_statuses is not None:
        allowed = {r["status"] for r in campaign_status_choices(src_id)}
        want = [s.strip().upper() for s in body.dial_statuses if s and s.strip()]
        if not want or any(s not in allowed for s in want):
            raise HTTPException(status_code=400, detail="Choose at least one call result, only from the list.")
        over["dial_statuses"] = " " + " ".join(dict.fromkeys(want)) + " -"
    src_range = all_campaign_settings().get(src_id, {})
    if body.local_call_time:
        if body.local_call_time not in WIZARD_CALL_TIMES:
            raise HTTPException(status_code=400, detail="Choose calling hours from the list.")
        over["local_call_time"] = body.local_call_time
    if body.dial_level is not None:
        lvl = round(float(body.dial_level), 2)
        lo, hi = src_range.get("dial_min"), src_range.get("dial_max")
        if not owner and (lo is None or hi is None or not (lo <= lvl <= hi)):
            raise HTTPException(status_code=400, detail=(f"Dial speed must be between {lo:g} and {hi:g}." if lo is not None and hi is not None
                                                         else "Your account manager has not allowed dial speed changes for this template."))
        over["auto_dial_level"] = str(lvl)
    if body.calls_with:
        if body.calls_with not in WIZARD_CALLS_WITH:
            raise HTTPException(status_code=400, detail="Choose who takes the calls from the list.")
        over["campaign_description"] = (f"Calls with: {body.calls_with}. " + over["campaign_description"]).strip()[:255]
    move_list = None
    if body.use_list_id is not None:
        move_list = get_list(str(int(body.use_list_id)))
        if not move_list or not can_see_campaign(ctx, move_list["campaign_id"]) or \
                (not owner and str(move_list["list_id"]) in archived_ids("list")):
            raise HTTPException(status_code=403, detail="That list is not part of your account.")
        if move_list["active"] == "Y":
            raise HTTPException(status_code=409, detail="Turn the list off first, then use it for the new campaign.")
    _copy_campaign(src_id, cid, over)
    if group:
        _add_campaign_to_group(group, cid)
    _copy_dial_range(src_id, cid, ctx["user"])
    if move_list:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_lists SET campaign_id=%s WHERE list_id=%s AND active='N'", (cid, move_list["list_id"]))
        finally:
            conn.close()
        log_change(ctx["user"], "lists", "move", f"list={move_list['list_id']}", old=move_list["campaign_id"], new=cid, request=request)
    log_change(ctx["user"], "campaigns", action, cid, old=f"from={src_id}", new=f"{name} (off), group={group or '-'}", request=request)
    return {"ok": True, "campaign_id": cid, "campaign_name": name, "active": "N",
            "note": "The campaign is off. Add a list with leads, check the settings, then turn it on."}


@app.post("/api/campaigns")
def campaign_create(body: NewCampaignIn, request: Request, ctx: dict = Depends(require_ctx)):
    tid = (body.template_id or "").strip().upper()
    tpl = next((t for t in templates_all() if t["template_id"] == tid and not t["archived"]), None)
    if not tpl:
        raise HTTPException(status_code=404, detail="Choose a template from the list.")
    if ctx["role"] != "owner" and tid not in client_limits(ctx["user_group"])["allowed_templates"]:
        raise HTTPException(status_code=403, detail="This template is not available for your account.")
    return _create_campaign(ctx, _tpl_campaign_id(tid), body, request, "create_from_template")


@app.post("/api/campaigns/{campaign_id}/copy")
def campaign_copy(campaign_id: str, body: NewCampaignIn, request: Request, ctx: dict = Depends(require_ctx)):
    if not can_see_campaign(ctx, campaign_id) or campaign_id in archived_ids("campaign") and ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    return _create_campaign(ctx, campaign_id, body, request, "copy")



# ---------------------------------------------------------------------------
# T3: "delete" = archive (off + hidden; owner can restore). Never a hard delete.
# ---------------------------------------------------------------------------
ARCHIVE_KINDS = {"campaign", "list", "pause_code", "template", "script", "carrier"}


def _archive_row(kind, item_id, user, data=None):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO archived_items (kind, item_id, archived_at, archived_by, data) VALUES (%s,%s,%s,%s,%s) "
                        "ON DUPLICATE KEY UPDATE archived_at=VALUES(archived_at), archived_by=VALUES(archived_by), data=VALUES(data)",
                        (kind, item_id, datetime.now(), user, json.dumps(data) if data is not None else None))
    finally:
        conn.close()


class ArchiveIn(BaseModel):
    kind: str
    item_id: str


@app.post("/api/archive")
def archive_item(body: ArchiveIn, request: Request, ctx: dict = Depends(require_ctx)):
    kind, iid = body.kind, (body.item_id or "").strip()
    if kind not in ARCHIVE_KINDS:
        raise HTTPException(status_code=400, detail="This cannot be archived.")
    if iid in archived_ids(kind):
        raise HTTPException(status_code=409, detail="This is already archived.")
    if kind == "campaign":
        _camp_change_allowed(ctx, iid)
        if not _campaign_exists(iid):
            raise HTTPException(status_code=404, detail="This campaign was not found.")
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_campaigns SET active='N' WHERE campaign_id=%s", (iid,))
        finally:
            conn.close()
        _archive_row(kind, iid, ctx["user"])
    elif kind == "list":
        lst = get_list(re.sub(r"\D", "", iid))
        if not lst:
            raise HTTPException(status_code=404, detail="This list was not found.")
        _camp_change_allowed(ctx, lst["campaign_id"])
        iid = str(lst["list_id"])
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_lists SET active='N' WHERE list_id=%s", (iid,))
        finally:
            conn.close()
        _archive_row(kind, iid, ctx["user"])
    elif kind == "pause_code":
        if "/" not in iid:
            raise HTTPException(status_code=400, detail="Give campaign/code.")
        cid, code = iid.split("/", 1)
        _camp_change_allowed(ctx, cid)
        old = _pause_rows("campaign_id=%s AND pause_code=%s", [cid, code])
        if not old:
            raise HTTPException(status_code=404, detail="This pause reason was not found.")
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM vicidial_pause_codes WHERE campaign_id=%s AND pause_code=%s", (cid, code))
                full = cur.fetchone()
                cur.execute("DELETE FROM vicidial_pause_codes WHERE campaign_id=%s AND pause_code=%s", (cid, code))
        finally:
            conn.close()
        _archive_row(kind, iid, ctx["user"], data={k: (str(v) if v is not None else None) for k, v in full.items()})
    elif kind == "script":
        vis, ed = _script_access(ctx, iid)
        if not vis:
            raise HTTPException(status_code=403, detail="This script is not part of your account.")
        if not ed:
            raise HTTPException(status_code=403, detail="This script is also used by another account.")
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_scripts SET active='N' WHERE script_id=%s", (iid,))
        finally:
            conn.close()
        _archive_row(kind, iid, ctx["user"])
    elif kind == "template":
        if ctx["role"] != "owner":
            raise HTTPException(status_code=403, detail="Only the owner can archive templates.")
        if not any(t["template_id"] == iid for t in templates_all()):
            raise HTTPException(status_code=404, detail="This template was not found.")
        _archive_row(kind, iid, ctx["user"])
    elif kind == "carrier":
        _owner_only(ctx)
        row, _meta = _managed(iid)
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE vicidial_server_carriers SET active='N' WHERE carrier_id=%s", (iid,))
        finally:
            conn.close()
        _archive_row(kind, iid, ctx["user"])
        if row["active"] == "Y":
            _carrier_apply(row["server_ip"], ctx["user"], request, iid)
    log_change(ctx["user"], "archive", kind, iid, new="archived", request=request)
    return {"ok": True, "kind": kind, "item_id": iid, "archived": True}


@app.get("/api/owner/archived")
def owner_archived(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can see this.")
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT kind, item_id, archived_at, archived_by FROM archived_items ORDER BY archived_at DESC")
            rows = cur.fetchall()
    finally:
        conn.close()
    for r in rows:
        r["archived_at"] = r["archived_at"].isoformat(sep=" ") if r["archived_at"] else None
    return rows


@app.post("/api/owner/restore")
def owner_restore(body: ArchiveIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can restore.")
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT data FROM archived_items WHERE kind=%s AND item_id=%s", (body.kind, body.item_id))
            r = cur.fetchone()
    finally:
        conn.close()
    if not r:
        raise HTTPException(status_code=404, detail="This is not archived.")
    if body.kind == "pause_code" and r["data"]:
        row = {k: v for k, v in json.loads(r["data"]).items() if v is not None}
        cols = list(row.keys())
        if _pause_rows("campaign_id=%s AND pause_code=%s", [row.get("campaign_id"), row.get("pause_code")]):
            raise HTTPException(status_code=409, detail="A pause reason with that code exists again; rename one first.")
        c2 = get_conn()
        try:
            with c2.cursor() as cur:
                cur.execute("INSERT INTO vicidial_pause_codes (" + ",".join(f"`{c}`" for c in cols) + ") VALUES (" +
                            ",".join(["%s"] * len(cols)) + ")", [row[c] for c in cols])
        finally:
            c2.close()
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM archived_items WHERE kind=%s AND item_id=%s", (body.kind, body.item_id))
    finally:
        conn.close()
    log_change(ctx["user"], "archive", "restore", f"{body.kind}:{body.item_id}", new="restored (still off)", request=request)
    return {"ok": True, "note": "Restored. It stays off until it is turned on."}



# ---------------------------------------------------------------------------
# T4: copy list (settings only) and call scripts (view, edit with preview, copy, assign, archive)
# ---------------------------------------------------------------------------
class CopyListIn(BaseModel):
    list_name: str


@app.post("/api/lists/{list_id}/copy")
def list_copy(list_id: str, body: CopyListIn, request: Request, ctx: dict = Depends(require_ctx)):
    src = get_list(re.sub(r"\D", "", list_id))
    if not src:
        raise HTTPException(status_code=404, detail="This list was not found.")
    _camp_change_allowed(ctx, src["campaign_id"])
    name = (body.list_name or "").strip()
    if not (2 <= len(name) <= 30):
        raise HTTPException(status_code=400, detail="The list name must be 2-30 characters.")
    nb = NewListIn(campaign_id=src["campaign_id"], list_name=name)
    if ctx["role"] == "owner":
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT MAX(list_id) AS m FROM vicidial_lists")
                nb.list_id = max(1000, int(cur.fetchone()["m"] or 0) + 1)
        finally:
            conn.close()
    new_id = _pick_list_id(ctx, nb)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM vicidial_lists WHERE list_id=%s", (src["list_id"],))
            row = dict(cur.fetchone())
            for k in ("list_lastcalldate", "resets_today", "reset_time"):
                row.pop(k, None)
            row.update({"list_id": new_id, "list_name": name, "active": "N"})
            row["list_changedate"] = datetime.now()
            cols = list(row.keys())
            cur.execute("INSERT INTO vicidial_lists (" + ",".join(f"`{c}`" for c in cols) + ") VALUES (" +
                        ",".join(["%s"] * len(cols)) + ")", [row[c] for c in cols])
    finally:
        conn.close()
    log_change(ctx["user"], "lists", "copy", f"list={new_id}", old=f"from={src['list_id']}", new="settings only, no leads", request=request)
    return {"ok": True, "list_id": new_id, "list_name": name, "campaign_id": src["campaign_id"], "active": "N",
            "copied_from": src["list_id"], "note": "Settings copied, no leads. The list is off."}


SCRIPT_FIELDS = ["first_name", "last_name", "phone_number", "alt_phone", "address1", "city", "state",
                 "postal_code", "email", "vendor_lead_code", "comments", "fullname"]


def sanitize_script_html(text):
    """Scripts are shown inside the agent screen: drop anything that can run code."""
    t = text or ""
    t = re.sub(r"(?is)<\s*(script|iframe|object|embed|frame|frameset|meta|link|base|form)\b.*?(>.*?<\s*/\s*\1\s*>|/?>)", "", t)
    t = re.sub(r"(?is)<\s*/?\s*(script|iframe|object|embed|frame|frameset|meta|link|base|form)\b[^>]*>", "", t)
    t = re.sub(r"(?is)\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", t)
    t = re.sub(r"(?is)(href|src)\s*=\s*([\"']?)\s*(javascript|vbscript|data):[^\"'>\s]*\2", r"\1=\2#\2", t)
    return t


def _script_usage():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT campaign_id, campaign_script FROM vicidial_campaigns WHERE campaign_script IS NOT NULL AND campaign_script<>''")
            out = {}
            for r in cur.fetchall():
                out.setdefault(r["campaign_script"], set()).add(r["campaign_id"])
            return out
    finally:
        conn.close()


def _script_access(ctx, script_id, usage=None, row=None):
    """(visible, editable) for this account."""
    if ctx["role"] == "owner":
        return True, True
    usage = usage if usage is not None else _script_usage()
    used = usage.get(script_id, set())
    if row is None:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT user_group FROM vicidial_scripts WHERE script_id=%s", (script_id,))
                row = cur.fetchone() or {}
        finally:
            conn.close()
    mine = {c for c in used if can_see_campaign(ctx, c)}
    own_group = row.get("user_group") == ctx["user_group"]
    visible = bool(mine) or own_group
    editable = visible and (used == mine) and (own_group or bool(used))
    if script_id in archived_ids("script"):
        return False, False
    return visible, editable


@app.get("/api/scripts")
def scripts_list(ctx: dict = Depends(require_ctx)):
    usage = _script_usage()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT script_id, script_name, script_comments, active, user_group FROM vicidial_scripts ORDER BY script_id")
            rows = cur.fetchall()
    finally:
        conn.close()
    out = []
    arch = archived_ids("script")
    for r in rows:
        vis, ed = _script_access(ctx, r["script_id"], usage, r)
        if not vis and not (ctx["role"] == "owner"):
            continue
        used = usage.get(r["script_id"], set())
        out.append({"script_id": r["script_id"], "script_name": r["script_name"], "script_comments": r["script_comments"],
                    "active": r["active"], "editable": ed, "archived": r["script_id"] in arch,
                    "used_by": sorted(c for c in used if can_see_campaign(ctx, c)),
                    "shared_with_others": any(not can_see_campaign(ctx, c) for c in used)})
    return {"scripts": out, "fields": SCRIPT_FIELDS,
            "field_help": "Insert a lead field with --A--field_name--B--, for example --A--first_name--B--."}


@app.get("/api/scripts/{script_id}")
def script_get(script_id: str, ctx: dict = Depends(require_ctx)):
    vis, ed = _script_access(ctx, script_id)
    if not vis:
        raise HTTPException(status_code=403, detail="This script is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT script_id, script_name, script_comments, script_text, active FROM vicidial_scripts WHERE script_id=%s", (script_id,))
            r = cur.fetchone()
    finally:
        conn.close()
    if not r:
        raise HTTPException(status_code=404, detail="This script was not found.")
    return {**r, "editable": ed, "fields": SCRIPT_FIELDS}


class ScriptIn(BaseModel):
    script_name: str | None = None
    script_comments: str | None = None
    script_text: str | None = None


@app.put("/api/scripts/{script_id}")
def script_edit(script_id: str, body: ScriptIn, request: Request, ctx: dict = Depends(require_ctx)):
    vis, ed = _script_access(ctx, script_id)
    if not vis:
        raise HTTPException(status_code=403, detail="This script is not part of your account.")
    if not ed:
        raise HTTPException(status_code=403, detail="This script is also used by another account. Make a copy and edit the copy.")
    changes = {}
    if body.script_name is not None:
        v = body.script_name.strip()
        if not (2 <= len(v) <= 50):
            raise HTTPException(status_code=400, detail="The script name must be 2-50 characters.")
        changes["script_name"] = v
    if body.script_comments is not None:
        changes["script_comments"] = body.script_comments.strip()[:255]
    if body.script_text is not None:
        if len(body.script_text) > 60000:
            raise HTTPException(status_code=400, detail="The script text is too long.")
        changes["script_text"] = sanitize_script_html(body.script_text)
    if not changes:
        return {"ok": True, "changed": False}
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_scripts SET " + ", ".join(f"{k}=%s" for k in changes) + " WHERE script_id=%s",
                        (*changes.values(), script_id))
    finally:
        conn.close()
    log_change(ctx["user"], "scripts", "edit", script_id, new=", ".join(changes.keys()), request=request)
    return {"ok": True, "changed": True, "script_text": changes.get("script_text"),
            "cleaned": body.script_text is not None and changes.get("script_text") != body.script_text}


class ScriptCopyIn(BaseModel):
    script_name: str
    campaign_id: str | None = None


def _next_script_id(user_group):
    base = (re.sub(r"[^A-Z0-9]", "", (user_group or "OWN").upper())[:6] or "S") + "_S"
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            for n in range(1, 10000):
                sid = f"{base}{n:03d}"[:20]
                cur.execute("SELECT 1 FROM vicidial_scripts WHERE script_id=%s", (sid,))
                if not cur.fetchone():
                    return sid
    finally:
        conn.close()
    raise HTTPException(status_code=409, detail="No free script ID is left.")


@app.post("/api/scripts/{script_id}/copy")
def script_copy(script_id: str, body: ScriptCopyIn, request: Request, ctx: dict = Depends(require_ctx)):
    vis, _ed = _script_access(ctx, script_id)
    if not vis:
        raise HTTPException(status_code=403, detail="This script is not part of your account.")
    name = (body.script_name or "").strip()
    if not (2 <= len(name) <= 50):
        raise HTTPException(status_code=400, detail="The script name must be 2-50 characters.")
    if body.campaign_id:
        _camp_change_allowed(ctx, body.campaign_id)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT script_text, script_comments, script_color FROM vicidial_scripts WHERE script_id=%s", (script_id,))
            src = cur.fetchone()
            if not src:
                raise HTTPException(status_code=404, detail="This script was not found.")
            sid = _next_script_id(ctx["user_group"] if ctx["role"] != "owner" else "OWN")
            cur.execute("INSERT INTO vicidial_scripts (script_id, script_name, script_comments, script_text, active, user_group, script_color) "
                        "VALUES (%s,%s,%s,%s,'Y',%s,%s)", (sid, name, src["script_comments"], sanitize_script_html(src["script_text"]),
                                                          ctx["user_group"] if ctx["role"] != "owner" else "---ALL---", src["script_color"] or "white"))
            if body.campaign_id:
                cur.execute("UPDATE vicidial_campaigns SET campaign_script=%s WHERE campaign_id=%s", (sid, body.campaign_id))
    finally:
        conn.close()
    log_change(ctx["user"], "scripts", "copy", sid, old=f"from={script_id}", new=f"{name}{' -> ' + body.campaign_id if body.campaign_id else ''}", request=request)
    return {"ok": True, "script_id": sid, "script_name": name, "assigned_to": body.campaign_id}


class ScriptAssignIn(BaseModel):
    script_id: str


@app.post("/api/campaigns/{campaign_id}/script")
def campaign_set_script(campaign_id: str, body: ScriptAssignIn, request: Request, ctx: dict = Depends(require_ctx)):
    _camp_change_allowed(ctx, campaign_id)
    sid = (body.script_id or "").strip()
    if sid:
        vis, _ = _script_access(ctx, sid)
        if not vis:
            raise HTTPException(status_code=403, detail="This script is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_campaigns SET campaign_script=%s WHERE campaign_id=%s", (sid, campaign_id))
    finally:
        conn.close()
    log_change(ctx["user"], "campaigns", "script", campaign_id, new=sid or "(none)", request=request)
    return {"ok": True, "campaign_id": campaign_id, "script_id": sid}



# ---------------------------------------------------------------------------
# N1: campaign read-only summary, hopper now, change history
# ---------------------------------------------------------------------------
RECORDING_WORDS = {"NEVER": "Off", "ONDEMAND": "Agents start it by hand", "ALLCALLS": "Every call is recorded",
                   "ALLFORCE": "Every call is recorded (agents cannot stop it)"}


@app.get("/api/campaigns/{campaign_id}/summary")
def campaign_summary(campaign_id: str, ctx: dict = Depends(require_ctx)):
    if not can_see_campaign(ctx, campaign_id) or (ctx["role"] != "owner" and campaign_id in archived_ids("campaign")):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT adaptive_dropped_percentage, drop_call_seconds, campaign_recording, scheduled_callbacks, "
                        "wrapup_seconds, campaign_allow_inbound FROM vicidial_campaigns WHERE campaign_id=%s", (campaign_id,))
            c = cur.fetchone()
            if not c:
                raise HTTPException(status_code=404, detail="This campaign was not found.")
            cur.execute("SELECT COUNT(*) AS n FROM vicidial_hopper WHERE campaign_id=%s", (campaign_id,))
            hopper = int(cur.fetchone()["n"])
    finally:
        conn.close()
    wrap = int(c["wrapup_seconds"] or 0)
    return {
        "items": [
            {"label": "Dropped-call limit", "value": f"{c['adaptive_dropped_percentage']}% of answered calls"},
            {"label": "A call counts as dropped after", "value": f"{c['drop_call_seconds']} seconds without an agent"},
            {"label": "Recording", "value": RECORDING_WORDS.get(c["campaign_recording"], c["campaign_recording"])},
            {"label": "Callbacks", "value": "Agents can set callbacks" if c["scheduled_callbacks"] == "Y" else "Off"},
            {"label": "Wrap-up time after each call", "value": f"{wrap} seconds" if wrap else "None (agents go straight to the next call)"},
            {"label": "Inbound calls", "value": "Yes, this campaign also takes inbound calls" if c["campaign_allow_inbound"] == "Y" else "No"},
        ],
        "hopper_now": hopper,
        "hopper_note": "Leads waiting to be dialed right now." if hopper else "No leads are waiting. Check that a list is on and has new leads, and that the campaign is on.",
        "note": "Only the owner can change these settings.",
    }


@app.get("/api/campaigns/{campaign_id}/history")
def campaign_history(campaign_id: str, ctx: dict = Depends(require_ctx), limit: int = 30):
    if not can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    lists = [f"list={l['list_id']}" for l in visible_lists(ctx) if l["campaign_id"] == campaign_id]
    targets = [campaign_id] + lists
    ph = ",".join(["%s"] * len(targets))
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT changed_at, panel_user, area, action, target, old_value, new_value FROM change_log "
                        "WHERE area NOT IN ('security','owner') AND (target IN (" + ph + ") OR target LIKE %s) "
                        "ORDER BY id DESC LIMIT %s", (*targets, campaign_id + "/%", max(1, min(int(limit), 100))))
            rows = cur.fetchall()
    finally:
        conn.close()
    for r in rows:
        r["changed_at"] = r["changed_at"].isoformat(sep=" ") if r["changed_at"] else None
    return rows



# ---------------------------------------------------------------------------
# N2: inbound queues (in-groups) and phone numbers (DIDs), read-only for clients
# ---------------------------------------------------------------------------
AFTER_HOURS_WORDS = {"HANGUP": "The call is ended", "MESSAGE": "A recorded message is played",
                     "EXTENSION": "The call goes to another number", "VOICEMAIL": "The caller can leave a voicemail",
                     "IN_GROUP": "The call goes to another queue", "CALLMENU": "The caller hears a menu"}


def _call_time_text(call_time_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM vicidial_call_times WHERE call_time_id=%s", (call_time_id,))
            ct = cur.fetchone()
    finally:
        conn.close()
    if not ct:
        return []
    out = []
    for d in _DAYS:
        a, b = int(ct.get(f"ct_{d}_start") or 0), int(ct.get(f"ct_{d}_stop") or 0)
        if a == 0 and b == 0:
            a, b = int(ct["ct_default_start"] or 0), int(ct["ct_default_stop"] or 0)
        txt = "Closed" if a >= b else ("All day" if a == 0 and b >= 2400 else f"{_hhmm(a)} - {_hhmm(b)}")
        out.append({"day": d.capitalize(), "text": txt})
    return out


def client_ingroups(ctx):
    """In-groups used by the campaigns this account may see (owner: all)."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if ctx["role"] == "owner":
                cur.execute("SELECT group_id FROM vicidial_inbound_groups")
                return {r["group_id"] for r in cur.fetchall()}
            cur.execute("SELECT campaign_id, closer_campaigns FROM vicidial_campaigns")
            ids = set()
            arch = archived_ids("campaign")
            for r in cur.fetchall():
                if can_see_campaign(ctx, r["campaign_id"]) and r["campaign_id"] not in arch:
                    ids |= {t for t in (r["closer_campaigns"] or "").split() if t and t != "-"}
            return {i for i in ids if i not in SYSTEM_INGROUPS and not i.startswith("AGENTDIRECT")}
    finally:
        conn.close()


@app.get("/api/inbound")
def inbound_overview(ctx: dict = Depends(require_ctx)):
    groups = sorted(client_ingroups(ctx))
    if not groups:
        return {"queues": [], "numbers": [], "note": "No inbound queues are set up for your campaigns."}
    ph = ",".join(["%s"] * len(groups))
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT group_id, group_name, active, call_time_id, after_hours_action FROM vicidial_inbound_groups "
                        "WHERE group_id IN (" + ph + ") ORDER BY group_id", groups)
            qs = cur.fetchall()
            cur.execute("SELECT campaign_id, COUNT(*) AS n FROM vicidial_closer_log WHERE call_date >= CURDATE() "
                        "AND campaign_id IN (" + ph + ") GROUP BY campaign_id", groups)
            today = {r["campaign_id"]: int(r["n"]) for r in cur.fetchall()}
            cur.execute("SELECT campaign_id, COUNT(*) AS n FROM vicidial_auto_calls WHERE call_type='IN' AND status='LIVE' "
                        "AND campaign_id IN (" + ph + ") GROUP BY campaign_id", groups)
            waiting = {r["campaign_id"]: int(r["n"]) for r in cur.fetchall()}
            cur.execute("SELECT closer_campaigns FROM vicidial_live_agents")
            live = [r["closer_campaigns"] or "" for r in cur.fetchall()]
            cur.execute("SELECT closer_campaigns, number_of_lines FROM vicidial_remote_agents WHERE status='ACTIVE'")
            bots = cur.fetchall()
            cur.execute("SELECT did_pattern, did_description, did_active, group_id, record_call FROM vicidial_inbound_dids "
                        "WHERE did_route='IN_GROUP' AND group_id IN (" + ph + ") ORDER BY did_pattern", groups)
            dids = cur.fetchall()
    finally:
        conn.close()
    names = {q["group_id"]: q["group_name"] for q in qs}
    queues = [{"group_id": q["group_id"], "name": q["group_name"], "active": q["active"],
               "hours": _call_time_text(q["call_time_id"]),
               "after_hours": AFTER_HOURS_WORDS.get(q["after_hours_action"], q["after_hours_action"]),
               "calls_today": today.get(q["group_id"], 0), "waiting_now": waiting.get(q["group_id"], 0),
               "agents_now": sum(1 for c in live if q["group_id"] in c.split()),
               "bot_lines": sum(int(b["number_of_lines"] or 0) for b in bots if q["group_id"] in (b["closer_campaigns"] or "").split())}
              for q in qs]
    numbers = [{"number": d["did_pattern"], "description": d["did_description"] or "", "active": d["did_active"],
                "queue": names.get(d["group_id"], d["group_id"]),
                "recorded": {"Y": "Yes", "N": "No", "Y_QUEUESTOP": "Yes, until answered"}.get(d["record_call"], d["record_call"])}
               for d in dids]
    return {"queues": queues, "numbers": numbers, "note": "Only the owner can change queues and numbers."}



# ---------------------------------------------------------------------------
# N3: client turns its bots (remote agents) on/off and sets lines within the owner limit
# ---------------------------------------------------------------------------
def _remote_agent(ra_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT remote_agent_id, user_start, number_of_lines, campaign_id, status FROM vicidial_remote_agents "
                        "WHERE remote_agent_id=%s", (ra_id,))
            return cur.fetchone()
    finally:
        conn.close()


def _active_bot_lines(ctx, exclude_id=None):
    cf, cp = campaign_sql(ctx, "campaign_id")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(SUM(number_of_lines),0) AS n FROM vicidial_remote_agents WHERE status='ACTIVE' "
                        "AND remote_agent_id<>%s" + cf, [exclude_id or 0, *cp])
            return int(cur.fetchone()["n"])
    finally:
        conn.close()


def _bot_guard(ctx, ra_id, what):
    """what = "status" (needs 'Allow bot on/off') or "lines" (needs a max bot lines limit)."""
    ra = _remote_agent(ra_id)
    if not ra or not can_see_campaign(ctx, ra["campaign_id"] or ""):
        raise HTTPException(status_code=403, detail="This bot is not part of your account.")
    _camp_change_allowed(ctx, ra["campaign_id"])
    if ctx["role"] == "owner":
        return ra, None
    cl = client_limits(ctx["user_group"])
    lim = cl.get("max_bot_lines")
    if what == "status" and not cl.get("allow_bot_toggle"):
        raise HTTPException(status_code=403, detail="Your account manager has not allowed turning bots on/off for your account.")
    if what == "lines" and lim is None:
        raise HTTPException(status_code=403, detail="Your account manager has not allowed bot line changes for your account.")
    return ra, lim


def _set_bot(ra_id, **cols):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_remote_agents SET " + ", ".join(f"{k}=%s" for k in cols) +
                        " WHERE remote_agent_id=%s", (*cols.values(), ra_id))
    finally:
        conn.close()


class BotStatusIn(BaseModel):
    active: bool


@app.post("/api/remote_agents/{ra_id}/status")
def bot_status(ra_id: int, body: BotStatusIn, request: Request, ctx: dict = Depends(require_ctx)):
    ra, lim = _bot_guard(ctx, ra_id, "status")
    new = "ACTIVE" if body.active else "INACTIVE"
    if new == "ACTIVE" and lim is not None and _active_bot_lines(ctx, ra_id) + int(ra["number_of_lines"] or 0) > lim:
        raise HTTPException(status_code=409, detail=f"Turning this bot on would use more than your {lim} bot lines. Lower its lines or turn another bot off first.")
    _set_bot(ra_id, status=new)
    log_change(ctx["user"], "remote_agents", "status", f"bot={ra['user_start']}", old=ra["status"], new=new, request=request)
    return {"ok": True, "id": ra_id, "status": new, "note": "Changes go live within 30 seconds."}


class BotLinesIn(BaseModel):
    lines: int


@app.post("/api/remote_agents/{ra_id}/lines")
def bot_lines(ra_id: int, body: BotLinesIn, request: Request, ctx: dict = Depends(require_ctx)):
    ra, lim = _bot_guard(ctx, ra_id, "lines")
    if not (1 <= body.lines <= 100):
        raise HTTPException(status_code=400, detail="Lines must be 1-100.")
    if lim is not None and ra["status"] == "ACTIVE" and _active_bot_lines(ctx, ra_id) + body.lines > lim:
        raise HTTPException(status_code=409, detail=f"That is more than your {lim} bot lines in total.")
    _set_bot(ra_id, number_of_lines=body.lines)
    log_change(ctx["user"], "remote_agents", "lines", f"bot={ra['user_start']}", old=ra["number_of_lines"], new=body.lines, request=request)
    return {"ok": True, "id": ra_id, "lines": body.lines, "note": "Changes go live within 30 seconds."}



# ---------------------------------------------------------------------------
# B4: getting started (first steps for a new client)
# ---------------------------------------------------------------------------
@app.get("/api/getting-started")
def getting_started(ctx: dict = Depends(require_ctx)):
    if ctx["role"] == "owner":
        return owner_getting_started()
    lists = [l for l in visible_lists(ctx) if not l.get("archived")]
    leads = sum(l["total_leads"] for l in lists)
    on_lists = [l for l in lists if l["active"] == "Y"]
    agents = count_agents_in_group(ctx["user_group"])
    camps = list_campaigns(ctx)
    on = sum(1 for c in camps if c["active"] == "Y" and not c.get("archived"))
    if not leads:
        lead_text, lead_done = "Upload a CSV file of phone numbers on the Leads screen, then turn the list on.", False
    elif not on_lists:
        best = max(lists, key=lambda l: (l["new_leads"], l["total_leads"]))
        lead_text = f"{leads} leads loaded, but no list is on. Turn list {best['list_id']} ({best['list_name']}) on in Leads."
        lead_done = False
    elif sum(l["new_leads"] for l in on_lists) == 0:
        lead_text = (f"{len(on_lists)} list(s) on, but none has leads left to call. Upload more leads, "
                     "or reset a list in Leads to call it again.")
        lead_done = False
    else:
        lead_text = f"{sum(l['new_leads'] for l in on_lists)} leads ready to call in {len(on_lists)} list(s) that are on."
        lead_done = True
    steps = [
        {"key": "leads", "title": "Add leads", "done": lead_done, "text": lead_text, "go": "leads"},
        {"key": "agents", "title": "Check your agents", "done": agents > 0,
         "text": (f"{agents} active agent(s) in your team (managers not counted)." if agents else
                  "Add at least one agent on the Users screen. They choose their own password at the first sign-in."),
         "go": "users"},
        {"key": "campaign", "title": "Turn the campaign on", "done": on > 0,
         "text": (f"{on} campaign(s) on." if on else "When leads and agents are ready, turn your campaign on with the switch below."),
         "go": "campaigns"},
    ]
    return {"steps": steps, "all_done": all(x["done"] for x in steps)}



# ---------------------------------------------------------------------------
# C1: owner carriers (guided add, edit, copy, on/off, archive, health check).
# Owner only: carriers never appear in any client API.
# Safety:
#  - Only carriers made in the panel (row in carrier_meta) can be changed here.
#    Carriers made in VICIdial admin (for example the bot trunks) are read-only.
#  - New and copied carriers always start OFF.
#  - The panel never reloads Asterisk by itself. It only asks VICIdial to rebuild
#    the Asterisk config (servers.rebuild_conf_files='Y') when the owner has
#    turned on the "carrier_apply" setting. With it off, changes are saved and
#    Asterisk picks them up at the next config rebuild VICIdial does anyway.
#  - Secrets are never returned, logged or stored outside the VICIdial row.
# ---------------------------------------------------------------------------
CARRIER_CODECS = ("ulaw", "alaw", "g729", "gsm")
CARRIER_DTMF = ("rfc2833", "inband", "info")
SIP_CONF = os.environ.get("SIP_CONF", "/etc/asterisk/sip-vicidial.conf")
_SECRET_RE = re.compile(r"^(\s*(?:secret|md5secret|password|remotesecret)\s*=).*$", re.I | re.M)


def _owner_only(ctx):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can manage carriers.")


def _carrier_rows(where="1=1", args=()):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT carrier_id, carrier_name, carrier_description, registration_string, account_entry, "
                        "protocol, dialplan_entry, server_ip, active, user_group FROM vicidial_server_carriers "
                        f"WHERE {where} ORDER BY carrier_id", args)
            return cur.fetchall()
    finally:
        conn.close()


def _carrier_meta_all():
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM carrier_meta")
            return {r["carrier_id"]: r for r in cur.fetchall()}
    finally:
        conn.close()


def _peers(account_entry):
    return re.findall(r"^\s*\[([^\]\s]+)\]", (account_entry or "").replace("\\n", "\n"), re.M)


def _hosts(account_entry):
    return re.findall(r"^\s*host\s*=\s*(\S+)", (account_entry or "").replace("\\n", "\n"), re.M | re.I)


def _prefixes(dialplan_entry):
    """Literal leading digits of every exten pattern, e.g. _99X. -> 99."""
    out = []
    for pat in re.findall(r"exten\s*=>\s*(_?[0-9A-Za-z#*.\[\]-]+)\s*,", dialplan_entry or "", re.I):
        lit = re.match(r"_?([0-9#*]*)", pat).group(1)
        if lit and lit not in out:
            out.append(lit)
    return out


def _secret_of(account_entry):
    m = re.search(r"^\s*secret\s*=\s*(.*)$", account_entry or "", re.M | re.I)
    return m.group(1).strip() if m else ""


def _mask(text):
    text = _SECRET_RE.sub(r"\1***", text or "")
    return re.sub(r"(register\s*=>\s*[^:@\s]+):[^@\s]+@", r"\1:***@", text, flags=re.I)


def _sip_conf_peers():
    try:
        with open(SIP_CONF, encoding="utf-8", errors="replace") as f:
            return set(re.findall(r"^\s*\[([^\]\s]+)\]", f.read(), re.M))
    except OSError:
        return None


class CarrierIn(BaseModel):
    carrier_id: str | None = None      # create/copy only
    carrier_name: str
    carrier_description: str = ""
    host: str
    port: int = 5060
    auth: str = "ip"                   # ip | register
    username: str = ""
    secret: str = ""                   # blank on edit = keep
    codecs: list[str] = ["ulaw"]
    dtmf: str = "rfc2833"
    prefix: str
    strip: int | None = None           # digits removed before dialing; default = len(prefix)
    add_digits: str = ""               # tech prefix sent to the carrier, e.g. 1122#
    server_ip: str = "0.0.0.0"


def _check_carrier(body: CarrierIn, carrier_id, creating, old_secret=""):
    errs = []
    if creating and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,14}", carrier_id or ""):
        errs.append("Carrier ID: 2-15 letters, digits or _, starting with a letter.")
    name = (body.carrier_name or "").strip()
    if not (2 <= len(name) <= 50):
        errs.append("Carrier name: 2-50 characters.")
    host = (body.host or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host):
        errs.append("Host: an IP address or host name.")
    if not (1 <= int(body.port or 0) <= 65535):
        errs.append("Port: 1-65535.")
    if body.auth not in ("ip", "register"):
        errs.append("Sign-in: choose 'by IP' or 'username and password'.")
    secret = body.secret or ""
    if body.auth == "register":
        if not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,64}", body.username or ""):
            errs.append("Username: 1-64 letters, digits or _ . @ + -.")
        if secret and not re.fullmatch(r"[^\s;\[\]\\:@]{8,64}", secret):
            errs.append("Password: 8-64 characters, no spaces and none of ; [ ] \\ : @.")
        if not secret and not old_secret:
            errs.append("Password is needed for 'username and password' sign-in.")
    codecs = [c for c in body.codecs if c in CARRIER_CODECS]
    if not codecs or len(codecs) != len(body.codecs):
        errs.append("Codecs: choose from " + ", ".join(CARRIER_CODECS) + ".")
    if body.dtmf not in CARRIER_DTMF:
        errs.append("DTMF: choose from " + ", ".join(CARRIER_DTMF) + ".")
    prefix = (body.prefix or "").strip()
    if not re.fullmatch(r"[0-9]{1,6}", prefix):
        errs.append("Dial prefix: 1-6 digits.")
    strip = len(prefix) if body.strip is None else int(body.strip)
    if not (0 <= strip <= len(prefix)):
        errs.append("Digits to remove: 0 up to the length of the dial prefix.")
    if not re.fullmatch(r"[0-9#*+]{0,10}", body.add_digits or ""):
        errs.append("Digits to add: up to 10 of 0-9 # * +.")
    if body.server_ip != "0.0.0.0" and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", body.server_ip or ""):
        errs.append("Server: 0.0.0.0 (all servers) or a server IP.")
    if len(body.carrier_description or "") > 255:
        errs.append("Description: at most 255 characters.")
    if errs:
        raise HTTPException(status_code=400, detail=" ".join(errs))
    return {"name": name, "host": host, "codecs": codecs, "prefix": prefix, "strip": strip,
            "secret": secret or old_secret}


def _prefix_clash(prefix, carrier_id, only_active):
    """Another carrier already dials numbers starting with (or covering) this prefix."""
    archived = archived_ids("carrier")
    for r in _carrier_rows():
        if r["carrier_id"] == carrier_id or r["carrier_id"] in archived or (only_active and r["active"] != "Y"):
            continue
        for p in _prefixes(r["dialplan_entry"]):
            if p.startswith(prefix) or prefix.startswith(p):
                return r["carrier_id"], p
    return None


def _peer_clash(peer, carrier_id):
    for r in _carrier_rows():
        if r["carrier_id"] != carrier_id and peer in _peers(r["account_entry"]):
            return True
    own = _sip_conf_peers() or set()
    mine = set()
    for r in _carrier_rows("carrier_id=%s", (carrier_id,)):
        mine = set(_peers(r["account_entry"]))
    return peer in (own - mine)


def _build_carrier(carrier_id, body: CarrierIn, v):
    lines = [f"[{carrier_id}]", "type=peer", f"host={v['host']}", f"port={int(body.port)}",
             "context=trunkinbound", "disallow=all", "allow=" + ",".join(v["codecs"]),
             f"dtmfmode={body.dtmf}", "insecure=port,invite", "canreinvite=no", "qualify=yes", "qualifyfreq=30"]
    reg = ""
    if body.auth == "register":
        lines += [f"username={body.username}", f"defaultuser={body.username}", f"fromuser={body.username}",
                  f"secret={v['secret']}"]
        reg = f"register => {body.username}:{v['secret']}@{v['host']}:{int(body.port)}/{body.username}"
    p = v["prefix"]
    dial = f"SIP/{body.add_digits}${{EXTEN:{v['strip']}}}@{carrier_id}"
    plan = "\n".join([f"exten => _{p}X.,1,AGI(agi://127.0.0.1:4577/call_log)",
                      f"exten => _{p}X.,n,Dial({dial},,tTo)",
                      f"exten => _{p}X.,n,Hangup()"])
    return "\n".join(lines), reg, plan


def _save_meta(carrier_id, body: CarrierIn, v, user, creating):
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            vals = (body.host.strip(), int(body.port), body.auth, body.username if body.auth == "register" else "",
                    ",".join(v["codecs"]), body.dtmf, v["prefix"], v["strip"], body.add_digits or "", datetime.now(), user)
            if creating:
                cur.execute("INSERT INTO carrier_meta (carrier_id, host, port, auth, username, codecs, dtmf, prefix, strip, "
                            "add_digits, updated_at, updated_by, created_at, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (carrier_id,) + vals + (datetime.now(), user))
            else:
                cur.execute("UPDATE carrier_meta SET host=%s, port=%s, auth=%s, username=%s, codecs=%s, dtmf=%s, prefix=%s, "
                            "strip=%s, add_digits=%s, updated_at=%s, updated_by=%s WHERE carrier_id=%s", vals + (carrier_id,))
    finally:
        conn.close()


def _carrier_apply(server_ip, user, request, what):
    """Ask VICIdial to rebuild the Asterisk config, only when the owner turned this on."""
    if get_setting("carrier_apply", "0") != "1":
        return False
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if server_ip and server_ip != "0.0.0.0":
                cur.execute("UPDATE servers SET rebuild_conf_files='Y' WHERE server_ip=%s", (server_ip,))
            else:
                cur.execute("UPDATE servers SET rebuild_conf_files='Y' WHERE active_asterisk_server='Y'")
    finally:
        conn.close()
    log_change(user, "carriers", "apply", what, new="asked VICIdial to rebuild Asterisk config", request=request)
    return True


def _managed(carrier_id):
    rows = _carrier_rows("carrier_id=%s", (carrier_id,))
    if not rows:
        raise HTTPException(status_code=404, detail="This carrier was not found.")
    meta = _carrier_meta_all().get(carrier_id)
    if not meta:
        raise HTTPException(status_code=403, detail="This carrier was made in VICIdial admin, so the panel only shows it. "
                                                    "Change it in VICIdial admin (bot trunks: only after the bot team agrees).")
    return rows[0], meta


def _apply_note(applied):
    return ("Saved. VICIdial will rebuild the Asterisk config within about a minute." if applied else
            "Saved. Asterisk is not reloaded by the panel: the change goes live at the next Asterisk config rebuild "
            "(or turn on 'Apply carrier changes right away').")


@app.get("/api/owner/carriers")
def owner_carriers(ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    meta = _carrier_meta_all()
    loaded = _sip_conf_peers()
    archived = archived_ids("carrier")
    out = []
    for r in _carrier_rows():
        peers = _peers(r["account_entry"])
        m = meta.get(r["carrier_id"])
        if loaded is None:
            live = None
        else:
            live = bool(peers) and all(p in loaded for p in peers)
        item = {"carrier_id": r["carrier_id"], "carrier_name": r["carrier_name"] or "",
                "carrier_description": r["carrier_description"] or "", "protocol": r["protocol"],
                "server_ip": r["server_ip"], "active": r["active"] == "Y", "peers": peers,
                "hosts": _hosts(r["account_entry"]), "prefixes": _prefixes(r["dialplan_entry"]),
                "managed": bool(m), "archived": r["carrier_id"] in archived,
                "in_asterisk": live,
                "account_entry": _mask((r["account_entry"] or "").replace("\\n", "\n")),
                "registration": _mask(r["registration_string"] or ""),
                "dialplan_entry": (r["dialplan_entry"] or "").replace("\\n", "\n")}
        if m:
            item["form"] = {"host": m["host"], "port": m["port"], "auth": m["auth"], "username": m["username"],
                            "codecs": (m["codecs"] or "ulaw").split(","), "dtmf": m["dtmf"], "prefix": m["prefix"],
                            "strip": m["strip"], "add_digits": m["add_digits"], "has_secret": bool(_secret_of(r["account_entry"]))}
        out.append(item)
    return {"carriers": out, "apply_on": get_setting("carrier_apply", "0") == "1"}


@app.post("/api/owner/carriers")
def owner_carrier_create(body: CarrierIn, request: Request, ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    cid = (body.carrier_id or "").strip()
    v = _check_carrier(body, cid, True)
    if _carrier_rows("carrier_id=%s", (cid,)):
        raise HTTPException(status_code=409, detail="That carrier ID is already used.")
    if _peer_clash(cid, cid):
        raise HTTPException(status_code=409, detail="A phone or trunk with that name already exists in Asterisk; pick another carrier ID.")
    clash = _prefix_clash(v["prefix"], cid, only_active=False)
    if clash:
        raise HTTPException(status_code=409, detail=f"Carrier {clash[0]} already dials numbers starting with {clash[1]}; "
                                                    "choose a dial prefix that does not overlap.")
    account, reg, plan = _build_carrier(cid, body, v)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO vicidial_server_carriers (carrier_id, carrier_name, registration_string, template_id, "
                        "account_entry, protocol, globals_string, dialplan_entry, server_ip, active, carrier_description, user_group) "
                        "VALUES (%s,%s,%s,'--NONE--',%s,'SIP','',%s,%s,'N',%s,'---ALL---')",
                        (cid, v["name"], reg, account, plan, body.server_ip, (body.carrier_description or "").strip()))
    finally:
        conn.close()
    _save_meta(cid, body, v, ctx["user"], True)
    log_change(ctx["user"], "carriers", "create", cid,
               new=f"host={v['host']}:{body.port} prefix={v['prefix']} auth={body.auth} off", request=request)
    return {"ok": True, "carrier_id": cid, "active": False,
            "note": "Carrier saved and OFF. Run the health check, then turn it on when ready."}


@app.put("/api/owner/carriers/{carrier_id}")
def owner_carrier_edit(carrier_id: str, body: CarrierIn, request: Request, ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    row, meta = _managed(carrier_id)
    v = _check_carrier(body, carrier_id, False, old_secret=_secret_of(row["account_entry"]) if body.auth == "register" else "")
    clash = _prefix_clash(v["prefix"], carrier_id, only_active=False)
    if clash:
        raise HTTPException(status_code=409, detail=f"Carrier {clash[0]} already dials numbers starting with {clash[1]}; "
                                                    "choose a dial prefix that does not overlap.")
    account, reg, plan = _build_carrier(carrier_id, body, v)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_server_carriers SET carrier_name=%s, carrier_description=%s, registration_string=%s, "
                        "account_entry=%s, dialplan_entry=%s, server_ip=%s WHERE carrier_id=%s",
                        (v["name"], (body.carrier_description or "").strip(), reg, account, plan, body.server_ip, carrier_id))
    finally:
        conn.close()
    _save_meta(carrier_id, body, v, ctx["user"], False)
    changed = [k for k, old, new in (("host", meta["host"], v["host"]), ("port", meta["port"], int(body.port)),
                                      ("auth", meta["auth"], body.auth), ("prefix", meta["prefix"], v["prefix"]),
                                      ("codecs", meta["codecs"], ",".join(v["codecs"])), ("dtmf", meta["dtmf"], body.dtmf))
               if str(old) != str(new)] + (["password"] if body.secret else [])
    log_change(ctx["user"], "carriers", "edit", carrier_id, new="changed: " + (", ".join(changed) or "name/description"),
               request=request)
    applied = _carrier_apply(row["server_ip"], ctx["user"], request, carrier_id) if row["active"] == "Y" else False
    return {"ok": True, "note": _apply_note(applied) if row["active"] == "Y" else "Saved. The carrier is off."}


class CarrierCopyIn(BaseModel):
    carrier_id: str
    carrier_name: str
    prefix: str


@app.post("/api/owner/carriers/{carrier_id}/copy")
def owner_carrier_copy(carrier_id: str, body: CarrierCopyIn, request: Request, ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    row, meta = _managed(carrier_id)
    src = CarrierIn(carrier_id=body.carrier_id, carrier_name=body.carrier_name, carrier_description=f"Copy of {carrier_id}",
                    host=meta["host"], port=meta["port"], auth=meta["auth"], username=meta["username"] or "",
                    secret=_secret_of(row["account_entry"]) if meta["auth"] == "register" else "",
                    codecs=(meta["codecs"] or "ulaw").split(","), dtmf=meta["dtmf"], prefix=body.prefix,
                    strip=min(meta["strip"], len(body.prefix)) if meta["strip"] != len(meta["prefix"]) else len(body.prefix),
                    add_digits=meta["add_digits"] or "", server_ip=row["server_ip"])
    r = owner_carrier_create(src, request, ctx)
    log_change(ctx["user"], "carriers", "copy", body.carrier_id, old=f"from={carrier_id}", new="off", request=request)
    return r


class CarrierActiveIn(BaseModel):
    active: bool


@app.post("/api/owner/carriers/{carrier_id}/active")
def owner_carrier_active(carrier_id: str, body: CarrierActiveIn, request: Request, ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    row, meta = _managed(carrier_id)
    if carrier_id in archived_ids("carrier") and body.active:
        raise HTTPException(status_code=409, detail="This carrier is archived. Restore it first.")
    if body.active:
        clash = _prefix_clash(meta["prefix"], carrier_id, only_active=True)
        if clash:
            raise HTTPException(status_code=409, detail=f"Carrier {clash[0]} is on and already dials numbers starting with "
                                                        f"{clash[1]}; turn it off or change this carrier's prefix first.")
    new = "Y" if body.active else "N"
    if row["active"] == new:
        return {"ok": True, "active": body.active, "note": "No change."}
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_server_carriers SET active=%s WHERE carrier_id=%s", (new, carrier_id))
    finally:
        conn.close()
    log_change(ctx["user"], "carriers", "on" if body.active else "off", carrier_id, old=row["active"], new=new, request=request)
    applied = _carrier_apply(row["server_ip"], ctx["user"], request, carrier_id)
    return {"ok": True, "active": body.active, "note": _apply_note(applied)}


@app.get("/api/owner/carriers/{carrier_id}/health")
def owner_carrier_health(carrier_id: str, ctx: dict = Depends(require_ctx)):
    """Read-only: config checks plus recent call results from vicidial_carrier_log. Never touches Asterisk or AMI."""
    _owner_only(ctx)
    rows = _carrier_rows("carrier_id=%s", (carrier_id,))
    if not rows:
        raise HTTPException(status_code=404, detail="This carrier was not found.")
    r = rows[0]
    peers = _peers(r["account_entry"])
    loaded = _sip_conf_peers()
    checks = []

    def chk(ok, text):
        checks.append({"ok": ok, "text": text})

    chk(bool(peers), f"Trunk entries found: {', '.join(peers) or 'none'}")
    hosts = _hosts(r["account_entry"])
    chk(bool(hosts), f"Carrier address set: {', '.join(hosts) or 'missing'}")
    prefixes = _prefixes(r["dialplan_entry"])
    chk(bool(prefixes) and "Dial(" in (r["dialplan_entry"] or ""), f"Dial rule found for prefix {', '.join(prefixes) or 'none'}")
    for p in prefixes:
        clash = _prefix_clash(p, carrier_id, only_active=True)
        chk(not clash, f"Prefix {p}: " + (f"overlaps with carrier {clash[0]} ({clash[1]}), which is on" if clash else "no overlap with carriers that are on"))
    if loaded is None:
        chk(None, "Could not read the Asterisk config file to see if the trunk is loaded.")
    else:
        inconf = [p for p in peers if p in loaded]
        if r["active"] == "Y":
            chk(len(inconf) == len(peers), "In Asterisk config: " + ("yes" if len(inconf) == len(peers) else
                "not yet, waiting for the next config rebuild"))
        else:
            chk(not inconf, "Carrier is off. " + ("Still in the Asterisk config until the next rebuild." if inconf else "Not in the Asterisk config."))
    windows = {}
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            like = [f"SIP/{p}-%" for p in peers] or ["-none-"]
            cond = " OR ".join(["channel LIKE %s"] * len(like))
            for label, hours in (("last_hour", 1), ("last_24h", 24), ("last_7d", 168)):
                cur.execute(f"SELECT dialstatus, COUNT(*) AS n FROM vicidial_carrier_log WHERE call_date >= %s AND ({cond}) "
                            "GROUP BY dialstatus", [datetime.now() - timedelta(hours=hours)] + like)
                st = {(x["dialstatus"] or "?"): int(x["n"]) for x in cur.fetchall()}
                total = sum(st.values())
                windows[label] = {"calls": total, "answered": st.get("ANSWER", 0),
                                  "answer_pct": round(100.0 * st.get("ANSWER", 0) / total, 1) if total else None,
                                  "failed": st.get("CHANUNAVAIL", 0) + st.get("CONGESTION", 0), "by_status": st}
            cur.execute(f"SELECT sip_hangup_cause AS code, sip_hangup_reason AS reason, COUNT(*) AS n FROM vicidial_carrier_log "
                        f"WHERE call_date >= %s AND ({cond}) GROUP BY 1,2 ORDER BY n DESC LIMIT 5",
                        [datetime.now() - timedelta(hours=24)] + like)
            reasons = [{"code": x["code"], "reason": x["reason"] or "", "calls": int(x["n"])} for x in cur.fetchall()]
            cur.execute(f"SELECT MAX(call_date) AS last FROM vicidial_carrier_log WHERE ({cond})", like)
            last = cur.fetchone()["last"]
    finally:
        conn.close()
    d = windows["last_hour"]
    if d["calls"] >= 20 and d["failed"] / d["calls"] > 0.3:
        chk(False, f"Last hour: {d['failed']} of {d['calls']} calls could not reach the carrier (unavailable or congestion).")
    elif d["calls"]:
        chk(True, f"Last hour: {d['calls']} calls, {d['answered']} answered.")
    else:
        chk(None, "No calls through this carrier in the last hour.")
    return {"carrier_id": carrier_id, "active": r["active"] == "Y", "checks": checks, "calls": windows,
            "top_reasons_24h": reasons, "last_call": last.isoformat(sep=" ") if last else None,
            "note": "Trunk sign-in (registration) status is not checked: that needs Asterisk itself, which the panel does not touch."}


class CarrierApplyIn(BaseModel):
    on: bool


@app.put("/api/owner/carrier-apply")
def owner_carrier_apply_setting(body: CarrierApplyIn, request: Request, ctx: dict = Depends(require_ctx)):
    _owner_only(ctx)
    old = get_setting("carrier_apply", "0")
    set_setting("carrier_apply", "1" if body.on else "0", ctx["user"])
    log_change(ctx["user"], "carriers", "apply_setting", "carrier_apply", old=old, new="1" if body.on else "0", request=request)
    return {"ok": True, "on": body.on}


# ---------------------------------------------------------------------------
# B1: owner moves a list whose campaign is missing (orphan) to a real campaign
# ---------------------------------------------------------------------------
class ListMoveIn(BaseModel):
    campaign_id: str


@app.post("/api/owner/lists/{list_id}/campaign")
def owner_list_move(list_id: str, body: ListMoveIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can move a list to another campaign.")
    lst = get_list(re.sub(r"\D", "", list_id))
    if not lst:
        raise HTTPException(status_code=404, detail="This list was not found.")
    if not _campaign_exists(body.campaign_id):
        raise HTTPException(status_code=404, detail="That campaign was not found.")
    if lst["active"] == "Y":
        raise HTTPException(status_code=409, detail="Turn the list off first, so it is not dialed while it moves.")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE vicidial_lists SET campaign_id=%s WHERE list_id=%s",
                        (body.campaign_id, lst["list_id"]))
    finally:
        conn.close()
    log_change(ctx["user"], "lists", "move", f"list={lst['list_id']}", old=lst["campaign_id"], new=body.campaign_id, request=request)
    return {"ok": True, "list_id": lst["list_id"], "campaign_id": body.campaign_id, "active": "N"}


def owner_getting_started():
    groups = registered_client_groups()
    agents = sum(count_agents_in_group(g) for g in groups)
    tpls = [t for t in templates_all() if not t["archived"]]
    ready = [g for g in groups if client_readiness(g)["ready"]]
    steps = [
        {"key": "clients", "title": "Set up a client", "done": bool(groups),
         "text": (f"{len(groups)} client(s): {', '.join(groups)}." if groups else "Owner area -> New client."), "go": "owner"},
        {"key": "templates", "title": "Make a campaign template", "done": bool(tpls),
         "text": (f"{len(tpls)} template(s)." if tpls else "Owner area -> Campaign templates: save one from a campaign, then allow it for the client."), "go": "owner"},
        {"key": "agents", "title": "Client agents", "done": agents > 0,
         "text": f"{agents} active agent(s) in client groups (managers not counted).", "go": "users"},
        {"key": "ready", "title": "Client ready for handover", "done": bool(groups) and len(ready) == len(groups),
         "text": f"{len(ready)} of {len(groups)} client(s) pass the readiness checklist (Owner area -> Clients).", "go": "owner"},
    ]
    return {"steps": steps, "all_done": all(x["done"] for x in steps)}


def client_readiness(user_group):
    """C5: the checklist the team ticks before a client is handed over."""
    lim = client_limits(user_group)
    camps = sorted(c for c in (group_campaigns(user_group) or set()) if _campaign_exists(c) and c not in archived_ids("campaign"))
    tpls = {t["template_id"] for t in templates_all() if not t["archived"]}
    allowed_tpl = [t for t in lim["allowed_templates"] if t in tpls]
    lists_in_range, bots, scripted = 0, 0, 0
    if camps:
        ph = ",".join(["%s"] * len(camps))
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                if lim["list_id_min"] is not None:
                    cur.execute("SELECT COUNT(*) AS n FROM vicidial_lists WHERE campaign_id IN (" + ph + ") AND list_id BETWEEN %s AND %s",
                                camps + [lim["list_id_min"], lim["list_id_max"]])
                    lists_in_range = int(cur.fetchone()["n"])
                cur.execute("SELECT COUNT(*) AS n FROM vicidial_remote_agents WHERE campaign_id IN (" + ph + ")", camps)
                bots = int(cur.fetchone()["n"])
                cur.execute("SELECT COUNT(*) AS n FROM vicidial_campaigns WHERE campaign_id IN (" + ph + ") "
                            "AND campaign_script IS NOT NULL AND campaign_script NOT IN ('', 'NONE')", camps)
                scripted = int(cur.fetchone()["n"])
        finally:
            conn.close()
    agents = count_agents_in_group(user_group)
    bot_allowed = bool(lim.get("allow_bot_toggle")) or lim["max_bot_lines"] is not None
    items = [
        ("group", "Client group set up (fixed campaigns, not 'all')", client_registered(user_group) and group_campaigns(user_group) is not None,
         "Owner area -> Clients: give the group a fixed campaign list."),
        ("campaign", f"Campaign assigned ({', '.join(camps) or 'none'})", bool(camps), "Allow at least one campaign for this client."),
        ("template", f"Template allowed ({', '.join(allowed_tpl) or 'none'})", bool(allowed_tpl),
         "Campaign templates: save one, then tick it under this client's Templates."),
        ("lists", (f"List numbers {lim['list_id_min']}-{lim['list_id_max']}, {lists_in_range} list(s) in range"
                   if lim["list_id_min"] is not None else "List numbers not set"),
         lim["list_id_min"] is not None and lists_in_range > 0, "Set a list number range, then create or move a list into it."),
        ("bot", f"Bot assigned ({bots}) and allowed ({'yes' if bot_allowed else 'no'})", bots > 0 and bot_allowed,
         "Assign a bot to a client campaign and allow bot on/off or line changes."),
        ("script", f"Call script on a campaign ({scripted})", scripted > 0, "Give the client a starter script."),
        ("agents", f"Agents ({agents})", agents > 0, "Add at least one agent (level 1) in this group."),
        ("timezone", f"Time zone ({lim.get('timezone') or 'not set'})", bool(lim.get("timezone")), "Set the client's time zone."),
    ]
    out = [{"key": k, "label": lbl, "ok": bool(ok), "fix": fix} for k, lbl, ok, fix in items]
    return {"user_group": user_group, "ready": all(i["ok"] for i in out), "items": out}


# ---------------------------------------------------------------------------
# B5: read a value back from VICIdial after a change, so the screen can show
# "pending" until the dialer really has it (same permission rules as the change)
# ---------------------------------------------------------------------------
@app.get("/api/verify")
def verify_value(kind: str, item: str, extra: str = "", ctx: dict = Depends(require_ctx)):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if kind == "campaign_active":
                if not can_see_campaign(ctx, item):
                    raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
                cur.execute("SELECT active AS v FROM vicidial_campaigns WHERE campaign_id=%s", (item,))
            elif kind == "campaign_dial_level":
                if not can_see_campaign(ctx, item):
                    raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
                cur.execute("SELECT auto_dial_level AS v FROM vicidial_campaigns WHERE campaign_id=%s", (item,))
            elif kind == "list_active":
                lst = get_list(re.sub(r"\D", "", item))
                if not lst or not can_see_campaign(ctx, lst["campaign_id"]):
                    raise HTTPException(status_code=403, detail="This list is not part of your account.")
                cur.execute("SELECT active AS v FROM vicidial_lists WHERE list_id=%s", (lst["list_id"],))
            elif kind == "hopper":
                if not can_see_campaign(ctx, item):
                    raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
                cur.execute("SELECT COUNT(*) AS v FROM vicidial_hopper WHERE campaign_id=%s", (item,))
            elif kind == "bot":
                ra = _remote_agent(int(re.sub(r"\D", "", item) or 0))
                if not ra or not can_see_campaign(ctx, ra["campaign_id"]):
                    raise HTTPException(status_code=403, detail="This bot is not part of your account.")
                cur.execute("SELECT CONCAT(status, '/', number_of_lines) AS v FROM vicidial_remote_agents WHERE remote_agent_id=%s",
                            (ra["remote_agent_id"],))
            elif kind == "user_active":
                t = fetch_target_user(item)
                if not t or not can_manage(ctx, t):
                    raise HTTPException(status_code=403, detail="This user is not part of your account.")
                cur.execute("SELECT active AS v FROM vicidial_users WHERE user=%s", (item,))
            elif kind == "dnc":
                if not can_see_campaign(ctx, item):
                    raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
                cur.execute("SELECT COUNT(*) AS v FROM vicidial_campaign_dnc WHERE campaign_id=%s AND phone_number=%s",
                            (item, re.sub(r"\D", "", extra)))
            else:
                raise HTTPException(status_code=400, detail="Unknown check.")
            r = cur.fetchone()
    finally:
        conn.close()
    return {"kind": kind, "item": item, "value": None if r is None else str(r["v"])}


# ---------------------------------------------------------------------------
# C2: owner assigns an existing bot (remote agent) to a campaign
# ---------------------------------------------------------------------------
class BotCampaignIn(BaseModel):
    campaign_id: str


@app.post("/api/owner/remote_agents/{ra_id}/campaign")
def owner_bot_campaign(ra_id: int, body: BotCampaignIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can move bots between campaigns.")
    ra = _remote_agent(ra_id)
    if not ra:
        raise HTTPException(status_code=404, detail="This bot was not found.")
    if not _campaign_exists(body.campaign_id):
        raise HTTPException(status_code=404, detail="That campaign was not found.")
    if ra["status"] == "ACTIVE":
        raise HTTPException(status_code=409, detail="Turn the bot off first, so no calls are in progress while it moves.")
    _set_bot(ra_id, campaign_id=body.campaign_id)
    log_change(ctx["user"], "remote_agents", "assign", f"bot={ra['user_start']}", old=ra["campaign_id"], new=body.campaign_id, request=request)
    return {"ok": True, "id": ra_id, "campaign_id": body.campaign_id}


@app.get("/api/owner/clients/{user_group}/readiness")
def owner_client_readiness(user_group: str, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can see this.")
    return client_readiness(user_group)


# ---------------------------------------------------------------------------
# C4: owner gives a client starter content for one of its campaigns
# ---------------------------------------------------------------------------
STARTER_PAUSE = [("LUNCH", "Lunch", "NO"), ("BREAK", "Break", "YES"), ("TRAIN", "Training", "YES")]


class StarterIn(BaseModel):
    campaign_id: str
    script_from: str | None = None        # copy this script for the client and put it on the campaign
    pause_reasons: bool = False           # add Lunch, Break, Training if missing
    inbound_group: str | None = None      # existing queue: let this campaign's agents take its calls


@app.post("/api/owner/clients/{user_group}/starter")
def owner_client_starter(user_group: str, body: StarterIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can do this.")
    if not client_registered(user_group):
        raise HTTPException(status_code=400, detail="Set this group up as a client first.")
    if body.campaign_id not in (group_campaigns(user_group) or set()) or not _campaign_exists(body.campaign_id):
        raise HTTPException(status_code=400, detail="That campaign is not one of this client's campaigns.")
    done = []
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if body.script_from:
                cur.execute("SELECT script_name, script_text, script_comments, script_color FROM vicidial_scripts WHERE script_id=%s",
                            (body.script_from,))
                src = cur.fetchone()
                if not src:
                    raise HTTPException(status_code=404, detail="That script was not found.")
                sid = _next_script_id(user_group)
                cur.execute("INSERT INTO vicidial_scripts (script_id, script_name, script_comments, script_text, active, user_group, script_color) "
                            "VALUES (%s,%s,%s,%s,'Y',%s,%s)", (sid, (src["script_name"] or sid)[:50], src["script_comments"],
                                                              sanitize_script_html(src["script_text"]), user_group, src["script_color"] or "white"))
                cur.execute("UPDATE vicidial_campaigns SET campaign_script=%s WHERE campaign_id=%s", (sid, body.campaign_id))
                done.append(f"script {sid}")
            if body.pause_reasons:
                n = 0
                for code, name, bill in STARTER_PAUSE:
                    cur.execute("SELECT 1 AS x FROM vicidial_pause_codes WHERE campaign_id=%s AND pause_code=%s", (body.campaign_id, code))
                    if not cur.fetchone():
                        cur.execute("INSERT INTO vicidial_pause_codes (pause_code, pause_code_name, billable, campaign_id) VALUES (%s,%s,%s,%s)",
                                    (code, name, bill, body.campaign_id))
                        n += 1
                done.append(f"{n} pause reason(s)")
            if body.inbound_group:
                q = body.inbound_group
                if q in SYSTEM_INGROUPS or q.startswith("AGENTDIRECT"):
                    raise HTTPException(status_code=400, detail="System queues cannot be given to a client.")
                cur.execute("SELECT group_id FROM vicidial_inbound_groups WHERE group_id=%s", (q,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="That inbound queue was not found.")
                cur.execute("SELECT closer_campaigns FROM vicidial_campaigns WHERE campaign_id=%s", (body.campaign_id,))
                toks = [t for t in ((cur.fetchone() or {}).get("closer_campaigns") or "").split() if t and t != "-"]
                if q not in toks:
                    toks.append(q)
                    cur.execute("UPDATE vicidial_campaigns SET closer_campaigns=%s WHERE campaign_id=%s",
                                (" " + " ".join(toks) + " -", body.campaign_id))
                done.append(f"queue {q}")
    finally:
        conn.close()
    log_change(ctx["user"], "owner", "client_starter", f"{user_group}/{body.campaign_id}", new=", ".join(done) or "nothing", request=request)
    return {"ok": True, "done": done}


# ---------------------------------------------------------------------------
# Owner: see and clear login lockouts
# ---------------------------------------------------------------------------
@app.get("/api/owner/lockouts")
def owner_lockouts(ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can see this.")
    return {"lockouts": current_lockouts(), "user_lock_minutes": LOGIN_USER_LOCK_SECS // 60, "ip_lock_minutes": LOGIN_LOCK_SECS // 60}


class UnlockIn(BaseModel):
    kind: str      # user | ip
    value: str


@app.post("/api/owner/unlock")
def owner_unlock(body: UnlockIn, request: Request, ctx: dict = Depends(require_ctx)):
    if ctx["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can unlock logins.")
    if body.kind not in ("user", "ip"):
        raise HTTPException(status_code=400, detail="Unlock a user or an IP.")
    key = ("user:" + body.value.strip().lower()) if body.kind == "user" else body.value.strip()
    was = login_locked(key)
    _login_fails.pop(key, None)
    log_change(ctx["user"], "security", "unlock", f"{body.kind}={body.value.strip()}", old="locked" if was else "not locked",
               new="unlocked", request=request)
    return {"ok": True, "was_locked": was}


def registered_client_groups():
    conn = get_conn(database=PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_group FROM client_limits ORDER BY user_group")
            return [r["user_group"] for r in cur.fetchall() if client_registered(r["user_group"])]
    finally:
        conn.close()


# Client Panel v1 routes (Home, Campaign, Users, Remote agents, Reports)
try:
    from backend import client_api as _client_api, client_reports as _client_reports
    from backend import client_reports_vici as _client_reports_vici
    from backend import client_reports_quick as _client_reports_quick  # noqa: F401 (adds the Quick reports)
    from backend import client_reports_more as _client_reports_more  # noqa: F401 (fc, src, pass, pcr)
except ImportError:          # tests import main.py as a top-level module
    import client_api as _client_api
    import client_reports as _client_reports
    import client_reports_vici as _client_reports_vici
    import client_reports_quick as _client_reports_quick  # noqa: F401
    import client_reports_more as _client_reports_more  # noqa: F401
app.include_router(_client_api.router)
app.include_router(_client_reports_vici.router)
app.include_router(_client_reports.router)


# serve the built React frontend (registered last so /api/* wins)
if os.path.isdir(FRONTEND_DIST):
    _DIST = os.path.abspath(FRONTEND_DIST)
    _ASSETS = os.path.join(_DIST, "assets")
    if os.path.isdir(_ASSETS):
        app.mount("/assets", StaticFiles(directory=_ASSETS), name="assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        # SPA deep links: serve the real file if it exists, otherwise hand back
        # index.html so client-side routes (/owner, /calls, …) load on refresh.
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = os.path.abspath(os.path.join(_DIST, full_path))
        if (full_path and os.path.isfile(candidate)
                and os.path.commonpath([candidate, _DIST]) == _DIST):
            return FileResponse(candidate)
        return FileResponse(os.path.join(_DIST, "index.html"))
