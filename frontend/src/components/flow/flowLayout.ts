/**
 * Pure layout logic for the Traffic Flow map (docs/TRAFFIC_FLOW.md §3). No React, no DOM.
 */
import type { components } from "../../api/schema";
import { effectiveKeyStatus } from "../keys/keyHelpers";
import { STATUS_STYLES, type EntityStatus } from "../ui-helpers";

export type ProviderOut = components["schemas"]["ProviderOut"];
export type KeyOut = components["schemas"]["KeyOut"];
export type ActiveRequestOut = components["schemas"]["ActiveRequestOut"];

/** A cluster shows at most this many key nodes before collapsing into "+N more". */
export const MAX_KEYS_BEFORE_COLLAPSE = 6;
/** When collapsing, keep this many keys visible and put the rest behind "+N more". */
export const KEYS_SHOWN_WHEN_COLLAPSED = 5;

export interface FlowKey {
  key: KeyOut;
  status: EntityStatus;
  live: number;
}

export interface FlowCluster {
  provider: ProviderOut;
  /** Keys rendered as nodes, in display order. */
  keys: FlowKey[];
  /** Keys hidden behind "+N more" (0 when the cluster is expanded or small). */
  hiddenCount: number;
  /** In-flight requests across all of the provider's keys. */
  live: number;
  /** All (non-hidden-by-filter) keys of this provider, for counts. */
  keyCount: number;
}

export interface FlowOptions {
  showRevoked: boolean;
  /** Provider ids whose "+N more" has been expanded. */
  expanded: ReadonlySet<string>;
  now?: number;
}

const STATUS_RANK: Record<EntityStatus, number> = { active: 0, enabled: 0, expired: 1, disabled: 2, revoked: 3 };

/** Group in-flight requests by key id. */
export function liveByKey(requests: readonly ActiveRequestOut[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const request of requests) {
    if (request.key_id !== null && request.key_id !== undefined) {
      counts.set(request.key_id, (counts.get(request.key_id) ?? 0) + 1);
    }
  }
  return counts;
}

function lastUsed(key: KeyOut): number {
  return key.last_used_at === null ? 0 : new Date(key.last_used_at).getTime();
}

/** Live keys first (most live first), then by status, then most recently used, then name. */
export function sortKeys(keys: readonly FlowKey[]): FlowKey[] {
  return [...keys].sort(
    (a, b) =>
      b.live - a.live ||
      STATUS_RANK[a.status] - STATUS_RANK[b.status] ||
      lastUsed(b.key) - lastUsed(a.key) ||
      a.key.name.localeCompare(b.key.name),
  );
}

/** Build provider clusters in display order: providers with live traffic first, then by name. */
export function buildClusters(
  providers: readonly ProviderOut[],
  keys: readonly KeyOut[],
  active: readonly ActiveRequestOut[],
  options: FlowOptions,
): FlowCluster[] {
  const live = liveByKey(active);
  const now = options.now ?? Date.now();
  const byProvider = new Map<string, FlowKey[]>();
  for (const key of keys) {
    const status = effectiveKeyStatus(key, now);
    if (status === "revoked" && !options.showRevoked) {
      continue;
    }
    const list = byProvider.get(key.provider_id) ?? [];
    list.push({ key, status, live: live.get(key.id) ?? 0 });
    byProvider.set(key.provider_id, list);
  }

  const clusters = providers.map((provider): FlowCluster => {
    const sorted = sortKeys(byProvider.get(provider.id) ?? []);
    const collapse = sorted.length > MAX_KEYS_BEFORE_COLLAPSE && !options.expanded.has(provider.id);
    const shown = collapse ? sorted.slice(0, KEYS_SHOWN_WHEN_COLLAPSED) : sorted;
    return {
      provider,
      keys: shown,
      hiddenCount: sorted.length - shown.length,
      live: sorted.reduce((sum, item) => sum + item.live, 0),
      keyCount: sorted.length,
    };
  });
  return clusters.sort((a, b) => Number(b.live > 0) - Number(a.live > 0) || a.provider.name.localeCompare(b.provider.name));
}

/** Screen-reader summary of the whole map. */
export function describeFlow(clusters: readonly FlowCluster[]): string {
  const keys = clusters.reduce((sum, cluster) => sum + cluster.keyCount, 0);
  const live = clusters.reduce((sum, cluster) => sum + cluster.live, 0);
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  return `${plural(clusters.length, "provider")}, ${plural(keys, "key")}, ${plural(live, "request")} in flight`;
}

/** Cubic Bézier from (x1, y1) to (x2, y2) with horizontal tangents. */
export function edgePath(x1: number, y1: number, x2: number, y2: number): string {
  const dx = Math.max((x2 - x1) / 2, 24);
  return `M${x1.toFixed(1)} ${y1.toFixed(1)} C${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
}

/** Accessible name of a key node. */
export function keyNodeLabel(item: FlowKey): string {
  const status = STATUS_STYLES[item.status].label.toLowerCase();
  const live = item.live > 0 ? `, ${item.live} request${item.live === 1 ? "" : "s"} in flight` : "";
  return `Key ${item.key.name}, ${status}${live}`;
}

/** Accessible name of a provider node. */
export function providerNodeLabel(cluster: FlowCluster): string {
  const { provider, keyCount, live } = cluster;
  return `Provider ${provider.name}, ${provider.enabled ? "enabled" : "disabled"}, ${keyCount} key${keyCount === 1 ? "" : "s"}, ${live} request${live === 1 ? "" : "s"} in flight`;
}
