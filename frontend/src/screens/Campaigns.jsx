import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { ConfirmModal, Switch, ListSwitch, ChangeNote, useApplyStatus, Missing, fmtTs, useIsOwner, restoreNote } from "../components/common";

// ---- B2: campaign card (last call, calls today, 7-day chart, lists) ----
function CallingHours({ campaignId, onLogout }) {
  const [ch, setCh] = useState(null);
  useEffect(() => {
    api(`/api/campaigns/${encodeURIComponent(campaignId)}/calling-hours`).then(setCh)
      .catch((e) => { if (e.status === 401) onLogout(); });
  }, [campaignId, onLogout]);
  if (!ch) return null;
  return (
    <div className="calling-hours">
      <h3 className="sub">Calling hours</h3>
      {ch.days.length > 0 && (
        <div className="hours-grid">
          {ch.days.map((d) => <div key={d.day}><span className="muted">{d.day.slice(0, 3)}</span> {d.text}</div>)}
        </div>
      )}
      <div className="muted help">{ch.note}</div>
    </div>
  );
}

function RedialRules({ campaignId, onLogout }) {
  const [data, setData] = useState(null);
  const [rules, setRules] = useState([]);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api(`/api/campaigns/${encodeURIComponent(campaignId)}/redial`).then((d) => { setData(d); setRules(d.rules); })
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [campaignId, onLogout]);
  useEffect(() => { load(); }, [load]);
  if (!data) return err ? <div className="error">{err}</div> : null;
  const set = (key, patch) => setRules((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const save = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const d = await api(`/api/campaigns/${encodeURIComponent(campaignId)}/redial`, {
        method: "PUT", body: { rules: rules.map((r) => ({ key: r.key, active: r.active, hours: Number(r.hours), attempts: Number(r.attempts) })) } });
      setData(d); setRules(d.rules); setMsg("Call-again rules saved.");
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const lim = data.limits;
  return (
    <div className="redial">
      <h3 className="sub">Call again automatically</h3>
      <div className="muted help">
        If a call is busy, not answered or reaches an answering machine, the dialer can try that customer again later.
        {lim && <> Allowed for this campaign: wait at least {lim.min_hours} hours, at most {lim.max_attempts} extra tries.</>}
      </div>
      {data.note && <div className="muted">{data.note}</div>}
      <table className="mini">
        <thead><tr><th>When the call was</th><th>Call again?</th><th>Wait (hours)</th><th>Extra tries</th></tr></thead>
        <tbody>
          {rules.map((r) => (
            <tr key={r.key}>
              <td>{r.label}</td>
              <td><input type="checkbox" disabled={!data.editable} checked={r.active} onChange={(e) => set(r.key, { active: e.target.checked })} /></td>
              <td><input type="number" step="0.5" min={lim ? lim.min_hours : 0.1} max="12" disabled={!data.editable || !r.active}
                value={r.hours} onChange={(e) => set(r.key, { hours: e.target.value })} style={{ width: 80 }} /></td>
              <td><input type="number" min="1" max={lim ? lim.max_attempts : 10} disabled={!data.editable || !r.active}
                value={r.attempts} onChange={(e) => set(r.key, { attempts: e.target.value })} style={{ width: 70 }} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {data.editable && <button className="btn-primary inline" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save call-again rules"}</button>}
    </div>
  );
}

function CampaignSettings({ campaignId, onLogout }) {
  const isOwner = useIsOwner();
  const [pg, setPg] = useState(null);
  const [askArch, setAskArch] = useState(false);
  const [form, setForm] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api(`/api/campaigns/${encodeURIComponent(campaignId)}/page`).then((d) => {
      setPg(d);
      setForm({ campaign_name: d.campaign_name, campaign_description: d.campaign_description, list_order: d.list_order,
        dial_statuses: d.dial_statuses.filter((x) => x.checked).map((x) => x.status) });
    }).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [campaignId, onLogout]);
  useEffect(() => { load(); }, [load]);
  if (!pg || !form) return err ? <div className="error">{err}</div> : <div className="muted">Loading…</div>;
  const toggleSt = (st) => setForm((f) => ({ ...f, dial_statuses: f.dial_statuses.includes(st) ? f.dial_statuses.filter((x) => x !== st) : [...f.dial_statuses, st] }));
  const save = async () => {
    setBusy(true); setErr(""); setMsg("");
    const body = { campaign_name: form.campaign_name, campaign_description: form.campaign_description };
    if (form.list_order !== "custom") body.list_order = form.list_order;
    if (pg.can_edit_dial_statuses) body.dial_statuses = form.dial_statuses;
    try {
      const r = await api(`/api/campaigns/${encodeURIComponent(campaignId)}/page`, { method: "PUT", body });
      setMsg(r.changed ? "Campaign settings saved." : "Nothing changed.");
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const archive = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      await api("/api/archive", { method: "POST", body: { kind: "campaign", item_id: campaignId } });
      setMsg("Campaign archived. It is off and hidden; it stays in your reports. Reload the page.");
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const copy = async () => {
    const name = window.prompt(`Name for the copy of ${pg.campaign_name}:`, `${pg.campaign_name} copy`.slice(0, 40));
    if (!name) return;
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await api(`/api/campaigns/${encodeURIComponent(campaignId)}/copy`, { method: "POST", body: { campaign_name: name } });
      setMsg(`Copy created: ${r.campaign_name} (${r.campaign_id}). ${r.note} Reload the page to see it.`);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const ro = !pg.can_edit;
  return (
    <div className="camp-settings">
      <h3 className="sub">Campaign settings</h3>
      {pg.locked && <div className="muted help">🔒 The owner has locked this campaign. You can see the settings but not change them.</div>}
      <div className="filters">
        <div><label>Name</label><input maxLength={40} disabled={ro} value={form.campaign_name} onChange={(e) => setForm({ ...form, campaign_name: e.target.value })} /></div>
        <div style={{ flex: 2 }}><label>Description</label><input maxLength={255} disabled={ro} value={form.campaign_description} onChange={(e) => setForm({ ...form, campaign_description: e.target.value })} /></div>
      </div>
      <div className="kv"><span className="muted">How it dials</span> {pg.dial_method_words}</div>
      <div className="kv"><span className="muted">Script agents see</span> {pg.script || "No script"}</div>
      <div className="kv"><span className="muted">Which leads first</span>
        {pg.list_order === "custom" && form.list_order === "custom"
          ? <span> Custom order set by the owner ({pg.list_order_raw})</span>
          : ["newest", "oldest", "random"].map((o) => (
            <label key={o} className="radio"><input type="radio" name={`lo-${campaignId}`} disabled={ro} checked={form.list_order === o}
              onChange={() => setForm({ ...form, list_order: o })} /> {o === "newest" ? "Newest first" : o === "oldest" ? "Oldest first" : "Random"}</label>))}
      </div>
      <div className="kv"><span className="muted">Who gets called</span>
        <span className="help"> Leads whose last result is ticked here can be called (again).
          {pg.dial_statuses_locked && " 🔒 The owner has locked this."}</span></div>
      <div className="status-grid">
        {pg.dial_statuses.map((x) => (
          <label key={x.status} className="check-row" title={x.status}>
            <input type="checkbox" disabled={!pg.can_edit_dial_statuses} checked={form.dial_statuses.includes(x.status)} onChange={() => toggleSt(x.status)} />
            {x.status_name || x.status}
          </label>
        ))}
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {pg.can_edit && <button className="btn-primary inline" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save settings"}</button>}
      <button className="btn-ghost" disabled={busy} onClick={copy} title="New campaign with the same settings, without lists or leads">Copy this campaign</button>
      {pg.can_edit && <button className="btn-ghost" disabled={busy} onClick={() => setAskArch(true)}>Archive campaign</button>}
      {askArch && <ConfirmModal title={`Archive ${pg.campaign_name}?`}
        message={`The campaign is turned off and hidden. Its calls stay in the reports. ${restoreNote(isOwner)}`}
        confirmLabel="Archive" onCancel={() => setAskArch(false)} onConfirm={() => { setAskArch(false); archive(); }} />}
      <h3 className="sub" style={{ marginTop: 14 }}>Agents today</h3>
      {pg.agents_today.length === 0 ? <div className="muted">No agent has worked on this campaign today.</div> : (
        <table className="mini">
          <thead><tr><th>Agent</th><th>Now</th><th className="num">Calls today</th></tr></thead>
          <tbody>{pg.agents_today.map((a) => <tr key={a.user}><td>{a.full_name} <span className="muted">({a.user})</span></td><td>{a.status}</td><td className="num">{a.calls}</td></tr>)}</tbody>
        </table>
      )}
    </div>
  );
}

function CampaignSummary({ campaignId, onLogout }) {
  const [sum, setSum] = useState(null);
  const [hist, setHist] = useState(null);
  const [showHist, setShowHist] = useState(false);
  useEffect(() => {
    api(`/api/campaigns/${encodeURIComponent(campaignId)}/summary`).then(setSum).catch((e) => { if (e.status === 401) onLogout(); });
  }, [campaignId, onLogout]);
  const loadHist = () => {
    setShowHist((v) => !v);
    if (!hist) api(`/api/campaigns/${encodeURIComponent(campaignId)}/history`).then(setHist).catch((e) => { if (e.status === 401) onLogout(); });
  };
  if (!sum) return null;
  return (
    <div className="camp-summary">
      <h3 className="sub">Leads in the hopper now: {sum.hopper_now}</h3>
      <div className="muted help">{sum.hopper_note}</div>
      <h3 className="sub">Other settings</h3>
      <div className="kv-grid">{sum.items.map((it) => <div key={it.label} className="kv"><span className="muted">{it.label}</span> {it.value}</div>)}</div>
      <div className="muted help">{sum.note}</div>
      <button className="btn-ghost" onClick={loadHist}>{showHist ? "Hide change history" : "Show change history"}</button>
      {showHist && (!hist ? <div className="muted">Loading…</div> : hist.length === 0 ? <div className="muted">No changes made in the panel yet.</div> : (
        <table className="mini"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Before</th><th>After</th></tr></thead>
          <tbody>{hist.map((h, i) => <tr key={i}><td className="muted">{fmtTs(h.changed_at)}</td><td>{h.panel_user}</td><td>{h.area} {h.action} {h.target !== campaignId ? h.target : ""}</td><td className="muted">{h.old_value || "—"}</td><td>{h.new_value || "—"}</td></tr>)}</tbody>
        </table>))}
    </div>
  );
}

export function CampaignCard({ campaignId, onLogout }) {
  const [card, setCard] = useState(null);
  const [err, setErr] = useState("");
  const cardRef = React.useRef(null);
  useEffect(() => { const sc = cardRef.current && cardRef.current.closest(".table-scroll"); if (sc) sc.scrollLeft = 0; }, [card]);
  useEffect(() => {
    api(`/api/campaigns/${encodeURIComponent(campaignId)}/card`).then(setCard)
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [campaignId, onLogout]);
  if (err) return <div className="error">{err}</div>;
  if (!card) return <div className="muted">Loading…</div>;
  const max = Math.max(1, ...card.chart.map((d) => d.calls));
  const setListActive = (id, next) =>
    setCard((c) => ({ ...c, lists: c.lists.map((l) => (l.list_id === id ? { ...l, active: next } : l)) }));
  return (
    <div className="camp-card" ref={cardRef}>
      <CampaignSettings campaignId={campaignId} onLogout={onLogout} />
      <div className="camp-stats">
        <div><div className="muted">Last call</div><b>{card.last_call ? fmtTs(card.last_call) : "No calls yet"}</b></div>
        <div><div className="muted">Calls today</div><b>{card.calls_today}</b></div>
        <div>
          <div className="muted">Calls in the last 7 days</div>
          <div className="week-chart">
            {card.chart.map((d) => (
              <div key={d.date} className="week-col" title={`${d.date}: ${d.calls} calls`}>
                <span className="week-n">{d.calls}</span>
                <span className="week-bar" style={{ height: `${Math.max(2, (d.calls / max) * 40)}px` }} />
                <span className="week-d">{d.date.slice(5)}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
      <CallingHours campaignId={campaignId} onLogout={onLogout} />
      <CampaignSummary campaignId={campaignId} onLogout={onLogout} />
      <RedialRules campaignId={campaignId} onLogout={onLogout} />
      <h3 className="sub">Lists in this campaign</h3>
      {card.lists.length === 0
        ? <div className="muted">No lists yet. Create one on the Leads screen, upload a CSV, then turn the list on.</div>
        : (
          <table className="mini">
            <thead><tr><th>List</th><th className="num">Leads</th><th className="num">Not called yet</th><th style={{ textAlign: "right" }}>On / Off</th></tr></thead>
            <tbody>
              {card.lists.map((l) => (
                <tr key={l.list_id}>
                  <td>{l.list_id} · {l.list_name}</td>
                  <td className="num">{l.total_leads}</td>
                  <td className="num">{l.new_leads}</td>
                  <td style={{ textAlign: "right" }}>
                    <ListSwitch list={l} onLogout={onLogout} onError={setErr} onChanged={setListActive} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
    </div>
  );
}

function NewCampaign({ onLogout, onCreated, isOwner }) {
  const [tpls, setTpls] = useState(null);
  const [f, setF] = useState({ template_id: "", campaign_name: "", campaign_description: "", list_order: "random", campaign_id: "" });
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("/api/templates").then((t) => { setTpls(t); if (t.length) setF((x) => ({ ...x, template_id: t[0].template_id })); })
      .catch((e) => { if (e.status === 401) onLogout(); });
  }, [onLogout]);
  if (!tpls) return null;
  if (tpls.length === 0) return <div className="card" style={{ marginTop: 14 }}><h2 className="sub">New campaign</h2>
    <Missing client="No campaign template is allowed for your account yet, so you cannot start a new campaign. Ask your account manager to allow a template for you."
      owner="There are no campaign templates yet. Save one from a campaign (Owner area → Campaign templates), then tick it under the client's Templates." /></div>;
  const create = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const body = { template_id: f.template_id, campaign_name: f.campaign_name, campaign_description: f.campaign_description, list_order: f.list_order };
      if (isOwner) body.campaign_id = f.campaign_id;
      const r = await api("/api/campaigns", { method: "POST", body });
      setMsg(`Campaign ${r.campaign_name} (${r.campaign_id}) created. ${r.note}`);
      setF((x) => ({ ...x, campaign_name: "", campaign_description: "", campaign_id: "" }));
      onCreated && onCreated();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">New campaign</h2>
      <p className="muted help">Start from a ready-made setup. The new campaign starts off, so you can add leads first.</p>
      <div className="filters">
        <div><label>Start from</label>
          <select value={f.template_id} onChange={(e) => setF({ ...f, template_id: e.target.value })}>
            {tpls.map((t) => <option key={t.template_id} value={t.template_id}>{t.name}</option>)}
          </select></div>
        {isOwner && <div><label>Campaign ID</label><input maxLength={8} value={f.campaign_id} onChange={(e) => setF({ ...f, campaign_id: e.target.value.toUpperCase() })} /></div>}
        <div><label>Name</label><input maxLength={40} value={f.campaign_name} onChange={(e) => setF({ ...f, campaign_name: e.target.value })} /></div>
        <div style={{ flex: 1 }}><label>Description</label><input maxLength={255} value={f.campaign_description} onChange={(e) => setF({ ...f, campaign_description: e.target.value })} /></div>
        <div><label>Which leads first</label>
          <select value={f.list_order} onChange={(e) => setF({ ...f, list_order: e.target.value })}>
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="random">Random</option>
          </select></div>
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <button className="btn-primary inline" disabled={busy || f.campaign_name.trim().length < 2 || (isOwner && !f.campaign_id)} onClick={create}>Create campaign</button>
    </div>
  );
}

function GettingStarted({ onLogout, onGo }) {
  const [d, setD] = useState(null);
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem("gs_hidden") === "1"; } catch { return false; } });
  useEffect(() => { if (!hidden) api("/api/getting-started").then(setD).catch((e) => { if (e.status === 401) onLogout(); }); }, [hidden, onLogout]);
  if (hidden || !d || d.all_done) return null;
  const hide = () => { try { localStorage.setItem("gs_hidden", "1"); } catch { /* ignore */ } setHidden(true); };
  return (
    <div className="card getting-started">
      <div className="row-between"><h2 className="sub">Getting started</h2><button className="btn-ghost" onClick={hide}>Hide</button></div>
      <ol>
        {d.steps.map((st) => (
          <li key={st.key} className={st.done ? "done" : ""}>
            <span className="gs-mark">{st.done ? "✓" : "○"}</span> <b>{st.title}</b> <span className="muted">{st.text}</span>
            {!st.done && onGo && st.go !== "campaigns" && <button className="btn-ghost" onClick={() => onGo(st.go)}>Go</button>}
          </li>
        ))}
      </ol>
    </div>
  );
}

export function Campaigns({ auth, onLogout, onGo }) {
  const isOwner = auth.role === "owner";
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [savingId, setSavingId] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [onlyActive, setOnlyActive] = useState(false);
  const [open, setOpen] = useState(null);

  const load = useCallback(async () => {
    setErr("");
    try { setRows(await api("/api/campaigns")); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  useEffect(() => { load(); }, [load]);

  const [verify, applyNode] = useApplyStatus();
  const applyToggle = async (c, next) => {
    setSavingId(c.campaign_id); setErr("");
    try {
      await api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/toggle`,
        { method: "POST", body: { active: next } });
      setRows((rs) => rs.map((r) => r.campaign_id === c.campaign_id ? { ...r, active: next } : r));
      await verify(`Campaign ${c.campaign_id} ${next === "Y" ? "on" : "off"}`, "campaign_active", c.campaign_id, next);
      if (next === "Y") {
        // the hopper loads within about a minute when a list is on; show it filling
        verify(`Hopper for ${c.campaign_id}`, "hopper", c.campaign_id, (v) => Number(v) > 0, { tries: 30, every: 3000 })
          .then((ok) => { if (!ok) setErr(`Campaign ${c.campaign_id} is on, but no leads came into the hopper within 90 seconds. Turn a list with new leads on (Leads screen).`); load(); });
      }
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setSavingId(null); }
  };
  const onSwitch = (c) => {
    const next = c.active === "Y" ? "N" : "Y";
    setConfirm({ ...c, next });
  };

  const dialEditable = (c) => isOwner || (!c.locked && c.dial_min != null && c.dial_max != null);
  const changeDial = (c) => {
    const lo = isOwner ? 1.0 : Number(c.dial_min);
    const hi = isOwner ? 10.0 : Number(c.dial_max);
    const v = window.prompt(`Dial level for ${c.campaign_name} (${lo} - ${hi}):`, c.auto_dial_level);
    if (v === null || v === "") return;
    const n = Number(v);
    if (Number.isNaN(n) || n < lo || n > hi) {
      setErr(`Dial level must be between ${lo} and ${hi} for ${c.campaign_name}.`);
      return;
    }
    setSavingId(c.campaign_id); setErr("");
    api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/dial-level`, { method: "POST", body: { level: Number(v) } })
      .then((r) => setRows((rs) => rs.map((x) => x.campaign_id === c.campaign_id ? { ...x, auto_dial_level: r.auto_dial_level } : x)))
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); })
      .finally(() => setSavingId(null));
  };

  return (
    <div>
      <h1 className="page-title">Campaigns</h1>
      <ChangeNote />
      {applyNode}
      <GettingStarted onLogout={onLogout} onGo={onGo} />
      <div className="card">
        {rows === null && <div className="muted">Loading…</div>}
        {err && <div className="error">{err}</div>}
        {rows && rows.length === 0 && <Missing client="No campaign is assigned to your account yet. Ask your account manager to give you a campaign (or allow a template so you can start one below)."
          owner="No campaigns exist yet. Create one in VICIdial admin, or from a template below, then assign it to a client in Owner area → Clients." />}
        {rows && rows.length > 0 && (
          <label className="check-row"><input type="checkbox" checked={onlyActive} onChange={(e) => setOnlyActive(e.target.checked)} /> Show only campaigns that are on</label>
        )}
        {rows && rows.length > 0 && (
          <div className="table-scroll">
          <table>
            <thead><tr>
              <th>Campaign</th><th>ID</th><th>Status</th>
              <th className="num">Hopper</th><th className="num">Dial level</th>
              <th style={{ textAlign: "right" }}>On / Off</th><th></th>
            </tr></thead>
            <tbody>
              {rows.filter((c) => !onlyActive || c.active === "Y").map((c) => (
                <React.Fragment key={c.campaign_id}>
                <tr>
                  <td>{c.campaign_name} {c.locked && <span title="Locked by owner">🔒</span>}</td>
                  <td className="muted">{c.campaign_id}</td>
                  <td><span className={`badge ${c.active === "Y" ? "on" : "off"}`}>
                    {c.active === "Y" ? "On" : "Off"}</span></td>
                  <td className="num">{c.hopper_count}</td>
                  <td className="num">
                    {dialEditable(c)
                      ? <button className="btn-ghost" disabled={savingId === c.campaign_id} onClick={() => changeDial(c)}
                          title={`Change the dial level (allowed ${isOwner ? "1–10" : `${c.dial_min}–${c.dial_max}`})`}>
                          {c.auto_dial_level} · change</button>
                      : <span title={c.locked ? "Locked by the owner" : "The owner has not set a dial-level range for you"}>{c.auto_dial_level}</span>}
                    <div className="muted hint">{isOwner ? "range 1–10" : (c.dial_min != null && c.dial_max != null ? `range ${c.dial_min}–${c.dial_max}` : "fixed")}</div>
                  </td>
                  <td style={{ textAlign: "right" }}>
                    <Switch on={c.active === "Y"} busy={savingId === c.campaign_id}
                      disabled={c.locked && !isOwner}
                      onChange={() => onSwitch(c)}
                      label={`Turn campaign ${c.campaign_name} ${c.active === "Y" ? "off" : "on"}`} />
                  </td>
                  <td><button className="btn-ghost" onClick={() => setOpen(open === c.campaign_id ? null : c.campaign_id)}>
                    {open === c.campaign_id ? "Hide" : "Details"}</button></td>
                </tr>
                {open === c.campaign_id && (
                  <tr><td colSpan={7}><CampaignCard campaignId={c.campaign_id} onLogout={onLogout} /></td></tr>
                )}
                </React.Fragment>
              ))}
              {onlyActive && rows.every((c) => c.active !== "Y") && (
                <tr><td colSpan={7} className="muted">No campaign is on right now.</td></tr>
              )}
            </tbody>
          </table>
          </div>
        )}
      </div>
      <NewCampaign onLogout={onLogout} onCreated={load} isOwner={isOwner} />
      {confirm && (
        confirm.next === "N" ? (
        <ConfirmModal title={`Stop dialing ${confirm.campaign_name}?`}
          message={`This stops dialing for ${confirm.campaign_name} (${confirm.campaign_id}). Calls already connected finish normally. You can turn it back on anytime.`}
          confirmLabel="Stop dialing" onCancel={() => setConfirm(null)}
          onConfirm={() => { const c = confirm; setConfirm(null); applyToggle(c, "N"); }} />
        ) : (
        <ConfirmModal title={`Start dialing ${confirm.campaign_name}?`} safe
          message={`${confirm.campaign_name} (${confirm.campaign_id}) starts calling the leads of its lists that are on, as soon as agents or bots are ready. Only do this if this campaign should really call now.`}
          confirmLabel="Start dialing" onCancel={() => setConfirm(null)}
          onConfirm={() => { const c = confirm; setConfirm(null); applyToggle(c, "Y"); }} />
        )
      )}
    </div>
  );
}
