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
-- dial level changes (owner/client within limits) need UPDATE on this one column
GRANT UPDATE (auto_dial_level) ON asterisk.vicidial_campaigns  TO 'panel'@'localhost';
GRANT UPDATE (auto_dial_level) ON asterisk.vicidial_campaigns  TO 'panel'@'127.0.0.1';

GRANT SELECT                 ON asterisk.vicidial_users        TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_hopper       TO 'panel'@'127.0.0.1';
GRANT SELECT, UPDATE (active) ON asterisk.vicidial_campaigns   TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_user_groups  TO 'panel'@'127.0.0.1';
GRANT SELECT                 ON asterisk.vicidial_lists        TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT         ON asterisk.vicidial_list         TO 'panel'@'127.0.0.1';

-- realtime + calls/recordings (read-only)
GRANT SELECT ON asterisk.vicidial_live_agents TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_auto_calls  TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_log         TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_closer_log  TO 'panel'@'localhost';
GRANT SELECT ON asterisk.recording_log        TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_statuses    TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_pause_codes TO 'panel'@'localhost';
GRANT SELECT ON asterisk.vicidial_pause_codes TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.vicidial_live_agents TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.vicidial_auto_calls  TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.vicidial_log         TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.vicidial_closer_log  TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.recording_log        TO 'panel'@'127.0.0.1';
GRANT SELECT ON asterisk.vicidial_statuses    TO 'panel'@'127.0.0.1';
-- NOTE: user writes (add/disable/reset/assign) go through the Non-Agent API as
-- the panel_api user — the panel MySQL user has NO write access to vicidial_users.

-- panel's own DB
GRANT SELECT, INSERT         ON client_panel.campaign_toggle_log TO 'panel'@'localhost';
GRANT SELECT, INSERT         ON client_panel.campaign_toggle_log TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT         ON client_panel.change_log          TO 'panel'@'localhost';
GRANT SELECT, INSERT         ON client_panel.change_log          TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE ON client_panel.agent_limits        TO 'panel'@'localhost';
GRANT SELECT, INSERT, UPDATE ON client_panel.agent_limits        TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE ON client_panel.campaign_settings   TO 'panel'@'localhost';
GRANT SELECT, INSERT, UPDATE ON client_panel.campaign_settings   TO 'panel'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE ON client_panel.panel_settings      TO 'panel'@'localhost';
GRANT SELECT, INSERT, UPDATE ON client_panel.panel_settings      TO 'panel'@'127.0.0.1';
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

-- unified change log (every change from any screen)
CREATE TABLE IF NOT EXISTS client_panel.change_log (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  changed_at  DATETIME     NOT NULL,
  panel_user  VARCHAR(60)  NOT NULL,
  area        VARCHAR(30)  NOT NULL,
  action      VARCHAR(40)  NOT NULL,
  target      VARCHAR(100),
  old_value   VARCHAR(255),
  new_value   VARCHAR(255),
  client_ip   VARCHAR(45),
  KEY k_when (changed_at), KEY k_area (area)
);

-- owner-configured max agents per user group (client)
CREATE TABLE IF NOT EXISTS client_panel.agent_limits (
  user_group  VARCHAR(40) NOT NULL PRIMARY KEY,
  max_agents  INT         NOT NULL DEFAULT 0,
  updated_at  DATETIME,
  updated_by  VARCHAR(60)
);

-- misc panel settings (e.g. realtime stuck_minutes)
CREATE TABLE IF NOT EXISTS client_panel.panel_settings (
  skey       VARCHAR(40) NOT NULL PRIMARY KEY,
  svalue     VARCHAR(100),
  updated_at DATETIME,
  updated_by VARCHAR(60)
);

-- owner-configured per-campaign controls: lock + allowed client dial range
CREATE TABLE IF NOT EXISTS client_panel.campaign_settings (
  campaign_id VARCHAR(20)  NOT NULL PRIMARY KEY,
  locked      TINYINT      NOT NULL DEFAULT 0,
  dial_min    DECIMAL(4,2) DEFAULT NULL,
  dial_max    DECIMAL(4,2) DEFAULT NULL,
  updated_at  DATETIME,
  updated_by  VARCHAR(60)
);

-- ---------------------------------------------------------------------------
-- 3) VICIdial API user for lead import (Non-Agent API, add_lead only).
--    Password is random and stored only in .env (PANEL_API_PASS). This user
--    is API-only (cannot log into admin/agent) and limited to add_lead.
-- ---------------------------------------------------------------------------
-- Functions enabled: add_lead (leads), add_user + update_user (user mgmt).
-- modify_users=1 lets it add/modify users BELOW its own level (8); it can never
-- touch owners (level 9). No delete_users (panel disables via active='N', never
-- hard-deletes).
-- INSERT INTO asterisk.vicidial_users
--   (user, pass, full_name, user_level, active, user_group, vdc_agent_api_access,
--    modify_leads, modify_users, api_allowed_functions, api_only_user)
-- VALUES
--   ('panel_api', '<PANEL_API_PASS>', 'Panel API', 8, 'Y', 'ADMIN', '1',
--    '1', '1', ' add_lead add_user update_user ', '1');

-- ===========================================================================
-- Phase 2 (v0.5) additions
-- ===========================================================================
-- Panel-owned tables (client_panel):
--   CREATE TABLE IF NOT EXISTS force_pw_change (panel_user VARCHAR(20) PRIMARY KEY, created_at DATETIME);
--   CREATE TABLE IF NOT EXISTS user_login (panel_user VARCHAR(20) PRIMARY KEY, last_login DATETIME, last_ip VARCHAR(45));
-- Panel MySQL user grants added in Phase 2 (localhost + 127.0.0.1):
--   GRANT SELECT,INSERT,UPDATE,DELETE ON client_panel.force_pw_change TO panel@...;
--   GRANT SELECT,INSERT,UPDATE,DELETE ON client_panel.user_login      TO panel@...;
--   GRANT SELECT,INSERT,DELETE ON asterisk.vicidial_dnc          TO panel@...;   -- SELECT for list + DELETE WHERE
--   GRANT SELECT,INSERT,DELETE ON asterisk.vicidial_campaign_dnc TO panel@...;   -- SELECT for list + DELETE WHERE
--   GRANT INSERT ON asterisk.vicidial_dnc_log                    TO panel@...;   -- DNC change audit
--   GRANT SELECT ON asterisk.vicidial_remote_agents             TO panel@...;   -- remote-agents screen
--   GRANT UPDATE (mobile_number) ON asterisk.vicidial_users      TO panel@...;   -- mobile not settable via API
-- .env: BATCH_IMPORTS_ENABLED=0  (large >5000-row imports stay off until batch DNC pre-filter is verified)
-- Phase 3 (v0.6) added grants:
--   GRANT SELECT ON asterisk.vicidial_agent_log TO panel@...;   -- agent-detail (talk/pause/calls today)
--   GRANT SELECT ON asterisk.vicidial_user_log  TO panel@...;   -- agent-detail (login time)
-- Panel setting: service_level_seconds (default 20) in panel_settings (owner-set).
-- Phase 4 item 32 (security) .env options:
--   COOKIE_SECURE=1        # production (HTTPS via Apache proxy); 0 for http testing
--   LOGIN_MAX_FAILS=5      # failed logins per IP before a temporary lock
--   LOGIN_LOCK_SECS=900    # lock duration (seconds)
-- Session timeout is TOKEN_TTL = 8h (signed cookie exp). 403 denials + failed
-- logins are recorded in change_log under area="security" (no secrets logged).

-- B2 (2026-12-14): list on/off, lead edit, campaign statuses for the lead status picker
-- GRANT SELECT, UPDATE (active) ON asterisk.vicidial_lists TO 'panel'@'localhost';
-- GRANT UPDATE (first_name, last_name, phone_number, status) ON asterisk.vicidial_list TO 'panel'@'localhost';
-- GRANT SELECT ON asterisk.vicidial_campaign_statuses TO 'panel'@'localhost';

-- B3a (2026-12-14): pause reasons + calling hours
-- GRANT SELECT, INSERT, UPDATE, DELETE ON asterisk.vicidial_pause_codes TO 'panel'@'localhost';
-- GRANT SELECT ON asterisk.vicidial_call_times TO 'panel'@'localhost';

-- B3b (2026-12-14): call-again rules + list reset
-- ALTER TABLE client_panel.campaign_settings ADD COLUMN redial_min_hours DECIMAL(4,1), ADD COLUMN redial_max_attempts TINYINT;
-- CREATE TABLE client_panel.list_reset_log (id, list_id, reset_at, panel_user); panel_settings list_resets_per_day=1
-- GRANT SELECT, INSERT, UPDATE, DELETE ON asterisk.vicidial_lead_recycle; GRANT UPDATE (called_since_last_reset) ON asterisk.vicidial_list; GRANT SELECT, INSERT ON client_panel.list_reset_log

-- M1 (2026-12-14): campaign page
-- ALTER TABLE client_panel.campaign_settings ADD COLUMN lock_dial_statuses TINYINT NOT NULL DEFAULT 0;
-- GRANT UPDATE (auto_dial_level, campaign_name, campaign_description, dial_statuses, lead_order) ON asterisk.vicidial_campaigns; GRANT SELECT ON asterisk.vicidial_scripts

-- M2 (2026-12-14): client limits + client creates lists
-- CREATE TABLE client_panel.client_limits (...); CREATE TABLE client_panel.archived_items (...)
-- GRANT INSERT ON asterisk.vicidial_lists; GRANT SELECT, INSERT, UPDATE ON client_panel.client_limits; GRANT SELECT, INSERT, DELETE ON client_panel.archived_items

-- M3 (2026-12-14): new client + turn client off/on
-- CREATE TABLE client_panel.client_disable_log (...); GRANT INSERT ON asterisk.vicidial_user_groups; GRANT SELECT, INSERT, DELETE ON client_panel.client_disable_log

-- T1/T2 (2026-12-14): templates + new/copied campaigns
-- CREATE TABLE client_panel.campaign_templates (...); GRANT INSERT ON vicidial_campaigns, vicidial_campaign_stats; SELECT, INSERT ON vicidial_campaign_statuses, vicidial_campaign_hotkeys; UPDATE (allowed_campaigns) ON vicidial_user_groups

-- T4 (2026-12-14): copy list + scripts
-- GRANT INSERT, UPDATE (script_name, script_comments, script_text, active) ON asterisk.vicidial_scripts; GRANT UPDATE (campaign_script) ON asterisk.vicidial_campaigns

-- N2 (2026-12-14): inbound queues + numbers (column grants only; no carrier/server columns)
-- GRANT SELECT (group_id, group_name, active, call_time_id, after_hours_action) ON asterisk.vicidial_inbound_groups
-- GRANT SELECT (did_pattern, did_description, did_active, did_route, group_id, record_call) ON asterisk.vicidial_inbound_dids

-- N3 (2026-12-14): bots on/off + lines
-- ALTER TABLE client_panel.client_limits ADD COLUMN max_bot_lines INT; GRANT UPDATE (status, number_of_lines) ON asterisk.vicidial_remote_agents

-- C1 (2026-12-15): owner carriers (guided add/edit/copy/on-off/archive/health). Owner only.
-- CREATE TABLE client_panel.carrier_meta (...); panel_settings carrier_apply=0 (panel never asks for an Asterisk rebuild unless the owner turns this on)
-- GRANT SELECT, INSERT, UPDATE ON client_panel.carrier_meta
-- GRANT SELECT, INSERT, UPDATE (carrier_name, carrier_description, registration_string, account_entry, dialplan_entry, server_ip, active) ON asterisk.vicidial_server_carriers
-- GRANT SELECT (call_date, channel, dialstatus, sip_hangup_cause, sip_hangup_reason) ON asterisk.vicidial_carrier_log
-- GRANT SELECT (server_ip, active_asterisk_server), UPDATE (rebuild_conf_files) ON asterisk.servers

-- v0.9 handover fixes (2026-12-23)
-- Idempotent (MariaDB 10.0.2+): safe to run again on a database that already has the columns.
ALTER TABLE client_panel.client_limits
  ADD COLUMN IF NOT EXISTS allow_bot_toggle TINYINT NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS timezone VARCHAR(40) DEFAULT NULL;
-- A client group = a row in client_limits (made by the owner); groups that see all campaigns are never clients.
-- GRANT UPDATE (campaign_id) ON asterisk.vicidial_lists            -- B1 owner moves an orphan list
-- GRANT UPDATE (campaign_id) ON asterisk.vicidial_remote_agents    -- C2 owner assigns a bot to a campaign
-- GRANT UPDATE (closer_campaigns) ON asterisk.vicidial_campaigns   -- C4 owner gives a client an inbound queue
