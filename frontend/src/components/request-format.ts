const timestampFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: "short",
  timeStyle: "medium",
});

export function formatTimestamp(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : timestampFormatter.format(date);
}

const timeFormatter = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
const dateFormatter = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** Two-line timestamp for dense tables: time first, date second. */
export function splitTimestamp(value: string): { time: string; date: string } {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return { time: value, date: "" };
  }
  return { time: timeFormatter.format(date), date: dateFormatter.format(date) };
}

export function formatNumber(value: number | null): string {
  return value === null ? "—" : value.toLocaleString();
}

export function formatDurationMs(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString()} ms`;
}

export function formatDuration(durationMs: number | null, ttfbMs: number | null, compact: boolean): string {
  if (durationMs === null) {
    return "—";
  }
  if (!compact && ttfbMs !== null) {
    return `${durationMs.toLocaleString()} ms (ttfb ${ttfbMs.toLocaleString()} ms)`;
  }
  return `${durationMs.toLocaleString()} ms`;
}

export function formatStatus(httpStatus: number | null, upstreamStatus: number | null): string {
  if (httpStatus === null && upstreamStatus === null) {
    return "—";
  }
  if (upstreamStatus === null) {
    return String(httpStatus);
  }
  if (httpStatus === null) {
    return `upstream ${upstreamStatus}`;
  }
  return `${httpStatus} (upstream ${upstreamStatus})`;
}

