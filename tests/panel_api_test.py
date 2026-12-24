#!/usr/bin/env python3.11
"""B1: test every client-panel API screen as owner and as client.
Runs on server1 against http://127.0.0.1:8080 with the zz_* test accounts.
Passwords are read from /root/idrak-test/logins.txt and never printed.
Everything it creates is removed at the end (leads, DNC rows, users, settings)."""
import json, sys, uuid, subprocess, urllib.request, urllib.error, http.cookiejar

import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from panel_api_test_lib import BASE, CREDS, S, sql, psql, as_ip, guard_snapshot, guard_restore  # noqa: E402
GUARD = guard_snapshot()
RESULTS = []


# ZZCLIENT's time zone is Asia/Karachi (the test client shows PKT); a reset must never drop it
ZZ_RESET = ("insert into client_limits (user_group, disabled, timezone) values ('ZZCLIENT', 0, 'Asia/Karachi') on duplicate key update "
            "max_campaigns=NULL, max_lists=NULL, list_id_min=NULL, list_id_max=NULL, allowed_templates=NULL, "
            "max_bot_lines=NULL, disabled=0, timezone=COALESCE(timezone, 'Asia/Karachi')")


def zz_reset():
    """ZZCLIENT stays a registered client group; only its limits go back to 'not set'."""
    psql(ZZ_RESET)


def check(area, who, name, ok, info=""):
    RESULTS.append((area, who, name, bool(ok), str(info)[:160]))
    print(f"{'PASS' if ok else 'FAIL'}  [{area}] {who}: {name}" + (f"  -- {info}" if (info and not ok) else ""))


def detail(b):
    return b.get("detail") if isinstance(b, dict) else b


# ------------------------------------------------------------------ the web page itself
pg = S("anon"); st, b, ct = pg.req("GET", "/")
check("UI", "anyone", "the panel page (/) is served", st == 200 and "text/html" in ct, (st, ct))
st, b, ct = pg.req("GET", "/campaigns"); check("UI", "anyone", "deep link /campaigns serves the app", st == 200 and "text/html" in ct, (st, ct))

# ------------------------------------------------------------------ owner
o = S("zz_test_admin")
st, b, _ = o.login(); check("Login", "owner", "login works, role=owner", st == 200 and b.get("role") == "owner", (st, detail(b)))
st, b, _ = o.req("GET", "/api/campaigns")
ids = [c.get("campaign_id") for c in (b if isinstance(b, list) else b.get("campaigns", []))] if st == 200 else []
check("Campaigns", "owner", "sees all campaigns (ZZTEST and 1001)", "ZZTEST" in ids and "1001" in ids, (st, ids[:6]))

orig_active = sql("select active from vicidial_campaigns where campaign_id='ZZTEST'")
st, b, _ = o.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "N"})
check("Campaigns", "owner", "turn ZZTEST off", st == 200 and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == "N", (st, detail(b)))
st, b, _ = o.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "Y"})
check("Campaigns", "owner", "turn ZZTEST on again", st == 200 and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == "Y", (st, detail(b)))
st, b, _ = o.req("POST", "/api/campaigns/ZZTEST/dial-level", {"level": 1})
check("Campaigns", "owner", "set dial level 1 (read back)", st == 200 and sql("select auto_dial_level from vicidial_campaigns where campaign_id='ZZTEST'") in ("1", "1.0", "1.00"), (st, detail(b)))

# owner area
st, b, _ = o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})
check("Owner", "owner", "set ZZTEST dial range 1-2, unlocked", st == 200, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": 3})
check("Owner", "owner", "set ZZCLIENT agent limit 3", st == 200, (st, detail(b)))
st, sett, _ = o.req("GET", "/api/owner/settings"); check("Owner", "owner", "read settings (stuck minutes)", st == 200, (st, sett))
if st == 200 and isinstance(sett, dict):
    st2, b, _ = o.req("PUT", "/api/owner/settings", {"stuck_minutes": float(sett.get("stuck_minutes", 5)), "service_level_seconds": int(sett.get("service_level_seconds", 20))})
    check("Owner", "owner", "save settings unchanged", st2 == 200, (st2, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log"); check("Owner", "owner", "change log lists the toggles", st == 200 and "ZZTEST" in json.dumps(b), (st, str(b)[:100]))
for p in ["/api/owner/agent-limits", "/api/owner/campaign-settings"]:
    st, b, _ = o.req("GET", p); check("Owner", "owner", f"GET {p}", st == 200, (st, detail(b)))

for p, area in [("/api/realtime", "Real-time"), ("/api/realtime?campaign=ZZTEST", "Real-time"), ("/api/call_statuses", "Calls"),
                ("/api/calls", "Calls"), ("/api/reports/agents", "Reports"), ("/api/users", "Users"), ("/api/user_groups", "Users"),
                ("/api/lists", "Leads"), ("/api/dnc?scope=campaign&campaign_id=ZZTEST", "Leads"), ("/api/remote_agents", "Remote agents")]:
    st, b, _ = o.req("GET", p); check(area, "owner", f"GET {p}", st == 200, (st, detail(b)))
st, b, ct = o.req("GET", "/api/reports/export"); check("Reports", "owner", "CSV export downloads", st == 200 and ("csv" in ct or "," in str(b)[:200]), (st, ct))

# ------------------------------------------------------------------ client
zz_reset()
c = S("zz_client")
st, b, _ = c.login(); check("Login", "client", "login works, role=client", st == 200 and b.get("role") == "client", (st, detail(b)))
mustchg = b.get("must_change_password") if isinstance(b, dict) else None
st, b, _ = c.req("GET", "/api/campaigns")
ids = [x.get("campaign_id") for x in (b if isinstance(b, list) else b.get("campaigns", []))] if st == 200 else []
check("Campaigns", "client", "sees only ZZTEST", ids == ["ZZTEST"], (st, ids))
was_1001 = sql("select active from vicidial_campaigns where campaign_id='1001'")
st, b, _ = c.req("POST", "/api/campaigns/1001/toggle", {"active": "N" if was_1001 == "Y" else "Y"})
check("Campaigns", "client", "cannot toggle another client's campaign 1001 (unchanged)", st in (403, 404) and sql("select active from vicidial_campaigns where campaign_id='1001'") == was_1001, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "N"})
check("Campaigns", "client", "can turn own campaign off", st == 200, (st, detail(b)))
c.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "Y"})
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/dial-level", {"level": 5})
check("Campaigns", "client", "dial level above owner max (5 > 2) refused", st in (400, 403, 422) and sql("select auto_dial_level from vicidial_campaigns where campaign_id='ZZTEST'") != "5", (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/dial-level", {"level": 2})
check("Campaigns", "client", "dial level inside range (2) accepted", st == 200, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": True, "dial_min": 1, "dial_max": 2})
was_zz = sql("select active from vicidial_campaigns where campaign_id='ZZTEST'")
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "N" if was_zz == "Y" else "Y"})
check("Campaigns", "client", "locked campaign cannot be toggled (unchanged)", st in (403, 409, 423) and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == was_zz, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})

st, b, _ = c.req("GET", "/api/realtime?campaign=1001")
check("Real-time", "client", "asking for campaign 1001 shows nothing / refused", st in (403, 404) or "1001" not in json.dumps(b), (st, str(b)[:120]))
st, b, _ = c.req("GET", "/api/realtime"); check("Real-time", "client", "own real-time loads", st == 200, (st, detail(b)))
st, b, _ = c.req("GET", "/api/calls"); check("Calls", "client", "calls list loads", st == 200, (st, detail(b)))
st, b, _ = c.req("GET", "/api/lists")
lids = [str(x.get("list_id")) for x in (b if isinstance(b, list) else b.get("lists", []))] if st == 200 else []
check("Leads", "client", "sees only list 99901", lids == ["99901"], (st, lids))
st, b, _ = c.req("GET", "/api/leads/search?q=55501")
check("Leads", "client", "search finds own fake leads", st == 200 and "5550100001" in json.dumps(b), (st, str(b)[:120]))
other_lead = sql("select lead_id from vicidial_list where list_id in (998,999) limit 1")
if other_lead:
    st, b, _ = c.req("GET", f"/api/leads/{other_lead}/history")
    check("Leads", "client", "history of a lead in another client's list refused", st in (403, 404), (st, detail(b)))
own_lead = sql("select lead_id from vicidial_list where list_id=99901 limit 1")
st, b, _ = c.req("GET", f"/api/leads/{own_lead}/history"); check("Leads", "client", "history of own lead", st == 200, (st, detail(b)))
st, b, _ = c.req("GET", f"/api/recordings?lead_id={own_lead}"); check("Calls", "client", "recordings for own lead (empty ok)", st == 200, (st, detail(b)))
if other_lead:
    st, b, _ = c.req("GET", f"/api/recordings?lead_id={other_lead}"); check("Calls", "client", "recordings of other client's lead refused", st in (403, 404) or b in ([], {"recordings": []}), (st, str(b)[:80]))

st, b, _ = c.req("POST", "/api/leads/add", {"list_id": "99901", "fields": {"phone_number": "5550100099", "first_name": "Added", "last_name": "One"}})
check("Leads", "client", "add one lead to own list", st == 200 and sql("select count(*) from vicidial_list where list_id=99901 and phone_number='5550100099'") == "1", (st, detail(b)))
st, b, _ = c.req("POST", "/api/leads/add", {"list_id": "99901", "fields": {"phone_number": "5550100099", "first_name": "Dup"}})
check("Leads", "client", "duplicate in same list refused", st != 200 or sql("select count(*) from vicidial_list where list_id=99901 and phone_number='5550100099'") == "1", (st, detail(b)))
st, b, _ = c.req("POST", "/api/leads/add", {"list_id": "998", "fields": {"phone_number": "5550100097"}})
check("Leads", "client", "add lead to another client's list refused", st in (403, 404), (st, detail(b)))
st, b, _ = c.req("POST", "/api/leads/add", {"list_id": "99901", "fields": {"phone_number": "12ab"}})
check("Leads", "client", "bad phone number refused with a message", st in (400, 422), (st, detail(b)))

csv = b"phone,first_name,last_name\n5550100201,Imp,One\n5550100202,Imp,Two\nnot-a-phone,Bad,Row\n5550100203,Imp,Three\n"
st, b, _ = c.req("POST", "/api/leads/preview", files={"file": ("t.csv", csv)})
check("Leads", "client", "CSV preview reads headers", st == 200 and b.get("total_rows") == 4, (st, detail(b)))
st, b, _ = c.req("POST", "/api/leads/import", form={"list_id": "99901", "mapping": json.dumps({"phone": "phone_number", "first_name": "first_name", "last_name": "last_name"}), "duplicate_check": "DUPLIST"}, files={"file": ("t.csv", csv)})
imported = sql("select count(*) from vicidial_list where list_id=99901 and phone_number like '55501002%'")
check("Leads", "client", "CSV import adds 3 good rows", st == 200 and imported == "3", (st, detail(b) if st != 200 else {k: v for k, v in b.items() if k != "rows"}, imported))
tok = b.get("badrows_token") or b.get("bad_rows_token") or b.get("token") if isinstance(b, dict) else None
if tok:
    st2, b2, _ = c.req("GET", f"/api/leads/badrows/{tok}")
    check("Leads", "client", "bad-rows file downloads with the bad row", st2 == 200 and "not-a-phone" in str(b2), (st2, str(b2)[:80]))
else:
    check("Leads", "client", "import result gives a bad-rows file", False, f"no token in response keys {list(b.keys()) if isinstance(b, dict) else b}")
st, b, _ = c.req("POST", "/api/leads/import", form={"list_id": "998", "mapping": json.dumps({"phone": "phone_number"})}, files={"file": ("t.csv", csv)})
check("Leads", "client", "import into another client's list refused", st in (403, 404), (st, detail(b)))

st, b, _ = c.req("POST", "/api/dnc", {"scope": "campaign", "campaign_id": "ZZTEST", "phone": "5550100098"})
check("Leads", "client", "add DNC number to own campaign", st == 200 and sql("select count(*) from vicidial_campaign_dnc where campaign_id='ZZTEST' and phone_number='5550100098'") == "1", (st, detail(b)))
st, b, _ = c.req("POST", "/api/leads/add", {"list_id": "99901", "fields": {"phone_number": "5550100098"}})
check("Leads", "client", "adding a DNC number as lead is refused", st != 200, (st, detail(b)))
st, b, _ = c.req("POST", "/api/dnc/remove", {"scope": "campaign", "campaign_id": "ZZTEST", "phone": "5550100098"})
check("Leads", "client", "remove DNC number", st == 200, (st, detail(b)))
st, b, _ = c.req("POST", "/api/dnc", {"scope": "global", "phone": "5550100096"})
check("Leads", "client", "global DNC refused for client", st in (403, 400), (st, detail(b)))
st, b, _ = c.req("POST", "/api/dnc", {"scope": "campaign", "campaign_id": "1001", "phone": "5550100095"})
check("Leads", "client", "DNC on another client's campaign refused", st in (403, 404), (st, detail(b)))

st, b, _ = c.req("GET", "/api/users")
uus = [u.get("user") for u in (b if isinstance(b, list) else b.get("users", []))] if st == 200 else []
check("Users", "client", "sees only own group's users", st == 200 and "1001" not in uus and "zz_client_agent1" in uus, (st, uus))
st, b, _ = c.req("POST", "/api/users", {"user": "zz_client_agent2", "password": "Temp" + uuid.uuid4().hex[:10], "full_name": "ZZ Client Agent Two", "user_level": 9, "user_group": "ADMIN"})
row = sql("select user_level, user_group from vicidial_users where user='zz_client_agent2'")
check("Users", "client", "add user: forced to level 1 in own group (asked for L9/ADMIN)", st == 200 and row.split() == ["1", "ZZCLIENT"], (st, detail(b), row))
check("Users", "client", "new user must change password on first login", psql("select count(*) from force_pw_change where panel_user='zz_client_agent2'") == "1", "no force_pw_change row")
st, b, _ = c.req("POST", "/api/users/zz_client_agent2/disable"); check("Users", "client", "disable own agent", st == 200 and sql("select active from vicidial_users where user='zz_client_agent2'") == "N", (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client_agent2/enable"); check("Users", "client", "enable own agent", st == 200 and sql("select active from vicidial_users where user='zz_client_agent2'") == "Y", (st, detail(b)))
newpw = "Reset" + uuid.uuid4().hex[:10]
st, b, _ = c.req("POST", "/api/users/zz_client_agent2/reset-password", {"password": newpw}); check("Users", "client", "reset own agent's password", st == 200, (st, detail(b)))
a2 = S("zz_client_agent2"); st, b, _ = a2.login(pw=newpw)
check("Users", "agent", "after reset, agent must change password", st == 200 and b.get("must_change_password") is True, (st, detail(b)))
st, b, _ = a2.req("GET", "/api/campaigns"); check("Users", "agent", "agent blocked from screens until password changed", st in (403, 409, 428), (st, str(b)[:80]))
pw3 = "Own" + uuid.uuid4().hex[:12]
st, b, _ = a2.req("POST", "/api/me/password", {"new_password": pw3}); check("Users", "agent", "agent sets own password", st == 200, (st, detail(b)))
st, b, _ = a2.req("GET", "/api/me"); check("Users", "agent", "must_change_password cleared", st == 200 and b.get("must_change_password") is False, (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client/disable"); check("Users", "client", "cannot disable yourself", st == 400 and sql("select active from vicidial_users where user='zz_client'") == "Y", (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client/reset-password", {"password": "Selfreset12345"}); check("Users", "client", "cannot reset your own password here", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/1001/disable"); check("Users", "client", "cannot disable another client's user 1001", st in (403, 404) and sql("select active from vicidial_users where user='1001'") == "Y", (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/1001/reset-password", {"password": "x" * 12}); check("Users", "client", "cannot reset another client's password", st in (403, 404), (st, detail(b)))
c.req("POST", "/api/users", {"user": "zz_client_agent3", "password": "Temp" + uuid.uuid4().hex[:10], "full_name": "Three"})
st, b, _ = c.req("POST", "/api/users", {"user": "zz_client_agent4", "password": "Temp" + uuid.uuid4().hex[:10], "full_name": "Four"})
check("Users", "client", "agent limit (3) enforced", st == 409 and sql("select count(*) from vicidial_users where user='zz_client_agent4'") == "0", (st, detail(b)))

for p in ["/api/owner/agent-limits", "/api/owner/campaign-settings", "/api/owner/settings", "/api/owner/change-log"]:
    st, b, _ = c.req("GET", p); check("Owner", "client", f"owner area {p} refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": 99}); check("Owner", "client", "cannot raise own agent limit", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/agents"); check("Reports", "client", "agent report loads", st == 200, (st, detail(b)))
st, b, ct = c.req("GET", "/api/reports/export?campaign=1001"); check("Reports", "client", "export for another client's campaign refused/empty", st in (403, 404) or "1001" not in str(b)[200:], (st, ct))
st, b, _ = c.req("GET", "/api/remote_agents"); check("Remote agents", "client", "remote agents loads (own only)", st == 200 and "1001" not in json.dumps(b), (st, str(b)[:80]))


# ------------------------------------------------------------------ B2: lists on/off, lead edit, campaign card
sql("update vicidial_lists set active='N' where list_id=99901")
for who, sess in (("owner", o), ("client", c)):
    st, b, _ = sess.req("POST", "/api/lists/99901/active", {"active": "Y"})
    check("B2 Lists", who, "turn own list on (read back)", st == 200 and sql("select active from vicidial_lists where list_id=99901") == "Y", (st, detail(b)))
    st, b, _ = sess.req("POST", "/api/lists/99901/active", {"active": "N"})
    check("B2 Lists", who, "turn own list off (read back)", st == 200 and sql("select active from vicidial_lists where list_id=99901") == "N", (st, detail(b)))
was_998 = sql("select active from vicidial_lists where list_id=998")
st, b, _ = c.req("POST", "/api/lists/998/active", {"active": "N" if was_998 == "Y" else "Y"})
check("B2 Lists", "client", "other client's list 998 refused (unchanged)", st == 403 and sql("select active from vicidial_lists where list_id=998") == was_998, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists/99901/active", {"active": "maybe"}); check("B2 Lists", "client", "bad value refused", st == 400, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": True, "dial_min": 1, "dial_max": 2})
st, b, _ = c.req("POST", "/api/lists/99901/active", {"active": "Y"}); check("B2 Lists", "client", "list of a locked campaign refused", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/lists/99901/active", {"active": "Y"}); check("B2 Lists", "owner", "owner can still change list of locked campaign", st == 200, (st, detail(b)))
o.req("POST", "/api/lists/99901/active", {"active": "N"})
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})
st, b, _ = o.req("GET", "/api/owner/change-log"); check("B2 Lists", "owner", "list changes are in the change log", "list=99901" in json.dumps(b), str(b)[:80])

lead = sql("select lead_id from vicidial_list where list_id=99901 and phone_number='5550100005'")
orig = sql(f"select concat_ws('|',phone_number,first_name,last_name,status) from vicidial_list where lead_id={lead}")
st, b, _ = c.req("GET", f"/api/leads/{lead}")
stat_opts = [x["status"] for x in b.get("statuses", [])] if st == 200 else []
check("B2 Lead edit", "client", "open own lead with status choices", st == 200 and len(stat_opts) > 1, (st, stat_opts[:6]))
if other_lead:
    st, b, _ = c.req("GET", f"/api/leads/{other_lead}"); check("B2 Lead edit", "client", "open other client's lead refused", st == 403, (st, detail(b)))
    st, b, _ = c.req("PUT", f"/api/leads/{other_lead}", {"first_name": "Hack"}); check("B2 Lead edit", "client", "edit other client's lead refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"first_name": "Edited", "last_name": "Name"})
check("B2 Lead edit", "client", "change name (read back)", st == 200 and sql(f"select concat(first_name,' ',last_name) from vicidial_list where lead_id={lead}") == "Edited Name", (st, detail(b)))
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"phone_number": "12ab"}); check("B2 Lead edit", "client", "bad phone refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"phone_number": "5550100002"}); check("B2 Lead edit", "client", "duplicate phone in same list refused", st == 409, (st, detail(b)))
o.req("POST", "/api/dnc", {"scope": "global", "phone": "5550100777"})
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"phone_number": "5550100777"}); check("B2 Lead edit", "client", "DNC phone refused", st == 400 and "Do Not Call" in str(detail(b)), (st, detail(b)))
o.req("POST", "/api/dnc/remove", {"scope": "global", "phone": "5550100777"})
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"status": "ZZZZZ"}); check("B2 Lead edit", "client", "unknown status refused", st == 400, (st, detail(b)))
newst = next((x for x in stat_opts if x not in ("NEW", orig.split("|")[3])), None)
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"status": newst}); check("B2 Lead edit", "client", f"status from the list ({newst}) saved", st == 200 and sql(f"select status from vicidial_list where lead_id={lead}") == newst, (st, detail(b)))
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"phone_number": "(555) 010-0555"}); check("B2 Lead edit", "client", "new valid phone saved as digits", st == 200 and sql(f"select phone_number from vicidial_list where lead_id={lead}") == "5550100555", (st, detail(b)))
st, b, _ = c.req("PUT", f"/api/leads/{lead}", {"first_name": "x" * 31}); check("B2 Lead edit", "client", "too-long name refused", st == 400, (st, detail(b)))
st, b, _ = o.req("PUT", f"/api/leads/{lead}", {"last_name": "ByOwner"}); check("B2 Lead edit", "owner", "owner can edit the lead", st == 200, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log"); check("B2 Lead edit", "owner", "lead edits are in the change log", f"lead={lead}" in json.dumps(b), str(b)[:80])
p_, f_, l_, s_ = orig.split("|")
sql(f"update vicidial_list set phone_number='{p_}', first_name='{f_}', last_name='{l_}', status='{s_}' where lead_id={lead}")

st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/card")
ok = st == 200 and len(b.get("chart", [])) == 7 and any(str(l["list_id"]) == "99901" and l["total_leads"] >= 20 for l in b.get("lists", [])) and "calls_today" in b and "last_call" in b
check("B2 Card", "client", "own campaign card: 7-day chart, lists with counts, last call, calls today", ok, (st, str(b)[:160]))
st, b, _ = c.req("GET", "/api/campaigns/1001/card"); check("B2 Card", "client", "other client's campaign card refused", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/campaigns/1001/card")
want_last = sql("select left(max(d), 19) from (select max(call_date) d from vicidial_log where campaign_id='1001' "
                "union all select max(call_date) from vicidial_closer_log where campaign_id='1001') x")
check("B2 Card", "owner", f"owner sees 1001 card (last call = VICIdial's newest call, {want_last[:10]})", st == 200 and want_last
      and str(b.get("last_call", "")).startswith(want_last), (st, b.get("last_call") if isinstance(b, dict) else b, want_last))
st, b, _ = o.req("GET", "/api/campaigns/NOPE/card"); check("B2 Card", "owner", "unknown campaign gives 404", st == 404, (st, detail(b)))


# ------------------------------------------------------------------ B3a: calling hours, pause reasons
st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/calling-hours")
check("B3 Hours", "client", "calling hours for own campaign (7 days, plain text)", st == 200 and len(b.get("days", [])) == 7 and b["days"][1]["text"], (st, str(b)[:120]))
st, b, _ = c.req("GET", "/api/campaigns/1001/calling-hours"); check("B3 Hours", "client", "other client's calling hours refused", st == 403, (st, detail(b)))
sql("delete from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code like 'ZZ%'")
st, b, _ = c.req("POST", "/api/pause-codes", {"campaign_id": "ZZTEST", "pause_code": "zzlun", "pause_code_name": "Lunch break", "billable": "NO"})
check("B3 Pause", "client", "add pause reason (code upper-cased)", st == 200 and sql("select pause_code_name from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZLUN'") == "Lunch break", (st, detail(b)))
st, b, _ = c.req("POST", "/api/pause-codes", {"campaign_id": "ZZTEST", "pause_code": "ZZLUN", "pause_code_name": "Again"}); check("B3 Pause", "client", "duplicate code refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", "/api/pause-codes", {"campaign_id": "ZZTEST", "pause_code": "TOOLONG1", "pause_code_name": "x"}); check("B3 Pause", "client", "code longer than 6 refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/pause-codes", {"campaign_id": "ZZTEST", "pause_code": "ZZX", "pause_code_name": ""}); check("B3 Pause", "client", "empty name refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/pause-codes", {"campaign_id": "1001", "pause_code": "ZZHAX", "pause_code_name": "x"}); check("B3 Pause", "client", "pause reason on other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/pause-codes?campaign=ZZTEST"); check("B3 Pause", "client", "list own pause reasons", st == 200 and any(r["pause_code"] == "ZZLUN" for r in b), (st, str(b)[:80]))
st, b, _ = c.req("GET", "/api/pause-codes?campaign=1001"); check("B3 Pause", "client", "list other client's pause reasons refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/pause-codes"); check("B3 Pause", "client", "list without campaign shows only own", st == 200 and all(r["campaign_id"] == "ZZTEST" for r in b), (st, str(b)[:80]))
st, b, _ = c.req("PUT", "/api/pause-codes/ZZTEST/ZZLUN", {"campaign_id": "ZZTEST", "pause_code_name": "Lunch", "billable": "HALF"})
check("B3 Pause", "client", "edit pause reason (read back)", st == 200 and sql("select concat(pause_code_name,'/',billable) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZLUN'") == "Lunch/HALF", (st, detail(b)))
st, b, _ = c.req("PUT", "/api/pause-codes/ZZTEST/ZZLUN", {"campaign_id": "ZZTEST", "pause_code_name": "Lunch", "billable": "MAYBE"}); check("B3 Pause", "client", "bad paid-time value refused", st == 400, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": True, "dial_min": 1, "dial_max": 2})
st, b, _ = c.req("DELETE", "/api/pause-codes/ZZTEST/ZZLUN"); check("B3 Pause", "client", "locked campaign: change refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})
st, b, _ = c.req("DELETE", "/api/pause-codes/ZZTEST/ZZLUN"); check("B3 Pause", "client", "delete pause reason", st == 200 and sql("select count(*) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZLUN'") == "0", (st, detail(b)))
st, b, _ = c.req("DELETE", "/api/pause-codes/ZZTEST/ZZLUN"); check("B3 Pause", "client", "delete again: already archived", st == 409, (st, detail(b)))
psql("delete from archived_items where kind='pause_code' and item_id like 'ZZTEST/ZZ%'")


# ------------------------------------------------------------------ B3b: call-again rules, list reset
sql("delete from vicidial_lead_recycle where campaign_id='ZZTEST'")
o.req("PUT", "/api/owner/redial-limits", {"campaign_id": "ZZTEST", "min_hours": None, "max_attempts": None})
st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/redial")
check("B3 Redial", "client", "without owner limits: read-only with a plain note", st == 200 and b.get("editable") is False and b.get("note"), (st, str(b)[:120]))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": True, "hours": 2, "attempts": 1}]})
check("B3 Redial", "client", "without owner limits: change refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/redial-limits", {"campaign_id": "ZZTEST", "min_hours": 1, "max_attempts": 9}); check("B3 Redial", "client", "client cannot set owner limits", st == 403, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/redial-limits", {"campaign_id": "ZZTEST", "min_hours": 2, "max_attempts": 3}); check("B3 Redial", "owner", "owner sets limits (2 h, 3 tries)", st == 200 and b.get("limits") == {"min_hours": 2.0, "max_attempts": 3}, (st, b))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": True, "hours": 1, "attempts": 1}]}); check("B3 Redial", "client", "wait shorter than owner minimum refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": True, "hours": 3, "attempts": 4}]}); check("B3 Redial", "client", "more tries than owner maximum refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "nonsense", "active": True, "hours": 3, "attempts": 1}]}); check("B3 Redial", "client", "unknown rule refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": True, "hours": 2.5, "attempts": 2}, {"key": "machine", "active": True, "hours": 4, "attempts": 3}, {"key": "no_answer", "active": False, "hours": 2, "attempts": 1}]})
rows = sql("select group_concat(concat(status,':',attempt_delay,':',attempt_maximum,':',active) order by status) from vicidial_lead_recycle where campaign_id='ZZTEST'")
check("B3 Redial", "client", "save busy 2.5h/2 + machine 4h/3 (VICIdial rows B,AB,A,AA,AM,AL)", st == 200 and rows == "A:14400:3:Y,AA:14400:3:Y,AB:9000:2:Y,AL:14400:3:Y,AM:14400:3:Y,B:9000:2:Y", (st, rows))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": False, "hours": 2.5, "attempts": 2}]})
check("B3 Redial", "client", "turn busy rule off (rows kept, inactive)", st == 200 and sql("select group_concat(active) from vicidial_lead_recycle where campaign_id='ZZTEST' and status in ('B','AB')") == "N,N", (st, detail(b)))
st, b, _ = c.req("GET", "/api/campaigns/1001/redial"); check("B3 Redial", "client", "other client's rules refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/1001/redial", {"rules": []}); check("B3 Redial", "client", "change other client's rules refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": True, "dial_min": 1, "dial_max": 2})
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/redial", {"rules": [{"key": "busy", "active": True, "hours": 2, "attempts": 1}]}); check("B3 Redial", "client", "locked campaign: change refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})

psql("delete from list_reset_log where list_id=99901")
sql("update vicidial_list set called_since_last_reset='Y' where list_id=99901 and phone_number in ('5550100001','5550100002','5550100003')")
st, b, _ = c.req("POST", "/api/lists/99901/reset")
check("B3 Reset", "client", "reset own list makes called leads callable again", st == 200 and b.get("leads_reset") >= 3 and sql("select count(*) from vicidial_list where list_id=99901 and called_since_last_reset<>'N'") == "0", (st, b))
st, b, _ = c.req("POST", "/api/lists/99901/reset"); check("B3 Reset", "client", "second reset the same day refused (daily limit)", st == 429 and "tomorrow" in str(detail(b)), (st, detail(b)))
st, b, _ = o.req("POST", "/api/lists/99901/reset"); check("B3 Reset", "owner", "owner is not limited", st == 200, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists/998/reset"); check("B3 Reset", "client", "reset other client's list refused", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log"); check("B3 Reset", "owner", "resets and rule changes are in the change log", "reset" in json.dumps(b) and "redial" in json.dumps(b), str(b)[:80])
psql("delete from list_reset_log where list_id=99901")
sql("delete from vicidial_lead_recycle where campaign_id='ZZTEST'")
o.req("PUT", "/api/owner/redial-limits", {"campaign_id": "ZZTEST", "min_hours": None, "max_attempts": None})


# ------------------------------------------------------------------ B3c: agent stats, time sheet, copy user
st, b, _ = c.req("GET", "/api/reports/agent-stats?date_from=2026-12-01&date_to=2026-12-14")
check("B3 Stats", "client", "agent stats load for own campaigns", st == 200 and "agents" in b, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/agent-stats?campaign=1001"); check("B3 Stats", "client", "agent stats for other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/agent-stats?date_from=2026-01-01&date_to=2026-12-14"); check("B3 Stats", "client", "date range over 93 days refused", st == 400, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/agent-stats?date_from=2026-12-14&date_to=2026-12-01"); check("B3 Stats", "client", "start after end refused", st == 400, (st, detail(b)))
st, b, _ = o.req("GET", "/api/reports/agent-stats?campaign=1001&date_from=2026-10-15&date_to=2026-10-23")
check("B3 Stats", "owner", "owner sees 1001 agent stats (October calls)", st == 200 and isinstance(b.get("agents"), list), (st, str(b)[:120]))
st, b, _ = c.req("GET", "/api/reports/timesheet?date_from=2026-12-01&date_to=2026-12-14"); check("B3 Timesheet", "client", "time sheet loads", st == 200 and "rows" in b, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/timesheet?campaign=1001"); check("B3 Timesheet", "client", "time sheet for other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/reports/timesheet?date_from=2026-11-25&date_to=2026-12-14")
check("B3 Timesheet", "owner", "owner time sheet shows the 1 Dec sign-in", st == 200 and any(r["date"] == "2026-12-01" for r in b.get("rows", [])), (st, str(b)[:160]))

sql("delete from vicidial_users where user in ('zz_copy1','zz_copy2','zz_copy3')")
o.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": 20})
cpw = "Copy" + uuid.uuid4().hex[:10]
st, b, _ = c.req("POST", "/api/users/zz_client_agent1/copy", {"user": "zz_copy1", "password": cpw, "full_name": "ZZ Copy One"})
row = sql("select concat(user_level,'/',user_group) from vicidial_users where user='zz_copy1'")
check("B3 Copy", "client", "copy own agent: same group and level", st == 200 and row == "1/ZZCLIENT", (st, detail(b), row))
check("B3 Copy", "client", "copied agent must set own password", psql("select count(*) from force_pw_change where panel_user='zz_copy1'") == "1", "no flag")
st, b, _ = c.req("POST", "/api/users/zz_client_agent1/copy", {"user": "zz_copy1", "password": cpw, "full_name": "Dup"}); check("B3 Copy", "client", "taken username refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client_agent1/copy", {"user": "a b", "password": cpw, "full_name": "Bad"}); check("B3 Copy", "client", "bad username refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client_agent1/copy", {"user": "zz_copy2", "password": "zz_copy2", "full_name": "Weak"}); check("B3 Copy", "client", "weak password refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/1001/copy", {"user": "zz_copy2", "password": cpw, "full_name": "Steal"}); check("B3 Copy", "client", "copy other client's agent refused", st == 403 and sql("select count(*) from vicidial_users where user='zz_copy2'") == "0", (st, detail(b)))
st, b, _ = c.req("POST", "/api/users/zz_client/copy", {"user": "zz_copy2", "password": cpw, "full_name": "Manager"}); check("B3 Copy", "client", "copy a manager (self) refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": int(sql("select count(*) from vicidial_users where user_group='ZZCLIENT' and active='Y' and user_level<7"))})
st, b, _ = c.req("POST", "/api/users/zz_client_agent1/copy", {"user": "zz_copy3", "password": cpw, "full_name": "Over"}); check("B3 Copy", "client", "agent limit applies to copies", st == 409 and sql("select count(*) from vicidial_users where user='zz_copy3'") == "0", (st, detail(b)))
o.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": 3})
sql("delete from vicidial_users where user in ('zz_copy1','zz_copy2','zz_copy3')"); psql("delete from force_pw_change where panel_user like 'zz_copy%'")


# ------------------------------------------------------------------ M1: campaign page
orig_camp = sql("select concat_ws('|',campaign_name,campaign_description,dial_statuses,lead_order) from vicidial_campaigns where campaign_id='ZZTEST'")
st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/page")
ok = st == 200 and b.get("dial_method_words") and b.get("list_order") in ("newest", "oldest", "random", "custom") and len(b.get("dial_statuses", [])) > 5 and "agents_today" in b and any(str(l["list_id"]) == "99901" for l in b.get("lists", []))
check("M1 Campaign page", "client", "own campaign page: dial method in words, list order, call results, lists, agents today", ok, (st, str(b)[:160]))
for k in ("dial_prefix", "manual_dial_prefix", "carrier", "campaign_cid", "server_ip"):
    if k in json.dumps(b):
        check("M1 Campaign page", "client", f"page does not expose {k}", False, k)
check("M1 Campaign page", "client", "page has no carrier/prefix/caller-ID/server fields", not any(k in json.dumps(b) for k in ("dial_prefix", "carrier", "campaign_cid", "server_ip")), "")
st, b, _ = c.req("GET", "/api/campaigns/1001/page"); check("M1 Campaign page", "client", "other client's campaign page refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"campaign_name": "ZZ Test renamed", "campaign_description": "Fake test campaign", "list_order": "newest", "dial_statuses": ["NEW", "NA", "B"]})
row = sql("select concat_ws('|',campaign_name,campaign_description,dial_statuses,lead_order) from vicidial_campaigns where campaign_id='ZZTEST'")
check("M1 Campaign page", "client", "save name, description, newest-first, call results (read back)", st == 200 and row == "ZZ Test renamed|Fake test campaign| NEW NA B -|DOWN", (st, row))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"list_order": "sideways"}); check("M1 Campaign page", "client", "unknown list order refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"dial_statuses": ["NEW", "HACKED"]}); check("M1 Campaign page", "client", "call result not in the list refused", st == 400, (st, detail(b)))
check("M1 Campaign page", "client", "Do-Not-Call results are not offered", not any(x["status"].startswith("DNC") or "do not call" in (x["status_name"] or "").lower() for x in c.req("GET", "/api/campaigns/ZZTEST/page")[1]["dial_statuses"]), "")
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"dial_statuses": ["NEW", "DNC"]}); check("M1 Campaign page", "client", "choosing a Do-Not-Call result is refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"dial_statuses": []}); check("M1 Campaign page", "client", "empty call results refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"campaign_name": "x"}); check("M1 Campaign page", "client", "too-short name refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/1001/page", {"campaign_name": "Hacked"}); check("M1 Campaign page", "client", "change other client's campaign refused", st == 403 and sql("select campaign_name from vicidial_campaigns where campaign_id='1001'") == "Outbound", (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/lock-dial-statuses", {"campaign_id": "ZZTEST", "locked": True}); check("M1 Campaign page", "client", "client cannot lock call results", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/lock-dial-statuses", {"campaign_id": "ZZTEST", "locked": True})
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"dial_statuses": ["NEW"]}); check("M1 Campaign page", "client", "locked call results: change refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"campaign_description": "Still editable"}); check("M1 Campaign page", "client", "other settings still editable while call results are locked", st == 200, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/campaigns/ZZTEST/page", {"dial_statuses": ["NEW", "NA"]}); check("M1 Campaign page", "owner", "owner can change locked call results", st == 200, (st, detail(b)))
o.req("PUT", "/api/owner/lock-dial-statuses", {"campaign_id": "ZZTEST", "locked": False})
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": True, "dial_min": 1, "dial_max": 2})
st, b, _ = c.req("PUT", "/api/campaigns/ZZTEST/page", {"campaign_description": "no"}); check("M1 Campaign page", "client", "locked campaign: settings refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/campaign-settings", {"campaign_id": "ZZTEST", "locked": False, "dial_min": 1, "dial_max": 2})
n_, d_, ds_, lo_ = orig_camp.split("|")
sql(f"update vicidial_campaigns set campaign_name='{n_}', campaign_description='{d_}', dial_statuses='{ds_}', lead_order='{lo_}' where campaign_id='ZZTEST'")


# ------------------------------------------------------------------ M2: client limits + client creates a list
psql("delete from client_limits where user_group='ZZOTHER'"); zz_reset()
sql("delete from vicidial_lists where list_id between 990000 and 990010 and campaign_id='ZZTEST' and list_name like 'ZZ %'"); 
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "No range yet"})
check("M2 New list", "client", "without an owner list-number range: refused", st == 403, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_lists": 50}); check("M2 Limits", "client", "client cannot set limits", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/owner/clients"); check("M2 Limits", "client", "client cannot see other clients", st == 403, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_campaigns": 2, "max_lists": 3, "list_id_min": 990000, "list_id_max": 990002})
check("M2 Limits", "owner", "owner sets ZZCLIENT limits (lists 3, numbers 990000-990002)", st == 200 and b["limits"]["list_id_min"] == 990000, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/clients/ZZOTHER/limits", {"list_id_min": 990001, "list_id_max": 990005}); check("M2 Limits", "owner", "overlapping range for another client refused", st == 409, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"list_id_min": 990005, "list_id_max": 990001}); check("M2 Limits", "owner", "from above to refused", st == 400, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_campaigns": 2, "max_lists": 3, "list_id_min": 990000, "list_id_max": 990002})
st, b, _ = o.req("GET", "/api/owner/clients"); check("M2 Limits", "owner", "owner sees clients with limits and counts", st == 200 and any(g["user_group"] == "ZZCLIENT" and g["lists"] == 1 for g in b), (st, str(b)[:120]))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ New A", "list_description": "made by test"})
check("M2 New list", "client", "create list: first free number 990000, starts off", st == 200 and b.get("list_id") == 990000 and sql("select concat(campaign_id,'/',active) from vicidial_lists where list_id=990000") == "ZZTEST/N", (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ New B"}); check("M2 New list", "client", "second list gets 990001", st == 200 and b.get("list_id") == 990001, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ New C"}); check("M2 New list", "client", "over max lists (3 incl. 99901) refused", st == 409, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_campaigns": 2, "max_lists": 10, "list_id_min": 990000, "list_id_max": 990002})
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ New C"}); check("M2 New list", "client", "third gets last number 990002", st == 200 and b.get("list_id") == 990002, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ New D"}); check("M2 New list", "client", "range used up: refused with a plain message", st == 409 and "used" in str(detail(b)), (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "1001", "list_name": "Steal"}); check("M2 New list", "client", "list in other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "x"}); check("M2 New list", "client", "too-short name refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "Own number", "list_id": 5}); check("M2 New list", "client", "client cannot pick its own number (range is used up, so refused)", st != 200 or b.get("list_id") != 5, (st, detail(b)))
st, b, _ = o.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "ZZ Owner list", "list_id": 990010}); check("M2 New list", "owner", "owner creates list with a chosen number", st == 200 and b.get("list_id") == 990010, (st, detail(b)))
st, b, _ = o.req("POST", "/api/lists", {"campaign_id": "ZZTEST", "list_name": "Dup", "list_id": 990010}); check("M2 New list", "owner", "used number refused", st == 409, (st, detail(b)))
sql("delete from vicidial_lists where list_id between 990000 and 990010 and campaign_id='ZZTEST' and list_name like 'ZZ %'")
psql("delete from client_limits where user_group='ZZOTHER'"); zz_reset()


# ------------------------------------------------------------------ M3: new client in one step, turn client off/on
def m3_cleanup():
    sql("delete from vicidial_users where user in ('zz_new_mgr','zz_new_agent')")
    sql("delete from vicidial_user_groups where user_group='ZZNEW'")
    psql("delete from client_limits where user_group='ZZNEW'"); psql("delete from agent_limits where user_group='ZZNEW'")
    psql("delete from client_disable_log where user_group='ZZNEW'"); psql("delete from force_pw_change where panel_user like 'zz_new%'")
m3_cleanup()
mgr_pw = "Mgr" + uuid.uuid4().hex[:12]
newc = {"user_group": "ZZNEW", "group_name": "ZZ New Client", "allowed_campaigns": ["ZZTEST"], "max_agents": 2, "max_campaigns": 1,
        "max_lists": 5, "list_id_min": 992000, "list_id_max": 992009, "allowed_templates": [], "timezone": "Asia/Karachi",
        "manager": {"user": "zz_new_mgr", "full_name": "ZZ New Manager", "password": mgr_pw}}
st, b, _ = c.req("POST", "/api/owner/clients", newc); check("M3 New client", "client", "client cannot create clients", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", {**newc, "timezone": None, "max_lists": None}); check("C3 Wizard", "owner", "every limit and the time zone must be filled in", st == 400 and "time zone" in detail(b) and "max lists" in detail(b) and sql("select count(*) from vicidial_user_groups where user_group='ZZNEW'") == "0", (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", {**newc, "timezone": "Mars/Base"}); check("C3 Wizard", "owner", "unknown time zone refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", {**newc, "user_group": "zz new"}); check("M3 New client", "owner", "bad client ID refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", {**newc, "allowed_campaigns": ["NOPE99"]}); check("M3 New client", "owner", "unknown campaign refused, nothing created", st == 400 and sql("select count(*) from vicidial_user_groups where user_group='ZZNEW'") == "0", (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", {**newc, "manager": {**newc["manager"], "password": "zz_new_mgr"}}); check("M3 New client", "owner", "weak manager password refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients", newc)
ok = (st == 200 and sql("select allowed_campaigns from vicidial_user_groups where user_group='ZZNEW'") == "ZZTEST -"
      and sql("select concat(user_level,'/',user_group,'/',active) from vicidial_users where user='zz_new_mgr'") == "7/ZZNEW/Y"
      and psql("select concat(max_lists,'/',list_id_min,'-',list_id_max) from client_limits where user_group='ZZNEW'") == "5/992000-992009"
      and psql("select max_agents from agent_limits where user_group='ZZNEW'") == "2")
check("M3 New client", "owner", "one step: group + campaigns + limits + manager (level 7)", ok, (st, detail(b)))
check("M3 New client", "owner", "manager must change password at first sign-in", psql("select count(*) from force_pw_change where panel_user='zz_new_mgr'") == "1", "")
st, b, _ = o.req("POST", "/api/owner/clients", newc); check("M3 New client", "owner", "same client ID again refused", st == 409, (st, detail(b)))
mg = S("zz_new_mgr"); st, b, _ = mg.login(pw=mgr_pw)
check("M3 New client", "manager", "manager signs in and is asked for a new password", st == 200 and b.get("role") == "client" and b.get("must_change_password") is True, (st, detail(b)))
mpw2 = "Own" + uuid.uuid4().hex[:12]; mg.req("POST", "/api/me/password", {"new_password": mpw2})
st, b, _ = mg.req("GET", "/api/campaigns"); check("M3 New client", "manager", "after new password: sees only ZZTEST", st == 200 and [x["campaign_id"] for x in b] == ["ZZTEST"], (st, str(b)[:80]))
st, b, _ = c.req("POST", "/api/owner/clients/ZZNEW/disable"); check("M3 Turn off", "client", "client cannot turn a client off", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients/ADMIN/disable"); check("M3 Turn off", "owner", "ADMIN group cannot be turned off", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients/ZZNEW/disable")
ok = st == 200 and sql("select active from vicidial_users where user='zz_new_mgr'") == "N" and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == "N"
check("M3 Turn off", "owner", "turn client off: manager login and campaign ZZTEST off", ok, (st, b))
st, b, _ = mg.req("GET", "/api/campaigns"); check("M3 Turn off", "manager", "turned-off client is blocked in the panel", st in (401, 403), (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/clients"); check("M3 Turn off", "owner", "owner list shows the client as off", any(g["user_group"] == "ZZNEW" and g["limits"]["disabled"] for g in b), "")
st, b, _ = o.req("POST", "/api/owner/clients/ZZNEW/enable")
ok = st == 200 and sql("select active from vicidial_users where user='zz_new_mgr'") == "Y" and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == "N"
check("M3 Turn off", "owner", "turn client on: login back, campaign stays off", ok, (st, b))
st, b, _ = S("zz_new_mgr").login(pw=mpw2); check("M3 Turn off", "manager", "manager can sign in again", st == 200, (st, detail(b)))
sql("update vicidial_campaigns set active='Y' where campaign_id='ZZTEST'")
m3_cleanup()


# ------------------------------------------------------------------ T1/T2: templates, new campaign, copy campaign
def t12_cleanup():
    ids = [x for x in sql("select campaign_id from vicidial_campaigns where campaign_id like 'ZZCL%' or campaign_id in ('TZZT','ZZOWN1')").split("\n") if x]
    for cid in ids:
        for t in ("vicidial_campaign_statuses", "vicidial_campaign_hotkeys", "vicidial_pause_codes", "vicidial_lead_recycle", "vicidial_campaign_stats", "vicidial_campaigns"):
            sql(f"delete from {t} where campaign_id='{cid}'")
    psql("delete from campaign_templates where template_id in ('ZZT','ZZT2')")
    sql("update vicidial_user_groups set allowed_campaigns=' ZZTEST -' where user_group='ZZCLIENT'")
    zz_reset()
t12_cleanup()
st, b, _ = c.req("POST", "/api/owner/templates", {"template_id": "ZZT", "name": "x", "source_campaign_id": "ZZTEST"}); check("T1 Templates", "client", "client cannot create templates", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/owner/templates"); check("T1 Templates", "client", "client cannot list template internals", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/templates", {"template_id": "ZZT", "name": "ZZ Test template", "source_campaign_id": "ZZTEST"})
ok = st == 200 and sql("select concat(active,'/',dial_prefix,'/',dial_method) from vicidial_campaigns where campaign_id='TZZT'") == "N/0000/MANUAL"
check("T1 Templates", "owner", "template = frozen, inactive copy TZZT (prefix and method copied)", ok, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/templates", {"template_id": "ZZT", "name": "Again", "source_campaign_id": "ZZTEST"}); check("T1 Templates", "owner", "same template ID refused", st == 409, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/templates", {"template_id": "zz t!", "name": "Bad", "source_campaign_id": "ZZTEST"}); check("T1 Templates", "owner", "bad template ID refused", st == 400, (st, detail(b)))
check("T1 Templates", "owner", "template campaign is not visible to the client", "TZZT" not in json.dumps(c.req("GET", "/api/campaigns")[1]), "")
st, b, _ = c.req("GET", "/api/templates"); check("T2 New campaign", "client", "no allowed templates yet: empty list", st == 200 and b == [], (st, b))
st, b, _ = c.req("POST", "/api/campaigns", {"template_id": "ZZT", "campaign_name": "Mine"}); check("T2 New campaign", "client", "template not allowed for the client: refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_campaigns": 2, "allowed_templates": ["ZZT"]})
st, b, _ = c.req("GET", "/api/templates"); check("T2 New campaign", "client", "allowed template listed by name only", st == 200 and b == [{"template_id": "ZZT", "name": "ZZ Test template"}], (st, b))
st, b, _ = c.req("POST", "/api/campaigns", {"template_id": "NOPE", "campaign_name": "Mine"}); check("T2 New campaign", "client", "unknown template refused", st == 404, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns", {"template_id": "ZZT", "campaign_name": "ZZ Client new", "campaign_description": "from template", "list_order": "oldest"})
new_id = b.get("campaign_id") if isinstance(b, dict) else None
row = sql(f"select concat(active,'/',lead_order,'/',dial_prefix) from vicidial_campaigns where campaign_id='{new_id}'")
check("T2 New campaign", "client", "new campaign from template: starts off, oldest first, internals from template", st == 200 and row == "N/UP/0000", (st, detail(b), row))
check("T2 New campaign", "client", "new campaign is added to the client's campaigns", new_id and new_id in sql("select allowed_campaigns from vicidial_user_groups where user_group='ZZCLIENT'") and new_id in json.dumps(c.req("GET", "/api/campaigns")[1]), new_id)
st, b, _ = c.req("POST", "/api/campaigns", {"template_id": "ZZT", "campaign_name": "Third"}); check("T2 New campaign", "client", "above the campaign limit (2) refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/copy", {"campaign_name": "Copy over limit"}); check("T2 Copy", "client", "copy above the limit refused", st == 409, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_campaigns": 3, "allowed_templates": ["ZZT"]})
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/copy", {"campaign_name": "ZZ Copy of test"})
cid2 = b.get("campaign_id") if isinstance(b, dict) else None
check("T2 Copy", "client", "copy own campaign: off, same settings", st == 200 and sql(f"select concat(active,'/',dial_method,'/',dial_prefix) from vicidial_campaigns where campaign_id='{cid2}'") == "N/MANUAL/0000", (st, detail(b)))
check("T2 Copy", "client", "copy has no lists or leads", sql(f"select count(*) from vicidial_lists where campaign_id='{cid2}'") == "0", "")
st, b, _ = c.req("POST", "/api/campaigns/1001/copy", {"campaign_name": "Steal"}); check("T2 Copy", "client", "copy other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/TZZT/copy", {"campaign_name": "Template copy"}); check("T2 Copy", "client", "copy the hidden template campaign directly refused", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/campaigns", {"template_id": "ZZT", "campaign_id": "ZZOWN1", "campaign_name": "ZZ Owner made"}); check("T2 New campaign", "owner", "owner creates with a chosen ID", st == 200 and b.get("campaign_id") == "ZZOWN1", (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log"); check("T2 New campaign", "owner", "creations are in the change log", "create_from_template" in json.dumps(b) and "copy" in json.dumps(b), "")
t12_cleanup()


# ------------------------------------------------------------------ T3: archive instead of delete
psql("delete from archived_items where item_id in ('99901','ZZTEST') or item_id like 'ZZTEST/ZZ%'")
c.req("POST", "/api/pause-codes", {"campaign_id": "ZZTEST", "pause_code": "ZZBRK", "pause_code_name": "Break", "billable": "YES"})
st, b, _ = c.req("POST", "/api/archive", {"kind": "pause_code", "item_id": "ZZTEST/ZZBRK"})
check("T3 Archive", "client", "archive pause reason: agents no longer see it", st == 200 and sql("select count(*) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZBRK'") == "0", (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/restore", {"kind": "pause_code", "item_id": "ZZTEST/ZZBRK"})
check("T3 Archive", "owner", "restore pause reason brings it back unchanged", st == 200 and sql("select concat(pause_code_name,'/',billable) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZBRK'") == "Break/YES", (st, detail(b)))
sql("delete from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code='ZZBRK'")
st, b, _ = c.req("POST", "/api/archive", {"kind": "list", "item_id": "998"}); check("T3 Archive", "client", "archive other client's list refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "campaign", "item_id": "1001"}); check("T3 Archive", "client", "archive other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "template", "item_id": "ZZT"}); check("T3 Archive", "client", "client cannot archive templates", st in (403, 404), (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "user", "item_id": "zz_client_agent1"}); check("T3 Archive", "client", "unknown kind refused", st == 400, (st, detail(b)))
leads_before = sql("select count(*) from vicidial_list where list_id=99901")
st, b, _ = c.req("POST", "/api/archive", {"kind": "list", "item_id": "99901"})
check("T3 Archive", "client", "archive own list: off, leads kept", st == 200 and sql("select active from vicidial_lists where list_id=99901") == "N" and sql("select count(*) from vicidial_list where list_id=99901") == leads_before, (st, detail(b)))
check("T3 Archive", "client", "archived list hidden from the client", "99901" not in json.dumps(c.req("GET", "/api/lists")[1]), "")
st, b, _ = c.req("POST", "/api/lists/99901/active", {"active": "Y"}); check("T3 Archive", "client", "archived list cannot be turned on by the client", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/lists"); check("T3 Archive", "owner", "owner still sees the archived list, marked", any(str(l["list_id"]) == "99901" and l.get("archived") for l in b), "")
st, b, _ = c.req("POST", "/api/archive", {"kind": "list", "item_id": "99901"}); check("T3 Archive", "client", "archive twice refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", "/api/owner/restore", {"kind": "list", "item_id": "99901"}); check("T3 Archive", "client", "client cannot restore", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/restore", {"kind": "list", "item_id": "99901"}); check("T3 Archive", "owner", "owner restores list (still off)", st == 200 and "99901" in json.dumps(c.req("GET", "/api/lists")[1]) and sql("select active from vicidial_lists where list_id=99901") == "N", (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "campaign", "item_id": "ZZTEST"})
check("T3 Archive", "client", "archive own campaign: turned off", st == 200 and sql("select active from vicidial_campaigns where campaign_id='ZZTEST'") == "N", (st, detail(b)))
check("T3 Archive", "client", "archived campaign hidden from the client", "ZZTEST" not in json.dumps(c.req("GET", "/api/campaigns")[1]), "")
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "Y"}); check("T3 Archive", "client", "archived campaign cannot be turned on by the client", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/reports/agents?campaign=ZZTEST"); check("T3 Archive", "client", "archived campaign still in the client's reports", st == 200, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/archived"); check("T3 Archive", "owner", "owner sees the archived campaign", any(r["kind"] == "campaign" and r["item_id"] == "ZZTEST" for r in b), "")
st, b, _ = o.req("POST", "/api/owner/restore", {"kind": "campaign", "item_id": "ZZTEST"}); check("T3 Archive", "owner", "owner restores campaign (still off)", st == 200 and "ZZTEST" in json.dumps(c.req("GET", "/api/campaigns")[1]), (st, detail(b)))
sql("update vicidial_campaigns set active='Y' where campaign_id='ZZTEST'")


# ------------------------------------------------------------------ T4: copy list, scripts
def t4_cleanup():
    sql("update vicidial_campaigns set campaign_script='' where campaign_id='ZZTEST'")
    sql("delete from vicidial_campaigns where campaign_id='ZZOTHC'"); sql("delete from vicidial_campaign_stats where campaign_id='ZZOTHC'")
    sql("delete from vicidial_scripts where script_id in ('ZZSCR1','ZZSHR','ZZONLY') or script_id like 'ZZCLIE_S%' or script_id like 'OWN_S%'")
    sql("delete from vicidial_lists where list_id between 990000 and 990009 and campaign_id='ZZTEST' and list_name like 'ZZ %'")
    psql("delete from archived_items where kind='script' or item_id between '990000' and '990009'"); zz_reset()
t4_cleanup()
sql("insert into vicidial_scripts (script_id,script_name,script_text,active,user_group) values ('ZZSCR1','ZZ client script','Hello',  'Y','ZZCLIENT'),('ZZSHR','ZZ shared script','Shared text','Y','---ALL---'),('ZZONLY','ZZ other only','Other','Y','---ALL---')")
sql("update vicidial_campaigns set campaign_script='ZZSHR' where campaign_id='ZZTEST'")
sql("insert into vicidial_campaigns (campaign_id,campaign_name,active,campaign_script,dial_method) values ('ZZOTHC','ZZ other client test','N','ZZSHR','MANUAL')")
st, b, _ = c.req("GET", "/api/scripts"); m = {x["script_id"]: x for x in b.get("scripts", [])} if st == 200 else {}
check("T4 Scripts", "client", "list: own script editable, shared script view-only", m.get("ZZSCR1", {}).get("editable") is True and m.get("ZZSHR", {}).get("editable") is False and m.get("ZZSHR", {}).get("shared_with_others") is True, (st, list(m)))
check("T4 Scripts", "client", "script used only by another account is not listed", "ZZONLY" not in m, list(m))
st, b, _ = c.req("GET", "/api/scripts/ZZONLY"); check("T4 Scripts", "client", "open other account's script refused", st == 403, (st, detail(b)))
bad = '<script>alert(1)</script><b onclick="steal()">Hi --A--first_name--B--</b> <a href="javascript:evil()">x</a><iframe src="//x"></iframe>'
st, b, _ = c.req("PUT", "/api/scripts/ZZSCR1", {"script_text": bad, "script_name": "ZZ client script v2"})
saved = sql("select script_text from vicidial_scripts where script_id='ZZSCR1'")
check("T4 Scripts", "client", "save strips script/iframe tags, on-handlers and javascript: links", st == 200 and b.get("cleaned") is True and "<script" not in saved.lower() and "onclick" not in saved.lower() and "javascript:" not in saved.lower() and "<iframe" not in saved.lower() and "--A--first_name--B--" in saved, (st, saved))
st, b, _ = c.req("PUT", "/api/scripts/ZZSHR", {"script_text": "mine now"}); check("T4 Scripts", "client", "edit shared script refused", st == 403 and sql("select script_text from vicidial_scripts where script_id='ZZSHR'") == "Shared text", (st, detail(b)))
st, b, _ = c.req("POST", "/api/scripts/ZZSHR/copy", {"script_name": "ZZ my copy", "campaign_id": "ZZTEST"})
cp = b.get("script_id") if isinstance(b, dict) else None
check("T4 Scripts", "client", "copy shared script and use it on own campaign", st == 200 and sql(f"select user_group from vicidial_scripts where script_id='{cp}'") == "ZZCLIENT" and sql("select campaign_script from vicidial_campaigns where campaign_id='ZZTEST'") == cp, (st, detail(b)))
check("T4 Scripts", "client", "the copy is editable", c.req("PUT", f"/api/scripts/{cp}", {"script_text": "My text --A--last_name--B--"})[0] == 200, "")
st, b, _ = c.req("POST", "/api/scripts/ZZSHR/copy", {"script_name": "Steal", "campaign_id": "1001"}); check("T4 Scripts", "client", "copy onto other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/script", {"script_id": "ZZSCR1"}); check("T4 Scripts", "client", "use own script on own campaign", st == 200 and sql("select campaign_script from vicidial_campaigns where campaign_id='ZZTEST'") == "ZZSCR1", (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/ZZTEST/script", {"script_id": "ZZONLY"}); check("T4 Scripts", "client", "use other account's script refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/campaigns/1001/script", {"script_id": "ZZSCR1"}); check("T4 Scripts", "client", "set script on other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "script", "item_id": cp}); check("T4 Scripts", "client", "archive own script: off and hidden", st == 200 and sql(f"select active from vicidial_scripts where script_id='{cp}'") == "N" and cp not in json.dumps(c.req("GET", "/api/scripts")[1]), (st, detail(b)))
st, b, _ = c.req("POST", "/api/archive", {"kind": "script", "item_id": "ZZSHR"}); check("T4 Scripts", "client", "archive shared script refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_lists": 2, "list_id_min": 990000, "list_id_max": 990009})
sql("update vicidial_lists set list_description='fake 555 numbers for panel tests' where list_id=99901")
st, b, _ = c.req("POST", "/api/lists/99901/copy", {"list_name": "ZZ copy of fake"})
nl = b.get("list_id") if isinstance(b, dict) else None
check("T4 Copy list", "client", "copy list: new number from range, settings copied, no leads, off", st == 200 and nl == 990000 and sql(f"select concat(campaign_id,'/',active,'/',list_description) from vicidial_lists where list_id={nl}") == "ZZTEST/N/fake 555 numbers for panel tests" and sql(f"select count(*) from vicidial_list where list_id={nl}") == "0", (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists/99901/copy", {"list_name": "Over"}); check("T4 Copy list", "client", "copy above max lists refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", "/api/lists/998/copy", {"list_name": "Steal"}); check("T4 Copy list", "client", "copy other client's list refused", st == 403, (st, detail(b)))
t4_cleanup()


# ------------------------------------------------------------------ N1: campaign summary, hopper, history
st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/summary")
check("N1 Summary", "client", "read-only summary in words (drop limit, recording, callbacks, wrap-up) + hopper now", st == 200 and len(b.get("items", [])) >= 5 and "hopper_now" in b and "Recording" in json.dumps(b), (st, str(b)[:120]))
check("N1 Summary", "client", "summary has no carrier/prefix/caller-ID values", not any(k in json.dumps(b) for k in ("dial_prefix", "campaign_cid", "carrier")), "")
st, b, _ = c.req("GET", "/api/campaigns/1001/summary"); check("N1 Summary", "client", "other client's summary refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/campaigns/ZZTEST/history"); check("N1 History", "client", "change history for own campaign (and its lists)", st == 200 and len(b) > 0 and all(r["area"] not in ("security", "owner") for r in b), (st, str(b)[:120]))
st, b, _ = c.req("GET", "/api/campaigns/1001/history"); check("N1 History", "client", "other client's history refused", st == 403, (st, detail(b)))


# ------------------------------------------------------------------ N2: inbound queues and numbers (read-only)
def n2_cleanup():
    sql("delete from vicidial_inbound_dids where did_pattern='5550100900'"); sql("delete from vicidial_inbound_groups where group_id='ZZINQ'")
    sql("update vicidial_campaigns set closer_campaigns=NULL where campaign_id='ZZTEST'")
n2_cleanup()
st, b, _ = c.req("GET", "/api/inbound"); check("N2 Inbound", "client", "no queues yet: plain note", st == 200 and b["queues"] == [] and b.get("note"), (st, str(b)[:100]))
sql("insert into vicidial_inbound_groups (group_id,group_name,active,call_time_id,after_hours_action) values ('ZZINQ','ZZ test queue','N','9am-5pm','MESSAGE')")
sql("insert into vicidial_inbound_dids (did_pattern,did_description,did_active,did_route,group_id,record_call) values ('5550100900','ZZ test number','N','IN_GROUP','ZZINQ','Y')")
sql("update vicidial_campaigns set closer_campaigns=' ZZINQ -' where campaign_id='ZZTEST'")
st, b, _ = c.req("GET", "/api/inbound")
q = (b.get("queues") or [{}])[0] if st == 200 else {}
check("N2 Inbound", "client", "own queue with opening hours and after-hours in words", st == 200 and q.get("group_id") == "ZZINQ" and q.get("after_hours") == "A recorded message is played" and q["hours"][1]["text"] == "09:00 - 17:00", (st, str(b)[:160]))
check("N2 Inbound", "client", "only own queues (not 1002's localtransfer)", st == 200 and [x["group_id"] for x in b["queues"]] == ["ZZINQ"], [x["group_id"] for x in b.get("queues", [])])
check("N2 Inbound", "client", "own phone number with queue and recording", st == 200 and b["numbers"] == [{"number": "5550100900", "description": "ZZ test number", "active": "N", "queue": "ZZ test queue", "recorded": "Yes"}], b.get("numbers"))
check("N2 Inbound", "client", "no server or carrier fields", not any(k in json.dumps(b) for k in ("server_ip", "carrier", "did_carrier")), "")
st, b, _ = o.req("GET", "/api/inbound"); check("N2 Inbound", "owner", "owner sees all queues", st == 200 and {"ZZINQ", "localtransfer"} <= {x["group_id"] for x in b["queues"]}, (st, [x["group_id"] for x in b.get("queues", [])]))
n2_cleanup()


# ------------------------------------------------------------------ N3: bots on/off and lines within the owner limit
def n3_cleanup():
    sql("delete from vicidial_remote_agents where user_start in ('zz_bot1','zz_bot_other')")
    o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {})
    zz_reset()
n3_cleanup()
sql("insert into vicidial_remote_agents (user_start,number_of_lines,server_ip,conf_exten,status,campaign_id) values ('zz_bot1',2,'95.217.114.112','0000','INACTIVE','ZZTEST'),('zz_bot_other',1,'95.217.114.112','0000','INACTIVE','1001')")
bot = int(sql("select remote_agent_id from vicidial_remote_agents where user_start='zz_bot1'"))
other = int(sql("select remote_agent_id from vicidial_remote_agents where user_start='zz_bot_other'"))
st, b, _ = c.req("GET", "/api/remote_agents")
check("N3 Bots", "client", "sees only own bot, no extension or server", st == 200 and [a["user"] for a in b["agents"]] == ["zz_bot1"] and "0000" not in json.dumps(b) and "server_ip" not in json.dumps(b), (st, str(b)[:120]))
check("N3 Bots", "client", "without owner limit: read-only with a note", b.get("can_change") is False and b.get("note"), "")
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/status", {"active": True}); check("N3 Bots", "client", "without owner limit: change refused", st == 403, (st, detail(b)))
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"max_bot_lines": 3})
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/status", {"active": True}); check("C2 Bots", "client", "line limit alone does not allow on/off", st == 403 and "on/off" in detail(b), (st, detail(b)))
st, b, _ = c.req("GET", "/api/remote_agents"); check("C2 Bots", "client", "screen gets can_toggle=false, can_change_lines=true", b.get("can_toggle") is False and b.get("can_change_lines") is True, b)
o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"allow_bot_toggle": True})
st, b, _ = c.req("GET", "/api/owner/clients"); st, b, _ = o.req("GET", "/api/owner/clients")
zz = next(g for g in b if g["user_group"] == "ZZCLIENT")
check("C2 Bots", "owner", "partial save keeps the line limit (3) and sets on/off", zz["limits"]["max_bot_lines"] == 3 and zz["limits"]["allow_bot_toggle"] is True, zz["limits"])
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/lines", {"lines": 5}); check("N3 Bots", "client", "lines can be set while off", st == 200 and sql(f"select number_of_lines from vicidial_remote_agents where remote_agent_id={bot}") == "5", (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/status", {"active": True}); check("N3 Bots", "client", "turning on above the line limit (5 > 3) refused", st == 409 and sql(f"select status from vicidial_remote_agents where remote_agent_id={bot}") == "INACTIVE", (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/lines", {"lines": 3}); check("N3 Bots", "client", "lines 3", st == 200, (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/status", {"active": True}); check("N3 Bots", "client", "turn bot on within the limit", st == 200 and sql(f"select status from vicidial_remote_agents where remote_agent_id={bot}") == "ACTIVE", (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/lines", {"lines": 4}); check("N3 Bots", "client", "raising lines of an active bot above the limit refused", st == 409, (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/status", {"active": False}); check("N3 Bots", "client", "turn bot off", st == 200 and sql(f"select status from vicidial_remote_agents where remote_agent_id={bot}") == "INACTIVE", (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{bot}/lines", {"lines": 0}); check("N3 Bots", "client", "0 lines refused", st == 400, (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{other}/status", {"active": True}); check("N3 Bots", "client", "other client's bot refused", st == 403 and sql(f"select status from vicidial_remote_agents where remote_agent_id={other}") == "INACTIVE", (st, detail(b)))
st, b, _ = c.req("POST", f"/api/remote_agents/{other}/lines", {"lines": 2}); check("N3 Bots", "client", "lines of other client's bot refused", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log"); check("N3 Bots", "owner", "bot changes are in the change log", "bot=zz_bot1" in json.dumps(b), "")
n3_cleanup()


# ------------------------------------------------------------------ C1: owner carriers (bot trunks read-only, nothing reloaded)
def c1_cleanup():
    sql("delete from vicidial_server_carriers where carrier_id like 'zz_c%'")
    psql("delete from carrier_meta where carrier_id like 'zz_c%'")
    psql("delete from archived_items where kind='carrier' and item_id like 'zz_c%'")
c1_cleanup()
import secrets as _sec
TSECRET = "Zz" + _sec.token_hex(8)
bot_rows_before = sql("select md5(group_concat(concat_ws('|',carrier_id,active,account_entry,dialplan_entry,registration_string) order by carrier_id)) from vicidial_server_carriers where carrier_id in ('idrak99','idrakmanual')")
rebuild_before = sql("select group_concat(rebuild_conf_files) from servers")
psql("update panel_settings set svalue='0' where skey='carrier_apply'")
C1 = {"carrier_name": "ZZ test carrier", "host": "192.0.2.10", "port": 5060, "auth": "ip", "codecs": ["ulaw"], "dtmf": "rfc2833", "prefix": "856942"}
st, b, _ = c.req("GET", "/api/owner/carriers"); check("C1 Carriers", "client", "client cannot see carriers", st == 403, st)
st, b, _ = c.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_cx")); check("C1 Carriers", "client", "client cannot add a carrier", st == 403, st)
st, b, _ = o.req("GET", "/api/owner/carriers")
bots = {x["carrier_id"]: x for x in b.get("carriers", [])}
check("C1 Carriers", "owner", "lists the bot trunk carriers as read-only", st == 200 and bots.get("idrak99", {}).get("managed") is False and bots.get("idrakmanual", {}).get("managed") is False, (st, list(bots)))
check("C1 Carriers", "owner", "apply-right-away is off", b.get("apply_on") is False, b.get("apply_on"))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_c1", host="bad host!")); check("C1 Carriers", "owner", "bad host refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_c1", prefix="9")); check("C1 Carriers", "owner", "prefix overlapping a bot carrier (99) refused", st == 409 and "idrak99" in detail(b), (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="idrak99")); check("C1 Carriers", "owner", "existing carrier ID refused", st in (400, 409), (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="Idrak_23")); check("C1 Carriers", "owner", "trunk name already in Asterisk refused", st == 409, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_c2", auth="register", username="zzuser")); check("C1 Carriers", "owner", "username sign-in without password refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_c1"))
check("C1 Carriers", "owner", "add carrier: saved and OFF", st == 200 and sql("select active from vicidial_server_carriers where carrier_id='zz_c1'") == "N", (st, detail(b)))
ae = sql("select account_entry from vicidial_server_carriers where carrier_id='zz_c1'"); dp = sql("select dialplan_entry from vicidial_server_carriers where carrier_id='zz_c1'")
check("C1 Carriers", "owner", "trunk entry and dial rule built from the form", "[zz_c1]" in ae and "host=192.0.2.10" in ae and "_856942X." in dp and "${EXTEN:6}@zz_c1" in dp, (ae[:80], dp[:120]))
st, b, _ = o.req("POST", "/api/owner/carriers", dict(C1, carrier_id="zz_c2", prefix="856944", auth="register", username="zzuser", secret=TSECRET, add_digits="1122#", strip=6))
check("C1 Carriers", "owner", "add carrier with username/password", st == 200, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/carriers")
check("C1 Carriers", "owner", "password never returned (masked)", st == 200 and TSECRET not in json.dumps(b) and "secret=***" in json.dumps(b), "")
st, b, _ = o.req("PUT", "/api/owner/carriers/zz_c2", dict(C1, prefix="856944", auth="register", username="zzuser", secret="", carrier_name="ZZ renamed"))
check("C1 Carriers", "owner", "edit with blank password keeps the password", st == 200 and TSECRET in sql("select account_entry from vicidial_server_carriers where carrier_id='zz_c2'") and sql("select carrier_name from vicidial_server_carriers where carrier_id='zz_c2'") == "ZZ renamed", (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/change-log?area=carriers"); check("C1 Carriers", "owner", "changes logged, password not in the log", "zz_c2" in json.dumps(b) and TSECRET not in json.dumps(b), "")
st, b, _ = o.req("PUT", "/api/owner/carriers/idrak99", dict(C1, prefix="856949")); check("C1 Carriers", "owner", "bot carrier cannot be edited", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/idrakmanual/active", {"active": False}); check("C1 Carriers", "owner", "bot carrier cannot be turned off", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/archive", {"kind": "carrier", "item_id": "idrak99"}); check("C1 Carriers", "owner", "bot carrier cannot be archived", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/zz_c1/copy", {"carrier_id": "zz_c3", "carrier_name": "ZZ copy", "prefix": "856942"}); check("C1 Carriers", "owner", "copy with the same prefix refused", st == 409, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/zz_c1/copy", {"carrier_id": "zz_c3", "carrier_name": "ZZ copy", "prefix": "856943"})
check("C1 Carriers", "owner", "copy carrier: new ID, new prefix, OFF", st == 200 and sql("select active from vicidial_server_carriers where carrier_id='zz_c3'") == "N" and "_856943X." in sql("select dialplan_entry from vicidial_server_carriers where carrier_id='zz_c3'") and "[zz_c3]" in sql("select account_entry from vicidial_server_carriers where carrier_id='zz_c3'"), (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/zz_c1/active", {"active": True})
check("C1 Carriers", "owner", "turn on: saved, note says Asterisk not reloaded", st == 200 and sql("select active from vicidial_server_carriers where carrier_id='zz_c1'") == "Y" and "not reloaded" in b.get("note", ""), (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/zz_c1/active", {"active": False}); check("C1 Carriers", "owner", "turn off", st == 200 and sql("select active from vicidial_server_carriers where carrier_id='zz_c1'") == "N", (st, detail(b)))
check("C1 Carriers", "owner", "no Asterisk config rebuild was requested", sql("select group_concat(rebuild_conf_files) from servers") == rebuild_before, rebuild_before)
st, b, _ = o.req("GET", "/api/owner/carriers/zz_c1/health"); check("C1 Carriers", "owner", "health check of new carrier", st == 200 and len(b["checks"]) >= 4 and b["calls"]["last_7d"]["calls"] == 0, (st, str(b)[:160]))
st, b, _ = o.req("GET", "/api/owner/carriers/idrak99/health"); check("C1 Carriers", "owner", "health check of bot carrier (read-only)", st == 200 and "last_7d" in b["calls"], (st, str(b)[:160]))
st, b, _ = c.req("GET", "/api/owner/carriers/idrak99/health"); check("C1 Carriers", "client", "client cannot run a health check", st == 403, st)
st, b, _ = o.req("POST", "/api/archive", {"kind": "carrier", "item_id": "zz_c1"}); check("C1 Carriers", "owner", "archive carrier", st == 200, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/carriers/zz_c1/active", {"active": True}); check("C1 Carriers", "owner", "archived carrier cannot be turned on", st == 409, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/restore", {"kind": "carrier", "item_id": "zz_c1"}); check("C1 Carriers", "owner", "restore carrier: stays off", st == 200 and sql("select active from vicidial_server_carriers where carrier_id='zz_c1'") == "N", (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/carrier-apply", {"on": True}); check("C1 Carriers", "client", "client cannot change apply setting", st == 403, st)
check("C1 Carriers", "owner", "bot trunk carriers unchanged", sql("select md5(group_concat(concat_ws('|',carrier_id,active,account_entry,dialplan_entry,registration_string) order by carrier_id)) from vicidial_server_carriers where carrier_id in ('idrak99','idrakmanual')") == bot_rows_before, "")
c1_cleanup()


# ------------------------------------------------------------------ A: client scoping, wrong-group logins, lockout
r = S("zz_test_rpt"); st, b, _ = r.login()
check("A1 Scope", "rpt (group ADMIN)", "client-role login in an all-campaigns group is refused with a clear message", st == 403 and "ADMIN" in detail(b) and not r.cookie, (st, detail(b)))
psql("delete from client_limits where user_group='ZZCLIENT'")
st, b, _ = S("zz_client").login(); check("A1 Scope", "client", "login refused while its group is not set up as a client", st == 403 and "not set up as a client" in detail(b), (st, detail(b)))
st, b, _ = c.req("GET", "/api/campaigns"); check("A1 Scope", "client", "existing session refused too while group is not a client", st == 403, st)
zz_reset()
st, b, _ = c.req("GET", "/api/campaigns"); check("A1 Scope", "client", "back again once the owner registers the group", st == 200 and [x["campaign_id"] for x in b] == ["ZZTEST"], (st, b))
st, b, _ = o.req("PUT", "/api/owner/clients/agents/limits", {"max_lists": 1}); check("A1 Scope", "owner", "a group that sees all campaigns cannot be made a client", st == 400, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/clients/ADMIN/limits", {"max_lists": 1}); check("A1 Scope", "owner", "ADMIN cannot be made a client", st == 400, (st, detail(b)))
st, b, _ = c.req("GET", "/api/lists"); check("A4 Scope", "client", "orphan lists 998/999 never shown", st == 200 and not any(str(l["list_id"]) in ("998", "999") for l in b), [l["list_id"] for l in b] if st == 200 else st)
st, b, _ = c.req("GET", "/api/inbound"); check("A4 Scope", "client", "no system in-groups", st == 200 and not any(w in json.dumps(b) for w in ("AGENTDIRECT", "localtransfer")), str(b)[:120])
st, b, _ = c.req("GET", "/api/dnc?scope=global"); check("A3 DNC", "client", "global DNC refused", st == 403, st)
st, b, _ = c.req("GET", "/api/dnc?campaign_id=1001"); check("A3 DNC", "client", "other campaign's DNC refused", st == 403, st)
st, b, _ = c.req("POST", "/api/dnc", {"scope": "global", "phone": "5550100777"}); check("A3 DNC", "client", "adding to global DNC refused", st == 403 and sql("select count(*) from vicidial_dnc where phone_number='5550100777'") == "0", st)
st, b, _ = c.req("GET", "/api/user_groups"); check("A2 Users", "client", "only its own group is offered", st == 200 and b == [{"user_group": "ZZCLIENT"}], b)
_zz_agents_before = psql("select max_agents from agent_limits where user_group='ZZCLIENT'")
o.req("PUT", "/api/owner/agent-limits", {"user_group": "ZZCLIENT", "max_agents": 50})
st, b, _ = c.req("POST", "/api/users", {"user": "zz_client_agent5", "password": "Zz" + uuid.uuid4().hex[:12], "full_name": "ZZ A2", "user_level": 9, "user_group": "ADMIN"})
check("A2 Users", "client", "asking for group ADMIN / level 9 still creates a level-1 agent in ZZCLIENT", st == 200 and sql("select concat(user_group,'/',user_level) from vicidial_users where user='zz_client_agent5'") == "ZZCLIENT/1", (st, detail(b)))
sql("delete from vicidial_users where user='zz_client_agent5'"); psql("delete from force_pw_change where panel_user='zz_client_agent5'")
# put the agent limit back exactly as it was (or remove it if there was none)
if _zz_agents_before:
    psql(f"update agent_limits set max_agents={int(_zz_agents_before)} where user_group='ZZCLIENT'")
else:
    psql("delete from agent_limits where user_group='ZZCLIENT'")
check("A2 Users", "owner", "ZZCLIENT agent limit restored after the test", psql("select max_agents from agent_limits where user_group='ZZCLIENT'") == (_zz_agents_before or ""), _zz_agents_before)
# A5: per-user and per-IP lockout (fake client IPs through the trusted local proxy header)
probe = "zz_lock_" + uuid.uuid4().hex[:6]
for i in range(5):
    S(probe).req("POST", "/api/login", {"username": probe, "password": "wrong"}, headers=as_ip(f"203.0.113.{10 + i}"))
st, b, _ = S(probe).req("POST", "/api/login", {"username": probe, "password": "wrong"}, headers=as_ip("203.0.113.99"))
check("A5 Lockout", "anyone", "5 failures on one username lock it even from a new IP", st == 429, st)
ipx = f"198.51.100.{uuid.uuid4().int % 200 + 1}"
for i in range(5):
    S("x").req("POST", "/api/login", {"username": f"zz_ipprobe{i}", "password": "wrong"}, headers=as_ip(ipx))
st, b, _ = S("zz_client").login(headers=as_ip(ipx)); check("A5 Lockout", "anyone", "5 failures from one IP lock that IP, even for a right password", st == 429, st)
st, b, _ = S("zz_client").login(headers=as_ip("198.51.100.250")); check("A5 Lockout", "client", "other IPs are not affected", st == 200, st)
st, b, _ = o.req("GET", f"/api/owner/change-log?area=security&page_size=50")
txt = json.dumps(b)
check("A5 Lockout", "owner", "lockout and the real client IP are in the change log", "lockout_started" in txt and probe in txt and ipx in txt, "")
st, b, _ = o.req("GET", "/api/owner/lockouts")
lk = {(x["kind"], x["value"]) for x in b.get("lockouts", [])}
check("A5 Lockout", "owner", "owner sees the locked user and IP; user lock shorter than IP lock",
      ("user", probe) in lk and ("ip", ipx) in lk and b["user_lock_minutes"] < b["ip_lock_minutes"], b)
st, b, _ = c.req("POST", "/api/owner/unlock", {"kind": "user", "value": probe}); check("A5 Lockout", "client", "client cannot unlock", st == 403, st)
st, b, _ = o.req("POST", "/api/owner/unlock", {"kind": "user", "value": probe}); check("A5 Lockout", "owner", "owner unlocks the user", st == 200 and b["was_locked"] is True, (st, b))
st, b, _ = S(probe).req("POST", "/api/login", {"username": probe, "password": "wrong"}, headers=as_ip("203.0.113.98"))
check("A5 Lockout", "anyone", "after unlock the username is checked again (401, not 429)", st == 401, st)
st, b, _ = o.req("POST", "/api/owner/unlock", {"kind": "ip", "value": ipx}); check("A5 Lockout", "owner", "owner unlocks the IP", st == 200 and b["was_locked"] is True, (st, b))
st, b, _ = S("zz_client").login(headers=as_ip(ipx)); check("A5 Lockout", "client", "right password works again from the unlocked IP", st == 200, st)
st, b, _ = o.req("GET", "/api/owner/change-log?area=security&action=unlock&page_size=5"); check("A5 Lockout", "owner", "both unlocks are logged", b.get("total", 0) >= 2 and probe in json.dumps(b), b.get("total"))
# point 3: forged headers from a direct (tunnel) connection are ignored
fake = "192.0.2." + str(uuid.uuid4().int % 200 + 1)
S("x").req("POST", "/api/login", {"username": "zz_forge_probe", "password": "wrong"}, headers={"X-Forwarded-For": fake, "X-Real-IP": fake})
st, b, _ = o.req("GET", "/api/owner/change-log?area=security&q=zz_forge_probe&page_size=5")
row = (b.get("rows") or [{}])[0]
probe_ap = "zz_apache_probe_" + uuid.uuid4().hex[:5]
S("x").req("POST", "/api/login", {"username": probe_ap, "password": "wrong"}, headers=as_ip("203.0.113.77"))
st, b, _ = o.req("GET", f"/api/owner/change-log?area=security&q={probe_ap}&page_size=5")
check("A5 Proxy", "anyone", "with the proxy secret (as Apache sends it) the change log gets the real client IP",
      (b.get("rows") or [{}])[0].get("client_ip") == "203.0.113.77", (b.get("rows") or [{}])[0])
check("A5 Proxy", "anyone", "X-Forwarded-For / X-Real-IP without the proxy secret are ignored (logged as 127.0.0.1)", row.get("client_ip") == "127.0.0.1", row)

# ------------------------------------------------------------------ B4: getting started
st, b, _ = c.req("GET", "/api/getting-started")
check("B4 Start", "client", "getting started: 3 steps with done flags from real data", st == 200 and [x["key"] for x in b["steps"]] == ["leads", "agents", "campaign"] and b["steps"][1]["done"] is True, (st, str(b)[:160]))
check("B4 Start", "client", "leads step not done while the only list is off", b["steps"][0]["done"] is False, b["steps"][0])

# agent (level 1) using the panel at all
ag = S("zz_client_agent1"); st, b, _ = ag.login()
st2, b2, _ = ag.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "N"})
check("Roles", "agent L1", "a plain agent (level 1) cannot turn campaigns on/off", st2 in (403, 401, 409, 428), (st, st2, detail(b2)))
c.req("POST", "/api/campaigns/ZZTEST/toggle", {"active": "Y"})

# ------------------------------------------------------------------ v0.9 endpoints (B1, B4, B5, B7, C4, C5, D5)
# B5 verify: read back what the dialer has, scoped like every other read
st, b, _ = c.req("GET", "/api/verify?kind=campaign_active&item=ZZTEST")
check("B5 Verify", "client", "own campaign state read back", st == 200 and b.get("value") == sql("select active from vicidial_campaigns where campaign_id='ZZTEST'"), (st, b))
st, b, _ = c.req("GET", "/api/verify?kind=campaign_active&item=1001")
check("B5 Verify", "client", "other client's campaign refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/verify?kind=list_active&item=998")
check("B5 Verify", "client", "other client's list refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/verify?kind=user_active&item=6666")
check("B5 Verify", "client", "admin user refused", st == 403, (st, detail(b)))
st, b, _ = c.req("GET", "/api/verify?kind=dnc&item=ZZTEST&extra=5550100077")
check("B5 Verify", "client", "DNC check on own campaign", st == 200 and b.get("value") == "0", (st, b))
st, b, _ = c.req("GET", "/api/verify?kind=nope&item=x")
check("B5 Verify", "client", "unknown check refused", st == 400, (st, detail(b)))

# B1 owner moves a list (here: 99901 to its own campaign, so nothing really changes)
sql("update vicidial_lists set active='N' where list_id=99901")
st, b, _ = c.req("POST", "/api/owner/lists/99901/campaign", {"campaign_id": "ZZTEST"})
check("B1 Move", "client", "client cannot move lists", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/lists/99901/campaign", {"campaign_id": "NOPE_X"})
check("B1 Move", "owner", "unknown campaign refused", st == 404, (st, detail(b)))
sql("update vicidial_lists set active='Y' where list_id=99901")
st, b, _ = o.req("POST", "/api/owner/lists/99901/campaign", {"campaign_id": "ZZTEST"})
check("B1 Move", "owner", "a list that is on cannot move", st == 409, (st, detail(b)))
sql("update vicidial_lists set active='N', campaign_id='ZZGONE' where list_id=99901")   # B1 case: campaign deleted
st, b, _ = c.req("GET", "/api/lists")
check("B1 Move", "client", "orphan list is hidden from the client", st == 200 and "99901" not in json.dumps(b), st)
st, b, _ = o.req("POST", "/api/owner/lists/99901/campaign", {"campaign_id": "ZZTEST"})
check("B1 Move", "owner", "orphan list (off) moves back to a real campaign, logged",
      sql("select campaign_id from vicidial_lists where list_id=99901") == "ZZTEST" and st == 200 and psql("select count(*) from change_log where area='lists' and action='move' and target='list=99901' and changed_at > now() - interval 1 minute") != "0", (st, detail(b)))

# B4 recordings search: works, and filters stay inside the client's campaigns
st, b, _ = c.req("GET", "/api/recordings?phone=5550100001&limit=5")
check("B4 Rec", "client", "search by phone answers (no 422)", st == 200, (st, detail(b)))
st, b, _ = c.req("GET", "/api/recordings?campaign=1001")
check("B4 Rec", "client", "other client's campaign gives nothing", st in (403, 200) and (st == 403 or not (b.get("rows") or b.get("recordings") or [])), (st, str(b)[:120]))

# B7 time zone
st, b, _ = c.req("GET", "/api/me")
check("B7 TZ", "client", "/api/me has server and display time zone", st == 200 and b.get("server_tz") and b.get("display_tz"), (st, {k: b.get(k) for k in ("server_tz", "display_tz")}))
old_tz = psql("select svalue from panel_settings where skey='display_tz'")
st, b, _ = o.req("PUT", "/api/owner/timezone", {"display_tz": "Mars/Base"})
check("B7 TZ", "owner", "unknown time zone refused", st == 400, (st, detail(b)))
st, b, _ = c.req("PUT", "/api/owner/timezone", {"display_tz": "UTC"})
check("B7 TZ", "client", "client cannot set the owner time zone", st == 403, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/timezone", {"display_tz": "Asia/Karachi"})
st2, b2, _ = o.req("GET", "/api/me")
check("B7 TZ", "owner", "owner time zone saved and shown in /api/me", st == 200 and b2.get("display_tz") == "Asia/Karachi", (st, b2.get("display_tz")))
if old_tz and old_tz != "NULL":
    psql(f"update panel_settings set svalue='{old_tz}' where skey='display_tz'")
else:
    psql("delete from panel_settings where skey='display_tz'")

# Partial limits save: sending one field must not wipe the others
before = psql("select concat_ws('|', max_campaigns, max_lists, list_id_min, list_id_max, allowed_templates, timezone) from client_limits where user_group='ZZCLIENT'")
st, b, _ = o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"allow_bot_toggle": False})
after = psql("select concat_ws('|', max_campaigns, max_lists, list_id_min, list_id_max, allowed_templates, timezone) from client_limits where user_group='ZZCLIENT'")
check("Limits", "owner", "saving one field keeps the others", st == 200 and before == after, (st, before, after))
st, b, _ = o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"timezone": "Not/AZone"})
check("Limits", "owner", "bad client time zone refused", st == 400, (st, detail(b)))
st, b, _ = o.req("PUT", "/api/owner/clients/ZZCLIENT/limits", {"allowed_templates": ["NO_SUCH_TPL"]})
check("Limits", "owner", "unknown template refused", st == 400, (st, detail(b)))

# C5 readiness
st, b, _ = o.req("GET", "/api/owner/clients/ZZCLIENT/readiness")
check("C5 Ready", "owner", "readiness has 8 items with fix texts", st == 200 and len(b.get("items", [])) == 8 and all(i.get("fix") for i in b["items"] if not i["ok"]), (st, len(b.get("items", []))))
st, b, _ = c.req("GET", "/api/owner/clients/ZZCLIENT/readiness")
check("C5 Ready", "client", "client cannot read the owner checklist", st == 403, (st, detail(b)))
st, b, _ = o.req("GET", "/api/owner/clients")
ag_row = [g for g in b if g.get("user_group") == "agents"] if st == 200 else []
check("C5 Ready", "owner", "all-campaign group 'agents' is flagged, not a client", ag_row and ag_row[0].get("all_campaigns") and not ag_row[0].get("registered"), ag_row[:1])

# C4 starter content on ZZTEST (script copy + pause reasons), then undo
old_script = sql("select ifnull(campaign_script,'') from vicidial_campaigns where campaign_id='ZZTEST'")
src_script = sql("select script_id from vicidial_scripts where active='Y' order by script_id limit 1")
st, b, _ = c.req("POST", "/api/owner/clients/ZZCLIENT/starter", {"campaign_id": "ZZTEST", "pause_reasons": True})
check("C4 Starter", "client", "client cannot add starter content", st == 403, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients/ZZCLIENT/starter", {"campaign_id": "1001", "pause_reasons": True})
check("C4 Starter", "owner", "campaign of another client refused", st == 400, (st, detail(b)))
st, b, _ = o.req("POST", "/api/owner/clients/ZZCLIENT/starter", {"campaign_id": "ZZTEST", "inbound_group": "AGENTDIRECT"})
check("C4 Starter", "owner", "system queue refused", st == 400, (st, detail(b)))
pre_pc = sql("select group_concat(pause_code) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code in ('LUNCH','BREAK','TRAIN')")
body = {"campaign_id": "ZZTEST", "pause_reasons": True}
if src_script and src_script != "NULL":
    body["script_from"] = src_script
st, b, _ = o.req("POST", "/api/owner/clients/ZZCLIENT/starter", body)
new_sid = sql("select campaign_script from vicidial_campaigns where campaign_id='ZZTEST'")
check("C4 Starter", "owner", "pause reasons added (and script copied into the client group)",
      st == 200 and sql("select count(*) from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code in ('LUNCH','BREAK','TRAIN')") == "3"
      and ("script_from" not in body or sql(f"select user_group from vicidial_scripts where script_id='{new_sid}'") == "ZZCLIENT"), (st, b))
if pre_pc in ("", "NULL", None):
    sql("delete from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code in ('LUNCH','BREAK','TRAIN')")
if "script_from" in body and new_sid and new_sid != old_script:
    sql(f"update vicidial_campaigns set campaign_script='{old_script}' where campaign_id='ZZTEST'")
    sql(f"delete from vicidial_scripts where script_id='{new_sid}' and user_group='ZZCLIENT'")

# D5 change log filters
st, b, _ = o.req("GET", "/api/owner/change-log?area=lists&action=move&page=1&page_size=5")
check("D5 Log", "owner", "filter by area and action", st == 200 and b["rows"] and all(r["area"] == "lists" and r["action"] == "move" for r in b["rows"]), (st, b.get("total")))
st, b, _ = o.req("GET", "/api/owner/change-log?q=list%3D99901&page=1&page_size=5")
check("D5 Log", "owner", "text search", st == 200 and all("99901" in (r["target"] or "") + str(r["old_value"]) + str(r["new_value"]) for r in b["rows"]) and b["rows"], (st, b.get("total")))
check("D5 Log", "owner", "filter choices returned", st == 200 and set(b.get("filters", {})) >= {"areas", "actions", "users", "clients"}, list(b.get("filters", {})))

# ------------------------------------------------------------------ cleanup
sql("update vicidial_lists set campaign_id='ZZTEST' where list_id=99901 and campaign_id='ZZGONE'")   # in case the B1 move failed
sql("delete from vicidial_list where list_id=99901 and phone_number in ('5550100099','5550100201','5550100202','5550100203')")
sql("delete from vicidial_campaign_dnc where campaign_id='ZZTEST' and phone_number like '55501000%'")
sql("delete from vicidial_pause_codes where campaign_id='ZZTEST' and pause_code like 'ZZ%'")
sql("delete from vicidial_users where user in ('zz_client_agent2','zz_client_agent3','zz_client_agent4')")
psql("delete from force_pw_change where panel_user like 'zz_client_agent%'")
sql(f"update vicidial_campaigns set active='{orig_active or 'Y'}', auto_dial_level='0' where campaign_id='ZZTEST'")
_fixed = guard_restore(GUARD)
check("Safety", "all", "no non-test campaign or list was left changed", not _fixed, "; ".join(_fixed))
fails = [r for r in RESULTS if not r[3]]
print(f"\n== {len(RESULTS) - len(fails)} pass, {len(fails)} fail")
json.dump(RESULTS, open("/root/idrak-test/b1_results.json", "w"), indent=1)
