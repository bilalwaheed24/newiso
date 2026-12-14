import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { DownloadBtn, fmtDuration } from "../components/common";

const today = () => new Date().toISOString().slice(0, 10);
const daysAgo = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);

export function AgentStats({ onLogout }) {
  const [camps, setCamps] = useState([]);
  const [f, setF] = useState({ campaign: "", date_from: daysAgo(6), date_to: today() });
  const [stats, setStats] = useState(null);
  const [sheet, setSheet] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/campaigns").then(setCamps).catch((e) => { if (e.status === 401) onLogout(); });
  }, [onLogout]);

  const load = useCallback(async () => {
    setBusy(true); setErr("");
    const q = `?campaign=${encodeURIComponent(f.campaign)}&date_from=${f.date_from}&date_to=${f.date_to}`;
    try {
      const [s, t] = await Promise.all([api(`/api/reports/agent-stats${q}`), api(`/api/reports/timesheet${q}`)]);
      setStats(s); setSheet(t);
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  }, [f, onLogout]);
  useEffect(() => { load(); /* eslint-disable-next-line */ }, []);

  const statRows = (stats ? stats.agents : []).map((a) => ({
    ...a, talk: fmtDuration(a.talk_sec), pause: fmtDuration(a.pause_sec), wait: fmtDuration(a.wait_sec),
    wrapup: fmtDuration(a.wrapup_sec), outcomes_text: a.outcomes.map((o) => `${o.status_name}: ${o.count}`).join(", "),
  }));
  const sheetRows = (sheet ? sheet.rows : []).map((r) => ({
    ...r, hours: (r.logged_in_sec / 3600).toFixed(2), talk: fmtDuration(r.talk_sec),
  }));

  return (
    <div>
      <h1 className="page-title">Agent stats</h1>
      <p className="muted help">How each agent spent their time: calls, talking, waiting for a call, pauses and wrap-up after calls.</p>
      <div className="card">
        <div className="filters">
          <div><label>From</label><input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></div>
          <div><label>To</label><input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></div>
          <div><label>Campaign</label>
            <select value={f.campaign} onChange={(e) => setF({ ...f, campaign: e.target.value })}>
              <option value="">All my campaigns</option>
              {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}
            </select></div>
        </div>
        <button className="btn-primary inline" disabled={busy} onClick={load}>{busy ? "Loading…" : "Show"}</button>
        {err && <div className="error">{err}</div>}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">Per agent</h2>
          <DownloadBtn filename={`agent-stats-${f.date_from}-${f.date_to}.csv`} rows={statRows}
            columns={[{ key: "user", label: "Agent" }, { key: "full_name", label: "Name" }, { key: "calls", label: "Calls" },
              { key: "talk", label: "Talk" }, { key: "wait", label: "Waiting" }, { key: "pause", label: "Paused" },
              { key: "wrapup", label: "Wrap-up" }, { key: "recordings", label: "Recordings" }, { key: "outcomes_text", label: "Outcomes" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Agent</th><th className="num">Calls</th><th className="num">Talk</th><th className="num">Waiting</th>
              <th className="num">Paused</th><th className="num">Wrap-up</th><th className="num">Recordings</th><th>Outcomes</th></tr></thead>
            <tbody>
              {statRows.map((a) => (
                <tr key={a.user}>
                  <td>{a.full_name} <span className="muted">({a.user})</span></td>
                  <td className="num">{a.calls}</td><td className="num">{a.talk}</td><td className="num">{a.wait}</td>
                  <td className="num">{a.pause}</td><td className="num">{a.wrapup}</td><td className="num">{a.recordings}</td>
                  <td className="muted">{a.outcomes_text || "—"}</td>
                </tr>
              ))}
              {stats && statRows.length === 0 && <tr><td colSpan={8} className="muted">No agent activity in these dates. Try a longer date range.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="muted help">Recordings can be played on the Calls screen.</div>
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">Time sheet</h2>
          <DownloadBtn filename={`timesheet-${f.date_from}-${f.date_to}.csv`} rows={sheetRows}
            columns={[{ key: "date", label: "Date" }, { key: "user", label: "Agent" }, { key: "first_login", label: "First sign-in" },
              { key: "last_logout", label: "Last sign-out" }, { key: "hours", label: "Hours signed in" }, { key: "talk", label: "Talk" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>Date</th><th>Agent</th><th>First sign-in</th><th>Last sign-out</th><th className="num">Hours signed in</th><th className="num">Talk</th></tr></thead>
            <tbody>
              {sheetRows.map((r) => (
                <tr key={`${r.date}-${r.user}`}>
                  <td>{r.date}</td><td>{r.user}</td><td>{r.first_login || "—"}</td><td>{r.last_logout || "—"}</td>
                  <td className="num">{r.hours}</td><td className="num">{r.talk}</td>
                </tr>
              ))}
              {sheet && sheetRows.length === 0 && <tr><td colSpan={6} className="muted">No sign-ins in these dates.</td></tr>}
            </tbody>
          </table>
        </div>
        {sheet && <div className="muted help">{sheet.note}</div>}
      </div>
    </div>
  );
}
