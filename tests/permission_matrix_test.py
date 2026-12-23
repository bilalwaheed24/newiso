#!/usr/bin/env python3.11
"""A6: permission matrix over EVERY API route (read and write).
Runs on the panel server as root: imports backend/main.py for the route list and schemas,
calls http://127.0.0.1:8080 as owner, client manager, client-in-wrong-group, agent and anonymous.
Passwords come from PANEL_TEST_LOGINS (default /root/idrak-test/logins.txt), never printed.
Writes are only sent where they MUST be refused (owner-only routes as a non-owner, other clients' objects),
and the database is compared before/after so a refused write that still changed data fails the test."""
import json, os, re, subprocess, sys, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.environ.get("PANEL_APP_DIR", "/opt/client-panel")
sys.path.insert(0, os.path.join(APP_DIR, "backend"))
from dotenv import load_dotenv
load_dotenv(os.path.join(APP_DIR, ".env"))
import main  # noqa: E402
from panel_api_test_lib import S, sql, CREDS, guard_snapshot, guard_restore  # noqa: E402
GUARD = guard_snapshot()

RESULTS = []


def check(who, name, ok, info=""):
    RESULTS.append((who, name, bool(ok)))
    if not ok:
        print(f"FAIL  {who}: {name}  -- {str(info)[:200]}")


def sample(schema, comps):
    """A minimal valid JSON body for a pydantic model schema (so the request reaches the permission check)."""
    if "$ref" in schema:
        return sample(comps[schema["$ref"].split("/")[-1]], comps)
    if "anyOf" in schema:
        return sample(next(x for x in schema["anyOf"] if x.get("type") != "null"), comps)
    t = schema.get("type")
    if t == "object":
        # a user id in a body is always someone the client may not touch, so no request can make a real user
        return {k: (FOREIGN_USER if k in ("user", "username") else sample(v, comps))
                for k, v in schema.get("properties", {}).items() if k in schema.get("required", [])}
    return {"string": "zz", "integer": 1, "number": 1, "boolean": False, "array": []}.get(t, "zz")


FOREIGN_USER = "6666"
spec = main.app.openapi()
comps = spec.get("components", {}).get("schemas", {})
# objects that belong to nobody the client may see (orphan list, other campaigns, system users)
FOREIGN = {"campaign_id": "1001", "list_id": "998", "user_group": "ADMIN", "username": "6666", "user": "6666",
           "carrier_id": "idrak99", "script_id": "AUTOSCRIPT", "code": "LUNCH", "ra_id": "999999",
           "recording_id": "1", "lead_id": str(sql("select lead_id from vicidial_list where list_id=998 limit 1") or 1),
           "token": "x", "template_id": "x"}
routes = []
for path, ops in spec["paths"].items():
    for method, op in ops.items():
        body = None
        rb = op.get("requestBody", {}).get("content", {})
        if "application/json" in rb:
            body = sample(rb["application/json"]["schema"], comps)
        files = "multipart/form-data" in rb
        url = re.sub(r"\{(\w+)\}", lambda m: FOREIGN.get(m.group(1), "zz"), path)
        q = [p for p in op.get("parameters", []) if p.get("in") == "query" and p.get("required")]
        if q:
            url += "?" + "&".join(f"{p['name']}={FOREIGN.get(p['name'], '1')}" for p in q)
        routes.append((method.upper(), path, url, body, files))
print(f"{len(routes)} routes")

OWNER_ONLY = re.compile(r"^/api/owner/|^/api/archive$")
PW_ONLY = {"/api/me", "/api/me/password", "/api/logout"}


HASH_PARTS = {
    "campaigns": "select md5(group_concat(concat(campaign_id,active,auto_dial_level,campaign_name) order by campaign_id)) from vicidial_campaigns",
    "lists": "select md5(group_concat(concat(list_id,active,campaign_id) order by list_id)) from vicidial_lists",
    "users": "select md5(group_concat(concat(user,active,user_group,user_level) order by user)) from vicidial_users",
    "dnc": "select concat((select count(*) from vicidial_campaign_dnc),'/',(select count(*) from vicidial_dnc))",
    "carriers": "select md5(group_concat(concat(carrier_id,active) order by carrier_id)) from vicidial_server_carriers",
    "pause_codes": "select count(*) from vicidial_pause_codes",
    "scripts": "select md5(group_concat(concat(script_id,active) order by script_id)) from vicidial_scripts",
}


def db_hash():
    """One value per part, so a failure says WHAT changed (group_concat limit raised so nothing is cut off)."""
    return {k: sql("set session group_concat_max_len=16777216; " + q) for k, q in HASH_PARTS.items()}


def token_session(user):
    s = S(user)
    s.cookie = "panel_token=" + main.make_token(user)
    return s


# ---- sessions
owner = S("zz_test_admin"); st, b, _ = owner.login(); check("owner", "login", st == 200)
client = S("zz_client"); st, b, _ = client.login(); check("client", "login", st == 200 and b.get("role") == "client", (st, b))
agent = S("zz_client_agent1"); st, b, _ = agent.login(); check("agent", "login", st == 200 and b.get("role") == "agent", (st, b))
rpt = S("zz_test_rpt"); st, b, _ = rpt.login()
check("wrong-group client", "login refused with a clear message (group ADMIN sees all campaigns)",
      st == 403 and "ADMIN" in json.dumps(b) and "panel_token" not in (rpt.cookie or ""), (st, b))
rpt = token_session("zz_test_rpt")   # even with a valid signed cookie, every route is refused
anon = S("anon")

before = db_hash()
users_before = set((sql("select group_concat(user) from vicidial_users where user_group='ZZCLIENT'") or "").split(","))
for method, path, url, body, files in routes:
    if path in ("/api/login", "/api/logout") or not path.startswith("/api/"):
        continue   # logout drops the session cookie (tested last); /{full_path} is the web page
    kw = {"body": body} if body is not None else {}
    if files:
        kw = {"form": {"campaign_id": "1001", "list_id": "998"}, "files": {"file": ("x.csv", b"phone\n5550000000\n")}}
    # anonymous
    st, b, _ = anon.req(method, url, **kw)
    check("anonymous", f"{method} {path} -> 401", st == 401 or path == "/api/logout", st)
    # wrong-group client: everything refused (logout aside)
    st, b, _ = rpt.req(method, url, **kw)
    check("wrong-group client", f"{method} {path} -> 403", st == 403 or path == "/api/logout", (st, str(b)[:80]))
    # agent: only the password routes
    if path not in PW_ONLY:
        st, b, _ = agent.req(method, url, **kw)
        check("agent", f"{method} {path} -> 403", st == 403, (st, str(b)[:80]))
    # client: owner-only routes refused; any route aimed at another client's object refused or not found
    if path == "/api/logout" or path in PW_ONLY:
        continue
    st, b, _ = client.req(method, url, **kw)
    if OWNER_ONLY.search(path):
        ok = st == 403 or (path == "/api/archive" and st in (400, 403, 404))
        check("client", f"{method} {path} (owner only) -> 403", ok, (st, str(b)[:80]))
    elif "{" in path or (q := re.search(r"[?&](campaign_id|lead_id)=", url)):
        check("client", f"{method} {url} (other client's object) refused", st in (400, 403, 404), (st, str(b)[:120]))
    else:
        txt = json.dumps(b) if not isinstance(b, str) else b
        leak = [w for w in ("TESTCAMP", '"1001"', '"1002"', "AGENTDIRECT", "localtransfer", "idrak99", "Idrak_2") if w in txt]
        check("client", f"{method} {path} shows nothing outside the client", st < 500 and not leak, (st, leak))
    # owner: every GET answers (no 5xx)
    if method == "GET":
        st, b, _ = owner.req(method, url)
        check("owner", f"GET {url} no server error", st < 500, st)
after = db_hash()
check("all", "refused requests changed nothing in VICIdial", before == after, [k for k in before if before[k] != after.get(k)])
# safety net: a user this run made in the test client's group is removed again (never a seed or pre-existing user)
new_users = set((sql("select group_concat(user) from vicidial_users where user_group='ZZCLIENT'") or "").split(",")) - users_before
for u in sorted(x for x in new_users if x and re.fullmatch(r"[A-Za-z0-9_]{1,20}", x)):
    sql(f"delete from vicidial_users where user='{u}' and user_group='ZZCLIENT' and user_level < 7")
check("all", "the test made no user", not new_users, sorted(new_users))
# logout works for everyone and ends the session
for who, s_ in (("client", client), ("agent", agent)):
    st, b, _ = s_.req("POST", "/api/logout"); check(who, "logout", st == 200, st)
# agent may reach exactly its own routes
agent = S("zz_client_agent1"); agent.login()
st, b, _ = agent.req("GET", "/api/me"); check("agent", "GET /api/me works", st == 200 and b.get("role") == "agent", st)

# point 4: if VICIdial hashes passwords, login says so clearly instead of failing like a wrong password.
# Checked in-process (patched) so the live system_settings are never touched.
from starlette.requests import Request as _Rq
from fastapi import HTTPException as _HE, Response as _Resp
_orig = main.pass_hash_enabled
main.pass_hash_enabled = lambda: True
try:
    main.login(main.LoginIn(username="zz_hash_probe", password="x"),
               _Rq({"type": "http", "method": "POST", "path": "/api/login", "headers": [], "client": ("127.0.0.1", 1)}), _Resp())
    check("anyone", "hashed passwords: login refused with a clear message", False, "no error")
except _HE as e:
    check("anyone", "hashed passwords: login refused with a clear message (503, says hashed)", e.status_code == 503 and "hashed" in e.detail, (e.status_code, e.detail))
finally:
    main.pass_hash_enabled = _orig
check("anyone", "this dialer has hashing off (plain compare is valid here)", main.pass_hash_enabled() is False, "")

_fixed = guard_restore(GUARD)
check("all", "no non-test campaign or list was left changed", not _fixed, "; ".join(_fixed))
fails = [r for r in RESULTS if not r[2]]
print(f"== matrix: {len(RESULTS) - len(fails)} pass, {len(fails)} fail")
sys.exit(1 if fails else 0)
