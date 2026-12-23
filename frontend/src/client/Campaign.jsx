// One campaign: status card with Start/Stop (confirm + checks + "Saving…"), tabs.
import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { Pill, Confirm, useSaving, useData, Tile, num, dur, mmss, when, downloadFile, useTable, TableFoot, Chips, Search } from "./ui";
import { raText } from "./Home";

const STATE_CARD = { dialing: "on", noleads: "noleads", hours: "hours", off: "", nobody: "noleads", speed0: "noleads" };
const USER_WORDS = { call: "On a call", ready: "Waiting for a call", pause: "On a break", off: "Not signed in", turned_off: "Turned off" };

function sinceText(since) {
  if (!since) return "";
  return `${since.value === "Y" ? "Started" : "Stopped"} ${when(since.at)} by ${since.by}`;
}

export function Campaign({ id, tab: tab0, go, auth }) {
  const { data: c, err, load } = useData(`/api/campaigns/${encodeURIComponent(id)}/overview`, { every: 30000 });
  const [tab, setTab] = useState(tab0 || "overview");
  const [ask, setAsk] = useState(null);
  const sv = useSaving(load);
  if (err) return <><Crumb go={go} name={id} /><div className="cp-err" role="alert">{err}</div></>;
  if (!c) return <div className="cp-muted">Loading…</div>;
  const on = c.active === "Y";
  const busy = sv.saving("camp");

  const stopAsk = () => {
    const who = [];
    const u = c.users_signed_in, r = c.remote_agents_on;
    if (u) who.push(`${u} user${u > 1 ? "s" : ""}`);
    if (r) who.push(`${r} remote agent${r > 1 ? "s" : ""}`);
    setAsk({
      title: `Stop dialing ${c.campaign_name}?`, ok: "Stop dialing", tone: "red",
      text: `No new calls will go out. Calls already connected will finish normally.${who.length ? ` ${who.join(" and ")} will stop getting calls.` : ""}`,
      run: async () => {
        await api(`/api/campaigns/${encodeURIComponent(id)}/toggle`, { method: "POST", body: { active: "N" } });
        sv.run("camp", "Stop dialing", "campaign_active", id, "N");
      },
    });
  };
  const startAsk = async () => {
    let pf;
    try { pf = await api(`/api/campaigns/${encodeURIComponent(id)}/preflight`); } catch (e) { pf = { checks: [{ level: "stop", text: e.message }], can_start: false }; }
    setAsk({
      title: `Start dialing ${c.campaign_name}?`, ok: "Start dialing", tone: "green",
      text: "We checked the campaign first:", checks: pf.checks, okDisabled: !pf.can_start,
      after: pf.can_start ? null : "Fix the red items first, then try again.",
      run: async () => {
        await api(`/api/campaigns/${encodeURIComponent(id)}/toggle`, { method: "POST", body: { active: "Y" } });
        sv.run("camp", "Start dialing", "campaign_active", id, "Y");
      },
    });
  };

  const tabs = [["overview", "Overview"], ["lists", `Lists (${c.lists.length})`], ["ra", `Remote agents (${c.remote_agents.length})`],
    ["users", `Users (${c.users.length})`], ["settings", "Settings"], ["history", "History"]];
  const t = c.tiles;
  return (
    <>
      <Crumb go={go} name={c.campaign_name} />
      <div>
        <h1 className="cp-h1">{c.campaign_name}</h1>
        <p className="cp-sub">Campaign ID {c.campaign_id} · {c.kind}{c.calls_with ? ` · Calls with ${c.calls_with.toLowerCase()}` : ""}</p>
      </div>

      <section className={`cp-status ${busy ? "" : STATE_CARD[c.state]}`} aria-label="Status">
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <div className="cp-dot" aria-hidden="true" />
          <div>
            <div className="big">{busy ? "Saving…" : c.status}</div>
            <div style={{ fontSize: 14, color: "var(--ink2)", marginTop: 4 }}>{busy ? "Waiting for the dialer to confirm." : sinceText(c.since)}</div>
          </div>
        </div>
        <button type="button" className={`cp-btn big ${on ? "red" : "green"}`} disabled={busy} onClick={on ? stopAsk : startAsk}>
          {on ? "Stop dialing" : "Start dialing"}
        </button>
      </section>
      {sv.notes}

      <div className="cp-tabs" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} className={`cp-tab ${tab === k ? "on" : ""}`} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>

      {tab === "overview" && (
        <>
          <section className="cp-tiles three" aria-label="Today">
            <Tile label="Calls today" value={num(t.calls)} />
            <Tile label="People who talked" value={num(t.talked)} />
            <Tile label="Transfers" value={num(t.transfers)} />
            <Tile label="Call backs asked" value={num(t.callbacks)} />
            <Tile label="Dropped calls" value={`${t.drop_pct}%`} color={t.drop_pct > 3 ? "var(--red)" : undefined} />
            <Tile label="Leads ready to call" value={num(c.leads_left)} />
          </section>
          <section className="cp-card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
              <h2>Calls per hour today</h2><span className="cp-muted">{auth.display_tz && "Your time"}</span>
            </div>
            <Bars hours={c.hours} />
          </section>
          <section className="cp-card">
            <h2>Things you can do</h2>
            <div className="cp-actions">
              <Action t="Add leads" d="Upload a CSV file to this campaign" onClick={() => go("leads", { campaign: id })} />
              <Action t="Call a list again" d="Re-dial leads already called" onClick={() => setTab("lists")} />
              <Action t="Download today's calls" d="Excel / CSV of every call" onClick={() => {
                const day = c.day;
                downloadFile(`/api/reports/export?campaign=${encodeURIComponent(id)}&date_from=${day}&date_to=${day}`);
              }} />
              <Action t="Listen to recordings" d="Find a call by phone number" onClick={() => go("reports", { campaign: id, report: "rec" })} />
              <Action t="Call backs to make" d={`${num(t.callbacks)} people asked for a call back today`} onClick={() => go("reports", { campaign: id, report: "cb" })} />
              <Action t="Copy this campaign" d="Same settings, made OFF, no leads" onClick={() => go("campaigns", { copy: id })} />
            </div>
          </section>
        </>
      )}
      {tab === "lists" && <ListsTab c={c} load={load} go={go} />}
      {tab === "ra" && <RasTab c={c} go={go} />}
      {tab === "users" && <UsersTab c={c} go={go} />}
      {tab === "settings" && <SettingsTab c={c} load={load} />}
      {tab === "history" && <HistoryTab id={id} />}
      <Confirm ask={ask} onClose={() => setAsk(null)} />
    </>
  );
}

function Crumb({ go, name }) {
  return <div className="cp-crumb"><button type="button" onClick={() => go("home")}>Home</button> / {name}</div>;
}

function Action({ t, d, onClick }) {
  return <button type="button" className="cp-action" onClick={onClick}><div className="t">{t}</div><div className="d">{d}</div></button>;
}

function Bars({ hours }) {
  if (!hours.length) return <div className="cp-muted">No calls yet today.</div>;
  const max = Math.max(1, ...hours.map((h) => h.calls));
  return (
    <div className="cp-bars" role="img" aria-label={`Calls per hour: ${hours.map((h) => `${h.label} ${h.calls}`).join(", ")}`}>
      {hours.slice(-12).map((h) => (
        <div key={h.hour}>
          <span>{h.calls}</span>
          <div className="bar" style={{ height: `${Math.round((h.calls / max) * 110)}px` }} />
          <span>{h.label}</span>
        </div>
      ))}
    </div>
  );
}

export function useListActions(load) {
  const [ask, setAsk] = useState(null);
  const sv = useSaving(load);
  const toggle = (l) => {
    const on = l.active === "Y";
    setAsk({
      title: `${on ? "Turn off" : "Turn on"} ${l.list_name}?`, ok: on ? "Turn off" : "Turn on", tone: on ? "red" : "green",
      text: on ? "Leads in this list will not be called until you turn it on again." : "Leads in this list will start being called when the campaign is dialing.",
      run: async () => {
        await api(`/api/lists/${l.list_id}/active`, { method: "POST", body: { active: on ? "N" : "Y" } });
        sv.run(`l${l.list_id}`, `${on ? "Turn off" : "Turn on"} list ${l.list_id}`, "list_active", String(l.list_id), on ? "N" : "Y");
      },
    });
  };
  const again = (l) => setAsk({
    title: `Call ${l.list_name} again?`, ok: "Call again", tone: "",
    text: "Every lead in this list becomes ready to call again, also the ones already called. You can do this once a day per list.",
    run: async () => {
      await api(`/api/lists/${l.list_id}/reset`, { method: "POST" });
      load();
    },
  });
  return { ask, setAsk, sv, toggle, again, dialog: <Confirm ask={ask} onClose={() => setAsk(null)} /> };
}

function ListsTab({ c, load, go }) {
  const a = useListActions(load);
  return (
    <section className="cp-card flush">
      <div className="cp-bar"><h2 style={{ margin: 0, fontSize: 18 }}>Lists in this campaign</h2>
        <button type="button" className="cp-btn2" onClick={() => go("leads", { campaign: c.campaign_id })}>Upload more leads</button></div>
      <div style={{ padding: "0 14px" }}>{a.sv.notes}</div>
      <div className="cp-scroll">
        <table className="cp-table">
          <thead><tr><th>List</th><th>Status</th><th className="r">Leads left</th><th className="r">Total</th><th><span className="sr">Actions</span></th></tr></thead>
          <tbody>
            {c.lists.map((l) => (
              <tr key={l.list_id}>
                <td><b>{l.list_name}</b><div className="s">{l.list_id}</div></td>
                <td>{a.sv.saving(`l${l.list_id}`) ? <Pill kind="saving">Saving…</Pill> : <Pill kind={l.active === "Y" ? "on" : "off"}>{l.active === "Y" ? "On" : "Off"}</Pill>}</td>
                <td className="r">{num(l.leads_left)}</td>
                <td className="r">{num(l.total)}</td>
                <td className="r">
                  <button type="button" className={`cp-sm ${l.active === "Y" ? "danger" : ""}`} disabled={a.sv.saving(`l${l.list_id}`)} onClick={() => a.toggle(l)}>{l.active === "Y" ? "Turn off" : "Turn on"}</button>
                  <button type="button" className="cp-sm" onClick={() => a.again(l)}>Call again</button>
                </td>
              </tr>
            ))}
            {!c.lists.length && <tr><td colSpan={5} className="empty">No lists yet. Upload leads to make one.</td></tr>}
          </tbody>
        </table>
      </div>
      {a.dialog}
    </section>
  );
}

function RasTab({ c, go }) {
  return (
    <section className="cp-card flush">
      <div className="cp-bar"><h2 style={{ margin: 0, fontSize: 18 }}>Remote agents on this campaign</h2></div>
      <div className="cp-scroll">
        <table className="cp-table">
          <thead><tr><th>Remote agent</th><th>Status</th><th className="r">Lines</th><th className="r">Calls today</th><th><span className="sr">Manage</span></th></tr></thead>
          <tbody>
            {c.remote_agents.map((r) => (
              <tr key={r.id}>
                <td><b>Remote agent {r.user}</b></td>
                <td><Pill kind={r.state}>{r.state_words}</Pill></td>
                <td className="r">{r.lines}</td>
                <td className="r">{num(r.calls_today)}</td>
                <td className="r"><button type="button" className="cp-sm" onClick={() => go("remote")}>Manage</button></td>
              </tr>
            ))}
            {!c.remote_agents.length && <tr><td colSpan={5} className="empty">No remote agents on this campaign. Your account manager sets them up.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="cp-foot"><span>{raText(c)}</span></div>
    </section>
  );
}

const UFILTERS = [["all", "All", () => true], ["call", "On a call", (u) => u.state === "call"], ["ready", "Waiting", (u) => u.state === "ready"],
  ["pause", "On a break", (u) => u.state === "pause"], ["off", "Not signed in", (u) => u.state === "off" || u.state === "turned_off"]];
const PILL = { call: "call", ready: "ready", pause: "pause", off: "off", turned_off: "turned_off" };
function UsersTab({ c, go }) {
  const t = useTable(c.users, { match: (u) => `${u.user} ${u.full_name}`, filters: UFILTERS });
  return (
    <section className="cp-card flush">
      <div className="cp-bar"><Chips items={t.chips} value={t.f} onChange={t.setF} /><Search value={t.q} onChange={t.setQ} placeholder="Search users" id="cu-q" /></div>
      <div className="cp-scroll">
        <table className="cp-table">
          <thead><tr><th>User</th><th>Right now</th><th className="r">Calls today</th><th className="r">Talk time</th></tr></thead>
          <tbody>
            {t.shown.map((u) => (
              <tr key={u.user}>
                <td><b>{u.full_name || u.user}</b><div className="s">{u.user}</div></td>
                <td><Pill kind={PILL[u.state]}>{USER_WORDS[u.state]}{u.since && u.state !== "off" ? ` · ${mmss(u.since)}` : ""}</Pill></td>
                <td className="r">{num(u.calls_today)}</td>
                <td className="r">{dur(u.talk_sec_today)}</td>
              </tr>
            ))}
            {!t.shown.length && <tr><td colSpan={4} className="empty">{c.users.length ? "No user matches." : "No user has worked on this campaign today."}</td></tr>}
          </tbody>
        </table>
      </div>
      <TableFoot t={t} noun="users" extra={<button type="button" className="cp-link" onClick={() => go("users")}>All users</button>} />
    </section>
  );
}

function Value({ label, value, note, id }) {
  return (
    <div className="cp-field">
      <span className="cp-label" id={id}>{label}</span>
      <div className="cp-value" aria-labelledby={id}>{value}</div>
      {note && <span className="h">{note}</span>}
    </div>
  );
}

const SPEED_WORD = (v) => (v <= 0 ? "not dialing" : v <= 1 ? "slow" : v >= 2 ? "fast" : "normal");

function SettingsTab({ c, load }) {
  const [meta, setMeta] = useState(null);
  const [level, setLevel] = useState(String(c.dial_level));
  const [tries, setTries] = useState("");
  const [ask, setAsk] = useState(null);
  const [msg, setMsg] = useState(null);
  const sv = useSaving(load);
  const id = c.campaign_id;
  const fetchMeta = useCallback(async () => {
    const [list, hours, redial] = await Promise.all([
      api("/api/campaigns").catch(() => []), api(`/api/campaigns/${encodeURIComponent(id)}/calling-hours`).catch(() => null),
      api(`/api/campaigns/${encodeURIComponent(id)}/redial`).catch(() => null)]);
    const me = list.find((x) => x.campaign_id === id) || {};
    setMeta({ dmin: me.dial_min, dmax: me.dial_max, locked: me.locked, hours, redial });
    const act = redial && redial.rules.filter((r) => r.active);
    setTries(act && act.length ? String(Math.max(...act.map((r) => r.attempts))) : "0");
  }, [id]);
  useEffect(() => { fetchMeta(); }, [fetchMeta]);
  if (!meta) return <div className="cp-muted">Loading…</div>;
  const cur = Number(c.dial_level) || 0;
  const steps = [];
  if (meta.dmin != null && meta.dmax != null) for (let v = meta.dmin; v <= meta.dmax + 1e-9; v += 0.5) steps.push(Math.round(v * 10) / 10);
  const lim = meta.redial && meta.redial.limits;
  const canRedial = !!(meta.redial && meta.redial.editable && lim);
  const activeRules = meta.redial ? meta.redial.rules.filter((r) => r.active) : [];
  const curTries = activeRules.length ? Math.max(...activeRules.map((r) => r.attempts)) : 0;
  const days = meta.hours && meta.hours.days && meta.hours.days.length ? meta.hours.days : null;
  const hoursText = days ? (days.every((d) => d.text === days[0].text)
    ? `${days[0].text === "All day" ? "All day" : days[0].text.replace(" - ", " – ")}, every day`
    : days.map((d) => `${d.day.slice(0, 3)} ${d.text}`).join(" · ")) : "Not set — ask your account manager";
  const cid = (c.caller_id || "").trim();
  const cidText = !cid || /^0+$/.test(cid) ? "Not set yet (the carrier's number is shown)" : cid;
  const triesText = !meta.redial ? "—" : curTries
    ? `Up to ${curTries} more time${curTries > 1 ? "s" : ""} (${activeRules.map((r) => r.label.toLowerCase()).join(", ")})`
    : "No — each number is called once";
  const save = () => {
    const changes = [];
    if (Number(level) !== cur) changes.push(`dial speed ${cur} → ${level}`);
    if (canRedial && Number(tries) !== curTries) changes.push(Number(tries) ? `call the same number again up to ${tries} times` : "call each number once");
    if (!changes.length) { setMsg({ ok: true, text: "Nothing changed." }); return; }
    setAsk({
      title: `Save settings for ${c.campaign_name}?`, ok: "Save settings",
      text: `This changes: ${changes.join("; ")}. It takes effect within a minute, also while the campaign is dialing.`,
      run: async () => {
        if (Number(level) !== cur) {
          await api(`/api/campaigns/${encodeURIComponent(id)}/dial-level`, { method: "POST", body: { level: Number(level) } });
          sv.run("lvl", "Dial speed", "campaign_dial_level", id, (v) => Number(v) === Number(level));
        }
        if (canRedial && Number(tries) !== curTries) {
          const n = Number(tries);
          await api(`/api/campaigns/${encodeURIComponent(id)}/redial`, { method: "PUT", body: { rules: meta.redial.rules.map((r) => ({
            key: r.key, active: n > 0, hours: Math.max(lim.min_hours, r.hours || lim.min_hours), attempts: Math.max(1, Math.min(n || 1, lim.max_attempts)) })) } });
          setMsg({ ok: true, text: "Call-again rule saved." });
          fetchMeta();
        }
      },
    });
  };
  const canChange = (steps.length || canRedial) && !meta.locked;
  return (
    <section className="cp-card" style={{ display: "flex", flexDirection: "column", gap: 18, maxWidth: 640 }}>
      <h2 style={{ margin: 0 }}>Settings</h2>
      {meta.locked && <div className="cp-info">Your account manager has locked this campaign. Settings can't be changed now.</div>}
      {steps.length && !meta.locked ? (
        <div className="cp-field">
          <label htmlFor="st-level">Dial speed</label>
          <select id="st-level" value={level} onChange={(e) => setLevel(e.target.value)}>
            {!steps.includes(cur) && <option value={cur}>{cur} – {SPEED_WORD(cur)} (now, outside your range)</option>}
            {steps.map((v) => <option key={v} value={v}>{v} – {SPEED_WORD(v)}{v === cur ? " (now)" : ""}</option>)}
          </select>
          <span className="h">Your account allows {meta.dmin} to {meta.dmax}.{cur <= 0 ? " At 0 the campaign does not dial: pick a speed." : ""}</span>
        </div>
      ) : <Value id="st-level" label="Dial speed" value={`${cur} – ${SPEED_WORD(cur)}`}
          note={meta.dmin != null ? `Your account allows ${meta.dmin} to ${meta.dmax}.` : "Set by your account manager."} />}
      <Value id="st-hours" label="Calling hours" value={hoursText}
        note="Customer's local time. Calls only go out inside these hours. To change them, ask your account manager." />
      {canRedial && !meta.locked ? (
        <div className="cp-field">
          <label htmlFor="st-tries">Call the same number again</label>
          <select id="st-tries" value={tries} onChange={(e) => setTries(e.target.value)}>
            <option value="0">No, call each number once</option>
            {Array.from({ length: lim.max_attempts }, (_, i) => i + 1).map((n) => (
              <option key={n} value={n}>Up to {n} more time{n > 1 ? "s" : ""} (busy, no answer, machine)</option>))}
          </select>
          <span className="h">At least {lim.min_hours} hour{lim.min_hours !== 1 ? "s" : ""} between two calls to the same number. Your account allows up to {lim.max_attempts}.</span>
        </div>
      ) : <Value id="st-tries" label="Call the same number again" value={triesText} note="Set by your account manager." />}
      <Value id="st-cid" label="Caller ID shown to customers" value={cidText} note="Set by your account manager." />
      {sv.notes}
      {msg && <div className={msg.ok ? "cp-ok" : "cp-err"} role="status">{msg.text}</div>}
      {canChange && <div><button type="button" className="cp-btn" onClick={save}>Save settings</button></div>}
      <Confirm ask={ask} onClose={() => setAsk(null)} />
    </section>
  );
}

function HistoryTab({ id }) {
  const { data, err } = useData(`/api/campaigns/${encodeURIComponent(id)}/changes`);
  const [page, setPage] = useState(1);
  if (err) return <div className="cp-err">{err}</div>;
  if (!data) return <div className="cp-muted">Loading…</div>;
  const pages = Math.max(1, Math.ceil(data.length / 25));
  const shown = data.slice((page - 1) * 25, page * 25);
  return (
    <section className="cp-card">
      <h2>What changed</h2>
      {shown.map((e, i) => (
        <div key={i} className="cp-hist"><div className="cp-muted" style={{ fontSize: 14 }}>{when(e.at)}</div><div><b>{e.who}</b> {e.what}.</div></div>
      ))}
      {!data.length && <div className="cp-muted">Nothing has changed yet.</div>}
      {pages > 1 && <div className="cp-foot" style={{ padding: "12px 0 0" }}><span>{data.length} changes</span>
        <span className="cp-pager"><button className="cp-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Previous</button>
          <span>Page {page} of {pages}</span><button className="cp-sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next ›</button></span></div>}
    </section>
  );
}
