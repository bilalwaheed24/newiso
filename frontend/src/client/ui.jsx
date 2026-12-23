// Shared pieces of the Client Panel screens: pills, chips, search, pager, dialogs, "Saving…" check.
import React, { useState, useMemo, useEffect, useCallback, useRef } from "react";
import { api } from "../api";
import { verifyApplied, fmtTs } from "../components/common";

export const PAGE = 25;
export const num = (n) => (n == null ? "—" : Number(n).toLocaleString("en-US"));
export function dur(sec) {
  const s = Math.max(0, Math.round(sec || 0)); const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}
export function mmss(fromIso) {
  if (!fromIso) return "";
  const t = Date.parse(String(fromIso).replace(" ", "T"));
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
export const when = (s) => fmtTs(s);

export function Pill({ kind, children }) {
  return <span className={`cp-pill p-${kind}`}><i aria-hidden="true" />{children}</span>;
}

export function Chips({ items, value, onChange, label = "Filter" }) {
  return (
    <div className="cp-chips" role="group" aria-label={label}>
      {items.map(([id, text, n]) => (
        <button key={id} type="button" className={`cp-chip ${value === id ? "on" : ""}`} aria-pressed={value === id}
          onClick={() => onChange(id)}>{text} <span>{n}</span></button>
      ))}
    </div>
  );
}

export function Search({ value, onChange, placeholder, id = "q" }) {
  return (
    <div className="cp-search">
      <label htmlFor={id} className="sr">{placeholder}</label>
      <input id={id} type="search" placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#6B7280" strokeWidth="2" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4" /></svg>
    </div>
  );
}

// search + chip filter + 25-row pages for any list
export function useTable(rows, { match, filters, initial = "all" }) {
  const [q, setQ] = useState("");
  const [f, setF] = useState(initial);
  const [page, setPage] = useState(1);
  const counts = useMemo(() => {
    const c = {};
    for (const [id, , test] of filters) c[id] = (rows || []).filter(test).length;
    return c;
  }, [rows, filters]);
  const filtered = useMemo(() => {
    const t = (filters.find((x) => x[0] === f) || filters[0])[2];
    const qq = q.trim().toLowerCase();
    return (rows || []).filter((r) => t(r) && (!qq || match(r).toLowerCase().includes(qq)));
  }, [rows, f, q, filters, match]);
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE));
  const cur = Math.min(page, pages);
  useEffect(() => { setPage(1); }, [q, f]);
  return {
    q, setQ, f, setF: (v) => setF(v), page: cur, setPage, pages, counts,
    shown: filtered.slice((cur - 1) * PAGE, cur * PAGE), total: (rows || []).length, matched: filtered.length,
    chips: filters.map(([id, label]) => [id, label, counts[id]]),
  };
}

export function Pager({ page, pages, onPage }) {
  if (pages <= 1) return null;
  return (
    <nav className="cp-pager" aria-label="Pages">
      <button type="button" className="cp-sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>‹ Previous</button>
      <span>Page {page} of {pages}</span>
      <button type="button" className="cp-sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next ›</button>
    </nav>
  );
}

export function TableFoot({ t, noun, extra }) {
  const from = t.matched ? (t.page - 1) * PAGE + 1 : 0;
  const to = Math.min(t.page * PAGE, t.matched);
  return (
    <div className="cp-foot">
      <span>Showing {t.matched > PAGE ? `${from}–${to} of ${num(t.matched)}` : `${num(t.matched)} of ${num(t.total)}`} {noun}{extra ? ` · ${extra}` : ""}</span>
      <Pager page={t.page} pages={t.pages} onPage={t.setPage} />
    </div>
  );
}

export function Dialog({ title, children, onClose, wide }) {
  const ref = useRef(null);
  useEffect(() => {
    const prev = document.activeElement;
    const el = ref.current && ref.current.querySelector("button, input, select");
    if (el) el.focus();
    const key = (e) => { if (e.key === "Escape") onClose && onClose(); };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); if (prev && prev.focus) prev.focus(); };
  }, [onClose]);
  return (
    <div className="cp-veil" onMouseDown={(e) => { if (e.target === e.currentTarget && onClose) onClose(); }}>
      <div ref={ref} className={wide ? "cp-wiz" : "cp-dialog"} role="dialog" aria-modal="true" aria-label={title}>{children}</div>
    </div>
  );
}

// ask = {title, text, ok, tone: "green"|"red"|"", run: async () => {}, checks: [{level, text}], okDisabled}
export function Confirm({ ask, onClose }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!ask) return null;
  const go = async () => {
    setBusy(true); setErr("");
    try { await ask.run(); onClose(); } catch (e) { setErr(e.message); setBusy(false); }
  };
  return (
    <Dialog title={ask.title} onClose={busy ? null : onClose}>
      <h2>{ask.title}</h2>
      {ask.text && <p>{ask.text}</p>}
      {(ask.checks || []).map((c, i) => (
        <div key={i} className="cp-check"><b className={c.level} aria-hidden="true">{c.level === "ok" ? "✓" : "!"}</b>
          <span><span className="sr">{c.level === "ok" ? "OK: " : c.level === "stop" ? "Problem: " : "Warning: "}</span>{c.text}</span></div>
      ))}
      {ask.after && <p className="cp-muted">{ask.after}</p>}
      {err && <div className="cp-err" role="alert">{err}</div>}
      <div className="btns">
        <button type="button" className="cp-btn2" onClick={onClose} disabled={busy}>Cancel</button>
        <button type="button" className={`cp-btn ${ask.tone || ""}`} onClick={go} disabled={busy || ask.okDisabled}>{busy ? "Working…" : ask.ok}</button>
      </div>
    </Dialog>
  );
}

// After a change: "Saving…" until /api/verify reads the new value back from VICIdial; an error if it never does.
export function useSaving(reload) {
  const [st, setSt] = useState({});   // key -> {state: "saving"|"ok"|"fail", text}
  const run = useCallback(async (key, label, kind, item, expect, opts) => {
    setSt((m) => ({ ...m, [key]: { state: "saving", text: `${label}: saving… (waiting for the dialer to confirm)` } }));
    const r = await verifyApplied(kind, item, expect, opts);
    setSt((m) => ({ ...m, [key]: r.ok ? { state: "ok", text: `${label}: done. The dialer has it.` }
      : { state: "fail", text: `${label}: the dialer did not confirm the change (it still shows "${r.value ?? "?"}"). Refresh the page; if it stays wrong, tell your account manager.` } }));
    if (reload) reload();
    if (r.ok) setTimeout(() => setSt((m) => { const n = { ...m }; if (n[key] && n[key].state === "ok") delete n[key]; return n; }), 6000);
    return r.ok;
  }, [reload]);
  const saving = (key) => st[key] && st[key].state === "saving";
  const notes = Object.entries(st).map(([k, v]) => (
    <div key={k} className={v.state === "fail" ? "cp-err" : v.state === "ok" ? "cp-ok" : "cp-saving"} role={v.state === "fail" ? "alert" : "status"}>{v.text}</div>
  ));
  return { run, saving, notes };
}

export function useData(path, { every } = {}) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => api(path).then((d) => { setData(d); setErr(""); }).catch((e) => setErr(e.message)), [path]);
  useEffect(() => {
    load();
    if (!every) return undefined;
    const t = setInterval(load, every);
    return () => clearInterval(t);
  }, [load, every]);
  return { data, err, load, setData };
}

export function Tile({ label, value, small, color, soft }) {
  return (
    <div className={`cp-tile ${soft ? "soft" : ""}`}>
      <div className="l">{label}</div>
      <div className="v" style={color ? { color } : undefined}>{value}{small && <small> {small}</small>}</div>
    </div>
  );
}

export function Head({ title, sub, children }) {
  return (
    <div className="cp-head">
      <div><h1 className="cp-h1">{title}</h1>{sub && <p className="cp-sub">{sub}</p>}</div>
      {children}
    </div>
  );
}

export function Plus() {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>;
}

export function downloadFile(path) {
  const a = document.createElement("a");
  a.href = path; a.rel = "noopener"; document.body.appendChild(a); a.click(); a.remove();
}
