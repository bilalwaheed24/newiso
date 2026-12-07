# Phase 4 item 30 — ViciBox 11 / schema 1744 compatibility report

Production target: ViciBox 11, Asterisk 16, VICIdial DB schema **1744**.
Test VM (where the panel was built): schema **1748** (from `asterisk.system_settings.db_schema_version`).
Gap = revisions 1745–1748 only, so compatibility risk is LOW; the panel uses long-standing core tables.
This report lists every VICIdial table/column the panel touches so each can be confirmed on a 1744 box.

## How to verify on a 1744 server (read-only, on the TARGET box — never from this panel)
For each table below: `SHOW COLUMNS FROM <table>;` and confirm the listed columns exist.
Check schema version: `SELECT db_schema_version FROM system_settings;`

## VICIdial (`asterisk`) tables the panel READS/WRITES
1. vicidial_users (R; W via API only) — user, pass, full_name, user_level, user_group, active, email, mobile_number, last_login_date
2. vicidial_user_groups (R) — user_group, group_name, allowed_campaigns
3. vicidial_campaigns (R; W: UPDATE active, auto_dial_level) — campaign_id, campaign_name, active, auto_dial_level, use_internal_dnc, use_campaign_dnc
4. vicidial_hopper (R) — campaign_id
5. vicidial_live_agents (R) — user, campaign_id, status, calls_today, pause_code, last_state_change, uniqueid
6. vicidial_auto_calls (R) — uniqueid, status, call_type, campaign_id, phone_number, callerid, call_time
7. vicidial_log (R) — uniqueid, lead_id, campaign_id, call_date, length_in_sec, status, phone_number, user, list_id
8. vicidial_closer_log (R) — same columns as vicidial_log
9. vicidial_pause_codes (R) — pause_code, pause_code_name
10. vicidial_statuses (R) — status, status_name
11. vicidial_list (R; W: INSERT on batch path + API add_lead) — lead_id, list_id, phone_number, first_name, last_name, title, address1-3, city, state, postal_code, email, alt_phone, vendor_lead_code, comments, status, source_id, entry_date, gmt_offset_now, called_count, last_local_call_time
12. vicidial_lists (R) — list_id, list_name, campaign_id, active, list_lastcalldate
13. recording_log (R) — recording_id, filename, location, length_in_sec, start_time, user, lead_id
14. vicidial_dnc (R; W: INSERT/DELETE) — phone_number
15. vicidial_campaign_dnc (R; W: INSERT/DELETE) — phone_number, campaign_id
16. vicidial_dnc_log (W: INSERT) — phone_number, campaign_id, action, action_date, user
17. vicidial_remote_agents (R) — user_start, number_of_lines, campaign_id, status, closer_campaigns  [Phase 2 item 20]
18. system_settings (R) — db_schema_version  (version check only)

## Panel-owned tables (`client_panel`, created by db_setup.sql) — NOT a VICIdial-schema concern
change_log, campaign_toggle_log, campaign_settings, agent_limits, panel_settings,
force_pw_change (Phase 2), user_login (Phase 2).

## Columns to confirm explicitly on 1744 (least-universal / newest)
- vicidial_live_agents.pause_code and .last_state_change — pause-code era; confirm present.
- vicidial_pause_codes (whole table + pause_code_name).
- vicidial_campaign_dnc (whole table) and vicidial_campaigns.use_campaign_dnc — campaign DNC feature.
- vicidial_users.mobile_number — confirm present on 1744 (email is older/safe).
- vicidial_list explicit INSERT columns (source_id, gmt_offset_now, called_count): if 1744 has any
  NOT-NULL-without-default column the panel omits, the batch INSERT fails — diff vicidial_list's full
  column set 1744 vs 1748 before enabling large/batch imports on production.
- vicidial_remote_agents column names (user_start, number_of_lines, closer_campaigns) — confirm;
  the panel's /api/remote_agents assumes these.

## Verdict
All other referenced columns are foundational VICIdial fields, almost certainly present on 1744.
Biggest practical risk is the explicit-column vicidial_list batch INSERT (already gated OFF via
BATCH_IMPORTS_ENABLED). Confirm the ~6 flagged items above on a real 1744 box before production cutover.
