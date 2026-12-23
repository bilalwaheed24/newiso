import React, { useState, useEffect, useCallback, useRef } from "react";
import { api } from "../api";
import { ConfirmModal, ChangeNote, Missing, useIsOwner } from "../components/common";

const SAMPLE = { first_name: "Sara", last_name: "Khan", phone_number: "5550100001", alt_phone: "", address1: "12 Main St",
  city: "Lahore", state: "PB", postal_code: "54000", email: "sara@example.com", vendor_lead_code: "V-1001",
  comments: "Asked for a call after 5pm", fullname: "Agent Name" };
const preview = (t) => (t || "").replace(/--A--([a-z_0-9]+)--B--/g, (m, f) => SAMPLE[f] ?? `[${f}]`);

export function Scripts({ onLogout }) {
  const isOwner = useIsOwner();
  const [data, setData] = useState(null);
  const [camps, setCamps] = useState([]);
  const [sel, setSel] = useState(null);
  const [form, setForm] = useState(null);
  const [ask, setAsk] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const ta = useRef(null);

  const load = useCallback(async () => {
    try { setData(await api("/api/scripts")); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout]);
  useEffect(() => { load(); api("/api/campaigns").then(setCamps).catch(() => {}); }, [load]);

  const open = async (s) => {
    setErr(""); setMsg("");
    try { const d = await api(`/api/scripts/${encodeURIComponent(s.script_id)}`); setSel(d); setForm({ script_name: d.script_name || "", script_comments: d.script_comments || "", script_text: d.script_text || "" }); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };
  const insertField = (f) => {
    const el = ta.current; const tag = `--A--${f}--B--`;
    if (!el) return setForm((x) => ({ ...x, script_text: x.script_text + tag }));
    const a = el.selectionStart, b = el.selectionEnd;
    setForm((x) => ({ ...x, script_text: x.script_text.slice(0, a) + tag + x.script_text.slice(b) }));
  };
  const act = async (fn, ok) => {
    setBusy(true); setErr(""); setMsg("");
    try { const r = await fn(); setMsg(typeof ok === "function" ? ok(r) : ok); await load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const save = () => act(async () => {
    const r = await api(`/api/scripts/${encodeURIComponent(sel.script_id)}`, { method: "PUT", body: form });
    if (r.script_text != null) setForm((x) => ({ ...x, script_text: r.script_text }));
    return r;
  }, (r) => (r.cleaned ? "Saved. Parts that could run code on the agent screen were removed." : "Script saved."));
  const copy = () => {
    const name = window.prompt(`Name for the copy of ${sel.script_name}:`, `${sel.script_name} copy`.slice(0, 50));
    if (!name) return;
    const cid = camps.length ? window.prompt(`Use the copy on which campaign? Type a campaign ID or leave blank.\n${camps.map((c) => c.campaign_id).join(", ")}`, "") : "";
    if (cid === null) return;
    act(() => api(`/api/scripts/${encodeURIComponent(sel.script_id)}/copy`, { method: "POST", body: { script_name: name, campaign_id: cid || null } }),
      (r) => `Copy ${r.script_id} created${r.assigned_to ? ` and used on ${r.assigned_to}` : ""}.`);
  };
  const assign = (cid) => act(() => api(`/api/campaigns/${encodeURIComponent(cid)}/script`, { method: "POST", body: { script_id: sel.script_id } }), `Campaign ${cid} now uses this script.`);
  const archive = () => setAsk({ title: `Archive script "${sel.script_name}"?`, message: isOwner ? "Agents stop seeing it. The script text is kept in VICIdial (inactive)." : "Agents stop seeing it. Your account manager can bring it back.",
    run: () => act(async () => { await api("/api/archive", { method: "POST", body: { kind: "script", item_id: sel.script_id } }); setSel(null); }, "Script archived.") });

  return (
    <div>
      <h1 className="page-title">Call scripts</h1>
      <ChangeNote />
      <p className="muted help">The script is the text agents read during a call. Lead details like the customer's name are filled in automatically.</p>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <div className="card">
        {!data ? <div className="muted">Loading…</div> : data.scripts.length === 0 ? <Missing client="No scripts yet. Ask your account manager for a first script, then copy and edit it here."
          owner="No scripts exist yet. Write one in VICIdial admin → Scripts, or give a client a copy with Owner area → Clients → Starter content." /> : (
          <div className="table-scroll"><table className="mini">
            <thead><tr><th>Script</th><th>Used by</th><th></th></tr></thead>
            <tbody>{data.scripts.map((s) => (
              <tr key={s.script_id}><td>{s.script_name} <span className="muted">({s.script_id})</span>{s.archived && <span className="badge off"> archived</span>}</td>
                <td className="muted">{s.used_by.join(", ") || "—"}{s.shared_with_others && " + other accounts"}</td>
                <td><button className="btn-ghost" onClick={() => open(s)}>{s.editable ? "Open" : "View"}</button></td></tr>))}
            </tbody>
          </table></div>
        )}
      </div>
      {sel && form && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">{sel.editable ? "Edit" : "View"} script {sel.script_id}</h2>
          {!sel.editable && <div className="muted help">This script is also used by another account, so you can only view it. Make a copy to change it.</div>}
          <div className="filters">
            <div><label>Name</label><input maxLength={50} disabled={!sel.editable} value={form.script_name} onChange={(e) => setForm({ ...form, script_name: e.target.value })} /></div>
            <div style={{ flex: 1 }}><label>Note</label><input maxLength={255} disabled={!sel.editable} value={form.script_comments} onChange={(e) => setForm({ ...form, script_comments: e.target.value })} /></div>
          </div>
          {sel.editable && <div className="field-btns"><span className="muted">Insert:</span> {(data.fields || []).map((f) => <button key={f} className="btn-ghost" onClick={() => insertField(f)}>{f.replace(/_/g, " ")}</button>)}</div>}
          <div className="script-split">
            <div><label>Script text</label><textarea ref={ta} rows={14} disabled={!sel.editable} value={form.script_text} onChange={(e) => setForm({ ...form, script_text: e.target.value })} /></div>
            <div><label>Preview (sample lead)</label><iframe title="preview" className="script-preview" sandbox="" srcDoc={preview(form.script_text)} /></div>
          </div>
          <div className="modal-actions">
            {sel.editable && <button className="btn-ghost" disabled={busy} onClick={archive}>Archive</button>}
            <button className="btn-ghost" disabled={busy} onClick={copy}>Make a copy</button>
            {sel.editable && camps.length > 0 && (
              <select onChange={(e) => { if (e.target.value) { assign(e.target.value); e.target.value = ""; } }} defaultValue="">
                <option value="">Use on campaign…</option>
                {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}
              </select>)}
            {sel.editable && <button className="btn-primary inline" disabled={busy} onClick={save}>Save script</button>}
          </div>
        </div>
      )}
      {ask && <ConfirmModal title={ask.title} message={ask.message} confirmLabel="Archive" onCancel={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); a.run(); }} />}
    </div>
  );
}
