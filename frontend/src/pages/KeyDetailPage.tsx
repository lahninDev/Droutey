import { Alert, Anchor, Button, Group, SimpleGrid, Skeleton, Stack, Switch, Text } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import { useState } from "react";
import { IconActivity, IconAdjustments, IconBan, IconChartBar, IconTrash } from "@tabler/icons-react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiError } from "../api/client";
import {
  useKeyQuery,
  useRequestsQuery,
  useRevokeKeyMutation,
  useUpdateKeyMutation,
  useUsageSummaryQuery,
  useUsageTimeseriesQuery,
} from "../api/queries";
import { KeyForm } from "../components/KeyForm";
import { effectiveKeyStatus, formatAbsolute, formatRelativeTime } from "../components/keys/keyHelpers";
import { KpiCard } from "../components/KpiCard";
import { LimitBar } from "../components/LimitBar";
import { MoneyText } from "../components/MoneyText";
import { MonoText } from "../components/MonoText";
import { PageHeader } from "../components/PageHeader";
import { RequestTable } from "../components/RequestTable";
import { RevokeKeyModal } from "../components/RevokeKeyModal";
import { SectionCard } from "../components/SectionCard";
import { useKeyEnabled } from "../components/useKeyEnabled";
import { StatusBadge } from "../components/StatusBadge";
import { useAutoDeleteNote, useRevokedKeyDeletion } from "../components/useRevokedKeyDeletion";

function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}


export function KeyDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const keyId = id ?? "";

  const keyQuery = useKeyQuery(keyId);
  const dayUsageQuery = useUsageSummaryQuery("day");
  const monthUsageQuery = useUsageSummaryQuery("month");
  const seriesQuery = useUsageTimeseriesQuery("7d", { key_id: keyId === "" ? undefined : keyId });
  const requestsQuery = useRequestsQuery({
    key_id: keyId === "" ? undefined : keyId,
    limit: 10,
  });
  const updateKey = useUpdateKeyMutation();
  const keyEnabled = useKeyEnabled();
  const deletion = useRevokedKeyDeletion({ onDeleted: () => navigate("/keys") });
  const autoDeleteNote = useAutoDeleteNote();
  const revokeKey = useRevokeKeyMutation();

  const [revokeOpened, { open: openRevokeModal, close: closeRevokeModal }] = useDisclosure(false);
  const [revokeError, setRevokeError] = useState<string | null>(null);

  if (id === undefined) {
    return <Text c="dimmed">Key not found.</Text>;
  }

  if (keyQuery.isPending) {
    return (
      <Skeleton height={160} />
    );
  }

  if (keyQuery.isError) {
    return (
      <Stack>
        <Alert color="ember" title="Could not load key">
          {errorText(keyQuery.error, "Failed to load key.")}
        </Alert>
        <Group>
          <Button variant="default" onClick={() => navigate("/keys")}>
            Back to keys
          </Button>
        </Group>
      </Stack>
    );
  }

  const key = keyQuery.data;
  if (key === undefined) {
    return <Text c="dimmed">Key not found.</Text>;
  }

  const revoked = key.status === "revoked";
  const dayEntry = dayUsageQuery.data?.by_key.find((item) => item.key_id === key.id) ?? null;
  const monthEntry = monthUsageQuery.data?.by_key.find((item) => item.key_id === key.id) ?? null;
  const requests = requestsQuery.data?.pages[0]?.items ?? [];

  const openRevoke = () => {
    setRevokeError(null);
    openRevokeModal();
  };

  const closeRevoke = () => {
    setRevokeError(null);
    closeRevokeModal();
  };

  const handleRevoke = () => {
    setRevokeError(null);
    revokeKey.mutate(key.id, {
      onSuccess: (data) => {
        closeRevokeModal();
        notifications.show({
          color: "leaf",
          title: "Key revoked",
          message:
            data.aborted_requests > 0
              ? `The key was revoked and ${data.aborted_requests} in-flight request(s) were aborted.`
              : "The key can no longer be used.",
        });
      },
      onError: (error) => {
        setRevokeError(errorText(error, "Failed to revoke key."));
      },
    });
  };

  const usageCards = (
    <SimpleGrid cols={{ base: 1, xs: 2, md: 4 }}>
      <KpiCard
        label="Requests today"
        value={dayEntry === null ? "0" : dayEntry.requests.toLocaleString("en-US")}
        sparkline={seriesQuery.data?.points.map((point) => point.requests)}
        sparklineLabel="Requests per day, last 7 days"
        hint="Last 7 days"
        loading={dayUsageQuery.isPending || seriesQuery.isPending}
      />
      <KpiCard
        label="Cost today"
        value={<MoneyText amount={dayEntry?.estimated_cost ?? "0"} digits={2} />}
        hint={dayUsageQuery.data?.period_start}
        loading={dayUsageQuery.isPending}
      />
      <KpiCard
        label="Requests this month"
        value={monthEntry === null ? "0" : monthEntry.requests.toLocaleString("en-US")}
        hint={monthUsageQuery.data?.period_start}
        loading={monthUsageQuery.isPending}
      />
      <KpiCard
        label="Cost this month"
        value={<MoneyText amount={monthEntry?.estimated_cost ?? "0"} digits={2} />}
        loading={monthUsageQuery.isPending}
      />
    </SimpleGrid>
  );

  const displayStatus = effectiveKeyStatus(key);

  const actions = (
    <>
      <Switch
        label="Active"
        checked={key.status === "active"}
        disabled={revoked || keyEnabled.pending}
        onChange={(event) => keyEnabled.setEnabled(key.id, event.currentTarget.checked)}
      />
      {revoked ? (
        <Button
          color="ember"
          variant="outline"
          onClick={() => deletion.deleteOne(key)}
          loading={deletion.pending}
          leftSection={<IconTrash size={16} aria-hidden />}
        >
          Delete key
        </Button>
      ) : (
        <Button
          color="ember"
          variant="outline"
          onClick={openRevoke}
          leftSection={<IconBan size={16} aria-hidden />}
        >
          Revoke key
        </Button>
      )}
    </>
  );

  return (
    <Stack gap="md">
      <PageHeader
        eyebrow={
          <Anchor component={Link} to="/keys" size="sm" c="dimmed">
            ← Back to keys
          </Anchor>
        }
        title={key.name}
        description={
          <Group gap="sm" component="span" wrap="wrap">
            <MonoText>{key.key_prefix}</MonoText>
            <StatusBadge status={displayStatus} />
            <Anchor component={Link} to={`/providers/${key.provider_id}`} size="sm">
              {key.provider_name}
            </Anchor>
            <Text component="span" size="sm" c="dimmed" title={formatAbsolute(key.last_used_at)}>
              Last used {formatRelativeTime(key.last_used_at)}
            </Text>
          </Group>
        }
        actions={actions}
      />

      {revoked && (
        <Alert color="ember" title="This key is revoked">
          Revoked at {formatAbsolute(key.revoked_at)}. It cannot be enabled or modified. {autoDeleteNote}
        </Alert>
      )}

      <SectionCard title="Usage" icon={<IconChartBar size={20} aria-hidden />}>
        {dayUsageQuery.isError || monthUsageQuery.isError ? (
          <Alert color="ember">Could not load usage summary.</Alert>
        ) : (
          <Stack gap="md">
            {usageCards}
            {(dayEntry !== null || monthEntry !== null) && (
              <SimpleGrid cols={{ base: 1, sm: 2 }}>
                <LimitBar label="Daily spend" used={dayEntry?.estimated_cost ?? "0"} limit={key.daily_cost_limit} />
                <LimitBar label="Monthly spend" used={monthEntry?.estimated_cost ?? "0"} limit={key.monthly_cost_limit} />
              </SimpleGrid>
            )}
          </Stack>
        )}
      </SectionCard>

      <SectionCard title="Limits & models" icon={<IconAdjustments size={20} aria-hidden />}>
        <KeyForm
          key={key.updated_at}
          mode="edit"
          initialKey={key}
          submitting={updateKey.isPending}
          disabled={revoked}
          onSubmit={(body) => {
            updateKey.mutate(
              { id: key.id, body },
              {
                onSuccess: (data) => {
                  notifications.show({
                    color: "leaf",
                    title: "Key updated",
                    message:
                      data.aborted_requests > 0
                        ? `Changes saved. ${data.aborted_requests} in-flight request(s) were aborted.`
                        : "Changes saved.",
                  });
                },
                onError: (error) => {
                  notifications.show({
                    color: "ember",
                    title: "Could not update key",
                    message: errorText(error, "Failed to update key."),
                  });
                },
              },
            );
          }}
        />
      </SectionCard>

      <SectionCard
        title="Recent requests"
        icon={<IconActivity size={20} aria-hidden />}
        flush
        actions={
          <Button component={Link} to={`/activity?key_id=${keyId}`} variant="subtle" size="compact-sm">
            View all
          </Button>
        }
      >
        {requestsQuery.isPending ? (
          <Skeleton height={80} mx="lg" mb="md" w="auto" />
        ) : requestsQuery.isError ? (
          <Alert color="ember" mx="lg" mb="md">
            {errorText(requestsQuery.error, "Failed to load requests.")}
          </Alert>
        ) : (
          <RequestTable requests={requests.slice(0, 10)} compact emptyText="No requests recorded for this key." />
        )}
      </SectionCard>

      <RevokeKeyModal
        opened={revokeOpened}
        keyName={key.name}
        onClose={closeRevoke}
        onConfirm={handleRevoke}
        loading={revokeKey.isPending}
        errorMessage={revokeError}
      />
    </Stack>
  );
}
