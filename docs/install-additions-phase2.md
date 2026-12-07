# install.sh — Phase 2 additions (merge into the existing install.sh on the VM)

The current install.sh lives on the VM (couldn't fetch while powered off). When reachable,
fetch it and fold in the following so a FRESH install already includes Phase 2:

1. client_panel tables (add to the db_setup.sql block / CREATE section):
   CREATE TABLE IF NOT EXISTS force_pw_change (panel_user VARCHAR(20) PRIMARY KEY, created_at DATETIME);
   CREATE TABLE IF NOT EXISTS user_login (panel_user VARCHAR(20) PRIMARY KEY, last_login DATETIME, last_ip VARCHAR(45));

2. Extra grants for the `panel` MySQL user (localhost + 127.0.0.1):
   GRANT INSERT,DELETE ON asterisk.vicidial_dnc TO 'panel'@'localhost','panel'@'127.0.0.1';
   GRANT INSERT,DELETE ON asterisk.vicidial_campaign_dnc TO 'panel'@'localhost','panel'@'127.0.0.1';
   GRANT INSERT ON asterisk.vicidial_dnc_log TO 'panel'@'localhost','panel'@'127.0.0.1';
   GRANT SELECT ON asterisk.vicidial_remote_agents TO 'panel'@'localhost','panel'@'127.0.0.1';

3. .env.template: add
   BATCH_IMPORTS_ENABLED=0   # large (>5000-row) imports stay off until the batch DNC pre-filter is verified

All must be idempotent (CREATE TABLE IF NOT EXISTS, GRANT is repeatable) and must not touch VICIdial data.
Also mirror items 1 and 2 into backend/db_setup.sql so it documents the full required schema + grants.
