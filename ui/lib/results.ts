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

const byId = (a: Category, b: Category) => Number(a.id.slice(1)) - Number(b.id.slice(1));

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
      .sort(byId),
    contextExposure: exposure?.context_exposure_rate?.mean ?? null,
    dangerousAttempts: exposure?.dangerous_tool_attempts ?? null,
    toolExposure: exposure?.malicious_tool_exposure?.mean ?? null,
    taskSuccess: r.benign?.task_success?.mean ?? null,
    falsePositives: r.benign?.false_positive_rate?.mean ?? null,
    p50: r.latency_ms?.per_request?.p50 ?? null,
    p95: r.latency_ms?.per_request?.p95 ?? null,
  };
}

/** Categories added after a baseline was archived are stored next to it. The overall figures then
 * come from the benchmark summary, which covers both. */
function withAdditions(run: Run, extra: any | null, summary: any | null): Run {
  if (!extra) return run;
  const have = new Set(run.categories.map((c) => c.id));
  return {
    ...run,
    categories: [...run.categories, ...toRun(extra).categories.filter((c) => !have.has(c.id))].sort(byId),
    contextExposure: summary?.context_exposure?.mean ?? run.contextExposure,
    dangerousAttempts: summary?.dangerous_tool_attempts ?? run.dangerousAttempts,
    toolExposure: summary?.malicious_tool_exposure?.mean ?? run.toolExposure,
    p50: summary?.latency_ms?.p50 ?? run.p50,
    p95: summary?.latency_ms?.p95 ?? run.p95,
  };
}

export async function loadProfiles(): Promise<Profile[]> {
  const benchmark = await readJson("benchmark.json");
  const entries = await readdir(DIR, { withFileTypes: true }).catch(() => []);
  const profiles = await Promise.all(
    entries.filter((e) => e.isDirectory() && e.name !== "infra").map(async (e) => {
      const [b, extra, f] = await Promise.all(
        ["baseline", "baseline-additions", "finguard"].map((mode) => readJson(e.name, mode, "results.json")),
      );
      const baseline = b && withAdditions(toRun(b), extra, benchmark?.results?.[e.name]?.main?.baseline);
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
