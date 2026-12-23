#!/bin/bash
# Pre-handover check for the VICIdial Client Panel. READ-ONLY: changes nothing,
# prints no passwords or secrets (it only says whether something is set / default).
# Run on the dialer as root:  bash ops/prehandover_check.sh
# Exit code: 0 = no FAIL lines, 1 = at least one FAIL.
set -u
PANEL_DIR="${PANEL_DIR:-/opt/client-panel}"
ENV_FILE="$PANEL_DIR/.env"
VHOST="${PANEL_VHOST:-/etc/apache2/vhosts.d/client-panel.conf}"
fails=0; warns=0
ok()   { echo "OK    $*"; }
warn() { echo "WARN  $*"; warns=$((warns+1)); }
fail() { echo "FAIL  $*"; fails=$((fails+1)); }
q()    { mysql -N -B asterisk -e "$1" 2>/dev/null; }
envval() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2-; }

echo "== Client groups and manager logins"
# Level 7-8 users in a group that sees all campaigns, or in a group that is not a registered client.
rows=$(q "SELECT u.user, u.user_level, u.user_group,
            IF(g.allowed_campaigns LIKE '%-ALL-CAMPAIGNS-%' OR u.user_group IN ('ADMIN','---ALL---'),'all-campaigns','not-registered')
          FROM vicidial_users u
          LEFT JOIN vicidial_user_groups g ON g.user_group=u.user_group
          LEFT JOIN client_panel.client_limits cl ON cl.user_group=u.user_group
          WHERE u.user_level BETWEEN 7 AND 8 AND u.active='Y'
            AND u.user NOT IN ('panel_api','VDAD','VDCL')
            AND (cl.user_group IS NULL OR g.allowed_campaigns LIKE '%-ALL-CAMPAIGNS-%' OR u.user_group IN ('ADMIN','---ALL---'))")
if [ -z "$rows" ]; then ok "every active level 7-8 login is in a registered client group"
else
  while IFS=$'\t' read -r u l g why; do
    warn "manager login $u (level $l) is in group $g ($why): it cannot sign in to the panel; move it to a client group or lower its level"
  done <<< "$rows"
fi
allg=$(q "SELECT user_group FROM vicidial_user_groups WHERE allowed_campaigns LIKE '%-ALL-CAMPAIGNS-%' AND user_group NOT IN ('ADMIN','---ALL---')" | tr '\n' ' ')
[ -n "$allg" ] && warn "groups that see all campaigns (never clients): $allg" || ok "no extra all-campaign groups"
# max_agents lives in agent_limits
noagentlim=$(q "SELECT cl.user_group FROM client_panel.client_limits cl LEFT JOIN client_panel.agent_limits a ON a.user_group=cl.user_group WHERE a.user_group IS NULL" | tr '\n' ' ')
notready=$(q "SELECT user_group FROM client_panel.client_limits WHERE timezone IS NULL OR list_id_min IS NULL OR list_id_max IS NULL" | tr '\n' ' ')
[ -n "$notready" ] && warn "clients without time zone or list range (see Owner area -> Checklist): $notready" || ok "every client has a time zone and list range"
[ -n "$noagentlim" ] && warn "clients without a max-agents limit: $noagentlim" || ok "every client has a max-agents limit"

echo "== Test and default accounts"
zz=$(q "SELECT user FROM vicidial_users WHERE user LIKE 'zz\\_%' AND active='Y'" | tr '\n' ' ')
[ -n "$zz" ] && fail "test logins still active (disable before handover): $zz" || ok "no active zz_* test logins"
d6666=$(q "SELECT COUNT(*) FROM vicidial_users WHERE user='6666' AND active='Y' AND pass='1234'")
[ "${d6666:-0}" != "0" ] && fail "VICIdial admin 6666 still has the install default password" || ok "admin 6666 does not use the install default password"
hashed=$(q "SELECT pass_hash_enabled FROM system_settings LIMIT 1")
[ "$hashed" = "1" ] && fail "pass_hash_enabled=1: the panel cannot sign anyone in (see README)" || ok "pass_hash_enabled=0 (panel sign-in works)"

echo "== Asterisk manager (AMI)"
if [ -r /etc/asterisk/manager.conf ]; then
  defaults=$(awk '/^\[/{s=$0} /^secret *= *1234 *$/{print s}' /etc/asterisk/manager.conf | tr '\n' ' ')
  [ -n "$defaults" ] && warn "AMI users still on the install default secret: $defaults (change only together with the bot team)" || ok "no AMI user on the install default secret"
  bind=$(awk -F= '/^bindaddr/{gsub(/ /,"",$2); print $2}' /etc/asterisk/manager.conf | head -1)
  [ "$bind" = "127.0.0.1" ] && ok "AMI listens on 127.0.0.1 only" || warn "AMI bindaddr is '${bind:-0.0.0.0}': make sure the firewall blocks 5038 from outside"
fi

echo "== Panel service"
[ -f "$ENV_FILE" ] || fail "$ENV_FILE missing"
perm=$(stat -c %a "$ENV_FILE" 2>/dev/null); [ "$perm" = "600" ] && ok ".env is mode 600" || fail ".env mode is $perm (want 600)"
[ -n "$(envval PANEL_PROXY_SECRET)" ] && ok "PANEL_PROXY_SECRET is set" || fail "PANEL_PROXY_SECRET missing: client IPs in logs will all be 127.0.0.1"
[ "$(envval PANEL_API_DOCS)" = "1" ] && warn "PANEL_API_DOCS=1: /docs and /openapi.json are public" || ok "API docs are off"
[ "$(envval COOKIE_SECURE)" = "1" ] || [ "$(envval COOKIE_SECURE)" = "true" ] && ok "session cookie is Secure" || warn "COOKIE_SECURE is not on"
if [ -f "$VHOST" ]; then
  vp=$(stat -c %a "$VHOST"); [ "$vp" = "600" ] && ok "vhost is mode 600 (holds the proxy secret)" || fail "vhost $VHOST mode $vp (want 600)"
  grep -q 'X-Real-IP "expr=%{REMOTE_ADDR}"' "$VHOST" && ok "Apache sets X-Real-IP" || fail "Apache does not set X-Real-IP"
else warn "vhost $VHOST not found"; fi
listen=$(ss -ltnH 2>/dev/null | awk '$4 ~ /:8080$/ {print $4}' | tr '\n' ' ')
case "$listen" in
  "127.0.0.1:8080 "|"") [ -n "$listen" ] && ok "uvicorn listens on 127.0.0.1:8080 only" || fail "nothing listens on 8080" ;;
  *) fail "port 8080 is open on: $listen (want 127.0.0.1 only)" ;;
esac
grep -q -- '--no-proxy-headers' /etc/systemd/system/client-panel.service 2>/dev/null && ok "uvicorn ignores proxy headers" || warn "client-panel.service has no --no-proxy-headers"
systemctl is-active -q client-panel && ok "client-panel service is running" || fail "client-panel service is not running"

echo "== DNS and certificate"
dom=$(envval PANEL_DOMAIN)
if [ -n "$dom" ]; then
  ip=$(getent hosts "$dom" | awk '{print $1}' | head -1)
  [ -n "$ip" ] && ok "$dom resolves to $ip" || warn "$dom does not resolve yet (DNS record missing)"
  if [ -d "/etc/letsencrypt/live/$dom" ]; then
    end=$(openssl x509 -enddate -noout -in "/etc/letsencrypt/live/$dom/cert.pem" 2>/dev/null | cut -d= -f2)
    ok "certificate for $dom until $end"
  else warn "no certificate for $dom yet"; fi
else warn "PANEL_DOMAIN not set"; fi

echo
echo "Result: $fails FAIL, $warns WARN"
[ "$fails" -eq 0 ]
