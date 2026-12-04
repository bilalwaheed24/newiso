-- VICIdial Client Panel — database setup (documentation / idempotent reference)
-- Run as MySQL root on the VM. Passwords come from .env, never hard-coded here.
--
-- The panel talks to the VICIdial `asterisk` DB through a least-privilege user
-- and keeps its own audit data in the `client_panel` DB.

-- ---------------------------------------------------------------------------
-- 1) Panel MySQL user (least privilege). Replace <PANEL_DB_PASS> with .env value.
--    Grants are issued for both 'localhost' (socket) and '127.0.0.1' (TCP).
-- ---------------------------------------------------------------------------
-- CREATE USER 'panel'@'localhost'  IDENTIFIED BY '<PANEL_DB_PASS>';
-- CREATE USER 'panel'@'127.0.0.1'  IDENTIFIED BY '<PANEL_DB_PASS>';

-- asterisk (VICIdial) — read-only except the one column the panel must change
GRANT SELECT                 ON asterisk.vicidial_users        TO 'panel'@'localhost';
GRANT SELECT                 ON asterisk.vicidial_hopper       TO 'panel'@'localhost';
GRANT SELECT, UPDATE (active) ON asterisk.vicidial_campaigns   TO 'panel'@'localhost';
GRANT SELECT                 ON asterisk.vicidial_user_groups  TO 'panel'@'localhost';
GRANT SELECT                 ON asterisk.vicidial_lists        TO 'panel'@'localhost';
-- vicidial_list: SELECT for counts/dup-check, INSERT only for the batch
-- fallback (large files). No UPDATE/DELETE.
GRANT SELECT, INSERT         ON asterisk.vicidial_list         TO 'panel'@'localhost';

GRANT SELECT                 ON asterisk.vicidial_users        TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_hopper       TO 'panel'@'127.0.0.1';
GRANT SELECT, UPDATE (active) ON asterisk.vicidial_campaigns   TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_user_groups  TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_lists        TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT         ON asterisk.vicidial_list         TO 'panel'@'127.0.0.1';

-- panel's own DB
GRANT SELECT, INSERT ON client_panel.campaign_toggle_log TO 'panel'@'localhost';
GRANT SELECT, INSERT ON client_panel.campaign_toggle_log TO 'panel'@'127.0.0.1';
FLUSH PRIVILEGES;

-- ---------------------------------------------------------------------------
-- 2) Panel audit DB + tables
-- ---------------------------------------------------------------------------
CREATE DATABASE IF NOT EXISTS client_panel;

CREATE TABLE IF NOT EXISTS client_panel.campaign_toggle_log (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  changed_at   DATETIME        NOT NULL,
  panel_user   VARCHAR(60)     NOT NULL,
  campaign_id  VARCHAR(20)     NOT NULL,
  campaign_name VARCHAR(100),
  old_value    CHAR(1),
  new_value    CHAR(1),
  client_ip    VARCHAR(45),
  PRIMARY KEY (id),
  KEY k_changed (changed_at)
);

-- ---------------------------------------------------------------------------
-- 3) VICIdial API user for lead import (Non-Agent API, add_lead only).
--    Password is random and stored only in .env (PANEL_API_PASS). This user
--    is API-only (cannot log into admin/agent) and limited to add_lead.
-- ---------------------------------------------------------------------------
-- INSERT INTO asterisk.vicidial_users
--   (user, pass, full_name, user_level, active, user_group,
--    vdc_agent_api_access, modify_leads, api_allowed_functions, api_only_user)
-- VALUES
--   ('panel_api', '<PANEL_API_PASS>', 'Panel API (add_lead)', 8, 'Y', 'ADMIN',
--    '1', '1', ' add_lead ', '1');
