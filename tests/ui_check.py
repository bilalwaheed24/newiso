#!/usr/bin/env python3
"""Browser check in a separate, throw-away Chrome profile (never the user's Chrome).
Usage: ui_check.py <user> [--shot path] [--details]
Gets a short-lived TEST session for <user> from the server, opens the panel through the
localhost tunnel, clicks every menu item, reports page titles and JS errors, then the
profile (and its session) is discarded."""
import json, subprocess, sys, tempfile
from playwright.sync_api import sync_playwright
user = sys.argv[1] if len(sys.argv) > 1 else "zz_client"
shot = sys.argv[sys.argv.index("--shot") + 1] if "--shot" in sys.argv else None
tok = subprocess.run([f"{__import__('os').path.expanduser('~')}/server1-work/ui_token.sh", user], capture_output=True, text=True).stdout.strip()
assert tok, "no token"
errs, out = [], []
with sync_playwright() as p, tempfile.TemporaryDirectory() as prof:
    mobile = "--mobile" in sys.argv
    ctx = p.chromium.launch_persistent_context(prof, channel="chrome", headless=True,
                                               viewport={"width": 390, "height": 844} if mobile else {"width": 1280, "height": 900},
                                               is_mobile=mobile, has_touch=mobile)
    ctx.add_cookies([{"name": "panel_token", "value": tok, "domain": "localhost", "path": "/"}])
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto("http://localhost:18080/", wait_until="commit", timeout=180000); pg.wait_for_selector(".sidebar nav button", timeout=180000)
    names = [b.inner_text().strip() for b in pg.query_selector_all(".sidebar nav button")]
    for n in names:
        if mobile and "open" not in (pg.get_attribute(".sidebar", "class") or ""):
            pg.click(".menu-toggle"); pg.wait_for_timeout(700)
        pg.click(f".sidebar nav button:text-is('{n}')"); pg.wait_for_timeout(1200)
        t = pg.query_selector(".page-title")
        extra = ""
        if mobile:
            sw = pg.evaluate("document.documentElement.scrollWidth"); iw = pg.evaluate("window.innerWidth")
            extra = f"  (page width {sw}px on a {iw}px screen{' - TOO WIDE' if sw > iw + 2 else ''})"
            pg.screenshot(path=f"/tmp/claude-1000/s/808198392606/scratchpad/m_{n.replace(' ', '_')}.png")
        out.append(f"{n} -> {t.inner_text() if t else 'NO TITLE'}{extra}")
    if True:  # always open a campaign card (it hides most components)
        if mobile and "open" not in (pg.get_attribute(".sidebar", "class") or ""):
            pg.click(".menu-toggle"); pg.wait_for_timeout(700)
        pg.click(".sidebar nav button:text-is('Campaigns')"); pg.wait_for_timeout(1000)
        b = pg.query_selector("button:text-is('Details')")
        if b: b.click(); pg.wait_for_timeout(2500)
    if "--carriers" in sys.argv:  # owner: open Health, View and the Add carrier form (nothing is saved)
        if mobile and "open" not in (pg.get_attribute(".sidebar", "class") or ""):
            pg.click(".menu-toggle"); pg.wait_for_timeout(700)
        pg.click(".sidebar nav button:text-is('Owner')"); pg.wait_for_timeout(2500)
        pg.click("button:text-is('Health')"); pg.wait_for_selector("text=Health check:", timeout=60000); pg.wait_for_timeout(2500)
        out.append("carrier health: " + (pg.inner_text(".plain-list") if pg.query_selector(".plain-list") else "NO RESULT").replace("\n", " | "))
        pg.click("button:text-is('View')"); pg.wait_for_timeout(800)
        out.append("carrier view shown: " + str(bool(pg.query_selector(".code-box"))) + ", password visible: " + str("secret=" in pg.inner_text(".code-box").replace("secret=***", "")))
        pg.click("button:text-is('Add carrier')"); pg.wait_for_timeout(800)
        pg.fill("input[placeholder='81']", "856942"); pg.fill("input[placeholder='optional']", "1122#"); pg.wait_for_timeout(500)
        ex = pg.query_selector("text=Example:")
        out.append("add form example: " + (ex.inner_text() if ex else "MISSING"))
        if mobile:
            sw = pg.evaluate("document.documentElement.scrollWidth"); iw = pg.evaluate("window.innerWidth")
            out.append(f"owner carriers page width {sw}px on {iw}px")
    if "--handover" in sys.argv:  # v0.9 handover features; opens forms only, saves nothing
        def nav(n):
            if mobile and "open" not in (pg.get_attribute(".sidebar", "class") or ""):
                pg.click(".menu-toggle"); pg.wait_for_timeout(700)
            pg.click(f".sidebar nav button:text-is('{n}')"); pg.wait_for_timeout(2500)
        body = lambda: pg.inner_text("body")
        out.append("footer: " + (pg.inner_text(".foot") if pg.query_selector(".foot") else "NO FOOTER").replace("\n", " "))
        out.append("header: " + (pg.inner_text(".top-bar") if pg.query_selector(".top-bar") else "NO HEADER").replace("\n", " | "))
        nav("Leads"); out.append("leads action cells: " + str(len(pg.query_selector_all("td.actions"))))
        nav("Bots"); out.append("bots page: " + pg.inner_text("main")[:300].replace("\n", " | "))
        if "Owner" in names:
            nav("Owner"); t = body()
            for k in ["can see all campaigns", "Not a client yet", "Checklist", "Locked sign-ins", "Owner time zone", "New client", "Time zone *", "Allow bot on/off", "Nothing matches", "Area"]:
                out.append(f"owner has '{k}': {k in t}")
            row = pg.query_selector("tr:has-text('ZZCLIENT')")
            if row:
                row.query_selector("button:text-is('Checklist')").click(); pg.wait_for_timeout(800)
                cl = pg.query_selector("ul.check-list")
                out.append("ZZCLIENT checklist: " + (cl.inner_text().replace("\n", " | ") if cl else "MISSING"))
                pg.query_selector("tr:has-text('ZZCLIENT') button:text-is('Limits')").click(); pg.wait_for_timeout(800)
                ed = pg.query_selector("h3:has-text('Limits for')")
                out.append("limits editor: " + (ed.inner_text() if ed else "MISSING") + ", tz select: " + str(bool(pg.query_selector("#tz-ZZCLIENT"))) + ", bot toggle: " + str(bool(pg.query_selector("text=Allow bot on/off"))))
                pg.click("button:text-is('Cancel')"); pg.wait_for_timeout(300)
                pg.query_selector("tr:has-text('ZZCLIENT') button:text-is('Starter content')").click(); pg.wait_for_timeout(1500)
                out.append("starter form: " + str(bool(pg.query_selector("text=Starter content for ZZCLIENT"))))
                pg.click("button:text-is('Cancel')")
            else:
                out.append("ZZCLIENT row: MISSING")
            for g in ["agents", "ADMIN"]:
                r = pg.query_selector(f"tr.warn-row:has-text('({g})')")
                out.append(f"warn row for {g}: {bool(r)}")
        if mobile:
            sw = pg.evaluate("document.documentElement.scrollWidth"); iw = pg.evaluate("window.innerWidth")
            out.append(f"last page width {sw}px on {iw}px")
    if shot: pg.screenshot(path=shot, full_page=False)
    ctx.clear_cookies(); ctx.close()
print("\n".join(out)); print("errors:", json.dumps(errs))
