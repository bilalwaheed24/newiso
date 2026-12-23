import React, { useState, useEffect, useCallback } from "react";
import { api, apiForm } from "../api";
import { ConfirmModal, DownloadBtn, ChangeNote, useApplyStatus } from "../components/common";

export function Dnc({ auth, onLogout }) {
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

  const [verify, applyNode] = useApplyStatus();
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
    if (scope !== "global") verify(`DNC add ${phone}`, "dnc", campaignId, "1", { extra: phone });
  });
  const add = () => {
    if (!phone.trim()) { setErr("Enter a phone number."); return; }
    setAskDnc(true);
  };
  const remove = (p) => act(async () => {
    await api("/api/dnc/remove", { method: "POST", body: { scope, campaign_id: campaignId, phone: p } });
    setMsg(`Removed ${p} from DNC.`);
    if (scope !== "global") verify(`DNC remove ${p}`, "dnc", campaignId, "0", { extra: p });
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
      {applyNode}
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
