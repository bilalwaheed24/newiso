-- Least-privilege MySQL user for the client panel.
-- Replace <PANEL_DB_PASS> with the value stored in /opt/client-panel/.env (DB_PASS).
-- Create for BOTH localhost (socket) and 127.0.0.1 (TCP, used by the app).
CREATE USER IF NOT EXISTS 'panel'@'localhost'  IDENTIFIED BY '<PANEL_DB_PASS>';
CREATE USER IF NOT EXISTS 'panel'@'127.0.0.1' IDENTIFIED BY '<PANEL_DB_PASS>';

CREATE DATABASE IF NOT EXISTS client_panel;
CREATE TABLE IF NOT EXISTS client_panel.campaign_toggle_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  changed_at DATETIME NOT NULL,
  panel_user VARCHAR(100) NOT NULL,
  campaign_id VARCHAR(50) NOT NULL,
  campaign_name VARCHAR(100),
  old_value CHAR(1),
  new_value CHAR(1),
  client_ip VARCHAR(45)
);

-- grants (same for both hosts)
GRANT SELECT               ON asterisk.vicidial_users    TO 'panel'@'localhost','panel'@'127.0.0.1';
GRANT SELECT               ON asterisk.vicidial_hopper   TO 'panel'@'localhost','panel'@'127.0.0.1';
GRANT SELECT, UPDATE(active) ON asterisk.vicidial_campaigns TO 'panel'@'localhost','panel'@'127.0.0.1';
GRANT SELECT, INSERT       ON client_panel.campaign_toggle_log TO 'panel'@'localhost','panel'@'127.0.0.1';
FLUSH PRIVILEGES;
