import { Alert, Badge, Button, Center, Group, Loader, Stack, Table, Text } from "@mantine/core";
import { IconHistory } from "@tabler/icons-react";

import { useAuditEventsQuery, useKeysQuery, useProvidersQuery } from "../api/queries";
import type { components } from "../api/schema";
import { EmptyState } from "./EmptyState";
import { splitTimestamp } from "./request-format";

type AuditEventOut = components["schemas"]["AuditEventOut"];

/** "key.disabled" -> resource badge "key" + verb "disabled". */
function splitAction(action: string): { resource: string; verb: string } {
  const dot = action.indexOf(".");
  return dot === -1 ? { resource: "", verb: action } : { resource: action.slice(0, dot), verb: action.slice(dot + 1) };
}

const VERB_COLOR: Record<string, string> = {
  created: "oasis",
  enabled: "leaf",
  resumed: "leaf",
  disabled: "ochre",
  suspended: "ochre",
  revoked: "ember",
  deleted: "ember",
  login_failed: "ember",
};

/** "fields: status · base_url: …" with ids replaced by names where known. */
function detailsText(details: AuditEventOut["details"], names: Map<string, string>): string {
  const entries = Object.entries(details ?? {});
  if (entries.length === 0) {
    return "";
  }
  return entries
    .map(([key, value]) => {
      if (key === "provider_id" && typeof value === "string") {
        return `provider: ${names.get(value) ?? value.slice(0, 8)}`;
      }
      if (Array.isArray(value)) {
        return `${key}: ${value.join(", ")}`;
      }
      return `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`;
    })
    .join(" · ");
}

/** Admin audit trail with cursor pagination. Lives on the Activity page next to the request log. */
export function AuditLogTable() {
  const auditQuery = useAuditEventsQuery();
  const keysQuery = useKeysQuery({ include_revoked: true });
  const providersQuery = useProvidersQuery();
  const events = auditQuery.data?.pages.flatMap((page) => page.items) ?? [];
  // Show names, not UUIDs; deleted resources fall back to a short id.
  const names = new Map<string, string>([
    ...(keysQuery.data ?? []).map((key): [string, string] => [key.id, key.name]),
    ...(providersQuery.data ?? []).map((provider): [string, string] => [provider.id, provider.name]),
  ]);

  if (auditQuery.isPending) {
    return (
      <Center py="lg">
        <Loader size="sm" />
      </Center>
    );
  }
  if (auditQuery.isError && events.length === 0) {
    return (
      <Alert color="ember" title="Could not load audit events" m="md">
        <Button size="xs" variant="light" onClick={() => void auditQuery.refetch()}>
          Retry
        </Button>
      </Alert>
    );
  }
  if (events.length === 0) {
    return <EmptyState icon={<IconHistory size={22} aria-hidden />} title="No audit events yet" />;
  }
  return (
    <Stack gap="md" pb="md">
      <Table.ScrollContainer minWidth={760}>
        <Table highlightOnHover verticalSpacing="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Time</Table.Th>
              <Table.Th>Action</Table.Th>
              <Table.Th>Actor</Table.Th>
              <Table.Th>Target</Table.Th>
              <Table.Th>Details</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {events.map((event) => {
              const { resource, verb } = splitAction(event.action);
              const when = splitTimestamp(event.at);
              return (
                <Table.Tr key={event.id}>
                  <Table.Td style={{ whiteSpace: "nowrap" }}>
                    <Text size="sm" className="dr-num">
                      {when.time}
                    </Text>
                    <Text size="xs" c="dimmed" className="dr-num">
                      {when.date}
                    </Text>
                  </Table.Td>
                  <Table.Td style={{ whiteSpace: "nowrap", minWidth: 220 }}>
                    <Group gap={6} wrap="nowrap">
                      {resource !== "" && (
                        <Badge size="sm" variant="default" tt="none">
                          {resource}
                        </Badge>
                      )}
                      <Badge size="sm" color={VERB_COLOR[verb] ?? "gray"} tt="none">
                        {verb.replaceAll("_", " ")}
                      </Badge>
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{event.actor}</Text>
                  </Table.Td>
                  <Table.Td>
                    {event.target_id === null ? (
                      <Text size="sm" c="dimmed">
                        {event.target_type ?? "—"}
                      </Text>
                    ) : names.has(event.target_id) ? (
                      <Text size="sm" title={event.target_id}>
                        {names.get(event.target_id)}
                      </Text>
                    ) : (
                      <Text size="sm" ff="monospace" title={event.target_id}>
                        {event.target_id.slice(0, 8)}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <Text size="xs" c="dimmed" ff="monospace" lineClamp={2} title={detailsText(event.details, names)}>
                      {detailsText(event.details, names) || "—"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {auditQuery.isFetchNextPageError && (
        <Alert color="ember" mx="lg">
          Could not load more audit events.
        </Alert>
      )}
      {auditQuery.hasNextPage && (
        <Group justify="center">
          <Button variant="default" loading={auditQuery.isFetchingNextPage} onClick={() => void auditQuery.fetchNextPage()}>
            Load more
          </Button>
        </Group>
      )}
    </Stack>
  );
}
