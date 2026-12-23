import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { DownloadBtn, fmtTs } from "../components/common";

export function Recordings({ leadId, onLogout }) {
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
          <div className="muted">{fmtTs(r.start_time)} · {r.length_in_sec}s · {r.filename}</div>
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

export function Calls({ onLogout }) {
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
                    <td>{fmtTs(r.call_date)}</td>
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
