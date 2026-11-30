"""Composition root: builds services, wires them into request adapters, and creates the ASGI app.

This is the only place that knows about concrete implementations. Swap outbound
adapters (databases, clients) here, never inside the domain or application layers.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from connexion import AsyncApp
from connexion.middleware import MiddlewarePosition
from connexion.resolver import Resolver
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.middleware.cors import CORSMiddleware

from app.adapters.inbound import http_errors
from app.adapters.inbound.jurisdictions_adapter import JurisdictionsRequestAdapter
from app.adapters.inbound.status_adapter import StatusRequestAdapter
from app.adapters.inbound.take_home_calculations_adapter import TakeHomeCalculationsRequestAdapter
from app.adapters.outbound.db import create_engine
from app.adapters.outbound.tax_engine import TaxEngineDeductions
from app.application.services.jurisdictions_service import JurisdictionsService
from app.application.services.status_service import StatusService
from app.application.services.take_home_calculations_service import TakeHomeCalculationsService
from app.generated.handlers import Adapters, build_operations
from app.settings import Settings

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi" / "openapi.yml"

# The calculator used to live under /api/v1; every service on the shared address is now
# served at /<service>/v1 (here /tax/v1, the spec's own base path). The old prefix keeps
# answering for one release so the site can switch without a gap; delete this constant
# and the second add_api call below when it is removed.
LEGACY_BASE_PATH = "/api/v1"


def build_adapters(settings: Settings, engine: AsyncEngine) -> Adapters:
    """Construct outbound adapters -> services -> inbound request adapters.

    This service has no database-backed repositories yet: `engine` is unused and
    stays only because `create_app` and its test seam keep the template's shape.
    """
    # No readiness probes: this service has no external dependency to check. Name
    # them in `StatusService(probes=...)` when it gains one.
    return Adapters(
        jurisdictions=JurisdictionsRequestAdapter(JurisdictionsService()),
        status=StatusRequestAdapter(StatusService(probes=())),
        take_home_calculations=TakeHomeCalculationsRequestAdapter(
            TakeHomeCalculationsService(TaxEngineDeductions())
        ),
    )


def create_app(
    settings: Settings | None = None,
    build: Callable[[Settings, AsyncEngine], Adapters] = build_adapters,
) -> AsyncApp:
    """The ASGI app; `build` replaces the wiring of `build_adapters` (a test seam)."""
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level)
    engine = create_engine(settings)

    @asynccontextmanager
    async def lifespan(_: Any) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    operations = build_operations(build(settings, engine))
    app = AsyncApp(__name__, lifespan=lifespan)
    for base_path in (None, LEGACY_BASE_PATH):  # None: the spec's own base path, /tax/v1
        app.add_api(
            SPEC_PATH,
            base_path=base_path,
            resolver=Resolver(function_resolver=operations.__getitem__),
            pythonic_params=True,
            strict_validation=True,
            validate_responses=settings.validate_responses,
        )
    http_errors.register_error_handlers(app)
    if settings.cors_allowed_origins:
        # Browser access from the website's own origins only. Methods and headers match the
        # spec today (GET/POST, no header parameters); revisit them with any new operation
        # or auth. Credentials stay off, and no response header is exposed to page scripts.
        app.add_middleware(
            CORSMiddleware,
            position=MiddlewarePosition.BEFORE_EXCEPTION,
            allow_origins=settings.cors_allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )
    return app


app = create_app()
