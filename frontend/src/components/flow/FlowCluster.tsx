import { Anchor, Box, Paper, Stack, Text, UnstyledButton } from "@mantine/core";
import { IconPlus } from "@tabler/icons-react";
import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { type ActiveRequest, type FlowEdge, FlowEdges } from "./FlowEdges";
import { edgePath, type FlowCluster as Cluster, type FlowKey } from "./flowLayout";
import { MemoKeyNode } from "./KeyNode";
import { MemoProviderNode, type ProviderSpend } from "./ProviderNode";

export interface FlowClusterProps {
  cluster: Cluster;
  spend: ProviderSpend;
  requestsByKey: ReadonlyMap<string, readonly ActiveRequest[]>;
  /** Show only the provider node. */
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onExpandMore: () => void;
  /** Stacked list instead of the two-column map (small screens). */
  stacked: boolean;
  renderKeyActions?: (item: FlowKey) => ReactNode;
  renderProviderActions?: (cluster: Cluster) => ReactNode;
  onOpenKey?: (item: FlowKey) => void;
  onOpenProvider?: (cluster: Cluster) => void;
  /** Re-render key/provider nodes when this changes (switch pending state, minute tick); see MemoKeyNode. */
  version?: string;
}

function MoreNode({ count, onClick }: { count: number; onClick: () => void }) {
  return (
    <UnstyledButton onClick={onClick} style={{ position: "relative", zIndex: 1 }}>
      <Paper withBorder radius="md" py={8} style={{ borderStyle: "dashed", textAlign: "center" }}>
        <Text size="sm" c="dimmed">
          + {count} more key{count === 1 ? "" : "s"}
        </Text>
      </Paper>
    </UnstyledButton>
  );
}

function CreateKeyNode({ providerId }: { providerId: string }) {
  return (
    <Paper withBorder radius="md" py={10} px="sm" style={{ borderStyle: "dashed", position: "relative", zIndex: 1 }}>
      <Text size="sm" c="dimmed">
        No keys yet ·{" "}
        <Anchor component={Link} to={`/keys?new=1&provider_id=${providerId}`} size="sm" fw={600}>
          <IconPlus size={13} aria-hidden style={{ verticalAlign: -2 }} /> Create key
        </Anchor>
      </Text>
    </Paper>
  );
}

/** One provider and its keys, with curved edges between them (docs/TRAFFIC_FLOW.md §3). */
export function FlowCluster(props: FlowClusterProps) {
  const { cluster, spend, requestsByKey, collapsed, onToggleCollapsed, onExpandMore, stacked } = props;
  const containerRef = useRef<HTMLDivElement | null>(null);
  const providerRef = useRef<HTMLDivElement | null>(null);
  const keyRefs = useRef(new Map<string, HTMLDivElement>());
  const [geometry, setGeometry] = useState<{ width: number; height: number; edges: FlowEdge[] }>({
    width: 0,
    height: 0,
    edges: [],
  });

  const keyIds = cluster.keys.map((item) => item.key.id).join(",");
  const showKeys = !collapsed;

  const measure = useCallback(() => {
    const container = containerRef.current;
    const provider = providerRef.current;
    if (container === null || provider === null || stacked || !showKeys) {
      setGeometry((g) => (g.edges.length === 0 && g.width === 0 ? g : { width: 0, height: 0, edges: [] }));
      return;
    }
    const box = container.getBoundingClientRect();
    const p = provider.getBoundingClientRect();
    const x2 = p.left - box.left;
    const y2 = p.top + p.height / 2 - box.top;
    const edges: FlowEdge[] = [];
    for (const item of cluster.keys) {
      const element = keyRefs.current.get(item.key.id);
      if (element === undefined) {
        continue;
      }
      const k = element.getBoundingClientRect();
      const x1 = k.right - box.left;
      const y1 = k.top + k.height / 2 - box.top;
      edges.push({
        keyId: item.key.id,
        d: edgePath(x1, y1, x2, y2),
        mid: { x: (x1 + x2) / 2, y: (y1 + y2) / 2 },
        status: item.status,
        live: item.live,
        requests: requestsByKey.get(item.key.id) ?? [],
      });
    }
    setGeometry({ width: box.width, height: box.height, edges });
    // keyIds captures node changes; live counts are merged below without re-measuring.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keyIds, stacked, showKeys]);

  useLayoutEffect(() => {
    measure();
    const container = containerRef.current;
    if (container === null || typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const observer = new ResizeObserver(() => measure());
    observer.observe(container);
    return () => observer.disconnect();
  }, [measure]);

  // Live counts / statuses change on every poll; geometry doesn't. Merge them without measuring the DOM.
  const byId = new Map(cluster.keys.map((item) => [item.key.id, item]));
  const edges = geometry.edges.map((edge) => {
    const item = byId.get(edge.keyId);
    return item === undefined
      ? edge
      : { ...edge, status: item.status, live: item.live, requests: requestsByKey.get(edge.keyId) ?? [] };
  });

  const footer = (
    <Anchor component="button" type="button" size="xs" onClick={onToggleCollapsed} ta="left">
      {collapsed ? `Show ${cluster.keyCount} key${cluster.keyCount === 1 ? "" : "s"}` : "Hide keys"}
    </Anchor>
  );
  const providerNode = (
    <MemoProviderNode
      cluster={cluster}
      spend={spend}
      version={`${props.version ?? ""}|${collapsed}`}
      onOpen={props.onOpenProvider ? () => props.onOpenProvider?.(cluster) : undefined}
      actions={props.renderProviderActions?.(cluster)}
      footer={cluster.keyCount > 0 ? footer : undefined}
      nodeRef={(element) => {
        providerRef.current = element;
      }}
    />
  );
  const keyNodes = (
    <Stack gap="sm">
      {cluster.keys.map((item) => (
        <MemoKeyNode
          key={item.key.id}
          item={item}
          version={props.version}
          onOpen={props.onOpenKey ? () => props.onOpenKey?.(item) : undefined}
          actions={props.renderKeyActions?.(item)}
          nodeRef={(element) => {
            if (element === null) {
              keyRefs.current.delete(item.key.id);
            } else {
              keyRefs.current.set(item.key.id, element);
            }
          }}
        />
      ))}
      {cluster.hiddenCount > 0 && <MoreNode count={cluster.hiddenCount} onClick={onExpandMore} />}
      {cluster.keyCount === 0 && <CreateKeyNode providerId={cluster.provider.id} />}
    </Stack>
  );

  if (stacked) {
    return (
      <Stack gap="sm">
        {providerNode}
        {showKeys && (
          <Box ml="md" pl="md" style={{ borderLeft: "2px solid var(--dr-border)" }}>
            {keyNodes}
          </Box>
        )}
      </Stack>
    );
  }

  return (
    <div
      ref={containerRef}
      data-testid={`flow-cluster-${cluster.provider.id}`}
      style={{
        position: "relative",
        display: "grid",
        gridTemplateColumns: showKeys ? "minmax(220px, 280px) minmax(64px, 1fr) minmax(240px, 320px)" : "1fr minmax(240px, 320px)",
        alignItems: "center",
        columnGap: 0,
      }}
    >
      <FlowEdges
        edges={edges}
        width={geometry.width}
        height={geometry.height}
        providerDisabled={!cluster.provider.enabled}
      />
      {showKeys ? keyNodes : <span />}
      {showKeys && <span />}
      {providerNode}
    </div>
  );
}
