import {
  Alert,
  Button,
  Fieldset,
  Group,
  NumberInput,
  Select,
  SimpleGrid,
  Stack,
  TextInput,
} from "@mantine/core";
import { useForm } from "@mantine/form";

import type { components } from "../api/schema";
import { trimDecimal } from "../format";
import { ModelPatternsInput } from "./ModelPatternsInput";

interface KeyFormValues {
  name: string;
  provider_id: string;
  allowed_models: string[];
  rpm_limit: number | string;
  max_concurrency: number | string;
  daily_request_limit: number | string;
  daily_cost_limit: string;
  monthly_cost_limit: string;
  max_request_seconds: number | string;
  expires_at: string;
}

interface KeyFormBaseProps {
  submitting?: boolean;
  errorMessage?: string | null;
  disabled?: boolean;
  submitLabel?: string;
  onCancel?: () => void;
}

type KeyFormProps =
  | (KeyFormBaseProps & {
      mode: "create";
      providers: components["schemas"]["ProviderOut"][];
      /** Preselected provider, e.g. from the Traffic Flow "Create key" deep link. */
      defaultProviderId?: string | null;
      onSubmit: (body: components["schemas"]["KeyCreate"]) => void;
    })
  | (KeyFormBaseProps & {
      mode: "edit";
      initialKey: components["schemas"]["KeyOut"];
      onSubmit: (body: components["schemas"]["KeyUpdate"]) => void;
    });

const NAME_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;
const MONEY_PATTERN = /^\d{1,12}(?:\.\d{1,6})?$/;

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function toLocalDateTimeInput(value: string | null): string {
  if (value === null) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function toInitialValues(props: KeyFormProps): KeyFormValues {
  if (props.mode === "create") {
    return {
      name: "",
      provider_id:
        props.defaultProviderId && props.providers.some((p) => p.id === props.defaultProviderId)
          ? props.defaultProviderId
          : "",
      allowed_models: [],
      rpm_limit: "",
      max_concurrency: "",
      daily_request_limit: "",
      daily_cost_limit: "",
      monthly_cost_limit: "",
      max_request_seconds: "",
      expires_at: "",
    };
  }
  const key = props.initialKey;
  return {
    name: key.name,
    provider_id: key.provider_id,
    allowed_models: [...key.allowed_models],
    rpm_limit: key.rpm_limit ?? "",
    max_concurrency: key.max_concurrency ?? "",
    daily_request_limit: key.daily_request_limit ?? "",
    daily_cost_limit: trimDecimal(key.daily_cost_limit ?? ""),
    monthly_cost_limit: trimDecimal(key.monthly_cost_limit ?? ""),
    max_request_seconds: key.max_request_seconds ?? "",
    expires_at: toLocalDateTimeInput(key.expires_at),
  };
}

function validatePositiveInteger(value: number | string): string | null {
  if (value === "") {
    return null;
  }
  if (typeof value !== "number" || !Number.isInteger(value) || value <= 0) {
    return "Must be a positive integer.";
  }
  return null;
}

function validateMoney(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return null;
  }
  if (!MONEY_PATTERN.test(trimmed)) {
    return "Enter a non-negative amount with at most 6 decimals.";
  }
  return null;
}

function validateExpiresAt(value: string, requireFuture: boolean): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return null;
  }
  const date = new Date(trimmed);
  if (Number.isNaN(date.getTime())) {
    return "Enter a valid date and time.";
  }
  if (requireFuture && date.getTime() <= Date.now()) {
    return "Expiration must be in the future.";
  }
  return null;
}

function optionalInteger(value: number | string): number | null {
  if (value === "") {
    return null;
  }
  return typeof value === "number" ? value : Number(value);
}

function optionalMoney(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}

function optionalExpiresAt(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === "" ? null : new Date(trimmed).toISOString();
}

export function KeyForm(props: KeyFormProps) {
  const { submitting = false, errorMessage, disabled = false, submitLabel, onCancel } = props;
  const isCreate = props.mode === "create";

  const form = useForm<KeyFormValues>({
    initialValues: toInitialValues(props),
    validate: {
      name: (value) =>
        NAME_PATTERN.test(value.trim())
          ? null
          : "Use lowercase letters, digits and hyphens, starting with a letter or digit (max 64).",
      provider_id: (value) =>
        isCreate && value === "" ? "Select a provider." : null,
      allowed_models: (value) => {
        if (value.length > 50) {
          return "At most 50 model patterns are allowed.";
        }
        if (value.some((pattern) => pattern.length < 1 || pattern.length > 128)) {
          return "Each model pattern must be 1–128 characters.";
        }
        return null;
      },
      rpm_limit: validatePositiveInteger,
      max_concurrency: validatePositiveInteger,
      daily_request_limit: validatePositiveInteger,
      daily_cost_limit: validateMoney,
      monthly_cost_limit: validateMoney,
      max_request_seconds: validatePositiveInteger,
      expires_at: (value) => validateExpiresAt(value, isCreate),
    },
  });

  const handleSubmit = form.onSubmit((values) => {
    const shared = {
      name: values.name.trim(),
      allowed_models: values.allowed_models,
      rpm_limit: optionalInteger(values.rpm_limit),
      max_concurrency: optionalInteger(values.max_concurrency),
      daily_request_limit: optionalInteger(values.daily_request_limit),
      daily_cost_limit: optionalMoney(values.daily_cost_limit),
      monthly_cost_limit: optionalMoney(values.monthly_cost_limit),
      max_request_seconds: optionalInteger(values.max_request_seconds),
      expires_at: optionalExpiresAt(values.expires_at),
    };

    if (props.mode === "create") {
      props.onSubmit({ ...shared, provider_id: values.provider_id });
    } else {
      props.onSubmit(shared);
    }
  });

  return (
    <form onSubmit={handleSubmit}>
      <Stack>
        {errorMessage !== null && errorMessage !== undefined && (
          <Alert color="ember">{errorMessage}</Alert>
        )}
        <TextInput
          label="Name"
          placeholder="hermes-agent"
          required
          maxLength={64}
          disabled={disabled}
          {...form.getInputProps("name")}
        />
        {props.mode === "create" ? (
          <Select
            label="Provider"
            placeholder="Select a provider"
            data={props.providers.map((provider) => ({
              value: provider.id,
              label: `${provider.name} (${provider.kind})`,
            }))}
            searchable
            required
            disabled={disabled}
            {...form.getInputProps("provider_id")}
          />
        ) : null /* Editing: the provider binding is immutable and linked in the page header. */}
        <ModelPatternsInput
          value={form.values.allowed_models}
          onChange={(patterns) => form.setFieldValue("allowed_models", patterns)}
          error={form.errors.allowed_models}
          disabled={disabled}
        />
        <Fieldset legend="Limits" variant="filled" bg="transparent">
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <NumberInput
              label="Requests per minute"
              placeholder="No limit"
              min={1}
              step={1}
              allowDecimal={false}
              allowNegative={false}
              disabled={disabled}
              value={form.values.rpm_limit}
              onChange={(value) => form.setFieldValue("rpm_limit", value)}
              error={form.errors.rpm_limit}
            />
            <NumberInput
              label="Max concurrency"
              placeholder="No limit"
              min={1}
              step={1}
              allowDecimal={false}
              allowNegative={false}
              disabled={disabled}
              value={form.values.max_concurrency}
              onChange={(value) => form.setFieldValue("max_concurrency", value)}
              error={form.errors.max_concurrency}
            />
            <NumberInput
              label="Daily request limit"
              placeholder="No limit"
              min={1}
              step={1}
              allowDecimal={false}
              allowNegative={false}
              disabled={disabled}
              value={form.values.daily_request_limit}
              onChange={(value) => form.setFieldValue("daily_request_limit", value)}
              error={form.errors.daily_request_limit}
            />
            <NumberInput
              label="Max request seconds"
              placeholder="Use global setting"
              min={1}
              step={1}
              allowDecimal={false}
              allowNegative={false}
              disabled={disabled}
              value={form.values.max_request_seconds}
              onChange={(value) => form.setFieldValue("max_request_seconds", value)}
              error={form.errors.max_request_seconds}
            />
            <TextInput
              label="Daily cost limit (USD)"
              placeholder="No limit"
              inputMode="decimal"
              disabled={disabled}
              {...form.getInputProps("daily_cost_limit")}
            />
            <TextInput
              label="Monthly cost limit (USD)"
              placeholder="No limit"
              inputMode="decimal"
              disabled={disabled}
              {...form.getInputProps("monthly_cost_limit")}
            />
            <TextInput
              label="Expires at"
              type="datetime-local"
              step={1}
              description="Leave empty for no expiry."
              disabled={disabled}
              {...form.getInputProps("expires_at")}
            />
          </SimpleGrid>
        </Fieldset>
        <Group justify="flex-end">
          {onCancel !== undefined && (
            <Button variant="default" onClick={onCancel} disabled={submitting}>
              Cancel
            </Button>
          )}
          <Button
            type="submit"
            loading={submitting}
            disabled={disabled}
          >
            {submitLabel ?? (props.mode === "create" ? "Create key" : "Save changes")}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}
