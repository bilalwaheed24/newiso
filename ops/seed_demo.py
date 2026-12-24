#!/usr/bin/env python3
"""Demo data for the Client Panel, for the TEST server only.

    python3.11 ops/seed_demo.py            # create or refresh (idempotent)
    python3.11 ops/seed_demo.py --remove   # remove every seeded row, nothing else
    python3.11 ops/seed_demo.py --live     # only refresh the "signed in" users

What it makes (all in client group ZZDEMO, manager login zz_demo):
  14 campaigns, 22 lists with fake 555-01xx leads, 30 users (8101-8130), 10 remote
  agents, 8 inbound groups and 3 DIDs (all OFF), and 4 days of call, agent,
  login, recording and callback rows written straight into the log tables.

NO DIALING: every seeded campaign is a copy of ZZTEST (dial method MANUAL, dial
prefix 0000, which matches no carrier), inbound groups and DIDs are inactive, and
the leads are fictional 555-01xx numbers. No call is ever placed.

Every seeded row carries a marker (SEED_DEMO in a description/comment column, or a
'SEED' uniqueid prefix) and IDs that did not exist before; --remove deletes only
rows with both. Refuses to run unless the server is the test server.
"""
import argparse
import glob
import json
import os
import random
import secrets
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timedelta

import pymysql

TEST_SERVER_IP = "95.217.114.112"
MARK = "SEED_DEMO"
GROUP = "ZZDEMO"
MANAGER = "zz_demo"
LOGINS = os.environ.get("PANEL_TEST_LOGINS", "/root/idrak-test/logins.txt")

CAMPS = [  # id, name, state, kind
    ("SOLAR", "Solar Leads", "dialing"), ("HOMEIMP", "Home Improvement", "dialing"),
    ("ROOF", "Roofing Test", "off"), ("MEDADV", "Medicare Advantage", "dialing"),
    ("FINEXP", "Final Expense", "noleads"), ("AUTOINS", "Auto Insurance", "dialing"),
    ("WINDOWS", "Windows & Doors", "off"), ("HVAC", "HVAC Spring", "hours"),
    ("DEBT", "Debt Relief", "dialing"), ("ACA", "ACA Health", "off"),
    ("BATH", "Bath Remodel", "dialing"), ("WATER", "Water Filters", "off"),
    ("PEST", "Pest Control", "hours"), ("SOLARCB", "Solar Callbacks", "dialing"),
]
CAMP_IDS = [c[0] for c in CAMPS]
LIST_CAMPS = ["SOLAR", "HOMEIMP", "MEDADV", "FINEXP", "AUTOINS", "HVAC", "DEBT", "BATH", "SOLARCB"]
LIST_NAMES = ["December leads", "November leads", "Referral list", "Web forms Dec", "Aged leads 2025", "Re-dial batch",
              "Trade show", "Facebook Dec", "Zip 75xxx", "Zip 30xxx", "Spanish leads", "Old customers"]
# own list range 991000-991099 (the panel API tests use 990000-990010 for ZZCLIENT)
LIST_MIN, LIST_MAX = 991000, 991099
LIST_IDS = [991001 + i for i in range(22)]
FIRST = ["Ali", "Hina", "Usman", "Sana", "Bilal", "Zara", "Omar", "Nida", "Fahad", "Ayesha", "Hamza", "Mehwish", "Kashif",
         "Rabia", "Saad", "Iqra", "Danish", "Maria", "Tariq", "Fatima", "Asim", "Sadia", "Junaid", "Amna", "Waqas", "Hira",
         "Adeel", "Sobia", "Faisal", "Komal"]
LAST = ["Raza", "Malik", "Tariq", "Iqbal", "Ahmed", "Shah", "Farooq", "Khan", "Butt", "Siddiqui", "Qureshi", "Javed",
        "Hussain", "Aslam", "Akhtar"]
USERS = [str(8101 + i) for i in range(30)]
USER_CAMPS = ["SOLAR", "HOMEIMP", "MEDADV", "AUTOINS", "DEBT"]
LIVE = ["call", "ready", "call", "pause", "off", "call", "ready", "off", "call", "off"]
RAS = [("SOLAR", "SOLAR_XFER"), ("SOLAR", "SOLAR_XFER"), ("HOMEIMP", "HI_XFER"), ("MEDADV", "MED_XFER"),
       ("MEDADV", "MED_XFER"), ("FINEXP", "FE_XFER"), ("AUTOINS", "AUTO_XFER"), ("ROOF", "ROOF_XFER"),
       ("DEBT", "DEBT_XFER"), ("WINDOWS", "WIN_XFER")]
RA_STARTS = [str(7001 + i * 5) for i in range(10)]
INGROUPS = sorted({ig for _, ig in RAS})
DIDS = [("8555550142", "SOLAR_XFER"), ("8555550143", "MED_XFER"), ("8555550144", "HI_XFER")]
CALL_TIME_CLOSED = "SEEDCLSD"
TEMPLATE = "DEMO"
# outcome mix of the design's Outbound Calling Report example
OUTCOMES = [("NA", 45.7), ("NI", 25.4), ("CALLBK", 9.6), ("XFER", 3.8), ("SALE", 3.0), ("A", 5.0), ("B", 3.0),
            ("DROP", 1.2), ("DC", 3.3)]


def conn():
    return pymysql.connect(unix_socket="/run/mysql/mysql.sock", user="root", database="asterisk",
                           autocommit=False, cursorclass=pymysql.cursors.DictCursor, charset="utf8mb4")


def guard(cur):
    cur.execute("SELECT server_ip FROM servers")
    ips = {r["server_ip"] for r in cur.fetchall()}
    if TEST_SERVER_IP not in ips:
        sys.exit(f"Refusing: this is not the test server ({TEST_SERVER_IP}).")


def owned(cur, sql, args):
    cur.execute(sql, args)
    return {list(r.values())[0] for r in cur.fetchall()}


def ph(seq):
    return ",".join(["%s"] * len(seq))


# --------------------------------------------------------------------------- history
PANEL_DB = os.environ.get("PANEL_DB", "client_panel")
OWNER_DEMO = "zz_test_admin"   # a level-9 test login: shown to the client as "Account manager"


def history(cur):
    """A few days of History for the demo campaigns (change_log rows with source='seed'; --remove deletes them)."""
    cur.execute(f"DELETE FROM {PANEL_DB}.change_log WHERE source='seed'")
    now = datetime.now().replace(microsecond=0)
    l = {c: [x for x, cc in zip(LIST_IDS, (LIST_CAMPS * 3)[:len(LIST_IDS)]) if cc == c] for c in LIST_CAMPS}
    rows = []
    for i, cid in enumerate(LIST_CAMPS):
        first = l[cid][0] if l[cid] else None
        base = now - timedelta(days=3, hours=i)
        rows += [
            (base, MANAGER, "campaigns", "create_from_template", cid, f"from=T{TEMPLATE}", "N"),
            (base + timedelta(minutes=20), OWNER_DEMO, "lists", "move", f"list={first}", "", cid),
            (base + timedelta(minutes=35), MANAGER, "leads", "import", f"list={first}", "", "added=1200"),
            (base + timedelta(minutes=40), MANAGER, "lists", "toggle", f"list={first}", "N", "Y"),
            (base + timedelta(hours=1), MANAGER, "campaigns", "dial_level", cid, "1", "1.5"),
            (now - timedelta(days=1, hours=i), MANAGER, "campaigns", "toggle", cid, "Y", "N"),
            (now - timedelta(hours=2 + i % 5, minutes=7 * i % 50), MANAGER, "campaigns", "toggle", cid, "N", "Y"),
        ]
    for at, who, area, action, target, old, new in rows:
        cur.execute(f"INSERT INTO {PANEL_DB}.change_log (changed_at, panel_user, area, action, target, old_value, new_value, "
                    "client_ip, source) VALUES (%s,%s,%s,%s,%s,%s,%s,'seed','seed')", (at, who, area, action, target, old, new))
    return len(rows)


# --------------------------------------------------------------------------- remove
def remove(cur):
    camps = owned(cur, f"SELECT campaign_id FROM vicidial_campaigns WHERE campaign_description=%s AND campaign_id IN ({ph(CAMP_IDS)})",
                  [MARK, *CAMP_IDS])
    lists = owned(cur, f"SELECT list_id FROM vicidial_lists WHERE list_description=%s AND list_id IN ({ph(LIST_IDS)})",
                  [MARK, *LIST_IDS])
    users = owned(cur, f"SELECT user FROM vicidial_users WHERE user_code=%s AND user IN ({ph(USERS + [MANAGER])})",
                  [MARK, *USERS, MANAGER])
    n = {}

    def run(label, sql, args):
        cur.execute(sql, args)
        n[label] = n.get(label, 0) + cur.rowcount

    run("history", f"DELETE FROM {PANEL_DB}.change_log WHERE source='seed'", [])
    run("call log", "DELETE FROM vicidial_log WHERE uniqueid LIKE 'SEED%%' AND user_group=%s", [GROUP])
    run("closer log", "DELETE FROM vicidial_closer_log WHERE uniqueid LIKE 'SEED%%' AND user_group=%s", [GROUP])
    run("did log", "DELETE FROM vicidial_did_log WHERE uniqueid LIKE 'SEED%%'", [])
    run("recordings", "DELETE FROM recording_log WHERE filename LIKE 'SEED_DEMO_%%'", [])
    n["demo audio files"] = remove_demo_audio()
    run("callbacks", "DELETE FROM vicidial_callbacks WHERE comments=%s", [MARK])
    if users:
        u = sorted(users)
        run("agent log", f"DELETE FROM vicidial_agent_log WHERE user IN ({ph(u)}) AND user_group=%s", [*u, GROUP])
        run("login log", f"DELETE FROM vicidial_user_log WHERE user IN ({ph(u)}) AND user_group=%s", [*u, GROUP])
        run("signed in", f"DELETE FROM vicidial_live_agents WHERE user IN ({ph(u)})", u)
        run("users", f"DELETE FROM vicidial_users WHERE user_code=%s AND user IN ({ph(u)})", [MARK, *u])
    run("remote agents", f"DELETE FROM vicidial_remote_agents WHERE extension_group=%s AND user_start IN ({ph(RA_STARTS)})",
        [MARK, *RA_STARTS])
    run("dids", f"DELETE FROM vicidial_inbound_dids WHERE did_description=%s AND did_pattern IN ({ph([d for d, _ in DIDS])})",
        [MARK, *[d for d, _ in DIDS]])
    run("inbound groups", f"DELETE FROM vicidial_inbound_groups WHERE group_name LIKE %s AND group_id IN ({ph(INGROUPS)})",
        ["% (seed)", *INGROUPS])
    # seed leads whose list is gone (e.g. a list deleted by hand): fake ___55501__ numbers in the seed ID set only
    run("orphan leads", f"DELETE FROM vicidial_list WHERE list_id IN ({ph(LIST_IDS)}) AND phone_number LIKE '___55501__' "
        "AND list_id NOT IN (SELECT list_id FROM vicidial_lists)", LIST_IDS)
    if lists:
        li = sorted(lists)
        run("leads", f"DELETE FROM vicidial_list WHERE list_id IN ({ph(li)})", li)
        run("hopper", f"DELETE FROM vicidial_hopper WHERE list_id IN ({ph(li)})", li)
        run("lists", f"DELETE FROM vicidial_lists WHERE list_description=%s AND list_id IN ({ph(li)})", [MARK, *li])
    if camps:
        c = sorted(camps)
        run("campaign stats", f"DELETE FROM vicidial_campaign_stats WHERE campaign_id IN ({ph(c)})", c)
        run("campaigns", f"DELETE FROM vicidial_campaigns WHERE campaign_description=%s AND campaign_id IN ({ph(c)})", [MARK, *c])
    run("campaign settings", f"DELETE FROM client_panel.campaign_settings WHERE updated_by=%s AND campaign_id IN ({ph(CAMP_IDS + ['T' + TEMPLATE])})",
        [MARK, *CAMP_IDS, "T" + TEMPLATE])
    run("template", "DELETE FROM client_panel.campaign_templates WHERE template_id=%s AND created_by=%s", [TEMPLATE, MARK])
    run("template campaign", "DELETE FROM vicidial_campaigns WHERE campaign_id=%s AND campaign_description=%s", ["T" + TEMPLATE, MARK])
    if n.get("template campaign"):
        run("template campaign stats", "DELETE FROM vicidial_campaign_stats WHERE campaign_id=%s", ["T" + TEMPLATE])
    run("call time", "DELETE FROM vicidial_call_times WHERE call_time_id=%s AND call_time_comments=%s", [CALL_TIME_CLOSED, MARK])
    cur.execute("SELECT group_name FROM vicidial_user_groups WHERE user_group=%s", (GROUP,))
    g = cur.fetchone()
    if g and g["group_name"] == "ZZ Demo Client":
        for t in ("client_limits", "agent_limits"):
            run(t, f"DELETE FROM client_panel.{t} WHERE user_group=%s", [GROUP])
        run("client group", "DELETE FROM vicidial_user_groups WHERE user_group=%s AND group_name=%s", [GROUP, "ZZ Demo Client"])
    return n


# --------------------------------------------------------------------------- create
def ensure_entities(cur, rnd):
    now = datetime.now()
    # client group + limits
    cur.execute("SELECT group_name FROM vicidial_user_groups WHERE user_group=%s", (GROUP,))
    g = cur.fetchone()
    if g and g["group_name"] != "ZZ Demo Client":
        sys.exit(f"Refusing: group {GROUP} exists and is not the demo group.")
    allowed = " " + " ".join(CAMP_IDS) + " -"
    if not g:
        cur.execute("INSERT INTO vicidial_user_groups (user_group, group_name, allowed_campaigns) VALUES (%s,%s,%s)",
                    (GROUP, "ZZ Demo Client", allowed))
    else:
        cur.execute("UPDATE vicidial_user_groups SET allowed_campaigns=%s WHERE user_group=%s", (allowed, GROUP))
    # user's request: the ZZCLIENT test client shows times in PKT too (only if it has no time zone yet)
    cur.execute("UPDATE client_panel.client_limits SET timezone='Asia/Karachi' WHERE user_group='ZZCLIENT' AND timezone IS NULL")
    cur.execute("REPLACE INTO client_panel.client_limits (user_group, max_campaigns, max_lists, list_id_min, list_id_max, "
                "allowed_templates, disabled, updated_at, updated_by, max_bot_lines, allow_bot_toggle, timezone) "
                "VALUES (%s,20,40,%s,%s,%s,0,%s,%s,60,1,'Asia/Karachi')", (GROUP, LIST_MIN, LIST_MAX, TEMPLATE, now, MARK))
    cur.execute("REPLACE INTO client_panel.agent_limits (user_group, max_agents, updated_at, updated_by) VALUES (%s,40,%s,%s)",
                (GROUP, now, MARK))

    # a call time that is (almost) never open, for the "outside calling hours" campaigns
    cur.execute("SELECT call_time_comments FROM vicidial_call_times WHERE call_time_id=%s", (CALL_TIME_CLOSED,))
    ct = cur.fetchone()
    if ct and ct["call_time_comments"] != MARK:
        sys.exit(f"Refusing: call time {CALL_TIME_CLOSED} exists and is not seed data.")
    if not ct:
        cur.execute("INSERT INTO vicidial_call_times (call_time_id, call_time_name, call_time_comments, ct_default_start, ct_default_stop) "
                    "VALUES (%s,'Demo: closed',%s,0,0)", (CALL_TIME_CLOSED, MARK))

    # inbound groups (inactive, no DID routes real calls to them)
    for ig in INGROUPS:
        cur.execute("SELECT group_name FROM vicidial_inbound_groups WHERE group_id=%s", (ig,))
        r = cur.fetchone()
        if r and not r["group_name"].endswith(" (seed)"):
            sys.exit(f"Refusing: inbound group {ig} exists and is not seed data.")
        if not r:
            cur.execute("INSERT INTO vicidial_inbound_groups (group_id, group_name, group_color, active, call_time_id) "
                        "VALUES (%s,%s,'#93C5FD','N','24hours')", (ig, ig.replace("_", " ").title() + " (seed)"))

    # campaigns: copies of ZZTEST (MANUAL, dial prefix 0000 -> never dials)
    cur.execute("SELECT dial_method, dial_prefix FROM vicidial_campaigns WHERE campaign_id='ZZTEST'")
    z = cur.fetchone()
    if not z or z["dial_method"] != "MANUAL" or z["dial_prefix"] != "0000":
        sys.exit("Refusing: ZZTEST is not the no-dialing template (MANUAL, prefix 0000).")
    for i, (cid, name, state) in enumerate(CAMPS):
        cur.execute("SELECT campaign_description FROM vicidial_campaigns WHERE campaign_id=%s", (cid,))
        r = cur.fetchone()
        if r and r["campaign_description"] != MARK:
            sys.exit(f"Refusing: campaign {cid} exists and is not seed data.")
        if not r:
            cur.execute("DROP TEMPORARY TABLE IF EXISTS seedc")
            cur.execute("CREATE TEMPORARY TABLE seedc SELECT * FROM vicidial_campaigns WHERE campaign_id='ZZTEST'")
            cur.execute("UPDATE seedc SET campaign_id=%s, campaign_description=%s", (cid, MARK))
            cur.execute("INSERT INTO vicidial_campaigns SELECT * FROM seedc")
            cur.execute("DROP TEMPORARY TABLE seedc")
        igs = sorted({ig for c, ig in RAS if c == cid})
        inbound = i % 5 == 3
        cur.execute("UPDATE vicidial_campaigns SET campaign_name=%s, campaign_description=%s, active=%s, dial_method='MANUAL', "
                    "dial_prefix='0000', manual_dial_prefix='0000', auto_dial_level=%s, local_call_time=%s, "
                    "campaign_allow_inbound=%s, closer_campaigns=%s, campaign_cid='8555550142', dial_statuses=' NEW NA B A DC -' "
                    "WHERE campaign_id=%s AND campaign_description=%s",
                    (name, MARK, "N" if state == "off" else "Y", ["1", "1.5", "2"][i % 3],
                     CALL_TIME_CLOSED if state == "hours" else "24hours", "Y" if inbound else "N",
                     (" " + " ".join(igs) + " -") if igs else "", cid, MARK))
        cur.execute("INSERT IGNORE INTO vicidial_campaign_stats (campaign_id) VALUES (%s)", (cid,))

    # one campaign template (an inactive copy of ZZTEST, like the owner's "save as template")
    cur.execute("SELECT created_by FROM client_panel.campaign_templates WHERE template_id=%s", (TEMPLATE,))
    t = cur.fetchone()
    if t and t["created_by"] != MARK:
        sys.exit(f"Refusing: template {TEMPLATE} exists and is not seed data.")
    cur.execute("SELECT campaign_description FROM vicidial_campaigns WHERE campaign_id=%s", ("T" + TEMPLATE,))
    tc = cur.fetchone()
    if tc and tc["campaign_description"] != MARK:
        sys.exit(f"Refusing: campaign T{TEMPLATE} exists and is not seed data.")
    if not tc:
        cur.execute("DROP TEMPORARY TABLE IF EXISTS seedc")
        cur.execute("CREATE TEMPORARY TABLE seedc SELECT * FROM vicidial_campaigns WHERE campaign_id='ZZTEST'")
        cur.execute("UPDATE seedc SET campaign_id=%s, campaign_description=%s, active='N', campaign_name='TEMPLATE Demo outbound'",
                    ("T" + TEMPLATE, MARK))
        cur.execute("INSERT INTO vicidial_campaigns SELECT * FROM seedc")
        cur.execute("DROP TEMPORARY TABLE seedc")
        cur.execute("INSERT IGNORE INTO vicidial_campaign_stats (campaign_id) VALUES (%s)", ("T" + TEMPLATE,))
    if not t:
        cur.execute("INSERT INTO client_panel.campaign_templates (template_id, name, source_campaign_id, notes, created_at, created_by) "
                    "VALUES (%s,'Demo outbound','ZZTEST','Seed demo template',%s,%s)", (TEMPLATE, now, MARK))
    for cid in CAMP_IDS + ["T" + TEMPLATE]:
        cur.execute("SELECT updated_by FROM client_panel.campaign_settings WHERE campaign_id=%s", (cid,))
        r = cur.fetchone()
        if not r or r["updated_by"] == MARK:
            cur.execute("REPLACE INTO client_panel.campaign_settings (campaign_id, locked, dial_min, dial_max, updated_at, updated_by, "
                        "redial_min_hours, redial_max_attempts, lock_dial_statuses) VALUES (%s,0,1,2,%s,%s,2,3,0)", (cid, now, MARK))

    # lists and leads
    for i, lid in enumerate(LIST_IDS):
        cid = LIST_CAMPS[i % len(LIST_CAMPS)]
        cur.execute("SELECT list_description FROM vicidial_lists WHERE list_id=%s", (lid,))
        r = cur.fetchone()
        if r and r["list_description"] != MARK:
            sys.exit(f"Refusing: list {lid} exists and is not seed data.")
        on = i % 3 != 2 or i < len(LIST_CAMPS)      # every campaign keeps at least its first list on
        if not r:
            cur.execute("INSERT INTO vicidial_lists (list_id, list_name, campaign_id, active, list_description, list_changedate) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", (lid, LIST_NAMES[i % len(LIST_NAMES)], cid, "Y" if on else "N", MARK, now))
        else:
            cur.execute("UPDATE vicidial_lists SET campaign_id=%s, active=%s WHERE list_id=%s", (cid, "Y" if on else "N", lid))
        cur.execute("SELECT COUNT(*) AS n FROM vicidial_list WHERE list_id=%s", (lid,))
        if cur.fetchone()["n"]:
            continue
        total = 400 + (i * 733) % 4600
        left = 0 if (i % 6 == 1 or cid == "FINEXP") else round(total * (((i * 37) % 90) + 5) / 100)
        rows = []
        for k in range(total):
            n = (i * 5000 + k)
            phone = f"{200 + (n // 100) % 800}55501{n % 100:02d}"
            called = k >= left
            st = "NEW" if not called else rnd.choice(["NA", "NI", "CALLBK", "B", "A", "SALE", "DNC"])
            rows.append((lid, phone, "1", rnd.choice(FIRST), rnd.choice(LAST), "Y" if called else "N", st,
                         -5.0 - (n % 4), now - timedelta(days=8), 1 if called else 0, rnd.choice(["TX", "GA", "FL", "CA", "NY"]), MARK))
        cur.executemany("INSERT INTO vicidial_list (list_id, phone_number, phone_code, first_name, last_name, called_since_last_reset, "
                        "status, gmt_offset_now, entry_date, called_count, state, vendor_lead_code) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)

    # users (level 1) and the demo manager (level 7)
    for i, u in enumerate(USERS):
        cur.execute("SELECT user_code FROM vicidial_users WHERE user=%s", (u,))
        r = cur.fetchone()
        if r and r["user_code"] != MARK:
            sys.exit(f"Refusing: user {u} exists and is not seed data.")
        if not r:
            cur.execute("INSERT INTO vicidial_users (user, pass, full_name, user_level, user_group, active, user_code) "
                        "VALUES (%s,%s,%s,1,%s,'Y',%s)", (u, secrets.token_urlsafe(12), f"{FIRST[i]} {LAST[i % len(LAST)]}", GROUP, MARK))
    cur.execute("SELECT user_code FROM vicidial_users WHERE user=%s", (MANAGER,))
    r = cur.fetchone()
    if r and r["user_code"] != MARK:
        sys.exit(f"Refusing: user {MANAGER} exists and is not seed data.")
    if not r:
        pw = secrets.token_urlsafe(12)
        cur.execute("INSERT INTO vicidial_users (user, pass, full_name, user_level, user_group, active, user_code) "
                    "VALUES (%s,%s,'ZZ Demo Manager',7,%s,'Y',%s)", (MANAGER, pw, GROUP, MARK))
        save_login(MANAGER, pw)

    # remote agents
    cur.execute("SELECT server_ip FROM servers LIMIT 1")
    sip = cur.fetchone()["server_ip"]
    for i, ((cid, ig), start) in enumerate(zip(RAS, RA_STARTS)):
        cur.execute("SELECT extension_group FROM vicidial_remote_agents WHERE user_start=%s", (start,))
        r = cur.fetchone()
        if r and r["extension_group"] != MARK:
            sys.exit(f"Refusing: remote agent {start} exists and is not seed data.")
        if not r:
            cur.execute("INSERT INTO vicidial_remote_agents (user_start, number_of_lines, server_ip, conf_exten, status, campaign_id, "
                        "closer_campaigns, extension_group) VALUES (%s,%s,%s,'8600051',%s,%s,%s,%s)",
                        (start, 3 + (i * 2) % 5, sip, "INACTIVE" if i in (4, 9) else "ACTIVE", cid, f" {ig} -", MARK))

    # DIDs (inactive)
    for pat, ig in DIDS:
        cur.execute("SELECT did_description FROM vicidial_inbound_dids WHERE did_pattern=%s", (pat,))
        r = cur.fetchone()
        if r and r["did_description"] != MARK:
            sys.exit(f"Refusing: DID {pat} exists and is not seed data.")
        if not r:
            cur.execute("INSERT INTO vicidial_inbound_dids (did_pattern, did_description, did_active, did_route, group_id, user_group) "
                        "VALUES (%s,%s,'N','IN_GROUP',%s,%s)", (pat, MARK, ig, GROUP))


def save_login(user, pw):
    lines = []
    if os.path.exists(LOGINS):
        lines = [l for l in open(LOGINS).read().splitlines() if not l.startswith(user + "=")]
    lines.append(f"{user}={pw}")
    fd = os.open(LOGINS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")


def live_agents(cur):
    """The 'signed in' state of the users (VICIdial may clear stale rows; run --live to put them back)."""
    cur.execute(f"DELETE FROM vicidial_live_agents WHERE user IN ({ph(USERS)})", USERS)
    cur.execute("SELECT server_ip FROM servers LIMIT 1")
    sip = cur.fetchone()["server_ip"]
    now = datetime.now()
    rows = []
    for i, u in enumerate(USERS):
        k = LIVE[(i * 3) % len(LIVE)]
        if k == "off":
            continue
        st = {"call": "INCALL", "ready": "READY", "pause": "PAUSED"}[k]
        rows.append((u, sip, "8600051", f"SIP/{u}", st, USER_CAMPS[i % len(USER_CAMPS)], 900000 + i,
                     now, now - timedelta(seconds=40 + i * 23), 1, "LUNCH" if k == "pause" else ""))
    cur.executemany("INSERT INTO vicidial_live_agents (user, server_ip, conf_exten, extension, status, campaign_id, random_id, "
                    "last_update_time, last_state_change, user_level, pause_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    return len(rows)


def logs(cur, rnd):
    """4 days of calls (today up to now), written straight into the log tables."""
    for sql in ("DELETE FROM vicidial_log WHERE uniqueid LIKE 'SEED%%' AND user_group=%s",
                "DELETE FROM vicidial_closer_log WHERE uniqueid LIKE 'SEED%%' AND user_group=%s"):
        cur.execute(sql, (GROUP,))
    cur.execute("DELETE FROM vicidial_did_log WHERE uniqueid LIKE 'SEED%%'")
    cur.execute("DELETE FROM recording_log WHERE filename LIKE 'SEED_DEMO_%%'")
    cur.execute("DELETE FROM vicidial_callbacks WHERE comments=%s", (MARK,))
    cur.execute(f"DELETE FROM vicidial_agent_log WHERE user IN ({ph(USERS)}) AND user_group=%s", [*USERS, GROUP])
    cur.execute(f"DELETE FROM vicidial_user_log WHERE user IN ({ph(USERS)}) AND user_group=%s", [*USERS, GROUP])

    cur.execute(f"SELECT lead_id, list_id, phone_number FROM vicidial_list WHERE list_id IN ({ph(LIST_IDS)})", LIST_IDS)
    leads = {}
    for r in cur.fetchall():
        leads.setdefault(int(r["list_id"]), []).append(r)
    by_camp = {}
    for i, lid in enumerate(LIST_IDS):
        by_camp.setdefault(LIST_CAMPS[i % len(LIST_CAMPS)], []).extend(leads.get(lid, []))
    cur.execute("SELECT server_ip FROM servers LIMIT 1")
    sip = cur.fetchone()["server_ip"]
    camp_users = {c: [u for i, u in enumerate(USERS) if USER_CAMPS[i % len(USER_CAMPS)] == c] for c in CAMP_IDS}
    for k, c in enumerate(CAMP_IDS):
        if not camp_users[c]:
            camp_users[c] = [USERS[(k * 7 + j) % len(USERS)] for j in range(3)]
    ra_users = {}
    for (c, _), start in zip(RAS, RA_STARTS):
        ra_users.setdefault(c, []).append(start)
    cur.execute(f"SELECT did_id, did_pattern FROM vicidial_inbound_dids WHERE did_pattern IN ({ph([d for d, _ in DIDS])})",
                [d for d, _ in DIDS])
    did_ids = {r["did_pattern"]: r["did_id"] for r in cur.fetchall()}
    ig_of = {c: ig for c, ig in RAS}
    did_of_ig = {ig: d for d, ig in DIDS}

    now = datetime.now()
    today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    vlog, clog, dlog, alog, rlog, cbs, ulog = [], [], [], [], [], [], []
    sale_files = set()
    seq = 0
    statuses = [s for s, _ in OUTCOMES]
    weights = [w for _, w in OUTCOMES]
    for day in range(3, -1, -1):
        d0 = today0 - timedelta(days=day)
        start = d0 + timedelta(hours=8)
        end = now if day == 0 else d0 + timedelta(hours=20)
        if end <= start:
            start = d0
        span = max(60, int((end - start).total_seconds()))
        for i, (cid, name, state) in enumerate(CAMPS):
            pool = by_camp.get(cid)
            if state == "off" and day == 0:
                continue
            if not pool:
                continue
            n = (180 + (i * 137) % 640) if state in ("dialing", "noleads") else (40 + i * 3)
            n = int(n * (0.6 + 0.1 * (3 - day))) if day else n
            users = camp_users[cid]
            for _ in range(n):
                seq += 1
                ld = rnd.choice(pool)
                t = start + timedelta(seconds=rnd.randrange(span))
                st = rnd.choices(statuses, weights)[0]
                human = st in ("NI", "CALLBK", "XFER", "SALE", "DC")
                length = rnd.randint(30, 420) if human else (rnd.randint(0, 25) if st != "DROP" else rnd.randint(1, 4))
                user = rnd.choice(users) if human else "VDAD"
                by_ra = human and cid in ra_users and rnd.random() < 0.4
                if by_ra:
                    user = rnd.choice(ra_users[cid])     # a remote agent (AI bot) took the call
                uid = f"SEED{seq:08d}.{i:02d}"
                ep = int(t.timestamp())
                vlog.append((uid, ld["lead_id"], ld["list_id"], cid, t, ep, ep + length, length, st, "1", ld["phone_number"], user,
                             "AUTO", "Y", GROUP, "CALLER" if human else "ABANDON", "MAIN", 1))
                if human and not by_ra:
                    wait, dispo = rnd.randint(5, 90), rnd.randint(3, 20)
                    pause = rnd.randint(0, 60) if rnd.random() < 0.25 else 0
                    alog.append((user, sip, t - timedelta(seconds=wait + pause), ld["lead_id"], cid, ep - wait - pause, pause,
                                 ep - wait, wait, ep, length, ep + length, dispo, st, GROUP, "LUNCH" if pause > 40 else None, uid))
                    rlog.append((f"Local/8600051@default-{seq}", sip, "8309", t, ep, t + timedelta(seconds=length), ep + length,
                                 length, round(length / 60, 2), f"SEED_DEMO_{uid}", "", ld["lead_id"], user, uid))
                if st == "CALLBK":
                    when = t + timedelta(days=1, hours=rnd.randint(-30, 2))
                    cbs.append((ld["lead_id"], ld["list_id"], cid, "ACTIVE", t, when, t, user, "ANYONE", MARK, GROUP, "CALLBK"))
                if human and not by_ra and st == "SALE":
                    sale_files.add(f"SEED_DEMO_{uid}")
                if st == "XFER" and cid in ig_of:
                    ig = ig_of[cid]
                    q = rnd.randint(2, 40)
                    xst, closer = rnd.choice(["SALE", "NI", "CALLBK"]), rnd.choice(users)
                    clog.append((ld["lead_id"], ld["list_id"], ig, t + timedelta(seconds=length), ep + length, ep + length + 200, 200,
                                 xst, "1", ld["phone_number"], closer, q, GROUP, uid + "X", "CALLER"))
                    if xst == "SALE":     # the transfer / three-way leg with the closer (licensed agent) is recorded too
                        x0 = t + timedelta(seconds=length)
                        rlog.append((f"Local/8600052@default-{seq}", sip, "8309", x0, ep + length, x0 + timedelta(seconds=200), ep + length + 200,
                                     200, 3.33, f"SEED_DEMO_{uid}X", "", ld["lead_id"], closer, uid + "X"))
                        sale_files.add(f"SEED_DEMO_{uid}X")
                        if human and not by_ra:     # the first agent's leg of a sale, too
                            sale_files.add(f"SEED_DEMO_{uid}")
            # inbound calls for "inbound + outbound" campaigns
            if i % 5 == 3 and cid in ig_of:
                ig = ig_of[cid]
                for _ in range(max(10, n // 8)):
                    seq += 1
                    ld = rnd.choice(pool)
                    t = start + timedelta(seconds=rnd.randrange(span))
                    ep = int(t.timestamp())
                    q = rnd.randint(1, 120)
                    st = rnd.choices(["SALE", "NI", "CALLBK", "DROP"], [20, 50, 20, 10])[0]
                    length = rnd.randint(40, 500) if st != "DROP" else q
                    uid = f"SEED{seq:08d}.{i:02d}"
                    agent = "VDCL" if st == "DROP" else rnd.choice(users)
                    clog.append((ld["lead_id"], ld["list_id"], ig, t, ep, ep + length, length, st, "1", ld["phone_number"],
                                 agent, q, GROUP, uid, "CALLER" if st != "DROP" else "ABANDON"))
                    if st == "SALE":      # inbound sales are recorded
                        rlog.append((f"Local/8600053@default-{seq}", sip, "8309", t, ep, t + timedelta(seconds=length), ep + length,
                                     length, round(length / 60, 2), f"SEED_DEMO_{uid}", "", ld["lead_id"], agent, uid))
                        sale_files.add(f"SEED_DEMO_{uid}")
                    if ig in did_of_ig and did_of_ig[ig] in did_ids:
                        dlog.append((uid, f"SIP/carrier-{seq}", sip, ld["phone_number"], "Demo caller", did_of_ig[ig], t,
                                     did_ids[did_of_ig[ig]], "IN_GROUP"))
        # logins / logouts per user per day
        for i, u in enumerate(USERS):
            if (i + day) % 7 == 6:
                continue
            cid = USER_CAMPS[i % len(USER_CAMPS)]
            li = d0 + timedelta(hours=8, minutes=(i * 7) % 50)
            ulog.append((u, "LOGIN", cid, li, int(li.timestamp()), GROUP, "8600051", sip, f"SIP/{u}"))
            lo = min(now, d0 + timedelta(hours=17, minutes=(i * 11) % 50))
            if day and lo > li:
                ulog.append((u, "LOGOUT", cid, lo, int(lo.timestamp()), GROUP, "8600051", sip, f"SIP/{u}"))

    # the pass of each call (VICIdial writes the lead's called_count into vicidial_log): a lead's 1st call is pass 1, the next pass 2 ...
    passes = {}
    for k in sorted(range(len(vlog)), key=lambda k: (vlog[k][1], vlog[k][4])):
        passes[vlog[k][1]] = passes.get(vlog[k][1], 0) + 1
        vlog[k] = (*vlog[k][:17], passes[vlog[k][1]])
    cur.executemany("INSERT INTO vicidial_log (uniqueid, lead_id, list_id, campaign_id, call_date, start_epoch, end_epoch, length_in_sec, "
                    "status, phone_code, phone_number, user, comments, processed, user_group, term_reason, alt_dial, called_count) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", vlog)
    # where each seed lead came from (the Lead Source report)
    cur.execute(f"UPDATE vicidial_list SET source_id = ELT(1 + lead_id %% 4, 'WEB_FORM', 'FB_ADS', 'VENDOR_A', 'REFERRAL') "
                f"WHERE list_id IN ({ph(LIST_IDS)}) AND (source_id IS NULL OR source_id = '')", LIST_IDS)
    # each called lead's last call time, like VICIdial keeps it (older calls: the day after the lead came in)
    cur.execute(f"UPDATE vicidial_list SET last_local_call_time = IF(called_count > 0, entry_date + INTERVAL 1 DAY, NULL) "
                f"WHERE list_id IN ({ph(LIST_IDS)})", LIST_IDS)
    last = {}
    for r in vlog:
        last[r[1]] = max(last.get(r[1], r[4]), r[4])
    cur.executemany("UPDATE vicidial_list SET last_local_call_time=%s WHERE lead_id=%s AND called_count > 0",
                    [(t, lead) for lead, t in last.items()])
    cur.executemany("INSERT INTO vicidial_closer_log (lead_id, list_id, campaign_id, call_date, start_epoch, end_epoch, length_in_sec, "
                    "status, phone_code, phone_number, user, queue_seconds, user_group, uniqueid, term_reason) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", clog)
    cur.executemany("INSERT INTO vicidial_did_log (uniqueid, channel, server_ip, caller_id_number, caller_id_name, extension, call_date, "
                    "did_id, did_route) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", dlog)
    cur.executemany("INSERT INTO vicidial_agent_log (user, server_ip, event_time, lead_id, campaign_id, pause_epoch, pause_sec, "
                    "wait_epoch, wait_sec, talk_epoch, talk_sec, dispo_epoch, dispo_sec, status, user_group, sub_status, uniqueid) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", alog)
    cur.executemany("INSERT INTO recording_log (channel, server_ip, extension, start_time, start_epoch, end_time, end_epoch, "
                    "length_in_sec, length_in_min, filename, location, lead_id, user, vicidial_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", rlog)
    cur.executemany("INSERT INTO vicidial_callbacks (lead_id, list_id, campaign_id, status, entry_time, callback_time, modify_date, "
                    "user, recipient, comments, user_group, lead_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", cbs)
    cur.executemany("INSERT INTO vicidial_user_log (user, event, campaign_id, event_date, event_epoch, user_group, session_id, "
                    "server_ip, extension) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", ulog)
    return {"calls": len(vlog), "inbound/transfer": len(clog), "did": len(dlog), "agent log": len(alog),
            "recordings": len(rlog), "sale audio (demo)": demo_audio(sale_files), "callbacks": len(cbs), "logins": len(ulog)}


REC_MP3 = "/var/spool/asterisk/monitorDONE/MP3"
SAMPLE = "SEED_DEMO__sample.mp3"


def remove_demo_audio():
    n = 0
    for f in glob.glob(os.path.join(REC_MP3, "SEED_DEMO_*")):
        if os.path.basename(f).startswith("SEED_DEMO_") and (os.path.islink(f) or os.path.isfile(f)):
            os.remove(f); n += 1
    return n


def demo_audio(names):
    """Sale recordings get a short demo sound (one file, linked under each recording's name) so Play / Download work.
    Only SEED_DEMO_* files; --remove deletes them."""
    if not os.path.isdir(REC_MP3) or not shutil.which("sox") or not shutil.which("lame"):
        return 0
    remove_demo_audio()
    base = os.path.join(REC_MP3, SAMPLE)
    wav = base[:-4] + ".wav"
    subprocess.run(["sox", "-n", "-r", "8000", "-c", "1", wav, "synth", "6", "sine", "440", "vol", "0.2", "fade", "0.3", "6", "0.5"], check=True)
    subprocess.run(["lame", "--quiet", "-b", "16", wav, base], check=True)
    os.remove(wav)
    for nm in names:
        os.symlink(SAMPLE, os.path.join(REC_MP3, f"{nm}-all.mp3"))
    return len(names)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    if socket.gethostname() != "server1":
        sys.exit("Refusing: run this on the test server (server1) only.")
    c = conn()
    try:
        with c.cursor() as cur:
            guard(cur)
            if a.remove:
                out = remove(cur)
            elif a.live:
                out = {"signed in": live_agents(cur)}
            else:
                rnd = random.Random(datetime.now().strftime("%Y%m%d"))
                ensure_entities(cur, rnd)
                out = logs(cur, rnd)
                out["history"] = history(cur)
                out["signed in"] = live_agents(cur)
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
