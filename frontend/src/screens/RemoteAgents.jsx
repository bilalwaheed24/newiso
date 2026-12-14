import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { DownloadBtn, ConfirmModal, Switch } from "../components/common";

export function RemoteAgents({ onLogout }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(null);
  const load = useCallback(() => {
    api("/api/remote_agents").then(setData)
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);
  useEffect(() => { load(); }, [load]);
  const act = async (a, path, body, ok) => {
    setBusy(a.id); setErr(""); setMsg("");
    try { const r = await api(`/api/remote_agents/${a.id}/${path}`, { method: "POST", body }); setMsg(`${a.user}: ${ok} ${r.note || ""}`); load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(null); }
  };
  const flip = (a) => (a.status === "ACTIVE" ? setAsk(a) : act(a, "status", { active: true }, "turned on."));
  const setLines = (a) => {
    const v = window.prompt(`Lines for ${a.user} (how many calls it handles at once):`, a.lines);
    if (v === null || v === "") return;
    act(a, "lines", { lines: Number(v) }, `lines set to ${v}.`);
  };

  const maxCalls = data
    ? Math.max(1, ...data.agents.flatMap((a) => a.chart.map((d) => d.calls)))
    : 1;

  return (
    <div>
      <h1 className="page-title">Remote agents</h1>
      <div className="muted" style={{ marginBottom: 10 }}>Bots that take calls automatically. You can turn your bots on or off and change their lines{data && data.max_bot_lines != null ? ` (up to ${data.max_bot_lines} lines in total)` : ""}. The 7-day chart shows calls on each bot's campaign.</div>
      {data && data.note && <div className="muted help">{data.note}</div>}
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {ask && <ConfirmModal title={`Turn off ${ask.user}?`} message="This bot stops taking calls until you turn it on again."
        confirmLabel="Turn off" onCancel={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); act(a, "status", { active: false }, "turned off."); }} />}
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
              <th>Agent</th><th className="num">Lines</th><th>Status</th><th>Campaign</th><th>In-groups</th><th>Last 7 days</th><th>On / Off</th>
            </tr></thead>
            <tbody>
              {data && data.agents.map((a) => (
                <tr key={a.id || a.user}>
                  <td>{a.user}</td>
                  <td className="num">{data.can_change ? <button className="btn-ghost link" disabled={busy === a.id} onClick={() => setLines(a)}>{a.lines} ✎</button> : a.lines}</td>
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
                  <td>{data.can_change ? <Switch on={a.status === "ACTIVE"} busy={busy === a.id} onChange={() => flip(a)} label={`Turn ${a.user} ${a.status === "ACTIVE" ? "off" : "on"}`} /> : <span className="muted">—</span>}</td>
                </tr>
              ))}
              {data && data.agents.length === 0 && <tr><td colSpan={7} className="muted">No bots on your campaigns. Ask your account manager to add one.</td></tr>}
              {!data && !err && <tr><td colSpan={7} className="muted">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
