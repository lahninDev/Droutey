import { formatUsd } from "../../format";
import type { components } from "../../api/schema";
import type { EntityStatus } from "../ui-helpers";

type KeyOut = components["schemas"]["KeyOut"];

/** Relative time such as "just now", "5 min ago", "3 h ago", "2 d ago"; "Never" for null. */
export function formatRelativeTime(value: string | null, now: number = Date.now()): string {
  if (value === null) {
    return "Never";
  }
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) {
    return value;
  }
  const seconds = Math.round((now - time) / 1000);
  if (seconds < 0) {
    return "just now";
  }
  if (seconds < 45) {
    return "just now";
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return `${Math.max(minutes, 1)} min ago`;
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return `${hours} h ago`;
  }
  const days = Math.round(hours / 24);
  if (days < 60) {
    return `${days} d ago`;
  }
  const months = Math.round(days / 30);
  return `${months} mo ago`;
}

export function formatAbsolute(value: string | null): string {
  if (value === null) {
    return "Never";
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

/** Status shown to the admin: an active key past its expiry is "expired". */
export function effectiveKeyStatus(key: Pick<KeyOut, "status" | "expires_at">, now: number = Date.now()): EntityStatus {
  if (key.status === "revoked") {
    return "revoked";
  }
  if (key.expires_at !== null) {
    const expires = new Date(key.expires_at).getTime();
    if (!Number.isNaN(expires) && expires <= now) {
      return "expired";
    }
  }
  return key.status;
}

/** First `max` patterns plus the number hidden. */
export function collapseModels(models: readonly string[], max = 2): { shown: string[]; hidden: number } {
  return { shown: models.slice(0, max), hidden: Math.max(models.length - max, 0) };
}

function money(value: string): string {
  return formatUsd(value, 2) ?? value;
}

/** Compact one-line limits summary, empty array when the key has no limits. */
export function limitParts(key: KeyOut): string[] {
  const parts: string[] = [];
  if (key.rpm_limit !== null) {
    parts.push(`${key.rpm_limit} rpm`);
  }
  if (key.max_concurrency !== null) {
    parts.push(`${key.max_concurrency} concurrent`);
  }
  if (key.daily_request_limit !== null) {
    parts.push(`${key.daily_request_limit.toLocaleString("en-US")} req/day`);
  }
  if (key.daily_cost_limit !== null) {
    parts.push(`${money(key.daily_cost_limit)}/day`);
  }
  if (key.monthly_cost_limit !== null) {
    parts.push(`${money(key.monthly_cost_limit)}/mo`);
  }
  return parts;
}
