# server1 operations config (mr.tacitusllc.com)

Copies of the server config we changed, for review and rebuild. No secrets here.
Live change log with backups: /root/before-changes/<date>/CHANGELOG.md on the server.

| File | Live path |
|---|---|
| apache/zz-idrak-hardening.conf | /etc/apache2/conf.d/zz-idrak-hardening.conf |
| apache/idrakai-hardening.conf | /etc/apache2/conf.d/idrakai-hardening.conf |
| apache/vhost-64445.conf | the :64445 block in /etc/apache2/vhosts.d/0000-default-ssl.conf |
| patches/vdc_db_query.php.diff | /srv/www/htdocs/agc/vdc_db_query.php (A2: generic failed-login text) |
| php/zz-idrak.ini | /etc/php7/conf.d/zz-idrak.ini (A3: expose_php Off) |
| firewall/portal_add.php | /usr/src/firewall/portal_add.php (A4: root helper, password check + lockout + dynamicIP write) |
| firewall/whitelist_ip.php | /srv/www/htdocs/whitelist_ip.php and /srv/www/htdocs/api/whitelist_ip.php (A4) |
| sudoers/sd-portal | /etc/sudoers.d/sd-portal (A4: only the helper, exact arguments) |
| logs/cleanup_logs.sh | /root/cleanup_logs.sh (A5: keep 30 days, no truncation) |
| logs/logrotate-apache2 | /etc/logrotate.d/apache2 (A5: daily, 30 days) |
| logs/logrotate-zz-idrak-asterisk | /etc/logrotate.d/zz-idrak-asterisk (A5) |
| patches/agc-no-password-echo.diff | agc/functions.php + 28 agc/*.php: failed login no longer echoes password or SQL (S1/S2) |

## Web root permissions (2026-12-14)
`/srv/www/htdocs`: folders 755 root, files without group/world write. Web server (wwwrun) may write only:
agc/*.txt logs, vicidial/ and VERM/ project_auth_entries.txt, vicidial/listloader_stmts.txt,
vicidial/ploticus/ (report graphs) and the audio store folder 0XuYV1LrUlScH96lNWY77oKdVTOD92Ht/.
Known log noise: admin.php "unlink(project_auth_entries.txt): Permission denied" (stock housecleaning).
