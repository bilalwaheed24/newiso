// Users: people who sign in to the VICIdial agent screen. Add, new one-time password, turn off/on.
import React, { useState, useEffect } from "react";
import { api } from "../api";
import { Pill, Chips, Search, useTable, TableFoot, useData, Head, Confirm, Dialog, useSaving, num, dur, mmss } from "./ui";

const WORDS = { call: "On a call", ready: "Waiting for a call", pause: "On a break", off: "Not signed in", turned_off: "Turned off" };
const FILTERS = [["all", "All", () => true], ["call", "On a call", (u) => u.state === "call"], ["ready", "Waiting", (u) => u.state === "ready"],
  ["pause", "On a break", (u) => u.state === "pause"], ["off", "Not signed in", (u) => u.state === "off"], ["turned_off", "Turned off", (u) => u.state === "turned_off"]];

export function Users() {
  const { data, err, load } = useData("/api/users/live", { every: 15000 });
  const [ask, setAsk] = useState(null);
  const [secret, setSecret] = useState(null);
  const sv = useSaving(load);
  const rows = data ? data.users : null;
  const t = useTable(rows, { match: (u) => `${u.user} ${u.full_name} ${u.campaign_name || ""}`, filters: FILTERS });
  if (err) return <div className="cp-err" role="alert">{err}</div>;
  if (!data) return <div className="cp-muted">Loading…</div>;
  const name = (u) => u.full_name || u.user;
  const newPw = (u) => setAsk({
    title: `Give ${name(u)} a new password?`, ok: "Make password",
    text: `We make a one-time password and show it to you once. Give it to ${name(u)}; the old password stops working now.`,
    run: async () => {
      const r = await api(`/api/users/${encodeURIComponent(u.user)}/one-time-password`, { method: "POST" });
      setSecret({ user: u.user, name: name(u), pw: r.one_time_password });
    },
  });
  const toggle = (u) => {
    const on = u.active === "Y";
    setAsk({
      title: `${on ? "Turn off" : "Turn on"} ${name(u)}?`, ok: on ? "Turn off" : "Turn on", tone: on ? "red" : "green",
      text: on ? (u.state === "call" ? `${name(u)} is on a call right now. The call finishes, then they cannot sign in again until you turn them back on.`
        : `${name(u)} cannot sign in until you turn them back on.`) : `${name(u)} can sign in to the agent screen again.`,
      run: async () => {
        await api(`/api/users/${encodeURIComponent(u.user)}/${on ? "disable" : "enable"}`, { method: "POST" });
        sv.run(`u${u.user}`, `${on ? "Turn off" : "Turn on"} ${name(u)}`, "user_active", u.user, on ? "N" : "Y");
      },
    });
  };
  const full = data.max_users != null && data.users_used >= data.max_users;
  return (
    <>
      <Head title="Users" sub="People who sign in to the VICIdial agent screen and take calls." />
      <AddUser next={data.next_user_id} full={full} used={data.users_used} max={data.max_users}
        onAdded={(r) => { setSecret({ user: r.user, name: r.full_name, pw: r.one_time_password, isNew: true }); load(); }} />
      {sv.notes}
      <section className="cp-card flush">
        <div className="cp-bar"><Chips items={t.chips} value={t.f} onChange={t.setF} /><Search value={t.q} onChange={t.setQ} placeholder="Search" id="users-q" /></div>
        <div className="cp-scroll">
          <table className="cp-table">
            <thead><tr><th>User</th><th>Right now</th><th>Campaign</th><th className="r">Calls today</th><th className="r">Talk time</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>
              {t.shown.map((u) => (
                <tr key={u.user}>
                  <td><b>{name(u)}</b><div className="s">User ID {u.user}</div></td>
                  <td>{sv.saving(`u${u.user}`) ? <Pill kind="saving">Saving…</Pill>
                    : <Pill kind={u.state}>{WORDS[u.state]}{u.state === "pause" && u.pause_code ? ` · ${u.pause_code}` : ""}{u.since && !["off", "turned_off"].includes(u.state) ? ` · ${mmss(u.since)}` : ""}</Pill>}</td>
                  <td>{u.campaign_name || "—"}</td>
                  <td className="r">{num(u.calls_today)}</td>
                  <td className="r">{dur(u.talk_sec_today)}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    <button type="button" className="cp-sm" onClick={() => newPw(u)}>New password</button>
                    <button type="button" className={`cp-sm ${u.active === "Y" ? "danger" : ""}`} disabled={sv.saving(`u${u.user}`) || (u.active !== "Y" && full)}
                      onClick={() => toggle(u)}>{u.active === "Y" ? "Turn off" : "Turn on"}</button>
                  </td>
                </tr>
              ))}
              {!t.shown.length && <tr><td colSpan={6} className="empty">{rows.length ? "No user matches." : "You have no users yet. Add one above."}</td></tr>}
            </tbody>
          </table>
        </div>
        <TableFoot t={t} noun="users" />
      </section>
      <Confirm ask={ask} onClose={() => setAsk(null)} />
      {secret && (
        <Dialog title="One-time password" onClose={() => setSecret(null)}>
          <h2>{secret.isNew ? `${secret.name} is added` : `New password for ${secret.name}`}</h2>
          <p>User ID <b>{secret.user}</b>. Password, shown only now:</p>
          <div className="cp-secret" aria-label="One-time password">{secret.pw}</div>
          <p className="cp-muted">Give it to {secret.name} in person or by phone. They sign in to the VICIdial agent screen with it. We do not keep a copy, so if it is lost make a new one.</p>
          <div className="btns">
            <button type="button" className="cp-btn2" onClick={() => navigator.clipboard && navigator.clipboard.writeText(secret.pw)}>Copy</button>
            <button type="button" className="cp-btn" onClick={() => setSecret(null)}>Done</button>
          </div>
        </Dialog>
      )}
    </>
  );
}

function AddUser({ next, full, used, max, onAdded }) {
  const [id, setId] = useState(next || "");
  const [nm, setNm] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { setId(next || ""); }, [next]);
  const add = async () => {
    setBusy(true); setErr("");
    try {
      const r = await api("/api/users/quick-add", { method: "POST", body: { user: id.trim(), full_name: nm.trim() } });
      onAdded({ ...r, user: id.trim(), full_name: nm.trim() });
      setNm("");
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <section className="cp-card">
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 14 }}>
        <h2 style={{ margin: 0 }}>Add a user</h2>
        {max != null && (
          <div style={{ display: "flex", alignItems: "center", gap: 12, flex: "0 1 320px" }}>
            <span style={{ fontSize: 14, whiteSpace: "nowrap" }}><b>{used}</b> of {max} users allowed</span>
            <div className="cp-meter" aria-hidden="true"><div style={{ width: `${Math.min(100, (used / max) * 100)}%` }} /></div>
          </div>
        )}
      </div>
      {full ? <div className="cp-info">You have {used} of {max} users. Turn one off or ask your account manager for more.</div> : (
        <div className="cp-row">
          <div className="cp-field" style={{ flex: "0 1 160px" }}><label htmlFor="au-id">User ID</label>
            <input id="au-id" value={id} inputMode="numeric" maxLength={9} onChange={(e) => setId(e.target.value.replace(/\D/g, ""))} /></div>
          <div className="cp-field" style={{ flex: "1 1 220px" }}><label htmlFor="au-name">Full name</label>
            <input id="au-name" value={nm} maxLength={50} placeholder="e.g. Ali Raza" onChange={(e) => setNm(e.target.value)} /></div>
          <button type="button" className="cp-btn" disabled={busy || id.length < 2 || nm.trim().length < 2} onClick={add}>{busy ? "Adding…" : "Add user"}</button>
        </div>
      )}
      <div className="cp-muted" style={{ marginTop: 10 }}>The user can take calls on any of your campaigns. We make a one-time password and show it once.</div>
      {err && <div className="cp-err" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </section>
  );
}
