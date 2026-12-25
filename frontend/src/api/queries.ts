import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";

import { api } from "./client";
import type { components } from "./schema";

// --- auth ---

export function useLoginMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["LoginRequest"]) => {
      await api.POST("/api/v1/auth/login", { body });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });
}

export function useLogoutMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await api.POST("/api/v1/auth/logout");
    },
    onSuccess: () => {
      queryClient.clear();
    },
  });
}

// --- settings ---

export function useSettingsQuery() {
  return useQuery({
    queryKey: ["settings"],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/settings");
      if (data === undefined) {
        throw new Error("Empty settings response.");
      }
      return data;
    },
    refetchInterval: 5000,
  });
}

// --- dashboard and activity (T-402) ---

type SettingsUpdate = components["schemas"]["SettingsUpdate"];
type UsagePeriod = components["schemas"]["UsagePeriod"];
type UsageRange = components["schemas"]["UsageRange"];
type Outcome = components["schemas"]["Outcome"];

export interface PollingOptions {
  refetchInterval?: number | false;
}

export interface RequestsFilters {
  key_id?: string;
  provider_id?: string;
  outcome?: Outcome;
  limit?: number;
}

export function useUpdateSettingsMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: SettingsUpdate) => {
      const { data } = await api.PATCH("/api/v1/settings", { body });
      if (data === undefined) {
        throw new Error("Empty settings response.");
      }
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["meta"] });
      // Suspending aborts in-flight requests: refresh the live views now rather than at the next poll.
      void queryClient.invalidateQueries({ queryKey: ["active-requests"] });
      void queryClient.invalidateQueries({ queryKey: ["requests"] });
    },
  });
}

export function useUsageSummaryQuery(period: UsagePeriod = "day", options: PollingOptions = {}) {
  return useQuery({
    queryKey: ["usage", period],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/usage/summary", { params: { query: { period } } });
      if (data === undefined) {
        throw new Error("Empty usage summary response.");
      }
      return data;
    },
    // Month totals change slowly and the query scans a month of request logs: poll it less often.
    refetchInterval: options.refetchInterval ?? (period === "month" ? 30_000 : 5000),
  });
}

export interface UsageTimeseriesFilters {
  key_id?: string;
  provider_id?: string;
}

export function useUsageTimeseriesQuery(range: UsageRange = "24h", filters: UsageTimeseriesFilters = {}) {
  const { key_id, provider_id } = filters;
  return useQuery({
    queryKey: ["usage", "timeseries", range, filters],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/usage/timeseries", {
        params: { query: { range, key_id, provider_id } },
      });
      if (data === undefined) {
        throw new Error("Empty usage time series response.");
      }
      return data;
    },
    refetchInterval: 30_000,
  });
}

export function useActiveRequestsQuery() {
  return useQuery({
    queryKey: ["active-requests"],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/active-requests");
      if (data === undefined) {
        throw new Error("Empty active requests response.");
      }
      return data;
    },
    refetchInterval: 2000,
  });
}

export function useRequestsQuery(filters: RequestsFilters = {}, options: PollingOptions = {}) {
  const { limit = 50, key_id, provider_id, outcome } = filters;
  return useInfiniteQuery({
    queryKey: ["requests", filters],
    queryFn: async ({ pageParam }) => {
      const { data } = await api.GET("/api/v1/requests", {
        params: {
          query: {
            limit,
            cursor: pageParam,
            key_id,
            provider_id,
            outcome,
          },
        },
      });
      if (data === undefined) {
        throw new Error("Empty requests response.");
      }
      return data;
    },
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    refetchInterval: options.refetchInterval ?? false,
  });
}

// --- settings: T-405 change password ---

export function useChangePasswordMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["PasswordChangeRequest"]) => {
      await api.POST("/api/v1/auth/password", { body });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

// --- settings: T-405 audit log ---

export function useAuditEventsQuery() {
  return useInfiniteQuery({
    queryKey: ["audit"],
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const { data } = await api.GET("/api/v1/audit-events", {
        params: pageParam === null ? {} : { query: { cursor: pageParam } },
      });
      if (data === undefined) {
        throw new Error("Empty audit events response.");
      }
      return data;
    },
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

// --- settings: T-405 meta ---

export function useMetaQuery() {
  return useQuery({
    queryKey: ["meta"],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/meta");
      if (data === undefined) {
        throw new Error("Empty meta response.");
      }
      return data;
    },
  });
}

// --- providers (T-403) ---

export function useProvidersQuery() {
  return useQuery({
    queryKey: ["providers"],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/providers");
      if (data === undefined) {
        throw new Error("Empty providers response.");
      }
      return data;
    },
  });
}

export function useProviderQuery(providerId: string) {
  return useQuery({
    queryKey: ["providers", providerId],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/providers/{provider_id}", {
        params: { path: { provider_id: providerId } },
      });
      if (data === undefined) {
        throw new Error("Empty provider response.");
      }
      return data;
    },
  });
}

export function useCreateProviderMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["ProviderCreate"]) => {
      const { data } = await api.POST("/api/v1/providers", { body });
      if (data === undefined) {
        throw new Error("Empty provider response.");
      }
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["providers"] });
    },
  });
}

export function useUpdateProviderMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      providerId,
      body,
    }: {
      providerId: string;
      body: components["schemas"]["ProviderUpdate"];
    }) => {
      const { data } = await api.PATCH("/api/v1/providers/{provider_id}", {
        params: { path: { provider_id: providerId } },
        body,
      });
      if (data === undefined) {
        throw new Error("Empty provider response.");
      }
      return data;
    },
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["providers"] });
      void queryClient.invalidateQueries({ queryKey: ["providers", variables.providerId] });
      void queryClient.invalidateQueries({ queryKey: ["active-requests"] });
    },
  });
}

export function useReplaceCredentialMutation() {
  const queryClient = useQueryClient();
  const credentialRef = useRef<string | null>(null);
  const mutation = useMutation({
    mutationFn: async (providerId: string) => {
      const credential = credentialRef.current;
      credentialRef.current = null;
      if (credential === null) {
        throw new Error("Credential is required.");
      }
      const { data } = await api.PUT("/api/v1/providers/{provider_id}/credential", {
        params: { path: { provider_id: providerId } },
        body: { credential },
      });
      if (data === undefined) {
        throw new Error("Empty provider response.");
      }
      return data;
    },
    onSuccess: (_data, providerId) => {
      void queryClient.invalidateQueries({ queryKey: ["providers"] });
      void queryClient.invalidateQueries({ queryKey: ["providers", providerId] });
    },
  });

  return {
    ...mutation,
    mutate: ({ providerId, credential }: { providerId: string; credential: string }) => {
      credentialRef.current = credential;
      mutation.mutate(providerId);
    },
    mutateAsync: async ({ providerId, credential }: { providerId: string; credential: string }) => {
      credentialRef.current = credential;
      return mutation.mutateAsync(providerId);
    },
  };
}

export function useTestProviderMutation() {
  return useMutation({
    mutationFn: async (providerId: string) => {
      const { data } = await api.POST("/api/v1/providers/{provider_id}/test", {
        params: { path: { provider_id: providerId } },
      });
      if (data === undefined) {
        throw new Error("Empty provider test response.");
      }
      return data;
    },
  });
}

// --- prices (T-403) ---

export function usePricesQuery(providerId: string) {
  return useQuery({
    queryKey: ["prices", providerId],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/providers/{provider_id}/prices", {
        params: { path: { provider_id: providerId } },
      });
      if (data === undefined) {
        throw new Error("Empty prices response.");
      }
      return data;
    },
  });
}

export function useCreatePriceMutation(providerId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: components["schemas"]["PriceCreate"]) => {
      const { data } = await api.POST("/api/v1/providers/{provider_id}/prices", {
        params: { path: { provider_id: providerId } },
        body,
      });
      if (data === undefined) {
        throw new Error("Empty price response.");
      }
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["prices", providerId] });
    },
  });
}

export function useUpdatePriceMutation(providerId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      priceId,
      body,
    }: {
      priceId: string;
      body: components["schemas"]["PriceUpdate"];
    }) => {
      const { data } = await api.PATCH("/api/v1/prices/{price_id}", {
        params: { path: { price_id: priceId } },
        body,
      });
      if (data === undefined) {
        throw new Error("Empty price response.");
      }
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["prices", providerId] });
    },
  });
}

export function useDeletePriceMutation(providerId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (priceId: string) => {
      await api.DELETE("/api/v1/prices/{price_id}", {
        params: { path: { price_id: priceId } },
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["prices", providerId] });
    },
  });
}

export function useResolvePriceQuery(providerId: string, model: string | null) {
  return useQuery({
    queryKey: ["prices", providerId, "resolve", model],
    queryFn: async () => {
      if (model === null) {
        throw new Error("Model is required.");
      }
      const { data } = await api.GET("/api/v1/providers/{provider_id}/prices/resolve", {
        params: { path: { provider_id: providerId }, query: { model } },
      });
      if (data === undefined) {
        throw new Error("Empty price resolution response.");
      }
      return data;
    },
    enabled: model !== null && model !== "",
  });
}

// --- keys (T-404) ---

export interface KeyFilters {
  provider_id?: string;
  status?: components["schemas"]["KeyStatus"];
  include_revoked?: boolean;
}

export interface KeyCreated {
  key: components["schemas"]["KeyOut"];
  secret: string;
}

export interface CreateKeyVariables {
  body: components["schemas"]["KeyCreate"];
  onCreated?: (created: KeyCreated) => void;
}

export interface UpdateKeyVariables {
  id: string;
  body: components["schemas"]["KeyUpdate"];
}

function invalidateKeyData(queryClient: ReturnType<typeof useQueryClient>): void {
  void queryClient.invalidateQueries({ queryKey: ["keys"] });
  void queryClient.invalidateQueries({ queryKey: ["usage"] });
  void queryClient.invalidateQueries({ queryKey: ["requests"] });
  void queryClient.invalidateQueries({ queryKey: ["active-requests"] });
}

export function useKeysQuery(filters: KeyFilters = {}) {
  return useQuery({
    queryKey: ["keys", filters],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/keys", {
        params: {
          query: {
            provider_id: filters.provider_id,
            status: filters.status,
            include_revoked: filters.include_revoked,
          },
        },
      });
      if (data === undefined) {
        throw new Error("Empty keys response.");
      }
      return data;
    },
  });
}

export function useKeyQuery(keyId: string) {
  return useQuery({
    queryKey: ["keys", keyId],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/keys/{key_id}", {
        params: { path: { key_id: keyId } },
      });
      if (data === undefined) {
        throw new Error("Empty key response.");
      }
      return data;
    },
    enabled: keyId !== "",
  });
}

export function useCreateKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ body, onCreated }: CreateKeyVariables) => {
      const { data } = await api.POST("/api/v1/keys", { body });
      if (data === undefined) {
        throw new Error("Empty key creation response.");
      }
      onCreated?.(data);
      return data.key;
    },
    onSuccess: () => {
      invalidateKeyData(queryClient);
    },
  });
}

export function useUpdateKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, body }: UpdateKeyVariables) => {
      const { data } = await api.PATCH("/api/v1/keys/{key_id}", {
        params: { path: { key_id: id } },
        body,
      });
      if (data === undefined) {
        throw new Error("Empty key update response.");
      }
      return data;
    },
    onSuccess: () => {
      invalidateKeyData(queryClient);
    },
  });
}

export function useRevokeKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (keyId: string) => {
      const { data } = await api.POST("/api/v1/keys/{key_id}/revoke", {
        params: { path: { key_id: keyId } },
      });
      if (data === undefined) {
        throw new Error("Empty key revoke response.");
      }
      return data;
    },
    onSuccess: () => {
      invalidateKeyData(queryClient);
    },
  });
}

/** Permanently delete one revoked key (DELETE /api/v1/keys/{id}, ADR-030). */
export function useDeleteKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (keyId: string) => {
      const { error } = await api.DELETE("/api/v1/keys/{key_id}", { params: { path: { key_id: keyId } } });
      if (error !== undefined) {
        throw new Error("Failed to delete key.");
      }
    },
    onSuccess: () => {
      invalidateKeyData(queryClient);
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

/** Permanently delete every revoked key (POST /api/v1/keys/purge-revoked). */
export function usePurgeRevokedKeysMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data } = await api.POST("/api/v1/keys/purge-revoked");
      if (data === undefined) {
        throw new Error("Empty purge response.");
      }
      return data;
    },
    onSuccess: () => {
      invalidateKeyData(queryClient);
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

// --- model templates ---

export function useTemplatesQuery() {
  return useQuery({
    queryKey: ["model-templates"],
    queryFn: async () => {
      const { data } = await api.GET("/api/v1/templates");
      if (data === undefined) {
        throw new Error("Empty templates response.");
      }
      return data;
    },
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export function useRefreshTemplatesMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const { data } = await api.POST("/api/v1/templates/refresh");
      if (data === undefined) {
        throw new Error("Empty templates response.");
      }
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["model-templates"], data);
    },
  });
}
