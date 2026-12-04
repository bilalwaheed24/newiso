import React, { useState, useEffect, useCallback } from "react";

const TOKEN_KEY = "panel_token";
const USER_KEY = "panel_user";

function api(path, { method = "GET", token, body } = {}) {
  return fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  }).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `Error ${r.status}`);
    return data;
  });
}

function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      const res = await api("/api/login", {
        method: "POST",
        body: { username, password },
      });
      onLogin(res);
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <h1>Dialer Panel</h1>
        <div className="muted">Sign in with your dialer account</div>
        <label htmlFor="u">Username</label>
        <input id="u" value={username} onChange={(e) => setUsername(e.target.value)}
               autoComplete="username" autoFocus />
        <label htmlFor="p">Password</label>
        <input id="p" type="password" value={password}
               onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
        <button className="btn-primary" disabled={busy || !username || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        {err && <div className="error">{err}</div>}
      </form>
    </div>
  );
}

function Campaigns({ auth, onLogout }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [savingId, setSavingId] = useState(null);

  const load = useCallback(async () => {
    setErr("");
    try {
      const data = await api("/api/campaigns", { token: auth.token });
      setRows(data);
    } catch (e) {
      if (String(e.message).includes("401")) return onLogout();
      setErr(e.message);
    }
  }, [auth.token, onLogout]);

  useEffect(() => { load(); }, [load]);

  const toggle = async (c) => {
    const next = c.active === "Y" ? "N" : "Y";
    setSavingId(c.campaign_id);
    setErr("");
    try {
      await api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/toggle`, {
        method: "POST", token: auth.token, body: { active: next },
      });
      setRows((rs) => rs.map((r) =>
        r.campaign_id === c.campaign_id ? { ...r, active: next } : r));
    } catch (e) {
      setErr(e.message);
    } finally {
      setSavingId(null);
    }
  };

  return (
    <div className="wrap">
      <div className="topbar">
        <div>
          <h1>Campaigns</h1>
          <div className="muted">Signed in as {auth.full_name || auth.user}</div>
        </div>
        <button className="btn-ghost" onClick={onLogout}>Sign out</button>
      </div>
      <div className="card">
        {rows === null && <div className="muted">Loading…</div>}
        {err && <div className="error">{err}</div>}
        {rows && rows.length === 0 && <div className="muted">No campaigns found.</div>}
        {rows && rows.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Campaign</th>
                <th>ID</th>
                <th>Status</th>
                <th className="num">Hopper</th>
                <th style={{ textAlign: "right" }}>On / Off</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.campaign_id}>
                  <td>{c.campaign_name}</td>
                  <td className="muted">{c.campaign_id}</td>
                  <td>
                    <span className={`badge ${c.active === "Y" ? "on" : "off"}`}>
                      {c.active === "Y" ? "Active" : "Inactive"}
                    </span>
                  </td>
                  <td className="num">{c.hopper_count}</td>
                  <td style={{ textAlign: "right" }}>
                    <label className="switch">
                      <input type="checkbox" checked={c.active === "Y"}
                             disabled={savingId === c.campaign_id}
                             onChange={() => toggle(c)} />
                      <span className="slider" />
                    </label>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="muted" style={{ marginTop: 14, textAlign: "center" }}>
        VICIdial Client Panel · v0.1
      </div>
    </div>
  );
}

export default function App() {
  const [auth, setAuth] = useState(() => {
    try {
      const token = localStorage.getItem(TOKEN_KEY);
      const raw = localStorage.getItem(USER_KEY);
      return token && raw ? { token, ...JSON.parse(raw) } : null;
    } catch { return null; }
  });

  const onLogin = (res) => {
    try {
      localStorage.setItem(TOKEN_KEY, res.token);
      localStorage.setItem(USER_KEY, JSON.stringify({ user: res.user, full_name: res.full_name }));
    } catch { /* ignore */ }
    setAuth(res);
  };

  const onLogout = useCallback(() => {
    try {
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(USER_KEY);
    } catch { /* ignore */ }
    setAuth(null);
  }, []);

  return auth
    ? <Campaigns auth={auth} onLogout={onLogout} />
    : <Login onLogin={onLogin} />;
}
