import { ActionIcon, Badge, CopyButton, Group, Skeleton, Stack, Table, Text, Tooltip } from "@mantine/core";
import { IconCheck, IconCopy, IconInbox } from "@tabler/icons-react";
import type { KeyboardEvent, MouseEvent } from "react";

import type { components } from "../api/schema";
import { formatUsd } from "../format";
import { formatDurationMs, formatNumber, splitTimestamp } from "./request-format";
import { EmptyState } from "./EmptyState";
import { OutcomeBadge } from "./OutcomeBadge";

type RequestLogOut = components["schemas"]["RequestLogOut"];

interface RequestTableProps {
  requests: RequestLogOut[];
  compact?: boolean;
  emptyText?: string;
  /** Makes rows focusable and clickable (Enter activates); the drawer opens from here. */
  onRowClick?: (row: RequestLogOut) => void;
  /** Id of the row whose details are open (highlighted). */
  selectedId?: string | null;
  /** Show skeleton rows instead of data. */
  loading?: boolean;
}

function RequestIdCell({ id }: { id: string }) {
  return (
    <Group gap={2} wrap="nowrap">
      <Text ff="monospace" size="sm" title={id}>
        {id.slice(0, 8)}
      </Text>
      <CopyButton value={id} timeout={1500}>
        {({ copied, copy }) => (
          <Tooltip label={copied ? "Copied" : "Copy request ID"}>
            <ActionIcon
              variant="subtle"
              color={copied ? "leaf" : "gray"}
              size="sm"
              aria-label="Copy request ID"
              onClick={(event: MouseEvent) => {
                event.stopPropagation();
                copy();
              }}
              onKeyDown={(event: KeyboardEvent) => {
                event.stopPropagation();
              }}
            >
              {copied ? <IconCheck size={14} aria-hidden /> : <IconCopy size={14} aria-hidden />}
            </ActionIcon>
          </Tooltip>
        )}
      </CopyButton>
    </Group>
  );
}

const SKELETON_ROWS = 6;

export function RequestTable({
  requests,
  compact = false,
  emptyText = "No requests.",
  onRowClick,
  selectedId = null,
  loading = false,
}: RequestTableProps) {
  if (!loading && requests.length === 0) {
    return <EmptyState icon={<IconInbox size={22} aria-hidden />} title={emptyText} />;
  }
  const columns = compact ? 8 : 10;
  return (
    <Table.ScrollContainer minWidth={compact ? 720 : 1040} maxHeight={compact ? undefined : "70vh"}>
      <Table highlightOnHover={!loading} verticalSpacing="sm" stickyHeader style={{ whiteSpace: "nowrap" }}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Started</Table.Th>
            <Table.Th>Request</Table.Th>
            <Table.Th>Key</Table.Th>
            {!compact && <Table.Th>Provider</Table.Th>}
            <Table.Th>Model</Table.Th>
            <Table.Th>Outcome</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th ta="right">Duration</Table.Th>
            {!compact && <Table.Th ta="right">Tokens in / out</Table.Th>}
            <Table.Th ta="right">Est. cost</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {loading
            ? Array.from({ length: SKELETON_ROWS }, (_, index) => (
                <Table.Tr key={index} aria-hidden>
                  {Array.from({ length: columns + 0 }, (_, cell) => (
                    <Table.Td key={cell}>
                      <Skeleton height={14} width={cell === 0 ? 110 : "70%"} />
                    </Table.Td>
                  ))}
                </Table.Tr>
              ))
            : requests.map((request) => {
                const interactive = onRowClick !== undefined;
                return (
                  <Table.Tr
                    key={request.id}
                    data-selected={selectedId === request.id ? "" : undefined}
                    bg={selectedId === request.id ? "var(--dr-flow-soft)" : undefined}
                    tabIndex={interactive ? 0 : undefined}
                    style={interactive ? { cursor: "pointer" } : undefined}
                    onClick={interactive ? () => onRowClick(request) : undefined}
                    onKeyDown={
                      interactive
                        ? (event: KeyboardEvent) => {
                            if (event.key === "Enter" && event.target === event.currentTarget) {
                              event.preventDefault();
                              onRowClick(request);
                            }
                          }
                        : undefined
                    }
                  >
                    <Table.Td>
                      <Stack gap={0}>
                        <Text size="sm" className="dr-num">
                          {splitTimestamp(request.started_at).time}
                        </Text>
                        <Text size="xs" c="dimmed" className="dr-num">
                          {splitTimestamp(request.started_at).date}
                        </Text>
                      </Stack>
                    </Table.Td>
                    <Table.Td>
                      <RequestIdCell id={request.id} />
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{request.key_name ?? "—"}</Text>
                    </Table.Td>
                    {!compact && (
                      <Table.Td>
                        <Text size="sm">{request.provider_name ?? "—"}</Text>
                      </Table.Td>
                    )}
                    <Table.Td>
                      <Stack gap={2} align="flex-start">
                        <Text
                          ff="monospace"
                          size="sm"
                          truncate="end"
                          maw={200}
                          title={`${request.model ?? "—"} · ${request.endpoint ?? "—"}`}
                        >
                          {request.model ?? "—"}
                        </Text>
                        {request.stream && (
                          <Badge size="xs" variant="light" color="oasis">
                            stream
                          </Badge>
                        )}
                      </Stack>
                    </Table.Td>
                    <Table.Td>
                      <Stack gap={2} align="flex-start">
                        <OutcomeBadge outcome={request.outcome} />
                        {request.error_code !== null && (
                          <Text size="xs" c="dimmed">
                            {request.error_code}
                          </Text>
                        )}
                      </Stack>
                    </Table.Td>
                    <Table.Td>
                      <Stack gap={0}>
                        <Text size="sm" className="dr-num">
                          {request.http_status ?? "—"}
                        </Text>
                        {request.upstream_status !== null && (
                          <Text size="xs" c="dimmed" className="dr-num">
                            upstream {request.upstream_status}
                          </Text>
                        )}
                      </Stack>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Stack gap={0} align="flex-end">
                        <Text size="sm" className="dr-num">
                          {formatDurationMs(request.duration_ms)}
                        </Text>
                        {!compact && request.ttfb_ms !== null && (
                          <Text size="xs" c="dimmed" className="dr-num">
                            ttfb {formatDurationMs(request.ttfb_ms)}
                          </Text>
                        )}
                      </Stack>
                    </Table.Td>
                    {!compact && (
                      <Table.Td ta="right">
                        <Stack gap={0} align="flex-end">
                          <Text size="sm" className="dr-num">
                            {formatNumber(request.input_tokens)} / {formatNumber(request.output_tokens)}
                          </Text>
                          {!request.usage_complete && request.outcome === "success" && (
                            <Text size="xs" c="dimmed">
                              usage incomplete
                            </Text>
                          )}
                        </Stack>
                      </Table.Td>
                    )}
                    <Table.Td ta="right">
                      <Text size="sm" className="dr-num">
                        {request.estimated_cost === null ? "—" : (formatUsd(request.estimated_cost, 4) ?? request.estimated_cost)}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                );
              })}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}
