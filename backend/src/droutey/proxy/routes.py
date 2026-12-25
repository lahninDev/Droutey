"""The single proxy route: authn/authz, limits, registry, forwarding and usage (ARCHITECTURE §4, §7)."""

import fnmatch
import functools
import json
import logging
import uuid
from dataclasses import replace
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from droutey import clock
from droutey.config import Settings
from droutey.db.models import Provider
from droutey.db.models import ProviderKind as ModelProviderKind
from droutey.db.queries.auth import ProviderRow
from droutey.errors import DrouteyError, ErrorCode
from droutey.providers.base import ProviderAdapter, ProviderKind
from droutey.providers.registry import get_adapter
from droutey.proxy.accounting import Outcome, UsageRecorder
from droutey.proxy.authz import AuthContext, authorize, extract_key, load_auth_row
from droutey.proxy.body import read_limited_body
from droutey.proxy.forwarder import (
    ManagedStreamingResponse,
    RequestScope,
    abort_message,
    forward_non_stream,
    forward_stream,
)
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter, check_budgets
from droutey.proxy.registry import ActiveRequest, ActiveRequestRegistry
from droutey.proxy.responses import droutey_error_response
from droutey.security.crypto import CredentialCipher, CredentialDecryptionError
from droutey.security.keys import hash_secret

logger = logging.getLogger(__name__)

router = APIRouter(tags=["proxy"])


def _parse_json_object(raw: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    # RecursionError: deeply nested JSON (CPython's decoder recurses); treat as a malformed body (400),
    # not an unhandled 500. ValueError covers JSONDecodeError and bad UTF-8; TypeError covers non-bytes.
    except (ValueError, TypeError, RecursionError):
        raise DrouteyError(ErrorCode.INVALID_REQUEST, "Request body must be a JSON object.") from None
    if not isinstance(parsed, dict):
        raise DrouteyError(ErrorCode.INVALID_REQUEST, "Request body must be a JSON object.")
    return parsed


def _provider_kind(provider: ProviderRow | Provider) -> ProviderKind:
    kind = provider.kind
    value = kind.value if isinstance(kind, ModelProviderKind) else str(kind)
    if value == "openai":
        return "openai"
    if value == "anthropic":
        return "anthropic"
    raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.")


def _effective_timeout_seconds(settings: Settings, ctx: AuthContext) -> float:
    key_limit = ctx.limits.max_request_seconds
    if key_limit is None:
        return float(settings.max_request_seconds)
    return float(min(key_limit, settings.max_request_seconds))


def _outcome_for_error_code(code: ErrorCode) -> Outcome:
    if code in (ErrorCode.INTERNAL_ERROR, ErrorCode.SERVICE_UNAVAILABLE):
        return Outcome.INTERNAL_ERROR
    return Outcome.REJECTED


@functools.lru_cache(maxsize=1)
def _cipher(encryption_key: str) -> CredentialCipher:
    """Reuse the Fernet object; credentials are still decrypted per request and never cached."""
    return CredentialCipher(encryption_key)


def _is_model_allowed(patterns: tuple[str, ...], model: str) -> bool:
    return any(fnmatch.fnmatchcase(model, pattern) for pattern in patterns)


@router.api_route("/v1/{path:path}", methods=["GET", "POST"], include_in_schema=False)
async def proxy(path: str, request: Request) -> Response:
    settings: Settings = request.app.state.settings
    registry: ActiveRequestRegistry = request.app.state.registry
    rate_limiter: RateLimiter = request.app.state.rate_limiter
    concurrency_limiter: ConcurrencyLimiter = request.app.state.concurrency_limiter
    recorder: UsageRecorder = request.app.state.usage_recorder
    client: httpx.AsyncClient = request.app.state.http_client
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory

    request_id = uuid.uuid4()
    client_ip = request.client.host if request.client is not None else None
    scope = RequestScope(
        request_id=request_id,
        client_ip=client_ip,
        registry=registry,
        concurrency_limiter=concurrency_limiter,
        recorder=recorder,
    )
    full_path = "/v1/" + path
    method = request.method
    renderer: ProviderAdapter | str = full_path
    adapter: ProviderAdapter | None = None
    managed_response: ManagedStreamingResponse | None = None

    try:
        try:
            raw_body = await read_limited_body(request, settings.max_request_bytes)
            if method == "POST":
                body: dict[str, Any] | None = _parse_json_object(raw_body)
            else:
                body = None
                raw_body = b""

            ctx: AuthContext | None = None
            async with session_factory() as session:
                raw_key = extract_key(request.headers)
                abort_mark = registry.abort_mark()
                row = await load_auth_row(session, hash_secret(raw_key))
                if row is None:
                    raise DrouteyError(ErrorCode.INVALID_API_KEY, "Invalid API key.")
                adapter = get_adapter(_provider_kind(row.provider))
                renderer = adapter
                scope.local_key_id = row.key.id
                scope.provider_id = row.provider.id
                endpoint_hint = adapter.resolve_endpoint(method, full_path)
                if endpoint_hint is not None:
                    scope.endpoint = endpoint_hint.name
                    scope.billable = endpoint_hint.billable
                raw_model = body.get("model") if body is not None else None
                if isinstance(raw_model, str) and raw_model:
                    scope.model = raw_model
                ctx = authorize(row, method, full_path, body, adapter, clock.utcnow())
                cipher = _cipher(settings.encryption_key.get_secret_value())
                try:
                    credential = cipher.decrypt(row.provider.credential_ciphertext)
                except CredentialDecryptionError:
                    logger.error("credential decryption failed for provider %s", row.provider.id)
                    raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.") from None
                ctx = replace(ctx, credential=credential)
                scope.apply_context(ctx)
                await check_budgets(session, ctx, clock.utcnow(), pending=recorder.pending)
                # No await between the budget check and this reservation (ADR-032).
                if ctx.endpoint.billable:
                    recorder.pending.reserve(request_id, ctx.key_id, ctx.provider_id, scope.started_at)

            if adapter is None or ctx is None:
                raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.")
            ctx_ready = ctx
            adapter_ready = adapter

            # An admin stop may have committed since the authorization read. No await from here to register().
            stopped = registry.aborted_since(abort_mark, ctx_ready.key_id, ctx_ready.provider_id)
            if stopped is not None:
                raise DrouteyError(stopped, abort_message(stopped))

            retry_after = rate_limiter.check_and_record(
                ctx_ready.key_id, ctx_ready.limits.rpm_limit, clock.monotonic()
            )
            if retry_after is not None:
                raise DrouteyError(ErrorCode.RATE_LIMITED, "Rate limit exceeded.", retry_after=retry_after)
            if not concurrency_limiter.try_acquire(ctx_ready.key_id, ctx_ready.limits.max_concurrency):
                raise DrouteyError(
                    ErrorCode.CONCURRENCY_LIMITED,
                    "Too many concurrent requests for this key.",
                    retry_after=1,
                )
            scope.mark_concurrency_acquired(ctx_ready.key_id)

            entry = ActiveRequest(
                request_id=request_id,
                key_id=ctx_ready.key_id,
                provider_id=ctx_ready.provider_id,
                started_at=scope.started_at,
                model=ctx_ready.model,
                stream=ctx_ready.stream,
            )
            registry.register(entry)
            scope.forwarded = True

            prepared = adapter_ready.prepare_request(ctx_ready.endpoint, body, raw_body)
            upstream_url = adapter_ready.upstream_url(
                ctx_ready.provider_base_url, ctx_ready.endpoint, request.url.query
            )
            upstream_headers = adapter_ready.upstream_headers(ctx_ready.credential, request.headers)
            upstream_request = httpx.Request(
                ctx_ready.endpoint.method,
                upstream_url,
                headers=upstream_headers,
                content=prepared.content if ctx_ready.endpoint.method == "POST" else None,
            )
            timeout_seconds = _effective_timeout_seconds(settings, ctx_ready)
            response: Response
            if ctx_ready.stream:
                deadline = clock.monotonic() + timeout_seconds
                opened = await forward_stream(
                    client,
                    upstream_request,
                    entry=entry,
                    deadline=deadline,
                )
                if opened.response is not None:
                    observer = adapter_ready.stream_observer(ctx_ready.endpoint, prepared)
                    managed = ManagedStreamingResponse(
                        upstream=opened.response,
                        scope=scope,
                        adapter=adapter_ready,
                        observer=observer,
                        entry=entry,
                        deadline=deadline,
                    )
                    managed.headers["x-droutey-request-id"] = str(request_id)
                    managed_response = managed
                    return managed
                if opened.result is None:
                    raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.")
                result = opened.result
            else:
                result = await forward_non_stream(
                    client,
                    upstream_request,
                    entry=entry,
                    timeout_seconds=timeout_seconds,
                )

            scope.outcome = result.outcome
            scope.http_status = result.status_code
            scope.upstream_status = result.upstream_status
            if result.error_code is not None:
                scope.error_code = result.error_code.value
                response = droutey_error_response(
                    adapter_ready,
                    result.error_code,
                    result.error_message if result.error_message is not None else result.error_code.value,
                    result.retry_after,
                )
            else:
                response_body = result.body
                if result.outcome is Outcome.SUCCESS:
                    scope.usage = adapter_ready.usage_from_body(ctx_ready.endpoint, response_body)
                    if ctx_ready.endpoint.is_model_list and ctx_ready.allowed_models:
                        allowed = ctx_ready.allowed_models
                        response_body = adapter_ready.filter_model_list(
                            response_body,
                            lambda model: _is_model_allowed(allowed, model),
                        )
                response = Response(
                    content=response_body,
                    status_code=result.status_code,
                    headers=result.headers,
                )
            response.headers["x-droutey-request-id"] = str(request_id)
            return response
        except DrouteyError as exc:
            scope.outcome = _outcome_for_error_code(exc.code)
            scope.error_code = exc.code.value
            scope.http_status = exc.status
            response = droutey_error_response(renderer, exc.code, exc.message, exc.retry_after)
            response.headers["x-droutey-request-id"] = str(request_id)
            return response
        except Exception:
            logger.exception(
                "unhandled proxy error",
                extra={"request_id": str(request_id), "path": full_path},
            )
            scope.outcome = Outcome.INTERNAL_ERROR
            scope.error_code = ErrorCode.INTERNAL_ERROR.value
            scope.http_status = 500
            response = droutey_error_response(renderer, ErrorCode.INTERNAL_ERROR, "Internal error.")
            response.headers["x-droutey-request-id"] = str(request_id)
            return response
    finally:
        if managed_response is None:
            await scope.close()
