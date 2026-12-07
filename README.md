# VICIdial Client Panel

A simple web panel that lets non-technical clients run their own dialer campaigns on a
shared VICIdial server, with strict per-client scoping. Clients see only their own
campaigns, lists, calls, reports and agents; the owner sees everything.

- **Backend:** FastAPI (Python 3.11, uvicorn), served on port 8080.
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
sudo ./install.sh
```
`install.sh` is idempotent (safe to run twice: an existing `.env` and its passwords are kept)
and does not change any VICIdial file. Tested end-to-end on a fresh ViciBox 12 VM. It:
1. Installs python311, pip, nodejs20/npm20 and upgrades `libexpat1` (fresh ViciBox 12 ships
   2.4.4, which breaks the current python311's pip).
2. Writes `/opt/client-panel/.env` (mode 600) with random secrets on the first run.
3. Creates the `client_panel` database and its tables.
4. Creates the least-privilege MySQL user `panel` (localhost + 127.0.0.1) with exactly the
   grants each screen needs (see "MySQL grants" below).
5. Creates the `panel_api` VICIdial API user with only the API functions used (add_lead, add_user, update_user).
6. Installs Python deps and builds the frontend.
7. Installs, enables and starts the `client-panel` systemd service (starts on boot).
8. Opens port 8080/tcp in firewalld. If firewalld is busy (ViciBox's `VB-firewall` cron loads
   the VoIP blacklist at boot and every 6 h, keeping firewalld at 100% CPU for minutes), the
   port is written to the permanent config and opens on the next firewalld reload or reboot.

The panel is served directly on port 8080. `install.sh` does **not** set up an Apache
reverse proxy or HTTPS; for production, put it behind HTTPS and set `COOKIE_SECURE=1`.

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
Each release lists any migrations. Phase 2 added tables `force_pw_change`, `user_login` and
DNC grants — run those once (see db_setup.sql / the release notes).

## Uninstall
```
sudo ./uninstall.sh                 # service + proxy + panel user + panel_api
sudo ./uninstall.sh --purge-db      # also drop the client_panel database
sudo ./uninstall.sh --remove-app    # also delete /opt/client-panel
```
Never touches the VICIdial `asterisk` database, campaigns, leads or Asterisk config.

## Add a client
1. In VICIdial admin, create a **user group** for the client and set its **allowed campaigns**
   (`vicidial_user_groups.allowed_campaigns`, space-separated campaign ids, or `-ALL-CAMPAIGNS-`).
2. Create the client's login user (user_level 1–7) in that group. Agents are user_level 1.
3. In the panel **Owner → Agent limits per client**, set the max agents for the group.
4. (Optional) In **Owner → Campaign controls**, lock campaigns the client may not toggle and set the
   dial-level range they may use.
The client then signs in and sees only their allowed campaigns everywhere. New agents are forced to
set their own password on first login.

### Roles
- **Owner** = user_level ≥ 9: sees everything, manages limits, locks, global DNC, settings.
- **Client** = user_level < 9: scoped to their group's allowed campaigns.

## Roll back
- Code: `cd /opt/client-panel && git log --oneline` then `git checkout <previous-commit>` (or
  `git revert <commit>`), rebuild the frontend, restart the service.
- A campaign toggled by mistake: flip it back on the Campaigns screen (every change is in the
  change log with who/what/old/new/when and the client IP).
- DB migrations are additive (new tables/columns); rolling back code does not require dropping them.

## Safety notes
- This panel keeps campaigns inactive on test/staging VMs. Never point `.env` at production.
- Large (>5000-row) lead imports are gated by `BATCH_IMPORTS_ENABLED` and stay OFF until the batch
  DNC pre-filter is verified on the target server.
- See `../DEPLOY_PENDING.md` for the current staged-but-undeployed changes and their deploy steps.
