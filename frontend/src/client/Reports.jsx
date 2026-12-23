// Reports: list first (Most used + 5 groups); a report opens full width with Campaign, date presets,
// Download CSV and "Email me daily". VICIdial's reports, for the client's own campaigns only.
import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { Head, Search, Tile, Pager, useData, downloadFile, Confirm, num } from "./ui";

const NO_DATES = new Set(["rt", "rtc", "lists", "search", "xl"]);
const ASKS_Q = new Set(["search", "rec"]);
const NO_EMAIL = new Set(["rt", "rtc", "search"]);
const PERIODS = [["today", "Today"], ["yesterday", "Yesterday"], ["7d", "Last 7 days"], ["month", "This month"]];

function shift(day, n) {
  const d = new Date(`${day}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
function range(today, p) {
  if (p === "yesterday") return [shift(today, -1), shift(today, -1)];
  if (p === "7d") return [shift(today, -6), today];
  if (p === "month") return [`${today.slice(0, 8)}01`, today];
  return [today, today];
}

export function Reports({ campaign: camp0, report: rep0 }) {
  const idx = useData("/api/client-reports");
  const home = useData("/api/home");
  const subs = useData("/api/client-reports/email-daily");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(rep0 || null);
  if (idx.err) return <div className="cp-err" role="alert">{idx.err}</div>;
  if (!idx.data) return <div className="cp-muted">Loading…</div>;
  const all = idx.data.groups.flatMap((g) => g.reports.map((r) => ({ ...r, group: g.name })));
  const cur = all.find((r) => r.id === sel);
  if (cur) {
    return <ReportView key={cur.id} r={cur} index={idx.data} camps={home.data ? home.data.campaigns : []} camp0={camp0}
      subs={subs} onBack={() => { setSel(null); window.scrollTo(0, 0); }} />;
  }
  const qq = q.trim().toLowerCase();
  const hit = (r) => !qq || `${r.name} ${r.desc}`.toLowerCase().includes(qq);
  const groups = idx.data.groups.map((g) => ({ ...g, reports: g.reports.filter(hit) })).filter((g) => g.reports.length);
  const top = qq ? [] : idx.data.most_used.map((id) => all.find((r) => r.id === id)).filter(Boolean);
  const open = (id) => { setSel(id); window.scrollTo(0, 0); };
  return (
    <>
      <Head title="Reports" sub="The same reports as in VICIdial, for your campaigns only. Pick one to open it." />
      <div><Search value={q} onChange={setQ} placeholder="Search reports" id="rep-q" /></div>
      {top.length > 0 && (
        <section aria-label="Most used">
          <h2 className="cp-rep-h">Most used</h2>
          <div className="cp-rep-top">
            {top.map((r) => <button key={r.id} type="button" className="cp-rep-card top" onClick={() => open(r.id)}><div className="t">{r.name}</div><div className="d">{r.desc}</div></button>)}
          </div>
        </section>
      )}
      {groups.map((g) => (
        <section key={g.name} aria-label={g.name}>
          <h2 className="cp-rep-h">{g.name}</h2>
          <div className="cp-rep-grid">
            {g.reports.map((r) => <button key={r.id} type="button" className="cp-rep-card" onClick={() => open(r.id)}><div className="t">{r.name}</div><div className="d">{r.desc}</div></button>)}
          </div>
        </section>
      ))}
      {!groups.length && <div className="cp-card cp-muted" style={{ textAlign: "center" }}>No report matches.</div>}
    </>
  );
}

function ReportView({ r, index, camps, camp0, subs, onBack }) {
  const live = index.live.includes(r.id);
  const [camp, setCamp] = useState(camp0 || "");
  const [period, setPeriod] = useState("today");
  const [term, setTerm] = useState("");
  const [page, setPage] = useState(1);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [ask, setAsk] = useState(null);
  const [toast, setToast] = useState("");
  const [from, to] = range(index.today, period);
  const qs = useCallback((extra = "") => `campaign=${encodeURIComponent(camp)}&date_from=${from}&date_to=${to}&q=${encodeURIComponent(term)}${extra}`, [camp, from, to, term]);
  const run = useCallback(async (p = 1) => {
    setLoading(true); setErr("");
    try { setRes(await api(`/api/client-reports/${r.id}?${qs(`&page=${p}`)}`)); setPage(p); } catch (e) { setErr(e.message); }
    setLoading(false);
  }, [r.id, qs]);
  useEffect(() => { if (!ASKS_Q.has(r.id)) run(1); else setRes(null); }, [camp, period]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!live) return undefined;
    const h = setInterval(() => run(page), 5000);
    return () => clearInterval(h);
  }, [live, page, run]);
  const sub = subs.data && subs.data.subscriptions[r.id];
  const campName = camp ? ((camps.find((c) => c.campaign_id === camp) || {}).campaign_name || camp) : "all your campaigns";
  const emailIt = () => {
    if (sub) {
      setAsk({
        title: "Stop the daily email?", ok: "Stop emails", tone: "red",
        text: `${r.name} will no longer be emailed to ${sub.email}.`,
        run: async () => { await api(`/api/client-reports/${r.id}/email-daily`, { method: "POST", body: { on: false } }); subs.load(); setToast("Daily email stopped."); },
      });
      return;
    }
    setAsk({ email: true });
  };
  return (
    <>
      <div className="cp-crumb"><button type="button" onClick={onBack}>Reports</button> / {r.group}</div>
      <div className="cp-head" style={{ marginTop: -4 }}>
        <div><h1 className="cp-h1">{r.name}</h1><p className="cp-sub">{r.desc}</p></div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {!NO_EMAIL.has(r.id) && <button type="button" className="cp-btn2" onClick={emailIt}>{sub ? "Emailed daily ✓" : "Email me daily"}</button>}
          <button type="button" className="cp-btn" disabled={!res || res.unavailable} onClick={() => downloadFile(`/api/client-reports/${r.id}?${qs("&format=csv")}`)}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M12 4v12M7 11l5 5 5-5M4 20h16" /></svg>Download CSV</button>
        </div>
      </div>
      <section className="cp-card cp-row" aria-label="Filters" style={{ padding: "16px 18px" }}>
        <div className="cp-field" style={{ flex: "1 1 200px" }}><label htmlFor="rc">Campaign</label>
          <select id="rc" value={camp} onChange={(e) => setCamp(e.target.value)}>
            <option value="">All my campaigns</option>
            {camps.map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name}</option>)}</select></div>
        {!NO_DATES.has(r.id) && (
          <div className="cp-field"><span className="cp-label">Dates</span>
            <div className="cp-chips" role="group" aria-label="Dates">
              {PERIODS.map(([id, label]) => <button key={id} type="button" className={`cp-chip ${period === id ? "on" : ""}`} aria-pressed={period === id} onClick={() => setPeriod(id)}>{label}</button>)}
            </div></div>
        )}
        {ASKS_Q.has(r.id) && <>
          <div className="cp-field" style={{ flex: "1 1 200px" }}><label htmlFor="rf-term">{r.id === "rec" ? "Phone number (optional)" : "Phone or name"}</label>
            <input id="rf-term" value={term} onChange={(e) => setTerm(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") run(1); }} /></div>
          <button type="button" className="cp-btn" onClick={() => run(1)}>Find</button>
        </>}
        {live && <div style={{ color: "var(--green)", fontWeight: 600, fontSize: 14, alignSelf: "center" }}>● Live · updates every 5 seconds</div>}
      </section>
      {toast && <div className="cp-ok" role="status">{toast}</div>}
      {err && <div className="cp-err" role="alert">{err}</div>}
      {loading && !res && <div className="cp-muted">Loading…</div>}
      {res && res.unavailable && <div className="cp-info" role="status">{res.note}</div>}
      {res && !res.unavailable && <ReportBody res={res} page={page} onPage={run} dates={!NO_DATES.has(r.id) && index.dates} />}
      {ask && !ask.email && <Confirm ask={ask} onClose={() => setAsk(null)} />}
      {ask && ask.email && (
        <EmailDialog r={r} camp={camp} campName={campName} defaultEmail={(subs.data && subs.data.default_email) || ""}
          onClose={() => setAsk(null)} onDone={(note) => { setAsk(null); subs.load(); setToast(note); }} />
      )}
    </>
  );
}

function EmailDialog({ r, camp, campName, defaultEmail, onClose, onDone }) {
  const [email, setEmail] = useState(defaultEmail);
  const ask = {
    title: "Email this report every day?", ok: "Email me daily",
    text: `${r.name} for ${campName} will be emailed every morning at 9 AM. You can stop it any time.`,
    run: async () => {
      const x = await api(`/api/client-reports/${r.id}/email-daily`, { method: "POST", body: { on: true, email: email.trim(), campaign: camp } });
      onDone(x.note);
    },
  };
  return (
    <Confirm ask={{ ...ask, okDisabled: !/^\S+@\S+\.\S+$/.test(email.trim()),
      after: <span className="cp-field" style={{ display: "flex" }}><label htmlFor="em">Send to</label>
        <input id="em" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" /></span> }}
      onClose={onClose} />
  );
}

const ID_COL = /\b(id|list|lead|phone|user|ext|extension|did)\b/i;

function Cell({ v, col }) {
  if (v && typeof v === "object" && v.recording_id) {
    return <audio controls preload="none" src={`/api/recording/${v.recording_id}`} style={{ height: 36, maxWidth: 220 }} aria-label="Play recording" />;
  }
  return <>{typeof v === "number" && !ID_COL.test(col || "") ? num(v) : v ?? "—"}</>;
}

function Chart({ chart }) {
  if (!chart || !chart.hours.length) return null;
  const max = Math.max(1, ...chart.hours.map((h) => h.calls));
  return (
    <section className="cp-card">
      <h2 style={{ fontSize: 16 }}>{chart.title} <span className="cp-muted" style={{ fontWeight: 400 }}>(your time)</span></h2>
      <div className="cp-bars" role="img" aria-label={`${chart.title}: ${chart.hours.map((h) => `${h.label} ${h.calls}`).join(", ")}`}>
        {chart.hours.map((h) => (
          <div key={h.hour}><span>{num(h.calls)}</span><div className="bar" style={{ height: `${Math.round((h.calls / max) * 110)}px` }} /><span>{h.label}</span></div>
        ))}
      </div>
    </section>
  );
}

function ReportBody({ res, page, onPage, dates }) {
  const tiles = res.tiles.filter((t) => t.label);
  return (
    <>
      {tiles.length > 0 && <section className={`cp-tiles ${tiles.length === 3 ? "three" : ""}`}>{tiles.map((t) => <Tile key={t.label} label={t.label} value={t.value} />)}</section>}
      <Chart chart={res.chart} />
      {res.note && <div className="cp-muted">{res.note}</div>}
      <section className="cp-card flush">
        <div className="cp-scroll">
          <table className="cp-table rep">
            <thead><tr>{res.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
            <tbody>
              {res.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}><Cell v={v} col={res.columns[j]} /></td>)}</tr>)}
              {!res.rows.length && <tr><td colSpan={Math.max(1, res.columns.length)} className="empty">Nothing in this report for these filters.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="cp-foot">
          <span>Showing {res.total_rows > 25 ? `${(page - 1) * 25 + 1}–${Math.min(page * 25, res.total_rows)} of ${num(res.total_rows)}` : `${num(res.total_rows)} of ${num(res.total_rows)}`} rows · same numbers as VICIdial's own report for these dates{res.times === "server" ? " · times in dialer time" : ""}</span>
          <Pager page={res.page} pages={res.pages} onPage={onPage} />
        </div>
      </section>
      {dates && <div className="cp-muted">{dates}</div>}
    </>
  );
}
