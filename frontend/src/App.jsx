import React, { useState, useEffect, useCallback } from "react";

// Auth lives in an httpOnly cookie set by the server; the browser sends it
// automatically (same origin). We never read the token in JS.
function api(path, { method = "GET", body } = {}) {
  return fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  }).then(handle);
}

function apiForm(path, formData) {
  return fetch(path, {
    method: "POST", credentials: "same-origin", body: formData,
  }).then(handle);
}

async function handle(r) {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(data.detail || `Error ${r.status}`);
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
        {err && <div className="error">{err}</div>}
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

function Campaigns({ onLogout }) {
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [savingId, setSavingId] = useState(null);
  const [confirm, setConfirm] = useState(null);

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

  return (
    <div>
      <h1 className="page-title">Campaigns</h1>
      <div className="card">
        {rows === null && <div className="muted">Loading…</div>}
        {err && <div className="error">{err}</div>}
        {rows && rows.length === 0 && <div className="muted">No campaigns found.</div>}
        {rows && rows.length > 0 && (
          <table>
            <thead><tr>
              <th>Campaign</th><th>ID</th><th>Status</th>
              <th className="num">Hopper</th><th style={{ textAlign: "right" }}>On / Off</th>
            </tr></thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.campaign_id}>
                  <td>{c.campaign_name}</td>
                  <td className="muted">{c.campaign_id}</td>
                  <td><span className={`badge ${c.active === "Y" ? "on" : "off"}`}>
                    {c.active === "Y" ? "Active" : "Inactive"}</span></td>
                  <td className="num">{c.hopper_count}</td>
                  <td style={{ textAlign: "right" }}>
                    <Switch on={c.active === "Y"} busy={savingId === c.campaign_id}
                      onChange={() => onSwitch(c)}
                      label={`Turn campaign ${c.campaign_name} ${c.active === "Y" ? "off" : "on"}`} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {confirm && (
        <ConfirmModal title="Turn campaign off?"
          message={`"${confirm.campaign_name}" (${confirm.campaign_id}) will stop dialing until you turn it back on.`}
          confirmLabel="Turn off" onCancel={() => setConfirm(null)}
          onConfirm={() => { const c = confirm; setConfirm(null); applyToggle(c, "N"); }} />
      )}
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

      <div className="card">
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

function Shell({ auth, onLogout }) {
  const [view, setView] = useState("campaigns");
  const [menuOpen, setMenuOpen] = useState(false);
  const nav = [
    { key: "campaigns", label: "Campaigns" },
    { key: "leads", label: "Leads" },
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
              {auth.role === "owner" ? "Owner" : "Client"}</span>}
          </div>
          <button className="btn-ghost" onClick={onLogout}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        <button className="menu-toggle" onClick={() => setMenuOpen((o) => !o)} aria-label="Menu">☰</button>
        {view === "campaigns" && <Campaigns onLogout={onLogout} />}
        {view === "leads" && <Leads onLogout={onLogout} />}
        <div className="muted foot">VICIdial Client Panel · v0.3</div>
      </main>
    </div>
  );
}

export default function App() {
  const [auth, setAuth] = useState(null);
  const [checking, setChecking] = useState(true);
  useEffect(() => {
    api("/api/me").then(setAuth).catch(() => setAuth(null)).finally(() => setChecking(false));
  }, []);
  const onLogout = useCallback(async () => {
    try { await api("/api/logout", { method: "POST" }); } catch { /* ignore */ }
    setAuth(null);
  }, []);
  if (checking) return <div className="login-wrap"><div className="muted">Loading…</div></div>;
  return auth ? <Shell auth={auth} onLogout={onLogout} /> : <Login onLogin={setAuth} />;
}
