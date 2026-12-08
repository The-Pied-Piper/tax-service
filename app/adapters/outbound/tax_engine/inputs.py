"""Driven adapter: asks tax-engine's take-home service for the inputs of a return.

The engine lists every input the forms of the jurisdiction's return declare for the tax year, each
with the kind of value it takes and whether it is optional. This adapter maps that list into the
domain. The engine is synchronous, so it runs on a worker thread here; the application only sees an
async port. Everything the engine raises is translated into the port's own error.
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from tax_engine import build_take_home
from tax_engine.application.models.take_home_inputs import TakeHomeInput as EngineInput
from tax_engine.application.models.take_home_inputs import TakeHomeInputsResult as EngineInputs
from tax_engine.application.models.take_home_inputs_request import TakeHomeInputsRequest
from tax_engine.domain.errors import DomainError as EngineError
from tax_engine.domain.jurisdiction_code import JurisdictionCode

from app.adapters.outbound.tax_engine.engine import present, unit_of
from app.application.ports.take_home_inputs import InputsUnavailableError
from app.domain.take_home_inputs import TakeHomeInput, TakeHomeInputs


class TakeHomeInputsEngine(Protocol):
    """The part of tax-engine's take-home service this adapter uses."""

    def inputs(self, request: TakeHomeInputsRequest) -> EngineInputs: ...


def _input(engine_input: EngineInput) -> TakeHomeInput:
    """The domain input for the engine's; what the engine does not title is absent."""
    return TakeHomeInput(
        name=engine_input.name,
        title=present(engine_input.title),
        reference=present(engine_input.reference),
        kind=engine_input.kind,
        unit=None if engine_input.unit is None else unit_of(engine_input.unit),
        optional=engine_input.optional,
    )


class TaxEngineTakeHomeInputs:
    """Implements TakeHomeInputsSource with tax-engine."""

    def __init__(self, engine: TakeHomeInputsEngine | None = None) -> None:
        self._engine = build_take_home() if engine is None else engine

    async def inputs(self, jurisdiction_code: str, year: int) -> TakeHomeInputs:
        who = f"{jurisdiction_code} {year}"
        try:
            listed = await asyncio.to_thread(
                self._engine.inputs,
                TakeHomeInputsRequest(JurisdictionCode(jurisdiction_code), year),
            )
        except (EngineError, ArithmeticError, KeyError, TypeError, ValueError) as exc:
            raise InputsUnavailableError(f"{who}: {type(exc).__name__}") from None
        inputs = TakeHomeInputs(tuple(_input(i) for i in listed.inputs))
        if len(inputs.required) != 1:
            # The salary has its own field and is the one required input; any other number of
            # required inputs is not a list this service can answer for.
            raise InputsUnavailableError(f"{who}: {len(inputs.required)} required inputs listed")
        return inputs
