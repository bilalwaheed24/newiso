// Client Panel v1: what a client (role "client") sees. Six menu items, mobile bottom tabs.
import React, { useState, useCallback } from "react";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "./client.css";
import { AuthCtx, tzShort } from "../components/common";
import { Home } from "./Home";
import { Campaign } from "./Campaign";
import { Campaigns } from "./Campaigns";
import { Leads } from "./Leads";
import { Users } from "./Users";
import { RemoteAgents } from "./RemoteAgents";
import { Reports } from "./Reports";

const ICON = {
  home: <path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z" />,
  campaigns: <><path d="M3 11v2a1 1 0 0 0 1 1h2l5 4V6L6 10H4a1 1 0 0 0-1 1z" /><path d="M15.5 8.5a5 5 0 0 1 0 7" /></>,
  leads: <><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></>,
  users: <><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20c.8-3.5 3.4-5.5 6.5-5.5s5.7 2 6.5 5.5" /><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18 14.8c1.8.8 3 2.6 3.5 5.2" /></>,
  remote: <><rect x="5" y="8" width="14" height="11" rx="3" /><circle cx="9.5" cy="13.5" r="1.3" /><circle cx="14.5" cy="13.5" r="1.3" /><path d="M12 8V4M10 4h4" /></>,
  reports: <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />,
};
const NAV = [
  ["home", "Home"], ["campaigns", "Campaigns"], ["leads", "Leads"], ["users", "Users"], ["remote", "Remote agents"], ["reports", "Reports"],
];
const SHORT = { remote: "Remote" };

function Icon({ k }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{ICON[k]}</svg>;
}

export function ClientShell({ auth, onLogout }) {
  // view: {name, id?, tab?}
  // a link like ?report=out&campaigns=SOLAR opens Reports with those options
  const [view, setView] = useState(() => (new URLSearchParams(window.location.search).has("report") ? { name: "reports" } : { name: "home" }));
  const go = useCallback((name, extra = {}) => {
    if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
    setView({ name, ...extra, nonce: Date.now() }); window.scrollTo(0, 0);
  }, []);
  const openCampaign = useCallback((id, tab) => go("campaign", { id, tab }), [go]);
  const section = view.name === "campaign" ? "campaigns" : view.name;
  const client = auth.group_name || auth.user_group;
  const tz = tzShort(auth.display_tz);
  const props = { auth, go, openCampaign, onLogout };
  return (
    <AuthCtx.Provider value={{ ...auth, go }}>
      <div className="cp">
        <aside className="cp-nav" aria-label="Main menu">
          <div className="cp-brand"><div className="cp-logo" aria-hidden="true">CP</div><div className="cp-brand-name">Client Panel</div></div>
          <div className="cp-client">{client}</div>
          <nav>
            {NAV.map(([k, label]) => (
              <button key={k} type="button" className={`cp-nav-item ${section === k ? "on" : ""}`} aria-current={section === k ? "page" : undefined}
                onClick={() => go(k)}><Icon k={k} />{label}</button>
            ))}
          </nav>
          <div className="cp-nav-foot" data-testid="who">Signed in as <b>{auth.full_name || auth.user}</b><br />Times in {tz}</div>
          <button type="button" className="cp-signout" onClick={onLogout}>Sign out</button>
        </aside>
        <header className="cp-mhead">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div className="cp-logo" aria-hidden="true">CP</div>
            <div><div className="n">Client Panel</div><div className="c">{client} · Times in {tz}</div></div>
          </div>
          <button type="button" className="cp-signout" onClick={onLogout}>Sign out</button>
        </header>
        <main className="cp-main">
          {view.name === "home" && <Home {...props} />}
          {view.name === "campaign" && <Campaign key={view.id} id={view.id} tab={view.tab} {...props} />}
          {view.name === "campaigns" && <Campaigns {...props} wizard={view.wizard} copy={view.copy} />}
          {view.name === "leads" && <Leads {...props} campaign={view.campaign} />}
          {view.name === "users" && <Users {...props} />}
          {view.name === "remote" && <RemoteAgents {...props} />}
          {view.name === "reports" && <Reports key={view.nonce || 0} {...props} campaign={view.campaign} report={view.report} />}
          <div className="cp-muted">Client Panel · v1.0</div>
        </main>
        <nav className="cp-tabbar" aria-label="Main menu">
          {NAV.map(([k, label]) => (
            <button key={k} type="button" className={section === k ? "on" : ""} aria-current={section === k ? "page" : undefined}
              onClick={() => go(k)}><Icon k={k} />{SHORT[k] || label}</button>
          ))}
        </nav>
      </div>
    </AuthCtx.Provider>
  );
}
