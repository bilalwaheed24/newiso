#!/bin/bash
# A8: outside check of server1 + panel. Run from a laptop/office (NOT on the server).
# Usage: tests/outside_check.sh [vicidial-host] [panel-domain] [server-ip]
H=${1:-mr.tacitusllc.com}; P=${2:-panel.tacitusllc.com}; IP=${3:-95.217.114.112}
c(){ curl -sk -o /dev/null -m 25 -w "%{http_code} %{redirect_url}" "$@"; }
row(){ printf "%-48s %-28s %s\n" "$1" "$2" "$3"; }
row "CHECK" "RESULT" "WANT"
row "VICIdial http -> https" "$(c http://$H/)" "301 to https (A7)"
hdr=$(curl -skI -m 25 https://$H/vicidial/welcome.php)
row "HSTS header" "$(echo "$hdr" | grep -ci strict-transport)" "1"
row "X-Frame-Options" "$(echo "$hdr" | grep -i x-frame | tr -d '\r' | cut -d' ' -f2)" "SAMEORIGIN"
row "nosniff" "$(echo "$hdr" | grep -ci nosniff)" "1"
row "PHP version hidden" "$(echo "$hdr" | grep -ci 'php/\|x-powered')" "0"
row "agc/*.txt blocked" "$(c https://$H/agc/vicidial_auth_entries.txt)" "403"
row "agc/robots.txt allowed" "$(c https://$H/agc/robots.txt)" "200"
row "recordings dir listing" "$(c https://$H/RECORDINGS/)" "403"
row "backup files blocked" "$(c https://$H/vicidial/admin.php.bak)" "403"
row "listloader_stmts.txt blocked" "$(c https://$H/vicidial/listloader_stmts.txt)" "403"
row ":64445 root blocked" "$(c https://$H:64445/)" "403"
row ":64445 whitelist page" "$(c https://$H:64445/whitelist_ip.php)" "200"
dns=$(getent ahostsv4 $P | awk '{print $1}' | sort -u | tr '\n' ' ')
row "panel DNS" "${dns:-none}" "$IP"
row "panel https (via --resolve)" "$(c --resolve $P:443:$IP https://$P/)" "200"
row "panel http -> https" "$(c --resolve $P:80:$IP http://$P/)" "301"
row "panel API without login" "$(c --resolve $P:443:$IP https://$P/api/me)" "401"
iss=$(echo | timeout 15 openssl s_client -connect $IP:443 -servername $P 2>/dev/null | openssl x509 -noout -issuer 2>/dev/null | sed 's/.*O = //;s/,.*//')
row "panel certificate issuer" "${iss:-?}" "Let's Encrypt (A6)"
for p in 22 3306 5038; do
  timeout 6 bash -c "</dev/tcp/$IP/$p" 2>/dev/null && r=open || r=closed
  row "port $p from here" "$r" "closed unless this IP is office/admin (A7)"
done
for p in 80 443 8089; do
  timeout 6 bash -c "</dev/tcp/$IP/$p" 2>/dev/null && r=open || r=closed
  row "port $p from here" "$r" "open"
done
