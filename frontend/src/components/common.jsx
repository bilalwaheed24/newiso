import React, { useState, useEffect } from "react";
import { api } from "../api";

export function ConfirmModal({ title, message, confirmLabel, onConfirm, onCancel, safe }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="modal card" role="dialog" aria-modal="true"
           aria-label={title} onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <p className="muted">{message}</p>
        <div className="modal-actions">
          <button className="btn-ghost" onClick={onCancel}>Cancel</button>
          <button className={safe ? "btn-primary inline" : "btn-danger"} onClick={onConfirm} autoFocus>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export function Switch({ on, disabled, busy, onChange, label }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label}
            disabled={disabled || busy} className={`switch-btn ${on ? "on" : "off"}`}
            onClick={onChange}>
      <span className="switch-track"><span className="switch-thumb" /></span>
    </button>
  );
}

// ---- B2: list on/off switch (asks before turning a list off) ----
// Every change asks first (on AND off), then shows "Saving…" until /api/verify reads the new value back.
export function ListSwitch({ list, onChanged, onLogout, onError, onVerify }) {
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const [note, setNote] = useState(null);
  const apply = async (next) => {
    setBusy(true); setNote("Saving…");
    try {
      await api(`/api/lists/${list.list_id}/active`, { method: "POST", body: { active: next } });
      const label = `List ${list.list_id} ${next === "Y" ? "on" : "off"}`;
      const r = onVerify ? { ok: await onVerify(label, "list_active", list.list_id, next) } : await verifyApplied("list_active", list.list_id, next);
      setNote(r.ok === false ? "The dialer did not confirm" : null);
      if (r.ok === false && !onVerify) onError && onError(`${label}: the dialer still shows "${r.value ?? "?"}". Refresh the page and check again.`);
      onChanged && onChanged(list.list_id, next);
    } catch (e) { setNote(null); if (e.status === 401) return onLogout(); onError && onError(e.message); }
    finally { setBusy(false); }
  };
  const on = list.active === "Y";
  return (
    <>
      <Switch on={on} busy={busy} onChange={() => setAsk(true)}
        label={`Turn list ${list.list_name} ${on ? "off" : "on"}`} />
      {note && <div className="muted hint" role="status">{note}</div>}
      {ask && (on ? (
        <ConfirmModal title={`Turn list ${list.list_id} off?`}
          message={`Leads in "${list.list_name}" will not be called while the list is off. You can turn it back on anytime.`}
          confirmLabel="Turn list off" onCancel={() => setAsk(false)}
          onConfirm={() => { setAsk(false); apply("N"); }} />
      ) : (
        <ConfirmModal title={`Turn list ${list.list_id} on?`} safe
          message={`Leads in "${list.list_name}" will start being called as soon as its campaign${list.campaign_id ? ` (${list.campaign_id})` : ""} is dialing.`}
          confirmLabel="Turn list on" onCancel={() => setAsk(false)}
          onConfirm={() => { setAsk(false); apply("Y"); }} />
      ))}
    </>
  );
}

export function fmtDuration(s) {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60), sec = s % 60;
  if (m >= 60) { const h = Math.floor(m / 60); return `${h}h ${m % 60}m`; }
  return m > 0 ? `${m}m ${sec}s` : `${sec}s`;
}

export function fmtMMSS(s) {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60), sec = s % 60;
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}

// Build a CSV from column defs [{key,label}] and rows, and download it.
export function downloadCsv(filename, columns, rows) {
  const esc = (v) => {
    const s = v == null ? "" : String(v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const head = columns.map((c) => esc(c.label)).join(",");
  const body = (rows || []).map((r) => columns.map((c) => esc(r[c.key])).join(",")).join("\n");
  const blob = new Blob([head + "\n" + body], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

// Small reusable "Download CSV" button for a table.
export function DownloadBtn({ filename, columns, rows, disabled }) {
  return (
    <button className="btn-ghost inline" disabled={disabled || !rows || rows.length === 0}
      onClick={() => downloadCsv(filename, columns, rows)} title="Download this table as CSV">
      ⬇ CSV
    </button>
  );
}

export function ChangeNote() {
  return <div className="muted change-note">ℹ After each change the panel reads the value back from the dialer and says "applied in VICIdial" when it is there (usually at once; agents and bots pick it up within 30 seconds).</div>;
}

// ---- signed-in user, shared with every screen (role decides owner vs client wording) ----
export const AuthCtx = React.createContext(null);
export function useAuth() { return React.useContext(AuthCtx) || {}; }
export function useIsOwner() { return useAuth().role === "owner"; }
// who can bring back an archived item, worded for the reader
export function restoreNote(isOwner, where) {
  return isOwner ? `You can restore it in Owner area → Archived${where ? " (" + where + ")" : ""}.` : "Only your account manager can bring it back.";
}

// ---- B7: time zones. VICIdial stores server-local wall time without a zone. ----
const TZ = { display: "UTC", server: "UTC" };
export function setTimeZones(display, server) { TZ.display = display || server || "UTC"; TZ.server = server || "UTC"; }
export function displayTz() { return TZ.display; }
function zoneOffsetMin(utcMs, zone) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric",
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
    .formatToParts(new Date(utcMs)).filter((x) => x.type !== "literal").map((x) => [x.type, x.value]));
  return (Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - utcMs) / 60000;
}
// Intl gives "GMT+5" for zones without a US abbreviation; use the name people know.
const TZ_NAMES = { "Asia/Karachi": "PKT", "Asia/Kolkata": "IST", "Asia/Dubai": "GST", "Europe/London": null, "Asia/Manila": "PHT" };
export function tzShort(zone = TZ.display, when = new Date()) {
  if (TZ_NAMES[zone]) return TZ_NAMES[zone];
  try { return new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "short" }).formatToParts(when).find((x) => x.type === "timeZoneName").value; }
  catch { return zone; }
}
// "2026-12-23 08:31:02" (server time) or an ISO string with offset -> "2026-12-23 08:31 PKT" in the display zone
// server time ("2026-12-23 08:31:02", dialer zone) or ISO -> epoch ms; NaN if unreadable
export function tsMs(s) {
  if (!s) return NaN;
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(s).trim());
  if (!m) return Date.parse(s);
  const guess = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
  const ms = guess - zoneOffsetMin(guess, TZ.server) * 60000;
  return guess - zoneOffsetMin(ms, TZ.server) * 60000;
}
// "Today 8:54 AM", "Yesterday 6:02 PM", "Dec 21, 8:54 AM" (or "Dec 21, 2025, ..." for another year), in the display zone
export function fmtWhen(s) {
  const ms = tsMs(s);
  if (Number.isNaN(ms)) return s ? String(s) : "—";
  const day = (t) => new Intl.DateTimeFormat("en-CA", { timeZone: TZ.display, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(t));
  const time = new Intl.DateTimeFormat("en-US", { timeZone: TZ.display, hour: "numeric", minute: "2-digit" }).format(new Date(ms));
  const d = day(ms), now = Date.now();
  if (d === day(now)) return `Today ${time}`;
  if (d === day(now - 86400000)) return `Yesterday ${time}`;
  const sameYear = d.slice(0, 4) === day(now).slice(0, 4);
  const date = new Intl.DateTimeFormat("en-US", { timeZone: TZ.display, month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) }).format(new Date(ms));
  return `${date}, ${time}`;
}

export function fmtTs(s, { seconds = false, dateOnly = false } = {}) {
  if (!s) return "—";
  let ms;
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(String(s).trim());
  if (m) {
    const guess = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
    ms = guess - zoneOffsetMin(guess, TZ.server) * 60000;
    ms = guess - zoneOffsetMin(ms, TZ.server) * 60000;   // second pass for DST edges
  } else {
    ms = Date.parse(s);
    if (Number.isNaN(ms)) return String(s);
  }
  try {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: TZ.display, hourCycle: "h23", year: "numeric",
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(new Date(ms)).filter((x) => x.type !== "literal").map((x) => [x.type, x.value]));
    const d = `${p.year}-${p.month}-${p.day}`;
    if (dateOnly) return d;
    return `${d} ${p.hour}:${p.minute}${seconds ? ":" + p.second : ""} ${tzShort(TZ.display, new Date(ms))}`;
  } catch { return String(s); }
}

// ---- B5: after a change, read the value back from VICIdial until it matches ----
export async function verifyApplied(kind, item, expect, { extra = "", tries = 15, every = 2000 } = {}) {
  let last = null;
  for (let i = 0; i < tries; i++) {
    try {
      const r = await api(`/api/verify?kind=${encodeURIComponent(kind)}&item=${encodeURIComponent(item)}&extra=${encodeURIComponent(extra)}`);
      last = r.value;
      if (typeof expect === "function" ? expect(last) : String(last) === String(expect)) return { ok: true, value: last };
    } catch (e) { if (e.status === 401 || e.status === 403) return { ok: false, value: null, error: e.message }; }
    await new Promise((res) => setTimeout(res, every));
  }
  return { ok: false, value: last };
}
// shows "Checking the dialer…" / "Applied in VICIdial" / an error, for one change at a time
export function useApplyStatus() {
  const [st, setSt] = useState(null);   // {state: "pending"|"ok"|"fail", text}
  const owner = useIsOwner();
  const run = React.useCallback(async (label, kind, item, expect, opts) => {
    setSt({ state: "pending", text: `${label}: saved, checking that the dialer has it…` });
    const r = await verifyApplied(kind, item, expect, opts);
    setSt(r.ok ? { state: "ok", text: `${label}: applied in VICIdial.` }
      : { state: "fail", text: `${label}: the dialer still shows "${r.value ?? "?"}". ${r.error || (owner ? "Refresh the page; if it stays wrong, check the item in VICIdial admin and the change log." : "Refresh the page; if it stays wrong, tell your account manager.")}` });
    return r.ok;
  }, []);
  const node = st ? <div className={st.state === "fail" ? "error" : st.state === "ok" ? "ok-msg" : "pending-msg"} role="status">{st.text}</div> : null;
  return [run, node, setSt];
}

// D3: an empty state that says exactly what is missing. Owner: a link to the place that fixes it.
export function Missing({ client, owner, to = "owner", where }) {
  const a = useAuth();
  if (a.role === "owner") {
    return <div className="muted">{owner} {a.go && <button className="btn-link" onClick={() => a.go(to)}>Fix it in {where || "Owner area"} →</button>}</div>;
  }
  return <div className="muted">{client}</div>;
}
