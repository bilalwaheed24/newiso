# VICIdial Client Panel (v0.1)

A simple web panel so clients who don't know VICIdial can run their dialer.
Runs **next to** VICIdial and never modifies any VICIdial files. It talks to the
`asterisk` database through a dedicated least-privilege MySQL user (`panel`).

## This version does
- **Login** against `vicidial_users` (active users only, plaintext `pass`).
- **Campaigns screen**: name, active status, hopper count, and an on/off switch
  that sets `vicidial_campaigns.active` to `Y`/`N`.
- **Audit log**: every on/off change (who, when, campaign, old/new value, IP) is
  written to `client_panel.campaign_toggle_log`.

## Layout
```
/opt/client-panel
  .env                 # secrets (DB user/pass, token secret) - NOT in git
  backend/main.py      # FastAPI app (API + serves the built frontend)
  backend/requirements.txt
  frontend/            # Vite + React source
  frontend/dist/       # built SPA (served by FastAPI) - NOT in git
```

## MySQL user (least privilege)
```
SELECT              on asterisk.vicidial_users
SELECT              on asterisk.vicidial_hopper
SELECT, UPDATE(active) on asterisk.vicidial_campaigns
SELECT, INSERT      on client_panel.campaign_toggle_log
```

## Run
```
cd /opt/client-panel
python3.11 -m uvicorn backend.main:app --host 0.0.0.0 --port 8080
# or: systemctl start client-panel
```
Open: http://192.168.122.94:8080

## Rebuild frontend after changes
```
cd /opt/client-panel/frontend
npm install
npm run build
```
