/** Display formatting helpers. Money stays a decimal string end to end (ADR-014): no float arithmetic. */

/**
 * Format a decimal money string as `$1.2345`, rounded half-up to `fractionDigits` (1–6) without floats.
 * A positive amount too small to show at that precision renders as `<$0.01` (or `<$0.0001` …) instead of a
 * misleading `$0.00`: cheap models (e.g. DeepSeek) often cost fractions of a cent per request.
 * Returns null when the input is not a plain decimal string.
 */
export function formatUsd(amount: string, fractionDigits = 4): string | null {
  const match = /^(-?)(\d+)(?:\.(\d*))?$/.exec(amount.trim());
  if (match === null) {
    return null;
  }
  const digitsAfter = Math.min(Math.max(Math.trunc(fractionDigits), 1), 6);
  const negative = match[1] === "-";
  const wholeRaw = match[2].replace(/^0+(?=\d)/, "");
  const padded = `${match[3] ?? ""}${"0".repeat(digitsAfter + 1)}`;
  const kept = padded.slice(0, digitsAfter);
  const roundDigit = Number(padded.charAt(digitsAfter));

  let digits = `${wholeRaw}${kept}`.split("");
  if (roundDigit >= 5) {
    let carry = 1;
    for (let index = digits.length - 1; index >= 0 && carry > 0; index -= 1) {
      const value = Number(digits[index]) + carry;
      if (value === 10) {
        digits[index] = "0";
      } else {
        digits[index] = String(value);
        carry = 0;
      }
    }
    if (carry > 0) {
      digits = ["1", ...digits];
    }
  }

  const combined = digits.join("");
  const whole = combined.slice(0, -digitsAfter).replace(/^0+(?=\d)/, "") || "0";
  const fraction = combined.slice(-digitsAfter);
  const isZero = /^0+$/.test(`${whole}${fraction}`);
  if (isZero && !negative && /[1-9]/.test(`${wholeRaw}${match[3] ?? ""}`)) {
    return `<$0.${"0".repeat(digitsAfter - 1)}1`;
  }
  const sign = negative && !isZero ? "-" : "";
  return `${sign}$${whole}.${fraction}`;
}

/** Trim trailing zeros from a decimal string, keeping at least `minDigits` fraction digits: "1.000000" -> "1.00", "0.075000" -> "0.075". */
export function trimDecimal(value: string, minDigits = 2): string {
  const match = /^(-?\d+)(?:\.(\d*))?$/.exec(value.trim());
  if (match === null) {
    return value;
  }
  let fraction = (match[2] ?? "").replace(/0+$/, "");
  if (fraction.length < minDigits) {
    fraction = fraction.padEnd(minDigits, "0");
  }
  return fraction.length > 0 ? `${match[1]}.${fraction}` : match[1];
}

/** Compact integer formatting for KPIs: 950, 12.5K, 28.7M. */
export function formatCompact(value: number): string {
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}
