"""Model price admin routes (docs/API.md §3.6)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from droutey.admin.deps import AdminDep, SessionDep, admin_guard
from droutey.admin.schemas import PriceCreate, PriceOut, PriceUpdate, ResolvedPriceOut
from droutey.services import prices as prices_service

router = APIRouter(prefix="/api", tags=["admin-prices"], dependencies=[Depends(admin_guard)])


@router.get("/providers/{provider_id}/prices", response_model=list[PriceOut])
async def list_prices(provider_id: UUID, session: SessionDep, _: AdminDep) -> list[PriceOut]:
    prices = await prices_service.list_prices(session, provider_id)
    return [PriceOut.from_model(price) for price in prices]


@router.post("/providers/{provider_id}/prices", response_model=PriceOut, status_code=201)
async def create_price(provider_id: UUID, body: PriceCreate, session: SessionDep, _: AdminDep) -> PriceOut:
    price = await prices_service.create_price(
        session,
        provider_id,
        model_pattern=body.model_pattern,
        input_per_mtok=body.input_per_mtok,
        output_per_mtok=body.output_per_mtok,
        cache_read_per_mtok=body.cache_read_per_mtok,
        cache_write_per_mtok=body.cache_write_per_mtok,
    )
    await session.commit()
    return PriceOut.from_model(price)


@router.get("/providers/{provider_id}/prices/resolve", response_model=ResolvedPriceOut)
async def resolve_price(
    provider_id: UUID,
    session: SessionDep,
    _: AdminDep,
    model: Annotated[str, Query(min_length=1)],
) -> ResolvedPriceOut:
    price = await prices_service.resolve_provider_price(session, provider_id, model)
    return ResolvedPriceOut(
        model=model,
        price=PriceOut.from_model(price) if price is not None else None,
    )


@router.patch("/prices/{price_id}", response_model=PriceOut)
async def update_price(price_id: UUID, body: PriceUpdate, session: SessionDep, _: AdminDep) -> PriceOut:
    fields = body.model_fields_set
    price = await prices_service.update_price(
        session,
        price_id,
        model_pattern=body.model_pattern if "model_pattern" in fields else prices_service.UNSET,
        input_per_mtok=body.input_per_mtok if "input_per_mtok" in fields else prices_service.UNSET,
        output_per_mtok=body.output_per_mtok if "output_per_mtok" in fields else prices_service.UNSET,
        cache_read_per_mtok=(
            body.cache_read_per_mtok if "cache_read_per_mtok" in fields else prices_service.UNSET
        ),
        cache_write_per_mtok=(
            body.cache_write_per_mtok if "cache_write_per_mtok" in fields else prices_service.UNSET
        ),
    )
    await session.commit()
    return PriceOut.from_model(price)


@router.delete("/prices/{price_id}", status_code=204)
async def delete_price(price_id: UUID, session: SessionDep, _: AdminDep) -> Response:
    await prices_service.delete_price(session, price_id)
    await session.commit()
    return Response(status_code=204)
