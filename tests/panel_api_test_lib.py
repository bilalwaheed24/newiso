"""Shared helpers for the panel API tests (run on the panel server as root).
Test passwords are read from PANEL_TEST_LOGINS (default /root/idrak-test/logins.txt: user=password lines),
which lives only on the test server and never in the repo."""
import json, os, re, sys, uuid, subprocess, urllib.request, urllib.error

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


# ---------------------------------------------------------------- safety guard
# Tests may only change ZZ* test objects and the seed demo (ZZDEMO). The guard remembers the on/off state
# of every OTHER campaign and list when a suite starts; at the end anything that changed is put back and
# reported as a failure, so no test can ever leave a real campaign or list on.
GUARD_SQL = ("select concat('campaign|',c.campaign_id,'|',c.active) from vicidial_campaigns c "
             "where c.campaign_id not like 'ZZ%' and ifnull(c.campaign_description,'') not like '%SEED_DEMO%' "
             "and c.campaign_id not in (select concat('T',template_id) from client_panel.campaign_templates where created_by='SEED_DEMO') "
             "union all select concat('list|',l.list_id,'|',l.active) from vicidial_lists l "
             "left join vicidial_campaigns c on c.campaign_id=l.campaign_id "
             "where ifnull(l.campaign_id,'') not like 'ZZ%' and ifnull(l.list_description,'') <> 'SEED_DEMO' "
             "and ifnull(c.campaign_description,'') not like '%SEED_DEMO%'")


def guard_snapshot():
    return dict(tuple(x.rsplit("|", 1)) for x in sql(GUARD_SQL).splitlines() if x.count("|") == 2)


def guard_restore(before):
    """Put back any non-test campaign/list whose on/off changed; returns a list of what was put back."""
    now = guard_snapshot()
    fixed = []
    for key, old in before.items():
        if key in now and now[key] != old and old in ("Y", "N"):
            kind, ident = key.split("|", 1)
            if kind == "campaign" and re.fullmatch(r"[A-Za-z0-9_-]{1,20}", ident):
                sql(f"update vicidial_campaigns set active='{old}' where campaign_id='{ident}'")
            elif kind == "list" and ident.isdigit():
                sql(f"update vicidial_lists set active='{old}' where list_id={int(ident)}")
            else:
                continue
            fixed.append(f"{key}: {now[key]} -> {old}")
    return fixed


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
        if "X-Panel-Test" not in headers and _proxy_secret():
            headers["X-Panel-Test"] = _proxy_secret()   # marks test-suite changes in the change log (hidden from client History)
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




if __name__ == "__main__":   # used by the browser checks that run on the laptop:  --save FILE  /  --restore FILE
    import json as _j
    if sys.argv[1:2] == ["--save"]:
        _j.dump(guard_snapshot(), open(sys.argv[2], "w"))
    elif sys.argv[1:2] == ["--restore"]:
        fixed = guard_restore(_j.load(open(sys.argv[2])))
        print("GUARD put back: " + "; ".join(fixed) if fixed else "GUARD ok: no non-test campaign or list changed")
        sys.exit(1 if fixed else 0)
