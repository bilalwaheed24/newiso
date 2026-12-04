# VICIdial Client Panel

A simple web panel so clients who don't know VICIdial can run their dialer.
It runs **next to** VICIdial and never modifies any VICIdial, Asterisk, dialplan
or carrier config. All writes go through a least-privilege MySQL user and an
**api-only** VICIdial user (`panel_api`); the panel's DB user cannot write to
`vicidial_users` at all.

Stack: **FastAPI** (Python 3.11) backend serving a built **React + Vite** SPA.
Served on port **8080**.

## Features

- **Login** — against `vicidial_users` (active users only). Session is a signed
  token in an **httpOnly, SameSite=Strict cookie** (not localStorage).
- **Roles** — `user_level 9` = **Owner** (sees everything); everyone else is a
  **Client** and only sees campaigns allowed in their user group
  (`vicidial_user_groups.allowed_campaigns`). Enforced on **every** API, server-side.
- **Campaigns** — on/off switch (accessible `role="switch"`, confirms before OFF),
  hopper count, and dial-level editing within owner-set limits.
- **Real-time** — agents (ready / in call / paused + time in status), live calls
  (outbound / inbound / waiting), today per campaign (calls / answered /
  transfers / sales). Read-only, auto-refresh every 5 s.
- **Calls** — inbound + outbound history with filters (phone, agent, outcome,
  date range, type) and paging. Recordings are **played/downloaded through the
  backend** with a login + campaign check (the recordings folder is never exposed
  to the web).
- **Leads** — CSV upload → preview → column mapping → import. Checks phone format,
  duplicates in the file and in the list. Imports via the Non-Agent `add_lead`
  API (with `duplicate_check`); above 5,000 rows it switches to a batch insert
  into `vicidial_list`. Shows added / duplicates / bad rows with a downloadable
  bad-rows CSV, plus per-list stats and empty-hopper warnings.
- **Users** — list / add agent / disable / reset password / (owner) reassign.
  Writes go through the Non-Agent API. Owner sets a **max agents per group**;
  adds are blocked above it.
- **Reports** — per-agent calls / talk time / sales with an outcome bar chart and
  a date-range picker; **CSV export** by campaign, outcomes and dates.
- **Owner area** — lock campaigns, set the client dial-level range per campaign,
  set agent limits, and view the **change log** (who / what / old → new / when).
- Every change from any screen is written to `client_panel.change_log`.
- Simple left menu, works on a phone.

## Install on a fresh ViciBox 12 (one script)

Copy this folder to `/opt/client-panel` on the ViciBox server, then:

```bash
cd /opt/client-panel
sudo bash install.sh
```

The script (safe to re-run) will:
1. Install packages (python3.11, nodejs, npm).
2. Generate `.env` with random secrets (kept on re-run) — **no passwords in code**.
3. Create the `client_panel` DB and tables.
4. Create the least-privilege MySQL user `panel` and its grants.
5. Create the api-only VICIdial user `panel_api` (functions: add_lead, add_user,
   update_user only).
6. Install Python deps and build the frontend.
7. Install + start the `client-panel` systemd service.
8. Open port 8080 in firewalld (if running).

Then open `http://<server-ip>:8080` and log in with a VICIdial user
(`user_level 9` for the full Owner view).

## Layout

```
/opt/client-panel
  install.sh              # one-script installer
  .env                    # secrets (git-ignored, mode 600)
  backend/main.py         # FastAPI app (API + serves the built SPA)
  backend/requirements.txt
  backend/db_setup.sql    # documented grants + tables (reference)
  frontend/               # Vite + React source
  frontend/dist/          # built SPA (git-ignored)
  deploy/client-panel.service
```

## Rebuild after frontend changes

```bash
cd /opt/client-panel/frontend && npm run build
sudo systemctl restart client-panel
```

## Security notes

- Secrets only in `.env` (mode 600, git-ignored).
- Panel MySQL user: read-only everywhere except `vicidial_campaigns.active`,
  `vicidial_campaigns.auto_dial_level`, and `INSERT` on `vicidial_list` (batch
  import). All user management is delegated to the `panel_api` user via the API.
- `panel_api` is `api_only_user` (cannot log into admin/agent) and limited to
  three functions.
- Recordings are streamed via the backend with auth + per-campaign check and a
  path-traversal guard.
- Auth cookie is httpOnly + SameSite=Strict.
