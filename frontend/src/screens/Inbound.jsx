import React, { useState, useEffect } from "react";
import { api } from "../api";
import { DownloadBtn } from "../components/common";

export function Inbound({ onLogout }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => api("/api/inbound").then(setD).catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
    load(); const t = setInterval(load, 15000); return () => clearInterval(t);
  }, [onLogout]);
  return (
    <div>
      <h1 className="page-title">Inbound</h1>
      <p className="muted help">Your inbound queues and the phone numbers customers call. Updated every 15 seconds.</p>
      {err && <div className="error">{err}</div>}
      {!d ? <div className="muted">Loading…</div> : (
        <>
          <div className="card">
            <h2 className="sub">Queues</h2>
            {d.queues.length === 0 ? <div className="muted">{d.note}</div> : (
              <div className="table-scroll"><table className="mini">
                <thead><tr><th>Queue</th><th>On</th><th>Opening hours</th><th>When closed</th><th className="num">Calls today</th><th className="num">Waiting now</th><th className="num">Agents now</th><th className="num">Bot lines</th></tr></thead>
                <tbody>{d.queues.map((q) => (
                  <tr key={q.group_id}><td>{q.name} <span className="muted">({q.group_id})</span></td>
                    <td><span className={`badge ${q.active === "Y" ? "on" : "off"}`}>{q.active === "Y" ? "on" : "off"}</span></td>
                    <td className="muted">{q.hours.map((h) => `${h.day.slice(0, 3)} ${h.text}`).join(", ") || "—"}</td>
                    <td>{q.after_hours || "—"}</td><td className="num">{q.calls_today}</td>
                    <td className="num">{q.waiting_now}</td><td className="num">{q.agents_now}</td><td className="num">{q.bot_lines}</td></tr>))}
                </tbody></table></div>)}
          </div>
          <div className="card" style={{ marginTop: 14 }}>
            <div className="row-between"><h2 className="sub">My phone numbers</h2>
              <DownloadBtn filename="phone-numbers.csv" rows={d.numbers} columns={[{ key: "number", label: "Number" }, { key: "description", label: "Description" }, { key: "queue", label: "Rings in queue" }, { key: "recorded", label: "Recorded" }]} /></div>
            {d.numbers.length === 0 ? <div className="muted">No phone numbers point to your queues yet.</div> : (
              <table className="mini"><thead><tr><th>Number</th><th>Description</th><th>Rings in queue</th><th>On</th><th>Recorded</th></tr></thead>
                <tbody>{d.numbers.map((n) => <tr key={n.number}><td>{n.number}</td><td className="muted">{n.description || "—"}</td><td>{n.queue}</td><td>{n.active === "Y" ? "yes" : "no"}</td><td>{n.recorded}</td></tr>)}</tbody></table>)}
            <div className="muted help">{d.note}</div>
          </div>
        </>
      )}
    </div>
  );
}
