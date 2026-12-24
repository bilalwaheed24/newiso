#!/usr/bin/env python3
"""Client Panel v1 browser checks, in a separate throw-away Chrome profile (never the user's Chrome).
Usage: client_ui_check.py [user] [--mobile] [--shots DIR]
For each of the 6 screens: loads it, checks no JS error and no sideways scroll, then opens every
kind of confirm dialog and presses Cancel (nothing is changed), and tries the 25-row pager.
The session token is short-lived and the profile is deleted at the end."""
import os, re, subprocess, sys, tempfile
from playwright.sync_api import sync_playwright

user = next((a for a in sys.argv[1:] if not a.startswith("--") and not os.path.isdir(a)), "zz_demo")
mobile = "--mobile" in sys.argv
shots = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
tok = subprocess.run([os.path.expanduser("~/server1-work/ui_token.sh"), user], capture_output=True, text=True).stdout.strip()
assert tok, "no token"
res, errs = [], []
GUARD = "ssh -o BatchMode=yes root@95.217.114.112 'cd /opt/client-panel/tests && python3.11 panel_api_test_lib.py {} /root/idrak-test/ui_guard.json'"
subprocess.run(GUARD.format("--save"), shell=True, check=True)


def ok(name, cond, info=""):
    res.append((name, bool(cond), info))


with sync_playwright() as p, tempfile.TemporaryDirectory() as prof:
    ctx = p.chromium.launch_persistent_context(prof, channel="chrome", headless=True,
                                               viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900},
                                               is_mobile=mobile, has_touch=mobile)
    ctx.add_cookies([{"name": "panel_token", "value": tok, "domain": "localhost", "path": "/"}])
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
    pg.goto("http://localhost:18080/", wait_until="commit", timeout=180000)
    pg.wait_for_selector(".cp", timeout=60000)
    menu = ".cp-tabbar button" if mobile else ".cp-nav nav button"
    names = [b.inner_text().strip() for b in pg.query_selector_all(menu)]
    ok("menu has the 6 client items", len(names) == 6, ", ".join(names))
    if mobile:
        ok("mobile tabs use the design names", names == ["Home", "Campaigns", "Leads", "Users", "Remote", "Reports"], names)
    ok("owner/old items hidden", not any(x in " ".join(names) for x in ("Inbound", "DNC", "Scripts", "Pause", "Real-time", "Owner")))
    ok("times shown once", pg.locator("text=/Times in/").count() >= 1)
    ok("sidebar shows the client's time zone (PKT)", pg.locator("text=/Times in PKT/").count() >= 1)

    def wide():
        return pg.evaluate("document.documentElement.scrollWidth - window.innerWidth")

    def shot(n):
        if shots:
            pg.screenshot(path=f"{shots}/{'m' if mobile else 'd'}-{n}.png", full_page=True)

    def cancel_dialog(label):
        pg.wait_for_selector("[role=dialog]", timeout=8000)
        title = pg.inner_text("[role=dialog] h2")
        btn = pg.locator("[role=dialog] button", has_text="Cancel").first
        if btn.count() == 0:
            btn = pg.locator("[role=dialog] button[aria-label=Close]").first
        btn.click()
        pg.wait_for_timeout(300)
        ok(f"{label}: confirm dialog opens and Cancel closes it", pg.locator("[role=dialog]").count() == 0, title)

    def go(i, wait):
        pg.click(f"{menu} >> nth={i}")
        pg.wait_for_selector(wait, timeout=30000)
        pg.wait_for_timeout(800)

    def pager(label):
        nxt = pg.locator("nav.cp-pager button", has_text="Next").first
        if nxt.count() and nxt.is_enabled():
            before = pg.inner_text(".cp-foot >> nth=0")
            nxt.click()
            try: pg.wait_for_function("() => /Page 2/.test(document.querySelector('.cp-foot')?.innerText || '')", timeout=20000)
            except Exception: pass
            after = pg.inner_text(".cp-foot >> nth=0")
            ok(f"{label}: pager goes to page 2", "Page 2" in after and before != after, after.replace("\n", " ")[:80])
        else:
            foot = pg.locator(".cp-foot").first
            ok(f"{label}: 'Showing x of y' shown", foot.count() and "Showing" in foot.inner_text(), foot.inner_text()[:60] if foot.count() else "")

    # Home
    go(0, "h1:text-is('Home')")
    ok("Home: no sideways scroll", wide() <= 1, wide())
    if mobile:
        ok("Home: campaign cards", pg.locator(".cp-mcard").count() > 0, pg.locator(".cp-mcard").count())
    else:
        ok("Home: tiles", pg.locator(".cp-tiles .cp-tile").count() >= 4)
        ok("Home: no on/off switch in the table", pg.locator(".cp-table input[type=checkbox], .cp-table [role=switch]").count() == 0)
        chips = pg.locator(".cp-chip").all_inner_texts()
        ok("Home: chips with counts", len(chips) == 4 and all(any(ch.isdigit() for ch in c) for c in chips), " | ".join(chips))
        pg.fill("#home-q", "zzzz-nothing"); pg.wait_for_timeout(200)
        ok("Home: empty search message", pg.locator("text=No campaign matches").count() == 1)
        pg.fill("#home-q", "")
    shot("home")

    # Campaign page via Open
    if mobile:
        pg.locator(".cp-mcard button").first.click()
    else:
        pg.locator(".cp-table button", has_text="Open").first.click()
    pg.wait_for_selector(".cp-status", timeout=30000); pg.wait_for_timeout(800)
    ok("Campaign: status card", pg.locator(".cp-status div.big").count() == 1, pg.inner_text(".cp-status div.big"))
    ok("Campaign: no sideways scroll", wide() <= 1, wide())
    pg.locator(".cp-status button").click()
    cancel_dialog("Campaign start/stop")
    for tab in ("Lists", "Remote agents", "Users", "Settings", "History"):
        pg.locator(".cp-tab", has_text=tab).first.click(); pg.wait_for_timeout(900)
        ok(f"Campaign tab {tab}: no sideways scroll", wide() <= 1, wide())
        if tab == "Lists":
            b = pg.locator(".cp-table button", has_text="Turn").first
            if b.count():
                b.click(); cancel_dialog("Campaign list on/off")
        if tab == "Settings":
            try: pg.wait_for_selector(".cp-value", timeout=15000)
            except Exception: pass
            ok("Campaign settings: caller ID shown read-only", pg.locator("input#st-cid").count() == 0 and pg.locator(".cp-value").count() >= 2,
               pg.locator(".cp-value").all_inner_texts())
            ok("Campaign settings: every value filled in", all(v.strip() and v.strip() != "—" for v in pg.locator(".cp-value").all_inner_texts()), pg.locator(".cp-value").all_inner_texts())
        if tab == "History":
            txt = pg.inner_text(".cp-card")
            ok("Campaign history: no 'None'", "None" not in txt, txt[:120])
    shot("campaign")

    # Campaigns + wizard
    go(1, "h1:text-is('Campaigns')")
    ok("Campaigns: no sideways scroll", wide() <= 1, wide())
    ok("Campaigns: can/can't change box", pg.locator("text=Your account manager sets").count() == 1)
    pg.locator("button", has_text="New campaign").first.click()
    pg.wait_for_selector("#wz-name"); pg.fill("#wz-name", "Solar January")
    try:
        pg.wait_for_selector(".cp-wiz-body b:text-is('SOLARJAN')", timeout=8000)
    except Exception:
        pass
    ok("Wizard: ID made from the name", "SOLARJAN" in pg.inner_text(".cp-wiz-body"))
    for _ in range(3):
        pg.locator(".cp-wiz-foot button", has_text="Next").click(); pg.wait_for_timeout(300)
    ok("Wizard: check step says made OFF", "made OFF" in pg.inner_text(".cp-wiz-body").replace("\n", " "))
    ok("Wizard: no sideways scroll", wide() <= 1, wide())
    shot("wizard")
    pg.locator(".cp-wiz button[aria-label=Close]").click(); pg.wait_for_timeout(300)
    ok("Wizard: closes without creating", pg.locator("[role=dialog]").count() == 0)
    if not mobile:
        pg.locator(".cp-table button", has_text="Archive").first.click(); cancel_dialog("Campaigns archive")
        pg.locator(".cp-table button", has_text="Copy").first.click(); cancel_dialog("Campaigns copy")
    pager("Campaigns")

    # Leads
    go(2, "h1:text-is('Leads')")
    ok("Leads: no sideways scroll", wide() <= 1, wide())
    chips = pg.locator(".cp-chip").all_inner_texts()
    ok("Leads: chips All/On/Off/All called", len(chips) == 4, " | ".join(chips))
    pg.locator(".cp-table button", has_text="Turn").first.click(); cancel_dialog("Leads list on/off")
    pg.locator(".cp-table button", has_text="Call again").first.click(); cancel_dialog("Leads call again")
    pager("Leads")
    shot("leads")

    # Users
    go(3, "h1:text-is('Users')")
    ok("Users: no sideways scroll", wide() <= 1, wide())
    ok("Users: next free ID filled in", pg.input_value("#au-id") != "", pg.input_value("#au-id"))
    pg.locator(".cp-table button", has_text="New password").first.click(); cancel_dialog("Users new password")
    pg.locator(".cp-table button", has_text="Turn").first.click(); cancel_dialog("Users turn off")
    pager("Users")
    shot("users")

    # Remote agents
    go(4, "h1:text-is('Remote agents')")
    ok("Remote agents: no sideways scroll", wide() <= 1, wide())
    pg.locator(".cp-table button", has_text="Open").first.click(); pg.wait_for_timeout(400)
    t = pg.locator("section[aria-label^='Remote agent'] .cp-status button")
    if t.count():
        t.click(); cancel_dialog("Remote agent on/off")
    plus = pg.locator("button[aria-label='One line more']")
    if plus.count() and plus.is_enabled():
        plus.click(); pg.locator("button", has_text="Save").last.click(); cancel_dialog("Remote agent lines")
    pager("Remote agents")
    shot("remote")

    # Reports: list page -> one report -> SUBMIT folds the filters into sticky tags -> Change filters / Cancel
    go(5, ".cp-vr-list")
    groups = pg.locator(".cp-vr-list .cp-vr-group .h").all_inner_texts()
    ok("Reports list: VICIdial's 5 groups", [g.upper() for g in groups] == ["REAL-TIME REPORTS", "INBOUND AND OUTBOUND CALLING REPORTS", "AGENT REPORTS",
                                                                  "TIME CLOCK REPORTS", "OTHER REPORTS AND LINKS"], groups)
    ok("Reports list: links + variant links, and NO filters on this page", pg.locator(".cp-vr-list .cp-vr-item").count() >= 36
       and pg.locator(".cp-vr-list button.sub").count() >= 10 and pg.locator("select, input").count() == 0 and pg.locator("text=SUBMIT").count() == 0)
    ok("Reports list: reports that cannot run are greyed with 'not available'", pg.locator(".cp-vr-item.off .na", has_text="not available").count() >= 1)
    ok("Reports list: no sideways scroll", wide() <= 1, wide())
    url_list = pg.url
    pg.locator(".cp-vr-item button", has_text="Outbound Calling Report").first.click()
    pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    ok("Report page: list gone, '← All reports', title, DOWNLOAD | EMAIL DAILY", pg.locator(".cp-vr-list").count() == 0
       and pg.locator("button", has_text="← All reports").count() == 1 and "Outbound Calling Report" in pg.inner_text(".cp-vr-pane h1")
       and pg.locator("button", has_text="DOWNLOAD").count() == 1 and pg.locator("button", has_text="EMAIL DAILY").count() == 1)
    ok("Report page: only this report's filters + SUBMIT, and 'Pick the options and press SUBMIT'",
       pg.locator("input[aria-label='From date']").count() == 1 and pg.locator(".cp-vr-opts select[multiple]").count() == 2
       and all(pg.locator(f"#vr-{x}").count() == 1 for x in ("rollover", "shift", "graph", "display")) and pg.locator("#vr-interval").count() == 0
       and pg.locator(".cp-vr-notyet", has_text="Pick the options and press SUBMIT").count() == 1 and pg.locator(".cp-vr-out").count() == 0)
    ok("Report page: no carrier stats for clients", pg.locator("text=/Carrier Stats/i").count() == 0)
    opt1 = pg.locator("select[aria-labelledby=l-campaigns] option").nth(1)
    cid, cname = opt1.get_attribute("value"), opt1.inner_text().split(" - ", 1)[1]
    pg.locator("select[aria-labelledby=l-campaigns]").select_option([cid])
    pg.locator("button", has_text="SUBMIT").click()
    pg.wait_for_selector(".cp-vr-out pre", timeout=30000); pg.wait_for_timeout(500)
    tags = pg.locator(".cp-vr-tags .tag").all_inner_texts()
    ok("SUBMIT: the form folds into one line of tags", pg.locator(".cp-vr-opts").count() == 0 and pg.locator(".cp-vr-tags").count() == 1
       and any(t.startswith("Dates:") for t in tags) and any(t.startswith("Campaigns:") and cname in t for t in tags), tags)
    ok("Tags: Lists All, Shift ALL, Display TEXT", any(re.sub(r"\s", "", t) == "Lists:All" for t in tags) and any(re.sub(r"\s", "", t) == "Shift:ALL" for t in tags)
       and any(re.sub(r"\s", "", t) == "Display:TEXT" for t in tags), tags)
    ok("Tags line: Updated <time> PKT, Refresh, Change filters", re.search(r"Updated \d{1,2}:\d{2} (AM|PM) PKT", pg.inner_text(".cp-vr-tags .upd") or "")
       and pg.locator(".cp-vr-tags button", has_text="Refresh").count() == 1 and pg.locator(".cp-vr-tags button", has_text="Change filters").count() == 1,
       pg.inner_text(".cp-vr-tags .upd"))
    out = pg.inner_text(".cp-vr-out pre")
    ok("Report header says its time is the dialer's clock (dialer time, EST)", re.search(r"\d{2}:\d{2}:\d{2} \(dialer time, E[SD]T\)", out.split("\n")[0]) is not None, out.split("\n")[0])
    ok("Report TEXT: VICIdial sections and ASCII tables", all(f"---------- {t}" in out for t in ("TOTALS", "HUMAN ANSWERS", "DROPS", "NO ANSWERS", "CALL STATUS STATS", "AGENT STATS"))
       and "+-" in out)
    ok("SUBMIT: no page reload, URL holds report + filters", "report=out" in pg.url and f"campaigns={cid}" in pg.url and "run=1" in pg.url and errs == [], pg.url)
    pg.mouse.wheel(0, 2500); pg.wait_for_timeout(500)
    top = pg.locator(".cp-vr-tags").evaluate("e => e.getBoundingClientRect().top")
    ok("Tags line stays at the top while scrolling", -1 <= top <= 2, top)
    pg.locator(".cp-vr-tags button", has_text="Refresh").click(); pg.wait_for_timeout(1500)
    ok("Refresh: report reloads without a page reload", pg.locator(".cp-vr-out pre").count() == 1 and errs == [])
    pg.locator(".cp-vr-tags button", has_text="Change filters").click(); pg.wait_for_timeout(300)
    ok("Change filters: form reopens with the values in use", pg.locator(".cp-vr-opts").count() == 1
       and pg.locator("select[aria-labelledby=l-campaigns]").evaluate("s => [...s.selectedOptions].map(o => o.value)") == [cid])
    pg.select_option("#vr-shift", "PM")
    pg.locator(".cp-vr-opts button", has_text="Cancel").click(); pg.wait_for_timeout(300)
    ok("Cancel: folds back, the change is dropped", pg.locator(".cp-vr-opts").count() == 0 and any(re.sub(r"\s", "", t) == "Shift:ALL" for t in pg.locator(".cp-vr-tags .tag").all_inner_texts()))
    pg.locator(".cp-vr-tags button", has_text="Change filters").click(); pg.wait_for_timeout(300)
    pg.select_option("#vr-display", "HTML"); pg.locator("button", has_text="SUBMIT").click()
    pg.wait_for_selector(".cp-vr-sec", timeout=30000); pg.wait_for_timeout(400)
    ok("HTML: sections with their own DOWNLOAD", pg.locator(".cp-vr-sec").count() >= 8
       and pg.locator(".cp-vr-sec .h button", has_text="DOWNLOAD").count() == pg.locator(".cp-vr-sec").count())
    ok("Report page: no sideways scroll", wide() <= 1, wide())
    pg.reload(); pg.wait_for_selector(".cp-vr-sec", timeout=30000)
    ok("A link with the report and filters opens straight on the folded tags and the report", pg.locator(".cp-vr-opts").count() == 0
       and pg.locator(".cp-vr-tags").count() == 1 and any(cname in t for t in pg.locator(".cp-vr-tags .tag").all_inner_texts()))
    pg.locator("button", has_text="EMAIL DAILY").click(); cancel_dialog("Reports email daily")
    pg.go_back(); pg.wait_for_selector(".cp-vr-list", timeout=15000)
    ok("Browser Back returns to the report list (no reload)", pg.locator(".cp-vr-list").count() == 1 and errs == [])
    pg.locator(".cp-vr-item button[aria-label='Inbound Report - v2']").click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    ok("Variant link opens (Inbound Report - v2) with its own filters", "Inbound Report - v2" in pg.inner_text(".cp-vr-pane h1")
       and pg.locator("select[aria-labelledby=l-ingroups]").count() == 1 and pg.locator("select[aria-labelledby=l-campaigns]").count() == 0)
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-list", timeout=15000)
    pg.locator(".cp-vr-item button", has_text="Real-Time Main Report").click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    ok("Real-Time: only Campaigns + Refresh", pg.locator("#vr-refresh").count() == 1 and pg.locator("input[aria-label='From date']").count() == 0
       and pg.locator(".cp-vr-opts select[multiple]").count() == 1)
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-list", timeout=15000)
    pg.locator(".cp-vr-item.off button").first.click(); pg.wait_for_timeout(800)
    txt = pg.inner_text(".cp-vr-pane")
    ok("A report that cannot run says to ask the account manager (no table names, no form)",
       "isn't available on your account yet. Ask your account manager." in txt and "vicidial_" not in txt and pg.locator(".cp-vr-opts").count() == 0, txt[:120])
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-list", timeout=15000)
    # Quick reports: 4 cards on top, the full list below under "All reports"
    cards = pg.locator(".cp-vr-quick .card .t").all_inner_texts()
    ok("Quick reports: 4 cards on top (Sales, List results, Sale recordings, Download numbers), 'All reports' below",
       cards == ["Sales", "List results", "Sale recordings", "Download numbers"] and pg.locator("h2.cp-vr-qh", has_text="All reports").count() == 1
       and pg.locator(".cp-vr-quick").evaluate("e => e.getBoundingClientRect().top") < pg.locator(".cp-vr-list").evaluate("e => e.getBoundingClientRect().top"), cards)
    shot("reports-quick")
    pg.locator(".cp-vr-quick .card", has_text="Sales").first.click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    pg.locator("button", has_text="SUBMIT").click(); pg.wait_for_selector(".cp-vr-sec", timeout=30000); pg.wait_for_timeout(400)
    secs = pg.locator(".cp-vr-sec h2").all_inner_texts()
    ok("Sales: per user + every sale, shown as tables (HTML)", any("SALES PER USER" in x for x in secs) and any("EVERY SALE" in x for x in secs), secs)
    dnc = pg.locator(".cp-vr-dnc button", has_text="Add these numbers to DNC")
    ok("Sales: 'Add these numbers to DNC' button", dnc.count() == 1 and dnc.is_enabled())
    dnc.click(); cancel_dialog("Sales add to DNC")
    shot("reports-sales")
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-quick", timeout=15000)
    pg.locator(".cp-vr-quick .card", has_text="List results").first.click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    pg.locator("button", has_text="SUBMIT").click(); pg.wait_for_selector(".cp-vr-sec", timeout=30000); pg.wait_for_timeout(400)
    head = pg.locator(".cp-vr-sec >> nth=1").locator("th").all_inner_texts()
    ok("List results: sale, DNC, answering machine, disconnected, no answer, not called per list", all(x in head for x in
       ("SALE", "DNC", "ANSWERING MACHINE", "DISCONNECTED / WRONG", "NO ANSWER", "NOT CALLED")), head)
    ok("List results: a DOWNLOAD per list", pg.locator(".cp-vr-sec h2", has_text="LIST ").count() >= 2)
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-quick", timeout=15000)
    pg.locator(".cp-vr-quick .card", has_text="Sale recordings").first.click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    pg.locator("button", has_text="SUBMIT").click(); pg.wait_for_selector(".cp-vr-sec", timeout=30000); pg.wait_for_timeout(400)
    ok("Sale recordings: play + download, transfer / three-way leg shown", pg.locator(".cp-vr-recs audio").count() >= 1
       and pg.locator(".cp-vr-recs a", has_text="Download").count() >= 1 and pg.locator(".cp-vr-recs .leg", has_text="Transfer").count() >= 1)
    src = pg.locator(".cp-vr-recs audio").first.get_attribute("src")
    au = pg.evaluate("async (u) => { const r = await fetch(u); return [r.status, r.headers.get('content-type')]; }", src)
    ok("Sale recordings: the audio file loads", au[0] == 200 and "audio" in (au[1] or ""), au)
    ok("Sale recordings: no sideways scroll", wide() <= 1, wide())
    shot("reports-salerec")
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-quick", timeout=15000)
    pg.locator(".cp-vr-quick .card", has_text="Download numbers").first.click(); pg.wait_for_selector(".cp-vr-opts", timeout=15000)
    ok("Download numbers: dates, campaigns, lists, statuses", pg.locator("input[aria-label='From date']").count() == 1
       and pg.locator("select[aria-labelledby=l-statuses]").count() == 1 and pg.locator("select[aria-labelledby=l-lists]").count() == 1)
    pg.locator("button", has_text="← All reports").click(); pg.wait_for_selector(".cp-vr-list", timeout=15000)
    ok("Reports: no JS errors", errs == [], errs[:2])
    shot("reports")
    ctx.close()

ok("no JS errors", not errs, "; ".join(errs[:3]))
g = subprocess.run(GUARD.format("--restore"), shell=True, capture_output=True, text=True)
ok("no non-test campaign or list was left changed", g.returncode == 0, (g.stdout + g.stderr).strip())
fails = [r for r in res if not r[1]]
for name, good, info in res:
    print(("PASS " if good else "FAIL ") + name + (f"  [{info}]" if info not in ("", None) else ""))
print(f"\n{'390px' if mobile else 'desktop'}: {len(res) - len(fails)} pass / {len(fails)} fail")
sys.exit(1 if fails else 0)
