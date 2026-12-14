# AMI hardening on server1 (STAGED, not applied)

Found 2026-12-15 (read-only checks, nothing changed):
- Asterisk manager (AMI, TCP 5038) has `bindaddr = 0.0.0.0` and no `permit`/`deny` lines.
- All five AMI users (cron, updatecron, listencron, sendcron, sipcron) still use the ViciBox default secret.
- MariaDB listens on 0.0.0.0:3306; users `custom@%` and `slave@%` exist (their passwords are not the default).
- Today the live iptables policy is DROP and only whitelisted IPs (office, carriers, bot/remote-agent servers,
  DID portal, the admin laptop) can reach 5038/3306. So the exposure is "any whitelisted host", not the internet.
- Asterisk logs (about 1 day kept) show AMI logins only from 127.0.0.1; call_log shows no calls in 30 days.

Why it matters: anyone on a whitelisted host (or anyone who gets an IP whitelisted through the portal on :64445)
can log in to AMI with the default secret and originate calls over the bot trunks.

## Fix (needs the bot team's OK: AMI is on the "do not touch" list)
1. Ask the bot team: does any bot/remote server connect to AMI 5038 or MySQL 3306 from outside? Which IPs?
2. Firewall (part of A7): the tiered firewall already limits 5038 and 3306 to the admin tier. Agent-tier IPs
   (added through the portal) get only 80/443/8089 + RTP.
3. manager.conf, for every user section:
   `deny=0.0.0.0/0.0.0.0` then `permit=127.0.0.1/255.255.255.255` (+ any IP the bot team names).
4. New random secret for each AMI user, written in three places that must match:
   `/etc/asterisk/manager.conf`, `servers.ASTmgrSECRET` (VICIdial DB), `/etc/astguiclient.conf` (if present there).
5. `asterisk -rx "manager reload"`, then restart the VICIdial keepalive screens (or wait for the keepalive cron)
   in a quiet window. Check: realtime report updates, a test call from the ZZTEST campaign, no
   "Authentication failed" in /var/log/asterisk/messages.
6. Roll back: restore the three files/rows from /root/before-changes/<date>/ and `manager reload`.
