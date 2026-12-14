# VICIdial Client Panel

A simple web panel that lets non-technical clients run their own dialer campaigns on a
shared VICIdial server, with strict per-client scoping. Clients see only their own
campaigns, lists, calls, reports and agents; the owner sees everything.

- **Backend:** FastAPI (Python 3.11, uvicorn) on 127.0.0.1:8080 only, published by Apache over HTTPS
  as its own name-based vhost (no public 8080).
- **Frontend:** React + Vite, built to `frontend/dist`, served by FastAPI.
- **Auth:** signed token in an httpOnly, SameSite=Strict cookie (`panel_token`).
- **DBs:** reads VICIdial's `asterisk` DB (least-privilege MySQL user `panel`); the panel's
  own state lives in `client_panel`. Writes to VICIdial users/leads go through the VICIdial
  Non-Agent API as the api-only user `panel_api` (never direct SQL), except a few explicit
  owner actions (campaign on/off, dial level) and DNC/batch-lead inserts.

## Requirements
- ViciBox 12 (or 11 — see `COMPAT_ViciBox11_schema1744.md`), MariaDB, Apache, Python 3.11.
- No secrets in code: all credentials come from `backend/.env` (git-ignored).

## Install (fresh server)
```
sudo bash install.sh --domain panel.example.com --email you@example.com   # production
sudo bash install.sh                                                       # test, no domain
```
`--domain`/`--email` can also be given as `PANEL_DOMAIN=` / `PANEL_EMAIL=` environment variables.
`install.sh` is idempotent (safe to run twice: an existing `.env` and its passwords are kept, and
the Apache file is rewritten, never appended). It does not change any VICIdial file or vhost.
Tested end-to-end on a fresh ViciBox 12 VM. It:
1. Installs python311, pip, nodejs20/npm20 and upgrades `libexpat1` (fresh ViciBox 12 ships
   2.4.4, which breaks the current python311's pip).
2. Writes `/opt/client-panel/.env` (mode 600) with random secrets on the first run; sets
   `COOKIE_SECURE=1` and stores `PANEL_DOMAIN`/`PANEL_EMAIL` (re-runs reuse the stored domain).
3. Creates the `client_panel` database and its tables.
4. Creates the least-privilege MySQL user `panel` (localhost + 127.0.0.1) with exactly the
   grants each screen needs (see "MySQL grants" below).
5. Creates the `panel_api` VICIdial API user with only the API functions used (add_lead, add_user, update_user).
6. Installs Python deps and builds the frontend.
7. Installs, enables and starts the `client-panel` systemd service, listening on
   **127.0.0.1:8080 only** (uvicorn trusts `X-Forwarded-For` from 127.0.0.1 only, so login
   lockouts and audit logs see the real client IP and a spoofed header is ignored).
8. Writes its own Apache vhost, `/etc/apache2/vhosts.d/client-panel.conf`, and enables
   mod_proxy, mod_proxy_http, mod_headers, mod_ssl, mod_rewrite:
   - `*:443` for the panel name, proxying to 127.0.0.1:8080, with
     `Strict-Transport-Security: max-age=31536000`, `X-Frame-Options: DENY`,
     `X-Content-Type-Options: nosniff`;
   - `*:80` redirects to HTTPS (except `/.well-known/acme-challenge/` for Let's Encrypt).
   ViciBox's own vhosts stay the default, so VICIdial by IP (`https://<ip>/vicidial/…`) is unchanged.
   If `apachectl -t` fails, the file is removed again so VICIdial keeps working.
9. Certificate:
   - **With `--domain`** that resolves to this server: Let's Encrypt via `certbot certonly
     --webroot`, renewed by the `client-panel-certbot.timer` (twice daily; reloads Apache).
     If DNS does not point here or certbot fails, it falls back to self-signed with a warning.
   - **Without `--domain`**: the vhost is named `client-panel.local` with a self-signed
     certificate in `/etc/client-panel/ssl/`, and a clear warning is printed. Browse to
     `https://client-panel.local/` after adding `<server-ip> client-panel.local` to your hosts file.
10. Removes any firewalld rule for 8080 (80/443 are already open on ViciBox). If firewalld is
    busy (ViciBox's `VB-firewall` cron loads the VoIP blacklist at boot and every 6 h, keeping
    firewalld at 100% CPU for minutes), the permanent config is fixed offline instead.

### MySQL grants the panel user needs (documented in db_setup.sql)
- `asterisk`: SELECT on vicidial_users, vicidial_user_groups, vicidial_campaigns, vicidial_hopper,
  vicidial_live_agents, vicidial_auto_calls, vicidial_log, vicidial_closer_log, vicidial_pause_codes,
  vicidial_statuses, vicidial_list, vicidial_lists, recording_log, vicidial_remote_agents, system_settings;
  UPDATE on vicidial_campaigns (active, auto_dial_level); INSERT on vicidial_list (batch lead import);
  INSERT,DELETE on vicidial_dnc and vicidial_campaign_dnc; INSERT on vicidial_dnc_log.
- `client_panel`: ALL on the panel's own tables.

## Upgrade
```
cd /opt/client-panel
git pull
# apply any new DB migrations noted in the release (e.g. new client_panel tables / grants)
cd frontend && npm install && npm run build
sudo systemctl restart client-panel
```
Upgrading from a version without HTTPS (before this release): simply re-run
`sudo bash install.sh [--domain …]` — it moves the backend to 127.0.0.1, adds the Apache vhost,
sets `COOKIE_SECURE=1` and closes 8080.

Each release lists any migrations. Phase 2 added tables `force_pw_change`, `user_login` and
DNC grants — run those once (see db_setup.sql / the release notes).

## Uninstall
```
sudo ./uninstall.sh                 # service + Apache vhost + renew timer + self-signed certs + panel user + panel_api
sudo ./uninstall.sh --purge-db      # also drop the client_panel database
sudo ./uninstall.sh --remove-app    # also delete /opt/client-panel
```
Never touches the VICIdial `asterisk` database, campaigns, leads or Asterisk config.

## What clients can do (v0.8)
Every screen shows only the client's own data; every rule below is checked on the server.

| Screen | Client can | Limits / guard rails |
|---|---|---|
| Campaigns | turn on/off (asks first), dial level in the owner range, name, description, lead order (newest / oldest / random), who gets called again (call results as checkboxes, never Do-Not-Call results), call-again rules, see calling hours, settings summary, hopper, lists, agents today, change history; new campaign from an allowed template; copy; archive | max campaigns; owner can lock a campaign or its call results; new campaigns start off |
| Leads | lists with counts, on/off, reset (once a day), new list (number from the owner range), copy list (settings only), archive (leads kept); CSV import with a bad-rows file; search, add, edit leads; DNC | max lists; list number range |
| Real-time, Inbound | live agents and calls; inbound queues, opening hours, calls today and waiting; phone numbers (read-only) | read-only |
| Calls, Reports, Agent stats | call history and recordings, outcomes, per-agent stats, time sheet, CSV downloads | own campaigns only; max 93 days per report |
| Users | add agents (level 1, own group), disable (asks first), reset password, copy an agent | max agents; new agents choose their own password at first sign-in |
| Pause reasons, Scripts | add/edit/archive pause reasons; edit scripts with lead fields and a preview, copy, use on a campaign, archive | scripts shared with another account are view-only; script HTML is cleaned |
| Remote agents (bots) | on/off and lines | max bot lines in total |

"Delete" in the portal always means **archive**: the item is turned off and hidden, stays in reports, and only the
owner can restore it (Owner area → Archived). Hard delete happens only in VICIdial admin.

Carriers, dial prefixes, caller IDs, servers, remote-agent extensions and routing never appear in any client API.

## Add a client
1. Owner area → **New client**: client ID (becomes the VICIdial user group), name, the campaigns it may use,
   max agents / campaigns / lists, list number range (must not overlap another client), allowed templates,
   and the manager login (level 7; must choose a new password at the first sign-in). One step.
2. Optional: Owner area → **Campaign templates** (a frozen copy of a campaign with all dialing internals) and
   allow them for the client, so the client can start its own campaigns.
3. Optional: Owner area → **Clients and their limits → Limits** (also the most bot lines);
   **Campaign controls** for dial range, lock, call-again limits and "lock who-gets-called".
4. **Turn off** a client from the same list: all its logins and campaigns go off; Turn on restores the logins
   (campaigns stay off until the client turns them on).

Users below level 7 (agents) can sign in to the panel only to set their own password.

## Carriers (owner only)
Owner area → **Carriers**:
- **Add carrier**: a guided form (carrier ID = trunk name, address and port, sign-in by IP or username/password,
  codecs, DTMF, dial prefix, digits to remove, digits to add). The panel writes the VICIdial carrier row (trunk entry
  and dial rule) and shows an example of the number the carrier will receive. New carriers always start **off**.
- Checks before saving: ID and trunk name not already used in Asterisk, dial prefix does not overlap any other
  carrier, password rules. Passwords are never shown again, never logged and kept only in the VICIdial row.
- **Edit**, **Copy** (new ID and new prefix, starts off), **on/off** (asks before off), **Archive** (off + hidden;
  restore from Archived, still off).
- **Health**: read-only checks (trunk entries, address, dial rule, prefix overlap, whether the trunk is loaded in
  `sip-vicidial.conf`) plus calls, answered and could-not-connect for the last hour / 24 h / 7 days from
  `vicidial_carrier_log`. Trunk registration status is not checked (that needs Asterisk/AMI, which the panel never touches).
- Carriers made in VICIdial admin (on server1: `idrak99` and `idrakmanual`, the bot trunks) are **read-only** in the panel.
- **Apply carrier changes right away** is off by default (`panel_settings.carrier_apply=0`). Off: the panel saves the
  change but never asks Asterisk to reload; it goes live at the next config rebuild VICIdial does for any other reason.
  On: after each change the panel sets `servers.rebuild_conf_files='Y'`, so VICIdial rebuilds and reloads the SIP
  config within about a minute (this also re-writes the bot trunks). Turn it on only after the bot team agrees.

### Roles
- **Owner** = user_level ≥ 9: sees everything, manages clients, limits, templates, locks, global DNC, archive.
- **Client manager** = user_level 7–8, scoped to the group's allowed campaigns (`CLIENT_MIN_LEVEL`, default 7).
- **Agent** = below 7: password change only.

## Tests
- `tests/panel_api_test.py` (run on the panel server as root, uses the `zz_*` test accounts and fake data,
  cleans up after itself): owner, client, agent and other-client checks for every screen (313 checks in v0.8).
- `tests/ui_check.py <user> [--mobile]` (laptop, through an SSH tunnel to port 8080): opens every screen in a
  throw-away Chrome profile, reports JS errors; `--mobile` checks the 390 px phone layout; `--carriers` (owner)
  also opens a carrier health check, the trunk view and the Add carrier form without saving anything.

## Roll back
- Code: `cd /opt/client-panel && git log --oneline` then `git checkout <previous-commit>` (or
  `git revert <commit>`), rebuild the frontend, restart the service.
- A campaign toggled by mistake: flip it back on the Campaigns screen (every change is in the
  change log with who/what/old/new/when and the client IP).
- DB migrations are additive (new tables/columns); rolling back code does not require dropping them.

## Server notes (server1)
- VICIdial's stock admin.php "housecleaning" tries to delete `vicidial/project_auth_entries.txt` on every admin page
  load. Since the web root is no longer world-writable (2026-12-14) this logs
  `unlink(project_auth_entries.txt): Permission denied` in the Apache error log. It is harmless (the file itself is
  still writable) and intentionally left as is. Details: `ops/server1/README.md`.

## Safety notes
- This panel keeps campaigns inactive on test/staging VMs. Never point `.env` at production.
- Large (>5000-row) lead imports are gated by `BATCH_IMPORTS_ENABLED` and stay OFF until the batch
  DNC pre-filter is verified on the target server.
- See `../DEPLOY_PENDING.md` for the current staged-but-undeployed changes and their deploy steps.
