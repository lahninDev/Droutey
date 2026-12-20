import { describe, expect, it } from "vitest";

import { formatCompact, formatUsd, trimDecimal } from "./format";

describe("formatUsd", () => {
  it.each([
    ["0.000118", 4, "$0.0001"],
    ["1.23456", 4, "$1.2346"],
    ["0.999999", 4, "$1.0000"],
    ["9.995", 2, "$10.00"],
    ["0.41", 2, "$0.41"],
    ["-0.00001", 4, "$0.0000"],
    ["12", 2, "$12.00"],
    ["0.000118", 2, "<$0.01"],
    ["0.004999", 2, "<$0.01"],
    ["0.005", 2, "$0.01"],
    ["0.00004", 4, "<$0.0001"],
    ["0", 2, "$0.00"],
    ["0.000000", 2, "$0.00"],
  ])("%s with %i digits -> %s", (amount, digits, expected) => {
    expect(formatUsd(amount, digits)).toBe(expected);
  });

  it("rejects non-decimal input", () => {
    expect(formatUsd("abc")).toBeNull();
    expect(formatUsd("1e3")).toBeNull();
  });
});

describe("trimDecimal", () => {
  it.each([
    ["1.000000", "1.00"],
    ["0.075000", "0.075"],
    ["15", "15.00"],
    ["0.000001", "0.000001"],
    ["abc", "abc"],
  ])("%s -> %s", (input, expected) => {
    expect(trimDecimal(input)).toBe(expected);
  });
});

describe("formatCompact", () => {
  it("abbreviates", () => {
    expect(formatCompact(950)).toBe("950");
    expect(formatCompact(28_700_000)).toBe("28.7M");
  });
});
