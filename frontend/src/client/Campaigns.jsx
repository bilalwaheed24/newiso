// Campaigns list + New campaign wizard (Name → Hours & speed → Leads → Check). New campaigns are always made OFF.
import React, { useState, useEffect } from "react";
import { api } from "../api";
import { Pill, Chips, Search, useTable, TableFoot, useData, Head, Plus, Confirm, Dialog, num } from "./ui";

const FILTERS = [
  ["all", "All", () => true],
  ["dialing", "Dialing", (c) => c.state === "dialing" || c.state === "noleads"],
  ["off", "Off", (c) => c.state === "off"],
];
const HOURS_WORDS = { "24hours": "All day", "9am-9pm": "9 AM – 9 PM", "9am-5pm": "9 AM – 5 PM", "12pm-9pm": "12 PM – 9 PM" };

export function Campaigns({ go, openCampaign, wizard, copy }) {
  const home = useData("/api/home");
  const opts = useData("/api/campaigns/new/options");
  const [wiz, setWiz] = useState(!!wizard);
  const [ask, setAsk] = useState(null);
  const [copyOf, setCopyOf] = useState(null);
  const [msg, setMsg] = useState(null);
  const rows = home.data ? home.data.campaigns : null;
  const t = useTable(rows, { match: (c) => `${c.campaign_name} ${c.campaign_id}`, filters: FILTERS });
  useEffect(() => {
    if (copy && rows) { const c = rows.find((x) => x.campaign_id === copy); if (c) setCopyOf(c); }
  }, [copy, rows]);
  if (home.err) return <div className="cp-err" role="alert">{home.err}</div>;
  if (!rows || !opts.data) return <div className="cp-muted">Loading…</div>;
  const o = opts.data;
  const full = o.max_campaigns != null && o.campaigns_used >= o.max_campaigns;
  const range = o.templates.find((x) => x.dial_min != null);
  const archive = (c) => setAsk({
    title: `Archive ${c.campaign_name}?`, ok: "Archive", tone: "red",
    text: "The campaign is turned off and hidden from your lists. Its calls, leads and recordings are kept, and your account manager can bring it back.",
    run: async () => {
      await api("/api/archive", { method: "POST", body: { kind: "campaign", item_id: c.campaign_id } });
      setMsg(`${c.campaign_name} is archived.`);
      home.load(); opts.load();
    },
  });
  return (
    <>
      <Head title="Campaigns" sub="Make a new campaign, or open one to change its settings.">
        <button type="button" className="cp-btn big" disabled={full} onClick={() => setWiz(true)}><Plus />New campaign</button>
      </Head>
      <section className="cp-card" style={{ display: "flex", flexWrap: "wrap", gap: 24, alignItems: "center" }}>
        <div style={{ minWidth: 150 }}>
          <div className="cp-muted" style={{ fontSize: 14 }}>Campaigns</div>
          <div style={{ fontSize: 30, fontWeight: 700 }}>{o.campaigns_used ?? rows.length} <small style={{ fontSize: 16, color: "var(--muted)", fontWeight: 500 }}>{o.max_campaigns != null ? `of ${o.max_campaigns} allowed` : ""}</small></div>
          {full && <div className="cp-muted">You have reached your limit. Archive one or ask your account manager.</div>}
        </div>
        <div className="cp-can" style={{ flex: "1 1 420px" }}>
          <div><b style={{ color: "var(--green)" }}>✓ You can change</b><div style={{ marginTop: 4 }}>Name, calling hours (when you make it), dial speed{range ? ` (${range.dial_min}–${range.dial_max})` : ""}, how often a number is called, which lists it uses, start / stop</div></div>
          <div><b>🔒 Your account manager sets</b><div style={{ marginTop: 4 }}>Phone line (carrier), caller ID, dial method, recording, remote agent lines limit</div></div>
        </div>
      </section>
      {msg && <div className="cp-ok" role="status">{msg}</div>}
      <section className="cp-card flush">
        <div className="cp-bar"><Chips items={t.chips} value={t.f} onChange={t.setF} /><Search value={t.q} onChange={t.setQ} placeholder="Search" id="camp-q" /></div>
        <div className="cp-scroll">
          <table className="cp-table compact">
            <thead><tr><th>Campaign</th><th>Status</th><th>Calls with</th><th>Calling hours</th><th className="r">Dial speed</th><th className="r">Lists on</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>
              {t.shown.map((c) => (
                <tr key={c.campaign_id}>
                  <td><button type="button" className="name" onClick={() => openCampaign(c.campaign_id)}>{c.campaign_name}</button><div className="s">{c.campaign_id}</div></td>
                  <td><Pill kind={c.state}>{c.status}</Pill></td>
                  <td>{(c.calls_with || (c.remote_agents ? "Remote agents" : "Users")).replace(" (AI bots)", "")}</td>
                  <td>{HOURS_WORDS[c.call_time] || "Custom hours"}</td>
                  <td className="r">{c.dial_level}</td>
                  <td className="r">{c.lists_on} of {c.lists}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    <button type="button" className="cp-sm" onClick={() => openCampaign(c.campaign_id)}>Open</button>
                    <button type="button" className="cp-sm" disabled={full} onClick={() => setCopyOf(c)}>Copy</button>
                    <button type="button" className="cp-sm danger" onClick={() => archive(c)}>Archive</button>
                  </td>
                </tr>
              ))}
              {!t.shown.length && <tr><td colSpan={7} className="empty">{rows.length ? "No campaign matches." : "You have no campaigns yet. Make one with New campaign."}</td></tr>}
            </tbody>
          </table>
        </div>
        <TableFoot t={t} noun="campaigns" />
      </section>
      <Confirm ask={ask} onClose={() => setAsk(null)} />
      {copyOf && <CopyDialog c={copyOf} onClose={() => setCopyOf(null)} onDone={(id) => { setCopyOf(null); openCampaign(id); }} />}
      {wiz && <Wizard o={o} onClose={() => { setWiz(false); home.load(); opts.load(); }} openCampaign={openCampaign} go={go} />}
    </>
  );
}

function CopyDialog({ c, onClose, onDone }) {
  const [name, setName] = useState(`${c.campaign_name} copy`);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = async () => {
    setBusy(true); setErr("");
    try {
      const r = await api(`/api/campaigns/${encodeURIComponent(c.campaign_id)}/copy`, { method: "POST", body: { campaign_name: name.trim() } });
      onDone(r.campaign_id);
    } catch (e) { setErr(e.message); setBusy(false); }
  };
  return (
    <Dialog title={`Copy ${c.campaign_name}?`} onClose={busy ? null : onClose}>
      <h2>Copy {c.campaign_name}?</h2>
      <p>A new campaign is made with the same settings, OFF, with no leads.</p>
      <div className="cp-field"><label htmlFor="copy-name">Name of the new campaign</label>
        <input id="copy-name" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} /></div>
      {err && <div className="cp-err" role="alert">{err}</div>}
      <div className="btns">
        <button type="button" className="cp-btn2" onClick={onClose} disabled={busy}>Cancel</button>
        <button type="button" className="cp-btn" onClick={run} disabled={busy || name.trim().length < 2}>{busy ? "Working…" : "Copy"}</button>
      </div>
    </Dialog>
  );
}

const KINDS = [["Remote agents (AI bots)", "Your bots take the calls. Fastest to start."],
  ["Users only", "People sign in to the agent screen and take the calls."],
  ["Remote agents + users", "Bots take calls, users help when it is busy."]];
const LEADS = [["upload", "Upload a new file after creating", "We take you to Leads with this campaign picked."],
  ["move", "Use an existing list", "Pick one of your lists that is OFF."],
  ["later", "Add leads later", "The campaign waits with no leads."]];

function Wizard({ o, onClose, openCampaign, go }) {
  const [step, setStep] = useState(1);
  const [f, setF] = useState({ name: "", tpl: o.templates[0] ? o.templates[0].template_id : "", kind: KINDS[0][0], hours: "9am-9pm", level: "", leads: "upload", list: "" });
  const [sid, setSid] = useState("");
  const [lists, setLists] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState(null);
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  const tpl = o.templates.find((x) => x.template_id === f.tpl);
  const steps = [];
  if (tpl && tpl.dial_min != null) for (let v = tpl.dial_min; v <= tpl.dial_max + 1e-9; v += 0.5) steps.push(Math.round(v * 10) / 10);
  useEffect(() => {
    const n = f.name.trim();
    if (!n) { setSid(""); return undefined; }
    const h = setTimeout(() => api(`/api/campaigns/new/options?name=${encodeURIComponent(n)}`).then((r) => setSid(r.suggested_id || "")).catch(() => {}), 300);
    return () => clearTimeout(h);
  }, [f.name]);
  useEffect(() => { if (step === 3 && !lists) api("/api/lists/table").then((r) => setLists(r.lists.filter((l) => l.active !== "Y"))).catch(() => setLists([])); }, [step, lists]);
  const hoursLabel = (id) => (o.calling_hours.find((h) => h.id === id) || {}).label || HOURS_WORDS[id] || id;
  const can = step === 1 ? f.name.trim().length >= 2 && !!f.tpl : step === 3 ? f.leads !== "move" || !!f.list : true;
  const create = async () => {
    setBusy(true); setErr("");
    try {
      const body = { template_id: f.tpl, campaign_name: f.name.trim(), local_call_time: f.hours, calls_with: f.kind };
      if (f.level) body.dial_level = Number(f.level);
      if (f.leads === "move" && f.list) body.use_list_id = Number(f.list);
      const r = await api("/api/campaigns", { method: "POST", body });
      setDone(r);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const names = ["Name", "Hours & speed", "Leads", "Check"];
  return (
    <Dialog title="New campaign" onClose={busy ? null : onClose} wide>
      <div className="cp-wiz-top">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 style={{ margin: 0, fontSize: 20 }}>New campaign</h2>
          <button type="button" className="cp-icon-btn" aria-label="Close" onClick={onClose} disabled={busy}>×</button>
        </div>
        {!done && <div className="cp-steps" aria-label={`Step ${step} of 4`}>
          {names.map((n, i) => <div key={n}><div className={`b ${i < step ? "on" : ""}`} /><div className={`n ${i < step ? "on" : ""}`}>{i + 1}. {n}</div></div>)}
        </div>}
      </div>
      <div className="cp-wiz-body">
        {done ? (
          <div style={{ textAlign: "center", display: "flex", flexDirection: "column", gap: 12, alignItems: "center", padding: "20px 0" }}>
            <div style={{ width: 56, height: 56, borderRadius: "50%", background: "#DCFCE7", color: "var(--green)", fontSize: 28, display: "flex", alignItems: "center", justifyContent: "center" }} aria-hidden="true">✓</div>
            <h3 style={{ margin: 0, fontSize: 20 }}>{f.name.trim()} is ready</h3>
            <p className="cp-sub" style={{ margin: 0 }}>It is OFF. Add leads and users, then start it.</p>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap", justifyContent: "center" }}>
              <button type="button" className="cp-btn" onClick={() => openCampaign(done.campaign_id)}>Open the campaign</button>
              {f.leads === "upload" && <button type="button" className="cp-btn2" onClick={() => go("leads", { campaign: done.campaign_id })}>Upload leads</button>}
            </div>
          </div>
        ) : step === 1 ? (
          <>
            <div className="cp-field"><label htmlFor="wz-name">Campaign name</label>
              <input id="wz-name" value={f.name} maxLength={40} placeholder="e.g. Solar January" onChange={(e) => set("name", e.target.value)} />
              <span className="h">{sid ? <>ID is made for you: <b>{sid}</b></> : "The ID is made for you from the name."}</span></div>
            {o.templates.length > 1 && (
              <div className="cp-field"><label htmlFor="wz-tpl">Start from</label>
                <select id="wz-tpl" value={f.tpl} onChange={(e) => set("tpl", e.target.value)}>
                  {o.templates.map((x) => <option key={x.template_id} value={x.template_id}>{x.name}</option>)}</select>
                <span className="h">Your account manager made these starting points.</span></div>
            )}
            {!o.templates.length && <div className="cp-err">Your account manager has not given you a campaign template yet, so you can't make a campaign. Ask them to allow one.</div>}
            <div className="cp-label">Who takes the calls?</div>
            {KINDS.map(([k, d]) => <button key={k} type="button" className={`cp-choice ${f.kind === k ? "on" : ""}`} aria-pressed={f.kind === k} onClick={() => set("kind", k)}><div className="t">{k}</div><div className="d">{d}</div></button>)}
          </>
        ) : step === 2 ? (
          <>
            <div className="cp-field"><label htmlFor="wz-hours">Calling hours</label>
              <select id="wz-hours" value={f.hours} onChange={(e) => set("hours", e.target.value)}>
                {o.calling_hours.map((h) => <option key={h.id} value={h.id}>{h.label}{h.id === "9am-9pm" ? " (recommended)" : ""}</option>)}</select>
              <span className="h">The dialer never calls outside these hours, even if the campaign is on.</span></div>
            <div className="cp-field"><label htmlFor="wz-level">Dial speed</label>
              {steps.length ? (
                <select id="wz-level" value={f.level} onChange={(e) => set("level", e.target.value)}>
                  <option value="">Same as the template</option>
                  {steps.map((v) => <option key={v} value={v}>{v} – {v <= 1 ? "slow, fewer dropped calls" : v >= 2 ? "fast" : "normal"}</option>)}</select>
              ) : <input id="wz-level" value="Same as the template (set by your account manager)" disabled />}
            </div>
            <div className="cp-info">How often the same number is called is copied from the template. You can change it later in the campaign's Settings.</div>
          </>
        ) : step === 3 ? (
          <>
            <div className="cp-label">Leads for this campaign</div>
            {LEADS.map(([k, t, d]) => <button key={k} type="button" className={`cp-choice ${f.leads === k ? "on" : ""}`} aria-pressed={f.leads === k} onClick={() => set("leads", k)}><div className="t">{t}</div><div className="d">{d}</div></button>)}
            {f.leads === "move" && (
              <div className="cp-field"><label htmlFor="wz-list">List</label>
                {lists === null ? <div className="cp-muted">Loading…</div> : lists.length ? (
                  <select id="wz-list" value={f.list} onChange={(e) => set("list", e.target.value)}>
                    <option value="">Pick a list</option>
                    {lists.map((l) => <option key={l.list_id} value={l.list_id}>{l.list_name} ({l.list_id}) · {num(l.total)} leads · now in {l.campaign_name}</option>)}</select>
                ) : <div className="cp-muted">You have no list that is off. Pick another option.</div>}
                <span className="h">The list moves to the new campaign.</span></div>
            )}
          </>
        ) : (
          <>
            <div className="cp-review">
              <div><div>Name</div><div>{f.name.trim()} ({sid || "ID made for you"})</div></div>
              <div><div>Who takes the calls</div><div>{f.kind}</div></div>
              <div><div>Calling hours</div><div>{hoursLabel(f.hours)}</div></div>
              <div><div>Dial speed</div><div>{f.level || "Same as the template"}</div></div>
              <div><div>Leads</div><div>{f.leads === "move" ? `List ${f.list}` : f.leads === "upload" ? "Upload after creating" : "Later"}</div></div>
            </div>
            <div className="cp-info">The campaign is made <b>OFF</b>. Open it and press <b>Start dialing</b> when leads and users are ready.</div>
            {err && <div className="cp-err" role="alert">{err}</div>}
          </>
        )}
      </div>
      {!done && (
        <div className="cp-wiz-foot">
          <button type="button" className="cp-btn2" disabled={busy} onClick={() => (step === 1 ? onClose() : setStep(step - 1))}>{step === 1 ? "Cancel" : "Back"}</button>
          <button type="button" className="cp-btn" disabled={!can || busy || !o.templates.length} onClick={() => (step === 4 ? create() : setStep(step + 1))}>
            {step === 4 ? (busy ? "Creating…" : "Create campaign") : "Next"}</button>
        </div>
      )}
    </Dialog>
  );
}
