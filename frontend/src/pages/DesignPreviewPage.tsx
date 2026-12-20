/**
 * Dev-only component gallery at /__design (UI_REDESIGN §6). Not included in production builds (routes.tsx).
 */
import { Button, Container, Group, SimpleGrid, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { IconActivity, IconCoin, IconGauge, IconInbox, IconKey, IconPlus, IconStack2 } from "@tabler/icons-react";

import { ColorSchemeToggle } from "../components/ColorSchemeToggle";
import { EmptyState } from "../components/EmptyState";
import { KpiCard } from "../components/KpiCard";
import { LimitBar } from "../components/LimitBar";
import { LiveDot } from "../components/LiveDot";
import { Logo } from "../components/Logo";
import { MoneyText } from "../components/MoneyText";
import { MonoText } from "../components/MonoText";
import { OutcomeBadge } from "../components/OutcomeBadge";
import { PageHeader } from "../components/PageHeader";
import { SectionCard } from "../components/SectionCard";
import { StatusBadge } from "../components/StatusBadge";
import type { EntityStatus } from "../components/ui-helpers";
import { Wordmark } from "../components/Wordmark";

const HOURLY = [3, 5, 4, 8, 12, 9, 14, 18, 22, 17, 25, 31, 28, 24, 26, 30, 27, 21, 19, 23, 29, 34, 30, 33];
const SPEND = [0.02, 0.03, 0.02, 0.05, 0.09, 0.07, 0.11, 0.08, 0.12, 0.1, 0.14, 0.13];
const STATUSES: EntityStatus[] = ["active", "enabled", "disabled", "revoked", "expired"];
const OUTCOMES = [
  "success", "rejected", "upstream_error", "upstream_unreachable", "internal_error", "upstream_timeout",
  "deadline_exceeded", "stream_interrupted", "client_disconnected", "aborted",
];

export function DesignPreviewPage() {
  return (
    <Container size={1440} py="xl">
      <PageHeader
        title="Design system"
        description="Every shared component, in the current colour scheme. Toggle to check the other one."
        actions={
          <>
            <ColorSchemeToggle />
            <Button variant="default">Secondary</Button>
            <Button leftSection={<IconPlus size={16} aria-hidden />}>Primary</Button>
            <Button color="ember" variant="outline">Danger</Button>
          </>
        }
      />
      <Stack gap="lg">
        <SectionCard title="Identity" icon={<IconStack2 size={20} aria-hidden />}>
          <Group gap="xl" align="center">
            <Wordmark size="lg" withTagline />
            <Wordmark />
            <Group gap="md">
              <Logo size={40} />
              <Logo size={20} />
              <Logo size={16} />
            </Group>
          </Group>
        </SectionCard>

        <SimpleGrid cols={{ base: 1, sm: 2, lg: 5 }} spacing="lg">
          <KpiCard label="Requests (24 h)" icon={<IconActivity size={18} aria-hidden />} value="12,481"
            delta={{ current: 12481, previous: 11140, goodWhen: "up" }} sparkline={HOURLY}
            sparklineLabel="Requests per hour, last 24 hours" />
          <KpiCard label="Tokens (24 h)" icon={<IconStack2 size={18} aria-hidden />} value="28.7M"
            hint="in 24.3M · out 3.2M · cache 1.2M" sparkline={HOURLY.map((v) => v * 1000)} />
          <KpiCard label="Est. spend (24 h)" icon={<IconCoin size={18} aria-hidden />} value={<MoneyText amount="1.42" digits={2} />}
            delta={{ current: 1.42, previous: 1.31, goodWhen: "down" }} sparkline={SPEND} sparklineColor="brand" />
          <KpiCard label="Success rate" icon={<IconGauge size={18} aria-hidden />} value="99.2%"
            delta={{ current: 99.2, previous: 0, goodWhen: "up" }} hint="3 rejected" sparkline={[]} sparklineColor="success" />
          <KpiCard label="Active now" icon={<LiveDot />} value="3" loading={false} />
        </SimpleGrid>

        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
          <SectionCard title="Limits" icon={<IconGauge size={20} aria-hidden />}>
            <Stack gap="md">
              <LimitBar label="hermes-adham · daily" used="1.42" limit="3.00" />
              <LimitBar label="accoupal-dev · monthly" used="4.10" limit="5.00" />
              <LimitBar label="opencode · daily requests" used={1210} limit={1000} kind="count" />
              <LimitBar label="no limit (renders nothing)" used="1" limit={null} />
            </Stack>
          </SectionCard>
          <SectionCard title="Status language" icon={<IconKey size={20} aria-hidden />}>
            <Stack gap="sm">
              <Group gap="xs">{STATUSES.map((s) => <StatusBadge key={s} status={s} />)}</Group>
              <Group gap="xs">{OUTCOMES.map((o) => <OutcomeBadge key={o} outcome={o} />)}</Group>
              <Group gap="xs"><LiveDot /><Text size="sm">Live (pulse; static with reduced motion)</Text></Group>
            </Stack>
          </SectionCard>
        </SimpleGrid>

        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
          <SectionCard title="Mono and forms">
            <Stack gap="sm">
              <MonoText copyable copyLabel="Copy key prefix">drt_8kQ2xYz1</MonoText>
              <MonoText maxWidth={220}>https://api.anthropic.com/v1/messages/count_tokens</MonoText>
              <TextInput label="Provider name" placeholder="anthropic-main" description="Lowercase, digits and dashes." />
              <TextInput label="With error" defaultValue="Bad Name" error="Use lowercase letters, digits and dashes." />
            </Stack>
          </SectionCard>
          <SectionCard title="Table and empty state" flush>
            <Table>
              <Table.Thead>
                <Table.Tr><Table.Th>Key</Table.Th><Table.Th>Model</Table.Th><Table.Th>Outcome</Table.Th><Table.Th ta="right">Cost</Table.Th></Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                <Table.Tr><Table.Td>hermes-adham</Table.Td><Table.Td><MonoText>gpt-4o-mini</MonoText></Table.Td><Table.Td><OutcomeBadge outcome="success" /></Table.Td><Table.Td ta="right"><MoneyText amount="0.000700" /></Table.Td></Table.Tr>
                <Table.Tr><Table.Td>opencode</Table.Td><Table.Td><MonoText>claude-sonnet-4-5</MonoText></Table.Td><Table.Td><OutcomeBadge outcome="upstream_timeout" /></Table.Td><Table.Td ta="right"><MoneyText amount="0.000500" /></Table.Td></Table.Tr>
              </Table.Tbody>
            </Table>
            <EmptyState icon={<IconInbox size={22} aria-hidden />} title="No requests in flight"
              description="Live requests appear here while agents are talking to a provider." />
          </SectionCard>
        </SimpleGrid>
        <Title order={2} size="h3">Typography</Title>
        <Text>Body 14 px Inter. <Text span ff="monospace">mono 13 px</Text>. <Text span className="dr-num">1,234,567.89</Text></Text>
      </Stack>
    </Container>
  );
}
