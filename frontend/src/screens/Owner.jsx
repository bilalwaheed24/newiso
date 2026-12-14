import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { ConfirmModal, DownloadBtn, Switch } from "../components/common";

export function Owner({ onLogout }) {
  const [clientsKey, setClientsKey] = useState(0);
  const [camps, setCamps] = useState(null);
  const [agentLimits, setAgentLimits] = useState(null);
  const [stuck, setStuck] = useState("");
  const [sl, setSl] = useState("");
  const [log, setLog] = useState(null);
  const [logPage, setLogPage] = useState(1);
  const [area, setArea] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const loadCamps = useCallback(async () => {
    try { setCamps(await api("/api/owner/campaign-settings")); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  const loadLimits = useCallback(async () => {
    try { setAgentLimits(await api("/api/owner/agent-limits")); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  const loadStuck = useCallback(async () => {
    try { const s = await api("/api/owner/settings"); setStuck(String(s.stuck_minutes)); setSl(String(s.service_level_seconds)); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  const loadLog = useCallback(async (pg, ar) => {
    try {
      const q = new URLSearchParams({ page: pg, page_size: 50, ...(ar ? { area: ar } : {}) });
      setLog(await api(`/api/owner/change-log?${q.toString()}`)); setLogPage(pg);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  useEffect(() => { loadCamps(); loadLimits(); loadStuck(); loadLog(1, ""); },
    [loadCamps, loadLimits, loadStuck, loadLog]);

  const save = (c, patch) => {
    setBusy(true); setErr("");
    api("/api/owner/campaign-settings", { method: "PUT", body: { campaign_id: c.campaign_id, locked: c.locked, dial_min: c.dial_min, dial_max: c.dial_max, ...patch } })
      .then(loadCamps).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setBusy(false));
  };
  const toggleLock = (c) => save(c, { locked: !c.locked });
  const [redial, setRedial] = useState({});
  useEffect(() => {
    (camps || []).forEach((c) => api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/redial`)
      .then((d) => setRedial((m) => ({ ...m, [c.campaign_id]: d.limits }))).catch(() => {}));
  }, [camps]);
  const [dsLock, setDsLock] = useState({});
  useEffect(() => {
    (camps || []).forEach((c) => api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/page`)
      .then((d) => setDsLock((m) => ({ ...m, [c.campaign_id]: d.dial_statuses_locked }))).catch(() => {}));
  }, [camps]);
  const toggleDsLock = (c) => {
    const next = !dsLock[c.campaign_id];
    setBusy(true); setErr("");
    api("/api/owner/lock-dial-statuses", { method: "PUT", body: { campaign_id: c.campaign_id, locked: next } })
      .then(() => setDsLock((m) => ({ ...m, [c.campaign_id]: next })))
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setBusy(false));
  };
  const setRedialLimits = (c) => {
    const cur = redial[c.campaign_id];
    const h = window.prompt(`Shortest wait before calling again, in hours, for ${c.campaign_name} (blank = clients cannot change call-again rules):`, cur ? cur.min_hours : "");
    if (h === null) return;
    const body = { campaign_id: c.campaign_id, min_hours: null, max_attempts: null };
    if (h !== "") {
      const a = window.prompt(`Most extra tries clients may set for ${c.campaign_name} (1-10):`, cur ? cur.max_attempts : "2");
      if (a === null) return;
      body.min_hours = Number(h); body.max_attempts = Number(a);
    }
    setBusy(true); setErr("");
    api("/api/owner/redial-limits", { method: "PUT", body })
      .then((r) => setRedial((m) => ({ ...m, [c.campaign_id]: r.limits })))
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setBusy(false));
  };
  const setLimits = (c) => {
    const mn = window.prompt(`Min dial level for ${c.campaign_name} (blank = disable client changes):`, c.dial_min ?? "");
    if (mn === null) return;
    if (mn === "") return save(c, { dial_min: null, dial_max: null });
    const mx = window.prompt(`Max dial level for ${c.campaign_name}:`, c.dial_max ?? "");
    if (mx === null) return;
    save(c, { dial_min: Number(mn), dial_max: Number(mx) });
  };

  const setAgentLimit = (g) => {
    const v = window.prompt(
      `Max agents for client group ${g.user_group} (0 or more; currently ${g.max_agents ?? "unlimited"}):`,
      g.max_agents ?? "");
    if (v === null || v === "") return;
    const n = Number(v);
    if (!Number.isInteger(n) || n < 0) { setErr("Max agents must be a whole number ≥ 0"); return; }
    setBusy(true); setErr(""); setMsg("");
    api("/api/owner/agent-limits", { method: "PUT",
      body: { user_group: g.user_group, max_agents: n } })
      .then(() => { setMsg(`Limit updated for ${g.user_group}.`); return loadLimits(); })
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setBusy(false));
  };
  const saveStuck = () => {
    const n = Number(stuck); const sls = Number(sl);
    if (!(n >= 1 && n <= 120)) { setErr("Stuck minutes must be 1-120"); return; }
    if (!(sls >= 1 && sls <= 600)) { setErr("Service level seconds must be 1-600"); return; }
    setBusy(true); setErr(""); setMsg("");
    api("/api/owner/settings", { method: "PUT", body: { stuck_minutes: n, service_level_seconds: sls } })
      .then(() => { setMsg("Real-time settings saved."); return loadStuck(); })
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setBusy(false));
  };

  const totalPages = log ? Math.max(1, Math.ceil(log.total / log.page_size)) : 1;

  return (
    <div>
      <h1 className="page-title">Owner area</h1>
      <ClientsCard onLogout={onLogout} reloadKey={clientsKey} />
      <NewClientForm onLogout={onLogout} onCreated={() => setClientsKey((k) => k + 1)} />
      <TemplatesCard onLogout={onLogout} />
      <CarriersCard onLogout={onLogout} />
      <ArchivedCard onLogout={onLogout} />
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}

      <div className="card">
        <h2 className="sub">Campaign controls</h2>
        <div className="muted" style={{ marginBottom: 8 }}>Lock a campaign so clients can't toggle it, and set the dial-level range clients may use.</div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Campaign</th><th>Dial lvl</th><th>Locked</th><th>Client dial range</th><th>Call-again limits</th><th></th></tr></thead>
            <tbody>
              {camps && camps.map((c) => (
                <tr key={c.campaign_id}>
                  <td>{c.campaign_name} <span className="muted">({c.campaign_id})</span></td>
                  <td className="num">{c.auto_dial_level}</td>
                  <td>{c.locked ? "🔒 yes" : "no"}</td>
                  <td>{c.dial_min != null ? `${c.dial_min} – ${c.dial_max}` : <span className="muted">disabled</span>}</td>
                  <td>{redial[c.campaign_id] ? `≥ ${redial[c.campaign_id].min_hours} h, ≤ ${redial[c.campaign_id].max_attempts} tries` : <span className="muted">disabled</span>}</td>
                  <td className="actions">
                    <button className="btn-ghost" disabled={busy} onClick={() => toggleLock(c)}>{c.locked ? "Unlock" : "Lock"}</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => setLimits(c)}>Dial range</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => setRedialLimits(c)}>Call-again limits</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => toggleDsLock(c)} title="Lock which call results clients may choose to call again">{dsLock[c.campaign_id] ? "Unlock who-gets-called" : "Lock who-gets-called"}</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Agent limits per client</h2>
        <div className="muted" style={{ marginBottom: 8 }}>Cap how many active agents each client group may have. Adding an agent above the cap is refused.</div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Client group</th><th className="num">Current</th><th className="num">Max</th><th></th></tr></thead>
            <tbody>
              {agentLimits && agentLimits.map((g) => (
                <tr key={g.user_group}>
                  <td>{g.user_group} <span className="muted">{g.group_name}</span></td>
                  <td className="num">{g.current_agents}</td>
                  <td className="num">{g.max_agents ?? "∞"}</td>
                  <td><button className="btn-ghost" disabled={busy} onClick={() => setAgentLimit(g)}>Set limit</button></td>
                </tr>
              ))}
              {agentLimits && agentLimits.length === 0 && <tr><td colSpan={4} className="muted">No client groups.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Real-time settings</h2>
        <div className="muted" style={{ marginBottom: 8 }}>On Real-time, an agent paused or stuck on a dead call longer than this is flagged red.</div>
        <div className="filters">
          <div>
            <label>Stuck limit (minutes)</label>
            <input type="number" min="1" max="120" value={stuck}
                   onChange={(e) => setStuck(e.target.value)} style={{ width: 120 }} />
          </div>
          <div>
            <label>Inbound service level (seconds)</label>
            <input type="number" min="1" max="600" value={sl}
                   onChange={(e) => setSl(e.target.value)} style={{ width: 120 }} />
          </div>
        </div>
        <button className="btn-primary inline" disabled={busy} onClick={saveStuck}>Save</button>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">Change log</h2>
          <select value={area} onChange={(e) => { setArea(e.target.value); loadLog(1, e.target.value); }} style={{ width: 180 }}>
            <option value="">All areas</option>
            <option value="campaigns">Campaigns</option>
            <option value="users">Users</option>
            <option value="owner">Owner</option>
            <option value="reports">Reports</option>
            <option value="leads">Leads</option>
            <option value="dnc">DNC</option>
            <option value="security">Security</option>
          </select>
          <DownloadBtn filename="change_log.csv" rows={(log && log.rows) || []}
            columns={[{ key: "changed_at", label: "When" }, { key: "panel_user", label: "Who" },
              { key: "area", label: "Area" }, { key: "action", label: "Action" },
              { key: "target", label: "Target" }, { key: "old_value", label: "Old" },
              { key: "new_value", label: "New" }, { key: "client_ip", label: "IP" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>When</th><th>Who</th><th>Area</th><th>Action</th><th>Target</th><th>Old → New</th><th>IP</th></tr></thead>
            <tbody>
              {log && log.rows.map((r, i) => (
                <tr key={i}>
                  <td>{r.changed_at}</td><td>{r.panel_user}</td><td>{r.area}</td>
                  <td>{r.action}</td><td>{r.target}</td>
                  <td className="muted">{r.old_value != null ? r.old_value : "—"} → {r.new_value != null ? r.new_value : "—"}</td>
                  <td className="muted">{r.client_ip}</td>
                </tr>
              ))}
              {log && log.rows.length === 0 && <tr><td colSpan={7} className="muted">No changes logged.</td></tr>}
            </tbody>
          </table>
        </div>
        {log && log.total > 0 && (
          <div className="pager">
            <button className="btn-ghost" disabled={logPage <= 1} onClick={() => loadLog(logPage - 1, area)}>‹ Prev</button>
            <span className="muted">Page {logPage} / {totalPages} · {log.total} entries</span>
            <button className="btn-ghost" disabled={logPage >= totalPages} onClick={() => loadLog(logPage + 1, area)}>Next ›</button>
          </div>
        )}
      </div>
    </div>
  );
}

function ClientsCard({ onLogout, reloadKey }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [ask, setAsk] = useState(null);
  const [msg, setMsg] = useState("");
  const switchClient = async (g, off) => {
    setErr(""); setMsg("");
    try {
      const r = await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/${off ? "disable" : "enable"}`, { method: "POST" });
      setMsg(off ? `${g.user_group} is off: ${r.logins_off.length} logins and ${r.campaigns_off.length} campaigns turned off.`
        : `${g.user_group} is on again: ${r.logins_on.length} logins turned on. Campaigns stay off until the client turns them on.`);
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const load = useCallback(() => {
    api("/api/owner/clients").then(setRows).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);
  useEffect(() => { load(); }, [load, reloadKey]);
  const num = (label, cur) => {
    const v = window.prompt(label, cur ?? "");
    if (v === null) return undefined;
    return v === "" ? null : Number(v);
  };
  const edit = async (g) => {
    const l = g.limits;
    const mc = num(`Most campaigns for ${g.user_group} (blank = no limit):`, l.max_campaigns); if (mc === undefined) return;
    const ml = num(`Most lists for ${g.user_group} (blank = no limit):`, l.max_lists); if (ml === undefined) return;
    const lo = num(`First list number for ${g.user_group} (blank = client cannot create lists):`, l.list_id_min); if (lo === undefined) return;
    let hi = null;
    if (lo !== null) { hi = num(`Last list number for ${g.user_group}:`, l.list_id_max ?? (lo + 99)); if (hi === undefined) return; }
    const tp = window.prompt(`Templates ${g.user_group} may use, separated by spaces (blank = none):`, (l.allowed_templates || []).join(" "));
    if (tp === null) return;
    const bl = num(`Most bot lines for ${g.user_group} (blank = client cannot change bots):`, l.max_bot_lines); if (bl === undefined) return;
    setErr("");
    try {
      await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/limits`, { method: "PUT",
        body: { max_campaigns: mc, max_lists: ml, list_id_min: lo, list_id_max: hi, max_bot_lines: bl, allowed_templates: tp.split(/\s+/).filter(Boolean) } });
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Clients and their limits</h2>
      <div className="muted" style={{ marginBottom: 8 }}>Each client is a user group. These limits are checked on the server for every change the client makes.</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {ask && <ConfirmModal title={`Turn off client ${ask.group_name}?`}
        message="All their logins are turned off and all their campaigns stop calling. Turning the client on again restores the logins; campaigns stay off."
        confirmLabel="Turn client off" onCancel={() => setAsk(null)} onConfirm={() => { const g = ask; setAsk(null); switchClient(g, true); }} />}
      <div className="table-scroll">
        <table className="mini">
          <thead><tr><th>Client</th><th>Campaigns</th><th className="num">Agents</th><th className="num">Lists</th><th>List numbers</th><th>Templates</th><th></th></tr></thead>
          <tbody>
            {(rows || []).map((g) => (
              <tr key={g.user_group}>
                <td>{g.group_name} <span className="muted">({g.user_group})</span></td>
                <td className="muted">{g.allowed_campaigns.join(" ")}{g.limits.max_campaigns != null && ` (max ${g.limits.max_campaigns})`}</td>
                <td className="num">{g.agents}{g.limits.max_agents != null && ` / ${g.limits.max_agents}`}</td>
                <td className="num">{g.lists ?? "—"}{g.limits.max_lists != null && ` / ${g.limits.max_lists}`}</td>
                <td>{g.limits.list_id_min != null ? `${g.limits.list_id_min} – ${g.limits.list_id_max}` : <span className="muted">not set</span>}</td>
                <td className="muted">{(g.limits.allowed_templates || []).join(" ") || "—"}</td>
                <td className="actions"><button className="btn-ghost" onClick={() => edit(g)}>Limits</button>
                  {g.limits.disabled
                    ? <button className="btn-ghost" onClick={() => switchClient(g, false)}>Turn on</button>
                    : <button className="btn-ghost" onClick={() => setAsk(g)}>Turn off</button>}
                  {g.limits.disabled && <span className="badge off">off</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function NewClientForm({ onLogout, onCreated }) {
  const empty = { user_group: "", group_name: "", allowed_campaigns: [], max_agents: "", max_campaigns: "", max_lists: "",
    list_id_min: "", list_id_max: "", allowed_templates: "", m_user: "", m_full_name: "", m_password: "" };
  const [f, setF] = useState(empty);
  const [camps, setCamps] = useState([]);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/campaigns").then(setCamps).catch((e) => { if (e.status === 401) onLogout(); }); }, [onLogout]);
  const n = (v) => (v === "" ? null : Number(v));
  const toggleCamp = (id) => setF((x) => ({ ...x, allowed_campaigns: x.allowed_campaigns.includes(id) ? x.allowed_campaigns.filter((c) => c !== id) : [...x.allowed_campaigns, id] }));
  const create = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await api("/api/owner/clients", { method: "POST", body: {
        user_group: f.user_group, group_name: f.group_name, allowed_campaigns: f.allowed_campaigns,
        max_agents: n(f.max_agents), max_campaigns: n(f.max_campaigns), max_lists: n(f.max_lists),
        list_id_min: n(f.list_id_min), list_id_max: n(f.list_id_max),
        allowed_templates: f.allowed_templates.split(/\s+/).filter(Boolean),
        manager: { user: f.m_user, full_name: f.m_full_name, password: f.m_password } } });
      setMsg(`Client ${r.user_group} created. Manager ${r.manager} can sign in now and must choose a new password.`);
      setF(empty); onCreated && onCreated();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">New client</h2>
      <div className="muted" style={{ marginBottom: 8 }}>Creates the client group, its campaigns, its limits and the manager's panel login in one step.</div>
      <div className="filters">
        <div><label>Client ID (capitals)</label><input maxLength={20} value={f.user_group} onChange={(e) => setF({ ...f, user_group: e.target.value.toUpperCase() })} placeholder="ACME" /></div>
        <div style={{ flex: 1 }}><label>Client name</label><input maxLength={40} value={f.group_name} onChange={set("group_name")} placeholder="Acme Ltd" /></div>
      </div>
      <label>Campaigns this client may use</label>
      <div className="status-grid">
        {camps.map((c) => <label key={c.campaign_id} className="check-row"><input type="checkbox" checked={f.allowed_campaigns.includes(c.campaign_id)} onChange={() => toggleCamp(c.campaign_id)} /> {c.campaign_name} ({c.campaign_id})</label>)}
      </div>
      <div className="filters">
        <div><label>Max agents</label><input type="number" min="0" value={f.max_agents} onChange={set("max_agents")} /></div>
        <div><label>Max campaigns</label><input type="number" min="0" value={f.max_campaigns} onChange={set("max_campaigns")} /></div>
        <div><label>Max lists</label><input type="number" min="0" value={f.max_lists} onChange={set("max_lists")} /></div>
        <div><label>List numbers from</label><input type="number" min="1000" value={f.list_id_min} onChange={set("list_id_min")} /></div>
        <div><label>to</label><input type="number" min="1000" value={f.list_id_max} onChange={set("list_id_max")} /></div>
        <div><label>Templates (space separated)</label><input value={f.allowed_templates} onChange={set("allowed_templates")} /></div>
      </div>
      <div className="filters">
        <div><label>Manager username</label><input maxLength={20} value={f.m_user} onChange={set("m_user")} /></div>
        <div><label>Manager full name</label><input value={f.m_full_name} onChange={set("m_full_name")} /></div>
        <div><label>First password</label><input type="password" autoComplete="new-password" value={f.m_password} onChange={set("m_password")} /></div>
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <button className="btn-primary inline" disabled={busy || !f.user_group || !f.group_name || !f.m_user || !f.m_full_name || !f.m_password} onClick={create}>Create client</button>
    </div>
  );
}

function TemplatesCard({ onLogout }) {
  const [rows, setRows] = useState(null);
  const [camps, setCamps] = useState([]);
  const [f, setF] = useState({ template_id: "", name: "", source_campaign_id: "", notes: "" });
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(() => {
    api("/api/owner/templates").then(setRows).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);
  useEffect(() => { load(); api("/api/campaigns").then((c) => { setCamps(c); if (c.length) setF((x) => ({ ...x, source_campaign_id: c[0].campaign_id })); }).catch(() => {}); }, [load]);
  const create = async () => {
    setErr(""); setMsg("");
    try { const r = await api("/api/owner/templates", { method: "POST", body: f }); setMsg(`Template ${r.template_id} saved as campaign ${r.campaign_id} (off, hidden from clients).`); setF({ ...f, template_id: "", name: "", notes: "" }); load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Campaign templates</h2>
      <div className="muted" style={{ marginBottom: 8 }}>A template is a frozen copy of a campaign with all its dialing internals (carrier, dial prefix, caller ID, server, dial method). Clients only see the template name and can start campaigns from the templates you allow them.</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <div className="table-scroll"><table className="mini">
        <thead><tr><th>Template</th><th>Name</th><th>Made from</th><th>Made</th></tr></thead>
        <tbody>
          {(rows || []).map((t) => <tr key={t.template_id}><td>{t.template_id} <span className="muted">(campaign T{t.template_id})</span></td><td>{t.name}</td><td className="muted">{t.source_campaign_id}</td><td className="muted">{t.created_at} {t.created_by}</td></tr>)}
          {rows && rows.length === 0 && <tr><td colSpan={4} className="muted">No templates yet.</td></tr>}
        </tbody>
      </table></div>
      <div className="filters" style={{ marginTop: 10 }}>
        <div><label>Template ID</label><input maxLength={7} value={f.template_id} onChange={(e) => setF({ ...f, template_id: e.target.value.toUpperCase() })} placeholder="OUTB" /></div>
        <div><label>Name clients see</label><input maxLength={40} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Outbound sales" /></div>
        <div><label>Copy settings from</label>
          <select value={f.source_campaign_id} onChange={(e) => setF({ ...f, source_campaign_id: e.target.value })}>
            {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
          </select></div>
      </div>
      <button className="btn-primary inline" disabled={!f.template_id || !f.name || !f.source_campaign_id} onClick={create}>Save template</button>
    </div>
  );
}

function ArchivedCard({ onLogout }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(() => {
    api("/api/owner/archived").then(setRows).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);
  useEffect(() => { load(); }, [load]);
  const restore = async (r) => {
    setErr(""); setMsg("");
    try { const x = await api("/api/owner/restore", { method: "POST", body: { kind: r.kind, item_id: r.item_id } }); setMsg(`${r.kind} ${r.item_id}: ${x.note}`); load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const label = { campaign: "Campaign", list: "List", pause_code: "Pause reason", template: "Template", carrier: "Carrier", script: "Script" };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Archived</h2>
      <div className="muted" style={{ marginBottom: 8 }}>Clients never delete; they archive. Archived items are off and hidden but stay in reports. Restore brings them back, still off.</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <div className="table-scroll"><table className="mini">
        <thead><tr><th>What</th><th>ID</th><th>Archived</th><th>By</th><th></th></tr></thead>
        <tbody>
          {(rows || []).map((r) => <tr key={r.kind + r.item_id}><td>{label[r.kind] || r.kind}</td><td>{r.item_id}</td><td className="muted">{r.archived_at}</td><td className="muted">{r.archived_by}</td>
            <td><button className="btn-ghost" onClick={() => restore(r)}>Restore</button></td></tr>)}
          {rows && rows.length === 0 && <tr><td colSpan={5} className="muted">Nothing archived.</td></tr>}
        </tbody>
      </table></div>
    </div>
  );
}

// ---- C1: carriers (owner only) ----
const EMPTY_CARRIER = { carrier_id: "", carrier_name: "", carrier_description: "", host: "", port: 5060, auth: "ip",
  username: "", secret: "", codecs: ["ulaw"], dtmf: "rfc2833", prefix: "", strip: "", add_digits: "", server_ip: "0.0.0.0" };

function CarriersCard({ onLogout }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [form, setForm] = useState(null);      // {mode: "new"|"edit", f}
  const [health, setHealth] = useState(null);
  const [view, setView] = useState(null);
  const [ask, setAsk] = useState(null);        // {kind, c}
  const fail = (e) => { if (e.status === 401) return onLogout(); setErr(e.message); };
  const load = useCallback(() => { api("/api/owner/carriers").then(setData).catch(fail); }, [onLogout]); // eslint-disable-line
  useEffect(() => { load(); }, [load]);

  const setActive = async (c, on) => {
    setErr(""); setMsg("");
    try { const r = await api(`/api/owner/carriers/${encodeURIComponent(c.carrier_id)}/active`, { method: "POST", body: { active: on } });
      setMsg(`${c.carrier_id} is ${on ? "on" : "off"}. ${r.note}`); load(); } catch (e) { fail(e); }
  };
  const archive = async (c) => {
    setErr(""); setMsg("");
    try { await api("/api/archive", { method: "POST", body: { kind: "carrier", item_id: c.carrier_id } }); setMsg(`${c.carrier_id} archived (off).`); load(); }
    catch (e) { fail(e); }
  };
  const copy = async (c) => {
    const id = window.prompt(`New carrier ID for the copy of ${c.carrier_id}:`, ""); if (!id) return;
    const name = window.prompt("Name of the copy:", `${c.carrier_name || c.carrier_id} copy`); if (!name) return;
    const prefix = window.prompt("Dial prefix for the copy (must not overlap other carriers):", ""); if (!prefix) return;
    setErr(""); setMsg("");
    try { await api(`/api/owner/carriers/${encodeURIComponent(c.carrier_id)}/copy`, { method: "POST", body: { carrier_id: id, carrier_name: name, prefix } });
      setMsg(`Copy ${id} saved and OFF.`); load(); } catch (e) { fail(e); }
  };
  const openHealth = async (c) => {
    setErr(""); setHealth({ carrier_id: c.carrier_id, loading: true });
    try { setHealth(await api(`/api/owner/carriers/${encodeURIComponent(c.carrier_id)}/health`)); } catch (e) { setHealth(null); fail(e); }
  };
  const setApply = async (on) => {
    setErr(""); setMsg("");
    try { await api("/api/owner/carrier-apply", { method: "PUT", body: { on } }); load(); } catch (e) { fail(e); }
  };
  const edit = (c) => setForm({ mode: "edit", f: { ...EMPTY_CARRIER, ...c.form, secret: "", strip: c.form.strip,
    carrier_id: c.carrier_id, carrier_name: c.carrier_name, carrier_description: c.carrier_description, server_ip: c.server_ip } });
  const rows = (data?.carriers || []).filter((c) => !c.archived);
  const mark = (ok) => (ok === true ? "✓" : ok === false ? "✗" : "–");

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Carriers</h2>
      <div className="muted" style={{ marginBottom: 8 }}>Clients never see carriers. Carriers made in VICIdial admin (such as the bot trunks) are shown read-only.
        New and copied carriers start off.</div>
      {data && (
        <div className="check-row" style={{ marginBottom: 8 }}>
          <input type="checkbox" checked={data.apply_on} onChange={(e) => (e.target.checked ? setAsk({ kind: "apply" }) : setApply(false))} />
          {" "}Apply carrier changes right away <span className="muted">({data.apply_on ? "on: VICIdial rebuilds the Asterisk config after each change" : "off: changes go live at the next Asterisk config rebuild"})</span>
        </div>
      )}
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {ask?.kind === "apply" && <ConfirmModal title="Apply carrier changes right away?"
        message="After every carrier change, VICIdial rebuilds the whole Asterisk SIP config and reloads it. That also re-writes the bot trunks. Turn this on only after the bot team agrees."
        confirmLabel="Turn on" onCancel={() => setAsk(null)} onConfirm={() => { setAsk(null); setApply(true); }} />}
      {ask?.kind === "off" && <ConfirmModal title={`Turn off carrier ${ask.c.carrier_id}?`}
        message="Calls that use its dial prefix will fail once Asterisk picks up the change."
        confirmLabel="Turn off" onCancel={() => setAsk(null)} onConfirm={() => { const c = ask.c; setAsk(null); setActive(c, false); }} />}
      {ask?.kind === "archive" && <ConfirmModal title={`Archive carrier ${ask.c.carrier_id}?`}
        message="It is turned off and hidden. You can restore it from Archived (it stays off)."
        confirmLabel="Archive" onCancel={() => setAsk(null)} onConfirm={() => { const c = ask.c; setAsk(null); archive(c); }} />}
      <div className="table-scroll">
        <table className="mini">
          <thead><tr><th>Carrier</th><th>Trunks</th><th>Address</th><th>Prefix</th><th>On</th><th>In Asterisk</th><th></th></tr></thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.carrier_id}>
                <td>{c.carrier_name || c.carrier_id} <span className="muted">({c.carrier_id})</span>
                  {!c.managed && <span className="badge off" style={{ marginLeft: 6 }}>read-only</span>}</td>
                <td className="muted">{c.peers.join(" ")}</td>
                <td className="muted">{c.hosts.join(" ")}</td>
                <td>{c.prefixes.join(" ")}</td>
                <td>{c.managed
                  ? <Switch on={c.active} label={`Carrier ${c.carrier_id}`} onChange={() => (c.active ? setAsk({ kind: "off", c }) : setActive(c, true))} />
                  : (c.active ? "on" : "off")}</td>
                <td className="muted">{c.in_asterisk === null ? "?" : c.in_asterisk ? "loaded" : (c.active ? "waiting for rebuild" : "no")}</td>
                <td className="actions">
                  <button className="btn-ghost" onClick={() => openHealth(c)}>Health</button>
                  <button className="btn-ghost" onClick={() => setView(view === c.carrier_id ? null : c.carrier_id)}>View</button>
                  {c.managed && <button className="btn-ghost" onClick={() => edit(c)}>Edit</button>}
                  {c.managed && <button className="btn-ghost" onClick={() => copy(c)}>Copy</button>}
                  {c.managed && !c.active && <button className="btn-ghost" onClick={() => setAsk({ kind: "archive", c })}>Archive</button>}
                </td>
              </tr>
            ))}
            {data && rows.length === 0 && <tr><td colSpan={7} className="muted">No carriers yet.</td></tr>}
          </tbody>
        </table>
      </div>
      {view && (() => { const c = rows.find((x) => x.carrier_id === view); return c && (
        <div style={{ marginTop: 10 }}>
          <div className="muted">Trunk settings for {c.carrier_id} (passwords hidden)</div>
          <pre className="code-box">{c.account_entry}{c.registration ? "\n\n" + c.registration : ""}</pre>
          <div className="muted">Dial rule</div>
          <pre className="code-box">{c.dialplan_entry}</pre>
        </div>); })()}
      {health && (
        <div style={{ marginTop: 10 }}>
          <h3 className="sub">Health check: {health.carrier_id}</h3>
          {health.loading ? <div className="muted">Checking…</div> : (<>
            <ul className="plain-list">{health.checks.map((k, i) => <li key={i}><b>{mark(k.ok)}</b> {k.text}</li>)}</ul>
            <div className="table-scroll"><table className="mini">
              <thead><tr><th>Period</th><th className="num">Calls</th><th className="num">Answered</th><th className="num">Answer %</th><th className="num">Could not connect</th></tr></thead>
              <tbody>{[["last_hour", "Last hour"], ["last_24h", "Last 24 hours"], ["last_7d", "Last 7 days"]].map(([k, l]) => (
                <tr key={k}><td>{l}</td><td className="num">{health.calls[k].calls}</td><td className="num">{health.calls[k].answered}</td>
                  <td className="num">{health.calls[k].answer_pct ?? "—"}</td><td className="num">{health.calls[k].failed}</td></tr>))}</tbody>
            </table></div>
            {health.top_reasons_24h.length > 0 && <div className="muted" style={{ marginTop: 6 }}>Top hang-up reasons (24h): {health.top_reasons_24h.map((x) => `${x.code} ${x.reason} (${x.calls})`).join(", ")}</div>}
            <div className="muted" style={{ marginTop: 6 }}>Last call: {health.last_call || "never"}. {health.note}</div>
          </>)}
          <button className="btn-ghost" onClick={() => setHealth(null)}>Close</button>
        </div>
      )}
      {form
        ? <CarrierForm mode={form.mode} initial={form.f} onLogout={onLogout} onCancel={() => setForm(null)}
            onSaved={(note) => { setForm(null); setMsg(note); load(); }} />
        : <button className="btn-primary inline" style={{ marginTop: 10 }} onClick={() => { setMsg(""); setForm({ mode: "new", f: EMPTY_CARRIER }); }}>Add carrier</button>}
    </div>
  );
}

function CarrierForm({ mode, initial, onLogout, onCancel, onSaved }) {
  const [f, setF] = useState(initial);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const toggleCodec = (c) => setF((x) => ({ ...x, codecs: x.codecs.includes(c) ? x.codecs.filter((y) => y !== c) : [...x.codecs, c] }));
  const strip = f.strip === "" ? f.prefix.length : Number(f.strip);
  const example = f.prefix ? `${f.prefix}5551234567` : "";
  const sent = example ? `${f.add_digits}${example.slice(strip)}` : "";
  const save = async () => {
    setBusy(true); setErr("");
    const body = { ...f, port: Number(f.port), strip: f.strip === "" ? null : Number(f.strip) };
    try {
      const r = mode === "new"
        ? await api("/api/owner/carriers", { method: "POST", body })
        : await api(`/api/owner/carriers/${encodeURIComponent(f.carrier_id)}`, { method: "PUT", body });
      onSaved(r.note);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="card" style={{ marginTop: 10 }}>
      <h3 className="sub">{mode === "new" ? "Add carrier" : `Edit carrier ${f.carrier_id}`}</h3>
      <div className="muted" style={{ marginBottom: 6 }}>Step 1: who is the carrier</div>
      <div className="filters">
        {mode === "new" && <div><label>Carrier ID (also the trunk name)</label><input maxLength={15} value={f.carrier_id} onChange={set("carrier_id")} placeholder="AcmeTel1" /></div>}
        <div style={{ flex: 1 }}><label>Name</label><input maxLength={50} value={f.carrier_name} onChange={set("carrier_name")} /></div>
        <div style={{ flex: 1 }}><label>Notes</label><input maxLength={255} value={f.carrier_description} onChange={set("carrier_description")} /></div>
      </div>
      <div className="muted" style={{ marginBottom: 6 }}>Step 2: where to send calls</div>
      <div className="filters">
        <div style={{ flex: 1 }}><label>Carrier address (IP or host name)</label><input value={f.host} onChange={set("host")} placeholder="203.0.113.10" /></div>
        <div><label>Port</label><input type="number" min="1" max="65535" value={f.port} onChange={set("port")} /></div>
        <div><label>Sign-in</label>
          <select value={f.auth} onChange={set("auth")}><option value="ip">By IP (carrier allows our server IP)</option><option value="register">Username and password</option></select></div>
      </div>
      {f.auth === "register" && (
        <div className="filters">
          <div><label>Username</label><input maxLength={64} value={f.username} onChange={set("username")} autoComplete="off" /></div>
          <div><label>Password{mode === "edit" && f.has_secret ? " (blank = keep)" : ""}</label><input type="password" autoComplete="new-password" value={f.secret} onChange={set("secret")} /></div>
        </div>)}
      <div className="filters">
        <div><label>Codecs</label><div>{["ulaw", "alaw", "g729", "gsm"].map((c) => <label key={c} className="check-row" style={{ marginRight: 10 }}><input type="checkbox" checked={f.codecs.includes(c)} onChange={() => toggleCodec(c)} /> {c}</label>)}</div></div>
        <div><label>DTMF</label><select value={f.dtmf} onChange={set("dtmf")}><option>rfc2833</option><option>inband</option><option>info</option></select></div>
      </div>
      <div className="muted" style={{ marginBottom: 6 }}>Step 3: which calls use it</div>
      <div className="filters">
        <div><label>Dial prefix (campaigns dial this + number)</label><input maxLength={6} value={f.prefix} onChange={(e) => setF({ ...f, prefix: e.target.value.replace(/\D/g, "") })} placeholder="81" /></div>
        <div><label>Digits to remove</label><input type="number" min="0" max={f.prefix.length || 6} value={f.strip} onChange={set("strip")} placeholder={String(f.prefix.length)} /></div>
        <div><label>Digits to add (tech prefix)</label><input maxLength={10} value={f.add_digits} onChange={set("add_digits")} placeholder="optional" /></div>
      </div>
      {example && <div className="muted" style={{ marginBottom: 8 }}>Example: the dialer dials <b>{example}</b>, the carrier receives <b>{sent}</b>.</div>}
      {err && <div className="error">{err}</div>}
      <button className="btn-primary inline" disabled={busy || !f.carrier_name || !f.host || !f.prefix || (mode === "new" && !f.carrier_id)} onClick={save}>{mode === "new" ? "Save carrier (off)" : "Save changes"}</button>
      <button className="btn-ghost" onClick={onCancel}>Cancel</button>
    </div>
  );
}
