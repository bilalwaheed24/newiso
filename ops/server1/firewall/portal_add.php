<?php
/* =============================================================
 *  Idrak Dynamic Firewall - portal helper (runs as root via sudo)
 *
 *  The web page whitelist_ip.php may ONLY run, through sudo:
 *      /usr/bin/php /usr/src/firewall/portal_add.php
 *  It sends one JSON line on stdin: {"user":"..","pass":"..","ip":".."}
 *  This helper (not the web user) checks the password, applies the
 *  lockout and writes dynamicIP.txt. users.txt and dynamicIP.txt are
 *  root-only, so a bug in another PHP page cannot whitelist an IP or
 *  read the password hashes.
 *
 *  Lockout: MAX_FAILS failed logins from one IP within WINDOW seconds
 *  block that IP for BLOCK seconds (also counts per username).
 *  Exit / output: one word - OK, FAIL, LOCKED, BADIP, ERROR.
 * ============================================================= */
if (PHP_SAPI !== 'cli') { echo "ERROR"; exit(1); }   // root-only files below: a non-root run fails with ERROR

$FW_DIR   = '/usr/src/firewall';
$USERS    = "$FW_DIR/users.txt";
$DYNAMIC  = "$FW_DIR/dynamicIP.txt";
$ATTEMPTS = "$FW_DIR/portal_attempts.json";
$MAX_FAILS = 5;
$WINDOW    = 900;
$BLOCK     = 900;

$in = json_decode((string)fgets(STDIN, 4096), true);
if (!is_array($in)) { echo "ERROR"; exit(1); }
$user = (string)($in['user'] ?? '');
$pass = (string)($in['pass'] ?? '');
$ip   = (string)($in['ip'] ?? '');
if (!filter_var($ip, FILTER_VALIDATE_IP)) { echo "BADIP"; exit(1); }
if (strlen($user) > 64 || strlen($pass) > 256) { echo "FAIL"; exit(1); }

$now = time();
$fa = fopen($ATTEMPTS, 'c+');
if (!$fa || !flock($fa, LOCK_EX)) { echo "ERROR"; exit(1); }
chmod($ATTEMPTS, 0600);
$st = json_decode(stream_get_contents($fa), true);
if (!is_array($st)) $st = [];
foreach ($st as $k => $v) {                      // drop old entries
    $st[$k]['f'] = array_values(array_filter($v['f'] ?? [], function ($t) use ($now, $WINDOW) { return $t > $now - $WINDOW; }));
    if (empty($st[$k]['f']) && ($v['until'] ?? 0) < $now) unset($st[$k]);
}
$keys = ['ip:' . $ip, 'user:' . strtolower($user)];
function save_state($fa, $st) { ftruncate($fa, 0); rewind($fa); fwrite($fa, json_encode($st)); fflush($fa); flock($fa, LOCK_UN); fclose($fa); }

foreach ($keys as $k) {
    if (($st[$k]['until'] ?? 0) > $now) { save_state($fa, $st); echo "LOCKED"; exit(2); }
}

$ok = false;
if ($user !== '' && $pass !== '' && is_readable($USERS)) {
    foreach (file($USERS, FILE_IGNORE_NEW_LINES) as $line) {
        $line = trim($line);
        if ($line === '' || $line[0] === '#') continue;
        $p = explode(':', $line, 2);
        if (count($p) === 2 && hash_equals($p[0], $user)) { $ok = password_verify($pass, $p[1]); break; }
    }
}

if (!$ok) {
    foreach ($keys as $k) {
        $st[$k]['f'][] = $now;
        if (count($st[$k]['f']) >= $MAX_FAILS) { $st[$k]['until'] = $now + $BLOCK; $st[$k]['f'] = []; }
    }
    save_state($fa, $st);
    echo "FAIL"; exit(1);
}
foreach ($keys as $k) unset($st[$k]);            // success clears the counters
save_state($fa, $st);

$fh = fopen($DYNAMIC, 'c+');
if (!$fh || !flock($fh, LOCK_EX)) { echo "ERROR"; exit(1); }
$keep = [];
foreach (preg_split('/\R/', stream_get_contents($fh)) as $l) {
    $l = trim($l);
    if ($l === '' || explode(',', $l, 2)[0] === $ip) continue;
    $keep[] = $l;
}
$keep[] = $ip . ',' . $now;
ftruncate($fh, 0); rewind($fh);
fwrite($fh, implode("\n", $keep) . "\n");
fflush($fh); flock($fh, LOCK_UN); fclose($fh);
echo "OK"; exit(0);
