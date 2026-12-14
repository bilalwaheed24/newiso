import React, { useState, useEffect, useCallback } from "react";
import { api } from "./api";
import { Calls } from "./screens/Calls";
import { Campaigns } from "./screens/Campaigns";
import { Dnc } from "./screens/Dnc";
import { Leads } from "./screens/Leads";
import { Login, ForcePassword } from "./screens/Login";
import { Owner } from "./screens/Owner";
import { Inbound } from "./screens/Inbound";
import { Scripts } from "./screens/Scripts";
import { AgentStats } from "./screens/AgentStats";
import { PauseCodes } from "./screens/PauseCodes";
import { Realtime } from "./screens/Realtime";
import { RemoteAgents } from "./screens/RemoteAgents";
import { Reports } from "./screens/Reports";
import { Users } from "./screens/Users";

function Shell({ auth, onLogout }) {
  const [view, setView] = useState("campaigns");
  const [menuOpen, setMenuOpen] = useState(false);
  const nav = [
    { key: "campaigns", label: "Campaigns" },
    { key: "realtime", label: "Real-time" },
    { key: "inbound", label: "Inbound" },
    { key: "calls", label: "Calls" },
    { key: "leads", label: "Leads" },
    { key: "dnc", label: "DNC" },
    { key: "pause", label: "Pause reasons" },
    { key: "scripts", label: "Scripts" },
    { key: "remote", label: "Remote agents" },
    { key: "reports", label: "Reports" },
    { key: "agentstats", label: "Agent stats" },
    { key: "users", label: "Users" },
    ...(auth.role === "owner" ? [{ key: "owner", label: "Owner" }] : []),
  ];
  const go = (k) => { setView(k); setMenuOpen(false); };
  return (
    <div className="shell">
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="brand">Dialer Panel</div>
        <nav>
          {nav.map((n) => (
            <button key={n.key} className={`nav-item ${view === n.key ? "active" : ""}`}
              onClick={() => go(n.key)}>{n.label}</button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="muted" style={{ marginBottom: 6 }}>
            {auth.full_name || auth.user}
            {auth.role && <span className={`role-tag ${auth.role}`}>
              {auth.role === "owner" ? "Owner" : auth.role === "agent" ? "Agent" : "Client"}</span>}
          </div>
          <button className="btn-ghost" onClick={onLogout}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        <button className="menu-toggle" onClick={() => setMenuOpen((o) => !o)} aria-label="Menu">☰</button>
        {view === "campaigns" && <Campaigns auth={auth} onLogout={onLogout} onGo={go} />}
        {view === "realtime" && <Realtime auth={auth} onLogout={onLogout} />}
        {view === "inbound" && <Inbound onLogout={onLogout} />}
        {view === "calls" && <Calls onLogout={onLogout} />}
        {view === "leads" && <Leads auth={auth} onLogout={onLogout} />}
        {view === "dnc" && <Dnc auth={auth} onLogout={onLogout} />}
        {view === "pause" && <PauseCodes onLogout={onLogout} />}
        {view === "scripts" && <Scripts onLogout={onLogout} />}
        {view === "remote" && <RemoteAgents onLogout={onLogout} />}
        {view === "reports" && <Reports onLogout={onLogout} />}
        {view === "agentstats" && <AgentStats onLogout={onLogout} />}
        {view === "users" && <Users auth={auth} onLogout={onLogout} />}
        {view === "owner" && auth.role === "owner" && <Owner onLogout={onLogout} />}
        <div className="muted foot">VICIdial Client Panel · v0.6</div>
      </main>
    </div>
  );
}

export default function App() {
  const [auth, setAuth] = useState(null);
  const [checking, setChecking] = useState(true);
  // Bumped on sign-out so <Login> remounts as a fresh instance with empty
  // fields — no previous username/password can linger in React state.
  const [loginKey, setLoginKey] = useState(0);
  useEffect(() => {
    // Auth now lives in an httpOnly cookie; drop any token/user left in
    // localStorage by older builds so nothing sensitive lingers in the browser.
    try { localStorage.removeItem("panel_token"); localStorage.removeItem("panel_user"); } catch { /* ignore */ }
    api("/api/me").then(setAuth).catch(() => setAuth(null)).finally(() => setChecking(false));
  }, []);
  const onLogout = useCallback(async () => {
    try { await api("/api/logout", { method: "POST" }); } catch { /* ignore */ }
    setAuth(null);            // drops Shell and all its in-memory state
    setLoginKey((k) => k + 1); // force a clean Login form
  }, []);
  if (checking) return <div className="login-wrap"><div className="muted">Loading…</div></div>;
  if (auth && auth.must_change_password) {
    return <ForcePassword auth={auth} onLogout={onLogout}
      onDone={() => setAuth((a) => ({ ...a, must_change_password: false }))} />;
  }
  if (auth && auth.role === "agent") {
    return (
      <div className="login-wrap">
        <div className="card login-card">
          <h2>Your password is set</h2>
          <p>This panel is for team managers. To take calls, use the agent screen your manager gave you.</p>
          <button className="btn-ghost" onClick={onLogout}>Sign out</button>
        </div>
      </div>
    );
  }
  return auth
    ? <Shell auth={auth} onLogout={onLogout} />
    : <Login key={loginKey} onLogin={setAuth} />;
}
