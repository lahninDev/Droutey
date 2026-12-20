import { TagsInput } from "@mantine/core";
import { useState } from "react";
import type { ReactNode } from "react";

const MAX_MODEL_PATTERNS = 50;
const MAX_MODEL_PATTERN_LENGTH = 128;

export interface ModelPatternsInputProps {
  value: string[];
  onChange: (patterns: string[]) => void;
  error?: ReactNode;
  disabled?: boolean;
}

export function ModelPatternsInput({
  value,
  onChange,
  error,
  disabled = false,
}: ModelPatternsInputProps) {
  const [localError, setLocalError] = useState<string | null>(null);

  const handleChange = (next: string[]) => {
    if (next.length > MAX_MODEL_PATTERNS) {
      setLocalError(`At most ${MAX_MODEL_PATTERNS} model patterns are allowed.`);
      return;
    }
    if (next.some((pattern) => pattern.length < 1 || pattern.length > MAX_MODEL_PATTERN_LENGTH)) {
      setLocalError(`Each model pattern must be 1–${MAX_MODEL_PATTERN_LENGTH} characters.`);
      return;
    }
    setLocalError(null);
    onChange(next);
  };

  return (
    <TagsInput
      label="Allowed models"
      description="Leave empty to allow all models. Supports glob patterns such as claude-sonnet-*."
      placeholder="Type a model pattern and press Enter"
      value={value}
      onChange={handleChange}
      maxTags={MAX_MODEL_PATTERNS}
      clearable
      error={localError ?? error ?? undefined}
      disabled={disabled}
      styles={{ pill: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: "var(--mantine-font-size-xs)" } }}
    />
  );
}
