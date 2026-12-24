"""Client Panel reports, VICIdial style: the same report list, options and output sections as VICIdial's
own reports (AST_VDADstats.php, AST_CLOSERstats.php, ...), for the client's own campaigns, lists,
inbound groups and users only.

GET /api/client-reports/vici/options        menu + what the client may pick in the option boxes
GET /api/client-reports/vici/{report_id}    sections: [{title, kind: kv|table|note, ...}]  (format=csv: download)

Every filter value is checked against the client's own scope (403 otherwise); values only ever reach SQL
as bound parameters. Dates are dialer days (server time) and the AM/PM shifts use VICIdial's default
times, exactly like VICIdial. Reports that need a table the panel may not read say which one.
"""
import csv
import io
import re
import sys
from datetime import datetime, date

import pymysql
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

M = sys.modules.get("backend.main") or sys.modules["main"]
R = sys.modules.get("backend.client_reports") or sys.modules["client_reports"]
router = APIRouter()

ANSWERED_IN_NOT = ("DROP", "XDROP", "HXFER", "QVMAIL", "HOLDTO", "LIVE", "QUEUE", "TIMEOT", "AFTHRS", "NANQUE", "IQNANQ",
                   "INBND", "MAXCAL")
MANUAL_NA = ("B", "DC", "N")
SHIFTS = {"ALL": ("00:00:00", "23:59:59"), "AM": ("03:45:00", "15:14:59"), "PM": ("15:15:00", "23:15:00")}
VIEW_ROWS = 500          # rows per section shown on screen; DOWNLOAD has every row

# id, name, VICIdial file, description, variants, option fields, availability
#   availability: None = built; ("grant", table) = needs read access; ("todo", why) = not built yet
F_OUT = ["dates", "camp", "lists", "drop", "shift", "graph", "archived"]
MENU = [
    ("Real-Time Reports", [
        ("rt", "Real-Time Main Report", "realtime_report.php", "Live: every user and remote agent line, calls waiting", [], ["camp", "refresh"], None),
        ("rtc", "Real-Time Campaign Summary", "AST_timeonVDADallSUMMARY.php", "Live: one row per campaign: calls, dial level, hopper", [], ["camp", "refresh"], None),
        ("wb", "Real-Time Whiteboard Report", "AST_rt_whiteboard_rpt.php", "Today: calls, sales and talk time per user", [], ["camp", "ugroup", "refresh"], None)]),
    ("Inbound and Outbound Calling Reports", [
        ("in", "Inbound Report", "AST_CLOSERstats.php", "Calls into your inbound groups: answered, drops, queue, hangup reasons, statuses, agents",
         ["v2", "by DID"], ["dates", "ig", "did", "shift", "archived"], None),
        ("insl", "Inbound Service Level Report", "AST_CLOSER_service_level.php", "Answered within 20 / 30 / 60 seconds, by interval", [], ["dates", "ig", "interval", "shift"], None),
        ("inhr", "Inbound Summary Hourly Report", "AST_CLOSERsummary_hourly.php", "Inbound calls hour by hour per group", [], ["dates", "ig"], None),
        ("indaily", "Inbound Daily Report", "AST_inbound_daily_report.php", "Inbound calls day by day", [], ["dates", "ig", "shift"], None),
        ("did", "Inbound DID Report", "AST_DIDstats.php", "Calls per phone number", ["DID Summary", "Agent DID"], ["dates", "did", "shift"], None),
        ("ivr", "Inbound IVR Report", "AST_IVRstats.php", "Calls through your IVR menus", [], ["dates", "did"], None),
        ("fc", "Inbound Forecasting Report", "AST_inbound_forecasting.php", "Users needed per hour for the calls expected", ["Advanced"], ["dates", "ig"], None),
        ("out", "Outbound Calling Report", "AST_VDADstats.php", "Calls placed: totals, human answers, drops, no answers, hangup reasons, statuses, lists, agents", [], F_OUT, None),
        ("outint", "Outbound Summary Interval Report", "AST_OUTBOUNDsummary_interval.php", "Outbound calls per interval (15 / 30 / 60 min)", [], ["dates", "camp", "lists", "interval", "shift"], None),
        ("outivr", "Outbound IVR Report", "AST_IVRstats.php", "Outbound calls through IVR menus", ["Export", "Callmenu Agent"], ["dates", "camp"], ("grant", "vicidial_outbound_ivr_log")),
        ("src", "Outbound Lead Source Report", "AST_OUTBOUNDsource.php", "Results by lead source / vendor", [], ["dates", "camp"], None),
        ("fcl", "Fronter - Closer Report", "fcstats.php", "Calls passed from fronters to closers and how they ended", ["Detail"], ["dates", "ig"], None),
        ("pass", "Lists Pass Report", "AST_LISTS_pass_report.php", "How many passes each list has had and the result of each", [], ["camp", "lists"], None),
        ("lcs", "Lists Campaign Statuses Report", "AST_LISTS_campaign_stats.php", "Leads per status in each list of a campaign", [], ["camp", "lists"], None),
        ("cc", "Called Counts List IDs Report", "AST_called_count_list_ids.php", "How many times leads were called, per list", [], ["camp", "lists"], None),
        ("csl", "Campaign Status List Report", "AST_campaign_status_list_report.php", "Leads with chosen statuses, with their details", [], ["camp", "lists", "statuses"], None),
        ("xc", "Export Calls Report", "call_report_export.php", "Download calls with lead and call details", [], ["dates", "camp", "lists", "statuses"], None),
        ("xl", "Export Leads Report", "lead_report_export.php", "Download leads with their status", [], ["camp", "lists", "statuses"], None)]),
    ("Agent Reports", [
        ("atd", "Agent Time Detail", "AST_agent_time_detail.php", "Per user: wait, talk, dispo, pause and pause codes", [], ["dates", "camp", "ugroup", "shift"], None),
        ("asd", "Agent Status Detail", "AST_agent_status_detail.php", "Per user: number of calls with each status", ["Inbound Summary"], ["dates", "camp", "ugroup", "shift"], None),
        ("apd", "Agent Performance Detail", "AST_agent_performance_detail.php", "Per user: calls, time, pause, wait, talk, dispo, dead, customer, statuses", [],
         ["dates", "camp", "ugroup", "shift"], None),
        ("tpd", "Team Performance Detail", "AST_team_performance_detail.php", "The same, per team (user group)", [], ["dates", "camp", "ugroup"], None),
        ("pcr", "Performance Comparison Report", "AST_performance_comparison_report.php", "Users side by side over different date ranges", [], ["dates", "camp"], None),
        ("sad", "Single Agent Daily", "AST_agent_days_detail.php", "One user, day by day", ["Time"], ["dates", "user", "shift"], None),
        ("ugl", "User Group Login Report", "AST_usergroup_login_report.php", "Who in each group logged in, and when", [], ["dates", "ugroup"], None),
        ("ugh", "User Group Hourly Report", "AST_user_group_hourly_detail.php", "Group activity hour by hour", ["v2"], ["dates", "ugroup"], None),
        ("us", "User Stats", "user_stats.php", "Everything about one user: logins, calls, statuses, recordings", [], ["dates", "user"], None),
        ("uts", "User Time Sheet", "AST_agent_time_sheet.php", "One user's time sheet for a day", [], ["day", "user"], None)]),
    ("Time Clock Reports", [
        ("tc", "User Timeclock Report", "timeclock_report.php", "Clock-in / clock-out hours per user", [], ["dates", "ugroup"], None),
        ("tcs", "User Group Timeclock Status Report", "timeclock_status.php", "Who is clocked in right now, per group", [], ["ugroup"], None),
        ("tcd", "User Timeclock Detail Report", "AST_agent_timeclock_detail.php", "Every clock event in the dates you pick", [], ["dates", "ugroup"], None)]),
    ("Other Reports and Links", [
        ("acl", "Administration Change Log", "admin_change_log", "Every change made on your account: who, what, when", [], ["dates"], None),
        ("cb", "Callbacks Report", "callbacks", "Leads who asked to be called back", [], ["camp"], None),
        ("rec", "Recording Lookup", "recording_log", "Find and listen to a call recording", [], ["dates", "camp", "phone"], None)]),
]
REP = {r[0]: {"id": r[0], "name": r[1], "file": r[2], "desc": r[3], "subs": r[4], "fields": r[5], "avail": r[6], "group": g}
       for g, items in MENU for r in items}
LIVE = {"rt", "rtc", "wb"}
QUICK_MENU = []           # the Quick reports cards (client_reports_quick fills it)
EXTRA_OPTIONS = []        # functions(scope) -> extra keys for the options (the Quick reports' plain results)
PLAIN_CSV = set()         # reports whose DOWNLOAD is one plain table (no section lines)
R.EXTRA_REPORT_IDS = set(REP) - LIVE        # may be emailed daily


# --------------------------------------------------------------------------- helpers
def _ph(seq):
    return ",".join(["%s"] * len(seq))


def _q(sql, args=()):
    try:
        return R._q(sql, list(args))
    except pymysql.err.ProgrammingError as e:
        if e.args and e.args[0] == 1146:
            raise R.NeedsGrant("an archive table that does not exist on this dialer")
        raise
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] in (1142, 1143):
            m = re.search(r"table `?\w*`?\.?`?(\w+)`?", str(e.args[1]) if len(e.args) > 1 else "")
            raise R.NeedsGrant(m.group(1) if m else "a VICIdial table")
        raise


def _one(sql, args=()):
    r = _q(sql, args)
    return r[0] if r else {}


def hms(sec):
    sec = int(round(float(sec or 0)))
    return f"{sec // 3600}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def pct(a, b):
    return f"{(float(a) * 100.0 / float(b)):.2f}%" if b else "0.00%"


def avg(a, b, nd=2):
    return round(float(a or 0) / float(b), nd) if b else 0


def n(v):
    return f"{int(v or 0):,}"


def KV(title, pairs):
    return {"title": title, "kind": "kv", "kv": [[k, str(v)] for k, v in pairs]}


def TB(title, cols, rows, total_row=None):
    rows = [[("" if x is None else str(x)) for x in r] for r in rows]
    if total_row:
        rows.append([("" if x is None else str(x)) for x in total_row])
    return {"title": title, "kind": "table", "cols": cols, "rows": rows, "total": bool(total_row)}


def NOTE(title, text):
    return {"title": title, "kind": "note", "note": text}


def _split(v):
    return [x for x in (t.strip() for t in (v or "").split(",")) if x and not x.startswith("--")]


def _day(v, default):
    try:
        return datetime.strptime(v.strip(), "%Y-%m-%d").date() if (v or "").strip() else default
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates look like 2026-12-23.")


# --------------------------------------------------------------------------- scope
class Scope:
    """What the client may see, and what this run asked for (each value checked against the scope)."""

    def __init__(self, ctx, rid, a):
        self.ctx, self.rid, self.owner = ctx, rid, ctx["role"] == "owner"
        self.raw = a
        conn = M.get_conn()
        try:
            with conn.cursor() as cur:
                camps = M._client_api.visible_campaigns(ctx, cur)
        finally:
            conn.close()
        self.my_camps = {c["campaign_id"]: c.get("campaign_name") or c["campaign_id"] for c in camps}
        today = date.today()
        self.d_from = _day(a.get("date_from"), today)
        self.d_to = _day(a.get("date_to"), self.d_from)
        if self.d_to < self.d_from:
            self.d_from, self.d_to = self.d_to, self.d_from
        if (self.d_to - self.d_from).days > 31:
            raise HTTPException(status_code=400, detail="Pick at most 31 days.")
        self.shift = (a.get("shift") or "ALL").upper()
        if self.shift not in SHIFTS:
            raise HTTPException(status_code=400, detail="Shift is ALL, AM or PM.")
        t0, t1 = SHIFTS[self.shift]
        self.begin, self.end = f"{self.d_from} {t0}", f"{self.d_to} {t1}"
        want = _split(a.get("campaigns"))
        bad = [c for c in want if c not in self.my_camps]
        if bad:
            raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
        self.camps = want or sorted(self.my_camps)
        self.campaign = want[0] if len(want) == 1 else None
        self.my_lists = self._lists(sorted(self.my_camps))
        want = _split(a.get("lists"))
        if any(x not in self.my_lists for x in want):
            raise HTTPException(status_code=403, detail="This list is not part of your account.")
        self.lists = [int(x) for x in want]
        self.my_ingroups = sorted(self._ingroups(sorted(self.my_camps)))
        want = _split(a.get("ingroups"))
        if any(x not in self.my_ingroups for x in want):
            raise HTTPException(status_code=403, detail="This inbound group is not part of your account.")
        self.ingroups = want or (sorted(self._ingroups(self.camps)) if a.get("campaigns") else self.my_ingroups)
        self.my_dids = self._dids()
        want = _split(a.get("dids"))
        if any(x not in self.my_dids for x in want):
            raise HTTPException(status_code=403, detail="This phone number is not part of your account.")
        self.dids = want or sorted(self.my_dids)
        self.my_users = self._users()
        self.my_ugroups = sorted({u["user_group"] for u in self.my_users.values() if u["user_group"]}) if self.owner \
            else [ctx["user_group"]]
        want = _split(a.get("ugroups"))
        if any(x not in self.my_ugroups for x in want):
            raise HTTPException(status_code=403, detail="This user group is not part of your account.")
        self.ugroups = want
        user = (a.get("user") or "").strip()
        if user and user not in self.my_users:
            raise HTTPException(status_code=403, detail="This user is not part of your account.")
        self.user = user
        st = _split(a.get("statuses"))
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,20}", s) for s in st):
            raise HTTPException(status_code=400, detail="Unknown status.")
        self.statuses = st
        self.interval = int(a.get("interval") or 15)
        if self.interval not in (15, 30, 60):
            raise HTTPException(status_code=400, detail="Interval is 15, 30 or 60 minutes.")
        self.rollover = (a.get("rollover") or "").upper() in ("Y", "YES", "1")
        self.graph = (a.get("graph") or "").upper() in ("Y", "YES", "1")
        self.archived = (a.get("archived") or "").upper() in ("Y", "YES", "1")
        self.q = (a.get("phone") or a.get("q") or "").strip()[:30]
        self.sub = (a.get("sub") or "").strip()[:40]

    # the attributes the older report functions (client_reports.r_*) read
    def camp_sql(self, col="campaign_id"):
        if not self.camps:
            return " AND 1=0", []
        return f" AND {col} IN ({_ph(self.camps)})", list(self.camps)

    def list_sql(self, col="list_id"):
        return (f" AND {col} IN ({_ph(self.lists)})", list(self.lists)) if self.lists else ("", [])

    def T(self, table):
        return table + "_archive" if self.archived else table

    def _lists(self, camps):
        if not camps:
            return {}
        arch = set() if self.owner else M.archived_ids("list")
        return {str(r["list_id"]): r for r in _q(f"SELECT list_id, list_name, campaign_id, active FROM vicidial_lists "
                                                  f"WHERE campaign_id IN ({_ph(camps)}) ORDER BY list_id", camps)
                if str(r["list_id"]) not in arch}

    def _ingroups(self, camps):
        if not camps:
            return set()
        ids = set()
        for r in _q(f"SELECT closer_campaigns FROM vicidial_campaigns WHERE campaign_id IN ({_ph(camps)})", camps):
            ids |= {t for t in (r["closer_campaigns"] or "").split() if t and t != "-"}
        return {i for i in ids if i not in M.SYSTEM_INGROUPS and not i.startswith("AGENTDIRECT")}

    def _dids(self):
        """The client's phone numbers: DIDs routed to its inbound groups (by number; the panel does not read did_id)."""
        if not self.my_ingroups:
            return {}
        return {r["did_pattern"]: r for r in _q(f"SELECT did_pattern, did_description, group_id FROM vicidial_inbound_dids WHERE did_route='IN_GROUP' "
                                                f"AND group_id IN ({_ph(self.my_ingroups)})", self.my_ingroups)}

    def did_calls_sql(self, col="uniqueid"):
        """col IN (calls that came in on the chosen DIDs in the dates)."""
        if not self.dids:
            return " AND 1=0", []
        return (f" AND {col} IN (SELECT uniqueid FROM vicidial_did_log WHERE call_date >= %s AND call_date <= %s AND extension IN ({_ph(self.dids)}))",
                [self.begin, self.end, *self.dids])

    def _users(self):
        if self.owner:
            rows = _q("SELECT user, full_name, user_group FROM vicidial_users WHERE user_level < 9")
        else:
            rows = _q("SELECT user, full_name, user_group FROM vicidial_users WHERE user_group=%s", (self.ctx["user_group"],))
        return {r["user"]: r for r in rows}

    def user_sql(self, col="user"):
        """Users a client may see (its own group), narrowed by the chosen user groups / user."""
        us = set(self.my_users)
        if self.ugroups:
            us = {u for u in us if self.my_users[u]["user_group"] in self.ugroups}
        if self.user:
            us &= {self.user}
        if self.owner and not self.ugroups and not self.user:
            return "", []
        us = sorted(us)
        return (f" AND {col} IN ({_ph(us)})", us) if us else (" AND 1=0", [])

    def name(self, u):
        r = self.my_users.get(u)
        return (r["full_name"] or u) if r else u


# --------------------------------------------------------------------------- outbound (AST_VDADstats.php)
def rep_out(s):
    L = s.T("vicidial_log")
    cs, cp = s.camp_sql()
    ls, lp = s.list_sql()
    W, A = f"call_date >= %s AND call_date <= %s{cs}{ls}", [s.begin, s.end, *cp, *lp]
    t = _one(f"SELECT COUNT(*) n, SUM(length_in_sec) sec FROM {L} WHERE {W}", A)
    total, tsec = int(t.get("n") or 0), int(t.get("sec") or 0)
    ha = R._human_answered(s.camps)
    roll_n = roll_sec = roll_ci_n = roll_ci_sec = 0
    if s.rollover:
        drops_ig = sorted({r["drop_inbound_group"] for r in _q(f"SELECT drop_inbound_group FROM vicidial_campaigns WHERE campaign_id IN ({_ph(s.camps)})", s.camps)
                           if r["drop_inbound_group"] and r["drop_inbound_group"] not in ("---NONE---", "")}) if s.camps else []
        if drops_ig:
            CL = s.T("vicidial_closer_log")
            for r in _q(f"SELECT status, length_in_sec, queue_seconds, agent_alert_delay FROM {CL} WHERE call_date >= %s AND call_date <= %s "
                        f"AND campaign_id IN ({_ph(drops_ig)}){ls}", [s.begin, s.end, *drops_ig, *lp]):
                sec = max(0, int(r["length_in_sec"] or 0) - int(r["queue_seconds"] or 0) - round((r["agent_alert_delay"] or 0) / 1000))
                roll_n += 1
                roll_sec += sec
                if r["status"] in ha:
                    roll_ci_n += 1
                    roll_ci_sec += sec
    tsec += roll_sec
    ci = _one(f"SELECT COUNT(*) n, SUM(length_in_sec) sec FROM {L} WHERE {W} AND status IN ({_ph(ha)})", [*A, *ha]) if ha else {}
    ci_n, ci_sec = int(ci.get("n") or 0) + roll_ci_n, int(ci.get("sec") or 0) + roll_ci_sec
    d = _one(f"SELECT COUNT(*) n, SUM(length_in_sec) sec FROM {L} WHERE {W} AND status='DROP' AND (length_in_sec <= 6000 OR length_in_sec IS NULL)", A)
    drop_n, drop_sec = int(d.get("n") or 0), int(d.get("sec") or 0)
    ans = int((_one(f"SELECT COUNT(*) n FROM {L} WHERE {W} AND status IN ({_ph(ha)})", [*A, *ha]) if ha else {}).get("n") or 0)
    # productivity: answers (outbound + inbound answered in the campaigns' groups) per minute of agent time not paused
    in_ans = 0
    igs = sorted(s._ingroups(s.camps))
    if igs:
        in_ans = int(_one(f"SELECT COUNT(*) n FROM {s.T('vicidial_closer_log')} WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(igs)}){ls} "
                          f"AND status NOT IN ({_ph(ANSWERED_IN_NOT)})", [s.begin, s.end, *igs, *lp, *ANSWERED_IN_NOT]).get("n") or 0)
    AL = s.T("vicidial_agent_log")
    if s.lists:
        ag = _one(f"SELECT SUM(a.wait_sec + a.talk_sec + a.dispo_sec) np, SUM(a.pause_sec + a.wait_sec + a.talk_sec + a.dispo_sec) allsec "
                  f"FROM {AL} a JOIN vicidial_list l ON l.lead_id=a.lead_id WHERE a.event_time >= %s AND a.event_time <= %s "
                  f"AND a.campaign_id IN ({_ph(s.camps)}) AND l.list_id IN ({_ph(s.lists)}) AND a.pause_sec<65000 AND a.wait_sec<65000 "
                  "AND a.talk_sec<65000 AND a.dispo_sec<65000", [s.begin, s.end, *s.camps, *s.lists]) if s.camps else {}
    else:
        ag = _one(f"SELECT SUM(wait_sec + talk_sec + dispo_sec) np, SUM(pause_sec + wait_sec + talk_sec + dispo_sec) allsec FROM {AL} "
                  f"WHERE event_time >= %s AND event_time <= %s{cs} AND pause_sec<65000 AND wait_sec<65000 AND talk_sec<65000 AND dispo_sec<65000",
                  [s.begin, s.end, *cp])
    nonpause, agent_sec = int(ag.get("np") or 0), int(ag.get("allsec") or 0)
    sysna = R.SYSTEM_RELEASE
    a_na = int(_one(f"SELECT COUNT(*) n FROM {L} WHERE {W} AND status IN ({_ph(sysna)}) AND (length_in_sec <= 60 OR length_in_sec IS NULL)", [*A, *sysna]).get("n") or 0)
    m_na = int(_one(f"SELECT COUNT(*) n FROM {L} WHERE {W} AND status IN ({_ph(MANUAL_NA)}) AND (length_in_sec <= 60 OR length_in_sec IS NULL)", [*A, *MANUAL_NA]).get("n") or 0)
    na_sec = int(_one(f"SELECT SUM(length_in_sec) s FROM {L} WHERE {W} AND status IN ({_ph(sysna + MANUAL_NA)}) AND (length_in_sec <= 60 OR length_in_sec IS NULL)",
                      [*A, *sysna, *MANUAL_NA]).get("s") or 0)
    tot_pairs = [("Total Calls placed from this Campaign", n(total)), ("Average Call Length for all Calls in seconds", avg(tsec, total + roll_n))]
    if s.rollover:
        tot_pairs.append(("Calls that went to rollover In-Group", n(roll_n)))
    sec = [KV("TOTALS", tot_pairs),
           KV("HUMAN ANSWERS", [("Total Human Answered calls for this Campaign", n(ci_n)),
                                ("Average Call Length for all HA in seconds", avg(ci_sec, ci_n)), ("Total Time", hms(ci_sec))]),
           KV("DROPS", [("Total Outbound DROP Calls", f"{n(drop_n)}  {pct(drop_n, total)}"),
                        ("Percent of DROP Calls taken out of Answers", f"{n(drop_n)} / {n(ans)}  {pct(drop_n, ans)}"),
                        ("Average Length for DROP Calls in seconds", avg(drop_sec, drop_n)),
                        ("Productivity Rating", avg(in_ans + ans, nonpause / 60 if nonpause else 0))]),
           KV("NO ANSWERS", [("Total NA calls -Busy,Disconnect,RingNoAnswer", f"{n(a_na + m_na)}  {pct(a_na + m_na, total)}"),
                             ("Total auto NA calls -system-set", n(a_na)), ("Total manual NA calls -agent-set", n(m_na)),
                             ("Average Call Length for NA Calls in seconds", avg(na_sec, a_na + m_na))])]
    hr = _q(f"SELECT term_reason, COUNT(*) n FROM {L} WHERE {W} GROUP BY term_reason ORDER BY n DESC", A)
    sec.append(TB("CALL HANGUP REASON STATS", ["HANGUP REASON", "CALLS"], [[r["term_reason"] or "NONE", n(r["n"])] for r in hr],
                  ["TOTAL:", n(sum(int(r["n"]) for r in hr))]))
    names, cats = R._status_names(s.camps), _status_categories(s.camps)
    st = _q(f"SELECT status, COUNT(*) n, SUM(length_in_sec) sec FROM {L} WHERE {W} GROUP BY status ORDER BY n DESC", A)
    hours = agent_sec / 3600.0
    sec.append(TB("CALL STATUS STATS", ["STATUS", "DESCRIPTION", "CATEGORY", "CALLS", "TOTAL TIME", "AVG TIME", "CALLS/HOUR"],
                  [[r["status"], names.get(r["status"], ""), cats.get(r["status"], "UNDEFINED"), n(r["n"]), hms(r["sec"]),
                    hms(avg(r["sec"], r["n"], 0)), f"{(int(r['n']) / hours):.2f}" if hours else "0.00"] for r in st],
                  ["TOTAL:", "", "", n(total), hms(sum(int(r["sec"] or 0) for r in st)), "", f"{(total / hours):.2f}" if hours else "0.00"]))
    li = _q(f"SELECT list_id, COUNT(*) n FROM {L} WHERE {W} GROUP BY list_id ORDER BY list_id", A)
    sec.append(TB("LIST ID STATS", ["LIST", "CALLS", "%"],
                  [[f"{r['list_id']} - {(s.my_lists.get(str(r['list_id'])) or {}).get('list_name', '')}", n(r["n"]), pct(r["n"], total)] for r in li],
                  ["TOTAL:", n(total), ""]))
    bycat = {}
    for r in st:
        k = cats.get(r["status"], "UNDEFINED")
        bycat[k] = bycat.get(k, 0) + int(r["n"])
    sec.append(TB("CUSTOM STATUS CATEGORY STATS", ["CATEGORY", "CALLS", "%"],
                  [[k, n(v), pct(v, total)] for k, v in sorted(bycat.items(), key=lambda x: -x[1])]))
    ag = _q(f"SELECT v.user, COUNT(*) n, SUM(v.length_in_sec) sec FROM {L} v JOIN vicidial_users u ON u.user=v.user WHERE v.call_date >= %s AND v.call_date <= %s"
            f"{cs.replace('campaign_id', 'v.campaign_id')}{ls.replace('list_id', 'v.list_id')} AND v.user IS NOT NULL AND v.length_in_sec IS NOT NULL "
            f"AND v.length_in_sec >= 0 GROUP BY v.user ORDER BY v.user", [s.begin, s.end, *cp, *lp])
    names_u = R._user_names({r["user"] for r in ag})
    sec.append(TB("AGENT STATS", ["AGENT", "CALLS", "TIME H:M:S", "AVERAGE"],
                  [[f"{names_u.get(r['user'], r['user'])} - {r['user']}", n(r["n"]), hms(r["sec"]), hms(avg(r["sec"], r["n"], 0))] for r in ag],
                  ["TOTAL:", n(sum(int(r["n"]) for r in ag)), hms(sum(int(r["sec"] or 0) for r in ag)), ""]))
    if s.graph:
        sec.append(_time_stats(L, W, A, "call_date"))
    return sec, {"calls": total, "human_answered": ci_n, "drops": drop_n, "answers": ans, "na_auto": a_na, "na_manual": m_na,
                 "by_status": {r["status"]: int(r["n"]) for r in st}}


def _status_categories(camps):
    c = {r["status"]: r["category"] for r in _q("SELECT status, category FROM vicidial_statuses")}
    if camps:
        for r in _q(f"SELECT status, category FROM vicidial_campaign_statuses WHERE campaign_id IN ({_ph(camps)})", camps):
            c.setdefault(r["status"], r["category"])
    return {k: (v or "UNDEFINED") for k, v in c.items()}


def _time_stats(table, W, A, col, minutes=15):
    rows = _q(f"SELECT DATE_FORMAT({col}, '%%Y-%%m-%%d %%H') h, FLOOR(MINUTE({col}) / {int(minutes)}) q, COUNT(*) n FROM {table} "
              f"WHERE {W} GROUP BY h, q ORDER BY h, q", A)
    return TB(f"TIME STATS (calls per {minutes} minutes)", ["INTERVAL", "CALLS"],
              [[f"{r['h']}:{int(r['q']) * minutes:02d}", n(r["n"])] for r in rows])


# --------------------------------------------------------------------------- inbound (AST_CLOSERstats.php)
def _ig_where(s):
    if not s.ingroups:
        return None, None
    ls, lp = s.list_sql()
    return f"call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(s.ingroups)}){ls}", [s.begin, s.end, *s.ingroups, *lp]


def rep_in(s):
    W, A = _ig_where(s)
    if W and s.sub == "by DID":
        ds, dp = s.did_calls_sql()
        W, A = W + ds, A + dp
    if not W:
        return [NOTE("TOTALS", "No inbound group is set up for your campaigns.")], {"calls": 0}
    CL = s.T("vicidial_closer_log")
    sec = []
    per = _q(f"SELECT campaign_id ig, COUNT(*) n, SUM(length_in_sec) sec, SUM(status IN ('DROP','XDROP') AND (length_in_sec <= 49999 OR length_in_sec IS NULL)) drops "
             f"FROM {CL} WHERE {W} GROUP BY campaign_id ORDER BY campaign_id", A)
    if len(s.ingroups) > 1:
        sec.append(TB("MULTI-GROUP BREAKDOWN", ["IN-GROUP", "CALLS", "DROPS", "DROP %"],
                      [[r["ig"], n(r["n"]), n(r["drops"]), pct(r["drops"], r["n"])] for r in per]))
    t = _one(f"SELECT COUNT(*) n, SUM(length_in_sec) sec FROM {CL} WHERE {W}", A)
    total, tsec = int(t.get("n") or 0), int(t.get("sec") or 0)
    a = _one(f"SELECT COUNT(*) n, SUM(queue_seconds) q FROM {CL} WHERE {W} AND status NOT IN ({_ph(ANSWERED_IN_NOT)})", [*A, *ANSWERED_IN_NOT])
    ans, ans_q = int(a.get("n") or 0), float(a.get("q") or 0)
    sec.append(KV("TOTALS", [("Total calls taken in to this In-Group", n(total)), ("Average Call Length for all Calls", f"{avg(tsec, total)} seconds"),
                             ("Answered Calls", f"{n(ans)}  {pct(ans, total)}"), ("Average queue time for Answered Calls", f"{avg(ans_q, ans)} seconds")]))
    d = _one(f"SELECT COUNT(*) n, SUM(length_in_sec) sec FROM {CL} WHERE {W} AND status IN ('DROP','XDROP') AND (length_in_sec <= 49999 OR length_in_sec IS NULL)", A)
    drop_n, drop_sec = int(d.get("n") or 0), int(d.get("sec") or 0)
    d5 = int(_one(f"SELECT COUNT(*) n FROM {CL} WHERE {W} AND status IN ('DROP','XDROP') AND ((length_in_sec <= 49999 AND length_in_sec >= 5) OR length_in_sec IS NULL)", A).get("n") or 0)
    d10 = int(_one(f"SELECT COUNT(*) n FROM {CL} WHERE {W} AND status IN ('DROP','XDROP') AND ((length_in_sec <= 49999 AND length_in_sec >= 10) OR length_in_sec IS NULL)", A).get("n") or 0)
    sec.append(KV("DROPS", [("Total DROP Calls", f"{n(drop_n)}  {pct(drop_n, total)}    drop/answered: {pct(drop_n, ans)}"),
                            ("Average hold time for DROP Calls", f"{avg(drop_sec, drop_n)} seconds"),
                            ("Drop rate for calls >= 5 seconds", f"{n(d5)}  {pct(d5, total)}"),
                            ("Drop rate for calls >= 10 seconds", f"{n(d10)}  {pct(d10, total)}")]))
    qq = _one(f"SELECT COUNT(*) n, SUM(queue_seconds) q FROM {CL} WHERE {W} AND queue_seconds > 0", A)
    q_n, q_sec = int(qq.get("n") or 0), float(qq.get("q") or 0)
    allq = float(_one(f"SELECT SUM(queue_seconds) q FROM {CL} WHERE {W}", A).get("q") or 0)
    sec.append(KV("QUEUE STATS", [("Total Calls That entered Queue", f"{n(q_n)}  {pct(q_n, total)}"),
                                  ("Average QUEUE Length for queue calls", f"{avg(q_sec, q_n)} seconds"),
                                  ("Average QUEUE Length across all calls", f"{avg(allq, total)} seconds")]))
    marks = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 90]
    buckets = [0] * (len(marks) + 1)
    for r in _q(f"SELECT queue_seconds q, COUNT(*) n FROM {CL} WHERE {W} GROUP BY queue_seconds", A):
        qs = float(r["q"] or 0)
        i = next((k for k, m in enumerate(marks) if qs <= m), len(marks))
        buckets[i] += int(r["n"])
    sec.append(TB("CALL HOLD TIME BREAKDOWN IN SECONDS", [*[str(m) for m in marks], "90+", "TOTAL"], [[*[n(b) for b in buckets], n(sum(buckets))]]))
    hr = _q(f"SELECT term_reason, COUNT(*) n FROM {CL} WHERE {W} GROUP BY term_reason ORDER BY n DESC", A)
    sec.append(TB("CALL HANGUP REASON STATS", ["HANGUP REASON", "CALLS"], [[r["term_reason"] or "NONE", n(r["n"])] for r in hr], ["TOTAL:", n(total)]))
    names, cats = R._status_names(s.camps), _status_categories(s.camps)
    st = _q(f"SELECT status, COUNT(*) n, SUM(length_in_sec) sec FROM {CL} WHERE {W} GROUP BY status ORDER BY n DESC", A)
    sec.append(TB("CALL STATUS STATS", ["STATUS", "DESCRIPTION", "CATEGORY", "CALLS", "TOTAL TIME", "AVG TIME"],
                  [[r["status"], names.get(r["status"], ""), cats.get(r["status"], "UNDEFINED"), n(r["n"]), hms(r["sec"]), hms(avg(r["sec"], r["n"], 0))] for r in st],
                  ["TOTAL:", "", "", n(total), hms(sum(int(r["sec"] or 0) for r in st)), ""]))
    ag = _q(f"SELECT user, COUNT(*) n, SUM(length_in_sec) sec FROM {CL} WHERE {W} AND user IS NOT NULL AND user <> '' GROUP BY user ORDER BY user", A)
    nm = R._user_names({r["user"] for r in ag})
    sec.append(TB("AGENT STATS", ["AGENT", "CALLS", "TIME H:M:S", "AVERAGE"],
                  [[f"{nm.get(r['user'], r['user'])} - {r['user']}", n(r["n"]), hms(r["sec"]), hms(avg(r["sec"], r["n"], 0))] for r in ag]))
    return sec, {"calls": total, "answered": ans, "drops": drop_n, "queued": q_n}


def rep_insl(s):
    W, A = _ig_where(s)
    if not W:
        return [NOTE("SERVICE LEVEL", "No inbound group is set up for your campaigns.")], {"calls": 0}
    m = s.interval
    rows = _q(f"SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H') h, FLOOR(MINUTE(call_date) / {m}) q, COUNT(*) n, "
              f"SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)})) ans, "
              f"SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)}) AND queue_seconds <= 20) a20, SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)}) AND queue_seconds <= 30) a30, "
              f"SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)}) AND queue_seconds <= 60) a60, SUM(status IN ('DROP','XDROP')) drops "
              f"FROM {s.T('vicidial_closer_log')} WHERE {W} GROUP BY h, q ORDER BY h, q", [*ANSWERED_IN_NOT * 4, *A])
    tot = {k: sum(int(r[k] or 0) for r in rows) for k in ("n", "ans", "a20", "a30", "a60", "drops")}
    line = lambda r: [n(r["n"]), n(r["ans"]), n(r["drops"]), pct(r["a20"], r["n"]), pct(r["a30"], r["n"]), pct(r["a60"], r["n"])]
    return [TB(f"SERVICE LEVEL ({m} MINUTE INTERVALS)", ["INTERVAL", "CALLS", "ANSWERED", "DROPS", "SL 20s", "SL 30s", "SL 60s"],
               [[f"{r['h']}:{int(r['q']) * m:02d}", *line(r)] for r in rows], ["TOTAL:", *line(tot)])], {"calls": tot["n"], "answered": tot["ans"]}


def rep_inhr(s):
    W, A = _ig_where(s)
    if not W:
        return [NOTE("HOURLY", "No inbound group is set up for your campaigns.")], {"calls": 0}
    rows = _q(f"SELECT campaign_id ig, DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H:00') h, COUNT(*) n, SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)})) ans, "
              f"SUM(status IN ('DROP','XDROP')) drops, AVG(queue_seconds) q FROM {s.T('vicidial_closer_log')} WHERE {W} GROUP BY ig, h ORDER BY ig, h",
              [*ANSWERED_IN_NOT, *A])
    out = []
    for ig in sorted({r["ig"] for r in rows}):
        rr = [r for r in rows if r["ig"] == ig]
        out.append(TB(f"{ig} - HOURLY SUMMARY", ["HOUR", "CALLS", "ANSWERED", "DROPS", "AVG QUEUE"],
                      [[r["h"], n(r["n"]), n(r["ans"]), n(r["drops"]), f"{float(r['q'] or 0):.1f}"] for r in rr],
                      ["TOTAL:", n(sum(int(r["n"]) for r in rr)), n(sum(int(r["ans"] or 0) for r in rr)), n(sum(int(r["drops"] or 0) for r in rr)), ""]))
    return out or [NOTE("HOURLY SUMMARY", "No inbound calls in these dates.")], {"calls": sum(int(r["n"]) for r in rows)}


def rep_indaily(s):
    W, A = _ig_where(s)
    if not W:
        return [NOTE("DAILY", "No inbound group is set up for your campaigns.")], {"calls": 0}
    rows = _q(f"SELECT DATE(call_date) d, COUNT(*) n, SUM(status NOT IN ({_ph(ANSWERED_IN_NOT)})) ans, SUM(status IN ('DROP','XDROP')) drops, "
              f"SUM(length_in_sec) sec, AVG(queue_seconds) q FROM {s.T('vicidial_closer_log')} WHERE {W} GROUP BY d ORDER BY d", [*ANSWERED_IN_NOT, *A])
    tot = sum(int(r["n"]) for r in rows)
    return [TB("INBOUND DAILY REPORT", ["DATE", "CALLS", "ANSWERED", "DROPS", "DROP %", "TALK TIME", "AVG QUEUE"],
               [[str(r["d"]), n(r["n"]), n(r["ans"]), n(r["drops"]), pct(r["drops"], r["n"]), hms(r["sec"]), f"{float(r['q'] or 0):.1f}"] for r in rows],
               ["TOTAL:", n(tot), n(sum(int(r["ans"] or 0) for r in rows)), n(sum(int(r["drops"] or 0) for r in rows)),
                pct(sum(int(r["drops"] or 0) for r in rows), tot), hms(sum(int(r["sec"] or 0) for r in rows)), ""])], {"calls": tot}


def rep_outint(s):
    L = s.T("vicidial_log")
    cs, cp = s.camp_sql()
    ls, lp = s.list_sql()
    ha, sales = R._human_answered(s.camps), R._sale_statuses(s.camps)
    m = s.interval
    rows = _q(f"SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H') h, FLOOR(MINUTE(call_date) / {m}) q, COUNT(*) n, "
              f"SUM(status IN ({_ph(R.SYSTEM_RELEASE)})) sysrel, SUM(status IN ({_ph(ha or ['-'])})) ans, SUM(status IN ({_ph(sales)})) sale, "
              f"SUM(status='DROP') drops, SUM(length_in_sec) sec FROM {L} WHERE call_date >= %s AND call_date <= %s{cs}{ls} GROUP BY h, q ORDER BY h, q",
              [*R.SYSTEM_RELEASE, *(ha or ["-"]), *sales, s.begin, s.end, *cp, *lp])
    k = ("n", "sysrel", "ans", "sale", "drops", "sec")
    tot = {x: sum(int(r[x] or 0) for r in rows) for x in k}
    line = lambda r: [n(r["n"]), n(r["sysrel"]), n(r["ans"]), n(r["sale"]), n(r["drops"]), pct(r["drops"], r["ans"]), hms(r["sec"])]
    return [TB(f"OUTBOUND SUMMARY ({m} MINUTE INTERVALS)", ["INTERVAL", "CALLS", "SYSTEM RELEASE", "HUMAN ANSWERED", "SALES", "DROPS", "DROP/ANSWER", "TALK TIME"],
               [[f"{r['h']}:{int(r['q']) * m:02d}", *line(r)] for r in rows], ["TOTAL:", *line(tot)])], {"calls": tot["n"]}


# --------------------------------------------------------------------------- lists
def _scope_lists(s):
    if s.lists:
        return [str(x) for x in s.lists]
    return [k for k, v in s.my_lists.items() if v["campaign_id"] in s.camps]


def rep_lcs(s):
    ids = _scope_lists(s)
    if not ids:
        return [NOTE("LISTS", "No list in these campaigns.")], {"leads": 0}
    rows = _q(f"SELECT list_id, status, COUNT(*) n FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, status", ids)
    names = R._status_names(s.camps)
    per, by = {}, {}
    for r in rows:
        per[str(r["list_id"])] = per.get(str(r["list_id"]), 0) + int(r["n"])
        by[r["status"]] = by.get(r["status"], 0) + int(r["n"])
    tot = sum(per.values())
    out = [TB("LIST ID SUMMARY", ["LIST ID", "LIST NAME", "CAMPAIGN", "ACTIVE", "LEADS"],
              [[i, s.my_lists[i]["list_name"], s.my_lists[i]["campaign_id"], s.my_lists[i]["active"], n(per.get(i, 0))] for i in ids],
              ["TOTAL:", "", "", "", n(tot)]),
           TB("STATUS FLAGS BREAKDOWN", ["STATUS", "DESCRIPTION", "LEADS", "%"],
              [[k, names.get(k, ""), n(v), pct(v, tot)] for k, v in sorted(by.items(), key=lambda x: -x[1])], ["TOTAL:", "", n(tot), ""])]
    for i in ids:
        rr = sorted([r for r in rows if str(r["list_id"]) == i], key=lambda r: -int(r["n"]))
        if rr:
            out.append(TB(f"LIST {i} - {s.my_lists[i]['list_name']}", ["STATUS", "DESCRIPTION", "LEADS", "%"],
                          [[r["status"], names.get(r["status"], ""), n(r["n"]), pct(r["n"], per[i])] for r in rr]))
    return out, {"leads": tot, "by_list": per}


def rep_cc(s):
    ids = _scope_lists(s)
    if not ids:
        return [NOTE("CALLED COUNTS", "No list in these campaigns.")], {"leads": 0}
    rows = _q(f"SELECT list_id, LEAST(called_count, 10) c, COUNT(*) n FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, c", ids)
    cnt = {(str(r["list_id"]), int(r["c"])): int(r["n"]) for r in rows}
    cols = [str(i) for i in range(10)] + ["10+"]
    body = [[f"{i} - {s.my_lists[i]['list_name']}", *[n(cnt.get((i, c), 0)) for c in range(11)], n(sum(cnt.get((i, c), 0) for c in range(11)))] for i in ids]
    tot = [n(sum(cnt.get((i, c), 0) for i in ids)) for c in range(11)]
    return [TB("CALLED COUNTS PER LIST", ["LIST", *cols, "TOTAL"], body, ["TOTAL:", *tot, n(sum(cnt.values()))])], {"leads": sum(cnt.values())}


def rep_csl(s):
    ids = _scope_lists(s)
    if not ids:
        return [NOTE("LEADS", "No list in these campaigns.")], {"leads": 0}
    st, sp = (f" AND status IN ({_ph(s.statuses)})", s.statuses) if s.statuses else ("", [])
    total = int(_one(f"SELECT COUNT(*) n FROM vicidial_list WHERE list_id IN ({_ph(ids)}){st}", [*ids, *sp]).get("n") or 0)
    rows = _q(f"SELECT lead_id, list_id, status, phone_number, first_name, last_name, city, state, called_count, last_local_call_time FROM vicidial_list "
              f"WHERE list_id IN ({_ph(ids)}){st} ORDER BY last_local_call_time DESC LIMIT 20000", [*ids, *sp])
    return [TB("LEADS", ["LEAD ID", "LIST", "STATUS", "PHONE", "FIRST", "LAST", "CITY", "STATE", "CALLED", "LAST CALL"],
               [[r["lead_id"], r["list_id"], r["status"], r["phone_number"], r["first_name"], r["last_name"], r["city"], r["state"], r["called_count"],
                 r["last_local_call_time"].strftime("%Y-%m-%d %H:%M:%S") if r["last_local_call_time"] and r["last_local_call_time"].year > 2000 else ""] for r in rows])], \
        {"leads": total}


# --------------------------------------------------------------------------- exports (reuse client_reports, then narrow)
def _from_old(fn, title, s, keep=None):
    res = fn(s)
    rows = res.get("rows", [])
    if keep:
        rows = [r for r in rows if keep(r)]
    return [TB(title, [c.upper() for c in res.get("columns", [])], [[(x.get("recording_id") if isinstance(x, dict) else x) for x in r] for r in rows])], \
        {**res.get("totals", {}), "rows": len(rows)}


def rep_xc(s):
    ls, st = {str(x) for x in s.lists}, set(s.statuses)
    return _from_old(R.r_xc, "CALLS", s, lambda r: (not ls or str(r[7]) in ls) and (not st or r[4] in st))


def rep_xl(s):
    ls, st = {str(x) for x in s.lists}, set(s.statuses)
    return _from_old(R.r_xl, "LEADS", s, lambda r: (not ls or str(r[1]) in ls) and (not st or r[6] in st))


# --------------------------------------------------------------------------- agents (vicidial_agent_log)
def _alog(s, sel="user, status, sub_status", grp=None, extra=""):
    cs, cp = s.camp_sql()
    us, up = s.user_sql()
    if not s.owner and us == " AND 1=0":
        return []
    grp = grp or sel
    return _q(f"SELECT {sel}, COUNT(*) n, SUM(talk_sec) talk, SUM(pause_sec) pause, SUM(wait_sec) wait, SUM(dispo_sec) dispo, SUM(dead_sec) dead, "
              f"SUM(lead_id > 0) leads FROM {s.T('vicidial_agent_log')} WHERE event_time >= %s AND event_time <= %s AND pause_sec<65000 AND wait_sec<65000 "
              f"AND talk_sec<65000 AND dispo_sec<65000{cs}{us}{extra} GROUP BY {grp}", [s.begin, s.end, *cp, *up])


def _per_user(rows):
    per = {}
    for r in rows:
        p = per.setdefault(r["user"], {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "dead": 0, "st": {}, "pc": {}})
        if r["status"]:
            p["calls"] += int(r["n"])
            p["st"][r["status"]] = p["st"].get(r["status"], 0) + int(r["n"])
        for k in ("talk", "pause", "wait", "dispo", "dead"):
            p[k] += int(r[k] or 0)
        if int(r["pause"] or 0):
            code = r["sub_status"] or "NONE"
            p["pc"][code] = p["pc"].get(code, 0) + int(r["pause"] or 0)
    return per


def rep_apd(s):
    per = _per_user(_alog(s))
    k = ("calls", "talk", "pause", "wait", "dispo", "dead")
    T = {x: sum(p[x] for p in per.values()) for x in k}

    def line(p):
        time = p["talk"] + p["pause"] + p["wait"] + p["dispo"]
        c = p["calls"]
        return [n(c), hms(time), hms(p["pause"]), hms(avg(p["pause"], c, 0)), hms(p["wait"]), hms(avg(p["wait"], c, 0)), hms(p["talk"]),
                hms(avg(p["talk"], c, 0)), hms(p["dispo"]), hms(avg(p["dispo"], c, 0)), hms(p["dead"]), hms(max(0, p["talk"] - p["dead"]))]
    order = sorted(per, key=lambda u: s.name(u))
    cols = ["USER NAME", "ID", "CALLS", "TIME", "PAUSE", "PAUSAVG", "WAIT", "WAITAVG", "TALK", "TALKAVG", "DISPO", "DISPAVG", "DEAD", "CUSTOMER"]
    out = [TB("AGENT PERFORMANCE DETAIL", cols, [[s.name(u), u, *line(per[u])] for u in order], ["TOTALS", str(len(per)), *line(T)])]
    sts = sorted({x for p in per.values() for x in p["st"]}, key=lambda x: -sum(p["st"].get(x, 0) for p in per.values()))
    out.append(TB("STATUS BREAKDOWN", ["USER NAME", "ID", *sts], [[s.name(u), u, *[n(per[u]["st"].get(x, 0)) for x in sts]] for u in order],
                  ["TOTALS", "", *[n(sum(p["st"].get(x, 0) for p in per.values())) for x in sts]]))
    pcs = sorted({x for p in per.values() for x in p["pc"]})
    out.append(TB("PAUSE CODE BREAKDOWN", ["USER NAME", "ID", "TOTAL", *pcs], [[s.name(u), u, hms(per[u]["pause"]), *[hms(per[u]["pc"].get(x, 0)) for x in pcs]] for u in order],
                  ["TOTALS", "", hms(T["pause"]), *[hms(sum(p["pc"].get(x, 0) for p in per.values())) for x in pcs]]))
    return out, {"users": len(per), "calls": T["calls"], "talk_sec": T["talk"], "pause_sec": T["pause"]}


def rep_atd(s):
    per = _per_user(_alog(s))
    pcs = sorted({x for p in per.values() for x in p["pc"]})
    order = sorted(per, key=lambda u: s.name(u))

    def line(p):
        return [n(p["calls"]), hms(p["talk"] + p["pause"] + p["wait"] + p["dispo"]), hms(p["wait"]), hms(p["talk"]), hms(p["dispo"]), hms(p["pause"]),
                hms(p["dead"]), hms(max(0, p["talk"] - p["dead"]))]
    T = {x: sum(p[x] for p in per.values()) for x in ("calls", "talk", "pause", "wait", "dispo", "dead")}
    return [TB("AGENT TIME DETAIL", ["USER NAME", "ID", "CALLS", "AGENT TIME", "WAIT", "TALK", "DISPO", "PAUSE", "DEAD", "CUSTOMER"],
               [[s.name(u), u, *line(per[u])] for u in order], ["TOTALS", str(len(per)), *line(T)]),
            TB("PAUSE CODES", ["USER NAME", "ID", *pcs], [[s.name(u), u, *[hms(per[u]["pc"].get(x, 0)) for x in pcs]] for u in order])], \
        {"users": len(per), "talk_sec": T["talk"], "wait_sec": T["wait"], "pause_sec": T["pause"]}


def rep_asd(s):
    if s.sub == "Inbound Summary":
        W, A = _ig_where(s)
        if not W:
            return [NOTE("INBOUND", "No inbound group is set up for your campaigns.")], {"calls": 0}
        us, up = s.user_sql()
        rows = _q(f"SELECT user, status, COUNT(*) n FROM {s.T('vicidial_closer_log')} WHERE {W}{us} AND user IS NOT NULL AND user<>'' GROUP BY user, status", [*A, *up])
        per = {}
        for r in rows:
            per.setdefault(r["user"], {})[r["status"]] = int(r["n"])
    else:
        per = {u: p["st"] for u, p in _per_user(_alog(s)).items() if p["st"]}
    sts = sorted({x for p in per.values() for x in p}, key=lambda x: -sum(p.get(x, 0) for p in per.values()))
    order = sorted(per, key=lambda u: s.name(u))
    total = sum(sum(p.values()) for p in per.values())
    return [TB("AGENT STATUS DETAIL", ["USER NAME", "ID", "CALLS", *sts], [[s.name(u), u, n(sum(per[u].values())), *[n(per[u].get(x, 0)) for x in sts]] for u in order],
               ["TOTALS", str(len(per)), n(total), *[n(sum(p.get(x, 0) for p in per.values())) for x in sts]])], {"calls": total, "users": len(per)}


def rep_tpd(s):
    per = _per_user(_alog(s))
    sales = set(R._sale_statuses(s.camps))
    g = {}
    for u, p in per.items():
        grp = (s.my_users.get(u) or {}).get("user_group") or "-"
        x = g.setdefault(grp, {"users": 0, "calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "sales": 0})
        x["users"] += 1
        x["sales"] += sum(v for k, v in p["st"].items() if k in sales)
        for k in ("calls", "talk", "pause", "wait", "dispo"):
            x[k] += p[k]
    line = lambda x: [n(x["users"]), n(x["calls"]), hms(x["talk"] + x["pause"] + x["wait"] + x["dispo"]), hms(x["talk"]), hms(x["pause"]), n(x["sales"]),
                      f"{(x['sales'] / ((x['talk'] + x['wait'] + x['dispo']) / 3600)):.2f}" if (x["talk"] + x["wait"] + x["dispo"]) else "0.00"]
    T = {k: sum(x[k] for x in g.values()) for k in ("users", "calls", "talk", "pause", "wait", "dispo", "sales")}
    return [TB("TEAM PERFORMANCE DETAIL", ["TEAM", "USERS", "CALLS", "TIME", "TALK", "PAUSE", "SALES", "SALES/HOUR"],
               [[k, *line(v)] for k, v in sorted(g.items())], ["TOTALS", *line(T)])], {"calls": T["calls"], "sales": T["sales"]}


def _need_user(s):
    if not s.user:
        raise HTTPException(status_code=400, detail="Pick a user.")


def rep_sad(s):
    _need_user(s)
    rows = _alog(s, "DATE(event_time) d, user, status, sub_status", "d, user, status, sub_status")
    days = {}
    sales = set(R._sale_statuses(s.camps))
    for r in rows:
        x = days.setdefault(str(r["d"]), {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "dead": 0, "sales": 0})
        if r["status"]:
            x["calls"] += int(r["n"])
            x["sales"] += int(r["n"]) if r["status"] in sales else 0
        for k in ("talk", "pause", "wait", "dispo", "dead"):
            x[k] += int(r[k] or 0)
    keys = ("calls", "talk", "pause", "wait", "dispo", "dead", "sales")
    T = {k: sum(x[k] for x in days.values()) for k in keys}
    if s.sub == "Time":
        line = lambda x: [hms(x["talk"] + x["pause"] + x["wait"] + x["dispo"]), hms(x["wait"]), hms(x["talk"]), hms(x["dispo"]), hms(x["pause"]), hms(x["dead"])]
        cols = ["DATE", "AGENT TIME", "WAIT", "TALK", "DISPO", "PAUSE", "DEAD"]
    else:
        line = lambda x: [n(x["calls"]), n(x["sales"]), hms(x["talk"]), hms(avg(x["talk"], x["calls"], 0)), hms(x["pause"]), hms(x["wait"])]
        cols = ["DATE", "CALLS", "SALES", "TALK", "TALK AVG", "PAUSE", "WAIT"]
    return [TB(f"{s.name(s.user)} - {s.user}", cols, [[d, *line(days[d])] for d in sorted(days)], ["TOTALS", *line(T)])], {"days": len(days), "calls": T["calls"]}


def _ulog(s, extra=""):
    us, up = s.user_sql()
    cs, cp = s.camp_sql()
    if us == " AND 1=0":
        return []
    return _q(f"SELECT user, event, event_date, campaign_id, user_group FROM vicidial_user_log WHERE event_date >= %s AND event_date <= %s{us}{extra} "
              "ORDER BY event_date", [s.begin, s.end, *up])


def rep_ugl(s):
    rows = _ulog(s)
    per = {}
    for r in rows:
        x = per.setdefault((r["user_group"] or "-", r["user"]), {"first": None, "last": None, "logins": 0, "camps": set()})
        if r["event"] == "LOGIN":
            x["logins"] += 1
            x["first"] = x["first"] or r["event_date"]
        if r["event"] == "LOGOUT":
            x["last"] = r["event_date"]
        if r["campaign_id"]:
            x["camps"].add(r["campaign_id"])
    f = lambda t: t.strftime("%Y-%m-%d %H:%M:%S") if t else ""
    return [TB("USER GROUP LOGIN REPORT", ["USER GROUP", "USER", "NAME", "FIRST LOGIN", "LAST LOGOUT", "LOGINS", "CAMPAIGNS"],
               [[g, u, s.name(u), f(x["first"]), f(x["last"]), n(x["logins"]), " ".join(sorted(x["camps"]))] for (g, u), x in sorted(per.items())])], \
        {"users": len(per), "logins": sum(x["logins"] for x in per.values())}


def rep_ugh(s):
    rows = _alog(s, "DATE_FORMAT(event_time, '%%Y-%%m-%%d %%H:00') h, user, status, sub_status", "h, user, status, sub_status")
    per = {}
    for r in rows:
        x = per.setdefault(r["h"], {"users": set(), "calls": 0, "talk": 0, "pause": 0, "wait": 0})
        x["users"].add(r["user"])
        x["calls"] += int(r["n"]) if r["status"] else 0
        for k in ("talk", "pause", "wait"):
            x[k] += int(r[k] or 0)
    return [TB("USER GROUP HOURLY DETAIL", ["HOUR", "USERS", "CALLS", "TALK", "PAUSE", "WAIT"],
               [[h, n(len(x["users"])), n(x["calls"]), hms(x["talk"]), hms(x["pause"]), hms(x["wait"])] for h, x in sorted(per.items())],
               ["TOTALS", "", n(sum(x["calls"] for x in per.values())), hms(sum(x["talk"] for x in per.values())), hms(sum(x["pause"] for x in per.values())),
                hms(sum(x["wait"] for x in per.values()))])], {"calls": sum(x["calls"] for x in per.values())}


def rep_us(s):
    _need_user(s)
    out = []
    logs = _ulog(s)
    out.append(TB("AGENT LOGINS AND LOGOUTS", ["EVENT", "DATE", "CAMPAIGN", "GROUP"],
                  [[r["event"], r["event_date"].strftime("%Y-%m-%d %H:%M:%S"), r["campaign_id"] or "", r["user_group"] or ""] for r in logs]))
    p = _per_user(_alog(s)).get(s.user, {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "dead": 0, "st": {}})
    out.append(KV("AGENT ACTIVITY", [("Calls", n(p["calls"])), ("Talk", hms(p["talk"])), ("Wait", hms(p["wait"])), ("Dispo", hms(p["dispo"])),
                                     ("Pause", hms(p["pause"])), ("Dead", hms(p["dead"]))]))
    cs, cp = s.camp_sql()
    ob = _q(f"SELECT status, COUNT(*) n, SUM(length_in_sec) sec FROM {s.T('vicidial_log')} WHERE call_date >= %s AND call_date <= %s{cs} AND user=%s "
            "GROUP BY status ORDER BY n DESC", [s.begin, s.end, *cp, s.user])
    out.append(TB("OUTBOUND CALLS", ["STATUS", "CALLS", "TIME"], [[r["status"], n(r["n"]), hms(r["sec"])] for r in ob]))
    W, A = _ig_where(s)
    if W:
        ib = _q(f"SELECT status, COUNT(*) n, SUM(length_in_sec) sec FROM {s.T('vicidial_closer_log')} WHERE {W} AND user=%s GROUP BY status ORDER BY n DESC", [*A, s.user])
        out.append(TB("INBOUND CALLS", ["STATUS", "CALLS", "TIME"], [[r["status"], n(r["n"]), hms(r["sec"])] for r in ib]))
    ids = list(s.my_lists)
    rec = _q(f"SELECT r.start_time, r.length_in_sec, l.phone_number, r.lead_id FROM recording_log r JOIN vicidial_list l ON l.lead_id=r.lead_id "
             f"WHERE r.start_time >= %s AND r.start_time <= %s AND r.user=%s AND l.list_id IN ({_ph(ids)}) ORDER BY r.start_time DESC LIMIT 200",
             [s.begin, s.end, s.user, *ids]) if ids else []
    out.append(TB("RECORDINGS", ["DATE", "SECONDS", "PHONE", "LEAD ID"],
                  [[r["start_time"].strftime("%Y-%m-%d %H:%M:%S"), r["length_in_sec"], r["phone_number"], r["lead_id"]] for r in rec]))
    return out, {"calls": p["calls"], "logins": sum(1 for r in logs if r["event"] == "LOGIN")}


def rep_uts(s):
    _need_user(s)
    s.d_to = s.d_from
    s.end = f"{s.d_from} 23:59:59"
    logs = _ulog(s)
    li = [r["event_date"] for r in logs if r["event"] == "LOGIN"]
    lo = [r["event_date"] for r in logs if r["event"] == "LOGOUT"]
    p = _per_user(_alog(s)).get(s.user, {"calls": 0, "talk": 0, "pause": 0, "wait": 0, "dispo": 0, "dead": 0})
    first, last = (min(li) if li else None), (max(lo) if lo else None)
    span = int((last - first).total_seconds()) if first and last and last > first else 0
    f = lambda t: t.strftime("%Y-%m-%d %H:%M:%S") if t else "-"
    return [KV(f"TIME SHEET - {s.name(s.user)} - {s.user} - {s.d_from}",
               [("First login", f(first)), ("Last logout", f(last)), ("Logged in (first login to last logout)", hms(span)),
                ("Agent time (wait + talk + dispo + pause)", hms(p["talk"] + p["pause"] + p["wait"] + p["dispo"])), ("Wait", hms(p["wait"])),
                ("Talk", hms(p["talk"])), ("Dispo", hms(p["dispo"])), ("Pause", hms(p["pause"])), ("Calls", n(p["calls"]))]),
            TB("LOGINS AND LOGOUTS", ["EVENT", "TIME", "CAMPAIGN"], [[r["event"], f(r["event_date"]), r["campaign_id"] or ""] for r in logs])], {"calls": p["calls"]}


# --------------------------------------------------------------------------- live
def rep_rt(s):
    res = R.r_rt(s)
    ras = _q(f"SELECT user_start, number_of_lines, status, campaign_id FROM vicidial_remote_agents WHERE campaign_id IN ({_ph(s.camps)}) ORDER BY user_start",
             s.camps) if s.camps else []
    lines = _q(f"SELECT user, status, campaign_id, last_state_change FROM vicidial_live_agents WHERE extension LIKE 'R/%%' AND campaign_id IN ({_ph(s.camps)})",
               s.camps) if s.camps else []
    return [KV("SUMMARY", [(x[0], x[1]) for x in res["tiles"]]),
            TB("USERS", [c.upper() for c in res["columns"]], res["rows"]),
            TB("REMOTE AGENTS", ["REMOTE AGENT", "LINES", "STATUS", "CAMPAIGN", "LINES ON A CALL"],
               [[r["user_start"], r["number_of_lines"], r["status"], r["campaign_id"],
                 sum(1 for l in lines if l["status"] in ("INCALL", "QUEUE", "CLOSER") and l["campaign_id"] == r["campaign_id"])] for r in ras])], res["totals"]


def rep_rtc(s):
    res = R.r_rtc(s)
    if not s.campaign:
        res["rows"] = [r for r in res["rows"] if any(r[0].endswith(f"({c})") for c in s.camps)]
    return [TB("CAMPAIGN SUMMARY", [c.upper() for c in res["columns"]], res["rows"])], res["totals"]


def rep_wb(s):
    s.begin, s.end = f"{date.today()} 00:00:00", f"{date.today()} 23:59:59"
    per = _per_user(_alog(s))
    sales = set(R._sale_statuses(s.camps))
    rows = sorted(([s.name(u), u, p["calls"], sum(v for k, v in p["st"].items() if k in sales), p["talk"]] for u, p in per.items()), key=lambda x: (-x[3], -x[2]))
    return [TB("WHITEBOARD - TODAY", ["USER", "ID", "CALLS", "SALES", "TALK"], [[a, b, n(c), n(d), hms(e)] for a, b, c, d, e in rows],
               ["TOTALS", str(len(rows)), n(sum(r[2] for r in rows)), n(sum(r[3] for r in rows)), hms(sum(r[4] for r in rows))])], \
        {"calls": sum(r[2] for r in rows), "sales": sum(r[3] for r in rows)}


# --------------------------------------------------------------------------- other
def rep_acl(s):
    users = sorted(s.my_users) + [s.ctx["user"]]
    conn = M.get_conn(database=M.PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT changed_at, panel_user, area, action, target, old_value, new_value FROM change_log WHERE changed_at >= %s AND changed_at <= %s "
                        f"AND panel_user IN ({_ph(users)}) AND area NOT IN ('security') AND (source IS NULL OR source NOT IN ('test')) ORDER BY id DESC LIMIT 5000",
                        [s.begin, s.end, *users])
            rows = cur.fetchall()
    finally:
        conn.close()
    v = lambda x: "" if x is None or str(x) in ("None", "NULL") else str(x)
    return [TB("ADMIN CHANGE LOG", ["DATE", "USER", "SECTION", "ACTION", "RECORD", "OLD", "NEW"],
               [[r["changed_at"].strftime("%Y-%m-%d %H:%M:%S"), r["panel_user"], r["area"].upper(), r["action"].upper(), v(r["target"]), v(r["old_value"]),
                 v(r["new_value"])] for r in rows])], {"changes": len(rows)}


def rep_cb(s):
    return _from_old(R.r_cb, "CALLBACKS", s)


def rep_rec(s):
    return _from_old(R.r_rec, "RECORDINGS", s)


# --------------------------------------------------------------------------- DIDs, IVR, fronter-closer (AST_DIDstats, AST_IVRstats, fcstats)
def rep_did(s):
    if not s.dids:
        return [NOTE("DIDS", "No phone number (DID) goes to your inbound groups.")], {"calls": 0}
    W, A = f"call_date >= %s AND call_date <= %s AND extension IN ({_ph(s.dids)})", [s.begin, s.end, *s.dids]
    rows = _q(f"SELECT extension did, COUNT(*) n FROM vicidial_did_log WHERE {W} GROUP BY extension ORDER BY extension", A)
    cnt = {r["did"]: int(r["n"]) for r in rows}
    total = sum(cnt.values())
    if s.sub == "Agent DID":
        ag = _q(f"SELECT d.extension did, c.user, COUNT(*) n, SUM(c.length_in_sec) sec FROM vicidial_did_log d JOIN vicidial_closer_log c ON c.uniqueid=d.uniqueid "
                f"WHERE d.call_date >= %s AND d.call_date <= %s AND d.extension IN ({_ph(s.dids)}) AND c.call_date >= %s AND c.call_date <= %s "
                f"AND c.campaign_id IN ({_ph(s.my_ingroups or ['-'])}) AND c.user IS NOT NULL AND c.user <> '' GROUP BY d.extension, c.user ORDER BY d.extension, c.user",
                [s.begin, s.end, *s.dids, s.begin, s.end, *(s.my_ingroups or ["-"])])
        nm = R._user_names({r["user"] for r in ag})
        return [TB("AGENT DID STATS", ["DID", "AGENT", "CALLS", "TIME H:M:S", "AVERAGE"],
                   [[r["did"], f"{nm.get(r['user'], r['user'])} - {r['user']}", n(r["n"]), hms(r["sec"]), hms(avg(r["sec"], r["n"], 0))] for r in ag],
                   ["TOTAL:", "", n(sum(int(r["n"]) for r in ag)), hms(sum(int(r["sec"] or 0) for r in ag)), ""])], {"calls": total}
    out = [TB("DID SUMMARY" if s.sub == "DID Summary" else "MULTI-DID BREAKDOWN", ["DID", "DESCRIPTION", "ROUTE", "CALLS", "%"],
              [[d, s.my_dids[d]["did_description"] or "", s.my_dids[d]["group_id"], n(cnt.get(d, 0)), pct(cnt.get(d, 0), total)] for d in s.dids],
              ["TOTAL:", "", "", n(total), ""])]
    if s.sub != "DID Summary":
        hrs = _q(f"SELECT DATE_FORMAT(call_date, '%%Y-%%m-%%d %%H:00') h, COUNT(*) n FROM vicidial_did_log WHERE {W} GROUP BY h ORDER BY h", A)
        out.append(TB("CALLS PER HOUR", ["HOUR", "CALLS"], [[r["h"], n(r["n"])] for r in hrs]))
    return out, {"calls": total, "by_did": cnt}


def rep_ivr(s):
    ds, dp = s.did_calls_sql()
    W, A = "start_time >= %s AND start_time <= %s" + ds, [s.begin, s.end, *dp]
    rows = _q(f"SELECT comment_a menu, comment_b opt, COUNT(DISTINCT uniqueid) n FROM live_inbound_log WHERE {W} GROUP BY comment_a, comment_b ORDER BY comment_a, n DESC", A)
    calls = int(_one(f"SELECT COUNT(DISTINCT uniqueid) n FROM live_inbound_log WHERE {W}", A).get("n") or 0)
    return [KV("TOTALS", [("Calls that went through an IVR menu", n(calls))]),
            TB("CALL MENU PATHS", ["CALL MENU", "OPTION", "CALLS"], [[r["menu"] or "", r["opt"] or "", n(r["n"])] for r in rows])], {"calls": calls}


def rep_fcl(s):
    if not s.ingroups:
        return [NOTE("TOTALS", "No inbound group is set up for your campaigns.")], {"transfers": 0}
    ig, ip = _ph(s.ingroups), list(s.ingroups)
    sales = R._sale_statuses(s.camps)
    xf = _q(f"SELECT user, COUNT(*) n FROM vicidial_xfer_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({ig}) AND user IS NOT NULL GROUP BY user ORDER BY user",
            [s.begin, s.end, *ip])
    total = sum(int(r["n"]) for r in xf)
    sale_n = int(_one(f"SELECT COUNT(*) n FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({ig}) AND status IN ({_ph(sales)})",
                      [s.begin, s.end, *ip, *sales]).get("n") or 0)
    res = _q(f"SELECT vx.user, vc.status, COUNT(*) n FROM vicidial_xfer_log vx JOIN vicidial_closer_log vc ON vc.lead_id=vx.lead_id AND vc.xfercallid=vx.xfercallid "
             f"WHERE vx.call_date >= %s AND vx.call_date <= %s AND vc.call_date >= %s AND vc.call_date <= %s AND vx.campaign_id IN ({ig}) AND vc.campaign_id IN ({ig}) "
             "GROUP BY vx.user, vc.status", [s.begin, s.end, s.begin, s.end, *ip, *ip])
    per = {}
    for r in res:
        per.setdefault(r["user"], {})[r["status"]] = int(r["n"])
    nm = R._user_names({r["user"] for r in xf})
    out = [KV("TOTALS", [("Total transfers", n(total)), ("Sales by closers", n(sale_n)), ("Conversion", pct(sale_n, total))]),
           TB("FRONTER STATS", ["FRONTER", "TRANSFERS", "SALES", "OTHER RESULTS"],
              [[f"{nm.get(r['user'], r['user'])} - {r['user']}", n(r["n"]), n(sum(v for k, v in per.get(r["user"], {}).items() if k in sales)),
                " ".join(f"{k}:{v}" for k, v in sorted(per.get(r["user"], {}).items()) if k not in sales)] for r in xf])]
    cl = _q(f"SELECT user, COUNT(*) n, SUM(status IN ({_ph(sales)})) sale FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({ig}) "
            "AND user IS NOT NULL AND user <> '' GROUP BY user ORDER BY user", [*sales, s.begin, s.end, *ip])
    nm2 = R._user_names({r["user"] for r in cl})
    out.append(TB("CLOSER STATS", ["CLOSER", "CALLS", "SALES", "CONVERSION"],
                  [[f"{nm2.get(r['user'], r['user'])} - {r['user']}", n(r["n"]), n(r["sale"]), pct(r["sale"] or 0, r["n"])] for r in cl]))
    if s.sub == "Detail":
        rows = _q(f"SELECT call_date, user, closer, campaign_id, phone_number, lead_id FROM vicidial_xfer_log WHERE call_date >= %s AND call_date <= %s "
                  f"AND campaign_id IN ({ig}) ORDER BY call_date", [s.begin, s.end, *ip])
        out.append(TB("TRANSFERS", ["DATE", "FRONTER", "CLOSER", "IN-GROUP", "PHONE", "LEAD ID"],
                      [[r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["user"], r["closer"], r["campaign_id"], r["phone_number"], r["lead_id"]] for r in rows]))
    return out, {"transfers": total, "sales": sale_n}


# --------------------------------------------------------------------------- timeclock (timeclock_report, timeclock_status, AST_agent_timeclock_detail)
def rep_tc(s):
    us, up = s.user_sql("t.user")
    rows = _q("SELECT t.user, t.user_group, SUM(t.login_sec) login FROM vicidial_timeclock_log t WHERE t.event IN ('LOGIN','START') "
              f"AND t.event_date >= %s AND t.event_date <= %s{us} GROUP BY t.user, t.user_group ORDER BY t.user",
              [f"{s.d_from} 00:00:00", f"{s.d_to} 23:59:59", *up])
    return [TB("USER TIMECLOCK DETAILS", ["USER", "NAME", "GROUP", "HOURS"], [[r["user"], s.name(r["user"]), r["user_group"], hms(r["login"])] for r in rows],
               ["TOTAL:", "", "", hms(sum(int(r["login"] or 0) for r in rows))])], {"users": len(rows), "login_sec": sum(int(r["login"] or 0) for r in rows)}


def rep_tcs(s):
    us, up = s.user_sql("user")
    start = int(datetime.combine(date.today(), datetime.min.time()).timestamp())
    rows = _q(f"SELECT user, user_group, status, event_date FROM vicidial_timeclock_status WHERE event_epoch >= %s{us} ORDER BY user", [start, *up])
    inn = [r for r in rows if r["status"] in ("START", "LOGIN")]
    return [KV("NOW", [("Clocked in now", n(len(inn))), ("Clock events today", n(len(rows)))]),
            TB("USER GROUP TIMECLOCK STATUS", ["USER", "NAME", "GROUP", "STATUS", "SINCE"],
               [[r["user"], s.name(r["user"]), r["user_group"], r["status"], r["event_date"].strftime("%Y-%m-%d %H:%M:%S") if r["event_date"] else ""] for r in rows])],         {"clocked_in": len(inn)}


def rep_tcd(s):
    us, up = s.user_sql("user")
    rows = _q(f"SELECT event_date, user, user_group, event, login_sec FROM vicidial_timeclock_log WHERE event_date >= %s AND event_date <= %s{us} ORDER BY event_date",
              [s.begin, s.end, *up])
    return [TB("USER TIMECLOCK EVENTS", ["DATE", "USER", "NAME", "GROUP", "EVENT", "TIME"],
               [[r["event_date"].strftime("%Y-%m-%d %H:%M:%S"), r["user"], s.name(r["user"]), r["user_group"], r["event"], hms(r["login_sec"])] for r in rows])],         {"events": len(rows)}


RUN = {"out": rep_out, "in": rep_in, "insl": rep_insl, "inhr": rep_inhr, "indaily": rep_indaily, "outint": rep_outint, "lcs": rep_lcs, "cc": rep_cc,
       "csl": rep_csl, "xc": rep_xc, "xl": rep_xl, "atd": rep_atd, "asd": rep_asd, "apd": rep_apd, "tpd": rep_tpd, "sad": rep_sad, "ugl": rep_ugl,
       "ugh": rep_ugh, "us": rep_us, "uts": rep_uts, "rt": rep_rt, "rtc": rep_rtc, "wb": rep_wb, "acl": rep_acl, "cb": rep_cb, "rec": rep_rec,
       "did": rep_did, "ivr": rep_ivr, "fcl": rep_fcl, "tc": rep_tc, "tcs": rep_tcs, "tcd": rep_tcd}


# --------------------------------------------------------------------------- routes
@router.get("/api/client-reports/vici/options")
def vici_options(ctx: dict = Depends(M.require_ctx)):
    s = Scope(ctx, "", {})
    sts = sorted(R._status_names(sorted(s.my_camps)).items())
    try:
        dids = [r["did_pattern"] for r in _q(f"SELECT did_pattern FROM vicidial_inbound_dids WHERE did_route='IN_GROUP' AND group_id IN ({_ph(s.my_ingroups)})",
                                             s.my_ingroups)] if s.my_ingroups else []
    except (R.NeedsGrant, pymysql.err.OperationalError):
        dids = []
    menu = [{"name": g, "reports": [{"id": r[0], "name": r[1], "file": r[2], "desc": r[3], "subs": r[4], "fields": r[5],
                                     "unavailable": _why(r[6], s.owner)}
                                    for r in items]} for g, items in MENU]
    return {"menu": menu, "quick": QUICK_MENU, "today": date.today().isoformat(), "server_tz": M.SERVER_TZ, "live": sorted(LIVE),
            "campaigns": [{"id": k, "name": v} for k, v in sorted(s.my_camps.items())],
            "lists": [{"id": k, "name": v["list_name"], "campaign": v["campaign_id"]} for k, v in s.my_lists.items()],
            "ingroups": s.my_ingroups, "ugroups": s.my_ugroups, "dids": dids,
            "users": [{"id": u, "name": r["full_name"] or u} for u, r in sorted(s.my_users.items())],
            "statuses": [{"id": k, "name": v} for k, v in sts], **{k: v for f in EXTRA_OPTIONS for k, v in f(s).items()}}


NOT_AVAILABLE = "This report isn't available on your account yet. Ask your account manager."
ARCHIVE_NOTE = "Archived data isn't available on your account yet. Ask your account manager."


def _why(avail, owner):
    """Clients never see table names; the owner gets the technical reason."""
    if not avail:
        return None
    kind, why = avail
    if not owner:
        return NOT_AVAILABLE
    return f"The panel cannot read {why} yet (needs a read-only grant)." if kind == "grant" else why


def _csv(sections, only=None):
    buf = io.StringIO()
    w = csv.writer(buf)
    for i, x in enumerate(sections):
        if only is not None and i != only:
            continue
        w.writerow([f"---------- {x['title']}"])
        if x["kind"] == "kv":
            for k, v in x["kv"]:
                w.writerow([k, v])
        elif x["kind"] == "table":
            w.writerow(x["cols"])
            w.writerows(x["rows"])
        else:
            w.writerow([x["note"]])
        w.writerow([])
    return buf.getvalue()


@router.get("/api/client-reports/vici/{report_id}")
def vici_run(report_id: str, request: Request, ctx: dict = Depends(M.require_ctx), format: str = "", section: int = -1, plain: str = ""):
    meta = REP.get(report_id)
    if not meta:
        raise HTTPException(status_code=404, detail="This report was not found.")
    a = dict(request.query_params)
    s = Scope(ctx, report_id, a)
    if s.sub and s.sub not in meta["subs"]:
        raise HTTPException(status_code=400, detail="Unknown report variant.")
    title = meta["name"] + (f" - {s.sub}" if s.sub else "")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    head = {"id": report_id, "name": title, "file": meta["file"], "group": meta["group"], "generated": now,
            "time_range": None if report_id in LIVE or "dates" not in meta["fields"] else f"{s.begin} to {s.end}"}
    if meta["avail"]:
        return {**head, "unavailable": True, "note": _why(meta["avail"], s.owner), "sections": [], "totals": {}}
    try:
        sections, totals = RUN[report_id](s)
    except R.NeedsGrant as e:
        note = (ARCHIVE_NOTE if s.archived else NOT_AVAILABLE) if not s.owner else f"The panel cannot read {e.args[0]} yet (needs a read-only grant)."
        return {**head, "unavailable": True, "sections": [], "totals": {}, "note": note}
    if format == "csv":
        only = section if 0 <= section < len(sections) else None
        if report_id in PLAIN_CSV or (plain == "1" and only is not None and sections[only]["kind"] == "table"):
            if only is None or sections[only]["kind"] != "table":
                only = next((i for i, x in enumerate(sections) if x["kind"] == "table"), only)
            buf = io.StringIO(); w = csv.writer(buf)
            if only is not None:
                w.writerow(sections[only]["cols"]); w.writerows(sections[only]["rows"])
            body = buf.getvalue()
        else:
            body = _csv(sections, only)
        fn = f"{report_id}{'-' + str(only + 1) if only is not None else ''}-{s.d_from}-{s.d_to}.csv"
        M.log_change(ctx["user"], "reports", "download", report_id,
                     new=f"{','.join(s.camps) if a.get('campaigns') else 'all'} {s.d_from}..{s.d_to}" + (f" section={only + 1}" if only is not None else ""),
                     request=request)
        return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{fn}"'})
    for x in sections:
        if x["kind"] == "table" and len(x["rows"]) > VIEW_ROWS:
            x["shown"], x["all"] = VIEW_ROWS, len(x["rows"])
            x["rows"] = x["rows"][:VIEW_ROWS]
    return {**head, "sections": sections, "totals": totals}
