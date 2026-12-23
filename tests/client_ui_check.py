#!/usr/bin/env python3
"""Client Panel v1 browser checks, in a separate throw-away Chrome profile (never the user's Chrome).
Usage: client_ui_check.py [user] [--mobile] [--shots DIR]
For each of the 6 screens: loads it, checks no JS error and no sideways scroll, then opens every
kind of confirm dialog and presses Cancel (nothing is changed), and tries the 25-row pager.
The session token is short-lived and the profile is deleted at the end."""
import os, subprocess, sys, tempfile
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

    # Reports (VICIdial style)
    go(5, ".cp-vr-pane h1")
    pg.wait_for_selector(".cp-vr-out pre", timeout=30000); pg.wait_for_timeout(500)
    if mobile:
        ok("Reports: phone shows a report picker", pg.locator(".cp-vr-pick").count() == 1)
        pg.locator(".cp-vr-pick").click(); pg.wait_for_timeout(300)
    groups = pg.locator(".cp-vr-group .h").all_inner_texts()
    ok("Reports menu: VICIdial's 5 groups", [g.upper() for g in groups] == ["REAL-TIME REPORTS", "INBOUND AND OUTBOUND CALLING REPORTS", "AGENT REPORTS",
                                                                     "TIME CLOCK REPORTS", "OTHER REPORTS AND LINKS"], groups)
    ok("Reports menu: report links + variant links, no dropdown", pg.locator(".cp-vr-item").count() >= 36 and pg.locator(".cp-vr-item button.sub").count() >= 10
       and pg.locator(".cp-vr-menu select").count() == 0, pg.locator(".cp-vr-item").count())
    if mobile:
        pg.locator(".cp-vr-pick").click(); pg.wait_for_timeout(300)
    ok("Reports: Outbound Calling Report opens first", "Outbound Calling Report" in pg.inner_text(".cp-vr-pane h1"))
    out = pg.inner_text(".cp-vr-out pre")
    ok("Reports TEXT: VICIdial sections", all(f"---------- {t}" in out for t in ("TOTALS", "HUMAN ANSWERS", "DROPS", "NO ANSWERS", "CALL STATUS STATS", "AGENT STATS")))
    ok("Reports TEXT: ASCII tables", "+-" in out and "| STATUS" in out)
    ok("Reports options: dates, campaigns + lists boxes, VICIdial options, archived, SUBMIT",
       pg.locator("input[aria-label='From date']").count() == 1 and pg.locator(".cp-vr-opts select[multiple]").count() == 2
       and all(pg.locator(f"#vr-{x}").count() == 1 for x in ("rollover", "shift", "graph", "display"))
       and pg.locator(".cp-vr-opts .arch input").count() == 1 and pg.locator("button", has_text="SUBMIT").count() == 1)
    ok("Reports options: no carrier stats for clients", pg.locator("text=/Carrier Stats/i").count() == 0)
    url0 = pg.url
    camp = pg.locator("select[aria-labelledby=l-campaigns] option").nth(1)
    cid = camp.get_attribute("value")
    pg.locator("select[aria-labelledby=l-campaigns]").select_option([cid])
    pg.locator("button", has_text="SUBMIT").click()
    pg.wait_for_selector(".cp-ok", timeout=30000)
    ok("Reports SUBMIT: no page reload, URL in sync", pg.url != url0 and "report=out" in pg.url and f"campaigns={cid}" in pg.url and errs == [], pg.url)
    pg.select_option("#vr-display", "HTML"); pg.wait_for_timeout(600)
    ok("Reports HTML: sections with their own DOWNLOAD", pg.locator(".cp-vr-sec").count() >= 8
       and pg.locator(".cp-vr-sec .h button", has_text="DOWNLOAD").count() == pg.locator(".cp-vr-sec").count())
    ok("Reports: no sideways scroll", wide() <= 1, wide())
    pg.reload(); pg.wait_for_selector(".cp-vr-sec", timeout=30000)
    ok("Reports: a link with ?report= opens the same report and options", "Outbound Calling Report" in pg.inner_text(".cp-vr-pane h1")
       and pg.locator("select[aria-labelledby=l-campaigns]").evaluate("s => [...s.selectedOptions].map(o => o.value)") == [cid])
    pg.locator("button", has_text="EMAIL DAILY").click(); cancel_dialog("Reports email daily")
    if mobile:
        pg.locator(".cp-vr-pick").click(); pg.wait_for_timeout(300)
    pg.locator(".cp-vr-item button[aria-label='Inbound Report - v2']").click()
    pg.wait_for_selector(".cp-vr-sec", timeout=30000)
    ok("Reports: variant link opens (Inbound Report - v2)", "Inbound Report - v2" in pg.inner_text(".cp-vr-pane h1")
       and pg.locator("select[aria-labelledby=l-ingroups]").count() == 1 and pg.locator("select[aria-labelledby=l-campaigns]").count() == 0)
    if mobile:
        pg.locator(".cp-vr-pick").click(); pg.wait_for_timeout(300)
    pg.locator(".cp-vr-item button", has_text="Real-Time Main Report").click(); pg.wait_for_timeout(1500)
    ok("Reports: Real-Time shows only Campaigns + Refresh", pg.locator("#vr-refresh").count() == 1 and pg.locator("input[aria-label='From date']").count() == 0
       and pg.locator(".cp-vr-opts select[multiple]").count() == 1)
    if mobile:
        pg.locator(".cp-vr-pick").click(); pg.wait_for_timeout(300)
    ok("Reports menu: reports that cannot run are greyed with 'not available'", pg.locator(".cp-vr-item.off .na", has_text="not available").count() >= 1)
    pg.locator(".cp-vr-item.off button").first.click(); pg.wait_for_timeout(800)
    txt = pg.inner_text(".cp-vr-pane")
    ok("Reports: a report that cannot run says to ask the account manager (no table names)",
       "isn't available on your account yet. Ask your account manager." in txt and "vicidial_" not in txt and "grant" not in txt.lower(), txt[:120])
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
