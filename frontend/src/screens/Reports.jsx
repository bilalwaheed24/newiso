import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { fmtDuration, DownloadBtn } from "../components/common";

export function Reports({ onLogout }) {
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
