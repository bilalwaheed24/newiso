"""Shared helpers for the panel API tests (run on the panel server as root).
Test passwords are read from PANEL_TEST_LOGINS (default /root/idrak-test/logins.txt: user=password lines),
which lives only on the test server and never in the repo."""
import json, os, uuid, subprocess, urllib.request, urllib.error

BASE = "http://127.0.0.1:8080"
APP_DIR = os.environ.get("PANEL_APP_DIR", "/opt/client-panel")


def _proxy_secret():
    try:
        for l in open(os.path.join(APP_DIR, ".env")):
            if l.startswith("PANEL_PROXY_SECRET="):
                return l.strip().split("=", 1)[1]
    except OSError:
        pass
    return ""


def as_ip(ip):
    """Headers that make the panel see a request as coming from `ip`, the way Apache sends them:
    X-Real-IP plus the proxy secret from the server's .env. Without the secret the panel ignores X-Real-IP."""
    return {"X-Real-IP": ip, "X-Panel-Proxy": _proxy_secret()}
CREDS = dict(l.strip().split("=", 1) for l in open(os.environ.get("PANEL_TEST_LOGINS", "/root/idrak-test/logins.txt")) if "=" in l)


def sql(q):
    return subprocess.run(["mysql", "-N", "-B", "asterisk", "-e", q], capture_output=True, text=True).stdout.strip()


def psql(q):
    return subprocess.run(["mysql", "-N", "-B", "client_panel", "-e", q], capture_output=True, text=True).stdout.strip()


class S:
    def __init__(self, who):
        self.who = who
        self.op = urllib.request.build_opener()
        self.cookie = None   # the panel cookie is Secure; we talk plain http to 127.0.0.1, so keep it by hand

    def req(self, method, path, body=None, form=None, files=None, headers=None):
        data, headers = None, dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode(); headers["Content-Type"] = "application/json"
        if files is not None:
            b = uuid.uuid4().hex; parts = []
            for k, v in (form or {}).items():
                parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (fn, content) in files.items():
                parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: text/csv\r\n\r\n'.encode() + content + b"\r\n")
            parts.append(f"--{b}--\r\n".encode())
            data = b"".join(parts); headers["Content-Type"] = f"multipart/form-data; boundary={b}"
        if self.cookie:
            headers["Cookie"] = self.cookie
        r = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            with self.op.open(r, timeout=60) as resp:
                for sc in resp.headers.get_all("Set-Cookie") or []:
                    if sc.startswith("panel_token="):
                        self.cookie = sc.split(";", 1)[0]
                raw = resp.read(); ct = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if "json" in ct else raw.decode(errors="replace")), ct
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw), ""
            except Exception:
                return e.code, raw.decode(errors="replace")[:200], ""

    def login(self, user=None, pw=None, headers=None):
        user = user or self.who
        return self.req("POST", "/api/login", {"username": user, "password": pw or CREDS[user]}, headers=headers)


