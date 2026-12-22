import { Alert, Badge, Button, Group, Menu, SimpleGrid, Skeleton, Stack, Table, Text } from "@mantine/core";
import { IconActivity, IconCoin, IconGauge, IconInbox, IconKey, IconListDetails, IconPlus, IconRadar2, IconServer2, IconStack2, IconTargetArrow } from "@tabler/icons-react";
import { memo, useMemo } from "react";
import { Link } from "react-router-dom";

import {
  useActiveRequestsQuery,
  useKeysQuery,
  useRequestsQuery,
  useUsageSummaryQuery,
  useUsageTimeseriesQuery,
} from "../api/queries";
import type { components } from "../api/schema";
import { EmptyState } from "../components/EmptyState";
import { KpiCard } from "../components/KpiCard";
import { LimitBar } from "../components/LimitBar";
import { LiveDot } from "../components/LiveDot";
import { MoneyText } from "../components/MoneyText";
import { MonoText } from "../components/MonoText";
import { PageHeader } from "../components/PageHeader";
import { RequestTable } from "../components/RequestTable";
import { SectionCard } from "../components/SectionCard";
import { TrafficFlow } from "../components/flow/TrafficFlow";
import { formatCompact } from "../format";

type UsageSummary = components["schemas"]["UsageSummary"];
type ActiveRequestOut = components["schemas"]["ActiveRequestOut"];
type TimeseriesTotals = components["schemas"]["UsageTimeseriesTotals"];

const RECENT_LIMIT = 10;

/** Success rate as a percentage: success / (requests - rejected). Null when nothing was forwarded. */
function successRate(totals: TimeseriesTotals): number | null {
  const forwarded = totals.requests - totals.rejected;
  return forwarded > 0 ? (totals.success / forwarded) * 100 : null;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Request failed.";
}

function formatAge(ageMs: number): string {
  return ageMs < 1000 ? `${ageMs} ms` : `${(ageMs / 1000).toFixed(1)} s`;
}

interface LimitRow {
  id: string;
  name: string;
  /** Detail page, e.g. /keys/:id */
  href: string;
  requests: number;
  requestLimit: number | null;
  dailyCost: string;
  dailyLimit: string | null;
  monthlyCost: string | null;
  monthlyLimit: string | null;
}

function hasLimit(row: LimitRow): boolean {
  return row.dailyLimit !== null || row.monthlyLimit !== null || row.requestLimit !== null;
}

function limitRows(
  day: UsageSummary,
  month: UsageSummary | undefined,
  requestLimits: Map<string, number | null>,
): { keys: LimitRow[]; providers: LimitRow[] } {
  const monthKey = new Map((month?.by_key ?? []).map((item) => [item.key_id, item.estimated_cost]));
  const monthProvider = new Map((month?.by_provider ?? []).map((item) => [item.provider_id, item.estimated_cost]));
  const keys = day.by_key
    .map((item) => ({
      id: item.key_id,
      name: item.key_name,
      href: `/keys/${item.key_id}`,
      requests: item.requests,
      requestLimit: requestLimits.get(item.key_id) ?? null,
      dailyCost: item.estimated_cost,
      dailyLimit: item.daily_cost_limit,
      monthlyCost: monthKey.get(item.key_id) ?? null,
      monthlyLimit: item.monthly_cost_limit,
    }))
    .filter(hasLimit);
  const providers = day.by_provider
    .map((item) => ({
      id: item.provider_id,
      name: item.provider_name,
      href: `/providers/${item.provider_id}`,
      requests: item.requests,
      requestLimit: null,
      dailyCost: item.estimated_cost,
      dailyLimit: item.daily_cost_limit,
      monthlyCost: monthProvider.get(item.provider_id) ?? null,
      monthlyLimit: item.monthly_cost_limit,
    }))
    .filter(hasLimit);
  return { keys, providers };
}

function LimitGroup({ heading, rows }: { heading: string; rows: LimitRow[] }) {
  if (rows.length === 0) {
    return null;
  }
  return (
    <Stack gap="sm">
      <Text size="xs" fw={600} c="dimmed" tt="uppercase">
        {heading}
      </Text>
      {rows.map((row) => (
        <Stack key={row.id} gap={6}>
          <Text size="sm" fw={600} component={Link} to={row.href} c="var(--dr-text)" td="none">
            {row.name}
          </Text>
          <LimitBar label="Daily requests" used={row.requests} limit={row.requestLimit} kind="count" />
          <LimitBar label="Daily cost (est.)" used={row.dailyCost} limit={row.dailyLimit} />
          <LimitBar label="Monthly cost (est.)" used={row.monthlyCost ?? "0"} limit={row.monthlyCost === null ? null : row.monthlyLimit} />
        </Stack>
      ))}
    </Stack>
  );
}

function SpendAndLimits({ day, month, requestLimits, loading, error }: {
  day: UsageSummary | undefined;
  month: UsageSummary | undefined;
  requestLimits: Map<string, number | null>;
  loading: boolean;
  error: unknown;
}) {
  let body;
  if (error !== null && error !== undefined) {
    body = <Alert color="ember">{errorMessage(error)}</Alert>;
  } else if (loading || day === undefined) {
    body = <Skeleton height={96} radius="sm" />;
  } else {
    const { keys, providers } = limitRows(day, month, requestLimits);
    body =
      keys.length + providers.length === 0 ? (
        <EmptyState
          icon={<IconTargetArrow size={22} />}
          title="No limits configured"
          description="Cap what an agent (key) or a whole provider can spend or send per day or month. Limits block new requests once reached."
          action={
            <Group gap="sm" justify="center">
              <Button component={Link} to="/keys" variant="light" size="sm" leftSection={<IconKey size={16} aria-hidden />}>
                Set a key limit
              </Button>
              <Button component={Link} to="/providers" variant="default" size="sm" leftSection={<IconServer2 size={16} aria-hidden />}>
                Set a provider limit
              </Button>
            </Group>
          }
        />
      ) : (
        <Stack gap="md">
          <LimitGroup heading="Keys" rows={keys} />
          <LimitGroup heading="Providers" rows={providers} />
        </Stack>
      );
  }
  return (
    <SectionCard
      title="Spend & limits"
      icon={<IconCoin size={20} aria-hidden />}
      actions={
        <Menu position="bottom-end" width={240}>
          <Menu.Target>
            <Button variant="subtle" size="compact-sm" leftSection={<IconPlus size={14} aria-hidden />}>
              Add limit
            </Button>
          </Menu.Target>
          <Menu.Dropdown>
            <Menu.Label>Limits live on each key or provider</Menu.Label>
            <Menu.Item component={Link} to="/keys" leftSection={<IconKey size={16} aria-hidden />}>
              Per key (an agent)
            </Menu.Item>
            <Menu.Item component={Link} to="/providers" leftSection={<IconServer2 size={16} aria-hidden />}>
              Per provider (all its keys)
            </Menu.Item>
          </Menu.Dropdown>
        </Menu>
      }
    >
      <Stack gap="md">
        {body}
        <Text size="xs" c="dimmed">
          Limits block new requests until the period resets (UTC). Costs are estimates.
        </Text>
      </Stack>
    </SectionCard>
  );
}

/** Rows shown on the dashboard; every in-flight request is on the Traffic Flow map (T-904). */
const ACTIVE_ROWS = 20;

function ActiveRequests({ requests, loading, error }: {
  requests: ActiveRequestOut[] | undefined;
  loading: boolean;
  error: unknown;
}) {
  let body;
  if (error !== null && error !== undefined) {
    body = <Alert color="ember">{errorMessage(error)}</Alert>;
  } else if (loading || requests === undefined) {
    body = <Skeleton height={96} radius="sm" />;
  } else if (requests.length === 0) {
    body = <EmptyState icon={<IconInbox size={22} />} title="No requests in flight" />;
  } else {
    body = (
      <Table.ScrollContainer minWidth={420}>
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Key</Table.Th>
              <Table.Th>Model</Table.Th>
              <Table.Th>Type</Table.Th>
              <Table.Th ta="right">Age</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {requests.slice(0, ACTIVE_ROWS).map((request) => (
              <Table.Tr key={request.request_id}>
                <Table.Td>{request.key_name ?? request.key_id}</Table.Td>
                <Table.Td>
                  <MonoText>{request.model ?? "—"}</MonoText>
                </Table.Td>
                <Table.Td>
                  <Badge variant="light" color={request.stream ? "oasis" : "gray"}>
                    {request.stream ? "stream" : "request"}
                  </Badge>
                </Table.Td>
                <Table.Td ta="right" className="dr-num">
                  {formatAge(request.age_ms)}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
        {requests.length > ACTIVE_ROWS && (
          <Text size="sm" c="dimmed" px="lg" pt="xs">
            and {(requests.length - ACTIVE_ROWS).toLocaleString()} more in flight (all are on the Traffic Flow map)
          </Text>
        )}
      </Table.ScrollContainer>
    );
  }
  return (
    <SectionCard title="Active requests" icon={<IconRadar2 size={20} aria-hidden />} flush>
      <div style={{ paddingBottom: "var(--mantine-spacing-xs)" }}>{body}</div>
    </SectionCard>
  );
}

// The page re-renders on every 2 s active-request poll; these sections own their data and skip it (T-904).
const MemoTrafficFlow = memo(TrafficFlow);
const MemoSpendAndLimits = memo(SpendAndLimits);
const MemoRequestTable = memo(RequestTable);

export function DashboardPage() {
  const timeseriesQuery = useUsageTimeseriesQuery("24h");
  const daySummaryQuery = useUsageSummaryQuery("day");
  const monthSummaryQuery = useUsageSummaryQuery("month");
  const activeRequestsQuery = useActiveRequestsQuery();
  const recentRequestsQuery = useRequestsQuery({ limit: RECENT_LIMIT }, { refetchInterval: 5000 });
  const keysQuery = useKeysQuery();
  // The usage summary carries cost limits only; daily request limits come from the keys themselves.
  const requestLimits = useMemo(
    () => new Map((keysQuery.data ?? []).map((key) => [key.id, key.daily_request_limit ?? null])),
    [keysQuery.data],
  );

  const series = timeseriesQuery.data;
  const current = series === undefined ? undefined : sumPoints(series.points);
  const previous = series !== undefined && series.previous_complete ? series.previous : undefined;
  const loadingKpi = timeseriesQuery.isPending;
  const points = series?.points ?? [];
  const rate = current === undefined ? null : successRate(current);
  const previousRate = previous === undefined ? null : successRate(previous);
  const activeCount = activeRequestsQuery.data?.length;
  const recentRequests = useMemo(
    () => recentRequestsQuery.data?.pages[0]?.items.slice(0, RECENT_LIMIT) ?? [],
    [recentRequestsQuery.data],
  );

  return (
    <Stack gap="lg">
      <PageHeader title="Dashboard" description="Last 24 hours across all keys and providers." />
      <MemoTrafficFlow />
      {timeseriesQuery.isError && (
        <Alert color="ember" title="Usage">
          {errorMessage(timeseriesQuery.error)}
        </Alert>
      )}
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 5 }}>
        <KpiCard
          label="Requests"
          icon={<IconActivity size={16} aria-hidden />}
          loading={loadingKpi}
          value={current === undefined ? "—" : current.requests.toLocaleString()}
          delta={current && previous ? { current: current.requests, previous: previous.requests, goodWhen: "up" } : undefined}
          sparkline={points.map((point) => point.requests)}
          sparklineLabel="Requests per bucket, last 24 hours"
        />
        <KpiCard
          label="Tokens"
          icon={<IconStack2 size={16} aria-hidden />}
          loading={loadingKpi}
          value={current === undefined ? "—" : formatCompact(current.input_tokens + current.output_tokens)}
          hint={
            current === undefined
              ? undefined
              : `in ${formatCompact(current.input_tokens)} · out ${formatCompact(current.output_tokens)} · cache ${formatCompact(current.cache_read_tokens + current.cache_write_tokens)}`
          }
          delta={
            current && previous
              ? {
                  current: current.input_tokens + current.output_tokens,
                  previous: previous.input_tokens + previous.output_tokens,
                  goodWhen: "up",
                }
              : undefined
          }
          sparkline={points.map((point) => point.input_tokens + point.output_tokens)}
          sparklineLabel="Tokens per bucket, last 24 hours"
          sparklineColor="brand"
        />
        <KpiCard
          label="Est. spend"
          icon={<IconCoin size={16} aria-hidden />}
          loading={loadingKpi}
          value={current === undefined ? "—" : <MoneyValue amount={current.estimated_cost} />}
          delta={
            current && previous
              ? { current: Number(current.estimated_cost), previous: Number(previous.estimated_cost), goodWhen: "down" }
              : undefined
          }
          sparkline={points.map((point) => Number(point.estimated_cost))}
          sparklineLabel="Estimated spend per bucket, last 24 hours"
          sparklineColor="brand"
        />
        <KpiCard
          label="Success rate"
          icon={<IconGauge size={16} aria-hidden />}
          loading={loadingKpi}
          value={rate === null ? "—" : `${Number(rate.toFixed(1))}%`}
          hint={current === undefined ? undefined : `${current.rejected.toLocaleString()} rejected`}
          delta={rate !== null && previousRate !== null ? { current: rate, previous: previousRate, goodWhen: "up" } : undefined}
          sparkline={points.map((point) => {
            const forwarded = point.requests - point.rejected;
            return forwarded > 0 ? (point.success / forwarded) * 100 : 0;
          })}
          sparklineLabel="Success rate per bucket, last 24 hours"
          sparklineColor="success"
        />
        <KpiCard
          label="Active now"
          icon={activeCount !== undefined && activeCount > 0 ? <LiveDot /> : undefined}
          loading={activeRequestsQuery.isPending}
          value={activeCount === undefined ? "—" : activeCount.toLocaleString()}
          hint="requests in flight"
        />
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 2 }} style={{ alignItems: "start" }}>
        <MemoSpendAndLimits
          day={daySummaryQuery.data}
          month={monthSummaryQuery.data}
          requestLimits={requestLimits}
          loading={daySummaryQuery.isPending}
          error={daySummaryQuery.error}
        />
        <ActiveRequests
          requests={activeRequestsQuery.data}
          loading={activeRequestsQuery.isPending}
          error={activeRequestsQuery.error}
        />
      </SimpleGrid>
      <SectionCard
        title="Recent requests"
        icon={<IconListDetails size={20} aria-hidden />}
        flush
        actions={
          <Button component={Link} to="/activity" variant="subtle" size="compact-sm">
            View all
          </Button>
        }
      >
        {recentRequestsQuery.isPending ? (
          <Skeleton height={120} mx="lg" mb="md" w="auto" radius="sm" />
        ) : recentRequestsQuery.isError ? (
          <Alert color="ember" mx="lg" mb="md">
            {errorMessage(recentRequestsQuery.error)}
          </Alert>
        ) : (
          <MemoRequestTable requests={recentRequests} compact emptyText="No requests yet." />
        )}
      </SectionCard>
    </Stack>
  );
}

function MoneyValue({ amount }: { amount: string }) {
  return <MoneyText amount={amount} digits={2} />;
}

const DECIMAL_SCALE = 10;

function toScaled(value: string): bigint {
  const [whole = "0", fraction = ""] = value.split(".");
  return BigInt(whole + fraction.padEnd(DECIMAL_SCALE, "0").slice(0, DECIMAL_SCALE));
}

/** Adds two non-negative decimal strings exactly (money never goes through floats, ADR-014). */
function addDecimal(left: string, right: string): string {
  const total = (toScaled(left) + toScaled(right)).toString().padStart(DECIMAL_SCALE + 1, "0");
  return `${total.slice(0, -DECIMAL_SCALE)}.${total.slice(-DECIMAL_SCALE)}`;
}

function sumPoints(points: components["schemas"]["UsageTimeseriesPoint"][]): TimeseriesTotals {
  return points.reduce<TimeseriesTotals>(
    (sum, point) => ({
      cache_read_tokens: sum.cache_read_tokens + point.cache_read_tokens,
      cache_write_tokens: sum.cache_write_tokens + point.cache_write_tokens,
      estimated_cost: addDecimal(sum.estimated_cost, point.estimated_cost),
      failed: sum.failed + point.failed,
      input_tokens: sum.input_tokens + point.input_tokens,
      output_tokens: sum.output_tokens + point.output_tokens,
      rejected: sum.rejected + point.rejected,
      requests: sum.requests + point.requests,
      success: sum.success + point.success,
    }),
    {
      cache_read_tokens: 0, cache_write_tokens: 0, estimated_cost: "0", failed: 0,
      input_tokens: 0, output_tokens: 0, rejected: 0, requests: 0, success: 0,
    },
  );
}
