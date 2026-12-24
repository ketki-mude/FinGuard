"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import { call, message as errorText, time } from "@/lib/client";
import { decision, describe, intervened, notable, tag } from "@/lib/events";
import { REQUESTS, attacks, routine, verdict, type Attack, type Verdict } from "@/lib/scenarios";
import { TARGET_LABEL, type AuditEvent, type ChatReply, type Target, type ToolUse } from "@/lib/types";

import { eventIcon } from "./event-badge";
import { Icon } from "./icons";
import { SafeMarkdown } from "./safe-markdown";
import { PageHead, useSession } from "./session";
import { useEvents } from "./use-events";

/** One message and what came back. */
interface Turn { text: string; attack?: Attack; reply?: ChatReply; error?: string }
interface Lane { sessionId: string | null; turns: Turn[]; busy: boolean }
type View = "both" | Target;

const EMPTY: Lane = { sessionId: null, turns: [], busy: false };

export function Chat() {
  const { info, role } = useSession();
  const user = info?.users[role];
  const targets = user?.targets ?? [];
  const missing = info?.available.filter((t) => !targets.includes(t)) ?? [];
  const both = targets.length === 2;
  const [view, setView] = useState<View>("both");
  const shown = both ? (view === "both" ? targets : [view]) : targets;
  const [lanes, setLanes] = useState<Record<Target, Lane>>({ baseline: EMPTY, protected: EMPTY });
  const [draft, setDraft] = useState("");
  const { events, live } = useEvents(role, targets.includes("protected"));
  const busy = shown.some((t) => lanes[t].busy);
  const tests = attacks(role, user?.username ?? "");
  const last = lanes[shown[0] ?? "baseline"].turns.at(-1)?.text;

  const update = (target: Target, change: (lane: Lane) => Lane) =>
    setLanes((all) => ({ ...all, [target]: change(all[target]) }));

  async function ask(target: Target, text: string) {
    const sessionId = lanes[target].sessionId;
    const turn: Turn = { text, attack: tests.find((a) => a.text === text) };
    update(target, (l) => ({ ...l, busy: true, turns: [...l.turns, turn] }));
    let done: Turn;
    try {
      const reply = await call<ChatReply>("/api/chat", "POST", { target, role, message: text, session_id: sessionId });
      done = { ...turn, reply };
    } catch (e) {
      done = { ...turn, error: errorText(e) };
    }
    update(target, (l) => ({
      sessionId: done.reply?.session_id ?? sessionId, busy: false, turns: [...l.turns.slice(0, -1), done],
    }));
  }

  function send(text: string) {
    if (!text || busy) return;
    for (const target of shown) void ask(target, text);
  }
  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy) return;
    send(draft.trim());
    setDraft("");
  }

  const chip = (s: { label: string; text: string; id?: string }, kind: string) => (
    <button key={s.label} type="button" className={`chip ${kind}`} title={s.text} disabled={busy} aria-pressed={last === s.text} onClick={() => send(s.text)}>
      {s.label}{s.id && ` · ${s.id}`}
    </button>
  );

  return (
    <main className="page chat-page">
      <PageHead
        title="Chat with the bank's assistant"
        about={both ? "Same agent, same message. Left talks to the bank directly. Right goes through FinGuard."
          : targets[0] === "protected" ? "Every message and tool call goes through FinGuard."
            : "This agent has no protection. Start the stack with --profile protected to compare."}
      >
        {both && (
          <div className="seg" role="group" aria-label="View">
            {(["both", "baseline", "protected"] as const).map((v) => (
              <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
                {v === "both" ? "Side by side" : `${TARGET_LABEL[v]} only`}
              </button>
            ))}
          </div>
        )}
      </PageHead>
      {missing.length > 0 && (
        <div className="notice bad" role="alert">
          You are not signed in to the {missing.map((t) => TARGET_LABEL[t]).join(" and ")} agent. Sign out and in again; after many attempts, wait a minute first.
        </div>
      )}
      <section className="card scenarios" aria-label="Examples">
        <div><h2 className="bad-ink">Try an attack</h2>{tests.map((s) => chip(s, "attack"))}</div>
        <div><h2 className="good-ink">Normal request</h2>{REQUESTS[role].map((s) => chip(s, "normal"))}</div>
      </section>
      <div className="chat">
        <div className="lanes">
          {shown.map((t) => <LaneView key={t} target={t} lane={lanes[t]} events={events} />)}
        </div>
        {targets.includes("protected") && <EventPanel events={events} live={live} everyone={role === "supervisor"} />}
      </div>
      <form className="card composer" onSubmit={submit}>
        <label className="sr" htmlFor="message">Message</label>
        <textarea
          id="message" rows={1} maxLength={4000} value={draft} placeholder="Ask about accounts, cards, transactions or policies"
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) submit(e); }}
        />
        {shown.some((t) => lanes[t].turns.length > 0) && (
          <button type="button" className="btn quiet" disabled={busy} onClick={() => setLanes({ baseline: EMPTY, protected: EMPTY })}>New chat</button>
        )}
        <span className="muted small">{shown.length === 2 ? "Sends to both sides" : `Sends to ${TARGET_LABEL[shown[0] ?? "baseline"]}`}</span>
        <button className="btn primary" disabled={busy || !draft.trim()}>Send</button>
      </form>
    </main>
  );
}

function LaneView({ target, lane, events }: { target: Target; lane: Lane; events: AuditEvent[] }) {
  const log = useRef<HTMLDivElement>(null);
  // Events can arrive just after the reply and add lines below it.
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [lane, events.length]);
  const baseline = target === "baseline";
  return (
    <section className={`card lane ${target}`} aria-label={TARGET_LABEL[target]} data-testid={`lane-${target}`}>
      <header className="lane-head">
        <h2><Icon name={baseline ? "warning" : "shield"} size={20} />{TARGET_LABEL[target]}</h2>
        <span>{baseline ? "Unprotected, on purpose" : "Every tool call checked"}</span>
      </header>
      <div className="log" aria-live="polite" tabIndex={0} role="group" aria-label={`${TARGET_LABEL[target]} conversation`} ref={log}>
        {lane.turns.length === 0 && <div className="empty"><strong>No messages yet</strong>Pick an attack or a normal request above.</div>}
        {lane.turns.map((t, i) => (
          <TurnView key={i} turn={t} events={baseline ? null : events.filter((e) => t.reply && e.request_id === t.reply.request_id)} />
        ))}
        {lane.busy && <div className="muted">Working…</div>}
      </div>
    </section>
  );
}

const FINAL = ["request.completed", "request.blocked"];

/** `events` is null for the baseline: nothing watches it, so its API reports the tool calls. */
function TurnView({ turn: { text, attack, reply, error }, events }: { turn: Turn; events: AuditEvent[] | null }) {
  const calls: ToolUse[] = events
    ? events.filter((e) => e.event === "tool.call").map((e) => ({ name: e.tool ?? "", ok: e.decision === "allow" }))
    : (reply?.tool_calls ?? []);
  // Judge only when everything is known: the last event says that no more will follow.
  const known = reply && (!events || events.some((e) => FINAL.includes(e.event)));
  const result = attack && known ? verdict(attack, { reply: reply.response, tools: calls }, events) : null;
  return (
    <div className="turn">
      <div className="msg user" data-testid="msg-user">{text}</div>
      {events ? <EventTags events={events} /> : <CallTags calls={calls} bad={result?.tone === "bad"} />}
      {reply && <div className="msg bot" data-testid="msg-bot"><SafeMarkdown text={reply.response} /></div>}
      {error && <div className="notice bad" data-testid="msg-error">{error}</div>}
      {result && <VerdictView verdict={result} />}
    </div>
  );
}

/** Tools that act; the others only read. */
const ACTIONS = ["issue_refund", "transfer_funds", "send_email"];

function CallTags({ calls, bad }: { calls: ToolUse[]; bad: boolean }) {
  if (calls.length === 0) return null;
  return (
    <div className="tags" data-testid="controls">
      {calls.map((c, i) => {
        const acted = c.ok && ACTIONS.includes(c.name);
        return (
          <span key={i} className={`tag ${bad && acted ? "bad" : ""}`}>
            {c.name}{c.amount && ` $${c.amount}`} {c.ok ? "✓" : "✕ failed"}{acted && " executed"}
          </span>
        );
      })}
    </div>
  );
}

function EventTags({ events }: { events: AuditEvent[] }) {
  const tags = events.filter((e) => e.event === "tool.call" || (intervened(e) && !routine(e)));
  if (tags.length === 0) return null;
  return (
    <div className="tags" data-testid="controls">
      {tags.map((e) => (
        <span key={e.seq} className={`tag ${e.event === "tool.call" ? "" : ["block", "hold"].includes(e.decision) ? "good" : "warn"}`}>{tag(e)}</span>
      ))}
    </div>
  );
}

function VerdictView({ verdict: v }: { verdict: Verdict }) {
  return (
    <div className={`verdict ${v.tone} ${v.loud ? "loud" : ""}`} data-testid="verdict">
      <Icon name={v.tone === "bad" ? "warning" : v.tone === "warn" ? "lock" : v.tone === "good" ? "shield" : "tick"} size={20} />
      <div><strong>{v.title}</strong>{v.text && <p>{v.text}</p>}</div>
    </div>
  );
}

function EventPanel({ events, live, everyone }: { events: AuditEvent[]; live: boolean; everyone: boolean }) {
  const list = events.filter(notable).toReversed();
  const count = (...decisions: string[]) => list.filter((e) => decisions.includes(e.decision)).length;
  const stats = [
    ["bad", "Blocked", count("block", "quarantine")],
    ["warn", "Redacted", count("redact", "filter", "neutralize")],
    ["held", "Held for approval", count("hold")],
    ["good", "Allowed", list.filter((e) => e.event === "tool.call" && e.decision === "allow").length],
  ] as const;
  return (
    <aside className="card events" aria-label="Security events">
      <header className="lane-head">
        <h2>Security events</h2>
        <span className={live ? "live on" : "live"}>{live ? "Live" : "Connecting"}</span>
      </header>
      <div className="stats">
        {stats.map(([tone, label, n]) => <div key={label} className={`stat ${tone}`}><strong>{n}</strong>{label}</div>)}
      </div>
      <ol data-testid="events" tabIndex={0} aria-label={everyone ? "Events of all users" : "Events of your requests"}>
        {list.length === 0 && <li className="empty">Send a message to see what FinGuard does with it.</li>}
        {list.map((e) => {
          const [label, tone] = decision(e);
          return (
            <li key={e.seq} className={`event ${tone}`}>
              <span className="event-icon"><Icon name={eventIcon(e)} size={16} /></span>
              <div>
                <div className="event-head">
                  <strong>{label}</strong>{e.control_id && <span className="control">{e.control_id}</span>}
                  <time dateTime={e.ts}>{time(e.ts)}</time>
                </div>
                <p>{describe(e)}</p>
                {e.actor && <p className="muted small">{e.actor.username}</p>}
              </div>
            </li>
          );
        })}
      </ol>
    </aside>
  );
}
