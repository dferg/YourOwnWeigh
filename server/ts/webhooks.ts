/** Outgoing reading webhook: one JSON POST per stored measurement group.
 * Delivery happens after the scale's upload has been committed and never
 * changes the reply to the scale. See contracts/webhooks/v1/README.md.
 */
import { metricValue, namedMetrics, storedMeasures } from "./metrics.ts";
import { queueReadingPush, type PushEnv } from "./push.ts";

export const WEBHOOK_URL_SETTING = "reading_webhook_url";
export const WEBHOOK_LAST_SETTING = "reading_webhook_last";
export const WEBHOOK_VERSION = 1;
const TIMEOUT_MS = 10_000;

export type WebhookEvent = "reading.created" | "reading.assigned" | "test";
export interface WebhookEnv extends PushEnv {
  DB: D1Database;
  /** Keeps the delivery alive after the response (Workers `ctx.waitUntil`). */
  waitUntil?: (task: Promise<unknown>) => void;
  /** Test seam; production uses the runtime's fetch. */
  webhookFetch?: typeof fetch;
}
export type WebhookResult = {
  at: number;
  event: WebhookEvent;
  ok: boolean;
  status?: number;
  error?: string;
};

type Row = Record<string, any>;

/** Returns the normalised URL, "" to disable, or null when unusable. */
export function webhookUrl(raw: string): string | null {
  const text = raw.trim();
  if (!text) return "";
  if (text.length > 2048) return null;
  try {
    const url = new URL(text);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

const candidates = (value: unknown): unknown => {
  try {
    return JSON.parse(String(value));
  } catch {
    return [];
  }
};

/** The reading object shared by the Readings API and webhook deliveries. */
export function readingJson(r: Row, includeMetrics: boolean) {
  const trusted = r.time_quality === "trusted";
  return {
    id: r.id,
    scale: r.scale_label,
    meastime: r.meastime,
    timestamp: trusted ? new Date(r.meastime * 1000).toISOString() : null,
    time_quality: r.time_quality,
    received_at: new Date(r.first_received_at * 1000).toISOString(),
    ordering_time: trusted ? r.meastime : r.first_received_at,
    weight_kg:
      r.weight_value === null
        ? null
        : metricValue(Number(r.weight_value), Number(r.weight_unit)),
    ...(includeMetrics
      ? {
          metrics: namedMetrics(r),
          measures: storedMeasures(r),
          group: r.group_json
            ? JSON.parse(r.group_json)
            : { meastime: r.meastime, measures: storedMeasures(r) },
        }
      : {}),
    value: r.weight_value,
    unit: r.weight_unit,
    attribution: r.attribution,
    candidate_ids: candidates(r.candidate_ids),
  };
}

async function configuredUrl(db: D1Database): Promise<string | null> {
  const row = await db
    .prepare("SELECT value FROM settings WHERE key=?")
    .bind(WEBHOOK_URL_SETTING)
    .first<{ value: string }>();
  return row?.value || null;
}

async function post(
  env: WebhookEnv,
  url: string,
  event: WebhookEvent,
  body: object,
): Promise<WebhookResult> {
  const result: WebhookResult = {
    at: Math.floor(Date.now() / 1000),
    event,
    ok: false,
  };
  try {
    const response = await (env.webhookFetch ?? fetch)(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "User-Agent": "YourOwnWeigh-Webhook/1",
      },
      body: JSON.stringify(body),
      redirect: "manual",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    await response.body?.cancel();
    result.status = response.status;
    result.ok = response.status >= 200 && response.status < 300;
  } catch (cause) {
    // Never record the URL: it is the receiver's credential.
    result.error =
      cause instanceof Error && cause.name === "TimeoutError"
        ? "timed out"
        : "connection failed";
  }
  return result;
}

const remember = (db: D1Database, result: WebhookResult) =>
  db
    .prepare(
      "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
    )
    .bind(WEBHOOK_LAST_SETTING, JSON.stringify(result))
    .run();

async function deliver(
  env: WebhookEnv,
  event: WebhookEvent,
  column: "payload_hash" | "id",
  keys: (string | number)[],
): Promise<void> {
  const url = await configuredUrl(env.DB);
  if (!url || !keys.length) return;
  // Oldest first, so a receiver that keeps only the latest value ends on the
  // newest reading when a scale uploads a backlog.
  const { results } = await env.DB.prepare(
    `SELECT r.*,s.label AS scale_label,u.name AS user_name,u.short_name AS user_short_name
     FROM readings r JOIN scales s ON s.id=r.scale_id LEFT JOIN users u ON u.id=r.user_id
     WHERE r.${column} IN (${keys.map(() => "?").join(",")})
     ORDER BY (CASE WHEN r.time_quality='trusted' THEN r.meastime ELSE r.first_received_at END),r.id`,
  )
    .bind(...keys)
    .all<Row>();
  let last: WebhookResult | undefined;
  for (const row of results ?? []) {
    last = await post(env, url, event, {
      version: WEBHOOK_VERSION,
      event,
      user:
        row.user_id === null
          ? null
          : {
              id: row.user_id,
              name: row.user_name,
              short_name: row.user_short_name,
            },
      reading: readingJson(row, true),
    });
    if (!last.ok) break;
  }
  if (last) await remember(env.DB, last);
}

/** Start delivery without delaying or failing the caller. */
export function queueReadingWebhook(
  env: WebhookEnv,
  event: "reading.created" | "reading.assigned",
  column: "payload_hash" | "id",
  keys: (string | number)[],
): void {
  if (!keys.length) return;
  queueReadingPush(env, column, keys);
  const task = deliver(env, event, column, keys).catch(() => {
    console.error("Reading webhook delivery failed");
  });
  env.waitUntil?.(task);
}

/** Synchronous delivery for the Settings page's Send Test button. */
export async function sendTestWebhook(
  env: WebhookEnv,
): Promise<WebhookResult | null> {
  const url = await configuredUrl(env.DB);
  if (!url) return null;
  const result = await post(env, url, "test", {
    version: WEBHOOK_VERSION,
    event: "test",
    user: null,
    reading: null,
  });
  await remember(env.DB, result);
  return result;
}

export function parseWebhookResult(raw: string | null): WebhookResult | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw);
    return typeof value?.at === "number" && typeof value?.ok === "boolean"
      ? value
      : null;
  } catch {
    return null;
  }
}
