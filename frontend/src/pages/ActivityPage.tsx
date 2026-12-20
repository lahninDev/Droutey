import { Alert, Button, Card, Group, Select, SimpleGrid, Stack, Tabs } from "@mantine/core";
import { IconArrowsExchange, IconFilterOff, IconHistory } from "@tabler/icons-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useRequestsQuery, useUsageSummaryQuery } from "../api/queries";
import type { components } from "../api/schema";
import { AuditLogTable } from "../components/AuditLogTable";
import { PageHeader } from "../components/PageHeader";
import { RequestDetailDrawer } from "../components/RequestDetailDrawer";
import { RequestTable } from "../components/RequestTable";

type Outcome = components["schemas"]["Outcome"];

const OUTCOMES: readonly Outcome[] = [
  "success",
  "upstream_error",
  "rejected",
  "upstream_unreachable",
  "upstream_timeout",
  "stream_interrupted",
  "client_disconnected",
  "aborted",
  "deadline_exceeded",
  "internal_error",
];

const OUTCOME_LABELS: Record<Outcome, string> = {
  success: "Success",
  upstream_error: "Upstream error",
  rejected: "Rejected",
  upstream_unreachable: "Upstream unreachable",
  upstream_timeout: "Upstream timeout",
  stream_interrupted: "Stream interrupted",
  client_disconnected: "Client disconnected",
  aborted: "Aborted",
  deadline_exceeded: "Deadline exceeded",
  internal_error: "Internal error",
};

const OUTCOME_OPTIONS = OUTCOMES.map((value) => ({ value, label: OUTCOME_LABELS[value] }));

function isOutcome(value: string): value is Outcome {
  return OUTCOMES.some((outcome) => outcome === value);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Request failed.";
}

type ActivityTab = "requests" | "audit";

export function ActivityPage() {
  // Tab and filters live in the URL so they can be linked to (e.g. "View all" from a key) and survive back/forward.
  const [params, setParams] = useSearchParams();
  const tab: ActivityTab = params.get("tab") === "audit" ? "audit" : "requests";
  const keyId = params.get("key_id");
  const providerId = params.get("provider_id");
  const rawOutcome = params.get("outcome");
  const outcome: Outcome | null = rawOutcome !== null && isOutcome(rawOutcome) ? rawOutcome : null;
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const setParam = (name: string, value: string | null) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value === null || value === "") {
          next.delete(name);
        } else {
          next.set(name, value);
        }
        return next;
      },
      { replace: true },
    );
  };
  const setKeyId = (value: string | null) => setParam("key_id", value);
  const setProviderId = (value: string | null) => setParam("provider_id", value);
  const setOutcome = (value: Outcome | null) => setParam("outcome", value);

  const summaryQuery = useUsageSummaryQuery("day", { refetchInterval: false });
  const requestsQuery = useRequestsQuery({
    limit: 50,
    key_id: keyId ?? undefined,
    provider_id: providerId ?? undefined,
    outcome: outcome ?? undefined,
  });

  const keyOptions = (summaryQuery.data?.by_key ?? []).map((key) => ({
    value: key.key_id,
    label: key.key_name,
  }));
  const providerOptions = (summaryQuery.data?.by_provider ?? []).map((provider) => ({
    value: provider.provider_id,
    label: provider.provider_name,
  }));

  const requests = requestsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const selected = requests.find((row) => row.id === selectedId) ?? null;
  const hasFilters = keyId !== null || providerId !== null || outcome !== null;
  const emptyText = hasFilters
    ? "No requests match these filters."
    : "No requests recorded yet.";

  const clearFilters = () => {
    setParams(tab === "audit" ? { tab: "audit" } : {}, { replace: true });
  };

  return (
    <Stack gap="lg">
      <PageHeader title="Activity" description="Requests through the proxy and changes made by admins, newest first." />
      <Tabs
        value={tab}
        onChange={(value) => {
          setSelectedId(null);
          setParam("tab", value === "audit" ? "audit" : null);
        }}
        keepMounted={false}
      >
        <Tabs.List mb="lg">
          <Tabs.Tab value="requests" leftSection={<IconArrowsExchange size={16} aria-hidden />}>
            Requests
          </Tabs.Tab>
          <Tabs.Tab value="audit" leftSection={<IconHistory size={16} aria-hidden />}>
            Audit log
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="requests">
          <Stack gap="lg">
          <Card padding="md">
            <SimpleGrid cols={{ base: 1, sm: 4 }} style={{ alignItems: "flex-end" }}>
              <Select
                label="Key"
                placeholder="All keys"
                data={keyOptions}
                value={keyId}
                onChange={setKeyId}
                clearable
                searchable
              />
              <Select
                label="Provider"
                placeholder="All providers"
                data={providerOptions}
                value={providerId}
                onChange={setProviderId}
                clearable
                searchable
              />
              <Select
                label="Outcome"
                placeholder="All outcomes"
                data={OUTCOME_OPTIONS}
                value={outcome}
                onChange={(value) => {
                  setOutcome(value !== null && isOutcome(value) ? value : null);
                }}
                clearable
              />
              {hasFilters && (
                <Group>
                  <Button
                    variant="subtle"
                    color="gray"
                    leftSection={<IconFilterOff size={16} aria-hidden />}
                    onClick={clearFilters}
                  >
                    Clear filters
                  </Button>
                </Group>
              )}
            </SimpleGrid>
          </Card>
          <Card padding={0} pt="xs" className="dr-section-flush">
            <Stack pb="md">
              {requestsQuery.isError && (
                <Alert color="ember" title="Request log">
                  {errorMessage(requestsQuery.error)}
                </Alert>
              )}
              <RequestTable
                requests={requests}
                emptyText={emptyText}
                loading={requestsQuery.isPending}
                onRowClick={(row) => {
                  setSelectedId(row.id);
                }}
                selectedId={selectedId}
              />
              {requestsQuery.hasNextPage && (
                <Group justify="center">
                  <Button
                    variant="default"
                    onClick={() => {
                      void requestsQuery.fetchNextPage();
                    }}
                    loading={requestsQuery.isFetchingNextPage}
                  >
                    Load more
                  </Button>
                </Group>
              )}
            </Stack>
          </Card>
          </Stack>
        </Tabs.Panel>
        <Tabs.Panel value="audit">
          <Card padding={0} pt="xs" className="dr-section-flush">
            <AuditLogTable />
          </Card>
        </Tabs.Panel>
      </Tabs>
      <RequestDetailDrawer
        request={selected}
        onClose={() => {
          setSelectedId(null);
        }}
      />
    </Stack>
  );
}
