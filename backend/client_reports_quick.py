"""Client Panel "Quick reports": the four reports clients ask for most, on top of the Reports page.

  sales    Sales: sales per user / remote agent, and every sale (date, phone, list, campaign, user, status)
  listres  List results: per list, total leads, called, not called, and counts + % for sale, DNC, answering
           machine, disconnected / wrong number, no answer (the list's current lead statuses)
  salerec  Sale recordings: every call with a sale status and its recordings, the transfer / three-way leg too
  nums     Download numbers: phone numbers of the leads with the statuses picked, called in the dates picked

They run through the same route, scope checks, CSV download and daily email as the VICIdial-style reports
(client_reports_vici: GET /api/client-reports/vici/{id}). Everything is read-only on VICIdial, except:

POST /api/client-reports/vici/sales/dnc    add the sold numbers of this run to each campaign's DNC list.
     The client presses a button and confirms; the body carries the count the client saw ("expect"), and the
     server refuses (409) if the sales changed in between. No automatic job.
"""
import re
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

import sys

M = sys.modules.get("backend.main") or sys.modules["main"]
R = sys.modules.get("backend.client_reports") or sys.modules["client_reports"]
V = sys.modules.get("backend.client_reports_vici") or sys.modules["client_reports_vici"]
_q, _ph, TB, KV, NOTE, n, pct, hms = V._q, V._ph, V.TB, V.KV, V.NOTE, V.n, V.pct, V.hms

# id, name, description, option fields, default display
QUICK = [
    ("sales", "Sales", "Sales per user and remote agent, and every sale with its phone number", ["dates", "camp", "lists", "ugroup"], "HTML"),
    ("listres", "List results", "Per list: sales, DNC, answering machines, wrong numbers, no answers, not called yet", ["camp", "lists"], "HTML"),
    ("salerec", "Sale recordings", "Listen to or download the recordings of every sale, transfer leg included", ["dates", "camp", "lists", "phone"], "HTML"),
    ("nums", "Download numbers", "Phone numbers of the leads with the results you pick, as a CSV file", ["dates", "camp", "lists", "statuses"], "HTML"),
]
QUICK_IDS = [x[0] for x in QUICK]

# list results: lead status -> column (VICIdial's default statuses; a campaign's own sale / DNC statuses count too)
AM = {"A", "AA", "AM", "AL", "AFAX", "AB"}
DISCO = {"DC", "ADC", "ADCT", "WN", "WRONG"}
NOANS = {"NA", "N", "B", "PDROP"}
NOT_CALLED = {"NEW", ""}
DNC_MAX = 5000


def _sales_and_dnc(camps):
    sales = set(R._sale_statuses(camps))
    dnc = {r["status"] for r in _q("SELECT status FROM vicidial_statuses WHERE dnc='Y'")}
    if camps:
        dnc |= {r["status"] for r in _q(f"SELECT status FROM vicidial_campaign_statuses WHERE dnc='Y' AND campaign_id IN ({_ph(camps)})", camps)}
    dnc.discard("DUP")
    return sales, dnc | {"DNC", "DNCL", "DNCC"}


def _sale_rows(s):
    """Every call with a sale status in the run: outbound (vicidial_log) and inbound / transfer legs (vicidial_closer_log)."""
    sales = sorted(_sales_and_dnc(s.camps)[0])
    if not sales or not s.camps:
        return []
    ls, lp = s.list_sql("list_id")
    us, up = s.user_sql("user") if (s.ugroups or s.user) else ("", [])
    out = _q(f"SELECT 'out' leg, uniqueid, lead_id, list_id, campaign_id, call_date, length_in_sec, phone_number, user, status FROM vicidial_log "
             f"WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(s.camps)}) AND status IN ({_ph(sales)}){ls}{us}",
             [s.begin, s.end, *s.camps, *sales, *lp, *up])
    igs = sorted(s._ingroups(s.camps))
    inn = []
    if igs:
        inn = _q(f"SELECT 'in' leg, uniqueid, lead_id, list_id, campaign_id ingroup, call_date, length_in_sec, phone_number, user, status "
                 f"FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(igs)}) AND status IN ({_ph(sales)}){ls}{us}",
                 [s.begin, s.end, *igs, *sales, *lp, *up])
    rows = []
    for r in out:
        rows.append({**r, "camp": r["campaign_id"], "via": ""})
    for r in inn:
        lst = s.my_lists.get(str(r["list_id"]))
        camp = lst["campaign_id"] if lst else None
        if camp not in s.camps:          # a lead of another client in a shared group: never shown
            continue
        rows.append({**r, "camp": camp, "via": r["ingroup"]})
    rows.sort(key=lambda r: r["call_date"])
    return rows


def rep_sales(s):
    rows = _sale_rows(s)
    per = {}
    for r in rows:
        per[r["user"]] = per.get(r["user"], 0) + 1
    total = len(rows)
    nums = {(r["phone_number"], r["camp"]) for r in rows if r["phone_number"]}
    ras = {x["user_start"] for x in _q(f"SELECT user_start FROM vicidial_remote_agents WHERE campaign_id IN ({_ph(s.camps)})", s.camps)} if s.camps else set()
    nm = lambda u: s.name(u) if s.name(u) != u else (f"Remote agent {u}" if u in ras else u)
    return [KV("SALES", [("Sales", n(total)), ("Users and remote agents with a sale", n(len(per))), ("Different phone numbers", n(len({p for p, _ in nums})))]),
            TB("SALES PER USER / REMOTE AGENT", ["USER", "NAME", "SALES", "% OF SALES"],
               [[u, nm(u), n(c), pct(c, total)] for u, c in sorted(per.items(), key=lambda x: (-x[1], x[0]))],
               ["TOTAL:", "", n(total), "100.00%" if total else "0.00%"]),
            TB("EVERY SALE", ["DATE", "PHONE NUMBER", "LIST", "CAMPAIGN", "USER", "STATUS", "INBOUND GROUP"],
               [[r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["phone_number"], r["list_id"], r["camp"], r["user"], r["status"], r["via"]] for r in rows])], \
        {"sales": total, "users": len(per), "dnc_numbers": len(nums)}


def rep_listres(s):
    lists = [s.my_lists[str(x)] for x in s.lists] if s.lists else [v for v in s.my_lists.values() if v["campaign_id"] in s.camps]
    if not lists:
        return [NOTE("LIST RESULTS", "No list in the campaigns picked.")], {"lists": 0, "leads": 0}
    ids = [int(x["list_id"]) for x in lists]
    sales, dnc = _sales_and_dnc(s.camps)
    cnt = {}
    for r in _q(f"SELECT list_id, status, COUNT(*) n, SUM(called_count > 0) called FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, status", ids):
        cnt.setdefault(int(r["list_id"]), []).append((r["status"] or "", int(r["n"]), int(r["called"] or 0)))
    names = R._status_names(sorted(s.camps))
    cols = ["LIST", "NAME", "CAMPAIGN", "TOTAL LEADS", "CALLED", "NOT CALLED", "SALE", "DNC", "ANSWERING MACHINE", "DISCONNECTED / WRONG", "NO ANSWER", "OTHER"]

    def buckets(st_rows):
        b = dict.fromkeys(["total", "called", "not", "sale", "dnc", "am", "dc", "na", "other"], 0)
        for st, c, called in st_rows:
            b["total"] += c
            b["called"] += called
            if st in NOT_CALLED:
                b["not"] += c
            elif st in sales:
                b["sale"] += c
            elif st in dnc:
                b["dnc"] += c
            elif st in AM:
                b["am"] += c
            elif st in DISCO:
                b["dc"] += c
            elif st in NOANS:
                b["na"] += c
            else:
                b["other"] += c
        return b

    def cells(b):
        t = b["total"]
        return [n(t), f"{n(b['called'])} ({pct(b['called'], t)})", f"{n(b['not'])} ({pct(b['not'], t)})"] + \
            [f"{n(b[k])} ({pct(b[k], t)})" for k in ("sale", "dnc", "am", "dc", "na", "other")]

    rows, tot = [], dict.fromkeys(["total", "called", "not", "sale", "dnc", "am", "dc", "na", "other"], 0)
    per_list = []
    for x in lists:
        lid = int(x["list_id"])
        b = buckets(cnt.get(lid, []))
        for k in tot:
            tot[k] += b[k]
        rows.append([lid, x["list_name"], x["campaign_id"], *cells(b)])
        per_list.append(TB(f"LIST {lid} - {x['list_name']}", ["STATUS", "STATUS NAME", "LEADS", "% OF LIST"],
                           [[st or "(none)", names.get(st, ""), n(c), pct(c, b["total"])] for st, c, _ in sorted(cnt.get(lid, []), key=lambda y: -y[1])],
                           ["TOTAL:", "", n(b["total"]), "100.00%" if b["total"] else "0.00%"]))
    return [KV("ALL LISTS PICKED", [("Lists", n(len(lists))), ("Leads", n(tot["total"])), ("Called", f"{n(tot['called'])} ({pct(tot['called'], tot['total'])})"),
                                    ("Sales", f"{n(tot['sale'])} ({pct(tot['sale'], tot['total'])})")]),
            TB("LIST RESULTS (% OF THE LIST'S LEADS)", cols, rows, ["TOTAL:", "", "", *cells(tot)]),
            *per_list], {"lists": len(lists), "leads": tot["total"], "sales": tot["sale"], "dnc": tot["dnc"], "am": tot["am"], "dc": tot["dc"],
                         "na": tot["na"], "not_called": tot["not"], "called": tot["called"]}


def rep_salerec(s):
    rows = _sale_rows(s)
    digits = re.sub(r"\D", "", s.q)
    if digits:
        rows = [r for r in rows if digits in (r["phone_number"] or "")]
    rows = rows[-V.VIEW_ROWS:] if len(rows) > V.VIEW_ROWS else rows
    leads = sorted({r["lead_id"] for r in rows if r["lead_id"]})
    recs = {}
    if leads:
        d0 = min(r["call_date"] for r in rows) - timedelta(hours=2)
        d1 = max(r["call_date"] for r in rows) + timedelta(hours=3)
        for x in _q(f"SELECT recording_id, lead_id, start_time, length_in_sec, user, vicidial_id, filename, location FROM recording_log "
                    f"WHERE lead_id IN ({_ph(leads)}) AND start_time >= %s AND start_time <= %s ORDER BY start_time", [*leads, d0, d1]):
            recs.setdefault(x["lead_id"], []).append(x)
    table, links, n_rec, n_xfer = [], [], 0, 0
    for r in rows:
        t0, t1 = r["call_date"] - timedelta(hours=1), r["call_date"] + timedelta(seconds=int(r["length_in_sec"] or 0) + 1800)
        near = [x for x in recs.get(r["lead_id"], []) if t0 <= x["start_time"] <= t1]
        own_id = r["uniqueid"] or "-"
        before = [x for x in near if (x["vicidial_id"] or "") != own_id and x["start_time"] < r["call_date"]]
        mine = []
        for x in near:
            own = (x["vicidial_id"] or "") == own_id
            if own:      # the sale call itself; a sale taken after a transfer is the transfer / three-way leg
                leg = "Transfer / three-way leg" if (r["leg"] == "in" and before) else "Sale call"
            else:
                leg = "First agent (before transfer)" if x in before else "Transfer / three-way leg"
            n_xfer += leg.startswith("Transfer")
            mine.append({"id": x["recording_id"], "leg": leg, "user": x["user"] or "", "length": hms(x["length_in_sec"]),
                         "start": x["start_time"].strftime("%H:%M:%S"), "file": M.recording_path(x["location"], x["filename"]) is not None})
        n_rec += len(mine)
        table.append([r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["phone_number"], r["camp"], r["user"], r["status"],
                      "; ".join(f"{m['leg']} {m['length']} ({m['user']})" for m in mine) or "no recording"])
        links.append(mine)
    sec = TB("SALE RECORDINGS", ["DATE", "PHONE NUMBER", "CAMPAIGN", "USER", "STATUS", "RECORDINGS"], table)
    sec["rec_col"], sec["recs"] = 5, links
    return [KV("SALES WITH RECORDINGS", [("Sales", n(len(rows))), ("Sales with a recording", n(sum(1 for x in links if x))), ("Recordings", n(n_rec)),
                                         ("Transfer / three-way legs", n(n_xfer))]), sec], {"sales": len(rows), "recordings": n_rec, "xfer_legs": n_xfer}


def rep_nums(s):
    if not s.camps:
        return [NOTE("NUMBERS", "No campaign picked.")], {"numbers": 0}
    ids = [int(x) for x in s.lists] if s.lists else [int(k) for k, v in s.my_lists.items() if v["campaign_id"] in s.camps]
    if not ids:
        return [NOTE("NUMBERS", "No list in the campaigns picked.")], {"numbers": 0}
    st = s.statuses
    w, a = "", []
    if st:
        w, a = f" AND status IN ({_ph(st)})", list(st)
    rows = _q(f"SELECT phone_number, status, list_id, last_local_call_time, called_count FROM vicidial_list WHERE list_id IN ({_ph(ids)}){w} "
              "AND last_local_call_time >= %s AND last_local_call_time <= %s ORDER BY last_local_call_time DESC LIMIT 200000",
              [*ids, *a, s.begin, s.end])
    camp = {int(k): v["campaign_id"] for k, v in s.my_lists.items()}
    return [TB("NUMBERS", ["PHONE NUMBER", "STATUS", "LIST", "CAMPAIGN", "LAST CALL", "CALLED"],
               [[r["phone_number"], r["status"], r["list_id"], camp.get(int(r["list_id"]), ""), r["last_local_call_time"].strftime("%Y-%m-%d %H:%M:%S")
                 if r["last_local_call_time"] else "", r["called_count"]] for r in rows])], {"numbers": len(rows)}


RUN = {"sales": rep_sales, "listres": rep_listres, "salerec": rep_salerec, "nums": rep_nums}
for _id, _name, _desc, _fields, _disp in QUICK:
    V.REP[_id] = {"id": _id, "name": _name, "file": "quick report", "desc": _desc, "subs": [], "fields": _fields, "avail": None, "group": "Quick reports",
                  "display": _disp}
V.RUN.update(RUN)
R.EXTRA_REPORT_IDS |= set(QUICK_IDS)
V.PLAIN_CSV |= {"nums"}


def options():
    return [{"id": i, "name": nm, "desc": d, "fields": f, "subs": [], "file": "quick report", "unavailable": None, "display": disp}
            for i, nm, d, f, disp in QUICK]


V.QUICK_MENU[:] = options()


# --------------------------------------------------------------------------- the only write: sold numbers -> campaign DNC
class DncFromSales(BaseModel):
    expect: int = -1


@V.router.post("/api/client-reports/vici/sales/dnc")
def sales_to_dnc(body: DncFromSales, request: Request, ctx: dict = Depends(M.require_ctx)):
    """Add this run's sold numbers to the DNC list of the campaign each sale is in. Scope checked like the report."""
    a = dict(request.query_params)
    s = V.Scope(ctx, "sales", a)
    pairs = sorted({(M.clean_phone(r["phone_number"] or ""), r["camp"]) for r in _sale_rows(s)})
    pairs = [(p, c) for p, c in pairs if p and c and M.can_see_campaign(ctx, c)]
    if body.expect != len(pairs):
        raise HTTPException(status_code=409, detail="The sales changed since you ran the report. Press Refresh and try again.")
    if not pairs:
        raise HTTPException(status_code=400, detail="There are no sold numbers to add.")
    if len(pairs) > DNC_MAX:
        raise HTTPException(status_code=400, detail=f"At most {DNC_MAX:,} numbers at a time. Pick fewer days.")
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            ph = " OR ".join(["(phone_number=%s AND campaign_id=%s)"] * len(pairs))
            cur.execute(f"SELECT phone_number, campaign_id FROM vicidial_campaign_dnc WHERE {ph}", [x for p in pairs for x in p])
            have = {(r["phone_number"], r["campaign_id"]) for r in cur.fetchall()}
            new = [p for p in pairs if p not in have]
            if new:
                cur.executemany("INSERT IGNORE INTO vicidial_campaign_dnc (phone_number, campaign_id) VALUES (%s,%s)", new)
                cur.executemany("INSERT INTO vicidial_dnc_log (phone_number, campaign_id, action, action_date, user) VALUES (%s,%s,'add',NOW(),%s)",
                                [(p, c, ctx["user"][:20]) for p, c in new])
    finally:
        conn.close()
    camps = sorted({c for _, c in new})
    M.log_change(ctx["user"], "dnc", "from_sales", ",".join(camps)[:255] or None,
                 new=f"{len(new)} numbers from sales {s.d_from}..{s.d_to}" + (f" ({len(pairs) - len(new)} already on DNC)" if len(pairs) > len(new) else ""),
                 request=request)
    return {"ok": True, "added": len(new), "already": len(pairs) - len(new), "campaigns": camps,
            "note": f"Added {len(new):,} numbers to Do Not Call" + (f"; {len(pairs) - len(new):,} were already on it." if len(pairs) > len(new) else ".")}
