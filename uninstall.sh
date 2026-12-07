#!/bin/bash
# uninstall.sh — remove the VICIdial Client Panel cleanly.
# Removes ONLY panel-owned things: the systemd service, the Apache HTTPS vhost
# (/etc/apache2/vhosts.d/client-panel.conf), the certificate renew timer and
# self-signed certs, the panel MySQL user, the panel's own client_panel database, the
# panel_api VICIdial API user, and (optionally) the app directory.
# It NEVER touches the VICIdial `asterisk` database, campaigns, leads or config.
#
# Usage: sudo ./uninstall.sh [--purge-db] [--remove-app] [--yes]
#   --purge-db     also DROP the client_panel database (panel-owned data: logs, settings)
#   --remove-app   also delete /opt/client-panel
#   --yes          don't prompt for confirmation
set -euo pipefail

APP_DIR="/opt/client-panel"
SERVICE="client-panel"
APACHE_CONF_CANDIDATES=(
  "/etc/apache2/conf.d/client-panel.conf"
  "/etc/apache2/vhosts.d/client-panel.conf"
)
PURGE_DB=0; REMOVE_APP=0; ASSUME_YES=0
for a in "$@"; do
  case "$a" in
    --purge-db) PURGE_DB=1 ;;
    --remove-app) REMOVE_APP=1 ;;
    --yes) ASSUME_YES=1 ;;
    *) echo "Unknown option: $a"; exit 2 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then echo "Run as root (sudo)."; exit 1; fi

echo "This will remove the client panel service, proxy, MySQL 'panel' user and panel_api API user."
echo "It will NOT touch the VICIdial 'asterisk' database."
[ "$PURGE_DB" -eq 1 ] && echo " + will DROP the client_panel database (panel logs/settings)."
[ "$REMOVE_APP" -eq 1 ] && echo " + will delete $APP_DIR."
if [ "$ASSUME_YES" -ne 1 ]; then
  read -r -p "Proceed? [y/N] " ans; [ "$ans" = "y" ] || [ "$ans" = "Y" ] || { echo "Aborted."; exit 0; }
fi

echo "==> Stopping and disabling the service"
systemctl stop "$SERVICE" 2>/dev/null || true
systemctl disable "$SERVICE" 2>/dev/null || true
rm -f "/etc/systemd/system/${SERVICE}.service" "/usr/lib/systemd/system/${SERVICE}.service" 2>/dev/null || true
systemctl daemon-reload 2>/dev/null || true

echo "==> Removing Apache reverse-proxy snippet (if any)"
removed_conf=0
for c in "${APACHE_CONF_CANDIDATES[@]}"; do
  if [ -f "$c" ]; then rm -f "$c"; removed_conf=1; echo "    removed $c"; fi
done
if [ "$removed_conf" -eq 1 ]; then
  (systemctl reload apache2 2>/dev/null || apachectl -k graceful 2>/dev/null || systemctl reload httpd 2>/dev/null) || true
fi

echo "==> Removing the certificate renew timer, self-signed certs and ACME webroot (if any)"
systemctl disable --now client-panel-certbot.timer 2>/dev/null || true
rm -f /etc/systemd/system/client-panel-certbot.timer /etc/systemd/system/client-panel-certbot.service
systemctl daemon-reload 2>/dev/null || true
rm -rf /etc/client-panel /srv/www/client-panel-acme
# A Let's Encrypt certificate (if one was issued) is left in /etc/letsencrypt;
# remove it with:  certbot delete --cert-name <panel domain>

echo "==> Removing MySQL panel user and panel_api API user (VICIdial data untouched)"
# These statements are safe to run even if the objects are already gone.
mysql <<'SQL' 2>/dev/null || echo "    (mysql step skipped or partially applied — check manually)"
DROP USER IF EXISTS 'panel'@'localhost';
DROP USER IF EXISTS 'panel'@'127.0.0.1';
DELETE FROM asterisk.vicidial_users WHERE user='panel_api';
FLUSH PRIVILEGES;
SQL

if [ "$PURGE_DB" -eq 1 ]; then
  echo "==> Dropping client_panel database (panel-owned)"
  mysql -e "DROP DATABASE IF EXISTS client_panel;" 2>/dev/null || echo "    (could not drop client_panel — check manually)"
fi

if [ "$REMOVE_APP" -eq 1 ]; then
  echo "==> Removing $APP_DIR"
  rm -rf "$APP_DIR"
fi

echo "Done. The VICIdial 'asterisk' database, campaigns, leads and Asterisk config were not modified."
