import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { ConfirmModal, DownloadBtn, Switch, useAuth, fmtTs, tzShort, displayTz } from "../components/common";

export function Owner({ onLogout }) {
  const [clientsKey, setClientsKey] = useState(0);
  const [camps, setCamps] = useState(null);
  const [agentLimits, setAgentLimits] = useState(null);
  const [stuck, setStuck] = useState("");
  const [sl, setSl] = useState("");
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
  useEffect(() => { loadCamps(); loadLimits(); loadStuck(); },
    [loadCamps, loadLimits, loadStuck]);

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


  return (
    <div>
      <h1 className="page-title">Owner area</h1>
      <ClientsCard onLogout={onLogout} reloadKey={clientsKey} />
      <NewClientForm onLogout={onLogout} onCreated={() => setClientsKey((k) => k + 1)} />
      <TemplatesCard onLogout={onLogout} />
      <CarriersCard onLogout={onLogout} />
      <PanelTimeCard onLogout={onLogout} />
      <LockoutsCard onLogout={onLogout} />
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

      <ChangeLogCard onLogout={onLogout} />
    </div>
  );
}

const TZ_CHOICES = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "America/Phoenix",
  "Europe/London", "Europe/Berlin", "Asia/Karachi", "Asia/Dubai", "Asia/Kolkata", "Australia/Sydney", "UTC"];

function TzSelect({ value, onChange, id }) {
  const opts = TZ_CHOICES.includes(value) || !value ? TZ_CHOICES : [value, ...TZ_CHOICES];
  return (
    <select id={id} value={value || ""} onChange={(e) => onChange(e.target.value)}>
      <option value="">— choose —</option>
      {opts.map((z) => <option key={z} value={z}>{z} ({tzShort(z)})</option>)}
    </select>
  );
}

function Readiness({ r }) {
  if (!r) return null;
  return (
    <ul className="check-list" aria-label={`Readiness of ${r.user_group}`}>
      {r.items.map((i) => (
        <li key={i.key}><b>{i.ok ? "✓" : "✗"}</b> {i.label}{!i.ok && <div className="muted fix">{i.fix}</div>}</li>
      ))}
    </ul>
  );
}

function ClientEditor({ g, tpls, onLogout, onSaved, onCancel }) {
  const l = g.limits;
  const [f, setF] = useState({
    max_agents: l.max_agents ?? "", max_campaigns: l.max_campaigns ?? "", max_lists: l.max_lists ?? "",
    list_id_min: l.list_id_min ?? "", list_id_max: l.list_id_max ?? "", allowed_templates: l.allowed_templates || [],
    allow_bot_toggle: !!l.allow_bot_toggle, max_bot_lines: l.max_bot_lines ?? "", timezone: l.timezone || "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const n = (v) => (v === "" ? null : Number(v));
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const toggleTpl = (t) => setF((x) => ({ ...x, allowed_templates: x.allowed_templates.includes(t) ? x.allowed_templates.filter((y) => y !== t) : [...x.allowed_templates, t] }));
  const save = async () => {
    setBusy(true); setErr("");
    try {
      await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/limits`, { method: "PUT", body: {
        max_campaigns: n(f.max_campaigns), max_lists: n(f.max_lists), list_id_min: n(f.list_id_min), list_id_max: n(f.list_id_max),
        allowed_templates: f.allowed_templates, allow_bot_toggle: f.allow_bot_toggle, max_bot_lines: n(f.max_bot_lines),
        timezone: f.timezone || null } });
      if (f.max_agents !== "") await api("/api/owner/agent-limits", { method: "PUT", body: { user_group: g.user_group, max_agents: Number(f.max_agents) } });
      onSaved(`Limits saved for ${g.user_group}.`);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="card" style={{ marginTop: 8 }}>
      <h3 className="sub">Limits for {g.group_name} ({g.user_group})</h3>
      <div className="filters">
        <div><label>Max agents</label><input type="number" min="0" value={f.max_agents} onChange={set("max_agents")} /></div>
        <div><label>Max campaigns</label><input type="number" min="0" value={f.max_campaigns} onChange={set("max_campaigns")} /></div>
        <div><label>Max lists</label><input type="number" min="0" value={f.max_lists} onChange={set("max_lists")} /></div>
        <div><label>List numbers from</label><input type="number" min="1000" value={f.list_id_min} onChange={set("list_id_min")} /></div>
        <div><label>to</label><input type="number" min="1000" value={f.list_id_max} onChange={set("list_id_max")} /></div>
        <div><label htmlFor={`tz-${g.user_group}`}>Time zone</label><TzSelect id={`tz-${g.user_group}`} value={f.timezone} onChange={(v) => setF({ ...f, timezone: v })} /></div>
      </div>
      <label>Templates this client may start campaigns from</label>
      <div className="status-grid">
        {tpls.length === 0 && <span className="muted">No templates yet: save one in Campaign templates below.</span>}
        {tpls.map((t) => <label key={t.template_id} className="check-row"><input type="checkbox" checked={f.allowed_templates.includes(t.template_id)} onChange={() => toggleTpl(t.template_id)} /> {t.name} ({t.template_id})</label>)}
      </div>
      <label>Bots</label>
      <div className="filters">
        <label className="check-row"><input type="checkbox" checked={f.allow_bot_toggle} onChange={(e) => setF({ ...f, allow_bot_toggle: e.target.checked })} /> Allow bot on/off</label>
        <div><label>Allow line changes, max lines in total (blank = not allowed)</label><input type="number" min="0" value={f.max_bot_lines} onChange={set("max_bot_lines")} /></div>
      </div>
      {err && <div className="error">{err}</div>}
      <button className="btn-primary inline" disabled={busy} onClick={save}>Save limits</button>
      <button className="btn-ghost" onClick={onCancel}>Cancel</button>
    </div>
  );
}

function StarterForm({ g, onLogout, onDone, onCancel }) {
  const [f, setF] = useState({ campaign_id: g.allowed_campaigns[0] || "", script_from: "", pause_reasons: true, inbound_group: "" });
  const [scripts, setScripts] = useState([]);
  const [queues, setQueues] = useState([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    api("/api/scripts").then((d) => setScripts(d.scripts || [])).catch(() => {});
    api("/api/inbound").then((d) => setQueues((d.queues || []).filter((q) => !/^AGENTDIRECT|^localtransfer$/.test(q.group_id)))).catch(() => {});
  }, []);
  const go = async () => {
    setErr("");
    try {
      const r = await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/starter`, { method: "POST", body: {
        campaign_id: f.campaign_id, script_from: f.script_from || null, pause_reasons: f.pause_reasons, inbound_group: f.inbound_group || null } });
      onDone(`${g.user_group}: ${r.done.join(", ") || "nothing to add"}.`);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  return (
    <div className="card" style={{ marginTop: 8 }}>
      <h3 className="sub">Starter content for {g.user_group}</h3>
      <div className="filters">
        <div><label>Campaign</label><select value={f.campaign_id} onChange={(e) => setF({ ...f, campaign_id: e.target.value })}>
          {g.allowed_campaigns.map((c) => <option key={c} value={c}>{c}</option>)}</select></div>
        <div><label>First script (a copy the client can edit)</label><select value={f.script_from} onChange={(e) => setF({ ...f, script_from: e.target.value })}>
          <option value="">— none —</option>{scripts.map((s) => <option key={s.script_id} value={s.script_id}>{s.script_name} ({s.script_id})</option>)}</select></div>
        <div><label>Inbound queue for this campaign</label><select value={f.inbound_group} onChange={(e) => setF({ ...f, inbound_group: e.target.value })}>
          <option value="">— none —</option>{queues.map((q) => <option key={q.group_id} value={q.group_id}>{q.name} ({q.group_id})</option>)}</select></div>
        <label className="check-row"><input type="checkbox" checked={f.pause_reasons} onChange={(e) => setF({ ...f, pause_reasons: e.target.checked })} /> Pause reasons Lunch, Break, Training</label>
      </div>
      <div className="muted hint">New inbound queues and phone numbers (DIDs) are made in VICIdial admin, because they change call routing; then pick the queue here.</div>
      {err && <div className="error">{err}</div>}
      <button className="btn-primary inline" disabled={!f.campaign_id} onClick={go}>Add starter content</button>
      <button className="btn-ghost" onClick={onCancel}>Cancel</button>
    </div>
  );
}

function ClientsCard({ onLogout, reloadKey }) {
  const [rows, setRows] = useState(null);
  const [tpls, setTpls] = useState([]);
  const [err, setErr] = useState("");
  const [ask, setAsk] = useState(null);
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState(null);     // {g, what: "limits"|"check"|"starter"}
  const load = useCallback(() => {
    api("/api/owner/clients").then(setRows).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
    api("/api/owner/templates").then((t) => setTpls(t.filter((x) => !x.archived))).catch(() => {});
  }, [onLogout]);
  useEffect(() => { load(); }, [load, reloadKey]);
  const switchClient = async (g, off) => {
    setErr(""); setMsg("");
    try {
      const r = await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/${off ? "disable" : "enable"}`, { method: "POST" });
      setMsg(off ? `${g.user_group} is off: ${r.logins_off.length} logins and ${r.campaigns_off.length} campaigns turned off.`
        : `${g.user_group} is on again: ${r.logins_on.length} logins turned on. Campaigns stay off until the client turns them on.`);
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const register = async (g) => {
    setErr(""); setMsg("");
    try { await api(`/api/owner/clients/${encodeURIComponent(g.user_group)}/limits`, { method: "PUT", body: {} }); setMsg(`${g.user_group} is now a client. Set its limits next.`); load(); setOpen({ g, what: "limits" }); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const done = (text) => { setOpen(null); setMsg(text); load(); };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Clients, limits and handover checklist</h2>
      <div className="muted" style={{ marginBottom: 8 }}>Each client is a VICIdial user group with a fixed list of campaigns. Every limit is checked on the server for every change the client makes. Tick the checklist before handing a client over.</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {ask && <ConfirmModal title={`Turn off client ${ask.group_name}?`}
        message="All their logins are turned off and all their campaigns stop calling. Turning the client on again restores the logins; campaigns stay off."
        confirmLabel="Turn client off" onCancel={() => setAsk(null)} onConfirm={() => { const g = ask; setAsk(null); switchClient(g, true); }} />}
      <div className="table-scroll">
        <table className="mini">
          <thead><tr><th>Client</th><th>Campaigns</th><th className="num">Agents</th><th className="num">Lists</th><th>List numbers</th><th>Templates</th><th>Bots</th><th>Time zone</th><th>Ready</th><th></th></tr></thead>
          <tbody>
            {(rows || []).map((g) => g.all_campaigns ? (
              <tr key={g.user_group} className="warn-row">
                <td>{g.group_name} <span className="muted">({g.user_group})</span></td>
                <td colSpan={9} className="warn">⚠ This group can see all campaigns, so it is not a client. Its manager logins (level 7–8) cannot sign in to the panel. To use it as a client, give it a fixed campaign list in VICIdial admin → User Groups.</td>
              </tr>
            ) : !g.registered ? (
              <tr key={g.user_group}>
                <td>{g.group_name} <span className="muted">({g.user_group})</span></td>
                <td className="muted">{g.allowed_campaigns.join(" ") || "—"}</td>
                <td colSpan={7} className="muted">Not a client yet: its managers cannot sign in to the panel.</td>
                <td className="actions"><button className="btn-ghost" onClick={() => register(g)}>Make client</button></td>
              </tr>
            ) : (
              <React.Fragment key={g.user_group}>
              <tr>
                <td>{g.group_name} <span className="muted">({g.user_group})</span>{g.limits.disabled && <span className="badge off">off</span>}</td>
                <td className="muted">{g.allowed_campaigns.join(" ") || "—"}{g.limits.max_campaigns != null && ` (max ${g.limits.max_campaigns})`}</td>
                <td className="num">{g.agents}{g.limits.max_agents != null && ` / ${g.limits.max_agents}`}</td>
                <td className="num">{g.lists ?? "—"}{g.limits.max_lists != null && ` / ${g.limits.max_lists}`}</td>
                <td>{g.limits.list_id_min != null ? `${g.limits.list_id_min} – ${g.limits.list_id_max}` : <span className="warn">not set</span>}</td>
                <td className="muted">{(g.limits.allowed_templates || []).join(" ") || <span className="warn">none</span>}</td>
                <td className="muted">{g.limits.allow_bot_toggle ? "on/off" : "no on/off"}{g.limits.max_bot_lines != null ? `, lines ≤ ${g.limits.max_bot_lines}` : ", no line changes"}</td>
                <td className="muted">{g.limits.timezone || <span className="warn">not set</span>}</td>
                <td>{g.readiness && (g.readiness.ready ? <span className="badge on">ready</span>
                  : <span className="badge off">{g.readiness.items.filter((i) => !i.ok).length} to do</span>)}</td>
                <td className="actions">
                  <button className="btn-ghost" onClick={() => setOpen(open && open.g.user_group === g.user_group && open.what === "check" ? null : { g, what: "check" })}>Checklist</button>
                  <button className="btn-ghost" onClick={() => setOpen({ g, what: "limits" })}>Limits</button>
                  <button className="btn-ghost" onClick={() => setOpen({ g, what: "starter" })}>Starter content</button>
                  {g.limits.disabled
                    ? <button className="btn-ghost" onClick={() => switchClient(g, false)}>Turn on</button>
                    : <button className="btn-ghost" onClick={() => setAsk(g)}>Turn off</button>}
                </td>
              </tr>
              {open && open.g.user_group === g.user_group && (
                <tr><td colSpan={10}>
                  {open.what === "check" && <Readiness r={g.readiness} />}
                  {open.what === "limits" && <ClientEditor g={g} tpls={tpls} onLogout={onLogout} onSaved={done} onCancel={() => setOpen(null)} />}
                  {open.what === "starter" && <StarterForm g={g} onLogout={onLogout} onDone={done} onCancel={() => setOpen(null)} />}
                </td></tr>
              )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function NewClientForm({ onLogout, onCreated }) {
  const empty = { user_group: "", group_name: "", allowed_campaigns: [], max_agents: "", max_campaigns: "", max_lists: "",
    list_id_min: "", list_id_max: "", allowed_templates: [], timezone: "", allow_bot_toggle: false, max_bot_lines: "",
    m_user: "", m_full_name: "", m_password: "" };
  const [f, setF] = useState(empty);
  const [camps, setCamps] = useState([]);
  const [tpls, setTpls] = useState([]);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("/api/campaigns").then(setCamps).catch((e) => { if (e.status === 401) onLogout(); });
    api("/api/owner/templates").then((t) => setTpls(t.filter((x) => !x.archived))).catch(() => {});
  }, [onLogout]);
  const n = (v) => (v === "" ? null : Number(v));
  const toggle = (k, id) => setF((x) => ({ ...x, [k]: x[k].includes(id) ? x[k].filter((c) => c !== id) : [...x[k], id] }));
  const missing = [["a campaign", f.allowed_campaigns.length], ["max agents", f.max_agents], ["max campaigns", f.max_campaigns],
    ["max lists", f.max_lists], ["list numbers", f.list_id_min !== "" && f.list_id_max !== ""], ["time zone", f.timezone],
    ["manager login", f.m_user && f.m_full_name && f.m_password]].filter(([, v]) => v === "" || v === 0 || v === false || !v).map(([k]) => k);
  const create = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await api("/api/owner/clients", { method: "POST", body: {
        user_group: f.user_group, group_name: f.group_name, allowed_campaigns: f.allowed_campaigns,
        max_agents: n(f.max_agents), max_campaigns: n(f.max_campaigns), max_lists: n(f.max_lists),
        list_id_min: n(f.list_id_min), list_id_max: n(f.list_id_max), allowed_templates: f.allowed_templates,
        timezone: f.timezone || null, allow_bot_toggle: f.allow_bot_toggle, max_bot_lines: n(f.max_bot_lines),
        manager: { user: f.m_user, full_name: f.m_full_name, password: f.m_password } } });
      setMsg(`Client ${r.user_group} created. Manager ${r.manager} can sign in now and must choose a new password. Open its Checklist in the list above for what is still missing.`);
      setF(empty); onCreated && onCreated();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">New client</h2>
      <div className="muted" style={{ marginBottom: 8 }}>One step: client group, campaigns, every limit, time zone, bot rights and the manager's panel login. Fields marked * are required.</div>
      <div className="filters">
        <div><label>Client ID (capitals) *</label><input maxLength={20} value={f.user_group} onChange={(e) => setF({ ...f, user_group: e.target.value.toUpperCase() })} placeholder="ACME" /></div>
        <div style={{ flex: 1 }}><label>Client name *</label><input maxLength={40} value={f.group_name} onChange={set("group_name")} placeholder="Acme Ltd" /></div>
        <div><label htmlFor="nc-tz">Time zone *</label><TzSelect id="nc-tz" value={f.timezone} onChange={(v) => setF({ ...f, timezone: v })} /></div>
      </div>
      <label>Campaigns this client may use *</label>
      <div className="status-grid">
        {camps.map((c) => <label key={c.campaign_id} className="check-row"><input type="checkbox" checked={f.allowed_campaigns.includes(c.campaign_id)} onChange={() => toggle("allowed_campaigns", c.campaign_id)} /> {c.campaign_name} ({c.campaign_id})</label>)}
      </div>
      <div className="filters">
        <div><label>Max agents *</label><input type="number" min="0" value={f.max_agents} onChange={set("max_agents")} /></div>
        <div><label>Max campaigns *</label><input type="number" min="0" value={f.max_campaigns} onChange={set("max_campaigns")} /></div>
        <div><label>Max lists *</label><input type="number" min="0" value={f.max_lists} onChange={set("max_lists")} /></div>
        <div><label>List numbers from *</label><input type="number" min="1000" value={f.list_id_min} onChange={set("list_id_min")} /></div>
        <div><label>to *</label><input type="number" min="1000" value={f.list_id_max} onChange={set("list_id_max")} /></div>
      </div>
      <label>Templates the client may start campaigns from</label>
      <div className="status-grid">
        {tpls.length === 0 && <span className="muted">No templates yet (Campaign templates below). Without one the client cannot start its own campaigns.</span>}
        {tpls.map((t) => <label key={t.template_id} className="check-row"><input type="checkbox" checked={f.allowed_templates.includes(t.template_id)} onChange={() => toggle("allowed_templates", t.template_id)} /> {t.name} ({t.template_id})</label>)}
      </div>
      <div className="filters">
        <label className="check-row"><input type="checkbox" checked={f.allow_bot_toggle} onChange={(e) => setF({ ...f, allow_bot_toggle: e.target.checked })} /> Allow bot on/off</label>
        <div><label>Allow bot line changes: max lines (blank = not allowed)</label><input type="number" min="0" value={f.max_bot_lines} onChange={set("max_bot_lines")} /></div>
      </div>
      <div className="filters">
        <div><label>Manager username *</label><input maxLength={20} value={f.m_user} onChange={set("m_user")} /></div>
        <div><label>Manager full name *</label><input value={f.m_full_name} onChange={set("m_full_name")} /></div>
        <div><label>First password *</label><input type="password" autoComplete="new-password" value={f.m_password} onChange={set("m_password")} /></div>
      </div>
      {missing.length > 0 && <div className="muted hint">Still needed: {missing.join(", ")}.</div>}
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <button className="btn-primary inline" disabled={busy || !f.user_group || !f.group_name || missing.length > 0} onClick={create}>Create client</button>
    </div>
  );
}

function PanelTimeCard({ onLogout }) {
  const a = useAuth();
  const [tz, setTz] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { setTz(a.display_tz || ""); }, [a.display_tz]);
  const save = async () => {
    setErr(""); setMsg("");
    try { await api("/api/owner/timezone", { method: "PUT", body: { display_tz: tz } }); setMsg(`Owner screens now show times in ${tz}. Sign out and in again to see it everywhere.`); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Time zone</h2>
      <div className="muted" style={{ marginBottom: 8 }}>The dialer runs on {a.server_tz}. Owner screens show times in the zone below; each client sees its own zone (set under Limits).</div>
      <div className="filters"><div><label htmlFor="own-tz">Owner time zone</label><TzSelect id="own-tz" value={tz} onChange={setTz} /></div></div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <button className="btn-primary inline" disabled={!tz} onClick={save}>Save time zone</button>
    </div>
  );
}

function LockoutsCard({ onLogout }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(() => { api("/api/owner/lockouts").then(setD).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); }); }, [onLogout]);
  useEffect(() => { load(); }, [load]);
  const unlock = async (x) => {
    setErr(""); setMsg("");
    try { await api("/api/owner/unlock", { method: "POST", body: { kind: x.kind, value: x.value } }); setMsg(`${x.kind === "user" ? "User" : "IP"} ${x.value} unlocked.`); load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div className="row-between"><h2 className="sub">Locked sign-ins</h2><button className="btn-ghost" onClick={load}>Refresh</button></div>
      <div className="muted" style={{ marginBottom: 8 }}>After 5 wrong passwords a username is locked for {d ? d.user_lock_minutes : 5} minutes and an IP for {d ? d.ip_lock_minutes : 15} minutes. Unlock someone at once here; every lock and unlock is in the change log.</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <div className="table-scroll"><table className="mini">
        <thead><tr><th>Locked</th><th>Who</th><th className="num">Failures</th><th>Unlocks by itself in</th><th></th></tr></thead>
        <tbody>
          {(d ? d.lockouts : []).map((x) => <tr key={x.kind + x.value}><td>{x.kind === "user" ? "Username" : "IP address"}</td><td>{x.value}</td><td className="num">{x.failures}</td>
            <td className="muted">{Math.ceil(x.seconds_left / 60)} min</td><td><button className="btn-ghost" onClick={() => unlock(x)}>Unlock</button></td></tr>)}
          {d && d.lockouts.length === 0 && <tr><td colSpan={5} className="muted">Nobody is locked out.</td></tr>}
        </tbody>
      </table></div>
    </div>
  );
}

function ChangeLogCard({ onLogout }) {
  const [f, setF] = useState({ area: "", user: "", client: "", action: "", date_from: "", date_to: "", q: "" });
  const [log, setLog] = useState(null);
  const [page, setPage] = useState(1);
  const [err, setErr] = useState("");
  const load = useCallback(async (pg, flt) => {
    setErr("");
    try {
      const q = new URLSearchParams({ page: pg, page_size: 50 });
      Object.entries(flt).forEach(([k, v]) => v && q.set(k, v));
      setLog(await api(`/api/owner/change-log?${q.toString()}`)); setPage(pg);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  useEffect(() => { load(1, f); }, [load]); // eslint-disable-line react-hooks/exhaustive-deps
  const setK = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const fl = (log && log.filters) || { areas: [], actions: [], users: [], clients: [] };
  const pages = log ? Math.max(1, Math.ceil(log.total / log.page_size)) : 1;
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div className="row-between">
        <h2 className="sub">Change log</h2>
        <DownloadBtn filename="change_log.csv" rows={(log && log.rows) || []}
          columns={[{ key: "changed_at", label: `When (server time, ${displayTz()} shown on screen)` }, { key: "panel_user", label: "Who" },
            { key: "area", label: "Area" }, { key: "action", label: "Action" }, { key: "target", label: "Target" },
            { key: "old_value", label: "Old" }, { key: "new_value", label: "New" }, { key: "client_ip", label: "IP" }]} />
      </div>
      <div className="filters">
        <div><label>Area</label><select value={f.area} onChange={setK("area")}><option value="">All</option>{fl.areas.map((x) => <option key={x}>{x}</option>)}</select></div>
        <div><label>Action</label><select value={f.action} onChange={setK("action")}><option value="">All</option>{fl.actions.map((x) => <option key={x}>{x}</option>)}</select></div>
        <div><label>Who</label><select value={f.user} onChange={setK("user")}><option value="">Anyone</option>{fl.users.map((x) => <option key={x}>{x}</option>)}</select></div>
        <div><label>Client</label><select value={f.client} onChange={setK("client")}><option value="">All</option>{fl.clients.map((x) => <option key={x}>{x}</option>)}</select></div>
        <div><label>From</label><input type="date" value={f.date_from} onChange={setK("date_from")} /></div>
        <div><label>To</label><input type="date" value={f.date_to} onChange={setK("date_to")} /></div>
        <div style={{ flex: 1 }}><label>Search</label><input value={f.q} onChange={setK("q")} placeholder="target, value, user or IP" onKeyDown={(e) => e.key === "Enter" && load(1, f)} /></div>
      </div>
      <button className="btn-primary inline" onClick={() => load(1, f)}>Filter</button>
      <button className="btn-ghost" onClick={() => { const e = { area: "", user: "", client: "", action: "", date_from: "", date_to: "", q: "" }; setF(e); load(1, e); }}>Clear</button>
      {err && <div className="error">{err}</div>}
      <div className="table-scroll" style={{ marginTop: 8 }}>
        <table className="mini">
          <thead><tr><th>When ({tzShort()})</th><th>Who</th><th>Area</th><th>Action</th><th>Target</th><th>Old → New</th><th>IP</th></tr></thead>
          <tbody>
            {log && log.rows.map((r, i) => (
              <tr key={i}><td>{fmtTs(r.changed_at, { seconds: true })}</td><td>{r.panel_user}</td><td>{r.area}</td><td>{r.action}</td><td>{r.target}</td>
                <td className="muted">{r.old_value != null ? r.old_value : "—"} → {r.new_value != null ? r.new_value : "—"}</td><td className="muted">{r.client_ip}</td></tr>
            ))}
            {log && log.rows.length === 0 && <tr><td colSpan={7} className="muted">Nothing matches these filters.</td></tr>}
          </tbody>
        </table>
      </div>
      {log && log.total > 0 && (
        <div className="pager">
          <button className="btn-ghost" disabled={page <= 1} onClick={() => load(page - 1, f)}>‹ Prev</button>
          <span className="muted">Page {page} / {pages} · {log.total} entries</span>
          <button className="btn-ghost" disabled={page >= pages} onClick={() => load(page + 1, f)}>Next ›</button>
        </div>
      )}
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
          {(rows || []).map((t) => <tr key={t.template_id}><td>{t.template_id} <span className="muted">(campaign T{t.template_id})</span></td><td>{t.name}</td><td className="muted">{t.source_campaign_id}</td><td className="muted">{fmtTs(t.created_at)} {t.created_by}</td></tr>)}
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
          {(rows || []).map((r) => <tr key={r.kind + r.item_id}><td>{label[r.kind] || r.kind}</td><td>{r.item_id}</td><td className="muted">{fmtTs(r.archived_at)}</td><td className="muted">{r.archived_by}</td>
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
      {ask?.kind === "on" && <ConfirmModal title={`Turn on carrier ${ask.c.carrier_id}?`} safe
        message="Calls that use its dial prefix will go out over this carrier once Asterisk picks up the change."
        confirmLabel="Turn on" onCancel={() => setAsk(null)} onConfirm={() => { const c = ask.c; setAsk(null); setActive(c, true); }} />}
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
                  ? <Switch on={c.active} label={`Carrier ${c.carrier_id}`} onChange={() => setAsk({ kind: c.active ? "off" : "on", c })} />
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
            <div className="muted" style={{ marginTop: 6 }}>Last call: {health.last_call ? fmtTs(health.last_call) : "never"}. {health.note}</div>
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
