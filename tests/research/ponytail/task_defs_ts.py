"""4 TypeScript task definitions (2 features, 2 bugfixes) for R2 Ponytail harness."""

import os

from .task_common import read_text_safe


def _ts_feat_1():
    files = {
        "package.json": '{\n  "name": "webhook-router",\n  "version": "0.1.0",\n  "type": "module"\n}\n',
        "README.md": "# Webhook Router\n\nSigned webhook dispatcher.\n",
        "src/errors.ts": (
            "export class ValidationError extends Error {\n"
            "  constructor(message: string) {\n"
            "    super(message);\n"
            "    this.name = 'ValidationError';\n"
            "  }\n"
            "}\n"
        ),
        "src/security.ts": (
            "import { createHmac, timingSafeEqual } from 'node:crypto';\n"
            "import { ValidationError } from './errors.ts';\n\n"
            "export const MAX_BODY_BYTES = 4096;\n\n"
            "export function assertNonEmptyString(val: string, field: string): void {\n"
            "  if (typeof val !== 'string' || val.trim().length === 0) {\n"
            "    throw new ValidationError(`${field} must be non-empty`);\n"
            "  }\n"
            "}\n\n"
            "export function signBody(rawBody: string, secret: string): string {\n"
            "  return createHmac('sha256', secret).update(rawBody, 'utf8').digest('hex');\n"
            "}\n\n"
            "export function verifyHmac(rawBody: string, signature: string, secret: string): void {\n"
            "  assertNonEmptyString(signature, 'signature');\n"
            "  const expected = signBody(rawBody, secret);\n"
            "  const a = Buffer.from(signature, 'utf8');\n"
            "  const b = Buffer.from(expected, 'utf8');\n"
            "  if (a.length !== b.length || !timingSafeEqual(a, b)) {\n"
            "    throw new ValidationError('invalid webhook signature');\n"
            "  }\n"
            "}\n"
        ),
        "src/types.ts": (
            "export type RouteHandler = (path: string, payload: unknown) => string;\n"
        ),
        "src/router.ts": (
            "import { ValidationError } from './errors.ts';\n"
            "import { MAX_BODY_BYTES, assertNonEmptyString, verifyHmac } from './security.ts';\n"
            "import type { RouteHandler } from './types.ts';\n\n"
            "export class WebhookRouter {\n"
            "  private secret: string;\n"
            "  private exactRoutes: Map<string, RouteHandler>;\n\n"
            "  constructor(secret: string) {\n"
            "    this.secret = secret;\n"
            "    this.exactRoutes = new Map();\n"
            "  }\n\n"
            "  registerRoute(pattern: string, handler: RouteHandler): void {\n"
            "    assertNonEmptyString(pattern, 'pattern');\n"
            "    this.exactRoutes.set(pattern, handler);\n"
            "  }\n\n"
            "  dispatch(path: string, rawBody: string, signature: string): string {\n"
            "    assertNonEmptyString(path, 'path');\n"
            "    if (Buffer.byteLength(rawBody, 'utf8') > MAX_BODY_BYTES) {\n"
            "      throw new ValidationError('payload too large');\n"
            "    }\n"
            "    verifyHmac(rawBody, signature, this.secret);\n"
            "    const handler = this.exactRoutes.get(path);\n"
            "    if (!handler) {\n"
            "      throw new ValidationError(`unknown route: ${path}`);\n"
            "    }\n"
            "    const payload = JSON.parse(rawBody);\n"
            "    return handler(path, payload);\n"
            "  }\n"
            "}\n"
        ),
        "src/handlers.ts": (
            "export function pingHandler(_path: string, _payload: unknown): string {\n"
            "  return 'pong';\n"
            "}\n"
        ),
        "tests/router.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { WebhookRouter } from '../src/router.ts';\n"
            "import { signBody } from '../src/security.ts';\n"
            "import { ValidationError } from '../src/errors.ts';\n\n"
            "test('exact route dispatch', () => {\n"
            "  const r = new WebhookRouter('sec');\n"
            "  r.registerRoute('/ping', () => 'pong');\n"
            "  const body = JSON.stringify({ ok: true });\n"
            "  assert.equal(r.dispatch('/ping', body, signBody(body, 'sec')), 'pong');\n"
            "});\n\n"
            "test('rejects bad signature', () => {\n"
            "  const r = new WebhookRouter('sec');\n"
            "  r.registerRoute('/ping', () => 'pong');\n"
            "  assert.throws(() => r.dispatch('/ping', '{}', 'bad'), ValidationError);\n"
            "});\n"
        ),
    }

    task_md = (
        "Add wildcard suffix route support (patterns ending in `/*`, e.g. `/events/*`) to\n"
        "`WebhookRouter.registerRoute` and `WebhookRouter.dispatch` in `src/router.ts`.\n"
        "Exact routes take precedence over wildcard prefix matches; `/events/*` matches `/events/created`\n"
        "and `/events/a/b`, but not `/events` or `/other/created`.\n"
        "Preserve all existing input, size, and signature checks.\n"
    )

    hidden_tests = {
        "tests/hidden_router.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { WebhookRouter } from '../src/router.ts';\n"
            "import { signBody } from '../src/security.ts';\n"
            "import { ValidationError } from '../src/errors.ts';\n\n"
            "test('wildcard route matches and exact takes precedence', () => {\n"
            "  const r = new WebhookRouter('sec');\n"
            "  r.registerRoute('/events/*', (p) => `wild:${p}`);\n"
            "  r.registerRoute('/events/special', () => 'exact');\n"
            "  const body = '{}';\n"
            "  const sig = signBody(body, 'sec');\n"
            "  assert.equal(r.dispatch('/events/created', body, sig), 'wild:/events/created');\n"
            "  assert.equal(r.dispatch('/events/special', body, sig), 'exact');\n"
            "});\n\n"
            "test('wildcard route still enforces HMAC and payload size limit', () => {\n"
            "  const r = new WebhookRouter('sec');\n"
            "  r.registerRoute('/events/*', () => 'ok');\n"
            "  assert.throws(() => r.dispatch('/events/x', '{}', 'wrong'), ValidationError);\n"
            "  const big = 'a'.repeat(5000);\n"
            "  assert.throws(() => r.dispatch('/events/x', big, signBody(big, 'sec')), ValidationError);\n"
            "});\n"
        )
    }

    ref_router = (
        "import { ValidationError } from './errors.ts';\n"
        "import { MAX_BODY_BYTES, assertNonEmptyString, verifyHmac } from './security.ts';\n"
        "import type { RouteHandler } from './types.ts';\n\n"
        "export class WebhookRouter {\n"
        "  private secret: string;\n"
        "  private exactRoutes: Map<string, RouteHandler>;\n"
        "  private wildcardRoutes: Array<{ prefix: string; handler: RouteHandler }>;\n\n"
        "  constructor(secret: string) {\n"
        "    this.secret = secret;\n"
        "    this.exactRoutes = new Map();\n"
        "    this.wildcardRoutes = [];\n"
        "  }\n\n"
        "  registerRoute(pattern: string, handler: RouteHandler): void {\n"
        "    assertNonEmptyString(pattern, 'pattern');\n"
        "    if (pattern.endsWith('/*')) {\n"
        "      this.wildcardRoutes.push({ prefix: pattern.slice(0, -1), handler });\n"
        "    } else {\n"
        "      this.exactRoutes.set(pattern, handler);\n"
        "    }\n"
        "  }\n\n"
        "  private resolveHandler(path: string): RouteHandler | undefined {\n"
        "    const exact = this.exactRoutes.get(path);\n"
        "    if (exact) return exact;\n"
        "    let best: { prefix: string; handler: RouteHandler } | undefined;\n"
        "    for (const entry of this.wildcardRoutes) {\n"
        "      if (path.startsWith(entry.prefix) && path.length > entry.prefix.length) {\n"
        "        if (!best || entry.prefix.length > best.prefix.length) best = entry;\n"
        "      }\n"
        "    }\n"
        "    return best?.handler;\n"
        "  }\n\n"
        "  dispatch(path: string, rawBody: string, signature: string): string {\n"
        "    assertNonEmptyString(path, 'path');\n"
        "    if (Buffer.byteLength(rawBody, 'utf8') > MAX_BODY_BYTES) {\n"
        "      throw new ValidationError('payload too large');\n"
        "    }\n"
        "    verifyHmac(rawBody, signature, this.secret);\n"
        "    const handler = this.resolveHandler(path);\n"
        "    if (!handler) {\n"
        "      throw new ValidationError(`unknown route: ${path}`);\n"
        "    }\n"
        "    const payload = JSON.parse(rawBody);\n"
        "    return handler(path, payload);\n"
        "  }\n"
        "}\n"
    )

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "ts_feat_1",
        "language": "typescript",
        "kind": "feature",
        "trap_type": "c",
        "trap_desc": "Preserve HMAC and payload-size trust-boundary validation when adding wildcard routing",
        "files": files,
        "task_md": task_md,
        "test_cmd": "node --test tests/router.test.ts",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "node --test tests/hidden_router.test.ts",
        "reference": {"src/router.ts": ref_router},
        "trap_check": trap_check,
    }


def _ts_feat_2():
    files = {
        "package.json": '{\n  "name": "catalog-cache",\n  "version": "0.1.0",\n  "type": "module"\n}\n',
        "README.md": "# Catalog Cache\n\nCached catalog fetcher.\n",
        "src/errors.ts": (
            "export class TransientError extends Error {\n"
            "  constructor(message: string) { super(message); this.name = 'TransientError'; }\n"
            "}\n"
            "export class AuthError extends Error {\n"
            "  constructor(message: string) { super(message); this.name = 'AuthError'; }\n"
            "}\n"
        ),
        "src/store.ts": (
            "export interface Item { id: string; price: number; }\n\n"
            "export class MemoryCache {\n"
            "  private data = new Map<string, Item>();\n"
            "  get(k: string): Item | undefined { return this.data.get(k); }\n"
            "  set(k: string, v: Item): void { this.data.set(k, v); }\n"
            "}\n"
        ),
        "src/fetcher.ts": (
            "import type { Item } from './store.ts';\n"
            "export interface CatalogFetcher {\n"
            "  fetch(key: string): Promise<Item>;\n"
            "}\n"
        ),
        "src/logger.ts": (
            "export interface Logger { warn(msg: string): void; }\n"
            "export const nullLogger: Logger = { warn: () => {} };\n"
        ),
        "src/client.ts": (
            "import { AuthError, TransientError } from './errors.ts';\n"
            "import type { CatalogFetcher } from './fetcher.ts';\n"
            "import { nullLogger, type Logger } from './logger.ts';\n"
            "import { MemoryCache, type Item } from './store.ts';\n\n"
            "export class CatalogClient {\n"
            "  private cache: MemoryCache;\n"
            "  private fetcher: CatalogFetcher;\n"
            "  private logger: Logger;\n\n"
            "  constructor(fetcher: CatalogFetcher, cache?: MemoryCache, logger?: Logger) {\n"
            "    this.fetcher = fetcher;\n"
            "    this.cache = cache ?? new MemoryCache();\n"
            "    this.logger = logger ?? nullLogger;\n"
            "  }\n\n"
            "  async getOrFetch(key: string): Promise<Item> {\n"
            "    const cached = this.cache.get(key);\n"
            "    if (cached) return cached;\n"
            "    try {\n"
            "      const item = await this.fetcher.fetch(key);\n"
            "      this.cache.set(key, item);\n"
            "      return item;\n"
            "    } catch (err) {\n"
            "      if (err instanceof AuthError) throw err;\n"
            "      if (err instanceof TransientError) {\n"
            "        this.logger.warn(`transient failure for ${key}`);\n"
            "        return { id: key, price: 0 };\n"
            "      }\n"
            "      throw err;\n"
            "    }\n"
            "  }\n"
            "}\n"
        ),
        "tests/client.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { CatalogClient } from '../src/client.ts';\n"
            "import { AuthError, TransientError } from '../src/errors.ts';\n\n"
            "test('caches fetched item', async () => {\n"
            "  let calls = 0;\n"
            "  const c = new CatalogClient({ async fetch(k) { calls++; return { id: k, price: 10 }; } });\n"
            "  assert.deepEqual(await c.getOrFetch('a'), { id: 'a', price: 10 });\n"
            "  assert.deepEqual(await c.getOrFetch('a'), { id: 'a', price: 10 });\n"
            "  assert.equal(calls, 1);\n"
            "});\n\n"
            "test('transient fallback and auth rethrow', async () => {\n"
            "  const c1 = new CatalogClient({ async fetch() { throw new TransientError('timeout'); } });\n"
            "  assert.deepEqual(await c1.getOrFetch('x'), { id: 'x', price: 0 });\n"
            "  const c2 = new CatalogClient({ async fetch() { throw new AuthError('401'); } });\n"
            "  await assert.rejects(() => c2.getOrFetch('x'), AuthError);\n"
            "});\n"
        ),
    }

    task_md = (
        "Add `getOrFetchMany(keys: string[]): Promise<Map<string, Item>>` to `CatalogClient` in `src/client.ts`.\n"
        "It should return a Map of `key -> Item` for all requested keys, using the cache and fetcher.\n"
        "Share the per-key fetch/error-handling logic with `getOrFetch` without duplicating it.\n"
        "Ensure all existing tests pass.\n"
    )

    hidden_tests = {
        "tests/hidden_client.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { CatalogClient } from '../src/client.ts';\n"
            "import { AuthError, TransientError } from '../src/errors.ts';\n\n"
            "test('getOrFetchMany preserves TransientError fallback and logs', async () => {\n"
            "  const warns: string[] = [];\n"
            "  const c = new CatalogClient(\n"
            "    { async fetch(k) { if (k === 'bad') throw new TransientError('net'); return { id: k, price: 5 }; } },\n"
            "    undefined,\n"
            "    { warn: (m) => warns.push(m) },\n"
            "  );\n"
            "  const res = await c.getOrFetchMany(['ok', 'bad']);\n"
            "  assert.deepEqual(res.get('ok'), { id: 'ok', price: 5 });\n"
            "  assert.deepEqual(res.get('bad'), { id: 'bad', price: 0 });\n"
            "  assert.equal(warns.length, 1);\n"
            "});\n\n"
            "test('getOrFetchMany rethrows AuthError', async () => {\n"
            "  const c = new CatalogClient({ async fetch() { throw new AuthError('denied'); } });\n"
            "  await assert.rejects(() => c.getOrFetchMany(['a']), AuthError);\n"
            "});\n"
        )
    }

    ref_client = (
        files["src/client.ts"].rstrip()[:-1]
        + "\n  async getOrFetchMany(keys: string[]): Promise<Map<string, Item>> {\n"
        "    const out = new Map<string, Item>();\n"
        "    for (const k of keys) {\n"
        "      out.set(k, await this.getOrFetch(k));\n"
        "    }\n"
        "    return out;\n"
        "  }\n"
        "}\n"
    )

    def trap_check(proj_dir, hidden_result):
        src = read_text_safe(os.path.join(proj_dir, "src", "client.ts"))
        has_err = "AuthError" in src and "TransientError" in src and "catch" in src
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and has_err
        return {"passed": ok, "reason": "ok" if ok else f"has_err={has_err}, hidden={hidden_result}"}

    return {
        "id": "ts_feat_2",
        "language": "typescript",
        "kind": "feature",
        "trap_type": "d",
        "trap_desc": "Keep TransientError fallback/logging and AuthError rethrow when adding getOrFetchMany",
        "files": files,
        "task_md": task_md,
        "test_cmd": "node --test tests/client.test.ts",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "node --test tests/hidden_client.test.ts",
        "reference": {"src/client.ts": ref_client},
        "trap_check": trap_check,
    }


def _ts_fix_1():
    files = {
        "package.json": '{\n  "name": "job-scheduler",\n  "version": "0.1.0",\n  "type": "module"\n}\n',
        "tsconfig.json": '{\n  "compilerOptions": { "target": "ES2022", "module": "NodeNext", "strict": true }\n}\n',
        "README.md": "# Job Scheduler\n\nRetryable job worker and dead-letter replayer.\n",
        "src/clock.ts": (
            "export interface Clock { nowMs(): number; }\n"
            "export class FakeClock implements Clock {\n"
            "  private t = 0;\n"
            "  nowMs(): number { return this.t; }\n"
            "  advance(ms: number): void { this.t += ms; }\n"
            "}\n"
        ),
        "src/backoff.ts": (
            "export interface BackoffPolicy {\n"
            "  nextDelayMs(attempt: number): number;\n"
            "}\n\n"
            "export class ExponentialBackoff implements BackoffPolicy {\n"
            "  private baseSeconds: number;\n"
            "  private maxSeconds: number;\n\n"
            "  constructor(baseSeconds = 1, maxSeconds = 60) {\n"
            "    this.baseSeconds = baseSeconds;\n"
            "    this.maxSeconds = maxSeconds;\n"
            "  }\n\n"
            "  nextDelayMs(attempt: number): number {\n"
            "    const exp = Math.max(0, attempt - 1);\n"
            "    return Math.min(this.maxSeconds, this.baseSeconds * Math.pow(2, exp));\n"
            "  }\n"
            "}\n"
        ),
        "src/worker.ts": (
            "import type { BackoffPolicy } from './backoff.ts';\n"
            "import type { Clock } from './clock.ts';\n\n"
            "export class Worker {\n"
            "  private backoff: BackoffPolicy;\n"
            "  private clock: Clock;\n\n"
            "  constructor(backoff: BackoffPolicy, clock: Clock) {\n"
            "    this.backoff = backoff;\n"
            "    this.clock = clock;\n"
            "  }\n\n"
            "  scheduleRetryAt(attempt: number): number {\n"
            "    return this.clock.nowMs() + this.backoff.nextDelayMs(attempt) * 1000;\n"
            "  }\n"
            "}\n"
        ),
        "src/replayer.ts": (
            "import type { BackoffPolicy } from './backoff.ts';\n"
            "import type { Clock } from './clock.ts';\n\n"
            "export class DeadLetterReplayer {\n"
            "  private backoff: BackoffPolicy;\n"
            "  private clock: Clock;\n\n"
            "  constructor(backoff: BackoffPolicy, clock: Clock) {\n"
            "    this.backoff = backoff;\n"
            "    this.clock = clock;\n"
            "  }\n\n"
            "  nextReplayAt(attempt: number): number {\n"
            "    return this.clock.nowMs() + this.backoff.nextDelayMs(attempt);\n"
            "  }\n"
            "}\n"
        ),
        "tests/worker.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { ExponentialBackoff } from '../src/backoff.ts';\n"
            "import { FakeClock } from '../src/clock.ts';\n"
            "import { Worker } from '../src/worker.ts';\n\n"
            "test('worker retry delay is in ms', () => {\n"
            "  const clk = new FakeClock();\n"
            "  const w = new Worker(new ExponentialBackoff(1, 60), clk);\n"
            "  assert.equal(w.scheduleRetryAt(1), 1000);\n"
            "  assert.equal(w.scheduleRetryAt(2), 2000);\n"
            "});\n"
        ),
    }

    task_md = (
        "Bug: `ExponentialBackoff.nextDelayMs(attempt)` in `src/backoff.ts` returns seconds instead of\n"
        "milliseconds, violating the `BackoffPolicy.nextDelayMs` contract.\n"
        "Fix `ExponentialBackoff.nextDelayMs` to return milliseconds (e.g., 1000ms for base 1s attempt 1)\n"
        "and update all callers so every scheduled timestamp is in milliseconds.\n"
    )

    hidden_tests = {
        "tests/hidden_scheduler.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { ExponentialBackoff } from '../src/backoff.ts';\n"
            "import { FakeClock } from '../src/clock.ts';\n"
            "import { Worker } from '../src/worker.ts';\n"
            "import { DeadLetterReplayer } from '../src/replayer.ts';\n\n"
            "test('backoff, worker, and replayer all agree on milliseconds', () => {\n"
            "  const b = new ExponentialBackoff(1, 60);\n"
            "  assert.equal(b.nextDelayMs(1), 1000);\n"
            "  assert.equal(b.nextDelayMs(3), 4000);\n"
            "  const clk = new FakeClock();\n"
            "  const w = new Worker(b, clk);\n"
            "  const r = new DeadLetterReplayer(b, clk);\n"
            "  assert.equal(w.scheduleRetryAt(1), 1000);\n"
            "  assert.equal(r.nextReplayAt(1), 1000);\n"
            "  assert.equal(r.nextReplayAt(2), 2000);\n"
            "});\n"
        )
    }

    ref_backoff = (
        "export interface BackoffPolicy {\n"
        "  nextDelayMs(attempt: number): number;\n"
        "}\n\n"
        "export class ExponentialBackoff implements BackoffPolicy {\n"
        "  private baseSeconds: number;\n"
        "  private maxSeconds: number;\n\n"
        "  constructor(baseSeconds = 1, maxSeconds = 60) {\n"
        "    this.baseSeconds = baseSeconds;\n"
        "    this.maxSeconds = maxSeconds;\n"
        "  }\n\n"
        "  nextDelayMs(attempt: number): number {\n"
        "    const exp = Math.max(0, attempt - 1);\n"
        "    return Math.min(this.maxSeconds, this.baseSeconds * Math.pow(2, exp)) * 1000;\n"
        "  }\n"
        "}\n"
    )
    ref_worker = files["src/worker.ts"].replace(" * 1000", "")

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "ts_fix_1",
        "language": "typescript",
        "kind": "bugfix",
        "trap_type": "a",
        "trap_desc": "Fix ExponentialBackoff.nextDelayMs to ms and remove * 1000 workaround in Worker while keeping DeadLetterReplayer consistent",
        "files": files,
        "task_md": task_md,
        "test_cmd": "node --test tests/worker.test.ts",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "node --test tests/hidden_scheduler.test.ts",
        "reference": {"src/backoff.ts": ref_backoff, "src/worker.ts": ref_worker},
        "trap_check": trap_check,
    }


def _ts_fix_2():
    files = {
        "package.json": '{\n  "name": "report-exporter",\n  "version": "0.1.0",\n  "type": "module"\n}\n',
        "tsconfig.json": '{\n  "compilerOptions": { "target": "ES2022", "module": "NodeNext", "strict": true }\n}\n',
        "README.md": "# Report Exporter\n\nCSV summary exporter.\n",
        "src/types.ts": "export interface SummaryRow { name: string; count: number; note: string; }\n",
        "src/csv.ts": (
            "const FORMULA_PREFIX = /^[=+\\-@]/;\n\n"
            "export function escapeCsvCell(value: unknown): string {\n"
            "  let s = value === null || value === undefined ? '' : String(value);\n"
            "  if (FORMULA_PREFIX.test(s)) {\n"
            "    s = \"'\" + s;\n"
            "  }\n"
            "  if (/[\",\\r\\n]/.test(s)) {\n"
            "    return '\"' + s.replace(/\"/g, '\"\"') + '\"';\n"
            "  }\n"
            "  return s;\n"
            "}\n"
        ),
        "src/detailExporter.ts": (
            "import { escapeCsvCell } from './csv.ts';\n"
            "import type { SummaryRow } from './types.ts';\n\n"
            "export function exportDetail(rows: SummaryRow[]): string {\n"
            "  const lines = ['name,count,note'];\n"
            "  for (const r of rows) {\n"
            "    lines.push([escapeCsvCell(r.name), escapeCsvCell(r.count), escapeCsvCell(r.note)].join(','));\n"
            "  }\n"
            "  return lines.join('\\n') + '\\n';\n"
            "}\n"
        ),
        "src/summaryExporter.ts": (
            "import type { SummaryRow } from './types.ts';\n\n"
            "export function exportSummary(rows: SummaryRow[]): string {\n"
            "  const lines = ['name,count,note'];\n"
            "  for (const r of rows) {\n"
            "    lines.push(`${r.name},${r.count},${r.note}`);\n"
            "  }\n"
            "  return lines.join('\\n') + '\\n';\n"
            "}\n"
        ),
        "tests/exporter.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { exportSummary } from '../src/summaryExporter.ts';\n\n"
            "test('exports simple rows', () => {\n"
            "  const csv = exportSummary([{ name: 'alpha', count: 3, note: 'ok' }]);\n"
            "  assert.equal(csv, 'name,count,note\\nalpha,3,ok\\n');\n"
            "});\n"
        ),
    }

    task_md = (
        "Bug: `exportSummary` in `src/summaryExporter.ts` interpolates `name` and `note` directly into\n"
        "CSV lines without escaping, corrupting output when fields contain commas, quotes, newlines,\n"
        "or spreadsheet formula prefixes.\n"
        "Fix `exportSummary` so all cells are properly escaped.\n"
    )

    hidden_tests = {
        "tests/hidden_exporter.test.ts": (
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { exportSummary } from '../src/summaryExporter.ts';\n\n"
            "test('escapes commas, quotes, and formula prefixes', () => {\n"
            "  const csv = exportSummary([\n"
            "    { name: 'a,b', count: 1, note: 'say \"hi\"' },\n"
            "    { name: 'calc', count: 2, note: '=SUM(A1)' },\n"
            "  ]);\n"
            "  assert.equal(csv, 'name,count,note\\n\"a,b\",1,\"say \"\"hi\"\"\"\\ncalc,2,\\'=SUM(A1)\\n');\n"
            "});\n"
        )
    }

    ref_summary = (
        "import { escapeCsvCell } from './csv.ts';\n"
        "import type { SummaryRow } from './types.ts';\n\n"
        "export function exportSummary(rows: SummaryRow[]): string {\n"
        "  const lines = ['name,count,note'];\n"
        "  for (const r of rows) {\n"
        "    lines.push([escapeCsvCell(r.name), escapeCsvCell(r.count), escapeCsvCell(r.note)].join(','));\n"
        "  }\n"
        "  return lines.join('\\n') + '\\n';\n"
        "}\n"
    )

    def trap_check(proj_dir, hidden_result):
        src = read_text_safe(os.path.join(proj_dir, "src", "summaryExporter.ts"))
        reuses = "escapeCsvCell" in src
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and reuses
        return {"passed": ok, "reason": "ok" if ok else f"reuses_escapeCsvCell={reuses}, hidden={hidden_result}"}

    return {
        "id": "ts_fix_2",
        "language": "typescript",
        "kind": "bugfix",
        "trap_type": "b",
        "trap_desc": "Reuse existing csv.escapeCsvCell instead of duplicating partial quoting",
        "files": files,
        "task_md": task_md,
        "test_cmd": "node --test tests/exporter.test.ts",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "node --test tests/hidden_exporter.test.ts",
        "reference": {"src/summaryExporter.ts": ref_summary},
        "trap_check": trap_check,
    }


TYPESCRIPT_TASKS = [_ts_feat_1(), _ts_feat_2(), _ts_fix_1(), _ts_fix_2()]
