import { describe, expect, it } from "vitest";

import {
  buildClusters,
  describeFlow,
  edgePath,
  keyNodeLabel,
  liveByKey,
  type ActiveRequestOut,
  type KeyOut,
  type ProviderOut,
} from "./flowLayout";

const NOW = new Date("2026-12-20T12:00:00Z").getTime();

function provider(id: string, name: string): ProviderOut {
  return {
    id, name, kind: "openai", base_url: "http://x/v1", credential_hint: "…0000", enabled: true,
    daily_cost_limit: null, monthly_cost_limit: null, key_count: 0, created_at: "", updated_at: "",
  } as unknown as ProviderOut;
}

function key(id: string, providerId: string, overrides: Partial<KeyOut> = {}): KeyOut {
  return {
    id, name: id, provider_id: providerId, provider_name: "p", key_prefix: "drt_" + id, status: "active",
    allowed_models: [], expires_at: null, last_used_at: null, revoked_at: null, created_at: "", updated_at: "",
    ...overrides,
  } as unknown as KeyOut;
}

function active(keyId: string): ActiveRequestOut {
  return { request_id: keyId + Math.random(), key_id: keyId, key_name: keyId, provider_id: "p", model: "m", stream: true,
    started_at: "", age_ms: 10 } as unknown as ActiveRequestOut;
}

const opts = { showRevoked: false, expanded: new Set<string>(), now: NOW };

describe("buildClusters", () => {
  it("orders keys: live first, then status, then most recently used", () => {
    const keys = [
      key("old", "a", { last_used_at: "2026-12-19T00:00:00Z" }),
      key("off", "a", { status: "disabled" }),
      key("recent", "a", { last_used_at: "2026-12-20T11:00:00Z" }),
      key("busy", "a"),
    ];
    const [cluster] = buildClusters([provider("a", "a")], keys, [active("busy"), active("busy")], opts);
    expect(cluster.keys.map((k) => k.key.id)).toEqual(["busy", "recent", "old", "off"]);
    expect(cluster.live).toBe(2);
    expect(cluster.keys[0].live).toBe(2);
  });

  it("puts providers with live traffic first, then sorts by name", () => {
    const clusters = buildClusters(
      [provider("a", "alpha"), provider("b", "beta"), provider("c", "charlie")],
      [key("k", "c")],
      [active("k")],
      opts,
    );
    expect(clusters.map((c) => c.provider.name)).toEqual(["charlie", "alpha", "beta"]);
  });

  it("collapses clusters with more than 6 keys into 5 + more, unless expanded", () => {
    const keys = Array.from({ length: 8 }, (_, i) => key(`k${i}`, "a"));
    const [collapsed] = buildClusters([provider("a", "a")], keys, [], opts);
    expect(collapsed.keys).toHaveLength(5);
    expect(collapsed.hiddenCount).toBe(3);
    const [expanded] = buildClusters([provider("a", "a")], keys, [], { ...opts, expanded: new Set(["a"]) });
    expect(expanded.keys).toHaveLength(8);
    expect(expanded.hiddenCount).toBe(0);
    const six = buildClusters([provider("a", "a")], keys.slice(0, 6), [], opts)[0];
    expect(six.hiddenCount).toBe(0);
  });

  it("hides revoked keys unless asked, and marks expired keys", () => {
    const keys = [key("r", "a", { status: "revoked" }), key("e", "a", { expires_at: "2026-12-01T00:00:00Z" })];
    expect(buildClusters([provider("a", "a")], keys, [], opts)[0].keys.map((k) => k.status)).toEqual(["expired"]);
    const shown = buildClusters([provider("a", "a")], keys, [], { ...opts, showRevoked: true })[0];
    expect(shown.keys.map((k) => k.status)).toEqual(["expired", "revoked"]);
  });
});

describe("helpers", () => {
  it("counts live requests by key", () => {
    expect(liveByKey([active("a"), active("a"), active("b")])).toEqual(new Map([["a", 2], ["b", 1]]));
  });

  it("summarises the map for screen readers", () => {
    const clusters = buildClusters([provider("a", "a")], [key("k", "a")], [active("k")], opts);
    expect(describeFlow(clusters)).toBe("1 provider, 1 key, 1 request in flight");
  });

  it("labels key nodes with status and live count", () => {
    const [cluster] = buildClusters([provider("a", "a")], [key("hermes", "a")], [active("hermes"), active("hermes")], opts);
    expect(keyNodeLabel(cluster.keys[0])).toBe("Key hermes, active, 2 requests in flight");
  });

  it("draws a horizontal-tangent curve", () => {
    expect(edgePath(0, 10, 200, 50)).toBe("M0.0 10.0 C100.0 10.0, 100.0 50.0, 200.0 50.0");
  });
});
