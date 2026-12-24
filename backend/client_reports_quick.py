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
    ("sales", "Sales", "Who made how many sales, and every sold phone number to download", ["dates", "camp", "lists", "ugroup"], "QUICK"),
    ("listres", "List results", "What each list gave you: sales, DNC, machines, bad numbers, not called yet", ["camp", "lists"], "QUICK"),
    ("salerec", "Sale recordings", "The recording of every sale, transfer / three-way leg included: play or download", ["dates", "camp", "lists", "phone"], "QUICK"),
    ("nums", "Download numbers", "Phone numbers by result, e.g. all answering machines or all sales, as a CSV file", ["dates", "camp", "lists", "results", "statuses"], "QUICK"),
]
QUICK_IDS = [x[0] for x in QUICK]

# plain results -> VICIdial statuses (VICIdial's default statuses; sale / DNC also take each campaign's own sale='Y' / dnc='Y' statuses)
AM = {"A", "AA", "AM", "AL", "AFAX"}
DISCO = {"DC", "ADC", "ADCT", "WN", "WRONG"}
NOANS = {"NA", "N", "B", "AB", "PDROP"}
NI = {"NI", "NP"}
CB = {"CALLBK", "CBHOLD", "CB"}
NOT_CALLED = {"NEW", ""}
DNC_MAX = 5000
PREVIEW = 5
# id, name, short list shown under the name
RESULTS = [("am", "Answering machine"), ("sale", "Sale"), ("dnc", "DNC"), ("dc", "Disconnected / wrong number"),
           ("ni", "Not interested"), ("cb", "Call back"), ("na", "No answer")]
RESULT_IDS = [x[0] for x in RESULTS]


def _sales_and_dnc(camps):
    sales = set(R._sale_statuses(camps))
    dnc = {r["status"] for r in _q("SELECT status FROM vicidial_statuses WHERE dnc='Y'")}
    if camps:
        dnc |= {r["status"] for r in _q(f"SELECT status FROM vicidial_campaign_statuses WHERE dnc='Y' AND campaign_id IN ({_ph(camps)})", camps)}
    dnc.discard("DUP")
    return sales, dnc | {"DNC", "DNCL", "DNCC"}


def result_statuses(camps):
    """{result id: sorted statuses}; a status counts once (sale, then DNC, then the rest)."""
    sales, dnc = _sales_and_dnc(camps)
    out = {"sale": sorted(sales), "dnc": sorted(dnc - sales)}
    taken = sales | dnc
    for k, sset in (("am", AM), ("dc", DISCO), ("ni", NI), ("cb", CB), ("na", NOANS)):
        out[k] = sorted(sset - taken)
    return out


def result_options(s):
    rs = result_statuses(sorted(s.my_camps))
    return {"results": [{"id": k, "name": nm, "statuses": rs[k]} for k, nm in RESULTS]}


def _when(d):
    return d.strftime("%d %b %Y %H:%M") if d else ""


def _who(s, ras):
    return lambda u: (f"{s.name(u)} ({u})" if s.name(u) != u else (f"Remote agent {u}" if u in ras else (u or "")))


def _remote_agents(s):
    return {x["user_start"] for x in _q(f"SELECT user_start FROM vicidial_remote_agents WHERE campaign_id IN ({_ph(s.camps)})", s.camps)} if s.camps else set()


def _own_lists(s):
    return [int(x) for x in s.lists] if s.lists else [int(k) for k, v in s.my_lists.items() if v["campaign_id"] in s.camps]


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


def _recs(rows):
    """The recordings of each sale row: the sale call, the first agent's leg before a transfer, the transfer / three-way leg."""
    leads = sorted({r["lead_id"] for r in rows if r["lead_id"]})
    recs = {}
    if leads:
        d0 = min(r["call_date"] for r in rows) - timedelta(hours=2)
        d1 = max(r["call_date"] for r in rows) + timedelta(hours=3)
        for x in _q(f"SELECT recording_id, lead_id, start_time, length_in_sec, user, vicidial_id, filename, location FROM recording_log "
                    f"WHERE lead_id IN ({_ph(leads)}) AND start_time >= %s AND start_time <= %s ORDER BY start_time", [*leads, d0, d1]):
            recs.setdefault(x["lead_id"], []).append(x)
    out = []
    for r in rows:
        t0, t1 = r["call_date"] - timedelta(hours=1), r["call_date"] + timedelta(seconds=int(r["length_in_sec"] or 0) + 1800)
        near = [x for x in recs.get(r["lead_id"], []) if t0 <= x["start_time"] <= t1]
        own_id = r["uniqueid"] or "-"
        before = [x for x in near if (x["vicidial_id"] or "") != own_id and x["start_time"] < r["call_date"]]
        mine = []
        for x in near:
            if (x["vicidial_id"] or "") == own_id:      # the sale call itself; a sale taken after a transfer is the transfer / three-way leg
                leg = "Transfer / three-way leg" if (r["leg"] == "in" and before) else "Sale call"
            else:
                leg = "First agent (before transfer)" if x in before else "Transfer / three-way leg"
            mine.append({"id": x["recording_id"], "leg": leg, "user": x["user"] or "", "length": hms(x["length_in_sec"]), "sec": int(x["length_in_sec"] or 0),
                         "start": x["start_time"].strftime("%H:%M:%S"), "file": M.recording_path(x["location"], x["filename"]) is not None})
        out.append(mine)
    return out


def _not_in_dnc(pairs):
    pairs = sorted(pairs)
    if not pairs:
        return 0
    have = set()
    for i in range(0, len(pairs), 500):
        chunk = pairs[i:i + 500]
        have |= {(r["phone_number"], r["campaign_id"]) for r in _q(
            "SELECT phone_number, campaign_id FROM vicidial_campaign_dnc WHERE " + " OR ".join(["(phone_number=%s AND campaign_id=%s)"] * len(chunk)),
            [x for p in chunk for x in p])}
    return sum(1 for p in pairs if p not in have)


def _calls_per_user(s):
    """Calls and talk time per user in the run: outbound calls they took and inbound calls on the client's own lists."""
    ls, lp = s.list_sql("list_id")
    us, up = s.user_sql("user") if (s.ugroups or s.user) else ("", [])
    per = {}
    for r in _q(f"SELECT user, COUNT(*) n, SUM(length_in_sec) sec FROM vicidial_log WHERE call_date >= %s AND call_date <= %s "
                f"AND campaign_id IN ({_ph(s.camps)}) AND user NOT IN ('VDAD', 'VDCL', ''){ls}{us} GROUP BY user", [s.begin, s.end, *s.camps, *lp, *up]):
        per[r["user"]] = [int(r["n"]), int(r["sec"] or 0)]
    igs, own = sorted(s._ingroups(s.camps)), _own_lists(s)
    if igs and own:
        for r in _q(f"SELECT user, COUNT(*) n, SUM(length_in_sec) sec FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s "
                    f"AND campaign_id IN ({_ph(igs)}) AND list_id IN ({_ph(own)}) AND user NOT IN ('VDAD', 'VDCL', ''){us} GROUP BY user",
                    [s.begin, s.end, *igs, *own, *up]):
            p = per.setdefault(r["user"], [0, 0])
            p[0] += int(r["n"])
            p[1] += int(r["sec"] or 0)
    return per


def _talked(s):
    """People who talked: human-answered outbound calls + answered inbound calls on the client's own lists."""
    ha = R._human_answered(s.camps)
    ls, lp = s.list_sql("list_id")
    n_out = int(V._one(f"SELECT COUNT(*) n FROM vicidial_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(s.camps)}) "
                       f"AND status IN ({_ph(ha)}){ls}", [s.begin, s.end, *s.camps, *ha, *lp]).get("n") or 0) if ha else 0
    igs, own, no = sorted(s._ingroups(s.camps)), _own_lists(s), list(V.ANSWERED_IN_NOT)
    n_in = int(V._one(f"SELECT COUNT(*) n FROM vicidial_closer_log WHERE call_date >= %s AND call_date <= %s AND campaign_id IN ({_ph(igs)}) "
                      f"AND list_id IN ({_ph(own)}) AND status NOT IN ({_ph(no)})", [s.begin, s.end, *igs, *own, *no]).get("n") or 0) if igs and own else 0
    return n_out + n_in


def CARDS(title, cards):
    """A summary: big number cards on the Quick report page; a key / value block in the CSV and the email."""
    sec = KV(title, [(k, f"{v}  ({note})" if note else v) for k, v, note in cards])
    sec["cards"] = [{"k": k, "v": str(v), "n": note} for k, v, note in cards]
    return sec


def PLAIN(sec, name, note="", **kw):
    """A table with a plain name, a note and the Quick report's own buttons (VICIdial's title stays for the CSV)."""
    sec.update({"name": name, "note": note, **kw})
    return sec


def rep_sales(s):
    rows = _sale_rows(s)
    total = len(rows)
    per = {}
    for r in rows:
        per[r["user"]] = per.get(r["user"], 0) + 1
    pairs = {(M.clean_phone(r["phone_number"] or ""), r["camp"]) for r in rows if r["phone_number"]}
    pairs = {p for p in pairs if p[0]}
    talked = _talked(s) if s.camps else 0
    who = _who(s, _remote_agents(s))
    calls = _calls_per_user(s) if s.camps else {}
    top = max(per.items(), key=lambda x: (x[1], x[0]), default=None)
    recs = _recs(rows) if rows else []
    best = lambda lst: [m for m in lst if m["file"]][-1:] or lst[-1:]   # the last leg (the three-way call) is the proof
    cards = [("Sales", n(total), f"out of {n(talked)} people who talked"), ("Sale rate", pct(total, talked), "sales / people who talked"),
             ("Top seller", who(top[0]) if top else "-", f"{n(top[1])} sales" if top else "no sales yet"),
             ("Not yet in DNC", n(_not_in_dnc(pairs)), "sold numbers")]
    by_user = TB("SALES PER USER / REMOTE AGENT", ["USER", "NAME", "SALES", "% OF SALES", "CALLS", "TALK TIME", "SALE RATE"],
                 [[u, who(u), n(c), pct(c, total), n(calls.get(u, [0, 0])[0]), hms(calls.get(u, [0, 0])[1]), pct(c, calls.get(u, [0, 0])[0])]
                  for u, c in sorted(per.items(), key=lambda x: (-x[1], x[0]))],
                 ["TOTAL:", "", n(total), "100.00%" if total else "0.00%", "", "", ""])
    every = TB("EVERY SALE", ["DATE", "PHONE NUMBER", "LIST", "CAMPAIGN", "USER", "STATUS", "INBOUND GROUP", "RECORDING"],
               [[r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["phone_number"], r["list_id"], r["camp"], who(r["user"]), r["status"], r["via"],
                 "yes" if any(m["file"] for m in recs[i]) else ""] for i, r in enumerate(rows)])
    every["rec_col"], every["recs"] = 7, [best(x) for x in recs]
    return [CARDS("SALES", cards),
            PLAIN(by_user, "Sales by user", "Users and remote agents", hide_cols=[0], plain_dl=True),
            PLAIN(every, f"Every sale ({n(total)})", "Phone numbers that ended in a sale", dnc_button=True, plain_dl=True,
                  dl_label="Download numbers (CSV)")], \
        {"sales": total, "users": len(per), "dnc_numbers": len(pairs), "talked": talked}


def rep_listres(s):
    lists = [s.my_lists[str(x)] for x in s.lists] if s.lists else [v for v in s.my_lists.values() if v["campaign_id"] in s.camps]
    if not lists:
        return [NOTE("LIST RESULTS", "No list in the campaigns picked.")], {"lists": 0, "leads": 0}
    ids = [int(x["list_id"]) for x in lists]
    rs = result_statuses(s.camps)
    of = {st: k for k, sts in rs.items() for st in sts}
    cnt = {}
    for r in _q(f"SELECT list_id, status, COUNT(*) n, SUM(called_count > 0) called FROM vicidial_list WHERE list_id IN ({_ph(ids)}) GROUP BY list_id, status", ids):
        cnt.setdefault(int(r["list_id"]), []).append((r["status"] or "", int(r["n"]), int(r["called"] or 0)))
    names = R._status_names(sorted(s.camps))
    keys = ["total", "called", "not", "sale", "dnc", "am", "dc", "na", "other"]

    def buckets(st_rows):
        b = dict.fromkeys(keys, 0)
        for st, c, called in st_rows:
            b["total"] += c
            b["called"] += called
            k = "not" if st in NOT_CALLED else of.get(st)
            b[k if k in b else "other"] += c
        return b

    cell = lambda b, k: f"{n(b[k])} ({pct(b[k], b['total'])})"
    cols = ["LIST", "NAME", "CAMPAIGN", "TOTAL LEADS", "CALLED", "NOT CALLED", "SALE", "DNC", "ANSWERING MACHINE", "DISCONNECTED / WRONG", "NO ANSWER", "OTHER"]
    rows, tot, per_list, best = [], dict.fromkeys(keys, 0), [], None
    for x in lists:
        lid = int(x["list_id"])
        b = buckets(cnt.get(lid, []))
        for k in tot:
            tot[k] += b[k]
        rate = b["sale"] / float(b["called"]) if b["called"] else -1
        if b["called"] and (best is None or rate > best[1]):
            best = (lid, rate)
        rows.append([lid, x["list_name"], x["campaign_id"], n(b["total"]), cell(b, "called"), cell(b, "not"),
                     *[cell(b, k) for k in ("sale", "dnc", "am", "dc", "na", "other")]])
        per_list.append(PLAIN(TB(f"LIST {lid} - {x['list_name']}", ["STATUS", "STATUS NAME", "LEADS", "% OF LIST"],
                                 [[st or "(none)", names.get(st, ""), n(c), pct(c, b["total"])] for st, c, _ in sorted(cnt.get(lid, []), key=lambda y: -y[1])],
                                 ["TOTAL:", "", n(b["total"]), "100.00%" if b["total"] else "0.00%"]),
                              f"List {lid} - {x['list_name']}", "Every lead status in this list", folded=True))
    cards = [("Lists", n(len(lists)), f"{n(tot['total'])} leads in all"),
             ("Best list", str(best[0]) if best else "-", f"{best[1] * 100:.1f}% sales of called" if best else "nothing called yet"),
             ("Bad numbers", n(tot["dc"]), "disconnected / wrong"), ("DNC", n(tot["dnc"]), "asked not to be called")]
    table = TB("LIST RESULTS (% OF THE LIST'S LEADS)", cols, rows, ["TOTAL:", "", "", n(tot["total"]), cell(tot, "called"), cell(tot, "not"),
                                                                     *[cell(tot, k) for k in ("sale", "dnc", "am", "dc", "na", "other")]])
    # a click on these counts downloads those numbers (Download numbers, any date, that list and result)
    PLAIN(table, "Results per list", "Count (% of the list's leads). Click a sale, DNC, machine or disconnected count to download those numbers.",
          num_links={"6": "sale", "7": "dnc", "8": "am", "9": "dc"}, list_col=0, plain_dl=True)
    return [CARDS("ALL LISTS PICKED", cards), table, *per_list], \
        {"lists": len(lists), "leads": tot["total"], "sales": tot["sale"], "dnc": tot["dnc"], "am": tot["am"], "dc": tot["dc"],
         "na": tot["na"], "not_called": tot["not"], "called": tot["called"]}


def rep_salerec(s):
    rows = _sale_rows(s)
    digits = re.sub(r"\D", "", s.q)
    if digits:
        rows = [r for r in rows if digits in (r["phone_number"] or "")]
    rows = rows[-V.VIEW_ROWS:] if len(rows) > V.VIEW_ROWS else rows
    links = _recs(rows) if rows else []
    who = _who(s, _remote_agents(s))
    table, n_rec, n_xfer, missing = [], 0, 0, 0
    for r, mine in zip(rows, links):
        n_rec += len(mine)
        n_xfer += sum(1 for m in mine if m["leg"].startswith("Transfer"))
        missing += not any(m["file"] for m in mine)
        first = next((m for m in mine if not m["leg"].startswith("Transfer")), None)
        xfer = next((m for m in mine if m["leg"].startswith("Transfer")), None)
        agent = first["user"] if first and xfer else (r["user"] if not xfer else "")
        length = sum(m["sec"] for m in mine)
        table.append([r["call_date"].strftime("%Y-%m-%d %H:%M:%S"), r["phone_number"], r["camp"], who(agent or r["user"]),
                      who(xfer["user"]) if xfer else "", hms(length) if mine else "",
                      "; ".join(f"{m['leg']} {m['length']} ({m['user']})" for m in mine) or "no recording"])
    sec = TB("SALE RECORDINGS", ["DATE", "PHONE NUMBER", "CAMPAIGN", "YOUR AGENT", "TRANSFERRED TO", "LENGTH", "RECORDINGS"], table)
    sec["rec_col"], sec["recs"] = 6, links
    PLAIN(sec, "Sale recordings", "The sale call and the three-way call with the licensed agent. Play or download each one.")
    with_rec = len(rows) - missing
    return [CARDS("SALES WITH RECORDINGS", [("Sales", n(len(rows)), f"with a recording: {n(with_rec)}"),
                                            ("Missing recordings", n(missing), "tell your account manager if not 0"),
                                            ("Transfer / three-way legs", n(n_xfer), f"{n(n_rec)} recordings in all")]), sec], \
        {"sales": len(rows), "recordings": n_rec, "xfer_legs": n_xfer, "missing": missing}


def _results_asked(s):
    want = V._split(s.raw.get("results"))
    bad = [x for x in want if x not in RESULT_IDS]
    if bad:
        raise HTTPException(status_code=400, detail="Unknown result.")
    return want


def rep_nums(s):
    want = _results_asked(s)
    if not s.camps:
        return [NOTE("NUMBERS", "No campaign picked.")], {"numbers": 0}
    ids = _own_lists(s)
    if not ids:
        return [NOTE("NUMBERS", "No list in the campaigns picked.")], {"numbers": 0}
    rs = result_statuses(s.camps)
    st = set(s.statuses)
    for k in want:
        st |= set(rs[k])
    if (want or s.statuses) and not st:
        return [NOTE("NUMBERS", "None of your statuses is in these results.")], {"numbers": 0}
    of = {x: dict(RESULTS)[k] for k, sts in rs.items() for x in sts}
    w, a = (f" AND status IN ({_ph(sorted(st))})", sorted(st)) if st else ("", [])
    anyday = (s.raw.get("anydate") or "").upper() in ("Y", "1")
    dw, da = ("", []) if anyday else (" AND last_local_call_time >= %s AND last_local_call_time <= %s", [s.begin, s.end])
    rows = _q(f"SELECT phone_number, first_name, last_name, status, list_id, last_local_call_time, called_count FROM vicidial_list "
              f"WHERE list_id IN ({_ph(ids)}){w}{dw} ORDER BY last_local_call_time DESC LIMIT 200000", [*ids, *a, *da])
    camp = {int(k): v["campaign_id"] for k, v in s.my_lists.items()}
    found = len(rows)
    picked = ", ".join(dict(RESULTS)[k] for k in want) or ("" if s.statuses else "every result")
    if s.statuses:
        picked = ", ".join(x for x in (picked, "statuses " + ", ".join(s.statuses)) if x)
    name = lambda r: " ".join(x for x in ((r["first_name"] or "")[:1] + "." if r["first_name"] else "", r["last_name"] or "") if x)
    sec = TB("NUMBERS", ["PHONE NUMBER", "NAME", "RESULT", "STATUS", "LIST", "CAMPAIGN", "LAST CALL", "CALLED"],
             [[r["phone_number"], name(r), of.get(r["status"], ""), r["status"], r["list_id"], camp.get(int(r["list_id"]), ""),
               r["last_local_call_time"].strftime("%Y-%m-%d %H:%M:%S") if r["last_local_call_time"] else "", r["called_count"]] for r in rows])
    PLAIN(sec, f"Preview (first {min(PREVIEW, found)} of {n(found)})", "Phone number, name, result, list and last call", preview=PREVIEW,
          plain_dl=True, dl_label=f"Download {n(found)} numbers (CSV)", dl_big=True)
    return [CARDS("NUMBERS FOUND", [("Numbers found", n(found), picked + ("" if anyday else (f", last called on {s.d_from}" if s.d_from == s.d_to else f", last called {s.d_from} to {s.d_to}")))]), sec], \
        {"numbers": found}


RUN = {"sales": rep_sales, "listres": rep_listres, "salerec": rep_salerec, "nums": rep_nums}
for _id, _name, _desc, _fields, _disp in QUICK:
    V.REP[_id] = {"id": _id, "name": _name, "file": "quick report", "desc": _desc, "subs": [], "fields": _fields, "avail": None, "group": "Quick reports",
                  "display": _disp}
V.RUN.update(RUN)
R.EXTRA_REPORT_IDS |= set(QUICK_IDS)
V.PLAIN_CSV |= {"nums"}
V.EXTRA_OPTIONS.append(result_options)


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
