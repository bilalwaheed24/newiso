import React, { useState, useEffect } from "react";
import { api } from "../api";

export function ConfirmModal({ title, message, confirmLabel, onConfirm, onCancel }) {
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
          <button className="btn-danger" onClick={onConfirm} autoFocus>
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
export function ListSwitch({ list, onChanged, onLogout, onError }) {
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState(false);
  const apply = async (next) => {
    setBusy(true);
    try {
      await api(`/api/lists/${list.list_id}/active`, { method: "POST", body: { active: next } });
      onChanged && onChanged(list.list_id, next);
    } catch (e) { if (e.status === 401) return onLogout(); onError && onError(e.message); }
    finally { setBusy(false); }
  };
  const on = list.active === "Y";
  return (
    <>
      <Switch on={on} busy={busy} onChange={() => (on ? setAsk(true) : apply("Y"))}
        label={`Turn list ${list.list_name} ${on ? "off" : "on"}`} />
      {ask && (
        <ConfirmModal title="Turn this list off?"
          message={`Leads in "${list.list_name}" will not be called while the list is off. You can turn it back on anytime.`}
          confirmLabel="Turn list off" onCancel={() => setAsk(false)}
          onConfirm={() => { setAsk(false); apply("N"); }} />
      )}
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
  return <div className="muted change-note">ℹ Changes apply within 30 seconds.</div>;
}
