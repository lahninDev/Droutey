import { IconTable } from "@tabler/icons-react";
import { Stack, Table, Text } from "@mantine/core";

import { EmptyState } from "./EmptyState";
import { LimitBar } from "./LimitBar";
import { MoneyText } from "./MoneyText";
import { SectionCard } from "./SectionCard";

export interface UsageTableRow {
  id: string;
  name: string;
  requests: number;
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  cacheWriteTokens: number;
  estimatedCost: string;
  dailyCost: string | null;
  dailyCostLimit: string | null;
  monthlyCost: string | null;
  monthlyCostLimit: string | null;
}

interface UsageTableProps {
  title: string;
  nameLabel: string;
  rows: UsageTableRow[];
  emptyMessage?: string;
}

function formatNumber(value: number): string {
  return value.toLocaleString();
}

export function UsageTable({
  title,
  nameLabel,
  rows,
  emptyMessage = "No usage data.",
}: UsageTableProps) {
  return (
    <SectionCard title={title}>
      <Stack>
        {rows.length === 0 ? (
          <EmptyState icon={<IconTable size={22} />} title={emptyMessage} />
        ) : (
          <Table.ScrollContainer minWidth={760}>
            <Table highlightOnHover>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{nameLabel}</Table.Th>
                  <Table.Th ta="right">Requests</Table.Th>
                  <Table.Th ta="right">Input tokens</Table.Th>
                  <Table.Th ta="right">Output tokens</Table.Th>
                  <Table.Th ta="right">Cache (r/w)</Table.Th>
                  <Table.Th ta="right">Cost</Table.Th>
                  <Table.Th>Limits</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((row) => {
                  const hasLimits =
                    row.dailyCostLimit !== null || row.monthlyCostLimit !== null;
                  return (
                    <Table.Tr key={row.id}>
                      <Table.Td>
                        <Text size="sm" fw={500}>
                          {row.name}
                        </Text>
                      </Table.Td>
                      <Table.Td ta="right">{formatNumber(row.requests)}</Table.Td>
                      <Table.Td ta="right">{formatNumber(row.inputTokens)}</Table.Td>
                      <Table.Td ta="right">{formatNumber(row.outputTokens)}</Table.Td>
                      <Table.Td ta="right">
                        {formatNumber(row.cacheReadTokens)} / {formatNumber(row.cacheWriteTokens)}
                      </Table.Td>
                      <Table.Td ta="right">
                        <MoneyText amount={row.estimatedCost} />
                      </Table.Td>
                      <Table.Td>
                        {hasLimits ? (
                          <Stack gap="xs" miw={140}>
                            <LimitBar label="Daily" used={row.dailyCost ?? "0"} limit={row.dailyCostLimit} />
                            <LimitBar
                              label="Monthly"
                              used={row.monthlyCost ?? "0"}
                              limit={row.monthlyCostLimit}
                            />
                          </Stack>
                        ) : (
                          <Text size="sm" c="dimmed">
                            —
                          </Text>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Stack>
    </SectionCard>
  );
}
