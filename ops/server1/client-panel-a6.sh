#!/bin/bash
# A6: wait for panel.tacitusllc.com DNS, then get a Let's Encrypt cert for the panel vhost.
# Runs from client-panel-a6.timer every 10 min; disables itself when done. Log: /var/log/client-panel-a6.log
set -u
DOMAIN=panel.tacitusllc.com
MYIP=95.217.114.112
VHOST=/etc/apache2/vhosts.d/client-panel.conf
ACME=/srv/www/client-panel-acme
LOG=/var/log/client-panel-a6.log
BK=/root/before-changes/20261215
exec >>"$LOG" 2>&1
IPS=$(getent ahostsv4 "$DOMAIN" | awk '{print $1}' | sort -u | tr '\n' ' ')
if ! echo " $IPS " | grep -q " $MYIP "; then echo "$(date '+%F %T') DNS not ready (${IPS:-none})"; exit 0; fi
echo "$(date '+%F %T') DNS ok ($IPS), requesting certificate"
mkdir -p "$ACME"
if ! certbot certonly --webroot -w "$ACME" -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email; then
  echo "$(date '+%F %T') certbot failed, will retry next run"; exit 0; fi
LE=/etc/letsencrypt/live/$DOMAIN
[ -s "$LE/fullchain.pem" ] || { echo "no cert files"; exit 0; }
cp -p "$VHOST" "$BK/client-panel.conf.before-a6"
sed -i "s#SSLCertificateFile .*#SSLCertificateFile $LE/fullchain.pem#; s#SSLCertificateKeyFile .*#SSLCertificateKeyFile $LE/privkey.pem#" "$VHOST"
if ! apachectl configtest; then
  echo "configtest failed, restoring vhost"; cp -p "$BK/client-panel.conf.before-a6" "$VHOST"; exit 1; fi
systemctl reload apache2
cat > /etc/systemd/system/client-panel-certbot.service <<'UNIT'
[Unit]
Description=Renew the client panel Let's Encrypt certificate
[Service]
Type=oneshot
ExecStart=/usr/bin/certbot renew --quiet --deploy-hook "systemctl reload apache2"
UNIT
cat > /etc/systemd/system/client-panel-certbot.timer <<'UNIT'
[Unit]
Description=Twice-daily certbot renew for the client panel
[Timer]
OnCalendar=*-*-* 03,15:17:00
RandomizedDelaySec=1800
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now client-panel-certbot.timer
echo "- A6 done $(date '+%F %T'): Let's Encrypt cert for $DOMAIN installed in $VHOST (backup $BK/client-panel.conf.before-a6), apache reloaded, client-panel-certbot.timer enabled" >> "$BK/CHANGELOG.md"
echo "$(date '+%F %T') A6 done"
systemctl disable --now client-panel-a6.timer
