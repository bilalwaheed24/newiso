import React, { useState, useEffect, useCallback } from "react";

// Auth lives in an httpOnly cookie set by the server; the browser sends it
// automatically (same origin). We never read the token in JS.
function api(path, { method = "GET", body } = {}) {
  return fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  }).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      const err = new Error(data.detail || `Error ${r.status}`);
      err.status = r.status;
      throw err;
    }
    return data;
  });
}

function ConfirmModal({ title, message, confirmLabel, onConfirm, onCancel }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="modal card" role="dialog" aria-modal="true"
           aria-label={title} onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <p className="muted">{message}</p>
        <div className="modal-actions">
          <button className="btn-ghost" onClick={onCancel}>Cancel</button>
          <button className="btn-danger" onClick={onConfirm} autoFocus>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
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

function Switch({ on, disabled, busy, onChange, label }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled || busy}
      className={`switch-btn ${on ? "on" : "off"}`}
      onClick={onChange}
    >
      <span className="switch-track"><span className="switch-thumb" /></span>
    </button>
  );
}

function Campaigns({ auth, onLogout }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [savingId, setSavingId] = useState(null);
  const [confirm, setConfirm] = useState(null); // campaign pending OFF

  const load = useCallback(async () => {
    setErr("");
    try {
      const data = await api("/api/campaigns");
      setRows(data);
    } catch (e) {
      if (e.status === 401) return onLogout();
      setErr(e.message);
    }
  }, [onLogout]);

  useEffect(() => { load(); }, [load]);

  const applyToggle = async (c, next) => {
    setSavingId(c.campaign_id);
    setErr("");
    try {
      await api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/toggle`, {
        method: "POST", body: { active: next },
      });
      setRows((rs) => rs.map((r) =>
        r.campaign_id === c.campaign_id ? { ...r, active: next } : r));
    } catch (e) {
      if (e.status === 401) return onLogout();
      setErr(e.message);
    } finally {
      setSavingId(null);
    }
  };

  const onSwitch = (c) => {
    const next = c.active === "Y" ? "N" : "Y";
    if (next === "N") {
      setConfirm(c);          // ask before turning OFF
    } else {
      applyToggle(c, "Y");
    }
  };

  return (
    <div className="wrap">
      <div className="topbar">
        <div>
          <h1>Campaigns</h1>
          <div className="muted">
            Signed in as {auth.full_name || auth.user}
            {auth.role && (
              <span className={`role-tag ${auth.role}`}>
                {auth.role === "owner" ? "Owner" : "Client"}
              </span>
            )}
          </div>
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
                    <Switch
                      on={c.active === "Y"}
                      busy={savingId === c.campaign_id}
                      onChange={() => onSwitch(c)}
                      label={`Turn campaign ${c.campaign_name} ${c.active === "Y" ? "off" : "on"}`}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="muted" style={{ marginTop: 14, textAlign: "center" }}>
        VICIdial Client Panel · v0.2
      </div>

      {confirm && (
        <ConfirmModal
          title="Turn campaign off?"
          message={`"${confirm.campaign_name}" (${confirm.campaign_id}) will stop dialing until you turn it back on.`}
          confirmLabel="Turn off"
          onCancel={() => setConfirm(null)}
          onConfirm={() => { const c = confirm; setConfirm(null); applyToggle(c, "N"); }}
        />
      )}
    </div>
  );
}

export default function App() {
  const [auth, setAuth] = useState(undefined); // undefined = checking
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    api("/api/me")
      .then((me) => setAuth(me))
      .catch(() => setAuth(null))
      .finally(() => setChecking(false));
  }, []);

  const onLogout = useCallback(async () => {
    try { await api("/api/logout", { method: "POST" }); } catch { /* ignore */ }
    setAuth(null);
  }, []);

  if (checking) {
    return <div className="login-wrap"><div className="muted">Loading…</div></div>;
  }
  return auth
    ? <Campaigns auth={auth} onLogout={onLogout} />
    : <Login onLogin={setAuth} />;
}
