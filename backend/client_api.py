"""Client Panel v1: the routes behind the simple client screens (Home, Campaign, Users,
Remote agents). Reuses main.py's auth, scoping (campaign_sql / can_see_campaign), change
log and VICIdial API helpers; nothing here bypasses them.

Day boundaries ("today") follow the dialer's clock, like VICIdial's own reports; times
sent to the browser are server-local and the browser shows them in the client's zone.
"""
import re
import secrets
import string
import sys
from datetime import datetime, timedelta, date, time as dtime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

M = sys.modules.get("backend.main") or sys.modules["main"]
router = APIRouter()
require_ctx = M.require_ctx

# statuses VICIdial counts as a transfer, and the live states of a user
XFER_STATUSES = ("XFER", "RAXFER")
LIVE_WORDS = {"INCALL": "call", "QUEUE": "call", "CLOSER": "call", "DISPO": "call",
              "READY": "ready", "PAUSED": "pause"}
STATUS_WORDS = {"dialing": "Dialing", "noleads": "Dialing · no leads left",
                "hours": "Waiting · outside calling hours", "off": "Off",
                "nobody": "On · nobody to take calls", "speed0": "On · dial speed is 0"}


def _ph(seq):
    return ",".join(["%s"] * len(seq))


def _today_bounds():
    d0 = datetime.combine(date.today(), dtime.min)
    return d0, d0 + timedelta(days=1)


def _iso(v):
    return v.isoformat(sep=" ") if isinstance(v, datetime) else v


def _ds_list(dial_statuses):
    return [s for s in (dial_statuses or "").split() if s and s != "-"]


def visible_campaigns(ctx, cur, campaign_id=None):
    """Campaign rows the user may see; clients never see archived ones."""
    cf, cp = M.campaign_sql(ctx, "campaign_id")
    extra, ep = ("", [])
    if campaign_id:
        extra, ep = " AND campaign_id=%s", [campaign_id]
    cur.execute("SELECT campaign_id, campaign_name, active, auto_dial_level, local_call_time, dial_statuses, "
                "campaign_allow_inbound, closer_campaigns, campaign_cid, campaign_description, dial_method "
                "FROM vicidial_campaigns WHERE 1=1" + cf + extra + " ORDER BY campaign_name", cp + ep)
    rows = cur.fetchall()
    if ctx["role"] != "owner":
        arch = M.archived_ids("campaign")
        rows = [r for r in rows if r["campaign_id"] not in arch]
    return rows


def _lists_of(cur, ctx, camp_ids):
    if not camp_ids:
        return []
    cur.execute("SELECT list_id, list_name, campaign_id, active, list_lastcalldate FROM vicidial_lists "
                f"WHERE campaign_id IN ({_ph(camp_ids)}) ORDER BY list_id", camp_ids)
    rows = cur.fetchall()
    if ctx["role"] != "owner":
        arch = M.archived_ids("list")
        rows = [r for r in rows if str(r["list_id"]) not in arch]
    return rows


def _lead_counts(cur, list_ids):
    """{list_id: {status: (not_called_since_reset, total)}}"""
    if not list_ids:
        return {}
    cur.execute("SELECT list_id, status, SUM(called_since_last_reset='N') AS fresh, COUNT(*) AS n FROM vicidial_list "
                f"WHERE list_id IN ({_ph(list_ids)}) GROUP BY list_id, status", list_ids)
    out = {}
    for r in cur.fetchall():
        out.setdefault(int(r["list_id"]), {})[r["status"]] = (int(r["fresh"] or 0), int(r["n"]))
    return out


def _left_in_list(counts, list_id, dial_statuses):
    ds = set(dial_statuses)
    return sum(f for st, (f, _) in counts.get(int(list_id), {}).items() if st in ds)


def _total_in_list(counts, list_id):
    return sum(n for _, n in counts.get(int(list_id), {}).values())


def _call_times(cur, ids):
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    cur.execute(f"SELECT * FROM vicidial_call_times WHERE call_time_id IN ({_ph(ids)})", ids)
    return {r["call_time_id"]: r for r in cur.fetchall()}


_DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]


def _window(ct, weekday_sun0):
    d = _DAYS[weekday_sun0]
    s, e = int(ct.get(f"ct_{d}_start") or 0), int(ct.get(f"ct_{d}_stop") or 0)
    if s > 0 or e > 0:          # VICIdial: a day with start/stop set overrides the default
        return s, e
    return int(ct.get("ct_default_start") or 0), int(ct.get("ct_default_stop") or 0)


def _inside(ct, offsets):
    """True if, for at least one lead time zone (GMT offset), local time is inside the call time.
    VICIdial compares the customer's local time with start <= now <= stop."""
    if not ct:
        return True
    utc = datetime.now(timezone.utc)
    if not offsets:
        offsets = [None]
    for off in offsets:
        if off is None:
            t = datetime.now(ZoneInfo(M.SERVER_TZ))
        else:
            t = utc + timedelta(hours=float(off))
        s, e = _window(ct, (t.weekday() + 1) % 7)
        hhmm = t.hour * 100 + t.minute
        if s <= hhmm <= e:
            return True
    return False


def _offsets(cur, list_ids):
    if not list_ids:
        return []
    cur.execute(f"SELECT DISTINCT gmt_offset_now FROM vicidial_list WHERE list_id IN ({_ph(list_ids)}) "
                "AND called_since_last_reset='N' LIMIT 40", list_ids)
    return [r["gmt_offset_now"] for r in cur.fetchall() if r["gmt_offset_now"] is not None]


def campaign_state(c, left, inside, takers=1):
    """The one status rule used everywhere (rule 3). "Dialing" only when calls can really go out:
    on, inside calling hours, dial speed above 0, someone (user or remote agent) to take the calls."""
    if c["active"] != "Y":
        return "off"
    if not inside:
        return "hours"
    if (M._to_float(c.get("auto_dial_level")) or 0) <= 0:
        return "speed0"
    if takers <= 0:
        return "nobody"
    if left <= 0:
        return "noleads"
    return "dialing"


def _ra_users(ra):
    try:
        start = int(ra["user_start"])
    except (TypeError, ValueError):
        return [str(ra["user_start"])]
    return [str(start + k) for k in range(max(1, int(ra["number_of_lines"] or 1)))]


def _campaign_bundle(ctx, campaign_id=None):
    """Everything Home and the Campaign page need, computed in a few grouped queries."""
    d0, d1 = _today_bounds()
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            camps = visible_campaigns(ctx, cur, campaign_id)
            ids = [c["campaign_id"] for c in camps]
            lists = _lists_of(cur, ctx, ids)
            counts = _lead_counts(cur, [l["list_id"] for l in lists])
            cts = _call_times(cur, [c["local_call_time"] for c in camps])
            stats, hopper, live, ras, first_call, outcomes = {}, {}, {}, [], {}, {}
            if ids:
                cur.execute("SELECT campaign_id, COUNT(*) calls, SUM(status IN (" + _ph(XFER_STATUSES) + ")) xfer, "
                            "MIN(call_date) first_call FROM vicidial_log WHERE call_date >= %s AND call_date < %s "
                            f"AND campaign_id IN ({_ph(ids)}) GROUP BY campaign_id", [*XFER_STATUSES, d0, d1, *ids])
                for r in cur.fetchall():
                    stats[r["campaign_id"]] = {"calls": int(r["calls"]), "xfer": int(r["xfer"] or 0)}
                    first_call[r["campaign_id"]] = r["first_call"]
                cur.execute("SELECT status, COUNT(*) n FROM vicidial_log WHERE call_date >= %s AND call_date < %s "
                            f"AND campaign_id IN ({_ph(ids)}) GROUP BY status ORDER BY n DESC", [d0, d1, *ids])
                outcomes = {r["status"]: int(r["n"]) for r in cur.fetchall()}
                cur.execute(f"SELECT campaign_id, COUNT(*) n FROM vicidial_hopper WHERE campaign_id IN ({_ph(ids)}) "
                            "GROUP BY campaign_id", ids)
                hopper = {r["campaign_id"]: int(r["n"]) for r in cur.fetchall()}
                cur.execute("SELECT user, status, campaign_id, last_state_change, extension FROM vicidial_live_agents "
                            f"WHERE campaign_id IN ({_ph(ids)})", ids)
                for r in cur.fetchall():
                    if (r["extension"] or "").startswith("R/"):
                        continue          # a remote agent line, not a person
                    live.setdefault(r["campaign_id"], []).append(r)
                cur.execute("SELECT remote_agent_id, user_start, number_of_lines, status, campaign_id, closer_campaigns "
                            f"FROM vicidial_remote_agents WHERE campaign_id IN ({_ph(ids)}) ORDER BY user_start", ids)
                ras = cur.fetchall()
            offsets = {}
            for c in camps:
                lids = [l["list_id"] for l in lists if l["campaign_id"] == c["campaign_id"] and l["active"] == "Y"]
                offsets[c["campaign_id"]] = _offsets(cur, lids) if c["active"] == "Y" else []
    finally:
        conn.close()
    now = datetime.now()
    out = []
    for c in camps:
        cid = c["campaign_id"]
        ds = _ds_list(c["dial_statuses"])
        my_lists = [l for l in lists if l["campaign_id"] == cid]
        left = sum(_left_in_list(counts, l["list_id"], ds) for l in my_lists if l["active"] == "Y")
        inside = _inside(cts.get(c["local_call_time"]), offsets.get(cid))
        st = stats.get(cid, {"calls": 0, "xfer": 0})
        my_ras = [r for r in ras if r["campaign_id"] == cid]
        on_ras = [r for r in my_ras if r["status"] == "ACTIVE"]
        state = campaign_state(c, left, inside, takers=len(live.get(cid, [])) + len(on_ras))
        # needs attention: dialing with no leads, or less than ~1 hour of leads at today's pace
        hours_running = max(0.25, (now - first_call[cid]).total_seconds() / 3600) if cid in first_call else None
        per_hour = st["calls"] / hours_running if hours_running else 0
        attention = None
        if state == "speed0":
            attention = "is on, but its dial speed is 0"
        elif state == "nobody":
            attention = "is on, but nobody is signed in and no remote agent is on"
        elif c["active"] == "Y":
            if left == 0:
                attention = "has no leads left"
            elif per_hour and left < per_hour:
                attention = "has about 1 hour of leads"
        out.append({
            "campaign_id": cid, "campaign_name": c["campaign_name"], "active": c["active"],
            "kind": "Inbound + outbound" if c["campaign_allow_inbound"] == "Y" else "Outbound",
            "state": state, "status": STATUS_WORDS[state],
            "calls_today": st["calls"], "transfers_today": st["xfer"],
            "users_signed_in": len(live.get(cid, [])),
            "remote_agents_on": len(on_ras), "remote_agent_lines": sum(int(r["number_of_lines"] or 0) for r in on_ras),
            "remote_agents": len(my_ras),
            "leads_left": left, "hopper": hopper.get(cid, 0), "attention": attention,
            "lists_on": sum(1 for l in my_lists if l["active"] == "Y"), "lists": len(my_lists),
            "dial_level": M._to_float(c["auto_dial_level"]), "call_time": c["local_call_time"],
            "calls_with": _calls_with(c),
            "_c": c, "_lists": my_lists, "_counts": counts, "_live": live.get(cid, []), "_ras": my_ras, "_ds": ds,
        })
    return out, outcomes


def _calls_with(c):
    d = (c.get("campaign_description") or "")
    m = re.search(r"Calls with: ([^.;]+)", d)
    return m.group(1).strip() if m else None


def _public(row):
    return {k: v for k, v in row.items() if not k.startswith("_")}


# --------------------------------------------------------------------------- Home
@router.get("/api/home")
def home(ctx: dict = Depends(require_ctx)):
    rows, outcomes = _campaign_bundle(ctx)
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            ids = [r["campaign_id"] for r in rows]
            signed = 0
            if ids:
                cur.execute("SELECT COUNT(DISTINCT user) n FROM vicidial_live_agents "
                            f"WHERE campaign_id IN ({_ph(ids)}) AND extension NOT LIKE 'R/%%'", ids)
                signed = int(cur.fetchone()["n"])
    finally:
        conn.close()
    attention = [{"campaign_id": r["campaign_id"], "campaign_name": r["campaign_name"], "text": r["attention"]}
                 for r in rows if r["attention"]]
    return {
        "tz": M.display_tz(ctx), "server_tz": M.SERVER_TZ, "day": date.today().isoformat(),
        "campaigns": [_public(r) for r in rows],
        "totals": {"campaigns": len(rows), "dialing": sum(1 for r in rows if r["state"] in ("dialing", "noleads")),
                   "calls_today": sum(r["calls_today"] for r in rows),
                   "transfers_today": sum(r["transfers_today"] for r in rows), "users_signed_in": signed},
        "outcomes_today": outcomes, "attention": attention,
    }


def _one(ctx, campaign_id):
    if not M.can_see_campaign(ctx, campaign_id):
        raise HTTPException(status_code=403, detail="This campaign is not part of your account.")
    rows, _ = _campaign_bundle(ctx, campaign_id)
    if not rows:
        raise HTTPException(status_code=404, detail="This campaign was not found.")
    return rows[0]


def _last_toggle(campaign_id):
    conn = M.get_conn(database=M.PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT changed_at, panel_user, new_value FROM change_log WHERE area='campaigns' AND action='toggle' "
                        "AND target=%s AND (source IS NULL OR source <> 'test') ORDER BY id DESC LIMIT 1", (campaign_id,))
            return cur.fetchone()
    finally:
        conn.close()


def _hour_buckets(cur, campaign_id, tz):
    d0, d1 = _today_bounds()
    cur.execute("SELECT call_date FROM vicidial_log WHERE campaign_id=%s AND call_date >= %s AND call_date < %s",
                (campaign_id, d0, d1))
    srv, disp = ZoneInfo(M.SERVER_TZ), ZoneInfo(tz)
    b = {}
    for r in cur.fetchall():
        h = r["call_date"].replace(tzinfo=srv).astimezone(disp)
        key = h.replace(minute=0, second=0, microsecond=0)
        b[key] = b.get(key, 0) + 1
    if not b:
        return []
    keys = sorted(b)
    out, k = [], keys[0]
    while k <= keys[-1]:
        out.append({"hour": k.strftime("%Y-%m-%d %H:00"), "label": k.strftime("%-I%p").lower().replace("m", ""),
                    "calls": b.get(k, 0)})
        k += timedelta(hours=1)
    return out[-24:]


# --------------------------------------------------------------------------- one campaign
@router.get("/api/campaigns/{campaign_id}/overview")
def campaign_overview(campaign_id: str, ctx: dict = Depends(require_ctx)):
    r = _one(ctx, campaign_id)
    d0, d1 = _today_bounds()
    tz = M.display_tz(ctx)
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            human = _human_answered(cur, campaign_id)
            cur.execute("SELECT COUNT(*) calls, SUM(status IN (" + _ph(human) + ")) talked, "
                        "SUM(status IN (" + _ph(XFER_STATUSES) + ")) xfer, SUM(status='CALLBK') cb, "
                        "SUM(status='DROP' AND (length_in_sec <= 6000 OR length_in_sec IS NULL)) drops "
                        "FROM vicidial_log WHERE campaign_id=%s AND call_date >= %s AND call_date < %s",
                        [*human, *XFER_STATUSES, campaign_id, d0, d1])
            t = cur.fetchone()
            hours = _hour_buckets(cur, campaign_id, tz)
            users = _users_rows(cur, ctx, campaign_id=campaign_id)
            calls_by_ra = _ra_calls_today(cur, r["_ras"])
    finally:
        conn.close()
    talked = int(t["talked"] or 0)
    drops = int(t["drops"] or 0)
    lt = _last_toggle(campaign_id)
    lists = [{"list_id": l["list_id"], "list_name": l["list_name"], "active": l["active"],
              "leads_left": _left_in_list(r["_counts"], l["list_id"], r["_ds"]),
              "total": _total_in_list(r["_counts"], l["list_id"])} for l in r["_lists"]]
    ras = [_ra_public(a, r["active"], calls_by_ra) for a in r["_ras"]]
    return {
        **_public(r), "tz": tz, "day": date.today().isoformat(),
        "since": ({"at": _iso(lt["changed_at"]), "value": lt["new_value"],
                   "by": _who_words({lt["panel_user"]}, ctx)[lt["panel_user"]]}
                  if lt else None),
        "caller_id": r["_c"].get("campaign_cid"),
        "tiles": {"calls": int(t["calls"] or 0), "talked": talked, "transfers": int(t["xfer"] or 0),
                  "callbacks": int(t["cb"] or 0), "drop_pct": round(drops * 100.0 / talked, 1) if talked else 0.0,
                  "drops": drops, "hopper": r["hopper"]},
        "hours": hours, "lists": lists, "remote_agents": ras, "users": users,
    }


def _human_answered(cur, campaign_id=None):
    cur.execute("SELECT status FROM vicidial_statuses WHERE human_answered='Y'")
    s = {x["status"] for x in cur.fetchall()}
    if campaign_id:
        cur.execute("SELECT status FROM vicidial_campaign_statuses WHERE human_answered='Y' AND campaign_id=%s", (campaign_id,))
        s |= {x["status"] for x in cur.fetchall()}
    return sorted(s) or ["SALE"]


@router.get("/api/campaigns/{campaign_id}/preflight")
def campaign_preflight(campaign_id: str, ctx: dict = Depends(require_ctx)):
    r = _one(ctx, campaign_id)
    lists_on = r["lists_on"]
    users_in = r["users_signed_in"]
    ras_on = r["remote_agents_on"]
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            ct = _call_times(cur, [r["call_time"]]).get(r["call_time"])
            lids = [l["list_id"] for l in r["_lists"] if l["active"] == "Y"]
            inside = _inside(ct, _offsets(cur, lids))
            cur.execute("SELECT COUNT(*) n FROM vicidial_log WHERE campaign_id=%s AND call_date >= NOW() - INTERVAL 1 HOUR",
                        (campaign_id,))
            last_hour = int(cur.fetchone()["n"])
    finally:
        conn.close()
    left = r["leads_left"]
    checks = []

    def add(ok, text, level=None):
        checks.append({"ok": ok, "level": level or ("ok" if ok else "warn"), "text": text})

    add(lists_on > 0, f"{lists_on} list{'s' if lists_on != 1 else ''} {'is' if lists_on == 1 else 'are'} on" if lists_on
        else "No list is on. Turn a list on in Leads.", None if lists_on else "stop")
    add(left > 0, f"{left:,} leads ready to call" if left else "No leads left to call. Add leads or call a list again.",
        None if left else "stop")
    who = []
    if users_in:
        who.append(f"{users_in} user{'s' if users_in != 1 else ''} signed in")
    if ras_on:
        who.append(f"{ras_on} remote agent{'s' if ras_on != 1 else ''} on")
    add(bool(who), ", ".join(who) if who else "Nobody to take the calls yet: no user is signed in and no remote agent is on.")
    add(inside, "Inside calling hours" if inside else "Outside calling hours now: calls start when the hours open.")
    if left and last_hour:
        hrs = left / last_hour
        add(hrs >= 1, f"Leads will last about {hrs:.0f} hours at the last hour's pace" if hrs >= 1
            else "Leads will run out in less than 1 hour")
    stop = [c for c in checks if c["level"] == "stop"]
    return {"campaign_id": campaign_id, "checks": checks, "can_start": not stop,
            "refused": "Starting would dial nothing: " + " ".join(c["text"] for c in stop) if stop else None}


@router.get("/api/campaigns/{campaign_id}/changes")
def campaign_changes(campaign_id: str, ctx: dict = Depends(require_ctx), limit: int = 200):
    """History tab: what changed on the campaign, its lists and remote agents, in plain sentences.
    Changes made by the automated test suites (source='test') and security events are left out."""
    r = _one(ctx, campaign_id)
    targets = [campaign_id] + [f"list={l['list_id']}" for l in r["_lists"]] + [f"bot={a['user_start']}" for a in r["_ras"]]
    conn = M.get_conn(database=M.PANEL_DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT changed_at, panel_user, area, action, target, old_value, new_value FROM change_log "
                        f"WHERE area NOT IN ('security','reports') AND (source IS NULL OR source <> 'test') "
                        f"AND (target IN ({_ph(targets)}) OR (area='lists' AND action='move' AND new_value=%s)) "
                        "ORDER BY id DESC LIMIT %s", (*targets, campaign_id, max(1, min(int(limit), 500))))
            rows = cur.fetchall()
    finally:
        conn.close()
    words = _who_words({x["panel_user"] for x in rows}, ctx)
    out = []
    for x in rows:
        who = words[x["panel_user"]]
        what = _change_words(x, campaign_id)
        if what:
            out.append({"at": _iso(x["changed_at"]), "who": who, "what": what, "text": f"{who} {what}"})
    return out


def _who_words(users, ctx):
    """How History and the campaign header name a person: You, Account manager (owners, for clients), or the full name."""
    owner_users = _owner_users()
    names = _full_names(set(users) - owner_users)
    out = {}
    for u in users:
        if u == ctx["user"]:
            out[u] = "You"
        elif u in owner_users and ctx["role"] != "owner":
            out[u] = "Account manager"
        else:
            out[u] = names.get(u) or u
    return out


def _full_names(users):
    users = sorted(u for u in users if u)
    if not users:
        return {}
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT user, full_name FROM vicidial_users WHERE user IN ({_ph(users)})", users)
            return {r["user"]: (r["full_name"] or "").strip() for r in cur.fetchall()}
    finally:
        conn.close()


def _owner_users():
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user FROM vicidial_users WHERE user_level >= 9")
            return {r["user"] for r in cur.fetchall()}
    finally:
        conn.close()


def _v(v):
    """A value for a sentence: never 'None'."""
    return "" if v is None or str(v).strip() in ("", "None", "NULL") else str(v).strip()


_RA_WORDS = {"ACTIVE": "on", "INACTIVE": "off"}


def _change_words(x, cid):
    """One plain sentence (without the person) for a change-log row; '' if it should not be shown."""
    area, a, t = x["area"], x["action"], x["target"] or ""
    o, n = _v(x["old_value"]), _v(x["new_value"])
    lid = re.sub(r"\D", "", t) if t.startswith("list") else ""
    bot = t.split("=", 1)[1] if t.startswith("bot=") else ""
    if area == "campaigns":
        if a == "toggle":
            return "started dialing" if n == "Y" else "stopped dialing"
        if a in ("dial_level", "dial-level"):
            return f"changed the dial speed from {o} to {n}" if o else f"set the dial speed to {n}"
        if a in ("create_from_template", "create"):
            m = re.search(r"from=T?(\w+)", o)
            return "made this campaign" + (f" from template {m.group(1)}" if m else "") + " (off)"
        if a == "copy":
            return "made this campaign as a copy" + (f" of {o.split('=', 1)[1]}" if o.startswith("from=") else "") + " (off)"
        if a == "script":
            return f"set the script to {n}" if n else "removed the script"
        if a == "settings":
            return "changed which call results are dialed again" if "dial_statuses" in (o + n) else "changed the campaign settings"
    if area == "archive" and a == "campaign":
        return "archived this campaign (it is off and hidden)"
    if area == "archive" and a == "list":
        return f"archived list {t}"
    if area == "lists":
        if a in ("toggle", "active"):
            return ("turned on" if n == "Y" else "turned off") + f" list {lid}"
        if a == "reset":
            m = re.match(r"(\d+)", n)
            return f"made list {lid} ready to call again" + (f" ({int(m.group(1)):,} leads)" if m else "")
        if a == "move":
            if n == cid:
                return f"moved list {lid} to this campaign"
            return f"moved list {lid} to campaign {n}" if n else f"moved list {lid}"
        if a == "create":
            return f"made list {lid} (off)"
        if a == "copy":
            return f"made list {lid} as a copy" + (f" of list {o.split('=', 1)[1]}" if o.startswith("from=") else "") + " (no leads, off)"
    if area == "leads":
        if a in ("import", "upload"):
            m = re.search(r"added=(\d+)", n) or re.match(r"(\d+)", n)
            return f"uploaded {int(m.group(1)):,} leads to list {lid}" if m else f"uploaded leads to list {lid}"
        if a == "add_one":
            return f"added one lead to list {lid}"
        return ""
    if area == "remote_agents":
        if a == "status":
            return f"turned remote agent {bot} {_RA_WORDS.get(n, n.lower())}"
        if a == "lines":
            return f"changed remote agent {bot} from {o} to {n} lines" if o else f"set remote agent {bot} to {n} lines"
    if area == "redial" and a == "set":
        return "changed how often the same number is called again"
    if area == "dnc":
        if a == "from_sales":
            m = re.match(r"(\d+)", n)
            return f"added {int(m.group(1)):,} sold numbers to Do Not Call" if m else "added sold numbers to Do Not Call"
        if a == "upload":
            return "uploaded numbers to Do Not Call"
        return "added a number to Do Not Call" if a == "add" else "removed a number from Do Not Call"
    if area == "owner":
        return {"campaign_settings": "changed what you may change on this campaign (dial speed range, lock)",
                "lock_dial_statuses": "locked which call results are dialed again",
                "redial_limits": "changed the limits for calling a number again",
                "template_create": "made a template from this campaign"}.get(a, "")
    if area == "pause_codes":
        return {"add": "added a break reason", "edit": "changed a break reason", "delete": "removed a break reason"}.get(a, "")
    return ""


# --------------------------------------------------------------------------- lists
@router.get("/api/lists/table")
def lists_table(ctx: dict = Depends(require_ctx)):
    """Leads screen: every list of the client's campaigns with leads left (same rule as Home)."""
    rows, _ = _campaign_bundle(ctx)
    out = []
    for r in rows:
        for l in r["_lists"]:
            lcd = l.get("list_lastcalldate")
            out.append({"list_id": l["list_id"], "list_name": l["list_name"], "active": l["active"],
                        "campaign_id": r["campaign_id"], "campaign_name": r["campaign_name"], "campaign_active": r["active"],
                        "leads_left": _left_in_list(r["_counts"], l["list_id"], r["_ds"]),
                        "total": _total_in_list(r["_counts"], l["list_id"]),
                        "last_call": _iso(lcd) if isinstance(lcd, datetime) and lcd.year > 2000 else None})
    out.sort(key=lambda x: x["list_id"])
    return {"lists": out, "campaigns": [{"campaign_id": r["campaign_id"], "campaign_name": r["campaign_name"]} for r in rows]}


# --------------------------------------------------------------------------- users
def _users_rows(cur, ctx, campaign_id=None):
    d0, d1 = _today_bounds()
    grp_sql, gp = ("", [])
    if ctx["role"] != "owner":
        grp_sql, gp = " AND user_group=%s", [ctx["user_group"]]
    cur.execute("SELECT user, full_name, user_level, user_group, active FROM vicidial_users "
                f"WHERE user_level < %s{grp_sql} ORDER BY user", [M.CLIENT_MIN_LEVEL, *gp])
    users = [u for u in cur.fetchall() if not M.is_protected_user(u)]
    names = [u["user"] for u in users]
    if not names:
        return []
    cur.execute("SELECT user, status, campaign_id, last_state_change, pause_code FROM vicidial_live_agents "
                f"WHERE user IN ({_ph(names)})", names)
    live = {r["user"]: r for r in cur.fetchall()}
    cur.execute("SELECT user, SUM(lead_id > 0) calls, SUM(talk_sec) talk, "
                "SUBSTRING_INDEX(GROUP_CONCAT(campaign_id ORDER BY event_time DESC), ',', 1) last_camp "
                f"FROM vicidial_agent_log WHERE event_time >= %s AND event_time < %s AND user IN ({_ph(names)}) "
                "AND talk_sec < 65000 GROUP BY user", [d0, d1, *names])
    today = {r["user"]: r for r in cur.fetchall()}
    cur.execute("SELECT campaign_id, campaign_name FROM vicidial_campaigns")
    cname = {r["campaign_id"]: r["campaign_name"] for r in cur.fetchall()}
    out = []
    for u in users:
        lv, td = live.get(u["user"]), today.get(u["user"], {})
        camp = (lv or {}).get("campaign_id") or td.get("last_camp")
        if campaign_id and camp != campaign_id:
            continue
        if camp and not M.can_see_campaign(ctx, camp):
            camp = None
        state = "turned_off" if u["active"] != "Y" else (LIVE_WORDS.get(lv["status"], "ready") if lv else "off")
        talk = int(td.get("talk") or 0)
        out.append({"user": u["user"], "full_name": u["full_name"], "active": u["active"], "state": state,
                    "since": _iso(lv["last_state_change"]) if lv else None,
                    "pause_code": (lv or {}).get("pause_code") or None,
                    "campaign_id": camp, "campaign_name": cname.get(camp) if camp else None,
                    "calls_today": int(td.get("calls") or 0), "talk_sec_today": talk})
    return out


@router.get("/api/users/live")
def users_live(ctx: dict = Depends(require_ctx)):
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            rows = _users_rows(cur, ctx)
            nxt = _next_user_id(cur, ctx)
    finally:
        conn.close()
    grp = ctx["user_group"]
    limit = None if ctx["role"] == "owner" else M.get_group_limit(grp)
    used = None if ctx["role"] == "owner" else M.count_agents_in_group(grp)
    return {"users": rows, "next_user_id": nxt, "max_users": limit, "users_used": used}


def _next_user_id(cur, ctx):
    gp = [] if ctx["role"] == "owner" else [ctx["user_group"]]
    cur.execute("SELECT user FROM vicidial_users" + ("" if ctx["role"] == "owner" else " WHERE user_group=%s"), gp)
    ids = [r["user"] for r in cur.fetchall() if re.fullmatch(r"\d{3,9}", r["user"] or "")]
    if ids:                       # the client's own numbering, keeping its width (e.g. 0042 -> 0043)
        top = max(ids, key=int)
        n, width = int(top) + 1, len(top)
    else:                         # no numeric users yet: the next number after every numeric agent ID on the dialer
        cur.execute("SELECT user FROM vicidial_users WHERE user REGEXP '^[0-9]{3,6}$' AND user_level < 7")
        allnum = [int(r["user"]) for r in cur.fetchall()]
        n, width = (max(allnum) + 1 if allnum else 8101), 0
    for _ in range(500):
        cand = str(n).zfill(width)
        cur.execute("SELECT 1 FROM vicidial_users WHERE user=%s", (cand,))
        if not cur.fetchone():
            return cand
        n += 1
    return None


def _one_time_password():
    alphabet = string.ascii_letters + string.digits
    while True:
        p = "".join(secrets.choice(alphabet) for _ in range(12))
        if any(c.isdigit() for c in p) and any(c.isalpha() for c in p):
            return p


class QuickUserIn(BaseModel):
    user: str
    full_name: str


@router.post("/api/users/quick-add")
def users_quick_add(body: QuickUserIn, request: Request, ctx: dict = Depends(require_ctx)):
    """Add a level-1 user with a one-time password made by the server (shown once, never stored by the panel)."""
    pw = _one_time_password()
    res = M.add_user(M.UserIn(user=body.user.strip(), password=pw, full_name=body.full_name), request, ctx)
    return {**res, "one_time_password": pw,
            "note": "Shown once. Give it to the user; they sign in to the agent screen with it."}


@router.post("/api/users/{username}/one-time-password")
def users_new_password(username: str, request: Request, ctx: dict = Depends(require_ctx)):
    pw = _one_time_password()
    M.reset_password(username, M.PassIn(password=pw), request, ctx)
    M.set_force_pw_change(username, True)
    return {"ok": True, "user": username, "one_time_password": pw, "note": "Shown once. Give it to the user."}


# --------------------------------------------------------------------------- remote agents
def _ra_calls_today(cur, ras):
    users = [u for a in ras for u in _ra_users(a)]
    if not users:
        return {}
    d0, d1 = _today_bounds()
    cur.execute("SELECT user, COUNT(*) n FROM (SELECT user FROM vicidial_log WHERE call_date >= %s AND call_date < %s "
                f"AND user IN ({_ph(users)}) UNION ALL SELECT user FROM vicidial_closer_log WHERE call_date >= %s "
                f"AND call_date < %s AND user IN ({_ph(users)})) t GROUP BY user", [d0, d1, *users, d0, d1, *users])
    return {r["user"]: int(r["n"]) for r in cur.fetchall()}


def _ra_public(a, camp_active, calls_by_user):
    on = a["status"] == "ACTIVE"
    state = "off" if not on else ("on" if camp_active == "Y" else "idle")
    ig = [x for x in (a.get("closer_campaigns") or "").split() if x and x != "-"]
    return {"id": a["remote_agent_id"], "user": a["user_start"], "lines": int(a["number_of_lines"] or 0),
            "status": a["status"], "campaign_id": a["campaign_id"], "in_groups": ig,
            "state": state, "state_words": {"on": "Taking calls", "idle": "On · campaign off", "off": "Off"}[state],
            "calls_today": sum(calls_by_user.get(u, 0) for u in _ra_users(a))}


@router.get("/api/remote_agents/table")
def remote_agents_table(ctx: dict = Depends(require_ctx)):
    base = M.remote_agents(ctx)
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cf, cp = M.campaign_sql(ctx, "campaign_id")
            cur.execute("SELECT remote_agent_id, user_start, number_of_lines, status, campaign_id, closer_campaigns "
                        "FROM vicidial_remote_agents WHERE 1=1" + cf + " ORDER BY user_start", cp)
            ras = cur.fetchall()
            camps = list({a["campaign_id"] for a in ras if a["campaign_id"]})
            active = {}
            if camps:
                cur.execute(f"SELECT campaign_id, active, campaign_name FROM vicidial_campaigns WHERE campaign_id IN ({_ph(camps)})", camps)
                active = {r["campaign_id"]: r for r in cur.fetchall()}
            calls = _ra_calls_today(cur, ras)
            all_users = [u for a in ras for u in _ra_users(a)]
            busy = {}
            if all_users:
                cur.execute("SELECT user FROM vicidial_live_agents WHERE status='INCALL' "
                            f"AND user IN ({_ph(all_users)})", all_users)
                busy = {r["user"] for r in cur.fetchall()}
    finally:
        conn.close()
    rows = []
    for a in ras:
        p = _ra_public(a, (active.get(a["campaign_id"]) or {}).get("active"), calls)
        p["campaign_name"] = (active.get(a["campaign_id"]) or {}).get("campaign_name", a["campaign_id"])
        users = _ra_users(a)
        p["user_ids"] = f"{users[0]}–{users[-1]}" if len(users) > 1 else users[0]
        p["busy"] = sum(1 for u in users if u in busy) if a["status"] == "ACTIVE" else 0
        rows.append(p)
    used = sum(r["lines"] for r in rows if r["status"] == "ACTIVE")
    return {"remote_agents": rows, "lines_used": used, "max_lines": base["max_bot_lines"],
            "busy_now": sum(r["busy"] for r in rows), "calls_today": sum(r["calls_today"] for r in rows),
            "can_toggle": base["can_toggle"], "can_change_lines": base["can_change_lines"], "note": base["note"]}


# --------------------------------------------------------------------------- new campaign helpers
@router.get("/api/campaigns/new/options")
def new_campaign_options(name: str = "", ctx: dict = Depends(require_ctx)):
    """What the New campaign wizard may offer: allowed templates, calling hours, dial range, suggested ID."""
    tpls = [t for t in M.templates_all() if not t["archived"]]
    if ctx["role"] != "owner":
        allowed = M.client_limits(ctx["user_group"])["allowed_templates"]
        tpls = [t for t in tpls if t["template_id"] in allowed]
    conn = M.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT call_time_id, call_time_name, ct_default_start, ct_default_stop FROM vicidial_call_times "
                        "WHERE call_time_id IN ('9am-9pm', '24hours', '9am-5pm', '12pm-9pm') ORDER BY ct_default_start DESC")
            cts = cur.fetchall()
    finally:
        conn.close()
    hours = [{"id": c["call_time_id"], "label": _ct_label(c)} for c in cts]
    lim = None if ctx["role"] == "owner" else M.client_limits(ctx["user_group"])
    used = None if ctx["role"] == "owner" else M._count_client_campaigns(ctx["user_group"])
    sets = M.all_campaign_settings()

    def rng(t):
        st = sets.get(M._tpl_campaign_id(t["template_id"])) or sets.get(t.get("source_campaign_id") or "") or {}
        return {"dial_min": st.get("dial_min"), "dial_max": st.get("dial_max")}
    return {"templates": [{"template_id": t["template_id"], "name": t["name"], "notes": t.get("notes"), **rng(t)} for t in tpls],
            "calling_hours": hours, "suggested_id": suggest_campaign_id(name) if name.strip() else None,
            "max_campaigns": lim["max_campaigns"] if lim else None, "campaigns_used": used}


def _ct_label(c):
    s, e = int(c["ct_default_start"] or 0), int(c["ct_default_stop"] or 0)
    if s == 0 and e >= 2400:
        return "All day"

    def h(v):
        hh = v // 100
        return f"{(hh % 12) or 12} {'AM' if hh < 12 else 'PM'}"
    return f"{h(s)} – {h(e)}, customer's local time"


def suggest_campaign_id(name):
    base = re.sub(r"[^A-Z0-9]", "", (name or "").upper())
    words = re.findall(r"[A-Z0-9]+", (name or "").upper())
    if len(base) > 8 and len(words) > 1:
        base = (words[0][:5] + "".join(w[:3] for w in words[1:]))
    base = base[:8] or "CAMP"
    if len(base) < 2:
        base = (base + "CAMP")[:4]
    if not M._campaign_exists(base):
        return base
    for n in range(2, 1000):
        cid = base[:8 - len(str(n))] + str(n)
        if not M._campaign_exists(cid):
            return cid
    raise HTTPException(status_code=409, detail="No free campaign ID for this name. Try another name.")
