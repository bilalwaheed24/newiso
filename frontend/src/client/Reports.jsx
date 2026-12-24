// Reports, VICIdial style.
//  1) The first page is ONLY the list of reports (VICIdial's 5 groups, variants as small links), full width, no filters.
//  2) A report opens on its own page: "← All reports", title, DOWNLOAD | EMAIL DAILY, then only that report's filters + SUBMIT.
//  3) After SUBMIT the form folds into one sticky line of tags (+ Updated time, Refresh, Change filters); the report is below.
//  4) "Change filters" reopens the form with the values in use; Cancel folds it back. No page reloads.
// The URL holds the report and its filters (?report=out&campaigns=...&run=1), so a link opens straight on the folded report.
// Client's own data only (checked on the server).
// On top of the list: 4 "Quick reports" cards (Sales, List results, Sale recordings, Download numbers); the full
// VICIdial list is below under "All reports". Sales has the only write: "Add these numbers to DNC" (confirm first).
// Quick reports are NOT VICIdial-style: no "Display as", no "----------" headings; big number cards on top, then
// plain tables with their own buttons (▶ Play, Download numbers, a click on a count downloads those numbers).
import React, { useState, useEffect, useCallback, useMemo } from "react";
import { api } from "../api";
import { useData, downloadFile, Confirm } from "./ui";
import { tzShort } from "../components/common";

const OLD_IDS = { perf: "apd", ast: "asd", time: "atd", ts: "uts", team: "tpd", lists: "lcs", int: "outint", st: "out", search: "csl" };
const NO_EMAIL = new Set(["rt", "rtc", "wb"]);
const MULTI = {
  camp: ["campaigns", "Campaigns", "-- ALL CAMPAIGNS --"], lists: ["lists", "Lists", "-- ALL LISTS --"],
  ig: ["ingroups", "Inbound Groups", "-- ALL INBOUND GROUPS --"], did: ["dids", "DIDs", "-- ALL DIDS --"],
  ugroup: ["ugroups", "User Groups", "-- ALL USER GROUPS --"], statuses: ["statuses", "Statuses", "-- ALL STATUSES --"],
};
const ONE = {
  drop: ["rollover", "Include Drop Rollover", [["N", "NO"], ["Y", "YES"]]], shift: ["shift", "Shift", [["ALL", "ALL"], ["AM", "AM"], ["PM", "PM"]]],
  graph: ["graph", "Bottom Graph", [["N", "NO"], ["Y", "YES"]]], interval: ["interval", "Interval", [["15", "15 MIN"], ["30", "30 MIN"], ["60", "60 MIN"]]],
  refresh: ["refresh", "Refresh", [["4", "4 SEC"], ["10", "10 SEC"], ["20", "20 SEC"], ["60", "1 MIN"]]],
};
const DEF = { refresh: "10" };
const FILTER_KEYS = ["date_from", "date_to", "campaigns", "lists", "ingroups", "dids", "ugroups", "statuses", "user", "rollover", "shift", "graph",
  "interval", "refresh", "archived", "phone", "display", "results", "adv"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const nice = (d) => { const p = String(d).split("-"); return p.length === 3 ? `${+p[2]} ${MON[+p[1] - 1]}` : d; };

function readUrl() {
  const p = new URLSearchParams(window.location.search);
  const f = {};
  FILTER_KEYS.forEach((k) => { if (p.get(k) != null) f[k] = p.get(k); });
  return { report: p.get("report") || "", sub: p.get("sub") || "", run: p.get("run") === "1", f };
}
function writeUrl(report, sub, f, run, push) {
  const u = new URLSearchParams();
  if (report) {
    u.set("report", report);
    if (sub) u.set("sub", sub);
    if (run) { FILTER_KEYS.forEach((k) => { if (f[k]) u.set(k, f[k]); }); u.set("run", "1"); }
  }
  const url = `${window.location.pathname}${u.toString() ? `?${u}` : ""}`;
  if (url === `${window.location.pathname}${window.location.search}`) return;
  window.history[push ? "pushState" : "replaceState"]({ cpReports: true }, "", url);
}

function pad(t, n) { t = String(t); return t.length >= n ? t : t + " ".repeat(n - t.length); }
function ascii(cols, rows) {
  const w = cols.map((c, i) => Math.max(String(c).length, ...rows.map((r) => String(r[i] ?? "").length)) + 2);
  const line = "+" + w.map((x) => "-".repeat(x)).join("+") + "+";
  const row = (r) => "|" + r.map((c, i) => " " + pad(c ?? "", w[i] - 1)).join("|") + "|";
  return [line, row(cols), line, ...rows.map(row), line].join("\n");
}
// the report's own times are the dialer's clock (like VICIdial); say so, next to the tags' "Updated ... PKT"
const dialerNote = (tz) => ` (dialer time, ${tzShort(tz)})`;
function asText(res, tz) {
  const head = `${res.name}:  ${res.generated}${dialerNote(tz)}` + (res.time_range ? `\n\nTime range: ${res.time_range}` : "");
  return head + "\n\n" + res.sections.map((x) => `---------- ${x.title}\n` + (
    x.kind === "kv" ? x.kv.map(([k, v]) => pad(`${k}:`, 48) + v).join("\n")
      : x.kind === "table" ? (x.rows.length ? ascii(x.cols, x.rows) : "(no rows)") + (x.all ? `\n(first ${x.shown} of ${x.all} rows: DOWNLOAD has every row)` : "")
        : x.note)).join("\n\n");
}

export function Reports({ auth, campaign: camp0, report: rep0 }) {
  const opt = useData("/api/client-reports/vici/options");
  const subs = useData("/api/client-reports/email-daily");
  const [loc, setLoc] = useState(() => {
    const u = readUrl();
    if (u.report) return u;
    const id = OLD_IDS[rep0] || rep0;
    // opened from a campaign page ("Listen to recordings"): run it straight away for that campaign
    return id ? { report: id, sub: "", run: true, f: camp0 ? { campaigns: camp0 } : {} } : { report: "", sub: "", run: false, f: {} };
  });
  useEffect(() => { writeUrl(loc.report, loc.sub, loc.f, loc.run, false); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const back = () => setLoc(readUrl());
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);
  const open = useCallback((report, sub = "") => {
    writeUrl(report, sub, {}, false, true);
    setLoc({ report, sub, run: false, f: {} }); window.scrollTo(0, 0);
  }, []);
  const toList = useCallback(() => {
    writeUrl("", "", {}, false, true);
    setLoc({ report: "", sub: "", run: false, f: {} }); window.scrollTo(0, 0);
  }, []);
  if (opt.err) return <div className="cp-err" role="alert">{opt.err}</div>;
  if (!opt.data) return <div className="cp-muted">Loading…</div>;
  const quick = (opt.data.quick || []).map((r) => ({ ...r, group: "Quick reports", quick: true }));
  const all = [...quick, ...opt.data.menu.flatMap((g) => g.reports.map((r) => ({ ...r, group: g.name })))];
  const r = all.find((x) => x.id === loc.report);
  if (!r) return <ReportList menu={opt.data.menu} quick={quick} onOpen={open} />;
  const tz = (auth && auth.display_tz) || opt.data.server_tz;
  return <ReportPane key={`${r.id}|${loc.sub}`} r={r} sub={r.subs.includes(loc.sub) ? loc.sub : ""} o={opt.data} f0={loc.f} run0={loc.run}
    subs={subs} tz={tz} onBack={toList} />;
}

const QUICK_ICON = { sales: "$", listres: "▤", salerec: "▶", nums: "⬇" };
function ReportList({ menu, quick, onOpen }) {
  return (
    <>
      <div className="cp-head"><div><h1 className="cp-h1">Reports</h1>
        <p className="cp-sub">Your campaigns only. Start with a quick report, or pick any VICIdial report below.</p></div></div>
      {quick.length > 0 && <section className="cp-vr-quick" aria-label="Quick reports">
        <h2 className="cp-vr-qh">Quick reports</h2>
        <div className="cards">
          {quick.map((x) => (
            <button key={x.id} type="button" className="card" onClick={() => onOpen(x.id)}>
              <span className="ic" aria-hidden="true">{QUICK_ICON[x.id] || "•"}</span>
              <span className="t">{x.name}</span><span className="d">{x.desc}</span>
            </button>
          ))}
        </div>
      </section>}
      <h2 className="cp-vr-qh">All reports</h2>
      <section className="cp-vr-list" aria-label="All reports">
        {menu.map((g) => (
          <div key={g.name} className="cp-vr-group">
            <h2 className="h">{g.name}</h2>
            {g.reports.map((x) => (
              <div key={x.id} className={`cp-vr-item ${x.unavailable ? "off" : ""}`}>
                <button type="button" onClick={() => onOpen(x.id)}>{x.name}</button>
                {x.subs.map((v) => (
                  <React.Fragment key={v}><span aria-hidden="true" className="dash">-</span>
                    <button type="button" className="sub" aria-label={`${x.name} - ${v}`} onClick={() => onOpen(x.id, v)}>{v}</button></React.Fragment>
                ))}
                {x.unavailable && <span className="na">not available</span>}
              </div>
            ))}
          </div>
        ))}
      </section>
    </>
  );
}

function ReportPane({ r, sub, o, f0, run0, subs, tz, onBack }) {
  const dispDef = r.display || "TEXT";
  const fields = r.fields;
  const live = o.live.includes(r.id);
  const today = o.today;
  const users = o.users;
  const [draft, setDraft] = useState(f0);           // what the form shows
  const [applied, setApplied] = useState(run0 ? f0 : null);  // what the report was run with (null = not run yet)
  const [formOpen, setFormOpen] = useState(!run0);
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [updated, setUpdated] = useState("");
  const [toast, setToast] = useState("");
  const [ask, setAsk] = useState(null);
  const val = (f, k, d = "") => (f && f[k] != null && f[k] !== "" ? f[k] : d);
  const set = (k, v) => setDraft((x) => ({ ...x, [k]: v }));

  const params = useCallback((f) => {
    const p = new URLSearchParams();
    if (sub) p.set("sub", sub);
    if (fields.includes("dates")) { p.set("date_from", val(f, "date_from", today)); p.set("date_to", val(f, "date_to", val(f, "date_from", today))); }
    if (fields.includes("day")) p.set("date_from", val(f, "date_from", today));
    Object.entries(MULTI).forEach(([k, [name]]) => { if (fields.includes(k) && val(f, name)) p.set(name, val(f, name)); });
    Object.entries(ONE).forEach(([k, [name]]) => { if (fields.includes(k) && val(f, name)) p.set(name, val(f, name)); });
    if (fields.includes("user")) p.set("user", val(f, "user", users[0] ? users[0].id : ""));
    if (fields.includes("phone") && val(f, "phone")) p.set("phone", val(f, "phone"));
    if (fields.includes("archived") && val(f, "archived") === "Y") p.set("archived", "Y");
    if (fields.includes("results") && val(f, "results")) p.set("results", val(f, "results"));
    if (r.quick && fields.includes("results") && val(f, "adv") !== "1") p.delete("statuses");   // exact statuses only behind "Advanced"
    return p;
  }, [sub, fields, today, users, r.quick]); // eslint-disable-line react-hooks/exhaustive-deps

  const load = useCallback(async (f, quiet) => {
    if (r.unavailable) return;
    if (!quiet) setBusy(true);
    setErr("");
    try {
      setRes(await api(`/api/client-reports/vici/${r.id}?${params(f).toString()}`));
      setUpdated(new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: tz }));
    } catch (e) { setErr(e.message); }
    setBusy(false);
  }, [params, r.id, r.unavailable, tz]);

  const submit = () => {
    const f = { ...draft };
    setApplied(f); setFormOpen(false); setToast("");
    writeUrl(r.id, sub, f, true, false);
    load(f);
  };
  const cancel = () => { setDraft(applied || {}); setFormOpen(false); };
  useEffect(() => { if (run0 && !r.unavailable) load(f0, true); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!live || !applied || r.unavailable) return undefined;
    const h = setInterval(() => load(applied, true), Number(val(applied, "refresh", DEF.refresh)) * 1000);
    return () => clearInterval(h);
  }, [live, applied, load]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!toast) return undefined; const t = setTimeout(() => setToast(""), 5000); return () => clearTimeout(t); }, [toast]);

  const shown = applied || draft;
  const csv = (section, plain) => downloadFile(`/api/client-reports/vici/${r.id}?${params(shown).toString()}&format=csv${section != null ? `&section=${section}` : ""}${plain ? "&plain=1" : ""}`);
  const numsCsv = (list, result) => downloadFile(`/api/client-reports/vici/nums?lists=${encodeURIComponent(list)}&results=${result}&anydate=Y&format=csv`);
  const results = o.results || [];
  const advOn = val(draft, "adv") === "1" || (!!val(draft, "statuses") && fields.includes("results"));
  const subd = subs.data && subs.data.subscriptions[r.id];
  const firstCamp = val(shown, "campaigns").split(",")[0] || "";
  const emailIt = () => {
    if (subd) {
      setAsk({ title: "Stop the daily email?", ok: "Stop emails", tone: "red", text: `${r.name} will no longer be emailed to ${subd.email}.`,
        run: async () => { await api(`/api/client-reports/${r.id}/email-daily`, { method: "POST", body: { on: false } }); subs.load(); setToast("Daily email stopped."); } });
    } else setAsk({ email: true });
  };
  const camps = val(draft, "campaigns") ? val(draft, "campaigns").split(",") : [];
  const campName = (id) => (o.campaigns.find((c) => c.id === id) || {}).name || id;
  const BOXOPTS = {
    camp: o.campaigns.map((c) => [c.id, `${c.id} - ${c.name}`]),
    lists: o.lists.filter((l) => !camps.length || camps.includes(l.campaign)).map((l) => [l.id, `${l.id} - ${l.name}`]),
    ig: o.ingroups.map((x) => [x, x]), did: o.dids.map((x) => [x, x]), ugroup: o.ugroups.map((x) => [x, x]),
    statuses: o.statuses.map((s) => [s.id, `${s.id} - ${s.name}`]),
  };
  const display = val(applied || draft, "display", dispDef);
  const tags = useMemo(() => {
    if (!applied) return [];
    const t = [];
    if (fields.includes("dates")) {
      const a = val(applied, "date_from", today), b = val(applied, "date_to", a);
      t.push(["Dates", a === b ? nice(a) : `${nice(a)} – ${nice(b)}`]);
    }
    if (fields.includes("day")) t.push(["Date", nice(val(applied, "date_from", today))]);
    Object.entries(MULTI).filter(([k]) => fields.includes(k) && !(k === "statuses" && r.quick && fields.includes("results") && !val(applied, "statuses"))).forEach(([k, [name, label]]) => {
      const v = val(applied, name) ? val(applied, name).split(",") : [];
      const word = (x) => (k === "camp" ? campName(x) : x);
      t.push([label, !v.length ? "All" : v.length > 2 ? `${word(v[0])}, ${word(v[1])} +${v.length - 2}` : v.map(word).join(", ")]);
    });
    if (fields.includes("user")) { const u = val(applied, "user", users[0] ? users[0].id : ""); t.push(["User", ((users.find((x) => x.id === u) || {}).name || u)]); }
    if (fields.includes("phone") && val(applied, "phone")) t.push(["Phone", val(applied, "phone")]);
    Object.entries(ONE).filter(([k]) => fields.includes(k)).forEach(([k, [name, label, opts]]) => {
      const v = val(applied, name, DEF[name] || opts[0][0]);
      t.push([label, (opts.find(([id]) => id === v) || [v, v])[1]]);
    });
    if (fields.includes("archived") && val(applied, "archived") === "Y") t.push(["Archived data", "YES"]);
    if (fields.includes("results")) {
      const v = val(applied, "results") ? val(applied, "results").split(",") : [];
      t.push(["Results", v.length ? v.map((x) => (results.find((y) => y.id === x) || { name: x }).name).join(", ") : "All"]);
    }
    if (!r.quick) t.push(["Display", val(applied, "display", dispDef)]);
    return t;
  }, [applied]); // eslint-disable-line react-hooks/exhaustive-deps
  const text = useMemo(() => (res && !res.unavailable ? asText(res, o.server_tz) : ""), [res]); // eslint-disable-line react-hooks/exhaustive-deps
  const title = r.name + (sub ? ` - ${sub}` : "");
  return (
    <div className="cp-vr-pane">
      <button type="button" className="cp-link cp-vr-back" onClick={onBack}>← All reports</button>
      <div className="cp-vr-top">
        <div><h1 className="cp-h1">{title}</h1><p className="cp-sub cp-vr-desc">{r.desc}</p></div>
        <div className="cp-vr-links">
          <button type="button" className="cp-link" disabled={!res || !!res.unavailable} onClick={() => csv(null)}>DOWNLOAD</button>
          {!NO_EMAIL.has(r.id) && !r.unavailable && <><span aria-hidden="true">|</span>
            <button type="button" className="cp-link" onClick={emailIt}>{subd ? "EMAILED DAILY ✓" : "EMAIL DAILY"}</button></>}
        </div>
      </div>
      {r.unavailable && <div className="cp-info" role="status">{r.unavailable}</div>}
      {!r.unavailable && formOpen && (
        <section className="cp-vr-opts" aria-label="Report options">
          {(fields.includes("dates") || fields.includes("day")) && (
            <div className="col"><span className="lab">{fields.includes("day") ? "Date:" : "Dates:"}</span>
              <input type="date" aria-label={fields.includes("day") ? "Date" : "From date"} value={val(draft, "date_from", today)} max={today}
                onChange={(e) => set("date_from", e.target.value)} />
              {fields.includes("dates") && <><span className="to">to</span>
                <input type="date" aria-label="To date" value={val(draft, "date_to", val(draft, "date_from", today))} max={today}
                  onChange={(e) => set("date_to", e.target.value)} /></>}
            </div>
          )}
          {fields.includes("results") && (
            <fieldset className="col cp-q-results"><legend className="lab">Result:</legend>
              {results.map((x) => {
                const cur = val(draft, "results") ? val(draft, "results").split(",") : [];
                return (
                  <label key={x.id} className="res"><input type="checkbox" checked={cur.includes(x.id)}
                    onChange={(e) => set("results", (e.target.checked ? [...cur, x.id] : cur.filter((y) => y !== x.id)).join(","))} />
                    <span><b>{x.name}</b><span className="st">{x.statuses.length ? x.statuses.slice(0, 5).join(", ") + (x.statuses.length > 5 ? "…" : "") : "none on your campaigns"}</span></span>
                  </label>);
              })}
              <button type="button" className="cp-link small" aria-expanded={advOn}
                onClick={() => { if (advOn) { set("adv", ""); set("statuses", ""); } else set("adv", "1"); }}>
                {advOn ? "Hide exact statuses" : "Advanced: pick exact statuses"}</button>
            </fieldset>
          )}
          {Object.entries(MULTI).filter(([k]) => fields.includes(k) && !(k === "statuses" && r.quick && fields.includes("results") && !advOn)).map(([k, [name, label, allText]]) => (
            <div key={k} className="col"><span className="lab" id={`l-${name}`}>{label}:{k === "lists" ? " (optional)" : ""}</span>
              <select multiple size={5} aria-labelledby={`l-${name}`} value={val(draft, name) ? val(draft, name).split(",") : ["--ALL--"]}
                onChange={(e) => {
                  const vals = [...e.target.selectedOptions].map((x) => x.value).filter((x) => x !== "--ALL--");
                  set(name, vals.join(","));
                  if (name === "campaigns") set("lists", "");
                }}>
                <option value="--ALL--">{allText}</option>
                {BOXOPTS[k].map(([id, t]) => <option key={id} value={id}>{t}</option>)}
              </select>
              <span className="hint">Ctrl / Cmd + click to pick more than one</span></div>
          ))}
          {fields.includes("user") && (
            <div className="col"><label className="lab" htmlFor="vr-user">User:</label>
              <select id="vr-user" value={val(draft, "user", users[0] ? users[0].id : "")} onChange={(e) => set("user", e.target.value)}>
                {users.map((u) => <option key={u.id} value={u.id}>{u.id} - {u.name}</option>)}</select></div>
          )}
          {fields.includes("phone") && (
            <div className="col"><label className="lab" htmlFor="vr-phone">Phone number (optional):</label>
              <input id="vr-phone" value={val(draft, "phone")} onChange={(e) => set("phone", e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") submit(); }} /></div>
          )}
          <div className="grid">
            {Object.entries(ONE).filter(([k]) => fields.includes(k)).map(([k, [name, label, opts]]) => (
              <div key={k} className="col"><label className="lab" htmlFor={`vr-${name}`}>{label}:</label>
                <select id={`vr-${name}`} value={val(draft, name, DEF[name] || opts[0][0])} onChange={(e) => set(name, e.target.value)}>
                  {opts.map(([id, t]) => <option key={id} value={id}>{t}</option>)}</select></div>
            ))}
            {!r.quick && <div className="col"><label className="lab" htmlFor="vr-display">Display as:</label>
              <select id="vr-display" value={val(draft, "display", dispDef)} onChange={(e) => set("display", e.target.value)}>
                <option value="TEXT">TEXT</option><option value="HTML">HTML</option></select></div>}
          </div>
          <div className="go">
            {fields.includes("archived") && <label className="arch"><input type="checkbox" checked={val(draft, "archived") === "Y"}
              onChange={(e) => set("archived", e.target.checked ? "Y" : "")} /> Search archived data</label>}
            <div className="btns">
              <button type="button" className="cp-btn" onClick={submit} disabled={busy}>SUBMIT</button>
              {applied && <button type="button" className="cp-link" onClick={cancel}>Cancel</button>}
            </div>
          </div>
        </section>
      )}
      {!r.unavailable && !formOpen && applied && (
        <section className="cp-vr-tags" aria-label="Filters in use">
          {tags.map(([k, v]) => <span key={k} className="tag"><span>{k}:</span><b>{v}</b></span>)}
          <span className="grow" />
          <span className="upd" role="status">{busy ? "Updating…" : updated ? `Updated ${updated} ${tzShort(tz)}` : "Loading…"}</span>
          <button type="button" className="cp-btn2 sm" onClick={() => load(applied)} disabled={busy}><span aria-hidden="true">⟳</span> Refresh</button>
          <button type="button" className="cp-btn2 sm blue" onClick={() => { setDraft(applied); setFormOpen(true); }}>Change filters</button>
        </section>
      )}
      {toast && <div className="cp-ok" role="status">{toast}</div>}
      {err && <div className="cp-err" role="alert">{err}</div>}
      {!r.unavailable && !applied && <div className="cp-vr-notyet">Pick the options and press SUBMIT to see the report.</div>}
      {res && res.unavailable && <div className="cp-info" role="status">{res.note}</div>}
      {applied && live && !r.unavailable && <div className="cp-live">● Live · updates every {(ONE.refresh[2].find(([id]) => id === val(applied, "refresh", DEF.refresh)) || ["", "10 SEC"])[1].toLowerCase()}</div>}
      {applied && res && !res.unavailable && r.quick && (
        <QuickView res={res} busy={busy} onCsv={(i) => csv(i, true)} onNums={numsCsv} onDnc={() => setAsk({
          title: `Add ${res.totals.dnc_numbers.toLocaleString("en-US")} sold numbers to Do Not Call?`, ok: "Add to DNC", tone: "red",
          text: `${res.totals.dnc_numbers.toLocaleString("en-US")} sold numbers will be added to the Do Not Call list of the campaign each sale is in. `
            + "The dialer will not call them again in that campaign. You can see this in History, and remove a number later in DNC.",
          run: async () => {
            const x = await api(`/api/client-reports/vici/sales/dnc?${params(applied).toString()}`, { method: "POST", body: { expect: res.totals.dnc_numbers } });
            setToast(x.note); load(applied, true);
          } })} />
      )}
      {applied && res && !res.unavailable && !r.quick && display === "TEXT" && (
        <section className="cp-vr-out" aria-label="Report output"><pre>{text}</pre></section>
      )}
      {applied && res && !res.unavailable && !r.quick && display === "HTML" && <>
        <pre className="cp-vr-head">{`${res.name}:  ${res.generated}${dialerNote(o.server_tz)}${res.time_range ? `\nTime range: ${res.time_range}` : ""}`}</pre>
        {res.sections.map((x, i) => <Section key={`${x.title}${i}`} x={x} onDownload={() => csv(i)} />)}
      </>}
      <p className="cp-muted small">{r.quick ? "Built from VICIdial call data" : `Same report as VICIdial ${r.file}`} · only your campaigns, lists, inbound groups, numbers and users ·
        days follow the dialer's clock ({o.server_tz}).</p>
      {ask && !ask.email && <Confirm ask={ask} onClose={() => setAsk(null)} />}
      {ask && ask.email && <EmailDialog r={r} camp={firstCamp} defaultEmail={(subs.data && subs.data.default_email) || ""}
        campName={firstCamp ? campName(firstCamp) : "all your campaigns"} onClose={() => setAsk(null)}
        onDone={(note) => { setAsk(null); subs.load(); setToast(note); }} />}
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
        <tbody>{x.rows.map((row, i) => <tr key={i} className={x.total && i === x.rows.length - 1 ? "tot" : ""}>{row.map((c, j) => <td key={j}>
          {x.rec_col === j && x.recs ? <Recs list={x.recs[i] || []} /> : c}</td>)}</tr>)}</tbody>
      </table></div> : <div className="note">No rows.</div>)}
      {x.kind === "table" && x.all && <div className="note">Showing the first {x.shown.toLocaleString("en-US")} of {x.all.toLocaleString("en-US")} rows. DOWNLOAD has every row.</div>}
      {x.kind === "note" && <div className="note">{x.note}</div>}
    </section>
  );
}

// Quick reports: number cards, then plain tables
function QuickView({ res, busy, onCsv, onNums, onDnc }) {
  return (
    <div className="cp-q">
      {res.sections.map((x, i) => (x.cards
        ? <div key={i} className="cp-q-stats" aria-label={x.title}>{x.cards.map((c) => (
          <div key={c.k} className="card"><div className="k">{c.k}</div><div className="v">{c.v}</div>{c.n && <div className="n">{c.n}</div>}</div>))}</div>
        : x.kind === "table" ? <QTable key={i} x={x} busy={busy} onCsv={() => onCsv(i)} onNums={onNums} onDnc={onDnc} dnc={res.totals.dnc_numbers || 0} />
          : x.kind === "note" ? <div key={i} className="cp-vr-notyet">{x.note}</div> : null))}
    </div>
  );
}

// "1,904 (15.36%)" -> the count, with the % small below it (keeps wide tables narrow)
const cnt = (c) => { const m = /^([\d,]+) \(([\d.]+%)\)$/.exec(String(c)); return m ? <>{m[1]}<span className="pc">{m[2]}</span></> : c; };
function QTable({ x, busy, onCsv, onNums, onDnc, dnc }) {
  const hide = new Set(x.hide_cols || []);
  const links = x.num_links || {};
  const rows = x.preview ? x.rows.slice(0, x.preview) : x.rows;
  const body = (
    <>
      {rows.length ? <div className="cp-scroll"><table className="cp-q-table">
        <thead><tr>{x.cols.map((c, j) => !hide.has(j) && <th key={j} scope="col">{c.toLowerCase().replace(/^./, (m) => m.toUpperCase())}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => {
          const tot = x.total && !x.preview && i === x.rows.length - 1;
          return (
            <tr key={i} className={tot ? "tot" : ""}>{row.map((c, j) => !hide.has(j) && <td key={j}>
              {x.rec_col === j && x.recs ? <Play list={x.recs[i] || []} />
                : links[String(j)] && !tot && !/^0 /.test(c)
                  ? <button type="button" className="cp-q-num" aria-label={`Download the ${c.split(" ")[0]} numbers of list ${row[x.list_col]}`}
                    onClick={() => onNums(row[x.list_col], links[String(j)])}>{cnt(c)}</button>
                  : cnt(c)}</td>)}</tr>);
        })}</tbody>
      </table></div> : <div className="note">Nothing in these dates.</div>}
      {!x.preview && x.all && <div className="note">Showing the first {x.shown.toLocaleString("en-US")} of {x.all.toLocaleString("en-US")} rows. The download has every row.</div>}
    </>
  );
  if (x.folded) {
    return <details className="cp-q-tb fold"><summary><span className="t">{x.name || x.title}</span><span className="cp-muted small">{x.note}</span></summary>{body}</details>;
  }
  return (
    <section className="cp-q-tb" aria-label={x.name || x.title}>
      <div className="h">
        <div><h2>{x.name || x.title}</h2>{x.note && <div className="note-top">{x.note}</div>}</div>
        <div className="acts">
          {x.dnc_button && <span className="cp-vr-dnc"><button type="button" className="cp-btn2 sm" disabled={busy || !dnc} onClick={onDnc}>Add these numbers to DNC</button></span>}
          {x.plain_dl && <button type="button" className={x.dl_label ? "cp-btn sm" : "cp-btn2 sm"} disabled={!x.rows.length} onClick={onCsv}>
            <span aria-hidden="true">⬇ </span>{x.dl_label || "Download CSV"}</button>}
        </div>
      </div>
      {body}
    </section>
  );
}

// ▶ Play opens the player in the row (the audio is only fetched when asked for)
function Play({ list }) {
  const [on, setOn] = useState(null);
  if (!list.length) return <span className="cp-muted small">no recording</span>;
  return (
    <div className="cp-vr-recs">
      {list.map((m) => (
        <div key={m.id} className="rec">
          {list.length > 1 && <span className="leg">{m.leg}</span>}
          {!m.file ? <span className="cp-muted small">{list.length > 1 ? "" : `${m.leg}: `}audio file not on the dialer</span>
            : on === m.id ? <audio controls autoPlay preload="auto" src={`/api/recording/${m.id}`} aria-label={`${m.leg}, ${m.length}`} />
              : <button type="button" className="cp-btn2 sm play" aria-label={`Play ${m.leg}, ${m.length}`} onClick={() => setOn(m.id)}>▶ Play <span className="cp-muted small">{m.length}</span></button>}
          {m.file && <a className="cp-link small" href={`/api/recording/${m.id}/download`} aria-label={`Download ${m.leg}`}>⬇ Download</a>}
        </div>
      ))}
    </div>
  );
}

function Recs({ list }) {
  if (!list.length) return <span className="cp-muted">no recording</span>;
  return (
    <div className="cp-vr-recs">
      {list.map((m) => (
        <div key={m.id} className="rec">
          <span className="leg">{m.leg} · {m.length} · {m.user}</span>
          {m.file ? <><audio controls preload="none" src={`/api/recording/${m.id}`} aria-label={`${m.leg}, ${m.length}`} />
            <a className="cp-link small" href={`/api/recording/${m.id}/download`}>Download</a></>
            : <span className="cp-muted small">the audio file is not on the dialer</span>}
        </div>
      ))}
    </div>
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
