<?php
/* =============================================================
 *  Idrak Dynamic Firewall - whitelist portal
 *
 *  POST username + password -> the caller's IP is added to dynamicIP.txt.
 *  The firewall applies it automatically within seconds (systemd watcher).
 *  Domain, expiry etc. come from firewall.conf - no need to edit this file.
 *  Manage users with:  /usr/src/firewall/set_user.sh <name>
 * ============================================================= */

$FW_DIR = '/usr/src/firewall';

function fw_conf($file) {
    $c = [];
    if (!is_readable($file)) return $c;
    foreach (file($file, FILE_IGNORE_NEW_LINES) as $line) {
        if (!preg_match('/^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*$/', $line, $m)) continue;
        $v = $m[2];
        if (preg_match('/^"([^"]*)"/', $v, $q) || preg_match("/^'([^']*)'/", $v, $q)) $v = $q[1];
        else $v = trim(preg_replace('/\s+#.*$/', '', $v));
        $c[$m[1]] = $v;
    }
    return $c;
}

function check_user($file, $user, $pass) {
    if ($user === '' || $pass === '' || !is_readable($file)) return false;
    foreach (file($file, FILE_IGNORE_NEW_LINES) as $line) {
        $line = trim($line);
        if ($line === '' || $line[0] === '#') continue;
        $parts = explode(':', $line, 2);
        if (count($parts) === 2 && hash_equals($parts[0], $user)) {
            return password_verify($pass, $parts[1]);
        }
    }
    return false;
}

$conf    = fw_conf("$FW_DIR/firewall.conf");
$domain  = $conf['DOMAIN'] ?? '';
$hours   = (int)($conf['DYNAMIC_EXPIRY_HOURS'] ?? 24) ?: 24;
$allowed = trim($conf['ALLOWED_ORIGINS'] ?? '');

// ---------- CORS ----------
$origin = $_SERVER['HTTP_ORIGIN'] ?? '';
if ($origin !== '') {
    if ($allowed === '*') {
        $ok = true;
    } elseif ($allowed === '') {
        $host = parse_url($origin, PHP_URL_HOST) ?: '';
        $ok = $domain !== '' && strcasecmp($host, $domain) === 0;
    } else {
        $ok = in_array(rtrim($origin, '/'), preg_split('/\s+/', $allowed), true);
    }
    if ($ok) {
        header('Access-Control-Allow-Origin: ' . ($allowed === '*' ? '*' : $origin));
        header('Vary: Origin');
        header('Access-Control-Allow-Methods: POST');
        header('Access-Control-Allow-Headers: Content-Type');
    }
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
if ($method === 'OPTIONS') { http_response_code(204); exit; }

// ---------- simple login form on GET ----------
if ($method !== 'POST') {
    $d = htmlspecialchars($domain);
    echo "<!DOCTYPE html><html><head><meta charset='utf-8'><title>$d - IP Whitelist</title>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<style>body{font-family:sans-serif;background:#f3f4f6;display:flex;justify-content:center;padding-top:10vh}
form{background:#fff;padding:24px;border-radius:8px;box-shadow:0 2px 8px #0002;width:280px}
input,button{width:100%;padding:9px;margin:6px 0;box-sizing:border-box}button{cursor:pointer}</style></head>
<body><form method='post'><h3>$d</h3><p>Whitelist your IP for $hours hours</p>
<input name='username' placeholder='Username' required autocomplete='username'>
<input name='password' type='password' placeholder='Password' required autocomplete='current-password'>
<button type='submit'>Whitelist my IP</button></form></body></html>";
    exit;
}

header('Content-Type: text/plain; charset=utf-8');

// ---------- auth + write: done by the root helper (password check, lockout, dynamicIP.txt) ----------
// IDRAK A4: the web user can no longer read users.txt or write dynamicIP.txt itself.
$username = (string)($_POST['username'] ?? '');
$password = (string)($_POST['password'] ?? '');
$ip = $_SERVER['REMOTE_ADDR'] ?? '';
$res = 'ERROR';
$proc = @proc_open(['/usr/bin/sudo', '-n', '/usr/bin/php', '/usr/src/firewall/portal_add.php'],
                   [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
if (is_resource($proc)) {
    fwrite($pipes[0], json_encode(['user' => $username, 'pass' => $password, 'ip' => $ip]) . "\n");
    fclose($pipes[0]);
    $res = trim((string)stream_get_contents($pipes[1]));
    fclose($pipes[1]); fclose($pipes[2]);
    proc_close($proc);
}
if ($res === 'LOCKED') { http_response_code(429); exit("Too many failed attempts. Try again in 15 minutes."); }
if ($res === 'FAIL')   { sleep(1); http_response_code(403); exit("Authentication failed."); }
if ($res === 'BADIP')  { http_response_code(400); exit("Could not detect a valid IP."); }
if ($res !== 'OK')     { http_response_code(500); exit("Server error: please try again later."); }

echo "IP $ip has been whitelisted for $hours hours.";
