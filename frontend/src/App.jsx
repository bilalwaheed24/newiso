import React, { useState, useEffect, useCallback } from "react";
import { api } from "./api";
import { AuthCtx, setTimeZones, tzShort } from "./components/common";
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
import { ClientShell } from "./client/ClientShell";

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
    { key: "remote", label: "Bots" },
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
          <button className="btn-ghost" onClick={onLogout}>Sign out</button>
        </div>
      </aside>
      <AuthCtx.Provider value={{ ...auth, go }}>
      <main className="content">
        <header className="top-bar">
          <button className="menu-toggle" onClick={() => setMenuOpen((o) => !o)} aria-label="Menu">☰</button>
          <div className="who" data-testid="who">
            <b>{auth.full_name || auth.user}</b> <span className="muted">({auth.user})</span>
            <span className={`role-tag ${auth.role}`}>{auth.role === "owner" ? "Owner" : "Client manager"}</span>
            {auth.role !== "owner" && <span className="client-tag">Client: {auth.group_name || auth.user_group} ({auth.user_group})</span>}
            <span className="muted tz-tag" title={`Times are shown in ${auth.display_tz}. The dialer itself runs on ${auth.server_tz}.`}>🕒 {auth.display_tz} ({tzShort(auth.display_tz)})</span>
          </div>
        </header>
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
        <div className="muted foot">VICIdial Client Panel · v0.9</div>
      </main>
      </AuthCtx.Provider>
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
  if (auth) setTimeZones(auth.display_tz, auth.server_tz);
  if (auth && auth.role !== "owner") return <ClientShell auth={auth} onLogout={onLogout} />;
  return auth
    ? <Shell auth={auth} onLogout={onLogout} />
    : <Login key={loginKey} onLogin={(r) => api("/api/me").then(setAuth).catch(() => setAuth(r))} />;
}
