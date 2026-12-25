import { describe, expect, it, vi } from "vitest";

import { ApiError, createApiClient, normalizeApiError, redirectToLogin } from "./client";

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("normalizeApiError", () => {
  it("normalizes the admin error envelope", () => {
    const details = [{ loc: ["body", "name"], msg: "Field required" }];
    expect(
      normalizeApiError(422, {
        error: { code: "validation_error", message: "Request validation failed.", details },
      }),
    ).toEqual({
      code: "validation_error",
      message: "Request validation failed.",
      details,
    });
  });

  it("falls back when the body is not a Droutey error envelope", () => {
    expect(normalizeApiError(502, "<html>bad gateway</html>")).toEqual({
      code: "internal_error",
      message: "Server error.",
      details: undefined,
    });
    expect(normalizeApiError(404, null)).toEqual({
      code: "not_found",
      message: "Request failed with status 404.",
      details: undefined,
    });
  });
});

describe("api client", () => {
  it("sends same-origin credentials and throws a normalized ApiError", async () => {
    let received: Request | undefined;
    const fetchMock = vi.fn(async (request: Request) => {
      received = request;
      return jsonResponse(
        { error: { code: "conflict", message: "Provider name is already in use." } },
        409,
      );
    });
    const client = createApiClient({ baseUrl: "http://testserver", fetch: fetchMock });

    const caught = await client.GET("/api/v1/providers").catch((error: unknown) => error);

    expect(caught).toBeInstanceOf(ApiError);
    expect(caught).toMatchObject({
      status: 409,
      code: "conflict",
      message: "Provider name is already in use.",
    });
    expect(received?.credentials).toBe("same-origin");
  });

  it("redirects to /login on a 401 response", async () => {
    const onUnauthorized = vi.fn();
    const client = createApiClient({
      baseUrl: "http://testserver",
      fetch: async () =>
        jsonResponse(
          { error: { code: "unauthorized", message: "Authentication required." } },
          401,
        ),
      onUnauthorized,
    });

    await expect(client.GET("/api/v1/settings")).rejects.toMatchObject({
      status: 401,
      code: "unauthorized",
      message: "Authentication required.",
    });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("normalizes network failures", async () => {
    const client = createApiClient({
      baseUrl: "http://testserver",
      fetch: async () => {
        throw new TypeError("Failed to fetch");
      },
    });

    await expect(client.GET("/api/v1/settings")).rejects.toMatchObject({
      status: 0,
      code: "network_error",
      message: "Failed to fetch",
    });
  });
});

describe("redirectToLogin", () => {
  it("redirects to /login unless already there", () => {
    const assign = vi.fn();
    redirectToLogin({ pathname: "/keys", assign });
    redirectToLogin({ pathname: "/login", assign });
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith("/login");
  });
});
