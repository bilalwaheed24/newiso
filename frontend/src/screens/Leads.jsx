import React, { useState, useEffect, useCallback } from "react";
import { api, apiForm } from "../api";
import { ConfirmModal, ListSwitch, DownloadBtn, ChangeNote, useApplyStatus, fmtTs } from "../components/common";

// ---- B2: edit one lead (name, phone, status) ----
export function LeadEdit({ lead, onSaved, onCancel, onLogout }) {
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

export function LeadSearch({ onLogout }) {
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
                        : history[r.lead_id].length === 0 ? <span className="muted">No calls yet. Calls show here once a campaign is on and agents are working.</span>
                        : (
                          <table className="mini"><thead><tr>
                            <th>When</th><th>Type</th><th>Campaign</th><th>Outcome</th><th className="num">Sec</th><th>Agent</th>
                          </tr></thead><tbody>
                            {history[r.lead_id].map((h, i) => (
                              <tr key={i}>
                                <td>{fmtTs(h.call_date)}</td>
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

export function AddLead({ lists, onLogout, onAdded }) {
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

function NewList({ onLogout, onCreated, isOwner }) {
  const [camps, setCamps] = useState([]);
  const [f, setF] = useState({ campaign_id: "", list_name: "", list_description: "", list_id: "" });
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("/api/campaigns").then((cs) => { setCamps(cs); if (cs.length) setF((x) => ({ ...x, campaign_id: cs[0].campaign_id })); })
      .catch((e) => { if (e.status === 401) onLogout(); });
  }, [onLogout]);
  const create = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const body = { campaign_id: f.campaign_id, list_name: f.list_name, list_description: f.list_description };
      if (isOwner) body.list_id = Number(f.list_id);
      const r = await api("/api/lists", { method: "POST", body });
      setMsg(`List ${r.list_id} "${r.list_name}" created. It is off until you turn it on, so upload leads first.`);
      setF((x) => ({ ...x, list_name: "", list_description: "", list_id: "" }));
      onCreated && onCreated();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  if (camps.length === 0) return null;
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h2 className="sub">New list</h2>
      <p className="muted help">A list holds the leads for one campaign. {isOwner ? "" : "The list number is given automatically."}</p>
      <div className="filters">
        <div><label>Campaign</label>
          <select value={f.campaign_id} onChange={(e) => setF({ ...f, campaign_id: e.target.value })}>
            {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}
          </select></div>
        {isOwner && <div><label>List number</label><input type="number" min="1000" value={f.list_id} onChange={(e) => setF({ ...f, list_id: e.target.value })} /></div>}
        <div><label>List name</label><input maxLength={30} value={f.list_name} onChange={(e) => setF({ ...f, list_name: e.target.value })} placeholder="December leads" /></div>
        <div style={{ flex: 1 }}><label>Description (optional)</label><input maxLength={255} value={f.list_description} onChange={(e) => setF({ ...f, list_description: e.target.value })} /></div>
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <button className="btn-primary inline" disabled={busy || !f.campaign_id || f.list_name.trim().length < 2 || (isOwner && !f.list_id)} onClick={create}>Create list</button>
    </div>
  );
}

export function Leads({ onLogout, auth }) {
  const [lists, setLists] = useState(null);
  const [askReset, setAskReset] = useState(null);
  const [askArch, setAskArch] = useState(null);
  const [verify, applyNode] = useApplyStatus();
  const isOwner = auth && auth.role === "owner";
  const [camps, setCamps] = useState([]);
  const [askMove, setAskMove] = useState(null);   // {l, campaign_id}
  useEffect(() => { if (isOwner) api("/api/campaigns").then(setCamps).catch(() => {}); }, [isOwner]);
  const doMove = async () => {
    const { l, campaign_id } = askMove; setAskMove(null); setErr(""); setResetMsg("");
    try {
      await api(`/api/owner/lists/${l.list_id}/campaign`, { method: "POST", body: { campaign_id } });
      setResetMsg(`List ${l.list_id} now belongs to campaign ${campaign_id} (still off).`); loadLists();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const copyList = async (l) => {
    const name = window.prompt(`Name for the copy of ${l.list_name}:`, `${l.list_name} copy`.slice(0, 30));
    if (!name) return;
    setErr(""); setResetMsg("");
    try { const r = await api(`/api/lists/${l.list_id}/copy`, { method: "POST", body: { list_name: name } }); setResetMsg(`List ${r.list_id} "${r.list_name}" created. ${r.note}`); loadLists(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const doArchive = async (l) => {
    setErr(""); setResetMsg("");
    try {
      await api("/api/archive", { method: "POST", body: { kind: "list", item_id: String(l.list_id) } });
      setResetMsg(`List ${l.list_name} archived. Its leads are kept.`); loadLists();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const [resetMsg, setResetMsg] = useState("");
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

  const doReset = async (l) => {
    setErr(""); setResetMsg("");
    try {
      const r = await api(`/api/lists/${l.list_id}/reset`, { method: "POST" });
      setResetMsg(`${l.list_name}: ${r.leads_reset} leads will be called again.`);
      loadLists();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };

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
      {resetMsg && <div className="ok-msg">{resetMsg}</div>}
      {applyNode}
      {askMove && <ConfirmModal title={`Move list ${askMove.l.list_id} to campaign ${askMove.campaign_id}?`}
        message="The list and its leads then belong to that campaign (and its client). The list stays off until it is turned on."
        confirmLabel="Move list" onCancel={() => setAskMove(null)} onConfirm={doMove} />}
      {askArch && <ConfirmModal title={`Archive list "${askArch.list_name}"?`}
        message={isOwner ? "The list is turned off and hidden from the client. Its leads are kept. You can restore it in Owner area → Archived."
          : "The list is turned off and hidden. Its leads are kept and stay in your reports. Only your account manager can bring it back."}
        confirmLabel="Archive" onCancel={() => setAskArch(null)} onConfirm={() => { const l = askArch; setAskArch(null); doArchive(l); }} />}
      {askReset && <ConfirmModal title={`Call every lead in "${askReset.list_name}" again?`}
        message="Every lead in this list can be called again, also the ones already called today. Lead outcomes (status) stay as they are; only the 'called since last reset' mark is cleared, so the hopper picks them up again. You can do this once a day per list."
        confirmLabel="Reset list" onCancel={() => setAskReset(null)}
        onConfirm={() => { const l = askReset; setAskReset(null); doReset(l); }} />}

      <div className="card">
        <div className="row-between">
          <h2 className="sub">Your lists</h2>
          <DownloadBtn filename="lists.csv" rows={lists || []}
            columns={[{ key: "list_id", label: "List ID" }, { key: "list_name", label: "List name" },
              { key: "campaign_id", label: "Campaign" }, { key: "active", label: "On (Y/N)" },
              { key: "total_leads", label: "Total" }, { key: "new_leads", label: "New" },
              { key: "last_call_date", label: "Last call" }]} />
        </div>
        {lists === null ? <div className="muted">Loading lists…</div> : (
          <div className="table-scroll">
            <table className="mini">
              <thead><tr>
                <th>List</th><th>Campaign</th><th>On / Off</th>
                <th className="num">Total</th><th className="num">New</th><th>Last call</th><th></th>
              </tr></thead>
              <tbody>
                {lists.map((l) => (
                  <tr key={l.list_id}>
                    <td>{l.list_id} · {l.list_name}
                      {l.warning && !l.campaign_missing && <div className="muted hint" title="The hopper is the queue of leads ready to dial for this campaign.">ⓘ {l.warning}</div>}</td>
                    <td className={l.campaign_missing ? "warn" : "muted"}>
                      {l.campaign_missing
                        ? <span title={`Campaign ${l.campaign_id} does not exist any more, so nobody can dial this list and clients never see it. Move it to a real campaign or archive it.`}>⚠ {l.campaign_id} (campaign missing)</span>
                        : <span>{l.campaign_name} ({l.campaign_id})</span>}</td>
                    <td><ListSwitch list={l} onLogout={onLogout} onError={setErr} onVerify={verify}
                      onChanged={(id, next) => setLists((ls) => ls.map((x) => (x.list_id === id ? { ...x, active: next } : x)))} /></td>
                    <td className="num">{l.total_leads}</td>
                    <td className="num">{l.new_leads}</td>
                    <td className="muted">{l.last_call_date ? fmtTs(l.last_call_date) : "—"}</td>
                    <td className="actions">
                      <button type="button" className="btn-ghost" onClick={() => setAskReset(l)} title="Make every lead in this list callable again">Reset</button>
                      <button type="button" className="btn-ghost" onClick={() => copyList(l)} title="New list with the same settings, without leads">Copy</button>
                      <button type="button" className="btn-ghost" onClick={() => setAskArch(l)} title="Turn off and hide this list (leads are kept)">Archive</button>
                      {isOwner && l.campaign_missing && (
                        <select aria-label={`Move list ${l.list_id} to a campaign`} value="" disabled={l.active === "Y"}
                          title={l.active === "Y" ? "Turn the list off first" : "Move this list to a real campaign"}
                          onChange={(e) => e.target.value && setAskMove({ l, campaign_id: e.target.value })}>
                          <option value="">Move to…</option>
                          {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
                        </select>)}
                    </td>
                  </tr>
                ))}
                {lists.length === 0 && <tr><td colSpan={7} className="muted">No lists yet. Create one with New list below, then upload a CSV.</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <NewList onLogout={onLogout} onCreated={loadLists} isOwner={auth && auth.role === "owner"} />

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
            <span>list {selected.active === "Y" ? "on" : "off"}</span>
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
