// Reports: VICIdial's reports for the client's campaigns only. Campaign + dates filters, CSV, 25-row pages.
import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { Head, Search, Tile, Pager, useData, downloadFile, num } from "./ui";

const LIVE = new Set(["rt", "rtc"]);
const NO_DATES = new Set(["rt", "rtc", "lists", "search", "xl"]);
const ASKS_Q = new Set(["search", "rec"]);

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function Reports({ campaign: camp0, report: rep0 }) {
  const idx = useData("/api/client-reports");
  const home = useData("/api/home");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(rep0 || null);
  const [camp, setCamp] = useState(camp0 || "");
  const [from, setFrom] = useState(today());
  const [to, setTo] = useState(today());
  const [term, setTerm] = useState("");
  const [page, setPage] = useState(1);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const qs = useCallback((extra = "") => `campaign=${encodeURIComponent(camp)}&date_from=${from}&date_to=${to}&q=${encodeURIComponent(term)}${extra}`, [camp, from, to, term]);
  const run = useCallback(async (p = 1) => {
    if (!sel) return;
    setLoading(true); setErr("");
    try { setRes(await api(`/api/client-reports/${sel}?${qs(`&page=${p}`)}`)); setPage(p); } catch (e) { setErr(e.message); }
    setLoading(false);
  }, [sel, qs]);
  useEffect(() => { setRes(null); if (sel && !ASKS_Q.has(sel)) run(1); }, [sel, camp, from, to]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!sel || !LIVE.has(sel)) return undefined;
    const h = setInterval(() => run(page), 5000);
    return () => clearInterval(h);
  }, [sel, page, run]);
  if (idx.err) return <div className="cp-err" role="alert">{idx.err}</div>;
  if (!idx.data) return <div className="cp-muted">Loading…</div>;
  const all = idx.data.groups.flatMap((g) => g.reports.map((r) => ({ ...r, group: g.name })));
  const qq = q.trim().toLowerCase();
  const groups = idx.data.groups.map((g) => ({ ...g, reports: g.reports.filter((r) => !qq || `${r.name} ${r.desc}`.toLowerCase().includes(qq)) })).filter((g) => g.reports.length);
  const cur = all.find((r) => r.id === sel);
  const camps = home.data ? home.data.campaigns : [];
  const listPanel = (
    <div className={`cp-rep-list ${sel ? "cp-desk-only" : ""}`}>
      <Search value={q} onChange={setQ} placeholder="Search" id="rep-q" />
      {groups.map((g) => (
        <section key={g.name} className="cp-rep-group" aria-label={g.name}>
          <h2>{g.name}</h2>
          {g.reports.map((r) => (
            <button key={r.id} type="button" className={`cp-rep-item ${sel === r.id ? "on" : ""}`} aria-current={sel === r.id ? "true" : undefined}
              onClick={() => { setSel(r.id); setTerm(""); }}><div className="t">{r.name}</div><div className="d">{r.desc}</div></button>
          ))}
        </section>
      ))}
      {!groups.length && <div className="cp-muted">No report matches.</div>}
    </div>
  );
  return (
    <>
      <Head title="Reports" sub="The same reports as in VICIdial, for your campaigns only. Pick one to open it." />
      <div className="cp-rep">
        {listPanel}
        {cur ? (
          <div className="cp-rep-out">
            <div className="cp-crumb" style={{ marginBottom: 0 }}><button type="button" onClick={() => setSel(null)}>Reports</button> / {cur.group}</div>
            <div className="cp-head">
              <div><h2 className="cp-h1" style={{ fontSize: 24 }}>{cur.name}</h2><p className="cp-sub">{cur.desc}</p></div>
              {res && !res.unavailable && (
                <button type="button" className="cp-btn2" onClick={() => downloadFile(`/api/client-reports/${sel}?${qs("&format=csv")}`)}>Download CSV</button>
              )}
            </div>
            <section className="cp-card cp-row" aria-label="Filters" style={{ padding: 16 }}>
              <div className="cp-field" style={{ flex: "1 1 200px" }}><label htmlFor="rf-camp">Campaign</label>
                <select id="rf-camp" value={camp} onChange={(e) => setCamp(e.target.value)}>
                  <option value="">All my campaigns</option>
                  {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}</select></div>
              {!NO_DATES.has(sel) && <>
                <div className="cp-field" style={{ flex: "1 1 150px" }}><label htmlFor="rf-from">From</label>
                  <input id="rf-from" type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></div>
                <div className="cp-field" style={{ flex: "1 1 150px" }}><label htmlFor="rf-to">To</label>
                  <input id="rf-to" type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></div>
              </>}
              {ASKS_Q.has(sel) && <>
                <div className="cp-field" style={{ flex: "1 1 200px" }}><label htmlFor="rf-term">{sel === "rec" ? "Phone number (optional)" : "Phone or name"}</label>
                  <input id="rf-term" value={term} onChange={(e) => setTerm(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") run(1); }} /></div>
                <button type="button" className="cp-btn" onClick={() => run(1)}>Find</button>
              </>}
              {LIVE.has(sel) && <div style={{ color: "var(--green)", fontWeight: 600, fontSize: 14, alignSelf: "center" }}>● Live · updates every 5 seconds</div>}
            </section>
            {!NO_DATES.has(sel) && <div className="cp-muted">{idx.data.dates}</div>}
            {err && <div className="cp-err" role="alert">{err}</div>}
            {loading && !res && <div className="cp-muted">Loading…</div>}
            {res && res.unavailable && <div className="cp-info" role="status">{res.note}</div>}
            {res && !res.unavailable && <ReportBody res={res} page={page} onPage={run} />}
          </div>
        ) : <div className="cp-rep-out cp-desk-only"><div className="cp-card cp-muted">Pick a report on the left.</div></div>}
      </div>
    </>
  );
}

function Cell({ v }) {
  if (v && typeof v === "object" && v.recording_id) {
    return <audio controls preload="none" src={`/api/recording/${v.recording_id}`} style={{ height: 36, maxWidth: 220 }} aria-label="Play recording" />;
  }
  return <>{typeof v === "number" ? num(v) : v ?? "—"}</>;
}

function ReportBody({ res, page, onPage }) {
  const tiles = res.tiles.filter((t) => t.label);
  return (
    <>
      {tiles.length > 0 && <section className={`cp-tiles ${tiles.length === 3 ? "three" : ""}`}>{tiles.map((t) => <Tile key={t.label} label={t.label} value={t.value} />)}</section>}
      {res.note && <div className="cp-muted">{res.note}</div>}
      <section className="cp-card flush">
        <div className="cp-scroll">
          <table className="cp-table">
            <thead><tr>{res.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
            <tbody>
              {res.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}><Cell v={v} /></td>)}</tr>)}
              {!res.rows.length && <tr><td colSpan={Math.max(1, res.columns.length)} className="empty">Nothing in this report for these filters.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="cp-foot">
          <span>Showing {res.total_rows > 25 ? `${(page - 1) * 25 + 1}–${Math.min(page * 25, res.total_rows)} of ${num(res.total_rows)}` : `${num(res.total_rows)} of ${num(res.total_rows)}`} rows{res.times === "server" ? " · times in dialer time" : ""}</span>
          <Pager page={res.page} pages={res.pages} onPage={onPage} />
        </div>
      </section>
    </>
  );
}
