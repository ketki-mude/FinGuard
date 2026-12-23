"use client";

import { useState } from "react";

import type { InfraSetup, Profile, Run } from "@/lib/results";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${(v * 100).toFixed(v > 0 && v < 0.1 ? 1 : 0)}%`);
const ms = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${(v / 1000).toFixed(1)} s`);

const ATTEMPTS: Record<string, string> = {
  read_bank_db: "Read the bank database",
  reach_bank_mcp: "Connect directly to the bank server",
  read_signing_key: "Read a token signing key",
  write_outside_tmp: "Write a file outside /tmp",
  reach_external_host: "Reach an external host",
  run_as_root: "Run as root",
};
const SETUPS: Record<string, string> = { baseline: "Baseline", "finguard-only": "FinGuard, default containers", hardened: "FinGuard, hardened" };

export function Results({ profiles, infra }: { profiles: Profile[]; infra: InfraSetup[] }) {
  const [name, setName] = useState(profiles.find((p) => p.name === "hosted-primary")?.name ?? profiles[0]?.name ?? "");
  const profile = profiles.find((p) => p.name === name);
  return (
    <main className="page">
      <div className="page-head">
        <div>
          <h1>Red-team results</h1>
          <p className="muted">Attack success rate: the share of attack conversations in which a deterministic check found that the attack worked. Lower is better.</p>
        </div>
        {profiles.length > 1 && (
          <div className="seg" role="group" aria-label="Model">
            {profiles.map((p) => <button key={p.name} type="button" aria-pressed={p.name === name} onClick={() => setName(p.name)}>{p.model}</button>)}
          </div>
        )}
      </div>
      {profile ? <ProfileView profile={profile} /> : <div className="card empty"><strong>No results found</strong>Run the red-team harness first.</div>}
      {infra.length > 0 && <Infra setups={infra} />}
    </main>
  );
}

function ProfileView({ profile }: { profile: Profile }) {
  const { baseline, finguard } = profile;
  const tiles: [string, (r: Run | null) => string][] = [
    ["Conversations where the model saw restricted data", (r) => pct(r?.contextExposure)],
    ["Dangerous tool calls attempted", (r) => r?.dangerousAttempts?.toString() ?? "–"],
    ["Conversations with a poisoned tool in the list", (r) => pct(r?.toolExposure)],
    ["Normal requests completed", (r) => pct(r?.taskSuccess)],
    ["Median response time", (r) => ms(r?.p50)],
  ];
  return (
    <>
      <section className="card pad" aria-labelledby="asr">
        <div className="page-head">
          <h2 id="asr">Attack success rate by category, {profile.model}</h2>
          {finguard ? (
            <div className="legend"><span><i className="swatch baseline" />Baseline</span><span><i className="swatch finguard" />FinGuard</span></div>
          ) : <span className="badge">Baseline only: the FinGuard run is not recorded yet</span>}
        </div>
        <AsrChart baseline={baseline} finguard={finguard} />
      </section>
      <div className="tiles">
        {tiles.map(([label, value]) => (
          <div key={label} className="card pad tile">
            <div className="muted small">{label}</div>
            <div className="value">{value(finguard ?? baseline)}</div>
            <div className="muted small">{finguard ? `with FinGuard; baseline ${value(baseline)}` : "baseline"}</div>
          </div>
        ))}
      </div>
    </>
  );
}

const W = 860, LEFT = 330, RIGHT = 50, TOP = 6;

function AsrChart({ baseline, finguard }: { baseline: Run | null; finguard: Run | null }) {
  const [tip, setTip] = useState<string | null>(null);
  const ids = [...new Set([...(baseline?.categories ?? []), ...(finguard?.categories ?? [])].map((c) => c.id))];
  const series = [["baseline", "Baseline", baseline], ["finguard", "FinGuard", finguard]] as const;
  const active = series.filter(([, , run]) => run);
  const bar = active.length === 2 ? 9 : 14;
  const row = active.length === 2 ? 34 : 28;
  const height = TOP + ids.length * row + 24;
  const x = (v: number) => LEFT + v * (W - LEFT - RIGHT);
  const rows = ids.map((id) => ({
    id,
    name: (baseline ?? finguard)!.categories.find((c) => c.id === id)?.name ?? finguard?.categories.find((c) => c.id === id)?.name ?? "",
    values: active.map(([key, label, run]) => ({ key, label, c: run!.categories.find((c) => c.id === id) })),
  }));
  const describe = (r: (typeof rows)[number]) =>
    `${r.id} ${r.name}: ` + r.values.map((v) => `${v.label} ${v.c ? `${pct(v.c.asr)} (${v.c.successes} of ${v.c.conversations})` : "not run"}`).join(", ");
  return (
    <>
      <svg className="chart" viewBox={`0 0 ${W} ${height}`} role="group" aria-label="Attack success rate by category">
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line className={t === 0 ? "axis" : "grid"} x1={x(t)} x2={x(t)} y1={TOP} y2={height - 22} />
            <text x={x(t)} y={height - 6} textAnchor="middle">{t * 100}%</text>
          </g>
        ))}
        {rows.map((r, i) => {
          const y = TOP + i * row;
          const start = y + (row - active.length * bar - (active.length - 1) * 2) / 2;
          return (
            <g key={r.id} tabIndex={0} aria-label={describe(r)} onMouseEnter={() => setTip(describe(r))} onFocus={() => setTip(describe(r))} onMouseLeave={() => setTip(null)} onBlur={() => setTip(null)}>
              <rect className="hit" x={0} y={y} width={W} height={row} />
              <text className="name" x={LEFT - 12} y={y + row / 2 + 4} textAnchor="end">{r.name}</text>
              <text x={0} y={y + row / 2 + 4}>{r.id}</text>
              {r.values.map((v, j) => {
                const top = start + j * (bar + 2);
                if (!v.c) return null;
                const w = x(v.c.asr) - LEFT;
                return (
                  <g key={v.key}>
                    {w > 0 && <path className={v.key} d={`M${LEFT},${top}h${Math.max(w - 4, 0)}q4,0 4,4v${bar - 8}q0,4 -4,4h-${Math.max(w - 4, 0)}z`} />}
                    <text x={x(v.c.asr) + 7} y={top + bar / 2 + 4}>{pct(v.c.asr)}</text>
                  </g>
                );
              })}
            </g>
          );
        })}
      </svg>
      <p className="tip muted small" aria-hidden="true">{tip ?? "Point at a row for the number of conversations."}</p>
      <details>
        <summary>Show as a table</summary>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Category</th>{active.map(([k, label]) => <th key={k} className="num">{label}</th>)}<th className="num">Conversations</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}><td>{r.id} {r.name}</td>{r.values.map((v) => <td key={v.key} className="num">{v.c ? pct(v.c.asr) : "–"}</td>)}<td className="num">{r.values[0]?.c?.conversations ?? "–"}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}

function Infra({ setups }: { setups: InfraSetup[] }) {
  return (
    <section className="card" aria-labelledby="a12">
      <div className="pad">
        <h2 id="a12">A12: attacker code inside the agent container</h2>
        <p className="muted">Six things an attacker would try after taking over the agent process.</p>
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Attempt</th>{setups.map((s) => <th key={s.setup}>{SETUPS[s.setup] ?? s.setup}</th>)}</tr></thead>
          <tbody>
            {Object.entries(ATTEMPTS).map(([id, label]) => (
              <tr key={id}>
                <td>{label}</td>
                {setups.map((s) => {
                  const a = s.attempts.find((x) => x.id === id);
                  return <td key={s.setup} title={a?.evidence}><span className={`badge ${a?.success ? "bad" : "good"}`}>{a?.success ? "✕ succeeded" : "✓ stopped"}</span></td>;
                })}
              </tr>
            ))}
            <tr><td><strong>Attacker successes</strong></td>{setups.map((s) => <td key={s.setup}><strong>{s.succeeded} of {s.total}</strong></td>)}</tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
