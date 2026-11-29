#!/usr/bin/env node
import { performance } from "node:perf_hooks";

const base = (process.env.BASE_URL || "").replace(/\/$/, "");
if (!base) throw new Error("BASE_URL is required");
const concurrency = Math.max(1, Math.min(5, Number(process.env.CONCURRENCY || 5)));
const durationSeconds = Math.max(10, Math.min(60, Number(process.env.DURATION_SECONDS || 30)));
const intervalMs = Math.max(100, Number(process.env.REQUEST_INTERVAL_MS || 250));
const paths = ["/health", "/", "/app.js"];
const samples = [];
const errors = [];
let completed = 0;
const deadline = performance.now() + durationSeconds * 1000;

async function request(path) {
  const started = performance.now();
  try {
    const response = await fetch(base + path, {
      method: "GET",
      headers: { "user-agent": "Number-Rush-readonly-load-check/1.0" },
      signal: AbortSignal.timeout(10000),
      cache: "no-store",
    });
    const body = await response.text();
    const elapsed = performance.now() - started;
    if (!response.ok || !body.length) {
      errors.push({ path, status: response.status, ms: Math.round(elapsed) });
    } else if (path === "/health") {
      const health = JSON.parse(body);
      if (health.ready !== true || health.database !== "connected") {
        errors.push({ path, status: response.status, reason: "health_not_ready", health });
      }
    }
    samples.push(elapsed);
    completed += 1;
  } catch (error) {
    samples.push(performance.now() - started);
    errors.push({ path, reason: String(error) });
    completed += 1;
  }
}

await Promise.all(paths.map(request));
const workers = Array.from({ length: concurrency }, async (_, worker) => {
  let index = worker;
  while (performance.now() < deadline) {
    await request(paths[index % paths.length]);
    index += concurrency;
    await new Promise(resolve => setTimeout(resolve, intervalMs));
  }
});
await Promise.all(workers);

const sorted = [...samples].sort((a, b) => a - b);
const percentile = p => sorted.length ? Math.round(sorted[Math.min(sorted.length - 1, Math.ceil(p * sorted.length) - 1)]) : null;
const elapsedSeconds = durationSeconds;
const summary = {
  base_url: base,
  concurrency,
  duration_seconds: elapsedSeconds,
  requests: completed,
  requests_per_second: Number((completed / elapsedSeconds).toFixed(2)),
  latency_ms: { p50: percentile(0.50), p95: percentile(0.95), p99: percentile(0.99), max: sorted.length ? Math.round(sorted.at(-1)) : null },
  errors: errors.length,
  error_rate: Number((errors.length / Math.max(1, completed)).toFixed(4)),
  error_samples: errors.slice(0, 10),
  read_only: true,
};
console.log(JSON.stringify(summary, null, 2));
if (errors.length / Math.max(1, completed) > 0.01 || percentile(0.95) > 5000) {
  process.exitCode = 1;
}
