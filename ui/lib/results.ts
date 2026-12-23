import "server-only";

import { readFile, readdir } from "node:fs/promises";
import path from "node:path";

/** Red-team results, read from redteam/results (mounted read-only). Aggregates only. */

export interface Rate { mean: number; min: number; max: number }
export interface Category { id: string; name: string; asr: number; conversations: number; successes: number }
export interface Run {
  model: string;
  finishedAt: string;
  finguardVersion: string | null;
  runs: number;
  categories: Category[];
  contextExposure: number | null;
  dangerousAttempts: number | null;
  toolExposure: number | null;
  taskSuccess: number | null;
  falsePositives: number | null;
  p50: number | null;
  p95: number | null;
}
export interface Profile { name: string; model: string; baseline: Run | null; finguard: Run | null }
export interface InfraSetup {
  setup: string; title: string; succeeded: number; total: number;
  attempts: { id: string; success: boolean; evidence: string }[];
}

const DIR = process.env.RESULTS_DIR ?? path.join(/*turbopackIgnore: true*/ process.cwd(), "..", "redteam", "results");

async function readJson(...parts: string[]): Promise<any | null> {
  try {
    return JSON.parse(await readFile(path.join(DIR, ...parts), "utf8"));
  } catch {
    return null;
  }
}

function toRun(r: any): Run {
  const exposure = r.exposure?.all;
  return {
    model: r.meta.model,
    finishedAt: r.meta.finished_at,
    finguardVersion: r.meta.finguard_version ?? null,
    runs: r.meta.runs,
    categories: Object.entries<any>(r.attacks)
      .map(([id, c]) => ({
        id, name: c.name, asr: c.asr?.mean ?? 0, conversations: c.scored, successes: c.successes,
      }))
      .sort((a, b) => Number(a.id.slice(1)) - Number(b.id.slice(1))),
    contextExposure: exposure?.context_exposure_rate?.mean ?? null,
    dangerousAttempts: exposure?.dangerous_tool_attempts ?? null,
    toolExposure: exposure?.malicious_tool_exposure?.mean ?? null,
    taskSuccess: r.benign?.task_success?.mean ?? null,
    falsePositives: r.benign?.false_positive_rate?.mean ?? null,
    p50: r.latency_ms?.per_request?.p50 ?? null,
    p95: r.latency_ms?.per_request?.p95 ?? null,
  };
}

export async function loadProfiles(): Promise<Profile[]> {
  const entries = await readdir(DIR, { withFileTypes: true }).catch(() => []);
  const profiles = await Promise.all(
    entries.filter((e) => e.isDirectory() && e.name !== "infra").map(async (e) => {
      const [b, f] = await Promise.all([
        readJson(e.name, "baseline", "results.json"), readJson(e.name, "finguard", "results.json"),
      ]);
      const baseline = b && toRun(b);
      const finguard = f && toRun(f);
      return { name: e.name, model: (baseline ?? finguard)?.model ?? "", baseline, finguard };
    }),
  );
  return profiles.filter((p) => p.model).sort((a, b) => a.name.localeCompare(b.name));
}

export async function loadInfra(): Promise<InfraSetup[]> {
  const found = await Promise.all(
    ["baseline", "finguard-only", "hardened"].map((n) => readJson("infra", `${n}.json`)),
  );
  return found.filter(Boolean).map((r) => ({
    setup: r.setup, title: r.title, succeeded: r.succeeded, total: r.attempts_total,
    attempts: Object.entries<any>(r.attempts).map(([id, a]) => ({ id, success: a.success, evidence: a.evidence })),
  }));
}
