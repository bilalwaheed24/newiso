import React, { useState } from "react";
import { api, PLAIN_ERRORS, takeSessionEnded } from "../api";

export function Login({ onLogin }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [note] = useState(() => (takeSessionEnded() ? PLAIN_ERRORS[401] : ""));
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      const res = await api("/api/login", { method: "POST", body: { username, password } });
      onLogin(res);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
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
        {note && !err && <div className="notice">{note}</div>}
        {err && <div className="error">{err}</div>}
      </form>
    </div>
  );
}

export function ForcePassword({ auth, onDone, onLogout }) {
  const [p1, setP1] = useState("");
  const [p2, setP2] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (p1 !== p2) { setErr("The two passwords do not match."); return; }
    if (p1.length < 8) { setErr("Password must be at least 8 characters."); return; }
    if (p1.toLowerCase() === auth.user.toLowerCase()) { setErr("Password cannot be the same as your user ID."); return; }
    setBusy(true); setErr("");
    try {
      await api("/api/me/password", { method: "POST", body: { new_password: p1 } });
      onDone();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <h1>Choose a new password</h1>
        <div className="muted">For your security, set your own password before continuing.</div>
        <label>New password</label>
        <input type="password" value={p1} onChange={(e) => setP1(e.target.value)} autoComplete="new-password" autoFocus />
        <label>Repeat new password</label>
        <input type="password" value={p2} onChange={(e) => setP2(e.target.value)} autoComplete="new-password" />
        <button className="btn-primary" disabled={busy || !p1 || !p2}>{busy ? "Saving…" : "Save password"}</button>
        {err && <div className="error">{err}</div>}
        <button type="button" className="btn-ghost" style={{ marginTop: 8 }} onClick={onLogout}>Sign out</button>
      </form>
    </div>
  );
}
