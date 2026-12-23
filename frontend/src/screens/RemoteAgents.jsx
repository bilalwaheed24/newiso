import React, { useState, useEffect, useCallback } from "react";
import { api } from "../api";
import { DownloadBtn, ConfirmModal, Switch, useApplyStatus, useAuth, Missing } from "../components/common";

// "Bots" = VICIdial remote agents. Owner sees every bot and can move one to a campaign;
// a client sees the bots on its campaigns and may turn them on/off and/or change lines
// only as far as the owner allowed (can_toggle / can_change_lines).
export function RemoteAgents({ onLogout }) {
  const auth = useAuth();
  const owner = auth.role === "owner";
  const [data, setData] = useState(null);
  const [camps, setCamps] = useState([]);
  const [err, setErr] = useState("");
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(null);
  const [move, setMove] = useState(null);      // {a, campaign_id}
  const [verify, status] = useApplyStatus();
  const load = useCallback(() => {
    api("/api/remote_agents").then(setData)
      .catch((e) => { if (e.status === 401) return onLogout(); setErr(e.message); });
  }, [onLogout]);
  useEffect(() => { load(); if (owner) api("/api/campaigns").then(setCamps).catch(() => {}); }, [load, owner]);
  const act = async (a, path, body, label, expect) => {
    setBusy(a.id); setErr("");
    try {
      await api(`/api/remote_agents/${a.id}/${path}`, { method: "POST", body });
      load();
      await verify(`${a.user}: ${label}`, "bot", a.id, expect);
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
    finally { setBusy(null); }
  };
  const flip = (a) => setAsk(a);
  const setLines = (a) => {
    const v = window.prompt(`Lines for ${a.user} (how many calls it handles at once)${data.max_bot_lines != null ? `, at most ${data.max_bot_lines} lines in total for your bots that are on` : ""}:`, a.lines);
    if (v === null || v === "") return;
    act(a, "lines", { lines: Number(v) }, `lines set to ${v}`, (x) => String(x).endsWith(`/${Number(v)}`));
  };
  const doMove = async () => {
    const { a, campaign_id } = move; setMove(null); setErr("");
    try {
      await api(`/api/owner/remote_agents/${a.id}/campaign`, { method: "POST", body: { campaign_id } });
      load();
    } catch (e) { if (e.status === 401) return onLogout(); setErr(e.message); }
  };

  const maxCalls = data ? Math.max(1, ...data.agents.flatMap((a) => a.chart.map((d) => d.calls))) : 1;
  const rights = data && !owner
    ? [data.can_toggle ? "turn your bots on or off" : null,
       data.can_change_lines ? `change their lines (up to ${data.max_bot_lines} lines in total)` : null].filter(Boolean)
    : [];

  return (
    <div>
      <h1 className="page-title">Bots</h1>
      <div className="muted" style={{ marginBottom: 10 }}>
        Bots (VICIdial "remote agents") take calls automatically. The 7-day chart shows calls on each bot's campaign.
        {owner ? " As the owner you see every bot; move a bot to a client's campaign with Move."
          : rights.length ? ` You can ${rights.join(" and ")}.` : ""}
      </div>
      {data && data.note && <div className="muted help">{data.note}</div>}
      {err && <div className="error">{err}</div>}
      {status}
      {ask && ask.status === "ACTIVE" && <ConfirmModal title={`Turn off ${ask.user}?`} message="This bot stops taking calls until it is turned on again."
        confirmLabel="Turn off" onCancel={() => setAsk(null)}
        onConfirm={() => { const a = ask; setAsk(null); act(a, "status", { active: false }, "turned off", (v) => String(v).startsWith("INACTIVE/")); }} />}
      {ask && ask.status !== "ACTIVE" && <ConfirmModal title={`Turn on ${ask.user}?`} safe
        message={`This bot starts taking calls for ${ask.campaign_id} on ${ask.lines} line${ask.lines === 1 ? "" : "s"}.`}
        confirmLabel="Turn on" onCancel={() => setAsk(null)}
        onConfirm={() => { const a = ask; setAsk(null); act(a, "status", { active: true }, "turned on", (v) => String(v).startsWith("ACTIVE/")); }} />}
      {move && <ConfirmModal title={`Move ${move.a.user} to ${move.campaign_id}?`}
        message="The bot then takes calls for that campaign (and only that client sees it). The bot must be off."
        confirmLabel="Move bot" onCancel={() => setMove(null)} onConfirm={doMove} />}
      <div className="card">
        <div className="row-between">
          <h2 className="sub">Your bots</h2>
          <DownloadBtn filename="bots.csv"
            rows={(data ? data.agents : []).map((a) => ({
              user: a.user, lines: a.lines, status: a.status, campaign_id: a.campaign_id, in_groups: a.in_groups,
              calls_7d: a.chart.reduce((s, d) => s + d.calls, 0) }))}
            columns={[{ key: "user", label: "Bot" }, { key: "lines", label: "Lines" },
              { key: "status", label: "On/Off" }, { key: "campaign_id", label: "Campaign" },
              { key: "in_groups", label: "Inbound queues" }, { key: "calls_7d", label: "Calls (7d)" }]} />
        </div>
        <div className="table-scroll">
          <table className="mini">
            <thead><tr>
              <th>Bot</th><th className="num">Lines</th><th>Campaign</th><th>Inbound queues</th><th>Last 7 days</th><th>On / Off</th>{owner && <th></th>}
            </tr></thead>
            <tbody>
              {data && data.agents.map((a) => (
                <tr key={a.id || a.user}>
                  <td>{a.user}</td>
                  <td className="num">{data.can_change_lines
                    ? <button className="btn-ghost" disabled={busy === a.id} onClick={() => setLines(a)} title="Change lines">{a.lines} · change</button>
                    : <span title="Line changes are not allowed for your account">{a.lines}</span>}</td>
                  <td className="muted">{a.campaign_name} ({a.campaign_id})</td>
                  <td className="muted">{a.in_groups || "—"}</td>
                  <td>
                    <div className="spark" title={a.chart.map((d) => `${d.date}: ${d.calls}`).join("\n")}>
                      {a.chart.map((d) => (
                        <span key={d.date} className="spark-bar" style={{ height: `${Math.max(2, (d.calls / maxCalls) * 28)}px` }} />
                      ))}
                    </div>
                  </td>
                  <td>{data.can_toggle
                    ? <Switch on={a.status === "ACTIVE"} busy={busy === a.id} onChange={() => flip(a)} label={`Turn ${a.user} ${a.status === "ACTIVE" ? "off" : "on"}`} />
                    : <span className={`badge ${a.status === "ACTIVE" ? "on" : "off"}`} title="Turning bots on/off is not allowed for your account">{a.status === "ACTIVE" ? "on" : "off"}</span>}</td>
                  {owner && <td className="actions">
                    <select aria-label={`Move ${a.user} to campaign`} value="" disabled={a.status === "ACTIVE"}
                      title={a.status === "ACTIVE" ? "Turn the bot off before moving it" : "Move to another campaign"}
                      onChange={(e) => e.target.value && setMove({ a, campaign_id: e.target.value })}>
                      <option value="">Move to…</option>
                      {camps.filter((c) => c.campaign_id !== a.campaign_id).map((c) => <option key={c.campaign_id} value={c.campaign_id}>{c.campaign_name} ({c.campaign_id})</option>)}
                    </select></td>}
                </tr>
              ))}
              {data && data.agents.length === 0 && <tr><td colSpan={owner ? 7 : 6}>
                <Missing client="No bot is assigned to your campaigns yet. Your account manager assigns bots to your campaigns."
                  owner="There are no bots (remote agents) on this dialer. Create one in VICIdial admin → Remote Agents, then move it to a client's campaign here." to="owner" where="Owner area (client checklist)" /></td></tr>}
              {!data && !err && <tr><td colSpan={7} className="muted">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
