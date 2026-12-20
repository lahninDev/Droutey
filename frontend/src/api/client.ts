import createClient from "openapi-fetch";

import type { paths } from "./schema";

export interface ApiErrorData {
  code: string;
  message: string;
  details?: unknown;
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetch?: (input: Request) => Promise<Response>;
  onUnauthorized?: () => void;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: unknown;

  constructor(status: number, data: ApiErrorData) {
    super(data.message);
    this.name = "ApiError";
    this.status = status;
    this.code = data.code;
    this.details = data.details;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function fallbackCode(status: number): string {
  switch (status) {
    case 400:
      return "invalid_request";
    case 401:
      return "unauthorized";
    case 403:
      return "forbidden";
    case 404:
      return "not_found";
    case 409:
      return "conflict";
    case 413:
      return "request_too_large";
    case 415:
      return "unsupported_media_type";
    case 422:
      return "validation_error";
    case 429:
      return "rate_limited";
    default:
      return status >= 500 ? "internal_error" : "http_error";
  }
}

function fallbackMessage(status: number): string {
  return status >= 500 ? "Server error." : `Request failed with status ${status}.`;
}

export function normalizeApiError(status: number, body: unknown): ApiErrorData {
  if (isRecord(body) && isRecord(body.error)) {
    const envelope = body.error;
    const code =
      typeof envelope.code === "string" && envelope.code !== "" ? envelope.code : fallbackCode(status);
    const message =
      typeof envelope.message === "string" && envelope.message !== ""
        ? envelope.message
        : fallbackMessage(status);
    return { code, message, details: envelope.details };
  }
  return { code: fallbackCode(status), message: fallbackMessage(status), details: undefined };
}

export function redirectToLogin(
  location: Pick<Location, "pathname" | "assign"> = window.location,
): void {
  if (location.pathname !== "/login") {
    location.assign("/login");
  }
}

export function createApiClient(options: ApiClientOptions = {}) {
  const transport = options.fetch ?? ((input: Request) => globalThis.fetch(input));
  const onUnauthorized = options.onUnauthorized ?? (() => redirectToLogin());
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "same-origin",
    fetch: transport,
  });

  client.use({
    async onResponse({ response }) {
      if (response.status === 401) {
        onUnauthorized();
      }
      if (!response.ok) {
        let body: unknown;
        try {
          const text = await response.clone().text();
          body = text === "" ? undefined : (JSON.parse(text) as unknown);
        } catch {
          body = undefined;
        }
        throw new ApiError(response.status, normalizeApiError(response.status, body));
      }
      return undefined;
    },
    onError({ error }) {
      if (error instanceof ApiError) {
        return error;
      }
      const message = error instanceof Error && error.message !== "" ? error.message : "Network error.";
      return new ApiError(0, { code: "network_error", message, details: undefined });
    },
  });

  return client;
}

export const api = createApiClient();
