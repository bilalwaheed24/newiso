#!/bin/bash
#
# One-script installer for the VICIdial Client Panel on a fresh ViciBox 12.
# Run as root ON the ViciBox server (the one running VICIdial + MariaDB locally).
#
#   cd /opt/client-panel && sudo bash install.sh [--domain panel.example.com] [--email you@example.com]
#
# The panel listens on 127.0.0.1:8080 only and is published by Apache over HTTPS
# as its own name-based vhost (/etc/apache2/vhosts.d/client-panel.conf).
#   --domain  (or PANEL_DOMAIN=...)  public name of the panel. If it resolves to this
#             server, a Let's Encrypt certificate is obtained and auto-renewed.
#             Without it, the vhost is named client-panel.local and uses a
#             self-signed certificate (testing only; a warning is printed).
#   --email   (or PANEL_EMAIL=...)   Let's Encrypt account email (optional).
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
DEFAULT_NAME="client-panel.local"
VHOST_FILE="/etc/apache2/vhosts.d/client-panel.conf"
SSL_DIR="/etc/client-panel/ssl"
ACME_ROOT="/srv/www/client-panel-acme"

ARG_DOMAIN="${PANEL_DOMAIN:-}"; ARG_EMAIL="${PANEL_EMAIL:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --domain) ARG_DOMAIN="${2:-}"; shift 2 ;;
    --domain=*) ARG_DOMAIN="${1#*=}"; shift ;;
    --email) ARG_EMAIL="${2:-}"; shift 2 ;;
    --email=*) ARG_EMAIL="${1#*=}"; shift ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
done
if [ -n "$ARG_DOMAIN" ] && ! [[ "$ARG_DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
  echo "Invalid --domain: $ARG_DOMAIN"; exit 2
fi
if [ -n "$ARG_EMAIL" ] && ! [[ "$ARG_EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]]; then
  echo "Invalid --email: $ARG_EMAIL"; exit 2
fi

echo "==> VICIdial Client Panel installer"
[ "$(id -u)" = "0" ] || { echo "Please run as root."; exit 1; }
command -v mysql >/dev/null || { echo "mysql client not found — is this a ViciBox server?"; exit 1; }

# --- 1) OS packages (openSUSE / ViciBox) ---
echo "==> Installing packages (python3.11, nodejs, npm)…"
# libexpat1 is listed so it is upgraded too: a fresh ViciBox 12 ships libexpat1
# 2.4.4, and the current python311 needs a newer one (pyexpat/pip fail otherwise).
zypper --non-interactive install python311 python311-pip libexpat1 nodejs20 npm20 >/dev/null 2>&1 || \
  zypper --non-interactive install python311 python311-pip libexpat1 nodejs npm >/dev/null 2>&1 || true
command -v openssl >/dev/null || zypper --non-interactive install openssl >/dev/null 2>&1 || true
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
# the panel is only reached over HTTPS (Apache vhost), so the cookie is Secure
COOKIE_SECURE=1
LOGIN_MAX_FAILS=5
LOGIN_LOCK_SECS=900
RECORDINGS_DIR=/var/spool/asterisk/monitorDONE
ENV
fi
# set KEY=VALUE in .env (replace if present, append if not): re-runs never duplicate
env_set() {
  if grep -q "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi
}
# domain: --domain wins; otherwise keep the one from a previous run
PANEL_DOMAIN="${ARG_DOMAIN:-${PANEL_DOMAIN:-}}"
PANEL_EMAIL="${ARG_EMAIL:-${PANEL_EMAIL:-}}"
env_set COOKIE_SECURE 1
# shared secret Apache sends with every request, so only Apache may tell the panel the client IP
if ! grep -q "^PANEL_PROXY_SECRET=" "$ENV_FILE"; then env_set PANEL_PROXY_SECRET "$(openssl rand -hex 24)"; fi
PROXY_SECRET=$(grep "^PANEL_PROXY_SECRET=" "$ENV_FILE" | cut -d= -f2)
env_set PANEL_DOMAIN "$PANEL_DOMAIN"
env_set PANEL_EMAIL "$PANEL_EMAIL"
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
ALTER TABLE campaign_settings ADD COLUMN IF NOT EXISTS lock_dial_statuses TINYINT NOT NULL DEFAULT 0;
ALTER TABLE campaign_settings ADD COLUMN IF NOT EXISTS redial_min_hours DECIMAL(4,1) DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS redial_max_attempts TINYINT DEFAULT NULL;
CREATE TABLE IF NOT EXISTS list_reset_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, list_id BIGINT NOT NULL, reset_at DATETIME NOT NULL,
  panel_user VARCHAR(60) NOT NULL, KEY k_list_day (list_id, reset_at));
INSERT IGNORE INTO panel_settings (skey,svalue,updated_at) VALUES ('list_resets_per_day','1',NOW());
CREATE TABLE IF NOT EXISTS client_limits (
  user_group VARCHAR(40) NOT NULL PRIMARY KEY, max_campaigns INT DEFAULT NULL, max_lists INT DEFAULT NULL,
  list_id_min BIGINT DEFAULT NULL, list_id_max BIGINT DEFAULT NULL, allowed_templates VARCHAR(255) DEFAULT NULL,
  disabled TINYINT NOT NULL DEFAULT 0, updated_at DATETIME, updated_by VARCHAR(60));
ALTER TABLE client_limits ADD COLUMN IF NOT EXISTS max_bot_lines INT DEFAULT NULL;
ALTER TABLE client_limits ADD COLUMN IF NOT EXISTS allow_bot_toggle TINYINT NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS timezone VARCHAR(40) DEFAULT NULL;
CREATE TABLE IF NOT EXISTS archived_items (
  kind VARCHAR(20) NOT NULL, item_id VARCHAR(40) NOT NULL, archived_at DATETIME NOT NULL,
  archived_by VARCHAR(60) NOT NULL, data TEXT NULL, PRIMARY KEY (kind, item_id));
ALTER TABLE archived_items ADD COLUMN IF NOT EXISTS data TEXT NULL;
CREATE TABLE IF NOT EXISTS client_disable_log (
  user_group VARCHAR(40) NOT NULL, kind VARCHAR(20) NOT NULL, item_id VARCHAR(40) NOT NULL, at DATETIME NOT NULL,
  PRIMARY KEY (user_group, kind, item_id));
CREATE TABLE IF NOT EXISTS campaign_templates (
  template_id VARCHAR(8) NOT NULL PRIMARY KEY, name VARCHAR(40) NOT NULL, source_campaign_id VARCHAR(8) NOT NULL,
  notes VARCHAR(255), created_at DATETIME, created_by VARCHAR(60));
CREATE TABLE IF NOT EXISTS carrier_meta (
  carrier_id VARCHAR(15) NOT NULL PRIMARY KEY, host VARCHAR(253) NOT NULL, port INT NOT NULL DEFAULT 5060,
  auth VARCHAR(10) NOT NULL DEFAULT 'ip', username VARCHAR(64) NOT NULL DEFAULT '', codecs VARCHAR(40) NOT NULL DEFAULT 'ulaw',
  dtmf VARCHAR(10) NOT NULL DEFAULT 'rfc2833', prefix VARCHAR(6) NOT NULL, strip TINYINT NOT NULL DEFAULT 0,
  add_digits VARCHAR(10) NOT NULL DEFAULT '', created_at DATETIME, created_by VARCHAR(60), updated_at DATETIME, updated_by VARCHAR(60));
INSERT IGNORE INTO panel_settings (skey,svalue,updated_at) VALUES ('carrier_apply','0',NOW());
-- Client Panel v1: changes made by the automated test suites are marked, so client History can hide them
ALTER TABLE change_log ADD COLUMN IF NOT EXISTS source VARCHAR(10) NULL DEFAULT NULL;
SQL

# --- 4) Panel MySQL user (least privilege) ---
echo "==> Creating MySQL user 'panel' and grants"
for H in localhost 127.0.0.1; do
  mysql -e "CREATE USER IF NOT EXISTS 'panel'@'$H' IDENTIFIED BY '$PANEL_DB_PASS';"
  mysql -e "
    GRANT SELECT ON $DB_NAME.vicidial_users TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_hopper TO 'panel'@'$H';
    GRANT SELECT, UPDATE (active) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT UPDATE (auto_dial_level, campaign_name, campaign_description, dial_statuses, lead_order) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE (script_name, script_comments, script_text, active) ON $DB_NAME.vicidial_scripts TO 'panel'@'$H';
    GRANT UPDATE (campaign_script) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE (allowed_campaigns) ON $DB_NAME.vicidial_user_groups TO 'panel'@'$H';
    GRANT INSERT ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT INSERT ON $DB_NAME.vicidial_campaign_stats TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $DB_NAME.vicidial_campaign_statuses TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $DB_NAME.vicidial_campaign_hotkeys TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE (active) ON $DB_NAME.vicidial_lists TO 'panel'@'$H';
    GRANT UPDATE (campaign_id) ON $DB_NAME.vicidial_lists TO 'panel'@'$H';
    GRANT UPDATE (closer_campaigns) ON $DB_NAME.vicidial_campaigns TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $DB_NAME.vicidial_list TO 'panel'@'$H';
    GRANT UPDATE (first_name, last_name, phone_number, status, called_since_last_reset) ON $DB_NAME.vicidial_list TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE, DELETE ON $DB_NAME.vicidial_lead_recycle TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_campaign_statuses TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_live_agents TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_auto_calls TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_closer_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.recording_log TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_statuses TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE, DELETE ON $DB_NAME.vicidial_pause_codes TO 'panel'@'$H';
    GRANT SELECT ON $DB_NAME.vicidial_call_times TO 'panel'@'$H';
    GRANT SELECT, UPDATE (status, number_of_lines, campaign_id) ON $DB_NAME.vicidial_remote_agents TO 'panel'@'$H';
    GRANT SELECT (group_id, group_name, active, call_time_id, after_hours_action) ON $DB_NAME.vicidial_inbound_groups TO 'panel'@'$H';
    GRANT SELECT (did_pattern, did_description, did_active, did_route, group_id, record_call) ON $DB_NAME.vicidial_inbound_dids TO 'panel'@'$H';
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
    GRANT SELECT, INSERT, UPDATE, DELETE ON $PANEL_DB.user_login TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $PANEL_DB.list_reset_log TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE ON $PANEL_DB.client_limits TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE, DELETE ON $PANEL_DB.archived_items TO 'panel'@'$H';
    GRANT SELECT, INSERT, DELETE ON $PANEL_DB.client_disable_log TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $PANEL_DB.campaign_templates TO 'panel'@'$H';
    GRANT SELECT, INSERT, UPDATE ON $PANEL_DB.carrier_meta TO 'panel'@'$H';
    GRANT SELECT, INSERT ON $DB_NAME.vicidial_server_carriers TO 'panel'@'$H';
    GRANT UPDATE (carrier_name, carrier_description, registration_string, account_entry, dialplan_entry, server_ip, active) ON $DB_NAME.vicidial_server_carriers TO 'panel'@'$H';
    GRANT SELECT (call_date, channel, dialstatus, sip_hangup_cause, sip_hangup_reason) ON $DB_NAME.vicidial_carrier_log TO 'panel'@'$H';
    GRANT SELECT (server_ip, active_asterisk_server), UPDATE (rebuild_conf_files) ON $DB_NAME.servers TO 'panel'@'$H';"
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
   ' add_lead add_user update_user copy_user ', '1')
ON DUPLICATE KEY UPDATE
  pass='$API_PASS', user_level=8, active='Y', vdc_agent_api_access='1',
  modify_leads='1', modify_users='1',
  api_allowed_functions=' add_lead add_user update_user copy_user ', api_only_user='1';"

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

# --- 8) Apache HTTPS vhost (own file; ViciBox's vhosts are not touched) ---
SERVER_NAME="${PANEL_DOMAIN:-$DEFAULT_NAME}"
echo "==> Apache HTTPS vhost for $SERVER_NAME"
for m in proxy proxy_http headers ssl rewrite; do a2enmod -q "$m" >/dev/null 2>&1 || a2enmod "$m" >/dev/null 2>&1 || true; done
mkdir -p "$ACME_ROOT/.well-known/acme-challenge" "$SSL_DIR"

write_vhost() {  # $1 = cert file, $2 = key file
  local tmp; tmp=$(mktemp)
  cat > "$tmp" <<VHOST
# VICIdial Client Panel — managed by /opt/client-panel/install.sh, removed by uninstall.sh.
# Do not edit: re-running install.sh rewrites this file.
<VirtualHost *:80>
    ServerName $SERVER_NAME
    # Let's Encrypt HTTP-01 challenge (webroot); everything else goes to HTTPS
    Alias /.well-known/acme-challenge/ $ACME_ROOT/.well-known/acme-challenge/
    <Directory "$ACME_ROOT/.well-known/acme-challenge">
        Require all granted
    </Directory>
    RewriteEngine On
    RewriteCond %{REQUEST_URI} !^/\.well-known/acme-challenge/
    RewriteRule ^ https://%{HTTP_HOST}%{REQUEST_URI} [R=301,L]
</VirtualHost>

<VirtualHost *:443>
    ServerName $SERVER_NAME
    SSLEngine on
    SSLCertificateFile $1
    SSLCertificateKeyFile $2
    SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1

    ProxyPreserveHost On
    ProxyRequests Off
    RequestHeader set X-Forwarded-Proto "https"
    # the panel trusts only these two (never X-Forwarded-For): Apache overwrites whatever the client sent
    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"
    RequestHeader set X-Panel-Proxy "$PROXY_SECRET"
    ProxyPass        / http://127.0.0.1:$PORT/ retry=0
    ProxyPassReverse / http://127.0.0.1:$PORT/

    Header always set Strict-Transport-Security "max-age=31536000"
    Header always set X-Frame-Options "DENY"
    Header always set X-Content-Type-Options "nosniff"

    ErrorLog /var/log/apache2/client-panel_error_log
    CustomLog /var/log/apache2/client-panel_access_log combined
</VirtualHost>
VHOST
  install -m 600 "$tmp" "$VHOST_FILE"; rm -f "$tmp"
}

apache_reload() {
  if apachectl -t >/dev/null 2>&1; then
    systemctl reload apache2 2>/dev/null || systemctl restart apache2
  else
    echo "    ERROR: Apache config test failed:"; apachectl -t 2>&1 | sed 's/^/      /'
    rm -f "$VHOST_FILE"; systemctl reload apache2 2>/dev/null || true
    echo "    Removed $VHOST_FILE so VICIdial keeps working."; exit 1
  fi
}

# self-signed certificate for $SERVER_NAME (kept on re-run if the name matches)
SELF_CRT="$SSL_DIR/$SERVER_NAME.crt"; SELF_KEY="$SSL_DIR/$SERVER_NAME.key"
if [ ! -s "$SELF_CRT" ] || [ ! -s "$SELF_KEY" ]; then
  openssl req -x509 -nodes -newkey rsa:2048 -days 825 -subj "/CN=$SERVER_NAME" \
    -addext "subjectAltName=DNS:$SERVER_NAME" -keyout "$SELF_KEY" -out "$SELF_CRT" >/dev/null 2>&1
  chmod 600 "$SELF_KEY"
fi

CERT_MODE="self-signed"
LE_DIR="/etc/letsencrypt/live/$SERVER_NAME"
if [ -n "$PANEL_DOMAIN" ]; then
  # does the domain point to this server? (local addresses + public address)
  DNS_IPS=$(getent ahostsv4 "$PANEL_DOMAIN" 2>/dev/null | awk '{print $1}' | sort -u || true)
  MY_IPS=$(ip -4 -o addr show | awk '{split($4,a,"/"); print a[1]}')
  PUB_IP=$(curl -s --max-time 5 https://api.ipify.org 2>/dev/null || true)
  POINTS_HERE=0
  for d in $DNS_IPS; do
    for m in $MY_IPS $PUB_IP; do if [ "$d" = "$m" ]; then POINTS_HERE=1; fi; done
  done
  if [ -s "$LE_DIR/fullchain.pem" ]; then
    CERT_MODE="letsencrypt"
  elif [ "$POINTS_HERE" = 1 ]; then
    echo "==> $PANEL_DOMAIN points to this server; requesting a Let's Encrypt certificate"
    zypper --non-interactive install python3-certbot >/dev/null 2>&1 || true
    # vhost with the self-signed cert first, so port 80 serves the challenge
    write_vhost "$SELF_CRT" "$SELF_KEY"; apache_reload
    if [ -n "$PANEL_EMAIL" ]; then EM=(--email "$PANEL_EMAIL"); else EM=(--register-unsafely-without-email); fi
    if certbot certonly --webroot -w "$ACME_ROOT" -d "$PANEL_DOMAIN" --non-interactive --agree-tos "${EM[@]}" \
         --deploy-hook "systemctl reload apache2"; then
      CERT_MODE="letsencrypt"
    else
      echo "    WARNING: certbot failed; falling back to the self-signed certificate."
    fi
  else
    echo "    WARNING: $PANEL_DOMAIN does not resolve to this server (DNS: ${DNS_IPS:-none})."
    echo "    Using a self-signed certificate. Fix DNS, then re-run install.sh to get Let's Encrypt."
  fi
fi

if [ "$CERT_MODE" = "letsencrypt" ]; then
  write_vhost "$LE_DIR/fullchain.pem" "$LE_DIR/privkey.pem"
  # auto-renew: our own timer (twice a day; certbot only renews when due)
  cat > /etc/systemd/system/client-panel-certbot.service <<'UNIT'
[Unit]
Description=Renew the Client Panel Let's Encrypt certificate
[Service]
Type=oneshot
ExecStart=/usr/bin/certbot renew --quiet --deploy-hook "systemctl reload apache2"
UNIT
  cat > /etc/systemd/system/client-panel-certbot.timer <<'UNIT'
[Unit]
Description=Twice-daily renewal check for the Client Panel certificate
[Timer]
OnCalendar=*-*-* 03,15:17:00
RandomizedDelaySec=1h
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now client-panel-certbot.timer >/dev/null 2>&1
else
  write_vhost "$SELF_CRT" "$SELF_KEY"
fi
apache_reload

# --- 9) firewall: 8080 must not be public (backend is on 127.0.0.1 anyway) ---
# On ViciBox, VB-firewall (cron, @reboot and every 6h) loads the VoIP blacklist
# into firewalld, which then stays busy at 100% CPU for minutes and does not
# answer firewall-cmd. So: try the live daemon with a timeout, and also fix the
# permanent config offline, which the next reload/reboot applies.
if systemctl is-active --quiet firewalld; then
  echo "==> firewalld: removing any 8080 rule; 80/443 are served by Apache"
  timeout 60 firewall-cmd --remove-port=${PORT}/tcp --permanent >/dev/null 2>&1 || true
  timeout 60 firewall-cmd --remove-port=${PORT}/tcp >/dev/null 2>&1 || true
  if grep -q "port=\"${PORT}\"" /etc/firewalld/zones/*.xml 2>/dev/null; then
    firewall-offline-cmd --remove-port=${PORT}/tcp >/dev/null 2>&1 || \
      sed -i "/<port port=\"${PORT}\" protocol=\"tcp\"\/>/d" /etc/firewalld/zones/*.xml
  fi
fi

IP=$(ip -4 route get 1 2>/dev/null | awk '{print $7; exit}')
echo
echo "==> Done."
echo "    Panel:  https://${SERVER_NAME}/"
if [ "$CERT_MODE" = "self-signed" ]; then
  echo
  echo "    !!! WARNING: SELF-SIGNED CERTIFICATE — for testing only. Browsers will warn. !!!"
  if [ -z "$PANEL_DOMAIN" ]; then
    echo "    No --domain given, so the panel is at https://${SERVER_NAME}/ — add this line to"
    echo "    the hosts file of the PC you browse from:   ${IP:-<server-ip>}  ${SERVER_NAME}"
  fi
  echo "    For production: point a DNS name at this server and re-run:"
  echo "      sudo bash install.sh --domain panel.example.com --email you@example.com"
fi
echo "    Log in with a VICIdial user (user_level 9 = Owner)."
systemctl is-active client-panel >/dev/null && echo "    Service: active" || echo "    Service: NOT active — check: journalctl -u client-panel"
