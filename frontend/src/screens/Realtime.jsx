import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { fmtDuration, fmtMMSS, fmtTs, tzShort, useAuth } from "../components/common";

export const RT_COUNTERS = [
  ["logged_in", "logged in"], ["ready", "ready"], ["on_call", "on call"],
  ["paused", "paused"], ["wrapup", "wrap-up"], ["dead_call", "dead call"],
  ["calls_waiting", "calls waiting"],
];

export function Realtime({ auth, onLogout }) {
  const onGo = useAuth().go;
  const LS_KEY = `rt_filters_${auth.user}`;
  const isOwner = auth.role === "owner";
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [paused, setPaused] = useState(false);
  const [campaigns, setCampaigns] = useState([]);
  const [groups, setGroups] = useState([]);
  const [filters, setFilters] = useState(() => {
    try { return JSON.parse(localStorage.getItem(LS_KEY)) || {}; } catch { return {}; }
  });
  const [sort, setSort] = useState({ key: "full_name", dir: 1 });
  const [ago, setAgo] = useState(0);
  const lastRef = React.useRef(Date.now());

  useEffect(() => {
    api("/api/campaigns").then(setCampaigns).catch(() => {});
    if (isOwner) api("/api/user_groups").then(setGroups).catch(() => {});
  }, [isOwner]);

  useEffect(() => {
    try { localStorage.setItem(LS_KEY, JSON.stringify(filters)); } catch { /* ignore */ }
  }, [LS_KEY, filters]);

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams();
      if (filters.campaign) q.set("campaign", filters.campaign);
      if (filters.user_group) q.set("user_group", filters.user_group);
      setData(await api(`/api/realtime?${q.toString()}`));
      lastRef.current = Date.now(); setErr("");
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [filters, onLogout]);

  useEffect(() => {
    load();
    if (paused) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load, paused]);

  useEffect(() => {
    const t = setInterval(() => setAgo(Math.round((Date.now() - lastRef.current) / 1000)), 1000);
    return () => clearInterval(t);
  }, []);

  const setF = (k, v) => setFilters((o) => ({ ...o, [k]: v }));
  const onSort = (key) => setSort((s) => ({ key, dir: s.key === key ? -s.dir : 1 }));
  const [agentDetail, setAgentDetail] = useState(null);
  const openAgent = async (u) => {
    setAgentDetail({ user: u, loading: true });
    try {
      const d = await api(`/api/realtime/agent/${encodeURIComponent(u)}`);
      setAgentDetail({ ...d, loading: false });
    } catch (e) { if (e.status === 401) return onLogout(); setAgentDetail({ user: u, error: e.message }); }
  };

  const agents = React.useMemo(() => {
    let list = data?.agents || [];
    if (filters.queue) list = list; // queue filter applies to waiting list only
    const { key, dir } = sort;
    return [...list].sort((a, b) => {
      const av = a[key], bv = b[key];
      if (typeof av === "number") return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
  }, [data, sort, filters.queue]);

  const waiting = (data?.waiting || []).filter((w) => !filters.queue || w.queue === filters.queue);
  const queues = [...new Set((data?.waiting || []).map((w) => w.queue))];
  const sortArrow = (k) => sort.key === k ? (sort.dir > 0 ? " ▲" : " ▼") : "";

  return (
    <div>
      <div className="row-between">
        <h1 className="page-title">Real-time</h1>
        <div className="muted rt-head">
          {data && <>updated {ago}s ago · times in {data.tz} ({tzShort(data.tz)})</>}
          <button className="btn-ghost" onClick={load}>Refresh now</button>
          <button className="btn-ghost" onClick={() => setPaused((p) => !p)}>{paused ? "Resume" : "Pause"}</button>
        </div>
      </div>
      {err && <div className="error">{err}</div>}

      {data && data.alerts && data.alerts.length > 0 && (
        <div className="rt-alerts">
          {data.alerts.map((a, i) => (
            <div key={i} className={`rt-alert ${a.level}`}>⚠ {a.text}
              {a.fix && <div className="hint">How to fix: {a.fix} {a.go && onGo && <button className="btn-link" onClick={() => onGo(a.go)}>Open {a.go_label}</button>}</div>}</div>
          ))}
        </div>
      )}

      {/* filters */}
      <div className="card rt-filters">
        <div>
          <label>Campaign</label>
          <select value={filters.campaign || ""} onChange={(e) => setF("campaign", e.target.value)}>
            <option value="">All</option>
            {campaigns.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
          </select>
        </div>
        {isOwner && (
          <div>
            <label>User group</label>
            <select value={filters.user_group || ""} onChange={(e) => setF("user_group", e.target.value)}>
              <option value="">All</option>
              {groups.map((g) => <option key={g.user_group} value={g.user_group}>{g.user_group}</option>)}
            </select>
          </div>
        )}
        <div>
          <label>Queue</label>
          <select value={filters.queue || ""} onChange={(e) => setF("queue", e.target.value)}>
            <option value="">All</option>
            {queues.map((q) => <option key={q} value={q}>{q}</option>)}
          </select>
        </div>
      </div>

      {/* big counters */}
      <div className="rt-counters">
        {RT_COUNTERS.map(([k, label]) => {
          // dead call / calls waiting are red only when there is something to
          // worry about (> 0); at zero they read as neutral like the others.
          const alert = (k === "dead_call" || k === "calls_waiting")
            && data && data.counters[k] > 0;
          return (
            <div className="rt-counter card" key={k}>
              <div className={`rt-big ${alert ? "warn" : ""}`}>
                {data ? data.counters[k] : "—"}
              </div>
              <div className="muted">{label}</div>
            </div>
          );
        })}
      </div>

      {/* inbound service level */}
      {data && data.inbound && (
        <div className="card rt-sl" style={{ marginTop: 14 }}>
          <h2 className="sub">Inbound service level (today)</h2>
          <div className="result-grid">
            <div><div className={`big ${data.inbound.service_level_pct < 80 ? "off" : "on"}`}>{data.inbound.service_level_pct}%</div>
              <div className="muted">answered within {data.inbound.service_level_seconds}s</div></div>
            <div><div className="big">{fmtMMSS(data.inbound.avg_wait_secs)}</div><div className="muted">avg wait</div></div>
            <div><div className="big">{data.inbound.answered}</div><div className="muted">answered</div></div>
            <div><div className={`big ${data.inbound.abandoned > 0 ? "off" : ""}`}>{data.inbound.abandoned}</div><div className="muted">abandoned</div></div>
          </div>
        </div>
      )}

      {/* campaign health strip */}
      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Campaign health</h2>
        {data && data.campaigns.length === 0 && <div className="muted">No campaigns yet.</div>}
        {data && data.campaigns.map((c) => (
          <div className="strip-row" key={c.campaign_id}>
            <div className="strip-main">
              <span className={`badge ${c.active === "Y" ? "on" : "off"}`}>{c.active === "Y" ? "ON" : "OFF"}</span>
              <b>{c.campaign_name}</b> <span className="muted">({c.campaign_id})</span>
            </div>
            <div className="strip-stats muted">
              <span>dial <b>{c.dial_level}</b></span>
              <span>hopper <b>{c.hopper}</b></span>
              <span>dialable <b>{c.dialable}</b></span>
              <span>calls <b>{c.calls}</b></span>
              <span>answered <b>{c.answered}</b></span>
              <span>dropped <b className={c.dropped_pct > 3 ? "txt-red" : ""}>{c.dropped_pct}%</b></span>
              <span>agents <b>{c.agents_logged_in}</b></span>
            </div>
            {c.hours && (() => {
              const mx = Math.max(1, ...c.hours);
              return (
                <div className="spark strip-hours" title={"Calls by hour today\n" + c.hours.map((v, h) => `${h}:00 ${v}`).join("\n")}>
                  {c.hours.map((v, h) => (
                    <span key={h} className="spark-bar" style={{ height: `${Math.max(2, (v / mx) * 24)}px` }} />
                  ))}
                </div>
              );
            })()}
            {c.warnings.length > 0 && (
              <div className="strip-warn">{c.warnings.map((w, i) => <span key={i}>⚠ {w}</span>)}</div>
            )}
          </div>
        ))}
      </div>

      {/* calls waiting (hidden when empty) */}
      {waiting.length > 0 && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">Calls waiting ({waiting.length})</h2>
          <table className="mini">
            <thead><tr><th>Queue</th><th className="num">Waiting</th><th>Caller</th></tr></thead>
            <tbody>
              {waiting.map((w, i) => (
                <tr key={i}><td>{w.queue}</td><td className="num">{fmtMMSS(w.wait_secs)}</td><td>{w.caller}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* agent table */}
      <div className="card" style={{ marginTop: 14 }}>
        <h2 className="sub">Agents ({agents.length})</h2>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr>
              <th className="srt" onClick={() => onSort("full_name")}>Agent{sortArrow("full_name")}</th>
              <th className="srt" onClick={() => onSort("status_word")}>Status{sortArrow("status_word")}</th>
              <th className="srt num" onClick={() => onSort("secs_in_status")}>In status{sortArrow("secs_in_status")}</th>
              <th className="srt" onClick={() => onSort("campaign_id")}>Campaign{sortArrow("campaign_id")}</th>
              <th className="srt num" onClick={() => onSort("calls_today")}>Calls today{sortArrow("calls_today")}</th>
              <th className="srt num" onClick={() => onSort("inbound_today")}>Inbound today{sortArrow("inbound_today")}</th>
            </tr></thead>
            <tbody>
              {agents.map((ag) => (
                <tr key={ag.user}>
                  <td><button className="btn-ghost link" onClick={() => openAgent(ag.user)}>{ag.full_name}</button></td>
                  <td>
                    <span className={`rt-dot ${ag.color}`} /> {ag.status_word}
                    {ag.stuck && <span className="txt-red"> (stuck)</span>}
                    {ag.pause_code && <span className="muted"> · {ag.pause_name || ag.pause_code}</span>}
                  </td>
                  <td className="num">{fmtMMSS(ag.secs_in_status)}</td>
                  <td className="muted">{ag.campaign_id}</td>
                  <td className="num">{ag.calls_today}</td>
                  <td className="num">{ag.inbound_today}</td>
                </tr>
              ))}
              {agents.length === 0 && <tr><td colSpan={6} className="muted">No agents are signed in right now.</td></tr>}
            </tbody>
          </table>
        </div>
        {data && <div className="muted" style={{ marginTop: 8 }}>Red = stuck longer than {data.stuck_minutes} min (paused or dead call). Click an agent for details.</div>}
      </div>

      {agentDetail && (
        <div className="modal-overlay" onClick={() => setAgentDetail(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="row-between">
              <h2 className="sub">{agentDetail.full_name || agentDetail.user}</h2>
              <button className="btn-ghost" onClick={() => setAgentDetail(null)}>✕</button>
            </div>
            {agentDetail.loading && <div className="muted">Loading…</div>}
            {agentDetail.error && <div className="error">{agentDetail.error}</div>}
            {!agentDetail.loading && !agentDetail.error && (
              <>
                <div className="result-grid" style={{ marginTop: 6 }}>
                  <div><div className="big">{agentDetail.calls_today}</div><div className="muted">calls today</div></div>
                  <div><div className="big">{fmtDuration(agentDetail.talk_sec)}</div><div className="muted">talk time</div></div>
                  <div><div className="big">{fmtDuration(agentDetail.pause_sec)}</div><div className="muted">pause time</div></div>
                </div>
                <div className="muted" style={{ marginTop: 8 }}>
                  Campaign {agentDetail.campaign_id || "—"} · logged in {agentDetail.login_time ? fmtTs(agentDetail.login_time) : "—"}
                </div>
                <h2 className="sub" style={{ marginTop: 12 }}>Pause reasons today</h2>
                {(!agentDetail.pause_reasons || agentDetail.pause_reasons.length === 0)
                  ? <div className="muted">No pauses today.</div>
                  : (
                    <table className="mini"><thead><tr><th>Reason</th><th className="num">Time</th><th className="num">Times</th></tr></thead>
                      <tbody>{agentDetail.pause_reasons.map((p, i) => (
                        <tr key={i}><td>{p.name}</td><td className="num">{fmtDuration(p.pause_sec)}</td><td className="num">{p.count}</td></tr>
                      ))}</tbody></table>
                  )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
