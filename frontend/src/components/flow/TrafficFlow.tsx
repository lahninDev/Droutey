import { Alert, Button, Group, Skeleton, Stack, Switch, VisuallyHidden } from "@mantine/core";
import { useLocalStorage, useMediaQuery } from "@mantine/hooks";
import { IconRoute } from "@tabler/icons-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { useActiveRequestsQuery, useKeysQuery, useProvidersQuery, useUsageSummaryQuery } from "../../api/queries";
import { effectiveKeyStatus } from "../keys/keyHelpers";
import { useKeyEnabled } from "../useKeyEnabled";
import { useProviderEnabled } from "../useProviderEnabled";
import { EmptyState } from "../EmptyState";
import { SectionCard } from "../SectionCard";
import type { ActiveRequest } from "./FlowEdges";
import { FlowCluster } from "./FlowCluster";
import { FlowDrawer, type DrawerTarget } from "./FlowDrawer";
import { SuspendedOverlay } from "./SuspendedOverlay";
import { buildClusters, describeFlow, liveByKey, type FlowCluster as Cluster, type FlowKey } from "./flowLayout";

const NO_REQUESTS: ActiveRequest[] = [];

export interface TrafficFlowProps {
  /** Extra content rendered over the map, in addition to the suspended overlay. */
  overlay?: ReactNode;
}

type Selection = { kind: "key" | "provider"; id: string };

/** Live provider -> key map (docs/TRAFFIC_FLOW.md). View state persists in localStorage (not secret). */
export function TrafficFlow({ overlay }: TrafficFlowProps) {
  const [showRevoked, setShowRevoked] = useLocalStorage({ key: "droutey-flow-show-revoked", defaultValue: false });
  const [collapsedIds, setCollapsedIds] = useLocalStorage<string[]>({ key: "droutey-flow-collapsed", defaultValue: [] });
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [selection, setSelection] = useState<Selection | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const stacked = useMediaQuery("(max-width: 62em)") ?? false;

  const keyEnabled = useKeyEnabled();
  const providerEnabled = useProviderEnabled();
  // Memoized nodes re-render when a switch's pending state changes and once a minute ("last used" labels).
  const [minute, setMinute] = useState(() => Math.floor(Date.now() / 60_000));
  useEffect(() => {
    const timer = window.setInterval(() => setMinute(Math.floor(Date.now() / 60_000)), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  const nodeVersion = `${keyEnabled.pending}|${providerEnabled.pending}|${minute}`;
  const providersQuery = useProvidersQuery();
  const keysQuery = useKeysQuery({ include_revoked: showRevoked });
  const activeQuery = useActiveRequestsQuery();
  const dayQuery = useUsageSummaryQuery("day");
  const monthQuery = useUsageSummaryQuery("month");

  const active = useMemo(() => activeQuery.data ?? NO_REQUESTS, [activeQuery.data]);
  const clusters = useMemo(
    () => buildClusters(providersQuery.data ?? [], keysQuery.data ?? [], active, { showRevoked, expanded }),
    [providersQuery.data, keysQuery.data, active, showRevoked, expanded],
  );
  const requestsByKey = useMemo(() => {
    const map = new Map<string, ActiveRequest[]>();
    for (const request of active) {
      if (request.key_id !== null && request.key_id !== undefined) {
        map.set(request.key_id, [...(map.get(request.key_id) ?? []), request]);
      }
    }
    return map;
  }, [active]);
  const spendFor = (providerId: string) => ({
    today: dayQuery.data?.by_provider.find((p) => p.provider_id === providerId)?.estimated_cost ?? null,
    month: monthQuery.data?.by_provider.find((p) => p.provider_id === providerId)?.estimated_cost ?? null,
  });

  const open = (next: Selection) => {
    setSelection(next);
    setDrawerOpen(true);
  };
  const handlers = {
    onOpenKey: (item: FlowKey) => open({ kind: "key", id: item.key.id }),
    onOpenProvider: (cluster: Cluster) => open({ kind: "provider", id: cluster.provider.id }),
    renderKeyActions: (item: FlowKey) =>
      item.status === "revoked" ? null : (
        <Switch
          size="sm"
          aria-label={`Enable key ${item.key.name}`}
          checked={item.key.status === "active"}
          disabled={keyEnabled.pending}
          onChange={(event) => keyEnabled.setEnabled(item.key.id, event.currentTarget.checked)}
        />
      ),
    renderProviderActions: (cluster: Cluster) => (
      <Switch
        size="sm"
        aria-label={`Enable provider ${cluster.provider.name}`}
        checked={cluster.provider.enabled}
        disabled={providerEnabled.pending}
        onChange={(event) => providerEnabled.setEnabled(cluster.provider.id, event.currentTarget.checked)}
      />
    ),
  };

  const drawerTarget = ((): DrawerTarget | null => {
    if (selection === null) {
      return null;
    }
    const allKeys = keysQuery.data ?? [];
    if (selection.kind === "key") {
      const key = allKeys.find((k) => k.id === selection.id);
      if (key === undefined) {
        return null;
      }
      const requests = requestsByKey.get(key.id) ?? [];
      const today = dayQuery.data?.by_key.find((e) => e.key_id === key.id);
      return {
        kind: "key",
        item: { key, status: effectiveKeyStatus(key), live: requests.length },
        providerName: key.provider_name,
        requests,
        today: today === undefined ? null : { requests: today.requests, cost: today.estimated_cost },
        monthCost: monthQuery.data?.by_key.find((e) => e.key_id === key.id)?.estimated_cost ?? null,
      };
    }
    const provider = (providersQuery.data ?? []).find((p) => p.id === selection.id);
    if (provider === undefined) {
      return null;
    }
    const live = liveByKey(active);
    const spend = spendFor(provider.id);
    return {
      kind: "provider",
      provider,
      keys: allKeys
        .filter((k) => k.provider_id === provider.id)
        .map((key) => ({ key, status: effectiveKeyStatus(key), live: live.get(key.id) ?? 0 })),
      todayCost: spend.today,
      monthCost: spend.month,
    };
  })();

  const collapsed = new Set(collapsedIds);
  const allCollapsed = clusters.length > 0 && clusters.every((c) => collapsed.has(c.provider.id));
  const toggleCollapsed = (id: string) =>
    setCollapsedIds((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]));

  const actions = (
    <Group gap="md">
      <Switch
        size="sm"
        label="Show revoked"
        checked={showRevoked}
        onChange={(event) => setShowRevoked(event.currentTarget.checked)}
      />
      {clusters.length > 0 && (
        <Button
          variant="default"
          size="compact-sm"
          onClick={() => setCollapsedIds(allCollapsed ? [] : clusters.map((c) => c.provider.id))}
        >
          {allCollapsed ? "Expand all" : "Collapse all"}
        </Button>
      )}
    </Group>
  );

  let body: ReactNode;
  if (providersQuery.isError || keysQuery.isError) {
    body = <Alert color="ember">Could not load providers or keys.</Alert>;
  } else if (providersQuery.isPending || keysQuery.isPending) {
    body = <Skeleton height={180} radius="md" />;
  } else if (clusters.length === 0) {
    body = (
      <EmptyState
        icon={<IconRoute size={22} aria-hidden />}
        title="No providers yet"
        description="Add an upstream provider, then create local keys for your agents. Their traffic shows up here live."
        action={
          <Button component={Link} to="/providers?new=1">
            Add your first provider
          </Button>
        }
      />
    );
  } else {
    body = (
      <Stack gap="xl">
        {clusters.map((cluster) => (
          <FlowCluster
            key={cluster.provider.id}
            cluster={cluster}
            spend={spendFor(cluster.provider.id)}
            requestsByKey={requestsByKey}
            collapsed={collapsed.has(cluster.provider.id)}
            onToggleCollapsed={() => toggleCollapsed(cluster.provider.id)}
            onExpandMore={() => setExpanded((current) => new Set([...current, cluster.provider.id]))}
            stacked={stacked}
            version={nodeVersion}
            {...handlers}
          />
        ))}
      </Stack>
    );
  }

  return (
    <SectionCard title="Traffic flow" icon={<IconRoute size={20} aria-hidden />} actions={actions}>
      <section aria-label="Traffic flow" style={{ position: "relative" }}>
        <VisuallyHidden>{describeFlow(clusters)}</VisuallyHidden>
        {body}
        <SuspendedOverlay />
        {overlay}
        <FlowDrawer target={drawerTarget} opened={drawerOpen} onClose={() => setDrawerOpen(false)} />
      </section>
    </SectionCard>
  );
}
