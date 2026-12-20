import { Anchor, Badge, Card, Group, Stack, Switch, Text } from "@mantine/core";
import { Link } from "react-router-dom";

import type { components } from "../api/schema";
import { LimitBar } from "./LimitBar";
import { MoneyText } from "./MoneyText";
import { MonoText } from "./MonoText";
import { StatusBadge } from "./StatusBadge";
import { KIND_LABELS } from "./ui-helpers";

type ProviderOut = components["schemas"]["ProviderOut"];

interface ProviderCardProps {
  provider: ProviderOut;
  /** Estimated spend today / this month (decimal strings); null while unknown. */
  dayCost: string | null;
  monthCost: string | null;
  onToggle: (enabled: boolean) => void;
  toggleDisabled?: boolean;
}

export function ProviderCard({ provider, dayCost, monthCost, onToggle, toggleDisabled }: ProviderCardProps) {
  const hasLimits = provider.daily_cost_limit !== null || provider.monthly_cost_limit !== null;
  return (
    <Card component="li" style={{ listStyle: "none" }} padding="lg">
      <Stack gap="sm">
        <Group justify="space-between" wrap="nowrap" align="flex-start">
          <Stack gap={4} style={{ minWidth: 0 }}>
            <Anchor component={Link} to={`/providers/${provider.id}`} fw={600} size="lg" truncate="end">
              {provider.name}
            </Anchor>
            <Group gap="xs">
              <Badge variant="outline" color="gray">
                {KIND_LABELS[provider.kind]}
              </Badge>
              <StatusBadge status={provider.enabled ? "enabled" : "disabled"} />
            </Group>
          </Stack>
          <Switch
            checked={provider.enabled}
            onChange={(event) => onToggle(event.currentTarget.checked)}
            disabled={toggleDisabled}
            aria-label={`Enable provider ${provider.name}`}
          />
        </Group>
        <MonoText maxWidth="100%">{provider.base_url}</MonoText>
        <Group gap="xs">
          <Text size="sm" c="dimmed">
            Credential
          </Text>
          <MonoText>{provider.credential_hint}</MonoText>
        </Group>
        <Group justify="space-between">
          <Text size="sm">
            {provider.key_count} key{provider.key_count === 1 ? "" : "s"}
          </Text>
          <Text size="sm" c="dimmed">
            Today:{" "}
            {dayCost === null ? "—" : <MoneyText amount={dayCost} />}
          </Text>
        </Group>
        {hasLimits && (
          <Stack gap="xs">
            {dayCost !== null && (
              <LimitBar label="Daily cost" used={dayCost} limit={provider.daily_cost_limit} />
            )}
            {monthCost !== null && (
              <LimitBar label="Monthly cost" used={monthCost} limit={provider.monthly_cost_limit} />
            )}
          </Stack>
        )}
      </Stack>
    </Card>
  );
}
