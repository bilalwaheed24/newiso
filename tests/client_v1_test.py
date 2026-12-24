#!/usr/bin/env python3.11
"""Client Panel v1: API tests for the new client routes (home, campaign page, wizard, users, remote agents, reports).
Runs on server1 against http://127.0.0.1:8080. Uses the seed demo client (zz_demo, group ZZDEMO, ops/seed_demo.py)
and the existing ZZCLIENT test client as "another client". Passwords come from /root/idrak-test/logins.txt and are
never printed. Everything the test makes (a user, a list, two campaigns) is removed at the end; seed campaigns it
toggles are put back."""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from panel_api_test_lib import S, sql, psql, guard_snapshot, guard_restore  # noqa: E402
GUARD = guard_snapshot()

RESULTS = []


def check(area, who, name, ok, info=""):
    RESULTS.append((area, who, name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  [{area}] {who}: {name}" + (f"  -- {str(info)[:200]}" if (info and not ok) else ""))


def detail(b):
    return b.get("detail") if isinstance(b, dict) else b


DEMO = set((sql("select allowed_campaigns from vicidial_user_groups where user_group='ZZDEMO'") or "").split()) - {"-"}
if not DEMO:
    print("The seed demo is not loaded (group ZZDEMO). Run: python3.11 ops/seed_demo.py"); sys.exit(2)
FORBIDDEN_KEYS = ("dial_prefix", "carrier", "extension", "server_ip", "conf_exten", "registration", "account_entry", "dialplan")
made = {"campaigns": [], "users": [], "lists": []}
DNC_BEFORE = None      # SOLAR's campaign DNC before the "Add these numbers to DNC" test; put back in the cleanup


def solar_dnc():
    return {x for x in sql("select phone_number from vicidial_campaign_dnc where campaign_id='SOLAR'").split("\n") if x}


def no_secret_fields(b):
    s = json.dumps(b).lower()
    return [k for k in FORBIDDEN_KEYS if f'"{k}' in s]


d = S("zz_demo"); st, b, _ = d.login(); check("Login", "demo client", "zz_demo signs in as client", st == 200 and b.get("role") == "client", (st, detail(b)))
c = S("zz_client"); st, b, _ = c.login(); check("Login", "other client", "zz_client signs in", st == 200, st)
o = S("zz_test_admin"); st, b, _ = o.login(); check("Login", "owner", "owner signs in", st == 200, st)
a = S("zz_test_agent"); a.login()

try:
    # ------------------------------------------------------------ Home
    st, h, _ = d.req("GET", "/api/home")
    ids = {x["campaign_id"] for x in h.get("campaigns", [])} if st == 200 else set()
    check("Home", "demo client", "home loads", st == 200, st)
    check("Home", "demo client", "only own campaigns (ZZDEMO)", ids and ids <= DEMO, ids - DEMO)
    check("Home", "demo client", "no carrier / extension / prefix fields", not no_secret_fields(h), no_secret_fields(h))
    states = {x["campaign_id"]: x["state"] for x in h.get("campaigns", [])}
    check("Home", "demo client", "server-made status: off campaigns say Off", states.get("ROOF") == "off" and states.get("WATER") == "off", states)
    check("Home", "demo client", "server-made status: outside calling hours", states.get("HVAC") == "hours", states.get("HVAC"))
    check("Home", "demo client", "server-made status: no leads left", states.get("FINEXP") == "noleads", states.get("FINEXP"))
    check("Home", "demo client", "never 'Dialing' with nobody to take calls or dial speed 0",
          all((x["users_signed_in"] + x["remote_agents_on"]) > 0 and x["dial_level"] > 0 for x in h["campaigns"] if x["state"] in ("dialing", "noleads")),
          [x["campaign_id"] for x in h["campaigns"] if x["state"] == "dialing" and x["users_signed_in"] + x["remote_agents_on"] == 0])
    check("Home", "demo client", "'nobody to take calls' state is used", any(x["state"] == "nobody" for x in h["campaigns"]), states)
    check("Home", "demo client", "totals add up", h["totals"]["calls_today"] == sum(x["calls_today"] for x in h["campaigns"]), h.get("totals"))
    check("Home", "demo client", "time zone is the client's (Asia/Karachi)", h.get("tz") == "Asia/Karachi", h.get("tz"))
    st, h2, _ = c.req("GET", "/api/home")
    check("Home", "other client", "does not see ZZDEMO campaigns", st == 200 and not ({x["campaign_id"] for x in h2.get("campaigns", [])} & DEMO), st)
    st, _, _ = a.req("GET", "/api/home"); check("Home", "agent", "agent is refused", st in (401, 403), st)
    st, _, _ = S("anon").req("GET", "/api/home"); check("Home", "anyone", "not signed in is refused", st == 401, st)

    # ------------------------------------------------------------ one campaign
    st, ov, _ = d.req("GET", "/api/campaigns/SOLAR/overview")
    check("Campaign", "demo client", "overview loads with 6 tiles", st == 200 and {"calls", "talked", "transfers", "callbacks", "drop_pct", "hopper"} <= set(ov.get("tiles", {})), st)
    check("Campaign", "demo client", "overview has lists, remote agents, users, hours", st == 200 and all(k in ov for k in ("lists", "remote_agents", "users", "hours")), "")
    check("Campaign", "demo client", "overview: no carrier / extension fields", not no_secret_fields(ov), no_secret_fields(ov))
    for path in ("overview", "preflight", "changes"):
        st, _, _ = d.req("GET", f"/api/campaigns/ZZTEST/{path}"); check("Campaign", "demo client", f"{path} of another client's campaign refused", st == 403, st)
        st, _, _ = c.req("GET", f"/api/campaigns/SOLAR/{path}"); check("Campaign", "other client", f"{path} of a ZZDEMO campaign refused", st == 403, st)
    st, pf, _ = d.req("GET", "/api/campaigns/SOLAR/preflight"); check("Campaign", "demo client", "preflight SOLAR: can start", st == 200 and pf.get("can_start") is True, pf)
    st, pf, _ = d.req("GET", "/api/campaigns/WATER/preflight"); check("Campaign", "demo client", "preflight WATER (no list on): refused with a reason", st == 200 and pf.get("can_start") is False and pf.get("refused"), pf)
    st, b, _ = d.req("POST", "/api/campaigns/WATER/toggle", {"active": "Y"})
    check("Campaign", "demo client", "server refuses to start a campaign that would dial nothing", st == 409 and sql("select active from vicidial_campaigns where campaign_id='WATER'") == "N", (st, detail(b)))
    st, b, _ = d.req("POST", "/api/campaigns/SOLAR/toggle", {"active": "N"})
    check("Campaign", "demo client", "stop SOLAR (read back)", st == 200 and sql("select active from vicidial_campaigns where campaign_id='SOLAR'") == "N", (st, detail(b)))
    st, b, _ = d.req("GET", "/api/verify?kind=campaign_active&item=SOLAR"); check("Campaign", "demo client", "verify reads the new value", st == 200 and b.get("value") == "N", b)
    st, b, _ = d.req("POST", "/api/campaigns/SOLAR/toggle", {"active": "Y"})
    check("Campaign", "demo client", "start SOLAR again", st == 200 and sql("select active from vicidial_campaigns where campaign_id='SOLAR'") == "Y", (st, detail(b)))
    check("Campaign", "demo client", "stop/start are in the change log (marked as test)",
          psql("select count(*) from change_log where target='SOLAR' and action='toggle' and panel_user='zz_demo' and source='test' and changed_at > now() - interval 5 minute") != "0" and int(psql("select count(*) from change_log where target='SOLAR' and action='toggle' and panel_user='zz_demo' and source='test' and changed_at > now() - interval 5 minute")) >= 2, "")
    st, hist, _ = d.req("GET", "/api/campaigns/SOLAR/changes")
    recent_test = [h for h in hist if h["who"] in ("zz_demo", "You") and h["what"] in ("started dialing", "stopped dialing") and h["at"] >= sql("select date_sub(now(), interval 5 minute)")]
    check("Campaign", "demo client", "History hides test-suite changes", st == 200 and not recent_test, recent_test[:2])
    st, hz, _ = c.req("GET", "/api/campaigns/ZZTEST/changes")
    bad = [h["text"] for h in hz if "None" in h["text"] or "→ " in h["text"] and h["text"].endswith("→ ")] if st == 200 else ["error"]
    check("Campaign", "other client", "History: plain sentences, no 'None'", st == 200 and not bad, bad[:3])
    for who_s, sess, cid in (("demo client", d, "SOLAR"), ("other client", c, "ZZTEST")):
        st, ov, _ = sess.req("GET", f"/api/campaigns/{cid}/overview")
        st2, hh, _ = sess.req("GET", f"/api/campaigns/{cid}/changes")
        top = next((h for h in hh if h["what"] in ("started dialing", "stopped dialing")), None) if st2 == 200 else None
        sv = ov.get("since")
        same = (sv is None and top is None) or (sv and top and sv["at"] == top["at"] and sv["by"] == top["who"]
                                                  and (sv["value"] == "Y") == (top["what"] == "started dialing"))
        check("Campaign", who_s, f"{cid} header 'Started/Stopped … by' comes from the same entries as History (no test entries)", st == 200 and same, (sv, top))
    st, me, _ = c.req("GET", "/api/me"); check("Time zone", "other client", "ZZCLIENT shows times in Asia/Karachi (PKT)", me.get("display_tz") == "Asia/Karachi", me.get("display_tz"))
    st, b, _ = d.req("POST", "/api/campaigns/SOLAR/dial-level", {"level": 5}); check("Settings", "demo client", "dial level outside the owner's range refused", st == 400, (st, detail(b)))
    old_lvl = sql("select auto_dial_level from vicidial_campaigns where campaign_id='SOLAR'")
    st, b, _ = d.req("POST", "/api/campaigns/SOLAR/dial-level", {"level": 1.5})
    st2, v, _ = d.req("GET", "/api/verify?kind=campaign_dial_level&item=SOLAR")
    check("Settings", "demo client", "dial level inside the range saved and verified", st == 200 and float(v.get("value")) == 1.5, (st, v))
    d.req("POST", "/api/campaigns/SOLAR/dial-level", {"level": float(old_lvl)})
    st, _, _ = c.req("GET", "/api/verify?kind=campaign_dial_level&item=SOLAR"); check("Settings", "other client", "verify dial level of a foreign campaign refused", st == 403, st)

    # ------------------------------------------------------------ lists
    st, lt, _ = d.req("GET", "/api/lists/table")
    camps = {x["campaign_id"] for x in lt.get("lists", [])} if st == 200 else set()
    check("Leads", "demo client", "lists table: only lists of own campaigns", st == 200 and camps <= DEMO and len(lt["lists"]) >= 22, (st, camps - DEMO))
    check("Leads", "demo client", "lists table has leads left and total", st == 200 and all("leads_left" in x and "total" in x for x in lt["lists"]), "")
    st, lt2, _ = c.req("GET", "/api/lists/table")
    check("Leads", "other client", "does not see ZZDEMO lists", st == 200 and not any(str(x["list_id"]).startswith("9910") for x in lt2.get("lists", [])), st)

    # ------------------------------------------------------------ users
    st, ul, _ = d.req("GET", "/api/users/live")
    names = {x["user"] for x in ul.get("users", [])} if st == 200 else set()
    check("Users", "demo client", "users: only ZZDEMO users", st == 200 and names and all(sql(f"select user_group from vicidial_users where user='{u}'") == "ZZDEMO" for u in list(names)[:40]), st)
    check("Users", "demo client", "users: live state and today's numbers", st == 200 and all(k in ul["users"][0] for k in ("state", "calls_today", "talk_sec_today")), "")
    nxt = ul.get("next_user_id")
    st, ulc, _ = c.req("GET", "/api/users/live"); n2 = ulc.get("next_user_id") if st == 200 else None
    check("Users", "other client", "next free user ID: numeric and free", n2 and n2.isdigit() and sql(f"select count(*) from vicidial_users where user='{n2}'") == "0", n2)
    check("Users", "demo client", "next free user ID is free", nxt and sql(f"select count(*) from vicidial_users where user='{nxt}'") == "0", nxt)
    st, _, _ = c.req("POST", "/api/users/8101/one-time-password"); check("Users", "other client", "new password for a ZZDEMO user refused", st == 403, st)
    st, _, _ = d.req("POST", "/api/users/zz_client_agent1/one-time-password"); check("Users", "demo client", "new password for another client's user refused", st == 403, st)
    st, b, _ = d.req("POST", "/api/users/quick-add", {"user": "6666", "full_name": "Taken"}); check("Users", "demo client", "quick-add with a taken ID refused", st in (400, 409), (st, detail(b)))
    made["users"].append(nxt)
    st, b, _ = d.req("POST", "/api/users/quick-add", {"user": nxt, "full_name": "ZZ Test Quick"})
    pw = b.get("one_time_password", "") if isinstance(b, dict) else ""
    check("Users", "demo client", "quick-add makes a level-1 ZZDEMO user", st == 200 and sql(f"select concat(user_level,'/',user_group) from vicidial_users where user='{nxt}'") == "1/ZZDEMO", (st, detail(b)))
    check("Users", "demo client", "one-time password returned once, 12 chars", len(pw) == 12, "")
    check("Users", "demo client", "the password is not in the change log", pw and psql(f"select count(*) from change_log where concat_ws(' ',old_value,new_value) like '%{pw}%'") == "0", "")
    st, b, _ = d.req("POST", f"/api/users/{nxt}/one-time-password")
    check("Users", "demo client", "new one-time password for own user", st == 200 and len(b.get("one_time_password", "")) == 12 and b["one_time_password"] != pw, st)
    st, b, _ = d.req("POST", f"/api/users/{nxt}/disable"); st2, v, _ = d.req("GET", f"/api/verify?kind=user_active&item={nxt}")
    check("Users", "demo client", "turn off own user (verified)", st == 200 and v.get("value") == "N", (st, v))

    # ------------------------------------------------------------ remote agents
    st, ra, _ = d.req("GET", "/api/remote_agents/table")
    check("Remote agents", "demo client", "table loads, only own campaigns", st == 200 and {x["campaign_id"] for x in ra["remote_agents"]} <= DEMO and len(ra["remote_agents"]) == 10, st)
    check("Remote agents", "demo client", "no extension / server fields", not no_secret_fields(ra), no_secret_fields(ra))
    check("Remote agents", "demo client", "lines used and allowed", st == 200 and ra.get("max_lines") == 60 and ra["lines_used"] == sum(x["lines"] for x in ra["remote_agents"] if x["status"] == "ACTIVE"), (ra.get("lines_used"), ra.get("max_lines")))
    st, ra2, _ = c.req("GET", "/api/remote_agents/table")
    check("Remote agents", "other client", "does not see ZZDEMO remote agents", st == 200 and not ({x["campaign_id"] for x in ra2.get("remote_agents", [])} & DEMO), st)

    # ------------------------------------------------------------ new campaign wizard
    st, op, _ = d.req("GET", "/api/campaigns/new/options?name=Solar%20January")
    check("Wizard", "demo client", "only the owner-allowed template (DEMO)", st == 200 and [t["template_id"] for t in op["templates"]] == ["DEMO"], op.get("templates"))
    check("Wizard", "demo client", "ID made from the name (SOLARJAN)", op.get("suggested_id") == "SOLARJAN", op.get("suggested_id"))
    check("Wizard", "demo client", "max campaigns shown", op.get("max_campaigns") == 20 and op.get("campaigns_used") == len(DEMO), (op.get("max_campaigns"), op.get("campaigns_used")))
    base = {"template_id": "DEMO", "campaign_name": "ZZ Wizard Test"}
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, local_call_time="ast_custom")); check("Wizard", "demo client", "calling hours not in the list refused", st == 400, (st, detail(b)))
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, dial_level=3)); check("Wizard", "demo client", "dial speed outside the range refused", st == 400, (st, detail(b)))
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, calls_with="Everyone")); check("Wizard", "demo client", "unknown 'who takes the calls' refused", st == 400, (st, detail(b)))
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, template_id="NOPE")); check("Wizard", "demo client", "template the owner did not allow refused", st in (403, 404), (st, detail(b)))
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, campaign_id="ZZPICK")); ok_id = st != 200 or b.get("campaign_id") != "ZZPICK"
    if st == 200:
        made["campaigns"].append(b["campaign_id"])
    check("Wizard", "demo client", "client cannot pick the campaign ID", ok_id, b)
    st, nl, _ = d.req("POST", "/api/lists", {"campaign_id": "SOLAR", "list_name": "ZZ wizard list"})
    if st == 200:
        made["lists"].append(nl["list_id"])
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, local_call_time="9am-5pm", dial_level=1.5, calls_with="Users only", use_list_id=nl.get("list_id")))
    cid = b.get("campaign_id") if st == 200 else None
    if cid:
        made["campaigns"].append(cid)
    row = sql(f"select concat_ws('|',active,local_call_time,auto_dial_level,dial_method,dial_prefix) from vicidial_campaigns where campaign_id='{cid}'") if cid else ""
    check("Wizard", "demo client", "campaign made OFF with the chosen hours and speed", st == 200 and row.split("|")[:3] == ["N", "9am-5pm", "1.5"], (st, detail(b), row))
    check("Wizard", "demo client", "dial method / prefix come from the template (no real dialing)", row.split("|")[3:] == ["MANUAL", "0000"], row)
    check("Wizard", "demo client", "the chosen list moved to the new campaign", cid and sql(f"select campaign_id from vicidial_lists where list_id={nl.get('list_id')}") == cid, "")
    check("Wizard", "demo client", "new campaign belongs to the client", cid and f" {cid} " in " " + sql("select allowed_campaigns from vicidial_user_groups where user_group='ZZDEMO'") + " ", cid)
    check("Wizard", "demo client", "dial range copied from the template", cid and psql(f"select concat(dial_min,'-',dial_max) from campaign_settings where campaign_id='{cid}'") in ("1.0-2.0", "1.00-2.00", "1-2"), "")
    check("Wizard", "demo client", "creation is in the change log", cid and psql(f"select count(*) from change_log where area='campaigns' and target='{cid}' and panel_user='zz_demo'") != "0", "")
    st, b, _ = d.req("POST", f"/api/campaigns/{cid}/copy", {"campaign_name": "ZZ Wizard Copy"})
    if st == 200:
        made["campaigns"].append(b["campaign_id"])
    check("Wizard", "demo client", "copy makes another campaign, OFF", st == 200 and sql(f"select active from vicidial_campaigns where campaign_id='{b.get('campaign_id')}'") == "N", (st, detail(b)))
    st, b, _ = c.req("POST", f"/api/campaigns/{cid}/copy", {"campaign_name": "Steal"}); check("Wizard", "other client", "copy of a foreign campaign refused", st == 403, st)
    st, b, _ = d.req("POST", "/api/archive", {"kind": "campaign", "item_id": cid})
    st2, h3, _ = d.req("GET", "/api/home")
    check("Wizard", "demo client", "archive hides it from the client", st == 200 and cid not in {x["campaign_id"] for x in h3.get("campaigns", [])}, (st, detail(b)))
    lim_before = psql("select max_campaigns from client_limits where user_group='ZZDEMO'")
    psql("update client_limits set max_campaigns=1 where user_group='ZZDEMO'")
    st, b, _ = d.req("POST", "/api/campaigns", dict(base, campaign_name="ZZ Over Limit"))
    if st == 200:
        made["campaigns"].append(b["campaign_id"])
    psql(f"update client_limits set max_campaigns={lim_before} where user_group='ZZDEMO'")
    check("Wizard", "demo client", "max campaigns respected", st in (403, 409), (st, detail(b)))

    # ------------------------------------------------------------ reports
    st, ri, _ = d.req("GET", "/api/client-reports")
    rids = [r["id"] for g in ri.get("groups", []) for r in g["reports"]]
    check("Reports", "demo client", "18 reports in 5 groups", st == 200 and len(rids) == 18 and len(ri["groups"]) == 5, len(rids))
    bad = []
    for rid in rids:
        st, r, _ = d.req("GET", f"/api/client-reports/{rid}?campaign=SOLAR&q=555")
        if st != 200 or not isinstance(r, dict) or (r.get("rows") and len(r["rows"]) > 25):
            bad.append((rid, st))
    check("Reports", "demo client", "every report runs for SOLAR (25 rows per page)", not bad, bad)
    st, r, _ = d.req("GET", "/api/client-reports/out?campaign=ZZTEST"); check("Reports", "demo client", "report on another client's campaign refused", st == 403, st)
    st, r, _ = c.req("GET", "/api/client-reports/out?campaign=SOLAR"); check("Reports", "other client", "report on a ZZDEMO campaign refused", st == 403, st)
    st, r, _ = d.req("GET", "/api/client-reports/out?date_from=2026-01-01&date_to=2026-12-31"); check("Reports", "demo client", "more than 31 days refused", st == 400, st)
    st, r, ct = d.req("GET", "/api/client-reports/xc?campaign=SOLAR&format=csv")
    check("Reports", "demo client", "CSV download", st == 200 and "text/csv" in ct, (st, ct))
    st, r, _ = d.req("GET", "/api/client-reports/xc")
    allc = {row[2] for row in r.get("rows", [])} if st == 200 else set()
    ig_ok = all(x in DEMO or x.endswith("_XFER") for x in allc)
    check("Reports", "demo client", "export calls (all campaigns) shows only own campaigns / groups", st == 200 and ig_ok, allc)
    st, r, _ = d.req("GET", "/api/client-reports/rt"); check("Reports", "demo client", "live report: no remote-agent lines or other clients", st == 200 and "R/" not in json.dumps(r), st)
    st, _, _ = a.req("GET", "/api/client-reports/out"); check("Reports", "agent", "agent refused", st in (401, 403), st)
    st, r, _ = d.req("GET", "/api/client-reports/out?campaign=SOLAR")
    check("Reports", "demo client", "outbound report has calls-per-hour chart", st == 200 and r.get("chart") and sum(x["calls"] for x in r["chart"]["hours"]) == r["totals"].get("calls"), (r.get("chart") or {}).get("title"))
    st, b, _ = d.req("POST", "/api/client-reports/out/email-daily", {"on": True, "email": "not-an-email"}); check("Email daily", "demo client", "bad email refused", st == 400, st)
    st, b, _ = d.req("POST", "/api/client-reports/rt/email-daily", {"on": True, "email": "demo@example.com"}); check("Email daily", "demo client", "live report cannot be emailed", st == 400, st)
    st, b, _ = d.req("POST", "/api/client-reports/out/email-daily", {"on": True, "email": "demo@example.com", "campaign": "ZZTEST"}); check("Email daily", "demo client", "other client's campaign refused", st == 403, st)
    st, b, _ = d.req("POST", "/api/client-reports/out/email-daily", {"on": True, "email": "demo@example.com", "campaign": "SOLAR"})
    st2, s2, _ = d.req("GET", "/api/client-reports/email-daily")
    check("Email daily", "demo client", "saved and listed (sending not on yet)", st == 200 and s2["subscriptions"].get("out", {}).get("email") == "demo@example.com" and s2["sending"] is False, s2)
    st, b, _ = d.req("POST", "/api/client-reports/out/email-daily", {"on": False}); st2, s2, _ = d.req("GET", "/api/client-reports/email-daily")
    check("Email daily", "demo client", "turned off again", st == 200 and "out" not in s2["subscriptions"], s2)
    st2, s3, _ = c.req("GET", "/api/client-reports/email-daily"); check("Email daily", "other client", "sees only own subscriptions", "out" not in s3.get("subscriptions", {}), s3)

    # ------------------------------------------------------------ reports, VICIdial style (client_reports_vici)
    st, vo, _ = d.req("GET", "/api/client-reports/vici/options")
    names = [g["name"] for g in vo.get("menu", [])] if st == 200 else []
    vids = [r["id"] for g in vo.get("menu", []) for r in g["reports"]] if st == 200 else []
    check("VICIdial reports", "demo client", "VICIdial's 5 groups with the report list", names == ["Real-Time Reports", "Inbound and Outbound Calling Reports",
          "Agent Reports", "Time Clock Reports", "Other Reports and Links"] and len(vids) >= 36, (names, len(vids)))
    check("VICIdial reports", "demo client", "option boxes hold only own campaigns, lists, users", st == 200
          and {x["id"] for x in vo["campaigns"]} <= DEMO | set(made["campaigns"]) and all(x["campaign"] in DEMO for x in vo["lists"]) and vo["ugroups"] == ["ZZDEMO"]
          and not no_secret_fields(vo), (len(vo.get("campaigns", [])), vo.get("ugroups")))
    u1 = vo["users"][0]["id"] if st == 200 and vo["users"] else ""
    bad = []
    for g in vo.get("menu", []):
        for r in g["reports"]:
            st, x, _ = d.req("GET", f"/api/client-reports/vici/{r['id']}?user={u1}")
            if st != 200 or (not x.get("unavailable") and not x.get("sections")) or (bool(r["unavailable"]) != bool(x.get("unavailable"))) or no_secret_fields(x):
                bad.append((r["id"], st))
    check("VICIdial reports", "demo client", "every report runs or says why it cannot", not bad, bad)
    day = sql("select curdate()")
    for cid in ("SOLAR", "MEDADV"):
        st, x, _ = d.req("GET", f"/api/client-reports/vici/out?campaigns={cid}")
        B = f"call_date >= '{day} 00:00:00' and call_date <= '{day} 23:59:59' and campaign_id='{cid}'"
        ha = sql(f"select group_concat(concat(char(39),status,char(39))) from (select status from vicidial_statuses where human_answered='Y' "
                 f"union select status from vicidial_campaign_statuses where human_answered='Y' and campaign_id='{cid}') x")
        want = [int(sql(f"select count(*) from vicidial_log where {B}")), int(sql(f"select count(*) from vicidial_log where {B} and status IN({ha})")),
                int(sql(f"select count(*) from vicidial_log where {B} and status='DROP' and (length_in_sec <= 6000 or length_in_sec is null)")),
                int(sql(f"select count(*) from vicidial_log where {B} and status IN('B','DC','N') and (length_in_sec <= 60 or length_in_sec is null)"))]
        t = x.get("totals", {}) if st == 200 else {}
        got = [t.get("calls"), t.get("human_answered"), t.get("drops"), t.get("na_manual")]
        check("VICIdial reports", "demo client", f"Outbound Calling Report totals = VICIdial's AST_VDADstats SQL ({cid})", got == want, (got, want))
    st, x, _ = d.req("GET", "/api/client-reports/vici/in?ingroups=SOLAR_XFER")
    B = f"call_date >= '{day} 00:00:00' and call_date <= '{day} 23:59:59' and campaign_id='SOLAR_XFER'"
    want = [int(sql(f"select count(*) from vicidial_closer_log where {B}")),
            int(sql(f"select count(*) from vicidial_closer_log where {B} and status NOT IN('DROP','XDROP','HXFER','QVMAIL','HOLDTO','LIVE','QUEUE','TIMEOT','AFTHRS','NANQUE','IQNANQ','INBND','MAXCAL')")),
            int(sql(f"select count(*) from vicidial_closer_log where {B} and status IN('DROP','XDROP') and (length_in_sec <= 49999 or length_in_sec is null)"))]
    t = x.get("totals", {}) if st == 200 else {}
    check("VICIdial reports", "demo client", "Inbound Report totals = VICIdial's AST_CLOSERstats SQL (SOLAR_XFER)", [t.get("calls"), t.get("answered"), t.get("drops")] == want,
          ([t.get("calls"), t.get("answered"), t.get("drops")], want))
    st, x, _ = d.req("GET", "/api/client-reports/vici/out")
    secs = [y["title"] for y in x.get("sections", [])]
    check("VICIdial reports", "demo client", "Outbound report has VICIdial's sections", secs[:4] == ["TOTALS", "HUMAN ANSWERS", "DROPS", "NO ANSWERS"]
          and "CALL STATUS STATS" in secs and "AGENT STATS" in secs, secs)
    st, x, _ = d.req("GET", "/api/client-reports/vici/out?shift=AM&rollover=Y&graph=Y")
    check("VICIdial reports", "demo client", "shift / rollover / bottom graph options work", st == 200 and x["time_range"].endswith("15:14:59")
          and x["sections"][-1]["title"].startswith("TIME STATS"), x.get("time_range"))
    for q, why in (("campaigns=ZZTEST", "another client's campaign"), ("lists=99901", "another client's list"), ("ingroups=AGENTDIRECT", "a group outside the account"),
                   ("ugroups=ZZCLIENT", "another user group"), ("user=zz_test_admin", "a user outside the account"), ("statuses=A%27B", "a bad status")):
        st, x, _ = d.req("GET", f"/api/client-reports/vici/out?{q}")
        check("VICIdial reports", "demo client", f"{why} refused", st in (400, 403), st)
    st, x, _ = c.req("GET", "/api/client-reports/vici/out?campaigns=SOLAR"); check("VICIdial reports", "other client", "ZZDEMO campaign refused", st == 403, st)
    st, x, _ = a.req("GET", "/api/client-reports/vici/options"); check("VICIdial reports", "agent", "agent refused", st in (401, 403), st)
    st, x, ct = d.req("GET", "/api/client-reports/vici/out?campaigns=SOLAR&format=csv")
    check("VICIdial reports", "demo client", "DOWNLOAD whole report as CSV", st == 200 and "text/csv" in ct and "---------- TOTALS" in str(x), (st, ct))
    st, x, ct = d.req("GET", "/api/client-reports/vici/out?campaigns=SOLAR&format=csv&section=4")
    check("VICIdial reports", "demo client", "DOWNLOAD one section as CSV", st == 200 and "HANGUP REASON" in str(x) and "TOTALS" not in str(x), st)
    st, x, _ = d.req("GET", "/api/client-reports/vici/out?archived=Y")
    check("VICIdial reports", "demo client", "archived data: plain message, no table names", st == 200 and x.get("unavailable")
          and x.get("note") == "Archived data isn't available on your account yet. Ask your account manager.", x.get("note"))
    plain = "This report isn't available on your account yet. Ask your account manager."
    na = [r for g in vo.get("menu", []) for r in g["reports"] if r["unavailable"]]
    check("VICIdial reports", "demo client", "reports that cannot run: same plain message, no table names", na and all(r["unavailable"] == plain for r in na)
          and "vicidial_" not in json.dumps(vo["menu"]) and "grant" not in json.dumps(vo["menu"]).lower(), [r["id"] for r in na])
    st, x, _ = d.req("GET", "/api/client-reports/vici/outivr"); check("VICIdial reports", "demo client", "a report that cannot run says the plain message", st == 200 and x.get("note") == plain, x.get("note"))
    st, x, _ = o.req("GET", "/api/client-reports/vici/options")
    check("VICIdial reports", "owner", "owner sees the technical reason", st == 200 and any("read-only grant" in (r["unavailable"] or "") for g in x["menu"] for r in g["reports"]), st)
    for rid in ("did", "ivr", "fcl", "tc", "tcs", "tcd", "cb"):
        st, x, _ = d.req("GET", f"/api/client-reports/vici/{rid}")
        check("VICIdial reports", "demo client", f"{rid} runs now that the panel may read its table", st == 200 and not x.get("unavailable") and x.get("sections"), (st, x.get("note")))
    day = sql("select curdate()")
    want = int(sql(f"select count(*) from vicidial_did_log where call_date >= '{day} 00:00:00' and call_date <= '{day} 23:59:59' and extension='8555550142'") or 0)
    st, x, _ = d.req("GET", "/api/client-reports/vici/did?dids=8555550142")
    check("VICIdial reports", "demo client", "Inbound DID Report count = VICIdial's did_log (8555550142)", st == 200 and x["totals"].get("calls") == want, (x.get("totals"), want))
    st, x, _ = d.req("GET", "/api/client-reports/vici/did?dids=1234567890"); check("VICIdial reports", "demo client", "another number (DID) refused", st == 403, st)
    for sub in ("DID%20Summary", "Agent%20DID"):
        st, x, _ = d.req("GET", f"/api/client-reports/vici/did?sub={sub}"); check("VICIdial reports", "demo client", f"DID variant {sub.replace('%20', ' ')} runs", st == 200 and x.get("sections"), st)
    st, x, _ = d.req("GET", "/api/client-reports/vici/in?sub=by%20DID&dids=8555550142"); check("VICIdial reports", "demo client", "Inbound Report by DID runs", st == 200 and x.get("sections"), st)
    st, b, _ = d.req("POST", "/api/client-reports/apd/email-daily", {"on": True, "email": "demo@example.com", "campaign": "SOLAR"})
    check("Email daily", "demo client", "a VICIdial-style report can be emailed daily", st == 200, (st, detail(b)))
    st, b, _ = d.req("POST", "/api/client-reports/wb/email-daily", {"on": True, "email": "demo@example.com"}); check("Email daily", "demo client", "live whiteboard cannot be emailed", st == 400, st)
    d.req("POST", "/api/client-reports/apd/email-daily", {"on": False})

    # ------------------------------------------------------------ the last four VICIdial reports (client_reports_more)
    MR = "VICIdial reports"
    d3 = sql("select curdate() - interval 3 day")
    B3 = f"call_date >= '{d3} 00:00:00' and call_date <= '{day} 23:59:59'"
    for rid in ("fc", "src", "pass", "pcr"):
        st, x, _ = d.req("GET", f"/api/client-reports/vici/{rid}?date_from={d3}&date_to={day}")
        check(MR, "demo client", f"{rid} is built and runs", st == 200 and not x.get("unavailable") and x.get("sections") and not no_secret_fields(x), (st, x.get("note")))
        st, x, _ = c.req("GET", f"/api/client-reports/vici/{rid}?campaigns=SOLAR"); check(MR, "other client", f"{rid}: ZZDEMO campaign refused", st == 403, st)
        st, x, _ = a.req("GET", f"/api/client-reports/vici/{rid}"); check(MR, "agent", f"{rid}: agent refused", st in (401, 403), st)
    st, x, _ = d.req("GET", f"/api/client-reports/vici/fc?ingroups=SOLAR_XFER&date_from={d3}&date_to={day}")
    want = int(sql(f"select count(*) from vicidial_closer_log where {B3} and campaign_id='SOLAR_XFER'"))
    tb = next((y for y in x.get("sections", []) if y["title"].startswith("USERS NEEDED PER HOUR")), {})
    check(MR, "demo client", "Inbound Forecasting: calls = closer_log (SOLAR_XFER, 4 days), users needed per hour", st == 200 and x["totals"]["calls"] == want > 0
          and tb.get("rows") and sum(int(r[1].replace(",", "")) for r in tb["rows"]) == want and x["totals"]["peak_users"] >= 1, (x.get("totals"), want))
    st, x, _ = d.req("GET", f"/api/client-reports/vici/fc?sub=Advanced&ingroups=SOLAR_XFER&date_from={d3}&date_to={day}")
    check(MR, "demo client", "Inbound Forecasting Advanced: one section per day of the week", st == 200
          and sum(1 for y in x.get("sections", []) if "DAY - USERS NEEDED" in y["title"]) >= 2, [y["title"] for y in x.get("sections", [])])
    st, x, _ = d.req("GET", "/api/client-reports/vici/fc?ingroups=AGENTDIRECT"); check(MR, "demo client", "Forecasting: a group outside the account refused", st == 403, st)
    st, x, _ = d.req("GET", f"/api/client-reports/vici/src?campaigns=SOLAR&date_from={d3}&date_to={day}")
    want = int(sql(f"select count(*) from vicidial_log where {B3} and campaign_id='SOLAR'"))
    srcs = [r[0] for r in next((y for y in x.get("sections", []) if y["title"] == "LEAD SOURCE SUMMARY"), {}).get("rows", [])]
    check(MR, "demo client", "Lead Source: calls = vicidial_log (SOLAR), split by the lead's source", st == 200 and x["totals"]["calls"] == want > 0
          and "WEB_FORM" in srcs and srcs[-1] == "TOTAL:", (x.get("totals"), want, srcs))
    st, x, _ = d.req("GET", "/api/client-reports/vici/pass?campaigns=SOLAR")
    sl = sql("select group_concat(list_id) from vicidial_lists where campaign_id='SOLAR'") or "0"
    want = int(sql(f"select count(*) from vicidial_log where list_id in ({sl})"))
    allp = next((y for y in x.get("sections", []) if y["title"].startswith("ALL LISTS")), {})
    check(MR, "demo client", "Lists Pass: calls = vicidial_log on SOLAR's lists, 1st and 2nd pass shown", st == 200 and x["totals"]["calls"] == want > 0
          and [r[0] for r in allp.get("rows", [])][:2] == ["1st pass", "2nd pass"], (x.get("totals"), want, [r[0] for r in allp.get("rows", [])]))
    st, x, _ = d.req("GET", "/api/client-reports/vici/pass?lists=99901"); check(MR, "demo client", "Lists Pass: another client's list refused", st == 403, st)
    dc = ",".join(f"'{z}'" for z in sorted(DEMO))
    want = int(sql(f"select count(*) from vicidial_agent_log where event_time >= '{day} 00:00:00' and event_time <= '{day} 23:59:59' and campaign_id in ({dc}) "
                   "and status is not null and status <> '' and wait_sec<65000 and talk_sec<65000 and dispo_sec<65000 "
                   "and user in (select user from vicidial_users where user_group='ZZDEMO')"))
    st, x, _ = d.req("GET", "/api/client-reports/vici/pcr")
    calls = next((y for y in x.get("sections", []) if y["title"] == "CALLS"), {})
    check(MR, "demo client", "Performance Comparison: 4 periods side by side, today's calls = agent_log", st == 200 and x["totals"]["calls"] == want > 0
          and calls.get("cols", [])[2:] == ["DATES PICKED", "1 DAY BEFORE", "LAST 7 DAYS", "LAST 30 DAYS"], (x.get("totals"), want, calls.get("cols")))
    st, x, ct = d.req("GET", "/api/client-reports/vici/pass?campaigns=SOLAR&format=csv"); check(MR, "demo client", "Lists Pass DOWNLOAD (CSV)", st == 200 and "text/csv" in ct, st)

    # ------------------------------------------------------------ Quick reports (client_reports_quick)
    QR = "Quick reports"
    check(QR, "demo client", "4 quick reports on top: Sales, List results, Sale recordings, Download numbers",
          [x["id"] for x in vo.get("quick", [])] == ["sales", "listres", "salerec", "nums"], [x["id"] for x in vo.get("quick", [])])
    for x in vo.get("quick", []):
        st, b, _ = d.req("GET", f"/api/client-reports/vici/{x['id']}")
        check(QR, "demo client", f"{x['name']} runs", st == 200 and b.get("sections") and not no_secret_fields(b), (st, detail(b)))
        st, b, _ = c.req("GET", f"/api/client-reports/vici/{x['id']}?campaigns=SOLAR"); check(QR, "other client", f"{x['name']}: ZZDEMO campaign refused", st == 403, st)
        st, b, _ = c.req("GET", f"/api/client-reports/vici/{x['id']}")
        check(QR, "other client", f"{x['name']}: nothing of ZZDEMO", st == 200 and "SOLAR" not in json.dumps(b), st)
    st, b, _ = a.req("GET", "/api/client-reports/vici/sales"); check(QR, "agent", "agent refused", st in (401, 403), st)
    st, b, _ = d.req("GET", "/api/client-reports/vici/nums?statuses=A%27B"); check(QR, "demo client", "a bad status refused", st == 400, st)
    st, b, _ = d.req("GET", "/api/client-reports/vici/sales?lists=99901"); check(QR, "demo client", "another client's list refused", st == 403, st)
    # Sales = VICIdial's own rows (SOLAR, today): outbound sales + inbound / transfer sales on SOLAR's lists in its inbound groups
    B = f"call_date >= '{day} 00:00:00' and call_date <= '{day} 23:59:59'"
    sl = sql("select group_concat(list_id) from vicidial_lists where campaign_id='SOLAR'") or "0"
    igs = [g for g in (sql("select closer_campaigns from vicidial_campaigns where campaign_id='SOLAR'") or "").split() if g != "-" and not g.startswith("AGENTDIRECT")]
    want = int(sql(f"select count(*) from vicidial_log where {B} and campaign_id='SOLAR' and status='SALE'"))
    if igs:
        want += int(sql(f"select count(*) from vicidial_closer_log where {B} and status='SALE' and list_id in ({sl}) and campaign_id in ("
                        + ",".join(f"'{g}'" for g in igs) + ")"))
    st, sb, _ = d.req("GET", "/api/client-reports/vici/sales?campaigns=SOLAR")
    every = next((x for x in sb.get("sections", []) if x["title"] == "EVERY SALE"), {}) if st == 200 else {}
    check(QR, "demo client", "Sales (SOLAR today) = VICIdial's sale rows", st == 200 and sb["totals"]["sales"] == want and len(every.get("rows", [])) == want and want > 0,
          (sb.get("totals"), want))
    check(QR, "demo client", "every sale has date, phone, list, campaign, user, status", every.get("cols", [])[:6] == ["DATE", "PHONE NUMBER", "LIST", "CAMPAIGN", "USER", "STATUS"]
          and all(r[1] and r[3] == "SOLAR" and r[5] == "SALE" for r in every.get("rows", [])), every.get("cols"))
    per = next((x for x in sb.get("sections", []) if x["title"].startswith("SALES PER USER")), {})
    check(QR, "demo client", "sales per user add up to the total", per and per["rows"][-1][2] == f"{want:,}"
          and sum(int(r[2].replace(",", "")) for r in per["rows"][:-1]) == want, per.get("rows", [])[-1:])
    st, x, ct = d.req("GET", "/api/client-reports/vici/sales?campaigns=SOLAR&format=csv"); check(QR, "demo client", "Sales DOWNLOAD (CSV)", st == 200 and "text/csv" in ct and "EVERY SALE" in str(x), st)
    # List results = vicidial_list counts
    lid = sl.split(",")[0]
    st, lb, _ = d.req("GET", f"/api/client-reports/vici/listres?lists={lid}")
    t = lb.get("totals", {}) if st == 200 else {}
    check(QR, "demo client", f"List results (list {lid}): leads and sales = vicidial_list", st == 200 and t.get("leads") == int(sql(f"select count(*) from vicidial_list where list_id={lid}"))
          and t.get("sales") == int(sql(f"select count(*) from vicidial_list where list_id={lid} and status='SALE'"))
          and t.get("not_called") == int(sql(f"select count(*) from vicidial_list where list_id={lid} and status='NEW'")), t)
    check(QR, "demo client", "List results has the columns asked for", st == 200 and lb["sections"][1]["cols"][3:11] == ["TOTAL LEADS", "CALLED", "NOT CALLED", "SALE", "DNC",
          "ANSWERING MACHINE", "DISCONNECTED / WRONG", "NO ANSWER"], lb.get("sections", [{}, {}])[1].get("cols"))
    check(QR, "demo client", "one section (and DOWNLOAD) per list", st == 200 and any(x["title"].startswith(f"LIST {lid} ") for x in lb["sections"]), "")
    # Sale recordings: transfer leg too; play / download only for own calls
    d3 = sql("select curdate() - interval 3 day")
    st, rb, _ = d.req("GET", f"/api/client-reports/vici/salerec?date_from={d3}&date_to={day}")
    rs = next((x for x in rb.get("sections", []) if x["title"] == "SALE RECORDINGS"), {}) if st == 200 else {}
    recs = [m for lst in rs.get("recs", []) for m in lst]
    check(QR, "demo client", "Sale recordings: sales with recordings, transfer / three-way legs included", st == 200 and recs and rb["totals"]["xfer_legs"] > 0
          and any(m["leg"].startswith("Transfer") for m in recs), rb.get("totals"))
    one = next((m for m in recs if m["file"]), None)
    if one:
        st, x, ct = d.req("GET", f"/api/recording/{one['id']}"); check(QR, "demo client", "a sale recording plays (audio)", st == 200 and "audio" in ct, (st, ct))
        st, x, ct = d.req("GET", f"/api/recording/{one['id']}/download"); check(QR, "demo client", "a sale recording downloads", st == 200, st)
        st, x, _ = c.req("GET", f"/api/recording/{one['id']}"); check(QR, "other client", "another client's sale recording refused", st in (403, 404), st)
    else:
        check(QR, "demo client", "a sale recording has its audio file (seed)", False, "no file")
    # Download numbers: plain CSV, the statuses asked for, the dates asked for
    st, x, ct = d.req("GET", f"/api/client-reports/vici/nums?campaigns=SOLAR&statuses=SALE&date_from={d3}&date_to={day}&format=csv")
    lines = [ln for ln in str(x).splitlines() if ln.strip()]
    want = int(sql(f"select count(*) from vicidial_list where list_id in ({sl}) and status='SALE' and last_local_call_time >= '{d3} 00:00:00' "
                   f"and last_local_call_time <= '{day} 23:59:59'"))
    check(QR, "demo client", "Download numbers: plain CSV of the numbers with that status (= vicidial_list)", st == 200 and "text/csv" in ct
          and want > 0 and lines and lines[0].startswith("PHONE NUMBER") and len(lines) - 1 == want and all(",SALE," in ln for ln in lines[1:]), (len(lines) - 1, want))
    # Quick reports follow the design: number cards, plain tables, 7 plain results, a click on a count downloads those numbers
    rs = {x["id"]: x for x in vo.get("results", [])}
    check(QR, "demo client", "Download numbers: 7 plain results (machine, sale, DNC, disconnected, not interested, call back, no answer)",
          list(rs) == ["am", "sale", "dnc", "dc", "ni", "cb", "na"] and "A" in rs["am"]["statuses"] and "SALE" in rs["sale"]["statuses"]
          and "AB" in rs["na"]["statuses"] and "AB" not in rs["am"]["statuses"], {k: v["statuses"] for k, v in rs.items()})
    amq = ",".join(f"'{z}'" for z in rs.get("am", {}).get("statuses", ["-"]))
    want = int(sql(f"select count(*) from vicidial_list where list_id in ({sl}) and status in ({amq}) and last_local_call_time >= '{d3} 00:00:00' "
                   f"and last_local_call_time <= '{day} 23:59:59'"))
    st, x, _ = d.req("GET", f"/api/client-reports/vici/nums?campaigns=SOLAR&results=am&date_from={d3}&date_to={day}")
    cards = (x.get("sections") or [{}])[0].get("cards", []) if st == 200 else []
    prev = next((y for y in x.get("sections", []) if y.get("preview")), {})
    check(QR, "demo client", "Download numbers 'Answering machine' = VICIdial's A/AA/AM/AL leads; 'Numbers found' card; 5-row preview; big download button",
          st == 200 and x["totals"]["numbers"] == want > 0 and cards and cards[0]["k"] == "Numbers found" and cards[0]["v"] == f"{want:,}"
          and prev.get("preview") == 5 and prev.get("dl_label") == f"Download {want:,} numbers (CSV)" and all(r[2] == "Answering machine" for r in prev["rows"]),
          (x.get("totals"), want, cards[:1]))
    st, x, _ = d.req("GET", "/api/client-reports/vici/nums?results=everything"); check(QR, "demo client", "an unknown result refused", st == 400, st)
    st, x, _ = d.req("GET", f"/api/client-reports/vici/sales?campaigns=SOLAR")
    ks = [cc["k"] for cc in (x.get("sections") or [{}])[0].get("cards", [])] if st == 200 else []
    ev = next((y for y in x.get("sections", []) if y["title"] == "EVERY SALE"), {})
    check(QR, "demo client", "Sales cards: Sales, Sale rate, Top seller, Not yet in DNC; every sale has Play + DNC + Download numbers",
          ks == ["Sales", "Sale rate", "Top seller", "Not yet in DNC"] and ev.get("dnc_button") and ev.get("dl_label") == "Download numbers (CSV)"
          and ev.get("rec_col") == 7 and len(ev.get("recs", [])) == len(ev.get("rows", [])), ks)
    i_ev = next((i for i, y in enumerate(x.get("sections", [])) if y["title"] == "EVERY SALE"), -1)
    st, body, ct = d.req("GET", f"/api/client-reports/vici/sales?campaigns=SOLAR&format=csv&section={i_ev}&plain=1")
    check(QR, "demo client", "Download numbers (CSV) from Sales is one plain table", st == 200 and str(body).startswith("DATE,PHONE NUMBER") and "----------" not in str(body), str(body)[:60])
    st, x, _ = d.req("GET", f"/api/client-reports/vici/listres?lists={lid}")
    ks = [cc["k"] for cc in (x.get("sections") or [{}])[0].get("cards", [])] if st == 200 else []
    check(QR, "demo client", "List results cards: Lists, Best list, Bad numbers, DNC; sale / DNC / machine / disconnected counts are links",
          ks == ["Lists", "Best list", "Bad numbers", "DNC"] and x["sections"][1].get("num_links") == {"6": "sale", "7": "dnc", "8": "am", "9": "dc"}, ks)
    sq = ",".join(f"'{z}'" for z in rs.get("sale", {}).get("statuses", ["-"]))
    want = int(sql(f"select count(*) from vicidial_list where list_id={lid} and status in ({sq})"))
    st, body, ct = d.req("GET", f"/api/client-reports/vici/nums?lists={lid}&results=sale&anydate=Y&format=csv")
    got = len([ln for ln in str(body).splitlines() if ln.strip()]) - 1
    check(QR, "demo client", f"a click on list {lid}'s sale count downloads those numbers (any date) = vicidial_list", st == 200 and got == want, (got, want))
    st, body, _ = c.req("GET", f"/api/client-reports/vici/nums?lists={lid}&results=sale&anydate=Y&format=csv"); check(QR, "other client", "those numbers refused", st == 403, st)

    # Add these numbers to DNC: confirm count, scope, change log; then put the campaign DNC back
    before = DNC_BEFORE = solar_dnc()
    n_dnc = sb.get("totals", {}).get("dnc_numbers", 0)
    st, b, _ = d.req("POST", "/api/client-reports/vici/sales/dnc?campaigns=SOLAR", {"expect": n_dnc + 1})
    check(QR, "demo client", "DNC: refused when the count is not the one the client saw", st == 409
          and solar_dnc() == before, st)
    st, b, _ = c.req("POST", "/api/client-reports/vici/sales/dnc?campaigns=SOLAR", {"expect": n_dnc}); check(QR, "other client", "DNC on a ZZDEMO campaign refused", st == 403, st)
    st, b, _ = a.req("POST", "/api/client-reports/vici/sales/dnc?campaigns=SOLAR", {"expect": n_dnc}); check(QR, "agent", "DNC refused", st in (401, 403), st)
    st, b, _ = d.req("POST", "/api/client-reports/vici/sales/dnc?campaigns=SOLAR", {"expect": n_dnc})
    after = solar_dnc()
    sold = {r[1] for r in every.get("rows", [])}
    check(QR, "demo client", "DNC: every sold number is now on SOLAR's DNC", st == 200 and sold <= after and b.get("added") == len(after - before), (st, detail(b), len(sold - after)))
    check(QR, "demo client", "DNC: written to the change log", int(psql("select count(*) from change_log where area='dnc' and action='from_sales' and panel_user='zz_demo' "
          "and changed_at > now() - interval 5 minute") or 0) >= 1, "")
finally:
    if DNC_BEFORE is not None:      # remove only the numbers this test added to SOLAR's DNC
        for p in solar_dnc() - DNC_BEFORE:
            if p.isdigit():
                sql(f"delete from vicidial_campaign_dnc where campaign_id='SOLAR' and phone_number='{p}'")
        check("Quick reports", "demo client", "DNC put back as it was (test)", solar_dnc() == DNC_BEFORE, "")
    # ------------------------------------------------------------ cleanup (only what this test made)
    for cid in made["campaigns"]:
        if not cid or cid in DEMO or not cid.isalnum():
            continue
        for t in ("vicidial_campaigns", "vicidial_campaign_stats", "vicidial_campaign_statuses", "vicidial_campaign_hotkeys",
                  "vicidial_pause_codes", "vicidial_lead_recycle"):
            sql(f"delete from {t} where campaign_id='{cid}'")
        psql(f"delete from campaign_settings where campaign_id='{cid}'")
        psql(f"delete from archived_items where kind='campaign' and item_id='{cid}'")
        sql(f"update vicidial_user_groups set allowed_campaigns=replace(allowed_campaigns,' {cid} ',' ') where user_group='ZZDEMO'")
    for lid in made["lists"]:
        sql(f"delete from vicidial_list where list_id={int(lid)}"); sql(f"delete from vicidial_lists where list_id={int(lid)}")
    for u in made["users"]:
        if u and u.isdigit() and sql(f"select user_group from vicidial_users where user='{u}'") == "ZZDEMO" and sql(f"select user_code from vicidial_users where user='{u}'") != "SEED_DEMO":
            sql(f"delete from vicidial_users where user='{u}'"); psql(f"delete from force_pw_change where panel_user='{u}'")
    sql("update vicidial_campaigns set active='Y' where campaign_id='SOLAR'")
    psql("delete from panel_settings where skey like 'mail:zz_demo:%'")
    left = sql("select count(*) from vicidial_campaigns where campaign_name like 'ZZ Wizard%' or campaign_name='ZZ Over Limit'")
    print(f"cleanup: test campaigns left {left}")

_fixed = guard_restore(GUARD)
check("Safety", "all", "no non-test campaign or list was left changed", not _fixed, "; ".join(_fixed))
fails = [r for r in RESULTS if not r[3]]
print(f"\nClient v1 API: {len(RESULTS) - len(fails)} pass / {len(fails)} fail")
sys.exit(1 if fails else 0)
