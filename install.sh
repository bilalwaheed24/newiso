#!/bin/bash
#
# One-script installer for the VICIdial Client Panel on a fresh ViciBox 12.
# Run as root ON the ViciBox server (the one running VICIdial + MariaDB locally).
#
#   cd /opt/client-panel && sudo bash install.sh
#
# It is safe to re-run: an existing .env (with its passwords) is kept, tables
# use CREATE IF NOT EXISTS, and grants/users are upserted. It never changes
# Asterisk, dialplan or carrier config, and never touches production.
#
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$APP_DIR/.env"
DB_NAME="asterisk"          # VICIdial DB (local)
PANEL_DB="client_panel"     # the panel's own DB
PORT="8080"

echo "==> VICIdial Client Panel installer"
[ "$(id -u)" = "0" ] || { echo "Please run as root."; exit 1; }
command -v mysql >/dev/null || { echo "mysql client not found — is this a ViciBox server?"; exit 1; }

# --- 1) OS packages (openSUSE / ViciBox) ---
echo "==> Installing packages (python3.11, nodejs, npm)…"
# libexpat1 is listed so it is upgraded too: a fresh ViciBox 12 ships libexpat1
# 2.4.4, and the current python311 needs a newer one (pyexpat/pip fail otherwise).
zypper --non-interactive install python311 python311-pip libexpat1 nodejs20 npm20 >/dev/null 2>&1 || \
  zypper --non-interactive install python311 python311-pip libexpat1 nodejs npm >/dev/null 2>&1 || true
PY=$(command -v python3.11 || command -v python3)

# --- 2) .env (generate once; keep on re-run) ---
if [ -f "$ENV_FILE" ]; then
  echo "==> Keeping existing .env"
  # shellcheck disable=SC1090
  set -a; . "$ENV_FILE"; set +a
  PANEL_DB_PASS="${DB_PASS}"
  API_PASS="${PANEL_API_PASS}"
else
  echo "==> Generating .env with random secrets"
  PANEL_DB_PASS=$(openssl rand -hex 16)
  API_PASS=$(openssl rand -hex 16)
  JWT=$(openssl rand -hex 32)
  cat > "$ENV_FILE" <<ENV
# DB access for the panel (least-privilege MySQL user)
DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=$DB_NAME
DB_USER=panel
DB_PASS=$PANEL_DB_PASS
PANEL_DB=$PANEL_DB
# app
JWT_SECRET=$JWT
PANEL_PORT=$PORT
# VICIdial Non-Agent API (lead import + user mgmt), api-only user
PANEL_API_USER=panel_api
PANEL_API_PASS=$API_PASS
VICI_API_URL=http://127.0.0.1/vicidial/non_agent_api.php
BATCH_THRESHOLD=5000
# large (>BATCH_THRESHOLD) imports stay off until the batch DNC pre-filter is verified
BATCH_IMPORTS_ENABLED=0
# security: set COOKIE_SECURE=1 in production (HTTPS via Apache proxy)
COOKIE_SECURE=0
LOGIN_MAX_FAILS=5
LOGIN_LOCK_SECS=900
RECORDINGS_DIR=/var/spool/asterisk/monitorDONE
ENV
fi
chmod 600 "$ENV_FILE"

# --- 3) Panel DB + tables ---
echo "==> Creating panel DB and tables"
mysql -e "CREATE DATABASE IF NOT EXISTS $PANEL_DB;"
mysql "$PANEL_DB" <<'SQL'
CREATE TABLE IF NOT EXISTS campaign_toggle_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, changed_at DATETIME NOT NULL,
  panel_user VARCHAR(60) NOT NULL, campaign_id VARCHAR(20) NOT NULL, campaign_name VARCHAR(100),
  old_value CHAR(1), new_value CHAR(1), client_ip VARCHAR(45), KEY k_changed (changed_at));
CREATE TABLE IF NOT EXISTS change_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, changed_at DATETIME NOT NULL,
  panel_user VARCHAR(60) NOT NULL, area VARCHAR(30) NOT NULL, action VARCHAR(40) NOT NULL,
  target VARCHAR(100), old_value VARCHAR(255), new_value VARCHAR(255), client_ip VARCHAR(45),
  KEY k_when (changed_at), KEY k_area (area));
CREATE TABLE IF NOT EXISTS agent_limits (
  user_group VARCHAR(40) NOT NULL PRIMARY KEY, max_agents INT NOT NULL DEFAULT 0,
  updated_at DATETIME, updated_by VARCHAR(60));
CREATE TABLE IF NOT EXISTS campaign_settings (
  campaign_id VARCHAR(20) NOT NULL PRIMARY KEY, locked TINYINT NOT NULL DEFAULT 0,
  dial_min DECIMAL(4,2) DEFAULT NULL, dial_max DECIMAL(4,2) DEFAULT NULL,
  updated_at DATETIME, updated_by VARCHAR(60));
CREATE TABLE IF NOT EXISTS panel_settings (
  skey VARCHAR(40) NOT NULL PRIMARY KEY, svalue VARCHAR(100),
  updated_at DATETIME, updated_by VARCHAR(60));
INSERT IGNORE INTO panel_settings (skey,svalue,updated_at) VALUES ('stuck_minutes','10',NOW());
INSERT IGNORE INTO panel_settings (skey,svalue,updated_at) VALUES ('service_level_seconds','20',NOW());
CREATE TABLE IF NOT EXISTS force_pw_change (
  panel_user VARCHAR(20) NOT NULL PRIMARY KEY, created_at DATETIME);
CREATE TABLE IF NOT EXISTS user_login (
  panel_user VARCHAR(20) NOT NULL PRIMARY KEY, last_login DATETIME, last_ip VARCHAR(45));
SQL

# --- 4) Panel MySQL user (least privilege) ---
echo "==> Creating MySQL user 'panel' and grants"
for H in localhost 127.0.0.1; do
  mysql -e "CREATE USER IF NOT EXISTS 'panel'@'$H' IDENTIFIED BY '$PANEL_DB_PASS';"
  mysql -e "
    GRANT SELECT ON $DB_NAME.vicidial_users TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_hopper TO 'panel'@'$H';
    GRANT SELECT, UPDATE (active) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT UPDATE (auto_dial_level) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_user_groups TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_lists TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $DB_NAME.vicidial_list TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_live_agents TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_auto_calls TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_closer_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.recording_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_statuses TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_pause_codes TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_remote_agents TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_agent_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_user_log TO 'panel'@'$H';
    GRANT UPDATE (mobile_number) ON $DB_NAME.vicidial_users TO 'panel'@'$H';
    GRANT SELECT, INSERT, DELETE ON $DB_NAME.vicidial_dnc TO 'panel'@'$H';
    GRANT SELECT, INSERT, DELETE ON $DB_NAME.vicidial_campaign_dnc TO 'panel'@'$H';
    GRANT INSERT ON $DB_NAME.vicidial_dnc_log TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $PANEL_DB.campaign_toggle_log TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $PANEL_DB.change_log TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE ON $PANEL_DB.agent_limits TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE ON $PANEL_DB.campaign_settings TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE ON $PANEL_DB.panel_settings TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE, DELETE ON $PANEL_DB.force_pw_change TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE, DELETE ON $PANEL_DB.user_login TO 'panel'@'$H';"
done
mysql -e "FLUSH PRIVILEGES;"

# --- 5) VICIdial api-only user for the Non-Agent API (lead import + user mgmt) ---
echo "==> Creating VICIdial api-only user 'panel_api'"
mysql "$DB_NAME" -e "
INSERT INTO vicidial_users
  (user, pass, full_name, user_level, active, user_group, vdc_agent_api_access,
   modify_leads, modify_users, api_allowed_functions, api_only_user)
VALUES
  ('panel_api', '$API_PASS', 'Panel API', 8, 'Y', 'ADMIN', '1', '1', '1',
   ' add_lead add_user update_user ', '1')
ON DUPLICATE KEY UPDATE
  pass='$API_PASS', user_level=8, active='Y', vdc_agent_api_access='1',
  modify_leads='1', modify_users='1',
  api_allowed_functions=' add_lead add_user update_user ', api_only_user='1';"

# --- 6) Python deps + frontend build ---
echo "==> Installing Python deps"
"$PY" -m pip install -q -r "$APP_DIR/backend/requirements.txt"
echo "==> Building frontend"
( cd "$APP_DIR/frontend" && npm install --no-audit --no-fund >/dev/null 2>&1 && npm run build >/dev/null )

# --- 7) systemd service ---
echo "==> Installing systemd service"
install -m 644 "$APP_DIR/deploy/client-panel.service" /etc/systemd/system/client-panel.service
systemctl daemon-reload
systemctl enable client-panel >/dev/null 2>&1 || true
systemctl restart client-panel
sleep 2

# --- 8) firewall (open the panel port if firewalld is running) ---
# On ViciBox, VB-firewall (cron, @reboot and every 6h) loads the VoIP blacklist
# into firewalld, which then stays busy at 100% CPU for many minutes and does not
# answer firewall-cmd. So: try the live daemon with a timeout; if it is busy,
# write the port into the permanent config offline, which the next firewalld
# reload or reboot applies.
if systemctl is-active --quiet firewalld; then
  echo "==> Opening port $PORT/tcp in firewalld"
  if timeout 60 firewall-cmd --add-port=${PORT}/tcp --permanent >/dev/null 2>&1 && \
     timeout 120 firewall-cmd --reload >/dev/null 2>&1; then
    echo "    port $PORT open"
  elif firewall-offline-cmd --add-port=${PORT}/tcp >/dev/null 2>&1 || \
       grep -q "port=\"${PORT}\"" /etc/firewalld/zones/public.xml 2>/dev/null; then
    echo "    firewalld is busy (ViciBox VoIP blacklist load); port $PORT saved to the"
    echo "    permanent config and opens on the next reload/reboot. To open it now"
    echo "    once firewalld is idle:  firewall-cmd --reload"
  else
    echo "    WARNING: could not open port $PORT in firewalld."
    echo "    Fix:  firewall-cmd --add-port=${PORT}/tcp --permanent && firewall-cmd --reload"
  fi
fi

IP=$(ip -4 route get 1 2>/dev/null | awk '{print $7; exit}')
echo
echo "==> Done. Panel is running."
echo "    Local:  http://127.0.0.1:${PORT}"
[ -n "${IP:-}" ] && echo "    Host:   http://${IP}:${PORT}"
echo "    Log in with a VICIdial user (user_level 9 = Owner)."
systemctl is-active client-panel >/dev/null && echo "    Service: active" || echo "    Service: NOT active — check: journalctl -u client-panel"
