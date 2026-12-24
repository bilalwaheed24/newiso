"""The last four VICIdial reports of the menu, read-only like the rest (client_reports_vici runs them):

  fc    Inbound Forecasting Report (AST_inbound_forecasting.php): calls per hour in the dates picked, average
        handle time, and the users needed to answer 80% of calls within 20 seconds (Erlang C).
        "Advanced": the same per day of the week.
  src   Outbound Lead Source Report (AST_OUTBOUNDsource.php): outbound calls by the lead's source (vicidial_list.source_id).
  pass  Lists Pass Report (AST_LISTS_pass_report.php): per list, the result of the 1st, 2nd, 3rd ... call to the leads
        (vicidial_log.called_count is the pass of each call).
  pcr   Performance Comparison Report (AST_performance_comparison_report.php): each user's calls, sales, sales per hour
        and conversion, side by side for the dates picked, the same number of days before, the last 7 and the last 30 days.

Same scope checks as every other report (Scope); no new grant: vicidial_closer_log, vicidial_log, vicidial_list and
vicidial_agent_log are already readable.
"""
import math
import sys
from datetime import timedelta

M = sys.modules.get("backend.main") or sys.modules["main"]
R = sys.modules.get("backend.client_reports") or sys.modules["client_reports"]
V = sys.modules.get("backend.client_reports_vici") or sys.modules["client_reports_vici"]
_q, _ph, TB, KV, NOTE, n, pct, hms, avg = V._q, V._ph, V.TB, V.KV, V.NOTE, V.n, V.pct, V.hms, V.avg

SL_TARGET, SL_SECONDS = 0.80, 20
PASSES = 6          # 1st .. 5th pass, then "6+"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# --------------------------------------------------------------------------- Erlang C
def erlang_c(a, m):
    """Chance that a call has to wait, with traffic a (erlangs) and m users."""
    if m <= a:
        return 1.0
    b = 1.0                       # Erlang B, built up one user at a time
    for k in range(1, m + 1):
        b = a * b / (k + a * b)
    return m * b / (m - a * (1 - b))


def service_level(a, m, aht):
    if not a:
        return 1.0
    if m <= a:
        return 0.0
    return 1 - erlang_c(a, m) * math.exp(-(m - a) * SL_SECONDS / float(aht))


def users_needed(calls_per_hour, aht):
    if not calls_per_hour or not aht:
        return 0, 1.0
    a = calls_per_hour * aht / 3600.0
    m = max(1, int(math.floor(a)) + 1)
    while service_level(a, m, aht) < SL_TARGET and m < 1000:
        m += 1
    return m, service_level(a, m, aht)


# --------------------------------------------------------------------------- fc
def rep_fc(s):
    W, A = V._ig_where(s)
    if not W:
        return [NOTE("FORECAST", "No inbound group is set up for your campaigns.")], {"calls": 0}
    CL = s.T("vicidial_closer_log")
    ans_not = list(V.ANSWERED_IN_NOT)
    rows = _q(f"SELECT DAYOFWEEK(call_date) dw, HOUR(call_date) h, DATE(call_date) d, COUNT(*) n, "
              f"SUM(status NOT IN ({_ph(ans_not)})) ans, SUM(IF(status NOT IN ({_ph(ans_not)}), length_in_sec, 0)) talk "
              f"FROM {CL} WHERE {W} GROUP BY dw, h, d", [*ans_not, *ans_not, *A])
    days = (s.d_to - s.d_from).days + 1
    total = sum(int(r["n"]) for r in rows)
    ans_all = sum(int(r["ans"] or 0) for r in rows)
    talk_all = sum(int(r["talk"] or 0) for r in rows)
    aht_all = avg(talk_all, ans_all, 0) or 0

    def line(rr, ndays):
        calls = sum(int(r["n"]) for r in rr)
        ans = sum(int(r["ans"] or 0) for r in rr)
        talk = sum(int(r["talk"] or 0) for r in rr)
        aht = avg(talk, ans, 0) or aht_all
        per_hour = calls / float(ndays) if ndays else 0
        need, sl = users_needed(per_hour, aht)
        return [n(calls), f"{per_hour:.1f}", hms(aht), f"{per_hour * aht / 3600.0:.2f}", str(need), f"{sl * 100:.1f}%"]

    cols = ["HOUR", "CALLS", "CALLS PER DAY", "AVG HANDLE TIME", "ERLANGS", "USERS NEEDED", "SERVICE LEVEL"]
    hours = sorted({int(r["h"]) for r in rows})
    out = [KV("FORECAST", [("Inbound calls in these dates", n(total)), ("Days", n(days)), ("Average handle time (answered calls)", hms(aht_all)),
                           ("Target", f"{int(SL_TARGET * 100)}% of calls answered within {SL_SECONDS} seconds (Erlang C)")]),
           TB("USERS NEEDED PER HOUR (average day)", cols, [[f"{h:02d}:00", *line([r for r in rows if int(r["h"]) == h], days)] for h in hours])]
    if s.sub == "Advanced":
        for dw in (2, 3, 4, 5, 6, 7, 1):                 # MySQL DAYOFWEEK: 1 = Sunday
            rr = [r for r in rows if int(r["dw"]) == dw]
            if not rr:
                continue
            nd = sum(1 for k in range(days) if (s.d_from + timedelta(days=k)).isoweekday() % 7 + 1 == dw)
            out.append(TB(f"{DAYS[(dw + 5) % 7].upper()} - USERS NEEDED PER HOUR", cols,
                          [[f"{h:02d}:00", *line([r for r in rr if int(r["h"]) == h], nd)] for h in sorted({int(r["h"]) for r in rr})]))
    peak = max((users_needed(sum(int(r["n"]) for r in rows if int(r["h"]) == h) / float(days), aht_all)[0] for h in hours), default=0)
    return out, {"calls": total, "answered": ans_all, "peak_users": peak}


# --------------------------------------------------------------------------- src
def rep_src(s):
    if not s.camps:
        return [NOTE("LEAD SOURCE", "No campaign.")], {"calls": 0}
    ls, lp = s.list_sql("v.list_id")
    rows = _q(f"SELECT COALESCE(NULLIF(l.source_id, ''), '(no source)') src, v.status, COUNT(*) n, COUNT(DISTINCT v.lead_id) leads, "
              f"SUM(v.length_in_sec) sec FROM {s.T('vicidial_log')} v JOIN vicidial_list l ON l.lead_id = v.lead_id "
              f"WHERE v.call_date >= %s AND v.call_date <= %s AND v.campaign_id IN ({_ph(s.camps)}){ls} GROUP BY src, v.status",
              [s.begin, s.end, *s.camps, *lp])
    leads = {r["src"]: int(r["leads"]) for r in _q(
        f"SELECT COALESCE(NULLIF(l.source_id, ''), '(no source)') src, COUNT(DISTINCT v.lead_id) leads FROM {s.T('vicidial_log')} v "
        f"JOIN vicidial_list l ON l.lead_id = v.lead_id WHERE v.call_date >= %s AND v.call_date <= %s AND v.campaign_id IN ({_ph(s.camps)}){ls} "
        f"GROUP BY src", [s.begin, s.end, *s.camps, *lp])}
    ha, sales = set(R._human_answered(s.camps)), set(R._sale_statuses(s.camps))
    per = {}
    for r in rows:
        p = per.setdefault(r["src"], {"calls": 0, "ha": 0, "sales": 0, "sec": 0, "st": {}})
        c = int(r["n"])
        p["calls"] += c
        p["sec"] += int(r["sec"] or 0)
        p["ha"] += c if r["status"] in ha else 0
        p["sales"] += c if r["status"] in sales else 0
        p["st"][r["status"]] = p["st"].get(r["status"], 0) + c
    T = {k: sum(p[k] for p in per.values()) for k in ("calls", "ha", "sales", "sec")}
    tl = sum(leads.values())
    line = lambda p, ld: [n(p["calls"]), n(ld), n(p["ha"]), pct(p["ha"], p["calls"]), n(p["sales"]), pct(p["sales"], p["calls"]),
                          pct(p["sales"], p["ha"]), hms(avg(p["sec"], p["calls"], 0))]
    order = sorted(per, key=lambda k: (-per[k]["calls"], k))
    sts = sorted({x for p in per.values() for x in p["st"]}, key=lambda x: -sum(p["st"].get(x, 0) for p in per.values()))
    return [TB("LEAD SOURCE SUMMARY", ["SOURCE", "CALLS", "LEADS", "HUMAN ANSWERED", "ANSWER %", "SALES", "SALES / CALLS", "SALES / ANSWERED", "AVG LENGTH"],
               [[k, *line(per[k], leads.get(k, 0))] for k in order], ["TOTAL:", *line(T, tl)]),
            TB("STATUSES PER SOURCE", ["SOURCE", *sts], [[k, *[n(per[k]["st"].get(x, 0)) for x in sts]] for k in order],
               ["TOTAL:", *[n(sum(p["st"].get(x, 0) for p in per.values())) for x in sts]])], \
        {"calls": T["calls"], "sources": len(per), "sales": T["sales"]}


# --------------------------------------------------------------------------- pass
def rep_pass(s):
    ids = V._scope_lists(s)
    if not ids:
        return [NOTE("LISTS PASS", "No list in these campaigns.")], {"calls": 0}
    rows = _q(f"SELECT list_id, LEAST(GREATEST(called_count, 1), {PASSES}) p, status, COUNT(*) n FROM vicidial_log "
              f"WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, p, status", ids)
    leads = {str(r["list_id"]): int(r["n"]) for r in _q(f"SELECT list_id, COUNT(*) n FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id", ids)}
    camps = sorted({s.my_lists[i]["campaign_id"] for i in ids})
    ha, sales = set(R._human_answered(camps)), set(R._sale_statuses(camps))
    dnc = {r["status"] for r in _q("SELECT status FROM vicidial_statuses WHERE dnc='Y'")} | {"DNC", "DNCL", "DNCC"}
    dnc.discard("DUP")

    def agg(rr):
        g = {}
        for r in rr:
            x = g.setdefault(int(r["p"]), {"calls": 0, "ha": 0, "sales": 0, "dnc": 0})
            c = int(r["n"])
            x["calls"] += c
            x["ha"] += c if r["status"] in ha else 0
            x["sales"] += c if r["status"] in sales else 0
            x["dnc"] += c if r["status"] in dnc else 0
        return g

    label = lambda p: f"{p}{'st' if p == 1 else 'nd' if p == 2 else 'rd' if p == 3 else 'th'} pass" if p < PASSES else f"{PASSES}+ passes"
    line = lambda x: [n(x["calls"]), n(x["ha"]), pct(x["ha"], x["calls"]), n(x["sales"]), pct(x["sales"], x["ha"]), n(x["dnc"])]
    cols = ["PASS", "CALLS", "CONTACTS", "CONTACT %", "SALES", "CONVERSION %", "DNC"]

    def table(title, rr):
        g = agg(rr)
        T = {k: sum(x[k] for x in g.values()) for k in ("calls", "ha", "sales", "dnc")}
        return TB(title, cols, [[label(p), *line(g[p])] for p in sorted(g)], ["LIFE:", *line(T)]), T

    by_list = {i: [r for r in rows if str(r["list_id"]) == i] for i in ids}
    summary = []
    for i in ids:
        g = agg(by_list[i])
        summary.append([i, s.my_lists[i]["list_name"], s.my_lists[i]["campaign_id"], n(leads.get(i, 0)), n(sum(x["calls"] for x in g.values())),
                        label(max(g)) if g else "-", n(sum(x["sales"] for x in g.values()))])
    allt, T = table("ALL LISTS - RESULT OF EACH PASS", rows)
    out = [TB("LISTS", ["LIST", "NAME", "CAMPAIGN", "LEADS", "CALLS", "MOST PASSES", "SALES"], summary), allt]
    for i in ids:
        if by_list[i]:
            out.append(table(f"LIST {i} - {s.my_lists[i]['list_name']}", by_list[i])[0])
    return out, {"lists": len(ids), "calls": T["calls"], "sales": T["sales"]}


# --------------------------------------------------------------------------- pcr
def rep_pcr(s):
    cs, cp = s.camp_sql()
    us, up = s.user_sql()
    if not s.owner and us == " AND 1=0":
        return [NOTE("PERFORMANCE COMPARISON", "No user in your account.")], {"users": 0}
    days = (s.d_to - s.d_from).days + 1
    periods = [("DATES PICKED", s.d_from, s.d_to),
               (f"{days} DAY{'S' if days > 1 else ''} BEFORE", s.d_from - timedelta(days=days), s.d_from - timedelta(days=1)),
               ("LAST 7 DAYS", s.d_to - timedelta(days=6), s.d_to),
               ("LAST 30 DAYS", s.d_to - timedelta(days=29), s.d_to)]
    sales = set(R._sale_statuses(s.camps))
    data = []
    for _, a, b in periods:
        per = {}
        for r in _q(f"SELECT user, status, COUNT(*) n, SUM(talk_sec) talk, SUM(wait_sec) wait, SUM(dispo_sec) dispo FROM {s.T('vicidial_agent_log')} "
                    f"WHERE event_time >= %s AND event_time <= %s AND wait_sec<65000 AND talk_sec<65000 AND dispo_sec<65000{cs}{us} GROUP BY user, status",
                    [f"{a} 00:00:00", f"{b} 23:59:59", *cp, *up]):
            p = per.setdefault(r["user"], {"calls": 0, "sales": 0, "sec": 0})
            if r["status"]:
                p["calls"] += int(r["n"])
                p["sales"] += int(r["n"]) if r["status"] in sales else 0
            p["sec"] += int(r["talk"] or 0) + int(r["wait"] or 0) + int(r["dispo"] or 0)
        data.append(per)
    users = sorted({u for per in data for u in per}, key=lambda u: s.name(u))
    z = {"calls": 0, "sales": 0, "sec": 0}
    sph = lambda p: f"{p['sales'] / (p['sec'] / 3600.0):.2f}" if p["sec"] else "0.00"
    metrics = [("CALLS", lambda p: n(p["calls"])), ("SALES", lambda p: n(p["sales"])), ("SALES PER HOUR", sph),
               ("CONVERSION (SALES / CALLS)", lambda p: pct(p["sales"], p["calls"]))]
    tot = [{k: sum(p[k] for p in per.values()) for k in z} for per in data]
    out = [KV("PERIODS", [(name, f"{a} to {b}") for name, a, b in periods])]
    for title, f in metrics:
        out.append(TB(title, ["USER NAME", "ID", *[p[0] for p in periods]],
                      [[s.name(u), u, *[f(per.get(u, z)) for per in data]] for u in users], ["TOTALS", str(len(users)), *[f(t) for t in tot]]))
    return out, {"users": len(users), "calls": tot[0]["calls"], "sales": tot[0]["sales"]}


RUN = {"fc": rep_fc, "src": rep_src, "pass": rep_pass, "pcr": rep_pcr}
V.RUN.update(RUN)
for _id in RUN:
    V.REP[_id]["avail"] = None
