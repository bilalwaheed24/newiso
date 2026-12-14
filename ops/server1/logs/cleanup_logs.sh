#!/bin/bash
# cleanup_logs.sh  (IDRAK A5, 2026-12-14)
# Keeps 30 days of logs. logrotate rotates and compresses them (apache2, zz-idrak-asterisk);
# this script only removes ROTATED files older than 30 days. It no longer empties current logs.
# Old version: /root/before-changes/20261214/root/cleanup_logs.sh
KEEP_DAYS=30
LOG_DIRS=( "/var/log/asterisk" "/var/log/astguiclient" "/var/log/apache2" "/var/log/httpd" )
echo "=== Log cleanup started at $(date) (keep ${KEEP_DAYS} days) ===" >> /var/log/cleanup_history.log
for dir in "${LOG_DIRS[@]}"; do
    [ -d "$dir" ] || continue
    n=$(find "$dir" -maxdepth 2 -type f \( -name "*.xz" -o -name "*.gz" -o -name "*-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]" -o -name "*.log.[0-9]*" \) -mtime +$KEEP_DAYS -print -delete | wc -l)
    echo "  $dir: removed $n rotated files older than $KEEP_DAYS days" >> /var/log/cleanup_history.log
done
echo "=== Log cleanup completed at $(date) ===" >> /var/log/cleanup_history.log
