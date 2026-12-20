import { Alert, Badge, Button, Divider, Drawer, Group, Stack, Text } from "@mantine/core";
import { IconExternalLink, IconPlugConnected } from "@tabler/icons-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { useTestProviderMutation } from "../../api/queries";
import { LimitBar } from "../LimitBar";
import { MoneyText } from "../MoneyText";
import { MonoText } from "../MonoText";
import { StatusBadge } from "../StatusBadge";
import { useKeyEnabled } from "../useKeyEnabled";
import { useProviderEnabled } from "../useProviderEnabled";
import { KIND_LABELS } from "../ui-helpers";
import type { ActiveRequestOut, FlowKey, ProviderOut } from "./flowLayout";

export interface KeyDrawerTarget {
  kind: "key";
  item: FlowKey;
  providerName: string;
  /** In-flight requests of this key. */
  requests: readonly ActiveRequestOut[];
  /** Today's requests and spend from the usage summary (null: none yet). */
  today: { requests: number; cost: string } | null;
  monthCost: string | null;
}

export interface ProviderDrawerTarget {
  kind: "provider";
  provider: ProviderOut;
  keys: readonly FlowKey[];
  todayCost: string | null;
  monthCost: string | null;
}

export type DrawerTarget = KeyDrawerTarget | ProviderDrawerTarget;

interface FlowDrawerProps {
  target: DrawerTarget | null;
  opened: boolean;
  onClose: () => void;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Stack gap={6}>
      <Text size="xs" fw={600} tt="uppercase" c="dimmed" style={{ letterSpacing: "0.04em" }}>
        {title}
      </Text>
      {children}
    </Stack>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Group justify="space-between" wrap="nowrap" gap="md">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Text size="sm" component="div" className="dr-num">
        {children}
      </Text>
    </Group>
  );
}

function formatAge(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) {
    return `${seconds}s`;
  }
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

function KeyContent({ target }: { target: KeyDrawerTarget }) {
  const { item, requests } = target;
  const key = item.key;
  const keyEnabled = useKeyEnabled();
  const revoked = item.status === "revoked";
  const active = key.status === "active";
  return (
    <Stack gap="lg">
      <Stack gap={6}>
        <Group gap="sm">
          <MonoText>{key.key_prefix}</MonoText>
          <StatusBadge status={item.status} />
        </Group>
        <Text size="sm" c="dimmed">
          Provider: {target.providerName}
        </Text>
      </Stack>

      <Section title="In flight">
        {requests.length === 0 ? (
          <Text size="sm" c="dimmed">
            Nothing in flight
          </Text>
        ) : (
          <Stack gap={4} component="ul" style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {requests.map((request) => (
              <Group key={request.request_id} component="li" justify="space-between" wrap="nowrap" gap="sm">
                <MonoText maxWidth={200}>{request.model ?? "unknown model"}</MonoText>
                <Text size="xs" c="dimmed" className="dr-num" style={{ whiteSpace: "nowrap" }}>
                  {request.stream ? "stream" : "request"} · {formatAge(request.age_ms)}
                </Text>
              </Group>
            ))}
          </Stack>
        )}
      </Section>

      <Section title="Today">
        <Row label="Requests">{(target.today?.requests ?? 0).toLocaleString("en-US")}</Row>
        <Row label="Est. spend">
          <MoneyText amount={target.today?.cost ?? "0"} digits={2} />
        </Row>
        <LimitBar label="Daily cost" used={target.today?.cost ?? "0"} limit={key.daily_cost_limit} />
        <LimitBar label="Monthly cost" used={target.monthCost ?? "0"} limit={key.monthly_cost_limit} />
        <LimitBar
          label="Daily requests"
          kind="count"
          used={target.today?.requests ?? 0}
          limit={key.daily_request_limit}
        />
      </Section>

      <Section title="Allowed models">
        {key.allowed_models.length === 0 ? (
          <Text size="sm">All models</Text>
        ) : (
          <Group gap={6}>
            {key.allowed_models.map((model) => (
              <Badge key={model} variant="outline" color="gray" tt="none" ff="monospace" fw={500}>
                {model}
              </Badge>
            ))}
          </Group>
        )}
      </Section>

      <Divider />
      <Group>
        {!revoked && (
          <Button
            variant="default"
            loading={keyEnabled.pending}
            onClick={() => keyEnabled.setEnabled(key.id, !active)}
          >
            {active ? "Disable key" : "Enable key"}
          </Button>
        )}
        <Button
          component={Link}
          to={`/keys/${key.id}`}
          variant="subtle"
          rightSection={<IconExternalLink size={16} aria-hidden />}
        >
          Open key page
        </Button>
      </Group>
    </Stack>
  );
}

function ProviderContent({ target }: { target: ProviderDrawerTarget }) {
  const { provider, keys } = target;
  const providerEnabled = useProviderEnabled();
  const test = useTestProviderMutation();
  return (
    <Stack gap="lg">
      <Group gap="sm">
        <Badge variant="outline" color="gray" tt="none">
          {KIND_LABELS[provider.kind]}
        </Badge>
        <StatusBadge status={provider.enabled ? "enabled" : "disabled"} />
      </Group>

      <Section title={`Keys (${keys.length})`}>
        {keys.length === 0 ? (
          <Text size="sm" c="dimmed">
            No keys yet
          </Text>
        ) : (
          <Stack gap={6} component="ul" style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {keys.map((item) => (
              <Group key={item.key.id} component="li" justify="space-between" wrap="nowrap" gap="sm">
                <Text size="sm" truncate="end">
                  {item.key.name}
                </Text>
                <Group gap={8} wrap="nowrap">
                  {item.live > 0 && (
                    <Text size="xs" fw={600} c="var(--dr-brand-text)">
                      {item.live} live
                    </Text>
                  )}
                  <StatusBadge status={item.status} size="xs" />
                </Group>
              </Group>
            ))}
          </Stack>
        )}
      </Section>

      <Section title="Spend">
        <Row label="Today">
          <MoneyText amount={target.todayCost ?? "0"} digits={2} />
        </Row>
        <Row label="This month">
          <MoneyText amount={target.monthCost ?? "0"} digits={2} />
        </Row>
        <LimitBar label="Daily cost" used={target.todayCost ?? "0"} limit={provider.daily_cost_limit} />
        <LimitBar label="Monthly cost" used={target.monthCost ?? "0"} limit={provider.monthly_cost_limit} />
      </Section>

      <Section title="Connectivity">
        <div>
          <Button
            variant="default"
            size="compact-md"
            loading={test.isPending}
            leftSection={<IconPlugConnected size={16} aria-hidden />}
            onClick={() => test.mutate(provider.id)}
          >
            Test connectivity
          </Button>
        </div>
        {test.isError && <Alert color="ember">The connectivity test could not be run.</Alert>}
        {test.data !== undefined && (
          <Alert color={test.data.ok ? "leaf" : "ember"} title={test.data.ok ? "Connection OK" : "Connection failed"}>
            {test.data.ok
              ? `${test.data.latency_ms} ms${test.data.model_count === null ? "" : `, ${test.data.model_count} models`}`
              : `${test.data.message} (${test.data.latency_ms} ms)`}
          </Alert>
        )}
      </Section>

      <Divider />
      <Group>
        <Button
          variant="default"
          onClick={() => providerEnabled.setEnabled(provider.id, !provider.enabled)}
          loading={providerEnabled.pending}
        >
          {provider.enabled ? "Disable provider" : "Enable provider"}
        </Button>
        <Button
          component={Link}
          to={`/providers/${provider.id}`}
          variant="subtle"
          rightSection={<IconExternalLink size={16} aria-hidden />}
        >
          Open provider page
        </Button>
      </Group>
    </Stack>
  );
}

/** Right-hand detail drawer for a map node (docs/TRAFFIC_FLOW.md §6). Read-only apart from enable/disable. */
export function FlowDrawer({ target, opened, onClose }: FlowDrawerProps) {
  const title = target === null ? "" : target.kind === "key" ? target.item.key.name : target.provider.name;
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size={380} title={title} padding="lg">
      {target?.kind === "key" && <KeyContent target={target} />}
      {target?.kind === "provider" && <ProviderContent target={target} />}
    </Drawer>
  );
}
