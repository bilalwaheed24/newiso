#!/usr/bin/env python3
"""Owner screens: every on/off switch must open a confirm dialog first. Opens it, presses Cancel, and checks
that nothing changed. Separate throw-away Chrome profile; test login zz_test_admin; never presses Confirm."""
import os, subprocess, sys, tempfile, shutil, json
from playwright.sync_api import sync_playwright

user = sys.argv[1] if len(sys.argv) > 1 else "zz_test_admin"
tok = subprocess.run([os.path.expanduser("~/server1-work/ui_token.sh"), user], capture_output=True, text=True).stdout.strip()
assert tok, "no token"
SSH = ["ssh", "-o", "BatchMode=yes", "root@95.217.114.112"]
SNAP = ("mysql -N asterisk -e \"select concat(campaign_id,'=',active) from vicidial_campaigns order by 1; "
        "select concat(list_id,'=',active) from vicidial_lists order by 1; "
        "select concat(remote_agent_id,'=',status) from vicidial_remote_agents order by 1\" | md5sum")
snap = lambda: subprocess.run(SSH + [SNAP], capture_output=True, text=True).stdout.strip()
res = []
def ok(name, cond, info=""):
    res.append(bool(cond)); print(("PASS" if cond else "FAIL"), name, f" [{info}]" if info != "" else "")

before = snap()
prof = tempfile.mkdtemp(prefix="owner-check-")
try:
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(prof, channel="chrome", headless=True, viewport={"width": 1280, "height": 900})
        ctx.add_cookies([{"name": "panel_token", "value": tok, "domain": "localhost", "path": "/"}])
        pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto("http://localhost:18080/"); pg.wait_for_timeout(2500)
        ok("owner sees the owner area (not the client panel)", pg.locator("button.nav-item").count() > 5)

        def try_switches(screen, n=3):
            pg.locator("button.nav-item", has_text=screen).first.click(); pg.wait_for_timeout(2500)
            sw = pg.locator("button[role=switch]")
            ok(f"{screen}: switches shown", sw.count() > 0, sw.count())
            for i in range(min(n, sw.count())):
                s = sw.nth(i); state = s.get_attribute("aria-checked"); lab = s.get_attribute("aria-label")
                s.click()
                try:
                    pg.wait_for_selector("[role=dialog]", timeout=4000); d = pg.locator("[role=dialog]").inner_text()
                except Exception:
                    d = ""
                ok(f"{screen}: '{lab}' ({'on' if state == 'true' else 'off'}) asks first", d, d.split("\n")[0][:70])
                if d:
                    pg.locator("[role=dialog] button", has_text="Cancel").click(); pg.wait_for_timeout(500)
                ok(f"{screen}: '{lab}' unchanged after Cancel", s.get_attribute("aria-checked") == state)

        try_switches("Campaigns")
        # open a campaign's lists (list switches) if the screen has a lists area
        try_switches("Leads")
        try_switches("Bots")
        ok("no JS errors", not errs, errs[:2])
        ctx.clearcookies = None
        ctx.clear_cookies(); ctx.close()
finally:
    shutil.rmtree(prof, ignore_errors=True)
ok("database: no campaign, list or remote agent changed", snap() == before)
print(f"owner: {sum(res)} pass / {len(res) - sum(res)} fail")
sys.exit(0 if all(res) else 1)
