import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { ConfirmModal, ChangeNote, Missing, useIsOwner } from "../components/common";

const PAID = [
  { v: "NO", label: "Not paid" },
  { v: "YES", label: "Paid" },
  { v: "HALF", label: "Half paid" },
];
const paidLabel = (v) => (PAID.find((p) => p.v === v) || { label: v }).label;

export function PauseCodes({ onLogout }) {
  const isOwner = useIsOwner();
  const [camps, setCamps] = useState([]);
  const [campaign, setCampaign] = useState("");
  const [rows, setRows] = useState(null);
  const [form, setForm] = useState({ pause_code: "", pause_code_name: "", billable: "NO" });
  const [editing, setEditing] = useState(null);
  const [ask, setAsk] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/campaigns").then((cs) => { setCamps(cs); if (cs.length) setCampaign(cs[0].campaign_id); })
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);

  const load = useCallback(async () => {
    if (!campaign) return;
    setErr("");
    try { setRows(await api(`/api/pause-codes?campaign=${encodeURIComponent(campaign)}`)); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [campaign, onLogout]);
  useEffect(() => { load(); }, [load]);

  const act = async (fn, ok) => {
    setBusy(true); setErr(""); setMsg("");
    try { await fn(); setMsg(ok); await load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };
  const add = () => act(async () => {
    await api("/api/pause-codes", { method: "POST", body: { campaign_id: campaign, ...form } });
    setForm({ pause_code: "", pause_code_name: "", billable: "NO" });
  }, "Pause reason added.");
  const save = () => act(async () => {
    await api(`/api/pause-codes/${encodeURIComponent(campaign)}/${encodeURIComponent(editing.pause_code)}`,
      { method: "PUT", body: { campaign_id: campaign, pause_code_name: editing.pause_code_name, billable: editing.billable } });
    setEditing(null);
  }, "Pause reason saved.");
  const remove = (r) => setAsk({
    title: `Archive "${r.pause_code_name}"?`,
    message: "Agents will no longer see this reason when they pause. Past pauses keep their reason in reports." + (isOwner ? " You can add it again with the same code later." : " Your account manager can bring it back."),
    run: () => act(() => api(`/api/pause-codes/${encodeURIComponent(campaign)}/${encodeURIComponent(r.pause_code)}`, { method: "DELETE" }), "Pause reason archived."),
  });

  return (
    <div>
      <h1 className="page-title">Pause reasons</h1>
      <ChangeNote />
      <p className="muted help">When agents take a break they pick one of these reasons. Reports then show how long agents spent on each reason.</p>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      <div className="card">
        {camps.length === 0 ? <div className="muted">No campaigns yet.</div> : (
          <div className="filters">
            <div><label>Campaign</label>
              <select value={campaign} onChange={(e) => { setCampaign(e.target.value); setEditing(null); }}>
                {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
              </select>
            </div>
          </div>
        )}
        {rows && rows.length === 0 && <div className="muted">No pause reasons yet. Add the first one below, for example "Lunch" or "Training".</div>}
        {rows && rows.length > 0 && (
          <table className="mini">
            <thead><tr><th>Code</th><th>Reason</th><th>Paid time</th><th></th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.pause_code}>
                  <td className="muted">{r.pause_code}</td>
                  {editing && editing.pause_code === r.pause_code ? (
                    <>
                      <td><input maxLength={30} value={editing.pause_code_name} onChange={(e) => setEditing({ ...editing, pause_code_name: e.target.value })} /></td>
                      <td><select value={editing.billable} onChange={(e) => setEditing({ ...editing, billable: e.target.value })}>
                        {PAID.map((p) => <option key={p.v} value={p.v}>{p.label}</option>)}</select></td>
                      <td className="actions"><button className="btn-ghost" onClick={() => setEditing(null)}>Cancel</button>
                        <button className="btn-primary inline" disabled={busy} onClick={save}>Save</button></td>
                    </>
                  ) : (
                    <>
                      <td>{r.pause_code_name}</td>
                      <td>{paidLabel(r.billable)}</td>
                      <td className="actions"><button className="btn-ghost" disabled={busy} onClick={() => setEditing({ ...r })}>Edit</button>
                        <button className="btn-ghost" disabled={busy} onClick={() => remove(r)}>Archive</button></td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {campaign && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">Add a pause reason</h2>
          <div className="filters">
            <div><label>Short code (1-6 letters)</label><input maxLength={6} value={form.pause_code} onChange={(e) => setForm({ ...form, pause_code: e.target.value.toUpperCase() })} placeholder="LUNCH" /></div>
            <div style={{ flex: 1 }}><label>Reason agents will see</label><input maxLength={30} value={form.pause_code_name} onChange={(e) => setForm({ ...form, pause_code_name: e.target.value })} placeholder="Lunch break" /></div>
            <div><label>Paid time</label><select value={form.billable} onChange={(e) => setForm({ ...form, billable: e.target.value })}>
              {PAID.map((p) => <option key={p.v} value={p.v}>{p.label}</option>)}</select></div>
          </div>
          <button className="btn-primary inline" disabled={busy || !form.pause_code || !form.pause_code_name} onClick={add}>Add reason</button>
        </div>
      )}
      {ask && <ConfirmModal title={ask.title} message={ask.message} confirmLabel="Archive"
        onCancel={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); a.run(); }} />}
    </div>
  );
}
