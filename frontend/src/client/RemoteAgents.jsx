// Remote agents (AI bots): lines bar, table with Open, detail with −/+ lines and Turn on/off (confirm + "Saving…").
import React, { useState } from "react";
import { api } from "../api";
import { Pill, Chips, Search, useTable, TableFoot, useData, Head, Confirm, Tile, useSaving, num } from "./ui";

const FILTERS = [["all", "All", () => true], ["on", "Taking calls", (r) => r.state === "on"], ["idle", "Campaign off", (r) => r.state === "idle"], ["off", "Off", (r) => r.state === "off"]];

export function RemoteAgents() {
  const { data, err, load } = useData("/api/remote_agents/table", { every: 15000 });
  const [sel, setSel] = useState(null);
  const [draft, setDraft] = useState(null);
  const [ask, setAsk] = useState(null);
  const sv = useSaving(load);
  const rows = data ? data.remote_agents : null;
  const t = useTable(rows, { match: (r) => `${r.user} ${r.user_ids} ${r.campaign_name}`, filters: FILTERS });
  if (err) return <div className="cp-err" role="alert">{err}</div>;
  if (!data) return <div className="cp-muted">Loading…</div>;
  const max = data.max_lines;
  const used = data.lines_used;
  const d = rows.find((r) => r.id === sel);
  const lines = d ? (draft ?? d.lines) : 0;
  const free = max != null ? max - used : null;
  const toggle = (r) => {
    const on = r.status === "ACTIVE";
    setAsk({
      title: `${on ? "Turn off" : "Turn on"} remote agent ${r.user}?`, ok: on ? "Turn off" : "Turn on", tone: on ? "red" : "green",
      text: on ? `Its ${r.lines} lines stop taking new calls for ${r.campaign_name}.${r.busy ? ` The ${r.busy} call${r.busy > 1 ? "s" : ""} in progress finish first.` : ""}`
        : `It takes calls for ${r.campaign_name} on ${r.lines} lines.${max != null ? ` You will use ${used + r.lines} of your ${max} lines.` : ""}`,
      run: async () => {
        await api(`/api/remote_agents/${r.id}/status`, { method: "POST", body: { active: !on } });
        sv.run(`r${r.id}`, `${on ? "Turn off" : "Turn on"} remote agent ${r.user}`, "bot", String(r.id), `${on ? "INACTIVE" : "ACTIVE"}/${r.lines}`);
      },
    });
  };
  const saveLines = (r, n) => setAsk({
    title: `Change remote agent ${r.user} to ${n} lines?`, ok: "Save",
    text: n > r.lines ? `It can take ${n} calls at once.${max != null && r.status === "ACTIVE" ? ` You will use ${used - r.lines + n} of your ${max} lines.` : ""}`
      : `It will take ${n} calls at once. Calls in progress on the removed lines finish first.`,
    run: async () => {
      await api(`/api/remote_agents/${r.id}/lines`, { method: "POST", body: { lines: n } });
      setDraft(null);
      sv.run(`r${r.id}`, `Lines of remote agent ${r.user}`, "bot", String(r.id), `${r.status}/${n}`);
    },
  });
  const maxFor = (r) => (max == null ? 100 : r.status === "ACTIVE" ? max - used + r.lines : max);
  return (
    <>
      <Head title="Remote agents" sub="AI bots that take calls by themselves. Each remote agent has a few lines; every line is one call at a time." />
      <section className="cp-tiles three" aria-label="Lines">
        <Tile label="Lines on a call now" value={num(data.busy_now)} small={`of ${used}`} />
        <Tile label="Lines turned on" value={num(used)} small={max != null ? `of ${max} allowed` : ""} />
        <Tile label="Calls today" value={num(data.calls_today)} />
      </section>
      {data.note && <div className="cp-info">{data.note}</div>}
      {sv.notes}
      <div className="cp-rep">
        <section className="cp-card flush" style={{ flex: "999 1 480px", minWidth: 0 }}>
          <div className="cp-bar"><Chips items={t.chips} value={t.f} onChange={t.setF} /><Search value={t.q} onChange={t.setQ} placeholder="Search" id="ra-q" /></div>
          <div className="cp-scroll">
            <table className="cp-table">
              <thead><tr><th>Remote agent</th><th>Status</th><th>Lines now</th><th className="r">Calls today</th><th><span className="sr">Open</span></th></tr></thead>
              <tbody>
                {t.shown.map((r) => (
                  <tr key={r.id} style={r.id === sel ? { background: "#EFF4FF" } : undefined}>
                    <td><b>Remote agent {r.user}</b><div className="s">{r.campaign_name}</div></td>
                    <td>{sv.saving(`r${r.id}`) ? <Pill kind="saving">Saving…</Pill> : <Pill kind={r.state}>{r.state_words}</Pill>}</td>
                    <td><span aria-hidden="true">{Array.from({ length: Math.min(r.lines, 12) }, (_, j) => (
                      <i key={j} style={{ display: "inline-block", width: 9, height: 9, borderRadius: 3, marginRight: 3, background: r.status !== "ACTIVE" ? "#E5E7EB" : j < r.busy ? "#16A34A" : "#BFDBFE" }} />))}</span>
                      <div className="s">{r.status === "ACTIVE" ? `${r.busy} of ${r.lines} on a call` : `${r.lines} lines · off`}</div></td>
                    <td className="r">{num(r.calls_today)}</td>
                    <td className="r"><button type="button" className="cp-sm" onClick={() => { setSel(r.id); setDraft(null); }}>Open</button></td>
                  </tr>
                ))}
                {!t.shown.length && <tr><td colSpan={5} className="empty">{rows.length ? "No remote agent matches." : "You have no remote agents. Your account manager sets them up."}</td></tr>}
              </tbody>
            </table>
          </div>
          <TableFoot t={t} noun="remote agents" />
        </section>
        {d && (
          <section className="cp-card" style={{ flex: "1 1 300px", maxWidth: 420, display: "flex", flexDirection: "column", gap: 14 }} aria-label={`Remote agent ${d.user}`}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
              <div><h2 style={{ margin: 0 }}>Remote agent {d.user}</h2><div className="cp-muted">User IDs {d.user_ids} · {d.campaign_name}</div></div>
              <button type="button" className="cp-icon-btn" aria-label="Close" onClick={() => setSel(null)}>×</button>
            </div>
            <div className={`cp-status ${d.state === "on" ? "on" : ""}`} style={{ padding: 16 }}>
              <div><div style={{ fontWeight: 700, fontSize: 18 }}>{sv.saving(`r${d.id}`) ? "Saving…" : d.state_words}</div>
                <div className="cp-muted">{d.state === "on" ? `${d.busy} of ${d.lines} lines on a call` : d.state === "idle" ? "Waiting: its campaign is off" : "Not taking calls"}</div></div>
              {data.can_toggle && <button type="button" className={`cp-btn ${d.status === "ACTIVE" ? "red" : "green"}`} disabled={sv.saving(`r${d.id}`)} onClick={() => toggle(d)}>
                {d.status === "ACTIVE" ? "Turn off" : "Turn on"}</button>}
            </div>
            {data.can_change_lines ? (
              <div>
                <div className="cp-label" id="ra-lines-l">Number of lines</div>
                <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 8 }} role="group" aria-labelledby="ra-lines-l">
                  <button type="button" className="cp-icon-btn" aria-label="One line less" disabled={lines <= 1} onClick={() => setDraft(lines - 1)}>−</button>
                  <b style={{ fontSize: 22, minWidth: 32, textAlign: "center" }} aria-live="polite">{lines}</b>
                  <button type="button" className="cp-icon-btn" aria-label="One line more" disabled={lines >= maxFor(d)} onClick={() => setDraft(lines + 1)}>+</button>
                  <button type="button" className="cp-btn" disabled={lines === d.lines || sv.saving(`r${d.id}`)} onClick={() => saveLines(d, lines)}>Save {lines} lines</button>
                </div>
                <div className="cp-muted" style={{ marginTop: 6 }}>Now {d.lines} lines.{free != null ? ` You have ${free} free lines left of ${max}.` : ""}</div>
              </div>
            ) : <div className="cp-info">Your account manager sets the number of lines.</div>}
            <div>
              <div className="cp-label">Takes calls from</div>
              <div style={{ marginTop: 6 }}>{d.in_groups.length ? d.in_groups.join(", ") : d.campaign_name}</div>
              <div className="cp-muted">Inbound groups are set by your account manager.</div>
            </div>
            <Tile soft label="Calls today" value={num(d.calls_today)} />
          </section>
        )}
      </div>
      <Confirm ask={ask} onClose={() => setAsk(null)} />
    </>
  );
}
