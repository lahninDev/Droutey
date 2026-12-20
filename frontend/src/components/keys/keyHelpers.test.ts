import { describe, expect, it } from "vitest";

import { collapseModels, effectiveKeyStatus, formatRelativeTime } from "./keyHelpers";

const NOW = new Date("2026-12-20T12:00:00Z").getTime();
const ago = (ms: number) => new Date(NOW - ms).toISOString();

describe("formatRelativeTime", () => {
  it("handles null, recent, minutes, hours and days", () => {
    expect(formatRelativeTime(null, NOW)).toBe("Never");
    expect(formatRelativeTime(ago(5000), NOW)).toBe("just now");
    expect(formatRelativeTime(ago(5 * 60_000), NOW)).toBe("5 min ago");
    expect(formatRelativeTime(ago(3 * 3_600_000), NOW)).toBe("3 h ago");
    expect(formatRelativeTime(ago(2 * 86_400_000), NOW)).toBe("2 d ago");
  });
});

describe("collapseModels", () => {
  it("keeps two and counts the rest", () => {
    expect(collapseModels(["a", "b", "c", "d"])).toEqual({ shown: ["a", "b"], hidden: 2 });
    expect(collapseModels(["a"])).toEqual({ shown: ["a"], hidden: 0 });
  });
});

describe("effectiveKeyStatus", () => {
  it("reports expired for past expiry but keeps revoked", () => {
    const past = ago(1000);
    expect(effectiveKeyStatus({ status: "active", expires_at: past }, NOW)).toBe("expired");
    expect(effectiveKeyStatus({ status: "revoked", expires_at: past }, NOW)).toBe("revoked");
    expect(effectiveKeyStatus({ status: "active", expires_at: null }, NOW)).toBe("active");
  });
});
