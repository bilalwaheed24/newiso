// Reports, VICIdial style: the report links on the left in VICIdial's 5 groups (variants as small links),
// the chosen report's VICIdial options on the right, SUBMIT (no page reload), Display as TEXT / HTML.
// The URL keeps the report and its options (?report=out&campaigns=...). Client's own data only (checked on the server).
import React, { useState, useEffect, useCallback, useMemo } from "react";
import { api } from "../api";
import { useData, downloadFile, Confirm } from "./ui";

const OLD_IDS = { perf: "apd", ast: "asd", time: "atd", ts: "uts", team: "tpd", lists: "lcs", int: "outint", st: "out", search: "csl" };
const NO_EMAIL = new Set(["rt", "rtc", "wb"]);
const MULTI = {
  camp: ["campaigns", "Campaigns:", "-- ALL CAMPAIGNS --"], lists: ["lists", "Lists: (optional)", "-- ALL LISTS --"],
  ig: ["ingroups", "Inbound Groups:", "-- ALL INBOUND GROUPS --"], did: ["dids", "DIDs:", "-- ALL DIDS --"],
  ugroup: ["ugroups", "User Groups:", "-- ALL USER GROUPS --"], statuses: ["statuses", "Statuses:", "-- ALL STATUSES --"],
};
const ONE = {
  drop: ["rollover", "Include Drop Rollover", [["N", "NO"], ["Y", "YES"]]], shift: ["shift", "Shift", [["ALL", "ALL"], ["AM", "AM"], ["PM", "PM"]]],
  graph: ["graph", "Bottom Graph", [["N", "NO"], ["Y", "YES"]]], interval: ["interval", "Interval", [["15", "15 MIN"], ["30", "30 MIN"], ["60", "60 MIN"]]],
  refresh: ["refresh", "Refresh", [["4", "4 SEC"], ["10", "10 SEC"], ["20", "20 SEC"], ["60", "1 MIN"]]],
};
const DEF = { refresh: "10" };
const KEYS = ["report", "sub", "date_from", "date_to", "campaigns", "lists", "ingroups", "dids", "ugroups", "statuses", "user", "rollover", "shift", "graph",
  "interval", "refresh", "archived", "phone", "display"];

function readUrl() {
  const p = new URLSearchParams(window.location.search);
  const o = {};
  KEYS.forEach((k) => { if (p.get(k) != null) o[k] = p.get(k); });
  return o;
}

function pad(t, n) { t = String(t); return t.length >= n ? t : t + " ".repeat(n - t.length); }
function ascii(cols, rows) {
  const w = cols.map((c, i) => Math.max(String(c).length, ...rows.map((r) => String(r[i] ?? "").length)) + 2);
  const line = "+" + w.map((x) => "-".repeat(x)).join("+") + "+";
  const row = (r) => "|" + r.map((c, i) => " " + pad(c ?? "", w[i] - 1)).join("|") + "|";
  return [line, row(cols), line, ...rows.map(row), line].join("\n");
}
function asText(res) {
  const head = `${res.name}:  ${res.generated}` + (res.time_range ? `\n\nTime range: ${res.time_range}` : "");
  return head + "\n\n" + res.sections.map((x) => `---------- ${x.title}\n` + (
    x.kind === "kv" ? x.kv.map(([k, v]) => pad(`${k}:`, 48) + v).join("\n")
      : x.kind === "table" ? (x.rows.length ? ascii(x.cols, x.rows) : "(no rows)") + (x.all ? `\n(first ${x.shown} of ${x.all} rows: DOWNLOAD has every row)` : "")
        : x.note)).join("\n\n");
}

function useWide() {
  const q = "(min-width: 900px)";
  const [w, setW] = useState(() => window.matchMedia(q).matches);
  useEffect(() => {
    const m = window.matchMedia(q);
    const h = () => setW(m.matches);
    m.addEventListener("change", h);
    return () => m.removeEventListener("change", h);
  }, []);
  return w;
}

export function Reports({ campaign: camp0, report: rep0 }) {
  const opt = useData("/api/client-reports/vici/options");
  const subs = useData("/api/client-reports/email-daily");
  const url = useMemo(readUrl, []);
  const first = url.report || OLD_IDS[rep0] || rep0 || "out";
  const [sel, setSel] = useState({ id: first, sub: url.report ? url.sub || "" : "" });
  const [f, setF] = useState(() => ({ ...url, ...(camp0 && !url.report ? { campaigns: camp0 } : {}) }));
  const [menuOpen, setMenuOpen] = useState(false);
  const wide = useWide();
  if (opt.err) return <div className="cp-err" role="alert">{opt.err}</div>;
  if (!opt.data) return <div className="cp-muted">Loading…</div>;
  const all = opt.data.menu.flatMap((g) => g.reports.map((r) => ({ ...r, group: g.name })));
  const r = all.find((x) => x.id === sel.id) || all.find((x) => x.id === "out");
  const open = (id, sub = "") => { setSel({ id, sub }); setMenuOpen(false); if (!wide) window.scrollTo(0, 0); };
  const menu = opt.data.menu.map((g) => (
    <div key={g.name} className="cp-vr-group">
      <div className="h">{g.name}</div>
      {g.reports.map((x) => {
        const on = x.id === r.id;
        return (
          <div key={x.id} className={`cp-vr-item ${on ? "on" : ""} ${x.unavailable ? "off" : ""}`}>
            <button type="button" aria-current={on && !sel.sub ? "page" : undefined} className={on && !sel.sub ? "cur" : ""}
              onClick={() => open(x.id)}>{x.name}</button>
            {x.subs.map((v) => (
              <React.Fragment key={v}><span aria-hidden="true" className="dash">-</span>
                <button type="button" className={`sub ${on && sel.sub === v ? "cur" : ""}`} aria-current={on && sel.sub === v ? "page" : undefined}
                  aria-label={`${x.name} - ${v}`} onClick={() => open(x.id, v)}>{v}</button></React.Fragment>
            ))}
            {x.unavailable && <span className="na">not available</span>}
          </div>
        );
      })}
    </div>
  ));
  return (
    <div className="cp-vr">
      <nav className="cp-vr-menu" aria-label="Reports">
        {wide ? <><div className="t">Reports</div>{menu}</> : <>
          <button type="button" className="cp-vr-pick" aria-expanded={menuOpen} onClick={() => setMenuOpen((x) => !x)}>
            <span>Report: <b>{r.name}{sel.sub ? ` - ${sel.sub}` : ""}</b></span><span aria-hidden="true">{menuOpen ? "▴" : "▾"}</span></button>
          {menuOpen && menu}
        </>}
      </nav>
      <ReportPane key={`${r.id}|${sel.sub}`} r={r} sub={sel.sub} o={opt.data} f={f} setF={setF} subs={subs} />
    </div>
  );
}

function ReportPane({ r, sub, o, f, setF, subs }) {
  const fields = r.fields;
  const live = o.live.includes(r.id);
  const today = o.today;
  const v = (k, d = "") => (f[k] != null && f[k] !== "" ? f[k] : d);
  const set = (k, val) => setF((x) => ({ ...x, [k]: val }));
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState("");
  const [ask, setAsk] = useState(null);
  const display = v("display", "TEXT");
  const users = o.users;

  const params = useCallback(() => {
    const p = new URLSearchParams();
    if (sub) p.set("sub", sub);
    if (fields.includes("dates")) { p.set("date_from", v("date_from", today)); p.set("date_to", v("date_to", v("date_from", today))); }
    if (fields.includes("day")) p.set("date_from", v("date_from", today));
    Object.entries(MULTI).forEach(([k, [name]]) => { if (fields.includes(k) && v(name)) p.set(name, v(name)); });
    Object.entries(ONE).forEach(([k, [name]]) => { if (fields.includes(k) && v(name)) p.set(name, v(name)); });
    if (fields.includes("user")) p.set("user", v("user", users[0] ? users[0].id : ""));
    if (fields.includes("phone") && v("phone")) p.set("phone", v("phone"));
    if (fields.includes("archived") && v("archived") === "Y") p.set("archived", "Y");
    return p;
  }, [f, sub, fields]); // eslint-disable-line react-hooks/exhaustive-deps

  const run = useCallback(async (quiet) => {
    const p = params();
    const u = new URLSearchParams(p); u.set("report", r.id); if (display !== "TEXT") u.set("display", display);
    window.history.replaceState(null, "", `${window.location.pathname}?${u.toString()}`);
    if (r.unavailable) { setRes(null); return; }
    if (!quiet) setBusy(true);
    setErr("");
    try {
      const x = await api(`/api/client-reports/vici/${r.id}?${p.toString()}`);
      setRes(x);
      if (!quiet) setToast(`Report updated at ${new Date().toLocaleTimeString("en-US")} (no page reload).`);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  }, [params, r.id, r.unavailable, display]);

  useEffect(() => { run(true); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {   // keep the display choice in the URL too
    const u = new URLSearchParams(window.location.search);
    if (display === "TEXT") u.delete("display"); else u.set("display", display);
    window.history.replaceState(null, "", `${window.location.pathname}?${u.toString()}`);
  }, [display]);
  useEffect(() => {
    if (!live || r.unavailable) return undefined;
    const h = setInterval(() => run(true), Number(v("refresh", DEF.refresh)) * 1000);
    return () => clearInterval(h);
  }, [live, run]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!toast) return undefined; const t = setTimeout(() => setToast(""), 5000); return () => clearTimeout(t); }, [toast]);

  const csv = (section) => downloadFile(`/api/client-reports/vici/${r.id}?${params().toString()}&format=csv${section != null ? `&section=${section}` : ""}`);
  const subd = subs.data && subs.data.subscriptions[r.id];
  const firstCamp = v("campaigns").split(",")[0] || "";
  const emailIt = () => {
    if (subd) {
      setAsk({ title: "Stop the daily email?", ok: "Stop emails", tone: "red", text: `${r.name} will no longer be emailed to ${subd.email}.`,
        run: async () => { await api(`/api/client-reports/${r.id}/email-daily`, { method: "POST", body: { on: false } }); subs.load(); setToast("Daily email stopped."); } });
    } else setAsk({ email: true });
  };
  const camps = v("campaigns") ? v("campaigns").split(",") : [];
  const BOXOPTS = {
    camp: o.campaigns.map((c) => [c.id, `${c.id} - ${c.name}`]),
    lists: o.lists.filter((l) => !camps.length || camps.includes(l.campaign)).map((l) => [l.id, `${l.id} - ${l.name}`]),
    ig: o.ingroups.map((x) => [x, x]), did: o.dids.map((x) => [x, x]), ugroup: o.ugroups.map((x) => [x, x]),
    statuses: o.statuses.map((s) => [s.id, `${s.id} - ${s.name}`]),
  };
  const title = r.name + (sub ? ` - ${sub}` : "");
  const text = useMemo(() => (res && !res.unavailable ? asText(res) : ""), [res]);
  const refreshWord = (ONE.refresh[2].find(([id]) => id === v("refresh", DEF.refresh)) || ["", "10 SEC"])[1].toLowerCase();
  return (
    <div className="cp-vr-pane">
      <div className="cp-vr-top">
        <h1 className="cp-h1">{title}</h1>
        <div className="cp-vr-links">
          <button type="button" className="cp-link" disabled={!res || !!res.unavailable} onClick={() => csv(null)}>DOWNLOAD</button>
          {!NO_EMAIL.has(r.id) && !r.unavailable && <><span aria-hidden="true">|</span>
            <button type="button" className="cp-link" onClick={emailIt}>{subd ? "EMAILED DAILY ✓" : "EMAIL DAILY"}</button></>}
        </div>
      </div>
      <p className="cp-sub cp-vr-desc">{r.desc}</p>
      <section className="cp-vr-opts" aria-label="Report options">
        {(fields.includes("dates") || fields.includes("day")) && (
          <div className="col"><span className="lab">{fields.includes("day") ? "Date:" : "Dates:"}</span>
            <input type="date" aria-label={fields.includes("day") ? "Date" : "From date"} value={v("date_from", today)} max={today}
              onChange={(e) => set("date_from", e.target.value)} />
            {fields.includes("dates") && <><span className="to">to</span>
              <input type="date" aria-label="To date" value={v("date_to", v("date_from", today))} max={today} onChange={(e) => set("date_to", e.target.value)} /></>}
          </div>
        )}
        {Object.entries(MULTI).filter(([k]) => fields.includes(k)).map(([k, [name, label, allText]]) => (
          <div key={k} className="col"><span className="lab" id={`l-${name}`}>{label}</span>
            <select multiple size={5} aria-labelledby={`l-${name}`} value={v(name) ? v(name).split(",") : ["--ALL--"]}
              onChange={(e) => {
                const vals = [...e.target.selectedOptions].map((x) => x.value).filter((x) => x !== "--ALL--");
                set(name, vals.join(","));
                if (name === "campaigns") set("lists", "");
              }}>
              <option value="--ALL--">{allText}</option>
              {BOXOPTS[k].map(([id, t]) => <option key={id} value={id}>{t}</option>)}
            </select></div>
        ))}
        {fields.includes("user") && (
          <div className="col"><label className="lab" htmlFor="vr-user">User:</label>
            <select id="vr-user" value={v("user", users[0] ? users[0].id : "")} onChange={(e) => set("user", e.target.value)}>
              {users.map((u) => <option key={u.id} value={u.id}>{u.id} - {u.name}</option>)}</select></div>
        )}
        {fields.includes("phone") && (
          <div className="col"><label className="lab" htmlFor="vr-phone">Phone number (optional):</label>
            <input id="vr-phone" value={v("phone")} onChange={(e) => set("phone", e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") run(); }} /></div>
        )}
        <div className="grid">
          {Object.entries(ONE).filter(([k]) => fields.includes(k)).map(([k, [name, label, opts]]) => (
            <div key={k} className="col"><label className="lab" htmlFor={`vr-${name}`}>{label}:</label>
              <select id={`vr-${name}`} value={v(name, DEF[name] || opts[0][0])} onChange={(e) => set(name, e.target.value)}>
                {opts.map(([id, t]) => <option key={id} value={id}>{t}</option>)}</select></div>
          ))}
          <div className="col"><label className="lab" htmlFor="vr-display">Display as:</label>
            <select id="vr-display" value={display} onChange={(e) => set("display", e.target.value)}>
              <option value="TEXT">TEXT</option><option value="HTML">HTML</option></select></div>
        </div>
        <div className="go">
          {fields.includes("archived") && <label className="arch"><input type="checkbox" checked={v("archived") === "Y"}
            onChange={(e) => set("archived", e.target.checked ? "Y" : "")} /> Search archived data</label>}
          <button type="button" className="cp-btn" onClick={() => run()} disabled={busy || !!r.unavailable}>{busy ? "Working…" : "SUBMIT"}</button>
        </div>
      </section>
      {toast && <div className="cp-ok" role="status">{toast}</div>}
      {err && <div className="cp-err" role="alert">{err}</div>}
      {r.unavailable && <div className="cp-info" role="status">{r.unavailable}</div>}
      {res && res.unavailable && <div className="cp-info" role="status">{res.note}</div>}
      {live && !r.unavailable && <div className="cp-live">● Live · updates every {refreshWord}</div>}
      {!res && !err && !r.unavailable && <div className="cp-muted">Loading…</div>}
      {res && !res.unavailable && display === "TEXT" && (
        <section className="cp-vr-out" aria-label="Report output"><pre>{text}</pre></section>
      )}
      {res && !res.unavailable && display === "HTML" && <>
        <pre className="cp-vr-head">{`${res.name}:  ${res.generated}${res.time_range ? `\nTime range: ${res.time_range}` : ""}`}</pre>
        {res.sections.map((x, i) => <Section key={`${x.title}${i}`} x={x} onDownload={() => csv(i)} />)}
      </>}
      <p className="cp-muted small">Same report as VICIdial {r.file} · only your campaigns, lists, inbound groups, numbers and users ·
        days follow the dialer's clock ({o.server_tz}).</p>
      {ask && !ask.email && <Confirm ask={ask} onClose={() => setAsk(null)} />}
      {ask && ask.email && <EmailDialog r={r} camp={firstCamp} defaultEmail={(subs.data && subs.data.default_email) || ""}
        campName={firstCamp || "all your campaigns"} onClose={() => setAsk(null)} onDone={(note) => { setAsk(null); subs.load(); setToast(note); }} />}
    </div>
  );
}

function Section({ x, onDownload }) {
  return (
    <section className="cp-vr-sec" aria-label={x.title}>
      <div className="h"><h2>---------- {x.title}</h2><button type="button" className="cp-link small" onClick={onDownload}>DOWNLOAD</button></div>
      {x.kind === "kv" && <div className="kv">{x.kv.map(([k, val]) => <div key={k}><span>{k}:</span><b>{val}</b></div>)}</div>}
      {x.kind === "table" && (x.rows.length ? <div className="cp-scroll"><table className="cp-vr-table">
        <thead><tr>{x.cols.map((c, i) => <th key={i} scope="col">{c}</th>)}</tr></thead>
        <tbody>{x.rows.map((row, i) => <tr key={i} className={x.total && i === x.rows.length - 1 ? "tot" : ""}>{row.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table></div> : <div className="note">No rows.</div>)}
      {x.kind === "table" && x.all && <div className="note">Showing the first {x.shown.toLocaleString("en-US")} of {x.all.toLocaleString("en-US")} rows. DOWNLOAD has every row.</div>}
      {x.kind === "note" && <div className="note">{x.note}</div>}
    </section>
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
