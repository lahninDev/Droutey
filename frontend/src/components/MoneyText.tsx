import { formatUsd } from "../format";

interface MoneyTextProps {
  amount: string | null | undefined;
  /** Fraction digits (default 4). KPIs use 2. */
  digits?: number;
}

export function MoneyText({ amount, digits = 4 }: MoneyTextProps) {
  if (amount === null || amount === undefined) {
    return <span>—</span>;
  }
  const formatted = formatUsd(amount, digits);
  if (formatted === null) {
    return <span>{amount}</span>;
  }
  return <span className="dr-num">{formatted} (est.)</span>;
}
