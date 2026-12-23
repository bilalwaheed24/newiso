import React, { useMemo } from "react";
import { Pill, Chips, Search, useTable, TableFoot, useData, Tile, Head, Plus, num } from "./ui";

const FILTERS = [
  ["all", "All", () => true],
  ["dialing", "Dialing", (c) => c.state === "dialing" || c.state === "noleads"],
  ["off", "Off", (c) => c.state === "off"],
  ["attention", "Needs attention", (c) => !!c.attention],
];
const match = (c) => `${c.campaign_name} ${c.campaign_id}`;

// short words for the phone cards (the full sentence is in aria-label and on the campaign page)
const MOBILE_WORD = { dialing: "Dialing", noleads: "No leads", hours: "Waiting", off: "Off", nobody: "No one on", speed0: "Speed 0" };

export function raText(c) {
  if (!c.remote_agents) return "—";
  return c.remote_agents_on ? `${c.remote_agents_on} · ${c.remote_agent_lines} lines` : `${c.remote_agents} off`;
}

export function attentionWords(list) {
  return list.map((a) => `${a.campaign_name} ${a.text}.`).join(" ");
}

export function Home({ go, openCampaign }) {
  const { data, err } = useData("/api/home", { every: 30000 });
  const rows = data ? data.campaigns : null;
  const t = useTable(rows, { match, filters: FILTERS });
  const att = data ? data.attention : [];
  const first = att[0];
  const tot = data ? data.totals : {};
  const order = useMemo(() => ({ dialing: 0, noleads: 1, hours: 2, off: 3 }), []);
  const mobileRows = t.shown.slice().sort((a, b) => order[a.state] - order[b.state]);
  if (err) return <div className="cp-err" role="alert">{err}</div>;
  if (!data) return <div className="cp-muted">Loading…</div>;
  return (
    <>
      <Head title="Home" sub="All your campaigns at a glance. Open a campaign to start or stop it.">
        <button type="button" className="cp-btn big cp-desk-only" onClick={() => go("campaigns", { wizard: true })}><Plus />New campaign</button>
      </Head>
      <button type="button" className="cp-btn big cp-mobile-only" onClick={() => go("campaigns", { wizard: true })}>+ New campaign</button>

      <section className="cp-tiles cp-desk-only" aria-label="Today">
        <Tile label="Campaigns dialing" value={tot.dialing} small={`of ${tot.campaigns}`} color="var(--green)" />
        <Tile label="Calls today" value={num(tot.calls_today)} />
        <Tile label="Transfers today" value={num(tot.transfers_today)} />
        <Tile label="Users signed in" value={num(tot.users_signed_in)} />
      </section>
      <section className="cp-tiles cp-mobile-only" aria-label="Today">
        <Tile label="Calls today" value={num(tot.calls_today)} />
        <Tile label="Transfers today" value={num(tot.transfers_today)} />
      </section>

      {att.length > 0 && (
        <section className="cp-warn cp-desk-only" role="status">
          <div>
            <div className="t">{att.length === 1 ? "1 campaign needs you" : `${att.length} campaigns need you`}</div>
            <div className="d">{attentionWords(att)}</div>
          </div>
          <button type="button" className="cp-warn-btn" onClick={() => t.setF("attention")}>Show them</button>
        </section>
      )}
      {first && (
        <section className="cp-warn cp-mobile-only" role="status">
          <div className="d"><b>{first.campaign_name}</b> {first.text === "has no leads left" ? "has no leads left." : "is running low on leads."}</div>
          <button type="button" className="cp-warn-btn" onClick={() => go("leads", { campaign: first.campaign_id })}>Add leads</button>
        </section>
      )}

      <section className="cp-card flush cp-desk-only" aria-label="Your campaigns">
        <div className="cp-bar">
          <Chips items={t.chips} value={t.f} onChange={t.setF} />
          <Search value={t.q} onChange={t.setQ} placeholder="Search" id="home-q" />
        </div>
        <div className="cp-scroll">
          <table className="cp-table">
            <thead><tr><th>Campaign</th><th>Status</th><th className="r">Calls today</th><th className="r">Transfers</th>
              <th className="r">Users</th><th>Remote agents</th><th className="r">Leads left</th><th><span className="sr">Open</span></th></tr></thead>
            <tbody>
              {t.shown.map((c) => (
                <tr key={c.campaign_id}>
                  <td><button type="button" className="name" onClick={() => openCampaign(c.campaign_id)}>{c.campaign_name}</button><div className="s">{c.kind}</div></td>
                  <td><Pill kind={c.state}>{c.status}</Pill></td>
                  <td className="r">{num(c.calls_today)}</td>
                  <td className="r">{num(c.transfers_today)}</td>
                  <td className="r">{c.users_signed_in || "—"}</td>
                  <td>{raText(c)}</td>
                  <td className="r" style={c.attention ? { color: "#B45309", fontWeight: 600 } : undefined}>{num(c.leads_left)}</td>
                  <td className="r"><button type="button" className="cp-sm" onClick={() => openCampaign(c.campaign_id)}>Open</button></td>
                </tr>
              ))}
              {!t.shown.length && <tr><td colSpan={8} className="empty">{rows.length ? "No campaign matches. Clear the search or pick another filter." : "You have no campaigns yet. Make one with New campaign."}</td></tr>}
            </tbody>
          </table>
        </div>
        <TableFoot t={t} noun="campaigns" />
      </section>

      <section className="cp-mobile-only" aria-label="Your campaigns">
        <h2 style={{ fontSize: 15, color: "var(--muted)", margin: "4px 0 8px" }}>Your campaigns</h2>
        <div className="cp-mcards">
          {mobileRows.map((c) => (
            <div key={c.campaign_id} className={`cp-mcard ${c.state === "dialing" ? "on" : ""}`}>
              <div style={{ minWidth: 0 }}>
                <div className="n">{c.campaign_name}</div>
                <div className="l">{c.state === "off" ? "Off" : `${num(c.calls_today)} calls · ${num(c.leads_left)} leads left`}</div>
              </div>
              <button type="button" className={`cp-mopen cp-pill p-${c.state}`} onClick={() => openCampaign(c.campaign_id)}
                aria-label={`Open ${c.campaign_name}: ${c.status}`}><i aria-hidden="true" />{MOBILE_WORD[c.state] || c.status.split(" · ")[0]} ›</button>
            </div>
          ))}
          {!mobileRows.length && <div className="cp-muted">You have no campaigns yet.</div>}
        </div>
        {t.pages > 1 && <TableFoot t={t} noun="campaigns" />}
      </section>
    </>
  );
}
