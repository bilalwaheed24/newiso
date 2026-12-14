import React, { useState, useEffect } from "react";
import { api } from "../api";
import { DownloadBtn } from "../components/common";

export function RemoteAgents({ onLogout }) {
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
