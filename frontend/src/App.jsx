import React, { useState, useEffect, useCallback } from "react";

// Auth lives in an httpOnly cookie set by the server; the browser sends it
// automatically (same origin). We never read the token in JS.
const OFFLINE = "We can't reach the panel right now. Check your internet connection and try again.";
function offline() { const e = new Error(OFFLINE); e.status = 0; throw e; }

function api(path, { method = "GET", body } = {}) {
  return fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  }).then((r) => handle(r, path), offline);
}

function apiForm(path, formData) {
  return fetch(path, {
    method: "POST", credentials: "same-origin", body: formData,
  }).then((r) => handle(r, path), offline);
}

// Plain-word messages for people who do not know HTTP codes.
const PLAIN_ERRORS = {
  401: "Your session has ended. Please sign in again.",
  403: "You don't have permission to do that.",
  404: "We couldn't find that. It may have been removed.",
  413: "That file is too large.",
  422: "Some details are missing or not valid. Please check the form.",
  429: "Too many attempts. Please wait a few minutes and try again.",
  500: "Something went wrong on our side. Please try again in a minute.",
  502: "The dialer did not answer. Please try again in a minute.",
  503: "The service is busy. Please try again in a minute.",
};
// set when the server says the session is over, so the sign-in page can say why
let sessionEnded = false;
async function handle(r, path = "") {
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/api/login" && path !== "/api/me") sessionEnded = true;
  if (!r.ok) {
    const d = typeof data.detail === "string" ? data.detail : "";
    // server messages are already plain for 4xx; never show raw 5xx internals or codes
    const useServer = d && d.length < 200 && r.status < 500 && (r.status !== 401 || path === "/api/login");
    const err = new Error(useServer ? d : (PLAIN_ERRORS[r.status] || "Something went wrong. Please try again."));
    err.status = r.status;
    throw err;
  }
  return data;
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
  const [note] = useState(() => { const n = sessionEnded; sessionEnded = false; return n ? PLAIN_ERRORS[401] : ""; });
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

function ForcePassword({ auth, onDone, onLogout }) {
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

function Switch({ on, disabled, busy, onChange, label }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label}
            disabled={disabled || busy} className={`switch-btn ${on ? "on" : "off"}`}
            onClick={onChange}>
      <span className="switch-track"><span className="switch-thumb" /></span>
    </button>
  );
}

// ---- B2: list on/off switch (asks before turning a list off) ----
function ListSwitch({ list, onChanged, onLogout, onError }) {
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const apply = async (next) => {
    setBusy(true);
    try {
      await api(`/api/lists/${list.list_id}/active`, { method: "POST", body: { active: next } });
      onChanged && onChanged(list.list_id, next);
    } catch (e) { if (e.status === 401) return onLogout(); onError && onError(e.message); }
    finally { setBusy(false); }
  };
  const on = list.active === "Y";
  return (
    <>
      <Switch on={on} busy={busy} onChange={() => (on ? setAsk(true) : apply("Y"))}
        label={`Turn list ${list.list_name} ${on ? "off" : "on"}`} />
      {ask && (
        <ConfirmModal title="Turn this list off?"
          message={`Leads in "${list.list_name}" will not be called while the list is off. You can turn it back on anytime.`}
          confirmLabel="Turn list off" onCancel={() => setAsk(false)}
          onConfirm={() => { setAsk(false); apply("N"); }} />
      )}
    </>
  );
}

// ---- B2: campaign card (last call, calls today, 7-day chart, lists) ----
function CampaignCard({ campaignId, onLogout }) {
  const [card, setCard] = useState(null);
  const [err, setErr] = useState("");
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
    <div className="camp-card">
      <div className="camp-stats">
        <div><div className="muted">Last call</div><b>{card.last_call || "No calls yet"}</b></div>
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
      <h3 className="sub">Lists in this campaign</h3>
      {card.lists.length === 0
        ? <div className="muted">No lists yet. Add one with your account manager, then upload leads on the Leads screen.</div>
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

// ---- B2: edit one lead (name, phone, status) ----
function LeadEdit({ lead, onSaved, onCancel, onLogout }) {
  const [form, setForm] = useState(null);
  const [statuses, setStatuses] = useState([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api(`/api/leads/${lead.lead_id}`).then((d) => {
      setStatuses(d.statuses || []);
      setForm({ first_name: d.first_name || "", last_name: d.last_name || "", phone_number: d.phone_number || "", status: d.status || "" });
    }).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [lead.lead_id, onLogout]);
  const save = async () => {
    setBusy(true); setErr("");
    try {
      const r = await api(`/api/leads/${lead.lead_id}`, { method: "PUT", body: form });
      onSaved(r.lead);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  if (!form) return err ? <div className="error">{err}</div> : <div className="muted">Loading…</div>;
  return (
    <div className="lead-edit">
      <div className="filters">
        <div><label>First name</label><input maxLength={30} value={form.first_name} onChange={(e) => setForm({ ...form, first_name: e.target.value })} /></div>
        <div><label>Last name</label><input maxLength={30} value={form.last_name} onChange={(e) => setForm({ ...form, last_name: e.target.value })} /></div>
        <div><label>Phone number</label><input value={form.phone_number} onChange={(e) => setForm({ ...form, phone_number: e.target.value })} /></div>
        <div><label>Status</label>
          <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
            {!statuses.some((x) => x.status === form.status) && <option value={form.status}>{form.status} (current)</option>}
            {statuses.map((x) => <option key={x.status} value={x.status}>{x.status} · {x.status_name}</option>)}
          </select>
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      <div className="modal-actions">
        <button className="btn-ghost" onClick={onCancel}>Cancel</button>
        <button className="btn-primary inline" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save changes"}</button>
      </div>
    </div>
  );
}

function Campaigns({ auth, onLogout }) {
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

  const applyToggle = async (c, next) => {
    setSavingId(c.campaign_id); setErr("");
    try {
      await api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/toggle`,
        { method: "POST", body: { active: next } });
      setRows((rs) => rs.map((r) => r.campaign_id === c.campaign_id ? { ...r, active: next } : r));
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setSavingId(null); }
  };
  const onSwitch = (c) => {
    const next = c.active === "Y" ? "N" : "Y";
    if (next === "N") setConfirm(c); else applyToggle(c, "Y");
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
      <div className="card">
        {rows === null && <div className="muted">Loading…</div>}
        {err && <div className="error">{err}</div>}
        {rows && rows.length === 0 && <div className="muted">No campaigns yet. Ask your account manager to set one up for you.</div>}
        {rows && rows.length > 0 && (
          <label className="check-row"><input type="checkbox" checked={onlyActive} onChange={(e) => setOnlyActive(e.target.checked)} /> Show only active campaigns</label>
        )}
        {rows && rows.length > 0 && (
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
                    {c.active === "Y" ? "Active" : "Inactive"}</span></td>
                  <td className="num">{c.hopper_count}</td>
                  <td className="num">
                    {dialEditable(c)
                      ? <button className="btn-ghost link" disabled={savingId === c.campaign_id} onClick={() => changeDial(c)}>{c.auto_dial_level} ✎</button>
                      : <span>{c.auto_dial_level}</span>}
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
        )}
      </div>
      {confirm && (
        <ConfirmModal title="Are you sure?"
          message={`This stops dialing for ${confirm.campaign_name} (${confirm.campaign_id}). You can turn it back on anytime.`}
          confirmLabel="Turn off" onCancel={() => setConfirm(null)}
          onConfirm={() => { const c = confirm; setConfirm(null); applyToggle(c, "N"); }} />
      )}
    </div>
  );
}

function LeadSearch({ onLogout }) {
  const [q, setQ] = useState("");
  const [data, setData] = useState(null);
  const [expanded, setExpanded] = useState(null);
  const [editing, setEditing] = useState(null);
  const [history, setHistory] = useState({});
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const search = async () => {
    if (q.trim().length < 2) { setErr("Type at least 2 characters."); return; }
    setBusy(true); setErr(""); setExpanded(null);
    try { setData(await api(`/api/leads/search?q=${encodeURIComponent(q.trim())}`)); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const toggle = async (lead) => {
    if (expanded === lead.lead_id) { setExpanded(null); return; }
    setExpanded(lead.lead_id);
    if (!history[lead.lead_id]) {
      try {
        const h = await api(`/api/leads/${lead.lead_id}/history`);
        setHistory((m) => ({ ...m, [lead.lead_id]: h.rows }));
      } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    }
  };

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Find a lead</h2>
      <div className="filters">
        <div style={{ flex: 1 }}>
          <label>Phone or name</label>
          <input value={q} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && search()} placeholder="e.g. 3001234567 or Ahmed" />
        </div>
      </div>
      <button className="btn-primary inline" disabled={busy} onClick={search}>
        {busy ? "Searching…" : "Search"}
      </button>
      {err && <div className="error">{err}</div>}
      {data && editing && data.rows.some((x) => x.lead_id === editing) && (
        <div className="card edit-card">
          <h3 className="sub">Edit lead {editing}</h3>
          <LeadEdit key={editing} lead={data.rows.find((x) => x.lead_id === editing)} onLogout={onLogout} onCancel={() => setEditing(null)}
            onSaved={(nl) => { setEditing(null); setData((d) => ({ ...d, rows: d.rows.map((x) => (x.lead_id === nl.lead_id ? { ...x, ...nl } : x)) })); }} />
        </div>
      )}
      {data && (
        <div className="table-scroll" style={{ marginTop: 12 }}>
          <table className="mini">
            <thead><tr>
              <th>Lead</th><th>Phone</th><th>Name</th><th>Campaign</th>
              <th>Status</th><th className="num">Calls</th><th>Last call</th><th></th>
            </tr></thead>
            <tbody>
              {data.rows.map((r) => (
                <React.Fragment key={r.lead_id}>
                  <tr>
                    <td className="muted">{r.lead_id}</td>
                    <td>{r.phone_number}</td>
                    <td>{[r.first_name, r.last_name].filter(Boolean).join(" ") || "—"}</td>
                    <td className="muted">{r.campaign_name} ({r.campaign_id})</td>
                    <td>{r.status} <span className="muted">{r.status_name}</span></td>
                    <td className="num">{r.called_count}</td>
                    <td className="muted">{r.last_local_call_time || "—"}</td>
                    <td style={{ whiteSpace: "nowrap" }}><button className="btn-ghost" onClick={() => toggle(r)}>
                      {expanded === r.lead_id ? "Hide" : "History"}</button>
                      <button className="btn-ghost" onClick={() => setEditing(editing === r.lead_id ? null : r.lead_id)}>Edit</button></td>
                  </tr>

                  {expanded === r.lead_id && (
                    <tr><td colSpan={8}>
                      {!history[r.lead_id] ? <span className="muted">Loading…</span>
                        : history[r.lead_id].length === 0 ? <span className="muted">No calls yet.</span>
                        : (
                          <table className="mini"><thead><tr>
                            <th>When</th><th>Type</th><th>Campaign</th><th>Outcome</th><th className="num">Sec</th><th>Agent</th>
                          </tr></thead><tbody>
                            {history[r.lead_id].map((h, i) => (
                              <tr key={i}>
                                <td>{h.call_date}</td>
                                <td><span className={`badge ${h.src === "IN" ? "on" : "off"}`}>{h.src}</span></td>
                                <td className="muted">{h.campaign_id}</td>
                                <td>{h.status} <span className="muted">{h.status_name}</span></td>
                                <td className="num">{h.length_in_sec}</td>
                                <td>{h.user}</td>
                              </tr>
                            ))}
                          </tbody></table>
                        )}
                    </td></tr>
                  )}
                </React.Fragment>
              ))}
              {data.rows.length === 0 && <tr><td colSpan={8} className="muted">No leads match.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function AddLead({ lists, onLogout, onAdded }) {
  const [listId, setListId] = useState("");
  const [f, setF] = useState({ phone_number: "", first_name: "", last_name: "", email: "" });
  const [dup, setDup] = useState("DUPLIST");
  const [msg, setMsg] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF((o) => ({ ...o, [k]: e.target.value }));

  const submit = async () => {
    if (!listId) { setErr("Pick a list first."); return; }
    if (!f.phone_number.trim()) { setErr("Phone number is required."); return; }
    setBusy(true); setErr(""); setMsg(null);
    try {
      const r = await api("/api/leads/add", { method: "POST",
        body: { list_id: listId, duplicate_check: dup, fields: f } });
      setMsg(r);
      if (r.ok) { setF({ phone_number: "", first_name: "", last_name: "", email: "" }); onAdded && onAdded(); }
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">Add a lead by hand</h2>
      <div className="filters">
        <div><label>List</label>
          <select value={listId} onChange={(e) => setListId(e.target.value)}>
            <option value="">— select —</option>
            {(lists || []).map((l) => <option key={l.list_id} value={l.list_id}>{l.list_id} · {l.list_name}</option>)}
          </select></div>
        <div><label>Phone number *</label><input value={f.phone_number} onChange={set("phone_number")} placeholder="7-15 digits" /></div>
        <div><label>First name</label><input value={f.first_name} onChange={set("first_name")} /></div>
        <div><label>Last name</label><input value={f.last_name} onChange={set("last_name")} /></div>
        <div><label>Email</label><input value={f.email} onChange={set("email")} /></div>
        <div><label>Duplicate check</label>
          <select value={dup} onChange={(e) => setDup(e.target.value)}>
            <option value="DUPLIST">Within this list</option>
            <option value="DUPCAMP">Within campaign</option>
            <option value="DUPLALL">Whole system</option>
          </select></div>
      </div>
      <button className="btn-primary inline" disabled={busy} onClick={submit}>{busy ? "Adding…" : "Add lead"}</button>
      {err && <div className="error">{err}</div>}
      {msg && (msg.ok
        ? <div className="ok-msg">Lead added.</div>
        : <div className="warn">Not added: {msg.result === "duplicate" ? "duplicate number" : msg.detail}</div>)}
    </div>
  );
}

function Leads({ onLogout }) {
  const [lists, setLists] = useState(null);
  const [listId, setListId] = useState("");
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [mapping, setMapping] = useState({});
  const [result, setResult] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const loadLists = useCallback(async () => {
    setErr("");
    try { setLists(await api("/api/lists")); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  useEffect(() => { loadLists(); }, [loadLists]);

  const selected = lists && lists.find((l) => String(l.list_id) === String(listId));

  const onFile = (e) => {
    setFile(e.target.files[0] || null);
    setPreview(null); setResult(null); setErr("");
  };

  const doPreview = async () => {
    if (!file) return;
    setBusy(true); setErr(""); setResult(null);
    try {
      const fd = new FormData(); fd.append("file", file);
      const p = await apiForm("/api/leads/preview", fd);
      setPreview(p); setMapping(p.suggested_mapping || {});
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  const doImport = async () => {
    if (!file || !listId) return;
    const hasPhone = Object.values(mapping).includes("phone_number");
    if (!hasPhone) { setErr("Map one column to Phone number first."); return; }
    setBusy(true); setErr(""); setResult(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("list_id", listId);
      fd.append("mapping", JSON.stringify(mapping));
      const r = await apiForm("/api/leads/import", fd);
      setResult(r);
      loadLists();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div>
      <h1 className="page-title">Leads</h1>
      <ChangeNote />

      <div className="card">
        <div className="row-between">
          <h2 className="sub">Your lists</h2>
          <DownloadBtn filename="lists.csv" rows={lists || []}
            columns={[{ key: "list_id", label: "List ID" }, { key: "list_name", label: "List name" },
              { key: "campaign_id", label: "Campaign" }, { key: "active", label: "Active" },
              { key: "total_leads", label: "Total" }, { key: "new_leads", label: "New" },
              { key: "last_call_date", label: "Last call" }]} />
        </div>
        {lists === null ? <div className="muted">Loading lists…</div> : (
          <div className="table-scroll">
            <table className="mini">
              <thead><tr>
                <th>List</th><th>Campaign</th><th>On / Off</th>
                <th className="num">Total</th><th className="num">New</th><th>Last call</th>
              </tr></thead>
              <tbody>
                {lists.map((l) => (
                  <tr key={l.list_id}>
                    <td>{l.list_id} · {l.list_name}
                      {l.warning && !l.campaign_missing && <span className="warn" title={l.warning}> ⚠</span>}</td>
                    <td className={l.campaign_missing ? "warn" : "muted"}>
                      {l.campaign_missing
                        ? <span title={l.warning}>⚠ {l.campaign_id} (missing)</span>
                        : <span>{l.campaign_name} ({l.campaign_id})</span>}</td>
                    <td><ListSwitch list={l} onLogout={onLogout} onError={setErr}
                      onChanged={(id, next) => setLists((ls) => ls.map((x) => (x.list_id === id ? { ...x, active: next } : x)))} /></td>
                    <td className="num">{l.total_leads}</td>
                    <td className="num">{l.new_leads}</td>
                    <td className="muted">{l.last_call_date || "—"}</td>
                  </tr>
                ))}
                {lists.length === 0 && <tr><td colSpan={6} className="muted">No lists.</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <LeadSearch onLogout={onLogout} />

      <AddLead lists={lists} onLogout={onLogout} onAdded={loadLists} />

      <div className="card" style={{ marginTop: 14 }}>
        <label htmlFor="lst">Choose a list</label>
        {lists === null ? <div className="muted">Loading lists…</div> : (
          <select id="lst" value={listId} onChange={(e) => setListId(e.target.value)}>
            <option value="">— select a list —</option>
            {lists.map((l) => (
              <option key={l.list_id} value={l.list_id}>
                {l.list_id} · {l.list_name} ({l.campaign_id})
              </option>
            ))}
          </select>
        )}
        {selected && (
          <div className="list-stats">
            <span><b>{selected.total_leads}</b> leads</span>
            <span><b>{selected.new_leads}</b> new</span>
            <span>list {selected.active === "Y" ? "active" : "inactive"}</span>
            <span>hopper <b>{selected.hopper_count}</b></span>
            {selected.warning && <div className="warn">⚠ {selected.warning}</div>}
          </div>
        )}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <label htmlFor="csv">Upload a CSV file</label>
        <input id="csv" type="file" accept=".csv,text/csv" onChange={onFile} />
        <div style={{ marginTop: 10 }}>
          <button className="btn-primary inline" disabled={!file || busy} onClick={doPreview}>
            {busy && !preview ? "Reading…" : "Preview"}
          </button>
        </div>
        {err && <div className="error">{err}</div>}
      </div>

      {preview && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="row-between">
            <h2 className="sub">Match columns</h2>
            <div className="muted">{preview.total_rows} rows
              {preview.total_rows > preview.batch_threshold &&
                ` · large file → batch insert (over ${preview.batch_threshold})`}
            </div>
          </div>
          <div className="map-grid">
            {preview.headers.map((h) => (
              <div className="map-row" key={h}>
                <div className="map-head" title={h}>{h}</div>
                <select value={mapping[h] || ""}
                  onChange={(e) => setMapping((m) => ({ ...m, [h]: e.target.value }))}>
                  <option value="">— ignore —</option>
                  {preview.lead_fields.map((f) => (
                    <option key={f} value={f}>{f}</option>
                  ))}
                </select>
              </div>
            ))}
          </div>

          <h2 className="sub" style={{ marginTop: 16 }}>First rows</h2>
          <div className="table-scroll">
            <table className="mini">
              <thead><tr>{preview.headers.map((h) => <th key={h}>{h}</th>)}</tr></thead>
              <tbody>
                {preview.sample.map((r, i) => (
                  <tr key={i}>{preview.headers.map((h) => <td key={h}>{r[h]}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>

          <div style={{ marginTop: 14 }}>
            <button className="btn-primary inline" disabled={busy || !listId} onClick={doImport}>
              {busy ? "Importing…" : `Import into list ${listId || "…"}`}
            </button>
            {!listId && <span className="muted" style={{ marginLeft: 10 }}>pick a list above</span>}
          </div>
        </div>
      )}

      {result && (
        <div className="card result" style={{ marginTop: 14 }}>
          <h2 className="sub">Import result</h2>
          <div className="result-grid">
            <div><div className="big on">{result.added}</div><div className="muted">added</div></div>
            <div><div className="big">{result.duplicates}</div><div className="muted">duplicates skipped</div></div>
            <div><div className="big off">{result.bad_rows}</div><div className="muted">bad rows</div></div>
            <div><div className="big">{result.total_rows}</div><div className="muted">total</div></div>
          </div>
          <div className="muted" style={{ marginTop: 8 }}>
            Method: {result.method}{result.batch_used &&
              ` (batch insert used — file over ${result.batch_threshold} rows)`}
          </div>
          {result.bad_rows_token && (
            <a className="btn-ghost dl" href={`/api/leads/badrows/${result.bad_rows_token}`}>
              ⬇ Download bad rows ({result.bad_rows})
            </a>
          )}
        </div>
      )}
    </div>
  );
}

function fmtDuration(s) {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60), sec = s % 60;
  if (m >= 60) { const h = Math.floor(m / 60); return `${h}h ${m % 60}m`; }
  return m > 0 ? `${m}m ${sec}s` : `${sec}s`;
}

function fmtMMSS(s) {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60), sec = s % 60;
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}

// Build a CSV from column defs [{key,label}] and rows, and download it.
function downloadCsv(filename, columns, rows) {
  const esc = (v) => {
    const s = v == null ? "" : String(v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const head = columns.map((c) => esc(c.label)).join(",");
  const body = (rows || []).map((r) => columns.map((c) => esc(r[c.key])).join(",")).join("\n");
  const blob = new Blob([head + "\n" + body], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

// Small reusable "Download CSV" button for a table.
function DownloadBtn({ filename, columns, rows, disabled }) {
  return (
    <button className="btn-ghost inline" disabled={disabled || !rows || rows.length === 0}
      onClick={() => downloadCsv(filename, columns, rows)} title="Download this table as CSV">
      ⬇ CSV
    </button>
  );
}

const RT_COUNTERS = [
  ["logged_in", "logged in"], ["ready", "ready"], ["on_call", "on call"],
  ["paused", "paused"], ["wrapup", "wrap-up"], ["dead_call", "dead call"],
  ["calls_waiting", "calls waiting"],
];

function Realtime({ auth, onLogout }) {
  const LS_KEY = `rt_filters_${auth.user}`;
  const isOwner = auth.role === "owner";
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [paused, setPaused] = useState(false);
  const [campaigns, setCampaigns] = useState([]);
  const [groups, setGroups] = useState([]);
  const [filters, setFilters] = useState(() => {
    try { return JSON.parse(localStorage.getItem(LS_KEY)) || {}; } catch { return {}; }
  });
  const [sort, setSort] = useState({ key: "full_name", dir: 1 });
  const [ago, setAgo] = useState(0);
  const lastRef = React.useRef(Date.now());

  useEffect(() => {
    api("/api/campaigns").then(setCampaigns).catch(() => {});
    if (isOwner) api("/api/user_groups").then(setGroups).catch(() => {});
  }, [isOwner]);

  useEffect(() => {
    try { localStorage.setItem(LS_KEY, JSON.stringify(filters)); } catch { /* ignore */ }
  }, [LS_KEY, filters]);

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams();
      if (filters.campaign) q.set("campaign", filters.campaign);
      if (filters.user_group) q.set("user_group", filters.user_group);
      setData(await api(`/api/realtime?${q.toString()}`));
      lastRef.current = Date.now(); setErr("");
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [filters, onLogout]);

  useEffect(() => {
    load();
    if (paused) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load, paused]);

  useEffect(() => {
    const t = setInterval(() => setAgo(Math.round((Date.now() - lastRef.current) / 1000)), 1000);
    return () => clearInterval(t);
  }, []);

  const setF = (k, v) => setFilters((o) => ({ ...o, [k]: v }));
  const onSort = (key) => setSort((s) => ({ key, dir: s.key === key ? -s.dir : 1 }));
  const [agentDetail, setAgentDetail] = useState(null);
  const openAgent = async (u) => {
    setAgentDetail({ user: u, loading: true });
    try {
      const d = await api(`/api/realtime/agent/${encodeURIComponent(u)}`);
      setAgentDetail({ ...d, loading: false });
    } catch (e) { if (e.status === 401) return onLogout(); setAgentDetail({ user: u, error: e.message }); }
  };

  const agents = React.useMemo(() => {
    let list = data?.agents || [];
    if (filters.queue) list = list; // queue filter applies to waiting list only
    const { key, dir } = sort;
    return [...list].sort((a, b) => {
      const av = a[key], bv = b[key];
      if (typeof av === "number") return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
  }, [data, sort, filters.queue]);

  const waiting = (data?.waiting || []).filter((w) => !filters.queue || w.queue === filters.queue);
  const queues = [...new Set((data?.waiting || []).map((w) => w.queue))];
  const sortArrow = (k) => sort.key === k ? (sort.dir > 0 ? " ▲" : " ▼") : "";

  return (
    <div>
      <div className="row-between">
        <h1 className="page-title">Real-time</h1>
        <div className="muted rt-head">
          {data && <>updated {ago}s ago · {data.tz}</>}
          <button className="btn-ghost" onClick={load}>Refresh now</button>
          <button className="btn-ghost" onClick={() => setPaused((p) => !p)}>{paused ? "Resume" : "Pause"}</button>
        </div>
      </div>
      {err && <div className="error">{err}</div>}

      {data && data.alerts && data.alerts.length > 0 && (
        <div className="rt-alerts">
          {data.alerts.map((a, i) => (
            <div key={i} className={`rt-alert ${a.level}`}>⚠ {a.text}</div>
          ))}
        </div>
      )}

      {/* filters */}
      <div className="card rt-filters">
        <div>
          <label>Campaign</label>
          <select value={filters.campaign || ""} onChange={(e) => setF("campaign", e.target.value)}>
            <option value="">All</option>
            {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
          </select>
        </div>
        {isOwner && (
          <div>
            <label>User group</label>
            <select value={filters.user_group || ""} onChange={(e) => setF("user_group", e.target.value)}>
              <option value="">All</option>
              {groups.map((g) => <option key={g.user_group} value={g.user_group}>{g.user_group}</option>)}
            </select>
          </div>
        )}
        <div>
          <label>Queue</label>
          <select value={filters.queue || ""} onChange={(e) => setF("queue", e.target.value)}>
            <option value="">All</option>
            {queues.map((q) => <option key={q} value={q}>{q}</option>)}
          </select>
        </div>
      </div>

      {/* big counters */}
      <div className="rt-counters">
        {RT_COUNTERS.map(([k, label]) => {
          // dead call / calls waiting are red only when there is something to
          // worry about (> 0); at zero they read as neutral like the others.
          const alert = (k === "dead_call" || k === "calls_waiting")
            && data && data.counters[k] > 0;
          return (
            <div className="rt-counter card" key={k}>
              <div className={`rt-big ${alert ? "warn" : ""}`}>
                {data ? data.counters[k] : "—"}
              </div>
              <div className="muted">{label}</div>
            </div>
          );
        })}
      </div>

      {/* inbound service level */}
      {data && data.inbound && (
        <div className="card rt-sl" style={{ marginTop: 14 }}>
          <h2 className="sub">Inbound service level (today)</h2>
          <div className="result-grid">
            <div><div className={`big ${data.inbound.service_level_pct < 80 ? "off" : "on"}`}>{data.inbound.service_level_pct}%</div>
              <div className="muted">answered within {data.inbound.service_level_seconds}s</div></div>
            <div><div className="big">{fmtMMSS(data.inbound.avg_wait_secs)}</div><div className="muted">avg wait</div></div>
            <div><div className="big">{data.inbound.answered}</div><div className="muted">answered</div></div>
            <div><div className={`big ${data.inbound.abandoned > 0 ? "off" : ""}`}>{data.inbound.abandoned}</div><div className="muted">abandoned</div></div>
          </div>
        </div>
      )}

      {/* campaign health strip */}
      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Campaign health</h2>
        {data && data.campaigns.length === 0 && <div className="muted">No campaigns.</div>}
        {data && data.campaigns.map((c) => (
          <div className="strip-row" key={c.campaign_id}>
            <div className="strip-main">
              <span className={`badge ${c.active === "Y" ? "on" : "off"}`}>{c.active === "Y" ? "ON" : "OFF"}</span>
              <b>{c.campaign_name}</b> <span className="muted">({c.campaign_id})</span>
            </div>
            <div className="strip-stats muted">
              <span>dial <b>{c.dial_level}</b></span>
              <span>hopper <b>{c.hopper}</b></span>
              <span>dialable <b>{c.dialable}</b></span>
              <span>calls <b>{c.calls}</b></span>
              <span>answered <b>{c.answered}</b></span>
              <span>dropped <b className={c.dropped_pct > 3 ? "txt-red" : ""}>{c.dropped_pct}%</b></span>
              <span>agents <b>{c.agents_logged_in}</b></span>
            </div>
            {c.hours && (() => {
              const mx = Math.max(1, ...c.hours);
              return (
                <div className="spark strip-hours" title={"Calls by hour today\n" + c.hours.map((v, h) => `${h}:00 ${v}`).join("\n")}>
                  {c.hours.map((v, h) => (
                    <span key={h} className="spark-bar" style={{ height: `${Math.max(2, (v / mx) * 24)}px` }} />
                  ))}
                </div>
              );
            })()}
            {c.warnings.length > 0 && (
              <div className="strip-warn">{c.warnings.map((w, i) => <span key={i}>⚠ {w}</span>)}</div>
            )}
          </div>
        ))}
      </div>

      {/* calls waiting (hidden when empty) */}
      {waiting.length > 0 && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">Calls waiting ({waiting.length})</h2>
          <table className="mini">
            <thead><tr><th>Queue</th><th className="num">Waiting</th><th>Caller</th></tr></thead>
            <tbody>
              {waiting.map((w, i) => (
                <tr key={i}><td>{w.queue}</td><td className="num">{fmtMMSS(w.wait_secs)}</td><td>{w.caller}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* agent table */}
      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Agents ({agents.length})</h2>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr>
              <th className="srt" onClick={() => onSort("full_name")}>Agent{sortArrow("full_name")}</th>
              <th className="srt" onClick={() => onSort("status_word")}>Status{sortArrow("status_word")}</th>
              <th className="srt num" onClick={() => onSort("secs_in_status")}>In status{sortArrow("secs_in_status")}</th>
              <th className="srt" onClick={() => onSort("campaign_id")}>Campaign{sortArrow("campaign_id")}</th>
              <th className="srt num" onClick={() => onSort("calls_today")}>Calls today{sortArrow("calls_today")}</th>
              <th className="srt num" onClick={() => onSort("inbound_today")}>Inbound today{sortArrow("inbound_today")}</th>
            </tr></thead>
            <tbody>
              {agents.map((ag) => (
                <tr key={ag.user}>
                  <td><button className="btn-ghost link" onClick={() => openAgent(ag.user)}>{ag.full_name}</button></td>
                  <td>
                    <span className={`rt-dot ${ag.color}`} /> {ag.status_word}
                    {ag.stuck && <span className="txt-red"> (stuck)</span>}
                    {ag.pause_code && <span className="muted"> · {ag.pause_name || ag.pause_code}</span>}
                  </td>
                  <td className="num">{fmtMMSS(ag.secs_in_status)}</td>
                  <td className="muted">{ag.campaign_id}</td>
                  <td className="num">{ag.calls_today}</td>
                  <td className="num">{ag.inbound_today}</td>
                </tr>
              ))}
              {agents.length === 0 && <tr><td colSpan={6} className="muted">No agents logged in.</td></tr>}
            </tbody>
          </table>
        </div>
        {data && <div className="muted" style={{ marginTop: 8 }}>Red = stuck longer than {data.stuck_minutes} min (paused or dead call). Click an agent for details.</div>}
      </div>

      {agentDetail && (
        <div className="modal-overlay" onClick={() => setAgentDetail(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="row-between">
              <h2 className="sub">{agentDetail.full_name || agentDetail.user}</h2>
              <button className="btn-ghost" onClick={() => setAgentDetail(null)}>✕</button>
            </div>
            {agentDetail.loading && <div className="muted">Loading…</div>}
            {agentDetail.error && <div className="error">{agentDetail.error}</div>}
            {!agentDetail.loading && !agentDetail.error && (
              <>
                <div className="result-grid" style={{ marginTop: 6 }}>
                  <div><div className="big">{agentDetail.calls_today}</div><div className="muted">calls today</div></div>
                  <div><div className="big">{fmtDuration(agentDetail.talk_sec)}</div><div className="muted">talk time</div></div>
                  <div><div className="big">{fmtDuration(agentDetail.pause_sec)}</div><div className="muted">pause time</div></div>
                </div>
                <div className="muted" style={{ marginTop: 8 }}>
                  Campaign {agentDetail.campaign_id || "—"} · logged in {agentDetail.login_time || "—"}
                </div>
                <h2 className="sub" style={{ marginTop: 12 }}>Pause reasons today</h2>
                {(!agentDetail.pause_reasons || agentDetail.pause_reasons.length === 0)
                  ? <div className="muted">No pauses today.</div>
                  : (
                    <table className="mini"><thead><tr><th>Reason</th><th className="num">Time</th><th className="num">Times</th></tr></thead>
                      <tbody>{agentDetail.pause_reasons.map((p, i) => (
                        <tr key={i}><td>{p.name}</td><td className="num">{fmtDuration(p.pause_sec)}</td><td className="num">{p.count}</td></tr>
                      ))}</tbody></table>
                  )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function Recordings({ leadId, onLogout }) {
  const [recs, setRecs] = useState(null);
  useEffect(() => {
    api(`/api/recordings?lead_id=${leadId}`)
      .then(setRecs)
      .catch((e) => { if (e.status === 401) onLogout(); else setRecs([]); });
  }, [leadId, onLogout]);
  if (recs === null) return <div className="muted">Loading recordings…</div>;
  if (recs.length === 0) return <div className="muted">No recordings for this call.</div>;
  return (
    <div className="recs">
      {recs.map((r) => (
        <div className="rec" key={r.recording_id}>
          <div className="muted">{r.start_time} · {r.length_in_sec}s · {r.filename}</div>
          {r.available ? (
            <div className="rec-play">
              <audio controls preload="none" src={`/api/recording/${r.recording_id}`} />
              <a className="btn-ghost" href={`/api/recording/${r.recording_id}/download`}>⬇ Download</a>
            </div>
          ) : (
            <div className="muted">⚠ Audio file not on this VM (metadata only)</div>
          )}
        </div>
      ))}
    </div>
  );
}

function Calls({ onLogout }) {
  const [f, setF] = useState({ phone: "", agent: "", status: "", date_from: "", date_to: "", src: "ALL" });
  const [data, setData] = useState(null);
  const [page, setPage] = useState(1);
  const [statuses, setStatuses] = useState([]);
  const [expanded, setExpanded] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { api("/api/call_statuses").then(setStatuses).catch(() => {}); }, []);

  const load = useCallback(async (pg) => {
    setBusy(true); setErr("");
    try {
      const q = new URLSearchParams({ ...f, page: pg, page_size: 50 });
      const d = await api(`/api/calls?${q.toString()}`);
      setData(d); setPage(d.page); setExpanded(null);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  }, [f, onLogout]);

  useEffect(() => { load(1); /* eslint-disable-next-line */ }, []);

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const set = (k) => (e) => setF((o) => ({ ...o, [k]: e.target.value }));

  return (
    <div>
      <h1 className="page-title">Calls</h1>
      <div className="card">
        <div className="filters">
          <div><label>Phone</label><input value={f.phone} onChange={set("phone")} placeholder="starts with…" /></div>
          <div><label>Agent</label><input value={f.agent} onChange={set("agent")} /></div>
          <div><label>Outcome</label>
            <input list="st" value={f.status} onChange={set("status")} placeholder="status" />
            <datalist id="st">{statuses.map((s) => <option key={s.status} value={s.status}>{s.status_name}</option>)}</datalist>
          </div>
          <div><label>From</label><input type="date" value={f.date_from} onChange={set("date_from")} /></div>
          <div><label>To</label><input type="date" value={f.date_to} onChange={set("date_to")} /></div>
          <div><label>Type</label>
            <select value={f.src} onChange={set("src")}>
              <option value="ALL">All</option><option value="OUT">Outbound</option><option value="IN">Inbound</option>
            </select>
          </div>
        </div>
        <button className="btn-primary inline" disabled={busy} onClick={() => load(1)}>
          {busy ? "Searching…" : "Search"}
        </button>
        {err && <div className="error">{err}</div>}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        {data && (
          <div className="row-between" style={{ marginBottom: 8 }}>
            <div className="muted">{data.total} calls · {data.date_from} → {data.date_to}</div>
            <DownloadBtn filename="calls.csv" rows={data.rows}
              columns={[{ key: "call_date", label: "When" }, { key: "src", label: "Type" },
                { key: "phone_number", label: "Phone" }, { key: "user", label: "Agent" },
                { key: "campaign_id", label: "Campaign" }, { key: "status", label: "Code" },
                { key: "status_name", label: "Outcome" }, { key: "length_in_sec", label: "Sec" }]} />
          </div>
        )}
        <div className="table-scroll">
          <table className="mini">
            <thead><tr>
              <th>When</th><th>Type</th><th>Phone</th><th>Agent</th><th>Campaign</th>
              <th>Outcome</th><th className="num">Sec</th><th>Rec</th>
            </tr></thead>
            <tbody>
              {data && data.rows.map((r, i) => (
                <React.Fragment key={r.uniqueid + "_" + i}>
                  <tr>
                    <td>{r.call_date}</td>
                    <td><span className={`badge ${r.src === "IN" ? "on" : "off"}`}>{r.src}</span></td>
                    <td>{r.phone_number}</td><td>{r.user}</td>
                    <td className="muted">{r.campaign_id}</td>
                    <td>{r.status} <span className="muted">{r.status_name}</span></td><td className="num">{r.length_in_sec}</td>
                    <td>{r.recordings > 0 ? (
                      <button className="btn-ghost" onClick={() => setExpanded(expanded === r.lead_id ? null : r.lead_id)}>
                        🎧 {r.recordings}
                      </button>) : <span className="muted">—</span>}
                    </td>
                  </tr>
                  {expanded === r.lead_id && (
                    <tr><td colSpan={8}><Recordings leadId={r.lead_id} onLogout={onLogout} /></td></tr>
                  )}
                </React.Fragment>
              ))}
              {data && data.rows.length === 0 && (
                <tr><td colSpan={8} className="muted">No calls match these filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        {data && data.total > 0 && (
          <div className="pager">
            <button className="btn-ghost" disabled={page <= 1 || busy} onClick={() => load(page - 1)}>‹ Prev</button>
            <span className="muted">Page {page} / {totalPages}</span>
            <button className="btn-ghost" disabled={page >= totalPages || busy} onClick={() => load(page + 1)}>Next ›</button>
          </div>
        )}
      </div>
    </div>
  );
}

function Reports({ onLogout }) {
  const [campaigns, setCampaigns] = useState([]);
  const [f, setF] = useState({ campaign: "", date_from: "", date_to: "" });
  const [exp, setExp] = useState({ statuses: "", src: "ALL" });
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { api("/api/campaigns").then(setCampaigns).catch(() => {}); }, []);

  const run = useCallback(async () => {
    setBusy(true); setErr("");
    try {
      const q = new URLSearchParams(f);
      setData(await api(`/api/reports/agents?${q.toString()}`));
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  }, [f, onLogout]);
  useEffect(() => { run(); /* eslint-disable-next-line */ }, []);

  const maxOutcome = data && data.outcomes.length ? data.outcomes[0].count : 1;
  const exportUrl = () => {
    const q = new URLSearchParams({ ...f, ...exp });
    return `/api/reports/export?${q.toString()}`;
  };

  return (
    <div>
      <h1 className="page-title">Reports</h1>
      <div className="card">
        <div className="filters">
          <div><label>Campaign</label>
            <select value={f.campaign} onChange={(e) => setF({ ...f, campaign: e.target.value })}>
              <option value="">All my campaigns</option>
              {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
            </select></div>
          <div><label>From</label><input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></div>
          <div><label>To</label><input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></div>
        </div>
        <button className="btn-primary inline" disabled={busy} onClick={run}>{busy ? "Loading…" : "Run report"}</button>
        {err && <div className="error">{err}</div>}
      </div>

      {data && (
        <>
          <div className="card" style={{ marginTop: 14 }}>
            <div className="result-grid">
              <div><div className="big">{data.totals.calls}</div><div className="muted">calls</div></div>
              <div><div className="big">{fmtDuration(data.totals.talk_sec)}</div><div className="muted">talk time</div></div>
              <div><div className="big on">{data.totals.sales}</div><div className="muted">sales</div></div>
              <div><div className="big">{data.totals.agents}</div><div className="muted">agents</div></div>
            </div>
            <div className="muted" style={{ marginTop: 6 }}>{data.date_from} → {data.date_to}</div>
          </div>

          <div className="card" style={{ marginTop: 14 }}>
            <h2 className="sub">Outcomes</h2>
            {data.outcomes.length === 0 && <div className="muted">No calls in range.</div>}
            {data.outcomes.map((o) => (
              <div className="bar-row" key={o.status}>
                <div className="bar-label" title={o.status_name}>{o.status} <span className="muted">{o.status_name}</span></div>
                <div className="bar-track"><div className="bar-fill" style={{ width: `${Math.max(2, (o.count / maxOutcome) * 100)}%` }} /></div>
                <div className="bar-val">{o.count}</div>
              </div>
            ))}
          </div>

          <div className="card" style={{ marginTop: 14 }}>
            <div className="row-between">
              <h2 className="sub">Per agent</h2>
              <DownloadBtn filename="report_agents.csv" rows={data.agents}
                columns={[{ key: "label", label: "Agent" }, { key: "calls", label: "Calls" },
                  { key: "talk_sec", label: "Talk seconds" }, { key: "sales", label: "Sales" }]} />
            </div>
            <div className="table-scroll">
              <table className="mini">
                <thead><tr><th>Agent</th><th className="num">Calls</th><th className="num">Talk time</th><th className="num">Sales</th></tr></thead>
                <tbody>
                  {data.agents.map((a) => (
                    <tr key={a.user}>
                      <td>{a.auto_dialer
                        ? <span>{a.label} <span className="muted">({a.user})</span></span>
                        : a.label}</td>
                      <td className="num">{a.calls}</td>
                      <td className="num">{fmtDuration(a.talk_sec)}</td><td className="num">{a.sales}</td></tr>
                  ))}
                  {data.agents.length === 0 && <tr><td colSpan={4} className="muted">No agent activity.</td></tr>}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card" style={{ marginTop: 14 }}>
            <h2 className="sub">Export to CSV</h2>
            <div className="filters">
              <div><label>Outcomes (comma, blank=all)</label><input value={exp.statuses} onChange={(e) => setExp({ ...exp, statuses: e.target.value })} placeholder="SALE,NI,NA" /></div>
              <div><label>Type</label>
                <select value={exp.src} onChange={(e) => setExp({ ...exp, src: e.target.value })}>
                  <option value="ALL">All</option><option value="OUT">Outbound</option><option value="IN">Inbound</option>
                </select></div>
            </div>
            <a className="btn-primary inline dl" href={exportUrl()}>⬇ Download CSV (uses the filters above)</a>
          </div>
        </>
      )}
    </div>
  );
}

function Users({ auth, onLogout }) {
  const isOwner = auth.role === "owner";
  const [users, setUsers] = useState(null);
  const [groups, setGroups] = useState([]);
  const [limits, setLimits] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ user: "", password: "", full_name: "", user_level: 1, user_group: "", email: "", mobile: "" });

  const load = useCallback(async () => {
    setErr("");
    try {
      setUsers(await api("/api/users"));
      setGroups(await api("/api/user_groups"));
      if (isOwner) setLimits(await api("/api/owner/agent-limits"));
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout, isOwner]);
  useEffect(() => { load(); }, [load]);

  const act = async (fn) => {
    setBusy(true); setErr(""); setMsg("");
    try { await fn(); await load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  const addAgent = () => act(async () => {
    await api("/api/users", { method: "POST", body: { ...form, user_level: Number(form.user_level) } });
    setMsg(`Agent ${form.user} added. They must set their own password on first login.`);
    setForm({ user: "", password: "", full_name: "", user_level: 1, user_group: "", email: "", mobile: "" });
  });
  const [ask, setAsk] = useState(null);
  const doToggle = (u) => act(async () => {
    await api(`/api/users/${encodeURIComponent(u.user)}/${u.active === "Y" ? "disable" : "enable"}`, { method: "POST" });
    setMsg(u.active === "Y" ? `${u.user} is disabled.` : `${u.user} is enabled again.`);
  });
  const toggleActive = (u) => {
    if (u.active !== "Y") return doToggle(u);
    setAsk({ title: `Disable ${u.full_name || u.user}?`,
      message: "They will not be able to sign in or take calls until you enable them again.",
      label: "Disable", run: () => doToggle(u) });
  };
  const resetPw = (u) => {
    const p = window.prompt(`New password for ${u.user} (at least 8 characters, not the user ID).\nTheir current password will stop working, and they must choose their own password at the next sign-in.`);
    if (!p) return;
    act(async () => { await api(`/api/users/${encodeURIComponent(u.user)}/reset-password`, { method: "POST", body: { password: p } }); setMsg(`Password reset for ${u.user}.`); });
  };
  const assign = (u) => {
    const g = window.prompt(`Move ${u.user} to user group (blank = keep ${u.user_group}):`, u.user_group);
    if (g === null) return;
    act(async () => { await api(`/api/users/${encodeURIComponent(u.user)}/assign`, { method: "POST", body: { user_group: g } }); setMsg(`${u.user} reassigned.`); });
  };
  const setLimit = (g) => {
    const v = window.prompt(`Max agents for group ${g.user_group} (currently ${g.max_agents ?? "unlimited"}):`, g.max_agents ?? "");
    if (v === null || v === "") return;
    act(async () => { await api("/api/owner/agent-limits", { method: "PUT", body: { user_group: g.user_group, max_agents: Number(v) } }); setMsg(`Limit set for ${g.user_group}.`); });
  };

  return (
    <div>
      <h1 className="page-title">Users</h1>
      <ChangeNote />
      {ask && <ConfirmModal title={ask.title} message={ask.message} confirmLabel={ask.label}
        onCancel={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); a.run(); }} />}
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}

      <div className="card">
        <h2 className="sub">Add agent</h2>
        <div className="filters">
          <div><label>Username</label><input value={form.user} onChange={(e) => setForm({ ...form, user: e.target.value })} /></div>
          <div><label>Password</label><input value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></div>
          <div><label>Full name</label><input value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></div>
          <div><label>Email</label><input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></div>
          <div><label>Mobile</label><input value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} /></div>
          {isOwner && <div><label>Level (1-7)</label><input type="number" min="1" max="7" value={form.user_level} onChange={(e) => setForm({ ...form, user_level: e.target.value })} /></div>}
          {isOwner && <div><label>User group</label>
            <select value={form.user_group} onChange={(e) => setForm({ ...form, user_group: e.target.value })}>
              <option value="">— choose —</option>
              {groups.map((g) => <option key={g.user_group} value={g.user_group}>{g.user_group}{g.group_name ? ` (${g.group_name})` : ""}</option>)}
            </select></div>}
        </div>
        <button className="btn-primary inline" disabled={busy || !form.user || !form.password || !form.full_name || (isOwner && !form.user_group)} onClick={addAgent}>
          {busy ? "Saving…" : "Add agent"}
        </button>
        {!isOwner && <div className="muted" style={{ marginTop: 8 }}>New agents join your group ({auth.user_group || "—"}) as level 1.</div>}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">Agents</h2>
          <DownloadBtn filename="users.csv" rows={users || []}
            columns={[{ key: "user", label: "User" }, { key: "full_name", label: "Name" },
              { key: "email", label: "Email" }, { key: "mobile_number", label: "Mobile" },
              { key: "user_level", label: "Level" }, { key: "user_group", label: "Group" },
              { key: "last_login", label: "Last login" }, { key: "last_ip", label: "Last IP" },
              { key: "active", label: "Active" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>User</th><th>Name</th><th>Email</th><th>Mobile</th><th>Level</th><th>Group</th><th>Last login</th><th>Active</th><th>Actions</th></tr></thead>
            <tbody>
              {users && users.map((u) => (
                <tr key={u.user}>
                  <td>{u.user}</td><td>{u.full_name}</td>
                  <td className="muted">{u.email || "—"}</td>
                  <td className="muted">{u.mobile_number || "—"}</td>
                  <td className="num">{u.user_level}</td>
                  <td className="muted">{u.user_group}</td>
                  <td className="muted">{u.last_login ? <span title={u.last_ip ? `from ${u.last_ip}` : ""}>{u.last_login}</span> : "—"}</td>
                  <td><span className={`badge ${u.active === "Y" ? "on" : "off"}`}>{u.active === "Y" ? "active" : "disabled"}</span></td>
                  <td className="actions">
                    {u.user === auth.user ? <span className="muted">This is you</span> : (<>
                    <button className="btn-ghost" disabled={busy} onClick={() => toggleActive(u)}>{u.active === "Y" ? "Disable" : "Enable"}</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => resetPw(u)}>Reset pw</button>
                    </>)}
                    {isOwner && <button className="btn-ghost" disabled={busy} onClick={() => assign(u)}>Assign</button>}
                  </td>
                </tr>
              ))}
              {users && users.length === 0 && <tr><td colSpan={9} className="muted">No users.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      {isOwner && limits && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">Agent limits per group</h2>
          <div className="table-scroll">
            <table className="mini">
              <thead><tr><th>Group</th><th className="num">Current</th><th className="num">Max</th><th></th></tr></thead>
              <tbody>
                {limits.map((g) => (
                  <tr key={g.user_group}>
                    <td>{g.user_group} <span className="muted">{g.group_name}</span></td>
                    <td className="num">{g.current_agents}</td>
                    <td className="num">{g.max_agents ?? "∞"}</td>
                    <td><button className="btn-ghost" disabled={busy} onClick={() => setLimit(g)}>Set limit</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

function Owner({ onLogout }) {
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
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}

      <div className="card">
        <h2 className="sub">Campaign controls</h2>
        <div className="muted" style={{ marginBottom: 8 }}>Lock a campaign so clients can't toggle it, and set the dial-level range clients may use.</div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Campaign</th><th>Dial lvl</th><th>Locked</th><th>Client dial range</th><th></th></tr></thead>
            <tbody>
              {camps && camps.map((c) => (
                <tr key={c.campaign_id}>
                  <td>{c.campaign_name} <span className="muted">({c.campaign_id})</span></td>
                  <td className="num">{c.auto_dial_level}</td>
                  <td>{c.locked ? "🔒 yes" : "no"}</td>
                  <td>{c.dial_min != null ? `${c.dial_min} – ${c.dial_max}` : <span className="muted">disabled</span>}</td>
                  <td className="actions">
                    <button className="btn-ghost" disabled={busy} onClick={() => toggleLock(c)}>{c.locked ? "Unlock" : "Lock"}</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => setLimits(c)}>Dial range</button>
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

function ChangeNote() {
  return <div className="muted change-note">ℹ Changes apply within 30 seconds.</div>;
}

function Dnc({ auth, onLogout }) {
  const isOwner = auth.role === "owner";
  const [scope, setScope] = useState(isOwner ? "global" : "campaign");
  const [campaigns, setCampaigns] = useState([]);
  const [campaignId, setCampaignId] = useState("");
  const [data, setData] = useState(null);
  const [q, setQ] = useState("");
  const [phone, setPhone] = useState("");
  const [file, setFile] = useState(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/campaigns").then((c) => {
      setCampaigns(c);
      if (c && c[0]) setCampaignId((id) => id || String(c[0].campaign_id));
    }).catch(() => {});
  }, []);

  const load = useCallback(async () => {
    if (scope === "campaign" && !campaignId) { setData(null); return; }
    setBusy(true); setErr("");
    try {
      const qs = new URLSearchParams({ scope });
      if (scope === "campaign") qs.set("campaign_id", campaignId);
      if (q.trim()) qs.set("q", q.trim());
      setData(await api(`/api/dnc?${qs.toString()}`));
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  }, [scope, campaignId, q, onLogout]);
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [scope, campaignId]);

  const act = async (fn) => {
    setBusy(true); setErr(""); setMsg("");
    try { await fn(); await load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const [askDnc, setAskDnc] = useState(false);
  const doAdd = () => act(async () => {
    await api("/api/dnc", { method: "POST", body: { scope, campaign_id: campaignId, phone } });
    setMsg(`Added ${phone} to the Do Not Call list.`); setPhone("");
  });
  const add = () => {
    if (!phone.trim()) { setErr("Enter a phone number."); return; }
    setAskDnc(true);
  };
  const remove = (p) => act(async () => {
    await api("/api/dnc/remove", { method: "POST", body: { scope, campaign_id: campaignId, phone: p } });
    setMsg(`Removed ${p} from DNC.`);
  });
  const upload = () => act(async () => {
    if (!file) throw new Error("Choose a CSV file first.");
    const fd = new FormData();
    fd.append("file", file); fd.append("scope", scope); fd.append("campaign_id", campaignId);
    const r = await apiForm("/api/dnc/upload", fd);
    setMsg(`Uploaded: ${r.added} added, ${r.skipped_or_duplicate} skipped/duplicate.`); setFile(null);
  });

  return (
    <div>
      {askDnc && <ConfirmModal title="Add to Do Not Call?"
        message={`${phone} will not be called again${scope === "global" ? " on any campaign" : " on this campaign"}. You can remove it later.`}
        confirmLabel="Add to Do Not Call" onCancel={() => setAskDnc(false)}
        onConfirm={() => { setAskDnc(false); doAdd(); }} />}
      <h1 className="page-title">Do-Not-Call</h1>
      <ChangeNote />
      <div className="card">
        <div className="filters">
          {isOwner && (
            <div><label>List</label>
              <select value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="global">Global DNC (all campaigns)</option>
                <option value="campaign">Campaign DNC</option>
              </select></div>
          )}
          {scope === "campaign" && (
            <div><label>Campaign</label>
              <select value={campaignId} onChange={(e) => setCampaignId(e.target.value)}>
                <option value="">— select —</option>
                {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
              </select></div>
          )}
          <div><label>Search</label>
            <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load()} placeholder="number starts with…" /></div>
        </div>
        <button className="btn-ghost inline" disabled={busy} onClick={load}>Search</button>
        {err && <div className="error">{err}</div>}
        {msg && <div className="ok-msg">{msg}</div>}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Add / upload numbers</h2>
        <div className="filters">
          <div><label>Phone number</label><input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="7-15 digits" /></div>
          <div style={{ alignSelf: "end" }}><button className="btn-primary" disabled={busy} onClick={add}>Add number</button></div>
        </div>
        <div style={{ marginTop: 10 }}>
          <label>Upload CSV (phone numbers)</label>
          <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files[0] || null)} />
          <button className="btn-ghost inline" disabled={busy || !file} onClick={upload} style={{ marginLeft: 8 }}>Upload</button>
        </div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">On the DNC list {data ? `(${data.count})` : ""}</h2>
          <DownloadBtn filename="dnc.csv" rows={(data && data.rows) || []}
            columns={[{ key: "phone_number", label: "Phone" }, { key: "campaign_id", label: "Campaign" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Phone</th>{scope === "campaign" && <th>Campaign</th>}<th></th></tr></thead>
            <tbody>
              {data && data.rows.map((r, i) => (
                <tr key={i}>
                  <td>{r.phone_number}</td>
                  {scope === "campaign" && <td className="muted">{r.campaign_id}</td>}
                  <td><button className="btn-ghost" disabled={busy} onClick={() => remove(r.phone_number)}>Remove</button></td>
                </tr>
              ))}
              {data && data.rows.length === 0 && <tr><td colSpan={scope === "campaign" ? 3 : 2} className="muted">No numbers on this DNC list.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function RemoteAgents({ onLogout }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api("/api/remote_agents").then(setData)
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);

  const maxCalls = data
    ? Math.max(1, ...data.agents.flatMap((a) => a.chart.map((d) => d.calls)))
    : 1;

  return (
    <div>
      <h1 className="page-title">Remote agents</h1>
      <div className="muted" style={{ marginBottom: 10 }}>Read-only. Bots that dial automatically. The 7-day chart shows calls on each bot's campaign.</div>
      {err && <div className="error">{err}</div>}
      <div className="card">
        <div className="row-between">
          <h2 className="sub">Agents</h2>
          <DownloadBtn filename="remote_agents.csv"
            rows={(data ? data.agents : []).map((a) => ({
              user: a.user, lines: a.lines, status: a.status,
              campaign_id: a.campaign_id, in_groups: a.in_groups,
              calls_7d: a.chart.reduce((s, d) => s + d.calls, 0) }))}
            columns={[{ key: "user", label: "Agent" }, { key: "lines", label: "Lines" },
              { key: "status", label: "Status" }, { key: "campaign_id", label: "Campaign" },
              { key: "in_groups", label: "In-groups" }, { key: "calls_7d", label: "Calls (7d)" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr>
              <th>Agent</th><th className="num">Lines</th><th>Status</th><th>Campaign</th><th>In-groups</th><th>Last 7 days</th>
            </tr></thead>
            <tbody>
              {data && data.agents.map((a) => (
                <tr key={a.user}>
                  <td>{a.user}</td>
                  <td className="num">{a.lines}</td>
                  <td><span className={`badge ${String(a.status).toUpperCase().startsWith("ACTIVE") ? "on" : "off"}`}>{a.status || "—"}</span></td>
                  <td className="muted">{a.campaign_name} ({a.campaign_id})</td>
                  <td className="muted">{a.in_groups || "—"}</td>
                  <td>
                    <div className="spark" title={a.chart.map((d) => `${d.date}: ${d.calls}`).join("\n")}>
                      {a.chart.map((d) => (
                        <span key={d.date} className="spark-bar"
                          style={{ height: `${Math.max(2, (d.calls / maxCalls) * 28)}px` }} />
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
              {data && data.agents.length === 0 && <tr><td colSpan={6} className="muted">No remote agents on your campaigns.</td></tr>}
              {!data && !err && <tr><td colSpan={6} className="muted">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Shell({ auth, onLogout }) {
  const [view, setView] = useState("campaigns");
  const [menuOpen, setMenuOpen] = useState(false);
  const nav = [
    { key: "campaigns", label: "Campaigns" },
    { key: "realtime", label: "Real-time" },
    { key: "calls", label: "Calls" },
    { key: "leads", label: "Leads" },
    { key: "dnc", label: "DNC" },
    { key: "remote", label: "Remote agents" },
    { key: "reports", label: "Reports" },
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
        {view === "campaigns" && <Campaigns auth={auth} onLogout={onLogout} />}
        {view === "realtime" && <Realtime auth={auth} onLogout={onLogout} />}
        {view === "calls" && <Calls onLogout={onLogout} />}
        {view === "leads" && <Leads onLogout={onLogout} />}
        {view === "dnc" && <Dnc auth={auth} onLogout={onLogout} />}
        {view === "remote" && <RemoteAgents onLogout={onLogout} />}
        {view === "reports" && <Reports onLogout={onLogout} />}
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
