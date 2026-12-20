import { Alert, Button, Group, Loader, Modal, SimpleGrid, Text, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconInfoCircle, IconPlugConnected, IconPlus } from "@tabler/icons-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { ApiError } from "../api/client";
import {
  useCreateProviderMutation,
  useProvidersQuery,
  useTemplatesQuery,
  useUsageSummaryQuery,
} from "../api/queries";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { ProviderCard } from "../components/ProviderCard";
import { ProviderForm, type ProviderFormSubmitValues } from "../components/ProviderForm";
import { RefreshTemplatesButton } from "../components/RefreshTemplatesButton";
import { useProviderEnabled } from "../components/useProviderEnabled";

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function ProvidersPage() {
  const providersQuery = useProvidersQuery();
  const templatesQuery = useTemplatesQuery();
  const daySummary = useUsageSummaryQuery("day");
  const monthSummary = useUsageSummaryQuery("month");
  const createProvider = useCreateProviderMutation();
  const providerEnabled = useProviderEnabled();
  const [createOpened, setCreateOpened] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const openCreate = () => {
    setCreateError(null);
    setCreateOpened(true);
  };

  // Deep link /providers?new=1 (Traffic Flow empty state) opens the create modal.
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkOpen = searchParams.get("new") === "1";

  const closeCreate = () => {
    if (deepLinkOpen) {
      setSearchParams({}, { replace: true });
    }
    setCreateOpened(false);
    setCreateError(null);
  };

  const handleCreate = async (values: ProviderFormSubmitValues) => {
    setCreateError(null);
    try {
      await createProvider.mutateAsync({
        name: values.name,
        kind: values.kind,
        base_url: values.base_url,
        credential: values.credential,
        enabled: true,
        daily_cost_limit: values.daily_cost_limit,
        monthly_cost_limit: values.monthly_cost_limit,
      });
      closeCreate();
      notifications.show({ message: "Provider created." });
    } catch (error) {
      setCreateError(errorMessage(error, "Failed to create provider."));
    }
  };

  const costOf = (summary: typeof daySummary.data, providerId: string): string | null => {
    if (summary === undefined) {
      return null;
    }
    return summary.by_provider.find((item) => item.provider_id === providerId)?.estimated_cost ?? "0";
  };

  return (
    <>
      <PageHeader
        title="Providers"
        description="Upstream APIs your local keys route to. Credentials are write-only."
        actions={
          <>
            <RefreshTemplatesButton />
            <Button leftSection={<IconPlus size={16} aria-hidden />} onClick={openCreate}>
              New provider
            </Button>
          </>
        }
      />
      {templatesQuery.data?.stale_notice !== undefined && (
        <Tooltip label={templatesQuery.data.stale_notice} multiline w={420} withArrow>
          <Group gap={6} mb="md" w="fit-content" c="dimmed" tabIndex={0} aria-label={templatesQuery.data.stale_notice}>
            <IconInfoCircle size={16} aria-hidden />
            <Text size="xs" c="dimmed">
              Templates come from OpenCode's models.dev snapshot ({templatesQuery.data.snapshot_date}); prices may differ
              from official rates.
            </Text>
          </Group>
        </Tooltip>
      )}
      {providersQuery.isPending ? (
        <Loader />
      ) : providersQuery.isError ? (
        <Alert color="ember" title="Could not load providers">
          {errorMessage(providersQuery.error, "Failed to load providers.")}
        </Alert>
      ) : providersQuery.data.length === 0 ? (
        <EmptyState
          icon={<IconPlugConnected size={22} aria-hidden />}
          title="No providers configured yet"
          description="Add an upstream provider and its credential, then create local keys for your agents."
          action={<Button onClick={openCreate}>Add your first provider</Button>}
        />
      ) : (
        <SimpleGrid component="ul" p={0} m={0} cols={{ base: 1, md: 2, xl: 3 }} aria-label="Providers">
          {providersQuery.data.map((provider) => (
            <ProviderCard
              key={provider.id}
              provider={provider}
              dayCost={costOf(daySummary.data, provider.id)}
              monthCost={costOf(monthSummary.data, provider.id)}
              onToggle={(enabled) => providerEnabled.setEnabled(provider.id, enabled)}
              toggleDisabled={providerEnabled.pending}
            />
          ))}
        </SimpleGrid>
      )}
      <Modal opened={createOpened || deepLinkOpen} onClose={closeCreate} title="New provider" size="lg" centered>
        {(createOpened || deepLinkOpen) && (
          <ProviderForm
            mode="create"
            templates={templatesQuery.data?.providers ?? []}
            templateNotice={templatesQuery.data?.stale_notice ?? null}
            onSubmit={handleCreate}
            submitting={createProvider.isPending}
            submitLabel="Create provider"
            errorMessage={createError}
            onCancel={closeCreate}
          />
        )}
      </Modal>
    </>
  );
}
