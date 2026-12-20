import {
  Alert,
  Button,
  Group,
  PasswordInput,
  Select,
  Stack,
  Text,
  TextInput,
} from "@mantine/core";
import { useForm } from "@mantine/form";
import { useState } from "react";

import type { components } from "../api/schema";
import { trimDecimal } from "../format";

type ProviderKind = components["schemas"]["ProviderKind"];
type ProviderTemplate = components["schemas"]["ProviderTemplateOut"];

const NAME_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/;
const MONEY_PATTERN = /^\d+(\.\d{1,6})?$/;

const BASE_URL_HINTS: Record<ProviderKind, { placeholder: string; description: string }> = {
  openai: {
    placeholder: "https://api.openai.com/v1",
    description:
      "Include the version segment, e.g. https://api.openai.com/v1, https://openrouter.ai/api/v1 or https://api.deepseek.com/v1.",
  },
  anthropic: {
    placeholder: "https://api.anthropic.com",
    description:
      "Do not include /v1, e.g. https://api.anthropic.com or https://api.deepseek.com/anthropic.",
  },
};

const KIND_OPTIONS: { value: ProviderKind; label: string }[] = [
  { value: "openai", label: "OpenAI-compatible" },
  { value: "anthropic", label: "Anthropic-compatible" },
];

export interface ProviderFormInitialValues {
  name?: string;
  kind?: ProviderKind;
  base_url?: string;
  daily_cost_limit?: string | null;
  monthly_cost_limit?: string | null;
}

export interface ProviderFormSubmitValues {
  name: string;
  kind: ProviderKind;
  base_url: string;
  credential: string;
  daily_cost_limit: string | null;
  monthly_cost_limit: string | null;
}

interface ProviderFormProps {
  mode: "create" | "edit";
  initialValues?: ProviderFormInitialValues;
  templates?: ProviderTemplate[];
  templateNotice?: string | null;
  onSubmit: (values: ProviderFormSubmitValues) => void | Promise<void>;
  submitting?: boolean;
  submitLabel?: string;
  errorMessage?: string | null;
  onCancel?: () => void;
}

function validateName(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return "Name is required.";
  }
  if (!NAME_PATTERN.test(trimmed)) {
    return "Use lowercase letters, digits and hyphens, starting with a letter or digit (max 64 characters).";
  }
  return null;
}

function normalizeBaseUrl(value: string): string {
  return value.trim().replace(/\/+$/, "");
}

function validateBaseUrl(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return "Base URL is required.";
  }
  if (trimmed.length > 512) {
    return "Base URL must be at most 512 characters.";
  }
  const hasControlCharacter = Array.from(trimmed).some((character) => {
    const code = character.codePointAt(0) ?? 0;
    return code < 0x20 || code === 0x7f;
  });
  if (/\s/.test(trimmed) || hasControlCharacter) {
    return "Base URL must not contain whitespace or control characters.";
  }
  if (trimmed.includes("?") || trimmed.includes("#")) {
    return "Base URL must not contain a query or fragment.";
  }
  const normalized = normalizeBaseUrl(trimmed);
  if (!/^https?:\/\/[^/]/i.test(normalized)) {
    return "Enter a valid http or https URL.";
  }
  let parsed: URL;
  try {
    parsed = new URL(normalized);
  } catch {
    return "Enter a valid http or https URL.";
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "Base URL must use http or https.";
  }
  if (parsed.hostname === "") {
    return "Base URL must include a host.";
  }
  if (parsed.username !== "" || parsed.password !== "" || /^https?:\/\/[^/?#]*@/i.test(normalized)) {
    return "Base URL must not include user information.";
  }
  if (parsed.port === "0") {
    return "Port must be between 1 and 65535.";
  }
  return null;
}

function validateMoney(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === "") {
    return null;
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

export function ProviderForm({
  mode,
  initialValues,
  templates = [],
  templateNotice = null,
  onSubmit,
  submitting = false,
  submitLabel,
  errorMessage = null,
  onCancel,
}: ProviderFormProps) {
  const [selectedTemplateId, setSelectedTemplateId] = useState<string | null>(null);
  const form = useForm({
    initialValues: {
      name: initialValues?.name ?? "",
      kind: initialValues?.kind ?? ("openai" as ProviderKind),
      base_url: initialValues?.base_url ?? "",
      credential: "",
      daily_cost_limit: trimDecimal(initialValues?.daily_cost_limit ?? ""),
      monthly_cost_limit: trimDecimal(initialValues?.monthly_cost_limit ?? ""),
    },
    validate: {
      name: (value) => validateName(value),
      base_url: (value) => validateBaseUrl(value),
      credential: (value) => {
        if (mode !== "create") {
          return null;
        }
        if (value.length === 0) {
          return "Credential is required.";
        }
        if (value.length > 4096) {
          return "Credential must be at most 4096 characters.";
        }
        return null;
      },
      daily_cost_limit: (value) => validateMoney(value),
      monthly_cost_limit: (value) => validateMoney(value),
    },
  });

  const baseUrlHint = BASE_URL_HINTS[form.values.kind];

  const handleTemplateChange = (value: string | null) => {
    setSelectedTemplateId(value);
    if (value === null) {
      return;
    }
    const template = templates.find((item) => item.id === value);
    if (template === undefined) {
      return;
    }
    form.setFieldValue("name", template.id);
    form.setFieldValue("kind", template.kind);
    form.setFieldValue("base_url", template.base_url);
  };

  const handleSubmit = form.onSubmit((values) => {
    void onSubmit({
      name: values.name.trim(),
      kind: values.kind,
      base_url: normalizeBaseUrl(values.base_url),
      credential: values.credential,
      daily_cost_limit: toMoneyValue(values.daily_cost_limit),
      monthly_cost_limit: toMoneyValue(values.monthly_cost_limit),
    });
  });

  return (
    <form onSubmit={handleSubmit}>
      <Stack>
        {errorMessage !== null && <Alert color="ember">{errorMessage}</Alert>}
        {mode === "create" && templates.length > 0 && (
          <Stack gap={4}>
            <Select
              label="Start from provider template"
              placeholder="Choose a provider preset"
              data={templates.map((template) => ({
                value: template.id,
                label: `${template.name} (${template.kind})`,
              }))}
              value={selectedTemplateId}
              onChange={handleTemplateChange}
              searchable
              clearable
            />
            {templateNotice !== null && (
              <Text size="xs" c="dimmed">
                {templateNotice}
              </Text>
            )}
          </Stack>
        )}
        {/* Editing: the kind is immutable and already shown as a badge in the page header. */}
        {mode === "create" && (
          <Select
            label="Kind"
            description="Can't be changed later."
            data={KIND_OPTIONS}
            allowDeselect={false}
            {...form.getInputProps("kind")}
          />
        )}
        <TextInput
          label="Name"
          placeholder="openai-main"
          description="Lowercase letters, digits and hyphens (max 64 characters)."
          {...form.getInputProps("name")}
        />
        <TextInput
          label="Base URL"
          placeholder={baseUrlHint.placeholder}
          description={baseUrlHint.description}
          {...form.getInputProps("base_url")}
        />
        {mode === "create" && (
          <PasswordInput
            label="Credential"
            description="Stored encrypted; write-only and never displayed again."
            autoComplete="new-password"
            {...form.getInputProps("credential")}
          />
        )}
        <Group grow align="flex-start">
          <TextInput
            label="Daily cost limit (USD)"
            placeholder="Unlimited"
            description="Leave empty for no daily limit."
            {...form.getInputProps("daily_cost_limit")}
          />
          <TextInput
            label="Monthly cost limit (USD)"
            placeholder="Unlimited"
            description="Leave empty for no monthly limit."
            {...form.getInputProps("monthly_cost_limit")}
          />
        </Group>
        <Group justify="flex-end">
          {onCancel !== undefined && (
            <Button variant="default" onClick={onCancel} disabled={submitting}>
              Cancel
            </Button>
          )}
          <Button type="submit" loading={submitting}>
            {submitLabel ?? (mode === "create" ? "Create provider" : "Save changes")}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}
