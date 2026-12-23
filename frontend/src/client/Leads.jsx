// Leads: upload a CSV into a new list, and every list with on/off + call again.
import React, { useState, useRef } from "react";
import { api, apiForm } from "../api";
import { Pill, Chips, Search, useTable, TableFoot, useData, Head, Dialog, num, when } from "./ui";
import { useListActions } from "./Campaign";

const FILTERS = [
  ["all", "All", () => true],
  ["on", "On", (l) => l.active === "Y"],
  ["off", "Off", (l) => l.active !== "Y"],
  ["empty", "All called", (l) => l.total > 0 && l.leads_left === 0],
];

export function Leads({ campaign }) {
  const { data, err, load } = useData("/api/lists/table");
  const a = useListActions(load);
  const rows = data ? data.lists : null;
  const t = useTable(rows, { match: (l) => `${l.list_name} ${l.campaign_name} ${l.list_id}`, filters: FILTERS });
  if (err) return <div className="cp-err" role="alert">{err}</div>;
  if (!data) return <div className="cp-muted">Loading…</div>;
  return (
    <>
      <Head title="Leads" sub="The phone numbers your campaigns call. Upload a file, then turn the list on." />
      <Upload campaigns={data.campaigns} initial={campaign} onDone={load} />
      {a.sv.notes}
      <section className="cp-card flush">
        <div className="cp-bar"><Chips items={t.chips} value={t.f} onChange={t.setF} /><Search value={t.q} onChange={t.setQ} placeholder="Search" id="leads-q" /></div>
        <div className="cp-scroll">
          <table className="cp-table">
            <thead><tr><th>List</th><th>Campaign</th><th>Status</th><th className="r">Leads left</th><th className="r">Total</th><th>Last call</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>
              {t.shown.map((l) => {
                const k = `l${l.list_id}`;
                return (
                  <tr key={l.list_id}>
                    <td><b>{l.list_name}</b><div className="s">List {l.list_id}</div></td>
                    <td>{l.campaign_name}</td>
                    <td>{a.sv.saving(k) ? <Pill kind="saving">Saving…</Pill> : <Pill kind={l.active === "Y" ? "on" : "off"}>{l.active === "Y" ? "On" : "Off"}</Pill>}</td>
                    <td className="r" style={l.leads_left === 0 && l.total ? { color: "#B45309", fontWeight: 600 } : undefined}>{num(l.leads_left)}</td>
                    <td className="r">{num(l.total)}</td>
                    <td>{l.last_call ? when(l.last_call) : "Never"}</td>
                    <td className="r" style={{ whiteSpace: "nowrap" }}>
                      <button type="button" className={`cp-sm ${l.active === "Y" ? "danger" : ""}`} disabled={a.sv.saving(k)}
                        onClick={() => a.toggle({ ...l, list_name: `${l.list_name} (${l.campaign_name})` })}>{l.active === "Y" ? "Turn off" : "Turn on"}</button>
                      <button type="button" className="cp-sm" onClick={() => a.again(l)}>Call again</button>
                    </td>
                  </tr>
                );
              })}
              {!t.shown.length && <tr><td colSpan={7} className="empty">{rows.length ? "No list matches." : "You have no lists yet. Upload a file above to make one."}</td></tr>}
            </tbody>
          </table>
        </div>
        <TableFoot t={t} noun="lists" />
      </section>
      {a.dialog}
    </>
  );
}

function Upload({ campaigns, initial, onDone }) {
  const [file, setFile] = useState(null);
  const [camp, setCamp] = useState(initial || (campaigns[0] ? campaigns[0].campaign_id : ""));
  const [name, setName] = useState("");
  const [over, setOver] = useState(false);
  const [pv, setPv] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState(null);
  const inp = useRef(null);
  const pick = (f) => { setFile(f || null); setRes(null); setErr(""); if (f && !name) setName(f.name.replace(/\.[^.]+$/, "").slice(0, 30)); };
  const check = async () => {
    setBusy(true); setErr("");
    try {
      const fd = new FormData(); fd.append("file", file);
      const p = await apiForm("/api/leads/preview", fd);
      const phone = Object.entries(p.suggested_mapping).find(([, v]) => v === "phone_number");
      if (!phone) throw new Error("We could not find a phone number column in this file. Name it \"phone\" or \"phone_number\" and try again.");
      setPv(p);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const run = async () => {
    setBusy(true); setErr("");
    try {
      const l = await api("/api/lists", { method: "POST", body: { campaign_id: camp, list_name: name.trim() } });
      const fd = new FormData();
      fd.append("file", file); fd.append("list_id", String(l.list_id)); fd.append("mapping", JSON.stringify(pv.suggested_mapping));
      const r = await apiForm("/api/leads/import", fd);
      setRes({ ...r, list_name: l.list_name });
      setPv(null); setFile(null); setName(""); if (inp.current) inp.current.value = "";
      onDone();
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const cname = (campaigns.find((c) => c.campaign_id === camp) || {}).campaign_name || camp;
  const cols = pv ? Object.entries(pv.suggested_mapping) : [];
  return (
    <section className="cp-card">
      <h2>Add new leads</h2>
      <div className="cp-row">
        <label className={`cp-drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}>
          <input ref={inp} type="file" accept=".csv,text/csv" className="sr" onChange={(e) => pick(e.target.files[0])} />
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#1D4ED8" strokeWidth="2" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5" /><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" /></svg>
          <b>{file ? file.name : "Drop a CSV file here, or click to choose it"}</b>
          <span className="cp-muted">One phone number per row. Name and address are optional.</span>
        </label>
        <div style={{ flex: "1 1 240px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="cp-field"><label htmlFor="up-camp">Campaign</label>
            <select id="up-camp" value={camp} onChange={(e) => setCamp(e.target.value)}>
              {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}</select></div>
          <div className="cp-field"><label htmlFor="up-name">Name this list</label>
            <input id="up-name" value={name} maxLength={30} placeholder="e.g. January leads" onChange={(e) => setName(e.target.value)} /></div>
          <button type="button" className="cp-btn" disabled={!file || !camp || name.trim().length < 2 || busy} onClick={check}>{busy && !pv ? "Checking…" : "Upload and check"}</button>
        </div>
      </div>
      {err && <div className="cp-err" role="alert" style={{ marginTop: 12 }}>{err}</div>}
      {res && (
        <div className="cp-ok" role="status" style={{ marginTop: 12 }}>
          {num(res.added)} leads added to the new list {res.list_name} ({res.list_id}).{res.duplicates ? ` ${num(res.duplicates)} were already in the list.` : ""}{res.bad_rows ? ` ${num(res.bad_rows)} rows had no valid phone number and were skipped.` : ""} The list is OFF: turn it on below when you want it called.
        </div>
      )}
      {pv && (
        <Dialog title="Check your file" onClose={busy ? null : () => setPv(null)}>
          <h2>Add {num(pv.total_rows)} leads to {cname}?</h2>
          <p>We make a new list <b>{name.trim()}</b>, OFF, and put the leads in it. We read these columns:</p>
          <div className="cp-review">{cols.map(([h, f]) => <div key={h}><div>{h}</div><div>{f.replace(/_/g, " ")}</div></div>)}</div>
          {pv.headers.length > cols.length && <p className="cp-muted">Other columns are not used: {pv.headers.filter((h) => !pv.suggested_mapping[h]).join(", ")}.</p>}
          {err && <div className="cp-err" role="alert">{err}</div>}
          <div className="btns">
            <button type="button" className="cp-btn2" onClick={() => setPv(null)} disabled={busy}>Cancel</button>
            <button type="button" className="cp-btn" onClick={run} disabled={busy}>{busy ? "Uploading…" : "Add leads"}</button>
          </div>
        </Dialog>
      )}
    </section>
  );
}
