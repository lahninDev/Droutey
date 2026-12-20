import {
  Alert,
  Button,
  Group,
  Loader,
  Modal,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useForm } from "@mantine/form";
import { IconCoin } from "@tabler/icons-react";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { useState } from "react";

import { ApiError } from "../api/client";
import {
  useCreatePriceMutation,
  useDeletePriceMutation,
  usePricesQuery,
  useResolvePriceQuery,
  useTemplatesQuery,
  useUpdatePriceMutation,
} from "../api/queries";
import type { components } from "../api/schema";
import { trimDecimal } from "../format";
import { RefreshTemplatesButton } from "./RefreshTemplatesButton";
import { SectionCard } from "./SectionCard";

type PriceOut = components["schemas"]["PriceOut"];
type PriceCreate = components["schemas"]["PriceCreate"];
type PriceUpdate = components["schemas"]["PriceUpdate"];
type ProviderKind = components["schemas"]["ProviderKind"];

const MONEY_PATTERN = /^\d+(\.\d{1,6})?$/;

export interface PriceFormInitialValues {
  model_pattern?: string;
  input_per_mtok?: string;
  output_per_mtok?: string;
  cache_read_per_mtok?: string | null;
  cache_write_per_mtok?: string | null;
}

export interface PriceFormSubmitValues {
  model_pattern: string;
  input_per_mtok: string;
  output_per_mtok: string;
  cache_read_per_mtok: string | null;
  cache_write_per_mtok: string | null;
}

interface PriceFormProps {
  initialValues?: PriceFormInitialValues;
  onSubmit: (values: PriceFormSubmitValues) => void | Promise<void>;
  submitting?: boolean;
  submitLabel?: string;
  errorMessage?: string | null;
  onCancel?: () => void;
}

function validateMoney(value: string, required: boolean): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return required ? "This field is required." : null;
  }
  if (!MONEY_PATTERN.test(trimmed)) {
    return "Enter a non-negative USD amount with up to 6 decimal places.";
  }
  const [whole, fraction = ""] = trimmed.split(".");
  const significantWhole = whole.replace(/^0+/, "") || "0";
  if (significantWhole.length > 12 || significantWhole.length + fraction.length > 18) {
    return "Amount is too large.";
  }
  return null;
}

function toMoneyValue(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}

function formatRate(value: string | null): string {
  return value === null ? "—" : `$${trimDecimal(value)}`;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function PriceForm({
  initialValues,
  onSubmit,
  submitting = false,
  submitLabel = "Save price",
  errorMessage: submissionError = null,
  onCancel,
}: PriceFormProps) {
  const form = useForm({
    initialValues: {
      model_pattern: initialValues?.model_pattern ?? "",
      input_per_mtok: initialValues?.input_per_mtok ?? "",
      output_per_mtok: initialValues?.output_per_mtok ?? "",
      cache_read_per_mtok: initialValues?.cache_read_per_mtok ?? "",
      cache_write_per_mtok: initialValues?.cache_write_per_mtok ?? "",
    },
    validate: {
      model_pattern: (value) => {
        const trimmed = value.trim();
        if (trimmed === "") {
          return "Model pattern is required.";
        }
        if (trimmed.length > 128) {
          return "Model pattern must be at most 128 characters.";
        }
        return null;
      },
      input_per_mtok: (value) => validateMoney(value, true),
      output_per_mtok: (value) => validateMoney(value, true),
      cache_read_per_mtok: (value) => validateMoney(value, false),
      cache_write_per_mtok: (value) => validateMoney(value, false),
    },
  });

  const handleSubmit = form.onSubmit((values) => {
    void onSubmit({
      model_pattern: values.model_pattern.trim(),
      input_per_mtok: values.input_per_mtok.trim(),
      output_per_mtok: values.output_per_mtok.trim(),
      cache_read_per_mtok: toMoneyValue(values.cache_read_per_mtok),
      cache_write_per_mtok: toMoneyValue(values.cache_write_per_mtok),
    });
  });

  return (
    <form onSubmit={handleSubmit}>
      <Stack>
        {submissionError !== null && <Alert color="ember">{submissionError}</Alert>}
        <TextInput
          label="Model pattern"
          placeholder="claude-sonnet-4-*"
          description="Exact model name or glob pattern."
          {...form.getInputProps("model_pattern")}
        />
        <Group grow align="flex-start">
          <TextInput
            label="Input price (USD / 1M tokens)"
            placeholder="3.000000"
            {...form.getInputProps("input_per_mtok")}
          />
          <TextInput
            label="Output price (USD / 1M tokens)"
            placeholder="15.000000"
            {...form.getInputProps("output_per_mtok")}
          />
        </Group>
        <Group grow align="flex-start">
          <TextInput
            label="Cache read price (USD / 1M tokens)"
            placeholder="Fallback to input"
            description="Leave empty to fall back to the input price."
            {...form.getInputProps("cache_read_per_mtok")}
          />
          <TextInput
            label="Cache write price (USD / 1M tokens)"
            placeholder="Fallback to input"
            description="Leave empty to fall back to the input price."
            {...form.getInputProps("cache_write_per_mtok")}
          />
        </Group>
        <Group justify="flex-end">
          {onCancel !== undefined && (
            <Button variant="default" onClick={onCancel} disabled={submitting}>
              Cancel
            </Button>
          )}
          <Button type="submit" loading={submitting}>
            {submitLabel}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

type PriceFormState = { mode: "create" } | { mode: "edit"; price: PriceOut };

export function PriceTable({
  providerId,
  providerKind,
  providerBaseUrl = "",
}: {
  providerId: string;
  providerKind?: ProviderKind;
  providerBaseUrl?: string;
}) {
  const pricesQuery = usePricesQuery(providerId);
  const templatesQuery = useTemplatesQuery();
  const createPrice = useCreatePriceMutation(providerId);
  const updatePrice = useUpdatePriceMutation(providerId);
  const deletePrice = useDeletePriceMutation(providerId);

  const [formState, setFormState] = useState<PriceFormState | null>(null);
  const [templateSelection, setTemplateSelection] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [resolveModelInput, setResolveModelInput] = useState("");
  const [resolveModel, setResolveModel] = useState<string | null>(null);
  const resolveQuery = useResolvePriceQuery(providerId, resolveModel);

  const normalizedBaseUrl = providerBaseUrl.replace(/\/+$/, "");
  const compatibleProviders = (templatesQuery.data?.providers ?? [])
    .filter((template) => providerKind === undefined || template.kind === providerKind)
    .sort((left, right) => {
      const leftMatches = left.base_url.replace(/\/+$/, "") === normalizedBaseUrl ? 0 : 1;
      const rightMatches = right.base_url.replace(/\/+$/, "") === normalizedBaseUrl ? 0 : 1;
      return leftMatches - rightMatches;
    });
  const templateOptions = compatibleProviders.flatMap((provider) =>
    provider.models.map((model) => ({
      value: `${provider.id}::${model.id}`,
      label: `${provider.name} · ${model.name} (${model.id})`,
      model,
    })),
  );
  const selectedTemplate = templateOptions.find((option) => option.value === templateSelection);

  const openCreate = () => {
    setFormError(null);
    setTemplateSelection(null);
    setFormState({ mode: "create" });
  };

  const openEdit = (price: PriceOut) => {
    setFormError(null);
    setTemplateSelection(null);
    setFormState({ mode: "edit", price });
  };

  const closeForm = () => {
    setFormState(null);
    setTemplateSelection(null);
    setFormError(null);
  };

  const handleSubmit = async (values: PriceFormSubmitValues) => {
    if (formState === null) {
      return;
    }
    setFormError(null);
    try {
      if (formState.mode === "edit") {
        const body: PriceUpdate = {
          model_pattern: values.model_pattern,
          input_per_mtok: values.input_per_mtok,
          output_per_mtok: values.output_per_mtok,
          cache_read_per_mtok: values.cache_read_per_mtok,
          cache_write_per_mtok: values.cache_write_per_mtok,
        };
        await updatePrice.mutateAsync({ priceId: formState.price.id, body });
        notifications.show({ message: "Price updated." });
      } else {
        const body: PriceCreate = {
          model_pattern: values.model_pattern,
          input_per_mtok: values.input_per_mtok,
          output_per_mtok: values.output_per_mtok,
          cache_read_per_mtok: values.cache_read_per_mtok,
          cache_write_per_mtok: values.cache_write_per_mtok,
        };
        await createPrice.mutateAsync(body);
        notifications.show({ message: "Price added." });
      }
      closeForm();
    } catch (error) {
      setFormError(errorMessage(error, "Failed to save price."));
    }
  };

  const handleDelete = (price: PriceOut) => {
    modals.openConfirmModal({
      title: "Delete price?",
      children: (
        <Text size="sm">
          Delete the price for {price.model_pattern}? Requests using this model will no longer be
          estimated with this price.
        </Text>
      ),
      labels: { confirm: "Delete", cancel: "Cancel" },
      confirmProps: { color: "ember" },
      onConfirm: () => {
        deletePrice.mutate(price.id, {
          onSuccess: () => {
            notifications.show({ message: "Price deleted." });
          },
          onError: (error) => {
            notifications.show({
              color: "ember",
              title: "Could not delete price",
              message: errorMessage(error, "Failed to delete price."),
            });
          },
        });
      },
    });
  };

  const handleResolve = () => {
    const trimmed = resolveModelInput.trim();
    if (trimmed === "") {
      return;
    }
    if (trimmed === resolveModel) {
      void resolveQuery.refetch();
    } else {
      setResolveModel(trimmed);
    }
  };

  return (
    <SectionCard
      title="Model prices"
      icon={<IconCoin size={20} aria-hidden />}
      actions={<Button onClick={openCreate}>Add price</Button>}
    >
      <Stack>
        {pricesQuery.isPending ? (
          <Loader size="sm" />
        ) : pricesQuery.isError ? (
          <Alert color="ember" title="Could not load prices">
            {errorMessage(pricesQuery.error, "Failed to load prices.")}
          </Alert>
        ) : pricesQuery.data.length === 0 ? (
          <Text size="sm" c="dimmed">
            No prices configured for this provider.
          </Text>
        ) : (
          <Table striped highlightOnHover withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Model pattern</Table.Th>
                <Table.Th>Input (USD / 1M)</Table.Th>
                <Table.Th>Output (USD / 1M)</Table.Th>
                <Table.Th>Cache read (USD / 1M)</Table.Th>
                <Table.Th>Cache write (USD / 1M)</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {pricesQuery.data.map((price) => (
                <Table.Tr key={price.id}>
                  <Table.Td>
                    <Text size="sm" ff="monospace">
                      {price.model_pattern}
                    </Text>
                  </Table.Td>
                  <Table.Td>{formatRate(price.input_per_mtok)}</Table.Td>
                  <Table.Td>{formatRate(price.output_per_mtok)}</Table.Td>
                  <Table.Td>{formatRate(price.cache_read_per_mtok)}</Table.Td>
                  <Table.Td>{formatRate(price.cache_write_per_mtok)}</Table.Td>
                  <Table.Td>
                    <Group gap="xs" justify="flex-end">
                      <Button variant="subtle" size="xs" onClick={() => openEdit(price)}>
                        Edit
                      </Button>
                      <Button
                        variant="subtle"
                        color="ember"
                        size="xs"
                        onClick={() => handleDelete(price)}
                      >
                        Delete
                      </Button>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
        <Stack gap="xs">
          <Title order={5}>Resolve price</Title>
          <Text size="sm" c="dimmed">
            Check which configured price Droutey would use for a model.
          </Text>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              handleResolve();
            }}
          >
            <Group align="flex-end">
              <TextInput
                label="Model"
                placeholder="claude-sonnet-4-20250514"
                value={resolveModelInput}
                onChange={(event) => setResolveModelInput(event.currentTarget.value)}
              />
              <Button
                type="submit"
                variant="outline"
                disabled={resolveModelInput.trim() === ""}
                loading={resolveQuery.isFetching}
              >
                Resolve
              </Button>
            </Group>
          </form>
          {resolveQuery.isError && (
            <Alert color="ember" title="Could not resolve price">
              {errorMessage(resolveQuery.error, "Failed to resolve price.")}
            </Alert>
          )}
          {resolveModel !== null && resolveQuery.data !== undefined && (
            resolveQuery.data.price === null ? (
              <Alert color="ochre" title="No matching price">
                No price matches {resolveQuery.data.model}.
              </Alert>
            ) : (
              <Alert color="leaf" title={`Matches ${resolveQuery.data.price.model_pattern}`}>
                <Text size="sm">
                  Input {formatRate(resolveQuery.data.price.input_per_mtok)} / 1M · Output{" "}
                  {formatRate(resolveQuery.data.price.output_per_mtok)} / 1M
                  {resolveQuery.data.price.cache_read_per_mtok !== null
                    ? ` · Cache read ${formatRate(resolveQuery.data.price.cache_read_per_mtok)} / 1M`
                    : ""}
                  {resolveQuery.data.price.cache_write_per_mtok !== null
                    ? ` · Cache write ${formatRate(resolveQuery.data.price.cache_write_per_mtok)} / 1M`
                    : ""}
                </Text>
              </Alert>
            )
          )}
        </Stack>
        <Modal
          opened={formState !== null}
          onClose={closeForm}
          title={formState?.mode === "edit" ? "Edit price" : "Add price"}
          centered
        >
          {formState !== null && (
            <Stack gap="sm">
              {formState.mode === "create" && templateOptions.length > 0 && (
                <Stack gap={4}>
                  <Select
                    label="Start from model template"
                    placeholder="Choose a model preset"
                    data={templateOptions.map(({ value, label }) => ({ value, label }))}
                    value={templateSelection}
                    onChange={setTemplateSelection}
                    searchable
                    clearable
                  />
                  {templatesQuery.data?.stale_notice !== undefined && (
                    <Text size="xs" c="dimmed">
                      {templatesQuery.data.stale_notice}
                    </Text>
                  )}
                  <Group justify="flex-end">
                    <RefreshTemplatesButton />
                  </Group>
                </Stack>
              )}
              <PriceForm
                key={
                  formState.mode === "edit"
                    ? formState.price.id
                    : `create-${templateSelection ?? "blank"}`
                }
                initialValues={
                  formState.mode === "edit"
                    ? {
                        model_pattern: formState.price.model_pattern,
                        input_per_mtok: formState.price.input_per_mtok,
                        output_per_mtok: formState.price.output_per_mtok,
                        cache_read_per_mtok: formState.price.cache_read_per_mtok ?? "",
                        cache_write_per_mtok: formState.price.cache_write_per_mtok ?? "",
                      }
                    : selectedTemplate === undefined
                      ? undefined
                      : {
                          model_pattern: selectedTemplate.model.id,
                          input_per_mtok: selectedTemplate.model.input_per_mtok,
                          output_per_mtok: selectedTemplate.model.output_per_mtok,
                          cache_read_per_mtok:
                            selectedTemplate.model.cache_read_per_mtok ?? "",
                          cache_write_per_mtok:
                            selectedTemplate.model.cache_write_per_mtok ?? "",
                        }
                }
                onSubmit={handleSubmit}
                submitting={createPrice.isPending || updatePrice.isPending}
                submitLabel={formState.mode === "edit" ? "Save price" : "Add price"}
                errorMessage={formError}
                onCancel={closeForm}
              />
            </Stack>
          )}
        </Modal>
      </Stack>
    </SectionCard>
  );
}
