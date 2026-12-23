"""Client Panel v1 reports: VICIdial's reports, scoped to the client's own campaigns.

Each report follows the SQL of VICIdial's own report (named in REPORTS) so the totals
match for the same campaign and dates. Dates are dialer days (server time), exactly like
VICIdial. Tables are paged on the server (25 rows); format=csv returns every row.
Reports whose VICIdial table the panel may not read say so instead of guessing.
"""
import csv
import io
import re
import sys
from datetime import datetime, date, timedelta

import pymysql
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

M = sys.modules.get("backend.main") or sys.modules["main"]
router = APIRouter()

DROP_IN = ("DROP", "XDROP")
NOT_ANSWERED_IN = ("DROP", "XDROP", "HXFER", "QVMAIL", "HOLDTO", "LIVE", "QUEUE")
SYSTEM_RELEASE = ("NA", "ADC", "AB", "CPDB", "CPDUK", "CPDATB", "CPDNA", "CPDREJ", "CPDINV", "CPDSUA", "CPDSI",
                  "CPDSNC", "CPDSR", "CPDSUK", "CPDSV", "CPDERR")

GROUPS = [
    ("Live now", [("rt", "Real-Time Main Report", "Who is on a call, waiting or on a break right now", "AST_timeonVDADall.php"),
                  ("rtc", "Real-Time Campaign Summary", "Each campaign right now: calls, dial speed, leads ready", "AST_timeonVDADallSUMMARY.php")]),
    ("Calls", [("out", "Outbound Calling Report", "Calls made, answered, dropped, and how they ended", "AST_VDADstats.php"),
               ("int", "Outbound Summary Interval", "The same, hour by hour", "AST_OUTBOUNDsummary_interval.php"),
               ("in", "Inbound Report", "Calls into your inbound groups: answered, dropped, wait", "AST_CLOSERstats.php"),
               ("did", "Inbound DID Report", "Calls on each phone number you own", "AST_DIDstats.php"),
               ("st", "Call Status Stats", "How many calls got each status", "AST_VDADstats.php (CALL STATUS STATS)")]),
    ("Users", [("perf", "Agent Performance Detail", "Each user: calls, talk time, sales", "AST_agent_performance_detail.php"),
               ("ast", "Agent Status Detail", "Each user: statuses they set", "AST_agent_status_detail.php"),
               ("time", "Agent Time Detail", "Talking, waiting, on a break, wrap-up", "AST_agent_time_detail.php"),
               ("ts", "Agent Timesheet", "When each user signed in and out", "AST_agent_time_sheet.php"),
               ("team", "Team Performance Detail", "The same, team by team", "AST_team_performance_detail.php")]),
    ("Leads and lists", [("lists", "Lists Campaign Statuses", "In each list: new, called, finished", "AST_LISTS_campaign_stats.php"),
                         ("cb", "Scheduled Callbacks", "Leads who asked to be called back", "callbacks_export.php"),
                         ("search", "Lead Search", "Find a lead by phone or name, with its calls", "admin_search_lead.php")]),
    ("Exports and recordings", [("xc", "Export Calls", "Download every call as a CSV file", "call_report_export.php"),
                                ("xl", "Export Leads", "Download leads with their status", "list_download.php"),
                                ("rec", "Recording Lookup", "Find and listen to a call recording", "recording_log")]),
]
REPORTS = {rid: {"name": n, "desc": d, "source": s, "group": g} for g, items in GROUPS for rid, n, d, s in items}
PAGE = 25
EXTRA_REPORT_IDS = set()   # the VICIdial-style reports (client_reports_vici) that may be emailed daily


def _ph(seq):
    return ",".join(["%s"] * len(seq))


def _dur(sec):
    sec = int(sec or 0)
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h}h {m:02d}m" if h else f"{m}m {sec % 60:02d}s"


def _pct(a, b):
    return f"{(a * 100.0 / b):.1f}%" if b else "0.0%"


def _day(v, default):
    v = (v or "").strip()
    if not v:
        return default
    try:
        return datetime.strptime(v, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates look like 2026-12-23.")


class Ctx:
    """Scope of one report run: the campaigns, in-groups, users and dates the client may see."""

    def __init__(self, ctx, campaign, date_from, date_to, q):
        self.ctx = ctx
        today = date.today()
        self.d_from = _day(date_from, today)
        self.d_to = _day(date_to, self.d_from)
        if self.d_to < self.d_from:
            self.d_from, self.d_to = self.d_to, self.d_from
        if (self.d_to - self.d_from).days > 31:
            raise HTTPException(status_code=400, detail="Pick at most 31 days.")
        self.begin = f"{self.d_from} 00:00:00"
        self.end = f"{self.d_to} 23:59:59"
        self.q = (q or "").strip()[:60]
        conn = M.get_conn()
        try:
            with conn.cursor() as cur:
                mine = [c["campaign_id"] for c in M._client_api.visible_campaigns(ctx, cur)]
        finally:
            conn.close()
        if campaign:
            if campaign not in mine:
                raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
            self.camps = [campaign]
        else:
            self.camps = mine
        self.campaign = campaign or None
        self.ingroups = sorted(self._ingroups())

    def _ingroups(self):
        conn = M.get_conn()
        try:
            with conn.cursor() as cur:
                if not self.camps:
                    return set()
                cur.execute(f"SELECT closer_campaigns FROM vicidial_campaigns WHERE campaign_id IN ({_ph(self.camps)})", self.camps)
                ids = set()
                for r in cur.fetchall():
                    ids |= {t for t in (r["closer_campaigns"] or "").split() if t and t != "-"}
                return {i for i in ids if i not in M.SYSTEM_INGROUPS and not i.startswith("AGENTDIRECT")}
        finally:
            conn.close()

    def camp_sql(self, col="campaign_id"):
        if not self.camps:
            return " AND 1=0", []
        return f" AND {col} IN ({_ph(self.camps)})", list(self.camps)


def _q(sql, args=()):
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


class NeedsGrant(Exception):
    pass


def _q_grant(sql, args, table):
    try:
        return _q(sql, args)
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] in (1142, 1143):
            raise NeedsGrant(table)
        raise


def _human_answered(camps):
    s = {r["status"] for r in _q("SELECT status FROM vicidial_statuses WHERE human_answered='Y'")}
    if camps:
        s |= {r["status"] for r in _q("SELECT status FROM vicidial_campaign_statuses WHERE human_answered='Y' "
                                      f"AND campaign_id IN ({_ph(camps)})", camps)}
    return sorted(s)


def _sale_statuses(camps):
    s = {r["status"] for r in _q("SELECT status FROM vicidial_statuses WHERE sale='Y'")}
    if camps:
        s |= {r["status"] for r in _q(f"SELECT status FROM vicidial_campaign_statuses WHERE sale='Y' AND campaign_id IN ({_ph(camps)})", camps)}
    return sorted(s) or ["SALE"]


def _status_names(camps):
    n = {r["status"]: r["status_name"] for r in _q("SELECT status, status_name FROM vicidial_statuses")}
    if camps:
        for r in _q(f"SELECT status, status_name FROM vicidial_campaign_statuses WHERE campaign_id IN ({_ph(camps)})", camps):
            n.setdefault(r["status"], r["status_name"])
    return n


def _user_names(users):
    if not users:
        return {}
    return {r["user"]: r["full_name"] for r in _q(f"SELECT user, full_name FROM vicidial_users WHERE user IN ({_ph(users)})", list(users))}


def _client_users(c):
    """Users whose rows a client may see: their own group (owner: everyone)."""
    if c.ctx["role"] == "owner":
        return None
    return {r["user"] for r in _q("SELECT user FROM vicidial_users WHERE user_group=%s", (c.ctx["user_group"],))}


# --------------------------------------------------------------------------- reports
def r_out(c):
    """AST_VDADstats.php: total calls, human answered, drops; status breakdown."""
    cs, cp = c.camp_sql()
    t = _q("SELECT COUNT(*) n, SUM(length_in_sec) s FROM vicidial_log WHERE call_date >= %s AND call_date <= %s" + cs,
           [c.begin, c.end, *cp])[0]
    ha = _human_answered(c.camps)
    ans = _q(f"SELECT COUNT(*) n FROM vicidial_log WHERE call_date >= %s AND call_date <= %s{cs} AND status IN ({_ph(ha)})",
             [c.begin, c.end, *cp, *ha])[0]["n"] if ha else 0
    drops = _q("SELECT COUNT(*) n FROM vicidial_log WHERE call_date >= %s AND call_date <= %s" + cs +
               " AND status='DROP' AND (length_in_sec <= 6000 OR length_in_sec IS NULL)", [c.begin, c.end, *cp])[0]["n"]
    total = int(t["n"] or 0)
    rows, names = _status_rows(c), _status_names(c.camps)
    return {"tiles": [("Calls", f"{total:,}"), ("Answered", f"{int(ans):,}"), ("Dropped", _pct(int(drops), int(ans)))],
            "totals": {"calls": total, "answered": int(ans), "drops": int(drops), "seconds": int(t["s"] or 0)},
            "columns": ["Status", "Meaning", "Calls", "%"],
            "rows": [[s, names.get(s, ""), f"{n:,}", _pct(n, total)] for s, n, _ in rows],
            "note": "Dropped = dropped calls out of answered calls (VICIdial's drop/answered)."}


def _status_rows(c):
    cs, cp = c.camp_sql()
    rows = _q("SELECT status, COUNT(*) n, SUM(length_in_sec) s FROM vicidial_log WHERE call_date >= %s AND call_date <= %s" + cs +
              " GROUP BY status ORDER BY n DESC", [c.begin, c.end, *cp])
    return [(r["status"], int(r["n"]), int(r["s"] or 0)) for r in rows]


def r_st(c):
    """CALL STATUS STATS section of AST_VDADstats.php (outbound) plus the inbound groups' statuses."""
    out = _status_rows(c)
    names = _status_names(c.camps)
    inb = []
    if c.ingroups:
        inb = _q("SELECT status, COUNT(*) n, SUM(length_in_sec) s FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s "
                 f"AND campaign_id IN ({_ph(c.ingroups)}) GROUP BY status ORDER BY n DESC", [c.begin, c.end, *c.ingroups])
    rows = [[s, names.get(s, ""), "Outbound", f"{n:,}", _dur(sec), _dur(sec / n if n else 0)] for s, n, sec in out]
    rows += [[r["status"], names.get(r["status"], ""), "Inbound", f"{int(r['n']):,}", _dur(r["s"]),
              _dur((r["s"] or 0) / r["n"] if r["n"] else 0)] for r in inb]
    total = sum(n for _, n, _ in out) + sum(int(r["n"]) for r in inb)
    return {"tiles": [("Calls", f"{total:,}"), ("Statuses", str(len(rows))), ("Outbound calls", f"{sum(n for _, n, _ in out):,}")],
            "totals": {"calls": total, "by_status": {s: n for s, n, _ in out}},
            "columns": ["Status", "Meaning", "Direction", "Calls", "Talk time", "Average"], "rows": rows}


def r_int(c):
    """AST_OUTBOUNDsummary_interval.php: per hour: calls, system release, answered, sales, drops."""
    cs, cp = c.camp_sql()
    ha, sales = _human_answered(c.camps), _sale_statuses(c.camps)
    rows = _q("SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H:00') h, COUNT(*) n, "
              f"SUM(status IN ({_ph(SYSTEM_RELEASE)})) sysrel, SUM(status IN ({_ph(ha)})) ans, SUM(status IN ({_ph(sales)})) sale, "
              "SUM(status='DROP') drop_ FROM vicidial_log WHERE call_date >= %s AND call_date <= %s" + cs + " GROUP BY h ORDER BY h",
              [*SYSTEM_RELEASE, *ha, *sales, c.begin, c.end, *cp])
    total = sum(int(r["n"]) for r in rows)
    return {"tiles": [("Calls", f"{total:,}"), ("Hours with calls", str(len(rows))),
                      ("Busiest hour", max(rows, key=lambda r: r["n"])["h"][11:] if rows else "—")],
            "totals": {"calls": total},
            "columns": ["Hour (dialer time)", "Calls", "No answer / busy", "Answered", "Sales", "Dropped"],
            "rows": [[r["h"], f"{int(r['n']):,}", int(r["sysrel"] or 0), int(r["ans"] or 0), int(r["sale"] or 0), int(r["drop_"] or 0)]
                     for r in rows]}


def r_in(c):
    """AST_CLOSERstats.php: calls into the client's inbound groups."""
    if not c.ingroups:
        return {"tiles": [("Calls", "0"), ("Answered", "0"), ("Dropped", "0")], "columns": ["Inbound group", "Calls"], "rows": [],
                "totals": {"calls": 0, "answered": 0, "drops": 0}, "note": "No inbound group is set up for these campaigns."}
    rows = _q("SELECT campaign_id ig, COUNT(*) n, SUM(length_in_sec) s, "
              f"SUM(status NOT IN ({_ph(NOT_ANSWERED_IN)})) ans, SUM(status IN ({_ph(DROP_IN)})) drops, "
              "AVG(queue_seconds) q FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s "
              f"AND campaign_id IN ({_ph(c.ingroups)}) GROUP BY campaign_id ORDER BY campaign_id",
              [*NOT_ANSWERED_IN, *DROP_IN, c.begin, c.end, *c.ingroups])
    tot = {k: sum(int(r[k] or 0) for r in rows) for k in ("n", "ans", "drops")}
    return {"tiles": [("Calls", f"{tot['n']:,}"), ("Answered", f"{tot['ans']:,}"), ("Dropped", f"{tot['drops']:,}")],
            "totals": {"calls": tot["n"], "answered": tot["ans"], "drops": tot["drops"]},
            "columns": ["Inbound group", "Calls", "Answered", "Dropped", "Average wait", "Talk time"],
            "rows": [[r["ig"], f"{int(r['n']):,}", int(r["ans"] or 0), int(r["drops"] or 0), f"{float(r['q'] or 0):.0f}s", _dur(r["s"])]
                     for r in rows]}


def r_did(c):
    """AST_DIDstats.php: calls per DID routed to the client's inbound groups."""
    if not c.ingroups:
        return {"tiles": [("Calls", "0"), ("Numbers", "0"), ("", "")], "columns": ["Number", "Calls"], "rows": [], "totals": {"calls": 0},
                "note": "No inbound group is set up for these campaigns."}
    dids = _q_grant(f"SELECT did_id, did_pattern, did_description FROM vicidial_inbound_dids WHERE did_route='IN_GROUP' "
                    f"AND group_id IN ({_ph(c.ingroups)})", c.ingroups, "vicidial_inbound_dids (did_id)")
    if not dids:
        return {"tiles": [("Calls", "0"), ("Numbers", "0"), ("", "")], "columns": ["Number", "Calls"], "rows": [], "totals": {"calls": 0},
                "note": "No phone number (DID) goes to your inbound groups."}
    ids = [d["did_id"] for d in dids]
    cnt = {r["did_id"]: int(r["n"]) for r in _q_grant(
        f"SELECT did_id, COUNT(*) n FROM vicidial_did_log WHERE call_date >= %s AND call_date <= %s AND did_id IN ({_ph(ids)}) GROUP BY did_id",
        [c.begin, c.end, *ids], "vicidial_did_log")}
    total = sum(cnt.values())
    return {"tiles": [("Calls", f"{total:,}"), ("Numbers", str(len(dids))), ("Busiest", max(dids, key=lambda d: cnt.get(d["did_id"], 0))["did_pattern"])],
            "totals": {"calls": total, "by_did": {d["did_pattern"]: cnt.get(d["did_id"], 0) for d in dids}},
            "columns": ["Number", "Description", "Calls", "%"],
            "rows": [[d["did_pattern"], d["did_description"] or "", f"{cnt.get(d['did_id'], 0):,}", _pct(cnt.get(d["did_id"], 0), total)]
                     for d in dids]}


def _agent_rows(c, extra_where="", extra_args=()):
    cs, cp = c.camp_sql()
    users = _client_users(c)
    us, up = ("", [])
    if users is not None:
        if not users:
            return []
        us, up = f" AND user IN ({_ph(users)})", sorted(users)
    return _q("SELECT user, status, sub_status, COUNT(*) n, SUM(talk_sec) talk, SUM(pause_sec) pause, SUM(wait_sec) wait, "
              "SUM(dispo_sec) dispo, SUM(dead_sec) dead, SUM(lead_id > 0) leads FROM vicidial_agent_log WHERE event_time >= %s "
              "AND event_time <= %s AND pause_sec < 65000 AND wait_sec < 65000 AND talk_sec < 65000 AND dispo_sec < 65000"
              + cs + us + extra_where + " GROUP BY user, status, sub_status", [c.begin, c.end, *cp, *up, *extra_args])


def r_perf(c):
    """AST_agent_performance_detail.php: per user, rows with a status are calls; sales by sale statuses."""
    rows = _agent_rows(c)
    sales = set(_sale_statuses(c.camps))
    per = {}
    for r in rows:
        p = per.setdefault(r["user"], {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "sales": 0})
        if r["status"]:
            p["calls"] += int(r["n"])
            p["sales"] += int(r["n"]) if r["status"] in sales else 0
        for k in ("talk", "pause", "wait", "dispo"):
            p[k] += int(r[k] or 0)
    names = _user_names(per.keys())
    tot = {k: sum(p[k] for p in per.values()) for k in ("calls", "talk", "sales")}
    return {"tiles": [("Users", str(len(per))), ("Talk time", _dur(tot["talk"])), ("Sales", f"{tot['sales']:,}")],
            "totals": {"users": len(per), "calls": tot["calls"], "talk_sec": tot["talk"], "sales": tot["sales"]},
            "columns": ["User", "Calls", "Talk time", "Sales", "Waiting", "On a break", "Wrap-up"],
            "rows": [[f"{names.get(u, u)} ({u})", p["calls"], _dur(p["talk"]), p["sales"], _dur(p["wait"]), _dur(p["pause"]), _dur(p["dispo"])]
                     for u, p in sorted(per.items(), key=lambda x: -x[1]["calls"])]}


def r_ast(c):
    """AST_agent_status_detail.php: count of each status per user."""
    rows = [r for r in _agent_rows(c) if r["status"]]
    per, statuses = {}, set()
    for r in rows:
        per.setdefault(r["user"], {})
        per[r["user"]][r["status"]] = per[r["user"]].get(r["status"], 0) + int(r["n"])
        statuses.add(r["status"])
    st = sorted(statuses, key=lambda s: -sum(p.get(s, 0) for p in per.values()))[:8]
    names = _user_names(per.keys())
    total = sum(sum(p.values()) for p in per.values())
    return {"tiles": [("Users", str(len(per))), ("Calls", f"{total:,}"), ("Statuses", str(len(statuses)))],
            "totals": {"calls": total, "users": len(per)},
            "columns": ["User", "Calls", *st],
            "rows": [[f"{names.get(u, u)} ({u})", sum(p.values()), *[p.get(s, 0) for s in st]]
                     for u, p in sorted(per.items(), key=lambda x: -sum(x[1].values()))]}


def r_time(c):
    """AST_agent_time_detail.php: talk, wait, pause, wrap-up, dead per user (login time needs the timeclock log)."""
    rows = _agent_rows(c)
    per = {}
    for r in rows:
        p = per.setdefault(r["user"], {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "dead": 0})
        p["calls"] += int(r["leads"] or 0)
        for k in ("talk", "pause", "wait", "dispo", "dead"):
            p[k] += int(r[k] or 0)
    names = _user_names(per.keys())
    tot = {k: sum(p[k] for p in per.values()) for k in ("talk", "pause", "wait", "dispo", "dead")}
    return {"tiles": [("Talking", _dur(tot["talk"])), ("Waiting", _dur(tot["wait"])), ("On a break", _dur(tot["pause"]))],
            "totals": {f"{k}_sec": v for k, v in tot.items()},
            "columns": ["User", "Calls", "Talking", "Waiting", "On a break", "Wrap-up", "Dead air", "Total"],
            "rows": [[f"{names.get(u, u)} ({u})", p["calls"], _dur(p["talk"]), _dur(p["wait"]), _dur(p["pause"]), _dur(p["dispo"]),
                      _dur(p["dead"]), _dur(p["talk"] + p["wait"] + p["pause"] + p["dispo"])] for u, p in sorted(per.items())]}


def r_ts(c):
    """AST_agent_time_sheet.php: first and last activity per user per day, from the agent log and logins."""
    cs, cp = c.camp_sql()
    users = _client_users(c)
    us, up = ("", [])
    if users is not None:
        if not users:
            return {"tiles": [("Users", "0"), ("", ""), ("", "")], "columns": [], "rows": [], "totals": {"users": 0}}
        us, up = f" AND user IN ({_ph(users)})", sorted(users)
    rows = _q("SELECT user, DATE(event_time) d, MIN(event_time) first, MAX(event_time) last, COUNT(*) n, "
              "SUM(talk_sec + pause_sec + wait_sec + dispo_sec) busy FROM vicidial_agent_log WHERE event_time >= %s AND event_time <= %s "
              "AND pause_sec < 65000 AND wait_sec < 65000 AND talk_sec < 65000 AND dispo_sec < 65000" + cs + us +
              " GROUP BY user, DATE(event_time) ORDER BY d, user", [c.begin, c.end, *cp, *up])
    logins = {}
    for r in _q("SELECT user, DATE(event_date) d, SUM(event='LOGIN') li, SUM(event='LOGOUT') lo FROM vicidial_user_log "
                "WHERE event_date >= %s AND event_date <= %s" + cs + us + " GROUP BY user, DATE(event_date)", [c.begin, c.end, *cp, *up]):
        logins[(r["user"], r["d"])] = (int(r["li"] or 0), int(r["lo"] or 0))
    names = _user_names({r["user"] for r in rows})
    return {"tiles": [("Users", str(len({r['user'] for r in rows}))), ("Days", str(len({r['d'] for r in rows}))),
                      ("Activity rows", f"{sum(int(r['n']) for r in rows):,}")],
            "totals": {"users": len({r['user'] for r in rows}), "rows": sum(int(r["n"]) for r in rows)},
            "columns": ["Day", "User", "First activity", "Last activity", "Time in calls and waiting", "Sign-ins"],
            "rows": [[str(r["d"]), f"{names.get(r['user'], r['user'])} ({r['user']})", r["first"].strftime("%H:%M"),
                      r["last"].strftime("%H:%M"), _dur(r["busy"]), logins.get((r["user"], r["d"]), (0, 0))[0]] for r in rows],
            "note": "VICIdial's timesheet also shows timeclock punches; the panel may not read the timeclock log."}


def r_team(c):
    """AST_team_performance_detail.php: the performance numbers summed per team (user group)."""
    rows = _agent_rows(c)
    sales = set(_sale_statuses(c.camps))
    users = {r["user"] for r in rows}
    grp = {r["user"]: r["user_group"] for r in _q(f"SELECT user, user_group FROM vicidial_users WHERE user IN ({_ph(users)})", sorted(users))} if users else {}
    per = {}
    for r in rows:
        g = grp.get(r["user"], "—")
        p = per.setdefault(g, {"users": set(), "calls": 0, "talk": 0, "sales": 0})
        p["users"].add(r["user"])
        if r["status"]:
            p["calls"] += int(r["n"])
            p["sales"] += int(r["n"]) if r["status"] in sales else 0
        p["talk"] += int(r["talk"] or 0)
    tot = sum(p["calls"] for p in per.values())
    return {"tiles": [("Teams", str(len(per))), ("Calls", f"{tot:,}"), ("Sales", str(sum(p['sales'] for p in per.values())))],
            "totals": {"calls": tot},
            "columns": ["Team", "Users", "Calls", "Talk time", "Sales", "Sales per hour"],
            "rows": [[g, len(p["users"]), p["calls"], _dur(p["talk"]), p["sales"], f"{(p['sales'] / (p['talk'] / 3600)):.2f}" if p["talk"] else "0"]
                     for g, p in sorted(per.items())]}


def r_lists(c):
    """AST_LISTS_campaign_stats.php: lead counts per list, by status."""
    if not c.camps:
        return {"tiles": [], "columns": [], "rows": [], "totals": {}}
    lists = [l for l in _q(f"SELECT list_id, list_name, campaign_id, active FROM vicidial_lists WHERE campaign_id IN ({_ph(c.camps)})", c.camps)
             if c.ctx["role"] == "owner" or str(l["list_id"]) not in M.archived_ids("list")]
    if not lists:
        return {"tiles": [("Lists", "0"), ("Leads", "0"), ("", "")], "columns": [], "rows": [], "totals": {"leads": 0}}
    ids = [l["list_id"] for l in lists]
    ha, sales = set(_human_answered(c.camps)), set(_sale_statuses(c.camps))
    per = {}
    for r in _q(f"SELECT list_id, status, COUNT(*) n FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, status", ids):
        p = per.setdefault(r["list_id"], {"total": 0, "new": 0, "answered": 0, "sales": 0})
        n = int(r["n"])
        p["total"] += n
        p["new"] += n if r["status"] == "NEW" else 0
        p["answered"] += n if r["status"] in ha else 0
        p["sales"] += n if r["status"] in sales else 0
    tot = sum(p["total"] for p in per.values())
    return {"tiles": [("Lists", str(len(lists))), ("Leads", f"{tot:,}"), ("Never called", f"{sum(p['new'] for p in per.values()):,}")],
            "totals": {"leads": tot, "by_list": {str(k): v["total"] for k, v in per.items()}},
            "columns": ["List", "Campaign", "On", "Leads", "New", "Answered", "Sales"],
            "rows": [[f"{l['list_name']} ({l['list_id']})", l["campaign_id"], "On" if l["active"] == "Y" else "Off",
                      f"{per.get(l['list_id'], {}).get('total', 0):,}", per.get(l["list_id"], {}).get("new", 0),
                      per.get(l["list_id"], {}).get("answered", 0), per.get(l["list_id"], {}).get("sales", 0)] for l in lists]}


def r_cb(c):
    """callbacks_export.php: active callbacks of the client's campaigns."""
    cs, cp = c.camp_sql()
    rows = _q_grant("SELECT cb.callback_time, cb.entry_time, cb.status, cb.campaign_id, cb.user, cb.recipient, l.phone_number, "
                    "l.first_name, l.last_name FROM vicidial_callbacks cb JOIN vicidial_list l ON l.lead_id=cb.lead_id "
                    "WHERE cb.status IN ('ACTIVE','LIVE')" + cs.replace("campaign_id", "cb.campaign_id"), cp, "vicidial_callbacks")
    now, today_end = datetime.now(), datetime.combine(date.today(), datetime.max.time())
    due = sum(1 for r in rows if r["callback_time"] and now <= r["callback_time"] <= today_end)
    over = sum(1 for r in rows if r["callback_time"] and r["callback_time"] < now)
    rows.sort(key=lambda r: r["callback_time"] or now)
    return {"tiles": [("Callbacks", f"{len(rows):,}"), ("Due today", f"{due:,}"), ("Overdue", f"{over:,}")],
            "totals": {"callbacks": len(rows), "due_today": due, "overdue": over},
            "columns": ["Phone", "Name", "Campaign", "Asked at", "Due", "For"],
            "rows": [[r["phone_number"], f"{r['first_name'] or ''} {r['last_name'] or ''}".strip(), r["campaign_id"],
                      r["entry_time"].strftime("%Y-%m-%d %H:%M") if r["entry_time"] else "",
                      "Overdue" if r["callback_time"] and r["callback_time"] < now else (r["callback_time"].strftime("%Y-%m-%d %H:%M") if r["callback_time"] else ""),
                      "Anyone" if r["recipient"] == "ANYONE" else r["user"]] for r in rows],
            "times": "server"}


def _client_list_ids(c):
    if not c.camps:
        return []
    arch = M.archived_ids("list") if c.ctx["role"] != "owner" else set()
    return [l["list_id"] for l in _q(f"SELECT list_id FROM vicidial_lists WHERE campaign_id IN ({_ph(c.camps)})", c.camps)
            if str(l["list_id"]) not in arch]


def r_search(c):
    """admin_search_lead.php: find leads by phone or name in the client's lists, with their last call."""
    if len(c.q) < 3:
        return {"tiles": [("Leads found", "0"), ("", ""), ("", "")], "columns": ["Phone", "Name", "List", "Status", "Last call"], "rows": [],
                "totals": {"leads": 0}, "note": "Type at least 3 digits or letters, then run the report."}
    ids = _client_list_ids(c)
    if not ids:
        return {"tiles": [], "columns": [], "rows": [], "totals": {"leads": 0}}
    digits = re.sub(r"\D", "", c.q)
    if len(digits) >= 3:
        where, args = "phone_number LIKE %s", [f"%{digits}%"]
    else:
        where, args = "(first_name LIKE %s OR last_name LIKE %s)", [f"{c.q}%", f"{c.q}%"]
    rows = _q(f"SELECT lead_id, phone_number, first_name, last_name, list_id, status, last_local_call_time, called_count FROM vicidial_list "
              f"WHERE list_id IN ({_ph(ids)}) AND {where} ORDER BY last_local_call_time DESC LIMIT 500", [*ids, *args])
    return {"tiles": [("Leads found", f"{len(rows):,}"), ("Called", str(sum(1 for r in rows if (r['called_count'] or 0) > 0))), ("", "")],
            "totals": {"leads": len(rows)},
            "columns": ["Phone", "Name", "List", "Status", "Times called", "Last call", "Lead ID"],
            "rows": [[r["phone_number"], f"{r['first_name'] or ''} {r['last_name'] or ''}".strip(), r["list_id"], r["status"], r["called_count"] or 0,
                      r["last_local_call_time"].strftime("%Y-%m-%d %H:%M") if r["last_local_call_time"] and r["last_local_call_time"].year > 2000 else "—",
                      r["lead_id"]] for r in rows]}


def r_xc(c):
    """call_report_export.php: every outbound and inbound call with its status."""
    cs, cp = c.camp_sql()
    rows = _q("SELECT call_date, 'Outbound' dir, campaign_id, phone_number, status, user, length_in_sec, list_id, lead_id FROM vicidial_log "
              "WHERE call_date >= %s AND call_date <= %s" + cs, [c.begin, c.end, *cp])
    if c.ingroups:
        rows += _q("SELECT call_date, 'Inbound' dir, campaign_id, phone_number, status, user, length_in_sec, list_id, lead_id FROM vicidial_closer_log "
                   f"WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(c.ingroups)})", [c.begin, c.end, *c.ingroups])
    rows.sort(key=lambda r: r["call_date"], reverse=True)
    return {"tiles": [("Calls", f"{len(rows):,}"), ("Outbound", f"{sum(1 for r in rows if r['dir'] == 'Outbound'):,}"),
                      ("Inbound", f"{sum(1 for r in rows if r['dir'] == 'Inbound'):,}")],
            "totals": {"calls": len(rows)},
            "columns": ["When", "Direction", "Campaign / group", "Phone", "Status", "User", "Seconds", "List", "Lead ID"],
            "rows": [[r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["dir"], r["campaign_id"], r["phone_number"], r["status"], r["user"],
                      r["length_in_sec"], r["list_id"], r["lead_id"]] for r in rows], "times": "server"}


def r_xl(c):
    """list_download.php: the leads of the client's lists with status (the date range does not apply)."""
    ids = _client_list_ids(c)
    if not ids:
        return {"tiles": [], "columns": [], "rows": [], "totals": {"leads": 0}}
    rows = _q(f"SELECT lead_id, list_id, phone_number, first_name, last_name, state, status, called_count, last_local_call_time "
              f"FROM vicidial_list WHERE list_id IN ({_ph(ids)}) ORDER BY list_id, lead_id LIMIT 200000", ids)
    return {"tiles": [("Leads", f"{len(rows):,}"), ("Lists", str(len(ids))), ("Never called", f"{sum(1 for r in rows if r['status'] == 'NEW'):,}")],
            "totals": {"leads": len(rows)},
            "columns": ["Lead ID", "List", "Phone", "First name", "Last name", "State", "Status", "Times called"],
            "rows": [[r["lead_id"], r["list_id"], r["phone_number"], r["first_name"], r["last_name"], r["state"], r["status"], r["called_count"]]
                     for r in rows], "note": "Leads are not filtered by date."}


def r_rec(c):
    """Recordings of the client's leads (recording_log), optional phone search."""
    ids = _client_list_ids(c)
    if not ids:
        return {"tiles": [], "columns": [], "rows": [], "totals": {"recordings": 0}}
    where, args = "", []
    digits = re.sub(r"\D", "", c.q)
    if digits:
        where, args = " AND l.phone_number LIKE %s", [f"%{digits}%"]
    rows = _q("SELECT r.recording_id, r.start_time, r.length_in_sec, r.user, l.phone_number, l.lead_id, l.list_id FROM recording_log r "
              "JOIN vicidial_list l ON l.lead_id=r.lead_id WHERE r.start_time >= %s AND r.start_time <= %s "
              f"AND l.list_id IN ({_ph(ids)}){where} ORDER BY r.start_time DESC LIMIT 5000", [c.begin, c.end, *ids, *args])
    return {"tiles": [("Recordings", f"{len(rows):,}"), ("Total length", _dur(sum(int(r['length_in_sec'] or 0) for r in rows))), ("", "")],
            "totals": {"recordings": len(rows)},
            "columns": ["When", "Phone", "User", "Length", "Lead ID", "Recording"],
            "rows": [[r["start_time"].strftime("%Y-%m-%d %H:%M"), r["phone_number"], r["user"], _dur(r["length_in_sec"]), r["lead_id"],
                      {"recording_id": r["recording_id"], "lead_id": r["lead_id"]}] for r in rows], "times": "server"}


def r_rt(c):
    """AST_timeonVDADall.php: users signed in to the client's campaigns right now."""
    cs, cp = c.camp_sql()
    rows = _q("SELECT user, status, campaign_id, last_state_change, pause_code, extension FROM vicidial_live_agents WHERE 1=1" + cs, cp)
    rows = [r for r in rows if not (r["extension"] or "").startswith("R/")]
    waiting = _q("SELECT COUNT(*) n FROM vicidial_auto_calls WHERE status='LIVE'" + cs, cp)[0]["n"]
    names = _user_names({r["user"] for r in rows})
    words = {"INCALL": "On a call", "QUEUE": "On a call", "CLOSER": "On a call", "DISPO": "Wrapping up", "READY": "Waiting", "PAUSED": "On a break"}
    now = datetime.now()
    oncall = sum(1 for r in rows if r["status"] in ("INCALL", "QUEUE", "CLOSER"))

    def mmss(t):
        s = int((now - t).total_seconds()) if t else 0
        return f"{s // 60}:{s % 60:02d}"
    return {"tiles": [("Signed in", str(len(rows))), ("On a call", str(oncall)), ("Calls waiting", str(int(waiting)))],
            "totals": {"signed_in": len(rows), "on_call": oncall, "waiting": int(waiting)},
            "columns": ["User", "Status", "For", "Campaign"],
            "rows": [[names.get(r["user"], r["user"]), words.get(r["status"], r["status"]) + (f" ({r['pause_code']})" if r["pause_code"] else ""),
                      mmss(r["last_state_change"]), r["campaign_id"]] for r in sorted(rows, key=lambda r: r["status"])]}


def r_rtc(c):
    """AST_timeonVDADallSUMMARY.php: each campaign right now."""
    rows, _ = M._client_api._campaign_bundle(c.ctx, c.campaign)
    return {"tiles": [("Campaigns", str(len(rows))), ("Dialing", str(sum(1 for r in rows if r["state"] in ("dialing", "noleads")))),
                      ("Users signed in", str(sum(r["users_signed_in"] for r in rows)))],
            "totals": {"campaigns": len(rows)},
            "columns": ["Campaign", "Status", "Dial speed", "Leads ready (hopper)", "Leads left", "Calls today", "Users", "Remote agent lines"],
            "rows": [[f"{r['campaign_name']} ({r['campaign_id']})", r["status"], f"{r['dial_level']:g}", r["hopper"], f"{r['leads_left']:,}",
                      f"{r['calls_today']:,}", r["users_signed_in"], r["remote_agent_lines"]] for r in rows],
            "note": "Calls today come from the call log (VICIdial's summary reads its campaign stats table)."}


RUN = {"rt": r_rt, "rtc": r_rtc, "out": r_out, "int": r_int, "in": r_in, "did": r_did, "st": r_st, "perf": r_perf, "ast": r_ast,
       "time": r_time, "ts": r_ts, "team": r_team, "lists": r_lists, "cb": r_cb, "search": r_search, "xc": r_xc, "xl": r_xl, "rec": r_rec}


MOST_USED = ["out", "perf", "cb", "rec"]
CHARTS = {"out": "Calls per hour", "int": "Calls per hour", "in": "Calls in per hour"}


def _chart(report_id, c, tz):
    """Calls per hour of the day in the client's time zone, summed over the chosen days."""
    if report_id == "in":
        if not c.ingroups:
            return []
        rows = _q("SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H') h, COUNT(*) n FROM vicidial_closer_log "
                  f"WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(c.ingroups)}) GROUP BY h",
                  [c.begin, c.end, *c.ingroups])
    else:
        cs, cp = c.camp_sql()
        rows = _q("SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H') h, COUNT(*) n FROM vicidial_log "
                  "WHERE call_date >= %s AND call_date <= %s" + cs + " GROUP BY h", [c.begin, c.end, *cp])
    srv, disp = ZoneInfo(M.SERVER_TZ), ZoneInfo(tz)
    by = {}
    for r in rows:
        h = datetime.strptime(r["h"], "%Y-%m-%d %H").replace(tzinfo=srv).astimezone(disp).hour
        by[h] = by.get(h, 0) + int(r["n"])
    if not by:
        return []
    lo, hi = min(by), max(by)
    return [{"hour": h, "label": f"{(h % 12) or 12}{'a' if h < 12 else 'p'}", "calls": by.get(h, 0)} for h in range(lo, hi + 1)]


@router.get("/api/client-reports")
def reports_index(ctx: dict = Depends(M.require_ctx)):
    return {"groups": [{"name": g, "reports": [{"id": rid, "name": n, "desc": d} for rid, n, d, _ in items]} for g, items in GROUPS],
            "most_used": MOST_USED, "today": date.today().isoformat(), "live": ["rt", "rtc"],
            "dates": "Days follow the dialer's clock (" + M.SERVER_TZ + "), like VICIdial's own reports."}


# ---- "Email me daily": saved per user and report in panel_settings (no new table or grant needed).
# Sending is a separate daily job that is NOT turned on yet (decision for the owner: mail server, sender).
def _sub_key(user, rid):
    return f"mail:{user}:{rid}"[:40]


class EmailDailyIn(BaseModel):
    on: bool = True
    email: str = ""
    campaign: str = ""


@router.get("/api/client-reports/email-daily")
def email_daily_list(ctx: dict = Depends(M.require_ctx)):
    conn = M.get_conn(database=M.PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT skey, svalue FROM panel_settings WHERE skey LIKE %s", (f"mail:{ctx['user']}:%",))
            rows = cur.fetchall()
    finally:
        conn.close()
    out = {}
    for r in rows:
        if r["svalue"]:
            camp, _, email = r["svalue"].partition("|")
            out[r["skey"].rsplit(":", 1)[1]] = {"campaign": camp or None, "email": email}
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT email FROM vicidial_users WHERE user=%s", (ctx["user"],))
            r = cur.fetchone()
    finally:
        conn.close()
    return {"subscriptions": out, "default_email": (r or {}).get("email") or "",
            "sending": False, "note": "Saved. Daily emails start once your account manager turns on email sending."}


@router.post("/api/client-reports/{report_id}/email-daily")
def email_daily_set(report_id: str, body: EmailDailyIn, request: Request, ctx: dict = Depends(M.require_ctx)):
    if (report_id not in REPORTS and report_id not in EXTRA_REPORT_IDS) or report_id in ("rt", "rtc", "wb", "search"):
        raise HTTPException(status_code=400, detail="This report cannot be emailed.")
    email = (body.email or "").strip()
    if body.on and not re.fullmatch(r"[^@\s|]{1,40}@[A-Za-z0-9.-]{1,40}\.[A-Za-z]{2,10}", email):
        raise HTTPException(status_code=400, detail="Type a valid email address.")
    if body.campaign:
        Ctx(ctx, body.campaign, "", "", "")          # 403 if the campaign is not the client's
    value = f"{body.campaign}|{email}" if body.on else ""
    if len(value) > 100:
        raise HTTPException(status_code=400, detail="That email address is too long.")
    conn = M.get_conn(database=M.PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO panel_settings (skey, svalue, updated_at, updated_by) VALUES (%s,%s,NOW(),%s) "
                        "ON DUPLICATE KEY UPDATE svalue=VALUES(svalue), updated_at=NOW(), updated_by=VALUES(updated_by)",
                        (_sub_key(ctx["user"], report_id), value, ctx["user"]))
    finally:
        conn.close()
    M.log_change(ctx["user"], "reports", "email_daily", report_id, new=(f"on: {body.campaign or 'all'} to {email}" if body.on else "off"),
                 request=request)
    return {"ok": True, "report": report_id, "on": body.on, "sending": False,
            "note": "Saved. Daily emails start once your account manager turns on email sending."}


@router.get("/api/client-reports/{report_id}")
def report_run(report_id: str, ctx: dict = Depends(M.require_ctx), campaign: str = "", date_from: str = "", date_to: str = "",
               q: str = "", page: int = 1, format: str = ""):
    if report_id not in RUN:
        raise HTTPException(status_code=404, detail="This report was not found.")
    c = Ctx(ctx, campaign, date_from, date_to, q)
    meta = REPORTS[report_id]
    try:
        res = RUN[report_id](c)
    except NeedsGrant as e:
        return {"id": report_id, "name": meta["name"], "group": meta["group"], "desc": meta["desc"], "unavailable": True,
                "note": ("This report isn't available on your account yet. Ask your account manager." if ctx["role"] != "owner"
                         else f"The panel cannot read {e.args[0]} yet (needs a read-only grant)."),
                "tiles": [], "columns": [], "rows": [], "total_rows": 0, "page": 1, "pages": 1}
    rows = res.get("rows", [])
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(res.get("columns", []))
        for r in rows:
            w.writerow([x.get("recording_id") if isinstance(x, dict) else x for x in r])
        fn = f"{report_id}-{c.d_from}-{c.d_to}.csv"
        M.log_change(ctx["user"], "reports", "download", report_id, new=f"{c.campaign or 'all'} {c.d_from}..{c.d_to} rows={len(rows)}")
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{fn}"'})
    pages = max(1, -(-len(rows) // PAGE))
    page = min(max(1, int(page)), pages)
    return {"id": report_id, "name": meta["name"], "group": meta["group"], "desc": meta["desc"], "source": meta["source"],
            "campaign": c.campaign, "date_from": str(c.d_from), "date_to": str(c.d_to),
            "tiles": [{"label": a, "value": b} for a, b in res.get("tiles", []) if a],
            "columns": res.get("columns", []), "rows": rows[(page - 1) * PAGE: page * PAGE], "total_rows": len(rows),
            "page": page, "pages": pages, "totals": res.get("totals", {}), "note": res.get("note"),
            "times": res.get("times"),
            "chart": ({"title": CHARTS[report_id], "hours": _chart(report_id, c, M.display_tz(ctx))} if report_id in CHARTS else None)}
