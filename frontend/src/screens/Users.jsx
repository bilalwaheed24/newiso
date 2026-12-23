import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { ConfirmModal, DownloadBtn, ChangeNote, useApplyStatus, fmtTs } from "../components/common";

export function Users({ auth, onLogout }) {
  const isOwner = auth.role === "owner";
  const [users, setUsers] = useState(null);
  const [groups, setGroups] = useState([]);
  const [limits, setLimits] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ user: "", password: "", full_name: "", user_level: 1, user_group: "", email: "", mobile: "" });

  const load = useCallback(async () => {
    setErr("");
    try {
      setUsers(await api("/api/users"));
      setGroups(await api("/api/user_groups"));
      if (isOwner) setLimits(await api("/api/owner/agent-limits"));
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  }, [onLogout, isOwner]);
  useEffect(() => { load(); }, [load]);

  const [verify, applyNode] = useApplyStatus();
  const act = async (fn) => {
    setBusy(true); setErr(""); setMsg("");
    try { await fn(); await load(); }
    catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(false); }
  };

  const addAgent = () => act(async () => {
    await api("/api/users", { method: "POST", body: { ...form, user_level: Number(form.user_level) } });
    setMsg(`Agent ${form.user} added. They must set their own password on first login.`);
    setForm({ user: "", password: "", full_name: "", user_level: 1, user_group: "", email: "", mobile: "" });
  });
  const [ask, setAsk] = useState(null);
  const [copyFrom, setCopyFrom] = useState(null);
  const [copyForm, setCopyForm] = useState({ user: "", full_name: "", password: "" });
  const doCopy = () => act(async () => {
    const r = await api(`/api/users/${encodeURIComponent(copyFrom.user)}/copy`, { method: "POST", body: copyForm });
    setMsg(`Agent ${r.user} created with the same settings as ${copyFrom.user}. They must choose their own password at the first sign-in.`);
    setCopyFrom(null); setCopyForm({ user: "", full_name: "", password: "" });
  });
  const doToggle = (u) => act(async () => {
    await api(`/api/users/${encodeURIComponent(u.user)}/${u.active === "Y" ? "disable" : "enable"}`, { method: "POST" });
    const next = u.active === "Y" ? "N" : "Y";
    await verify(next === "N" ? `${u.user} disabled` : `${u.user} enabled again`, "user_active", u.user, next);
  });
  const toggleActive = (u) => {
    if (u.active !== "Y") return doToggle(u);
    setAsk({ title: `Disable ${u.full_name || u.user}?`,
      message: "They will not be able to sign in or take calls until you enable them again.",
      label: "Disable", run: () => doToggle(u) });
  };
  const resetPw = (u) => {
    const p = window.prompt(`New password for ${u.user} (at least 8 characters, not the user ID).\nTheir current password will stop working, and they must choose their own password at the next sign-in.`);
    if (!p) return;
    act(async () => { await api(`/api/users/${encodeURIComponent(u.user)}/reset-password`, { method: "POST", body: { password: p } }); setMsg(`Password reset for ${u.user}.`); });
  };
  const assign = (u) => {
    const g = window.prompt(`Move ${u.user} to user group (blank = keep ${u.user_group}):`, u.user_group);
    if (g === null) return;
    act(async () => { await api(`/api/users/${encodeURIComponent(u.user)}/assign`, { method: "POST", body: { user_group: g } }); setMsg(`${u.user} reassigned.`); });
  };
  const setLimit = (g) => {
    const v = window.prompt(`Max agents for group ${g.user_group} (currently ${g.max_agents ?? "unlimited"}):`, g.max_agents ?? "");
    if (v === null || v === "") return;
    act(async () => { await api("/api/owner/agent-limits", { method: "PUT", body: { user_group: g.user_group, max_agents: Number(v) } }); setMsg(`Limit set for ${g.user_group}.`); });
  };

  return (
    <div>
      <h1 className="page-title">Users</h1>
      <ChangeNote />
      {copyFrom && (
        <div className="card" style={{ marginBottom: 14 }}>
          <h2 className="sub">New agent with the same settings as {copyFrom.full_name || copyFrom.user}</h2>
          <div className="filters">
            <div><label>New username</label><input maxLength={20} value={copyForm.user} onChange={(e) => setCopyForm({ ...copyForm, user: e.target.value })} /></div>
            <div><label>Full name</label><input value={copyForm.full_name} onChange={(e) => setCopyForm({ ...copyForm, full_name: e.target.value })} /></div>
            <div><label>First password</label><input type="password" autoComplete="new-password" value={copyForm.password} onChange={(e) => setCopyForm({ ...copyForm, password: e.target.value })} /></div>
          </div>
          <div className="modal-actions">
            <button className="btn-ghost" onClick={() => setCopyFrom(null)}>Cancel</button>
            <button className="btn-primary inline" disabled={busy || !copyForm.user || !copyForm.full_name || !copyForm.password} onClick={doCopy}>Create agent</button>
          </div>
        </div>
      )}
      {ask && <ConfirmModal title={ask.title} message={ask.message} confirmLabel={ask.label}
        onCancel={() => setAsk(null)} onConfirm={() => { const a = ask; setAsk(null); a.run(); }} />}
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok-msg">{msg}</div>}
      {applyNode}

      <div className="card">
        <h2 className="sub">Add agent</h2>
        <div className="filters">
          <div><label>Username</label><input value={form.user} onChange={(e) => setForm({ ...form, user: e.target.value })} /></div>
          <div><label>Password</label><input value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></div>
          <div><label>Full name</label><input value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></div>
          <div><label>Email</label><input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></div>
          <div><label>Mobile</label><input value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} /></div>
          {isOwner && <div><label>Level (1-7)</label><input type="number" min="1" max="7" value={form.user_level} onChange={(e) => setForm({ ...form, user_level: e.target.value })} /></div>}
          {isOwner && <div><label>User group</label>
            <select value={form.user_group} onChange={(e) => setForm({ ...form, user_group: e.target.value })}>
              <option value="">— choose —</option>
              {groups.map((g) => <option key={g.user_group} value={g.user_group}>{g.user_group}{g.group_name ? ` (${g.group_name})` : ""}</option>)}
            </select></div>}
        </div>
        <button className="btn-primary inline" disabled={busy || !form.user || !form.password || !form.full_name || (isOwner && !form.user_group)} onClick={addAgent}>
          {busy ? "Saving…" : "Add agent"}
        </button>
        {!isOwner && <div className="muted" style={{ marginTop: 8 }}>New agents join your group ({auth.user_group || "—"}) as level 1.</div>}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <div className="row-between">
          <h2 className="sub">Agents</h2>
          <DownloadBtn filename="users.csv" rows={users || []}
            columns={[{ key: "user", label: "User" }, { key: "full_name", label: "Name" },
              { key: "email", label: "Email" }, { key: "mobile_number", label: "Mobile" },
              { key: "user_level", label: "Level" }, { key: "user_group", label: "Group" },
              { key: "last_login", label: "Last login" }, { key: "last_ip", label: "Last IP" },
              { key: "active", label: "Active" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr><th>User</th><th>Name</th><th>Email</th><th>Mobile</th><th>Level</th><th>Group</th><th>Last login</th><th>Active</th><th>Actions</th></tr></thead>
            <tbody>
              {users && users.map((u) => (
                <tr key={u.user}>
                  <td>{u.user}</td><td>{u.full_name}</td>
                  <td className="muted">{u.email || "—"}</td>
                  <td className="muted">{u.mobile_number || "—"}</td>
                  <td className="num">{u.user_level}</td>
                  <td className="muted">{u.user_group}</td>
                  <td className="muted">{u.last_login ? <span title={u.last_ip ? `from ${u.last_ip}` : ""}>{fmtTs(u.last_login)}</span> : "—"}</td>
                  <td><span className={`badge ${u.active === "Y" ? "on" : "off"}`}>{u.active === "Y" ? "on" : "off"}</span></td>
                  <td className="actions">
                    {u.user === auth.user ? <span className="muted">This is you</span> : (<>
                    <button className="btn-ghost" disabled={busy} onClick={() => toggleActive(u)}>{u.active === "Y" ? "Disable" : "Enable"}</button>
                    <button className="btn-ghost" disabled={busy} onClick={() => resetPw(u)}>Reset pw</button>
                    {(isOwner || u.user_level < 7) && <button className="btn-ghost" disabled={busy} onClick={() => setCopyFrom(u)} title="New agent with the same settings">Copy</button>}
                    </>)}
                    {isOwner && <button className="btn-ghost" disabled={busy} onClick={() => assign(u)}>Assign</button>}
                  </td>
                </tr>
              ))}
              {users && users.length === 0 && <tr><td colSpan={9} className="muted">No agents yet. Add your first agent above.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      {isOwner && limits && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2 className="sub">Agent limits per group</h2>
          <div className="table-scroll">
            <table className="mini">
              <thead><tr><th>Group</th><th className="num">Current</th><th className="num">Max</th><th></th></tr></thead>
              <tbody>
                {limits.map((g) => (
                  <tr key={g.user_group}>
                    <td>{g.user_group} <span className="muted">{g.group_name}</span></td>
                    <td className="num">{g.current_agents}</td>
                    <td className="num">{g.max_agents ?? "∞"}</td>
                    <td><button className="btn-ghost" disabled={busy} onClick={() => setLimit(g)}>Set limit</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
