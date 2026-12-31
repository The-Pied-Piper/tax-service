"""Driven adapter: asks tax-engine's take-home service for the deductions of a salary.

The engine decides what a take-home answer is made of: its manifests say where the income tax, each
contribution and the two rates are read, and it sums them. This adapter only asks once (rates and
trace included when wanted) and maps the answer into the domain: the total deductions, the income
tax, the unit the money is in, the trace with the unit of each line, the two rates, each with
its own unit, and the savings and the two benefit lists as the engine declares them. A
jurisdiction whose engine declares no rates makes the deductions unavailable here, since the API
cannot answer without them yet. The engine is synchronous, so it runs on a worker thread here; the
application only sees an async port. Everything the engine raises is translated into the port's
own errors.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Protocol

from tax_engine import build_take_home
from tax_engine.application.models.take_home import Benefit as EngineBenefit
from tax_engine.application.models.take_home import FormTrace as EngineFormTrace
from tax_engine.application.models.take_home import Rate as EngineRate
from tax_engine.application.models.take_home import TakeHomeResult as EngineResult
from tax_engine.application.models.take_home import TraceEntry as EngineTraceEntry
from tax_engine.application.models.take_home import UnitDescription
from tax_engine.application.models.take_home_request import TakeHomeRequest
from tax_engine.domain.errors import (
    CapabilityContractError,
    InputBelowBoundError,
    InvalidCompositionError,
)
from tax_engine.domain.errors import DomainError as EngineError
from tax_engine.domain.errors import ValidationError as EngineValidationError
from tax_engine.domain.jurisdiction_code import JurisdictionCode

from app.application.ports.deductions import DeductionsUnavailableError
from app.domain.errors import InvalidArgumentError
from app.domain.take_home import CENTS, Benefit, Deductions, FormTrace, Rate, TraceEntry, Unit
from app.domain.take_home_inputs import AnswerValue

ENGLISH = "en"


class TakeHome(Protocol):
    """The part of tax-engine's take-home service this adapter uses."""

    def compute(self, request: TakeHomeRequest) -> EngineResult: ...


def present(text: str | None) -> str | None:
    """The text, or None when there is none (the engine may give nothing or an empty string)."""
    return text or None


def unit_of(unit: UnitDescription) -> Unit:
    """The domain unit for the engine's unit description."""
    return Unit(
        name=unit.name,
        placement=unit.placement,
        singular=unit.singular,
        plural=unit.plural,
        spaced=unit.spaced,
        as_percentage=unit.as_percentage,
    )


def _rate(rate: EngineRate | None, who: str, which: str) -> Rate:
    """The domain rate; one the engine does not declare makes the deductions unavailable."""
    if rate is None:
        raise DeductionsUnavailableError(f"{who}: the engine declares no {which} rate")
    return Rate(rate.value, unit_of(rate.unit))


def _benefit(benefit: EngineBenefit) -> Benefit:
    """One benefit part, with the unit of its amount; no reference when the form prints none."""
    return Benefit(
        title=benefit.title,
        reference=present(benefit.reference),
        amount=benefit.amount,
        unit=unit_of(benefit.unit),
    )


def _saving(benefit: EngineBenefit) -> Benefit:
    """One savings part, written to the cent like the money figures of the answer."""
    return replace(_benefit(benefit), amount=benefit.amount.quantize(CENTS))


def _entry(entry: EngineTraceEntry) -> TraceEntry:
    """One trace line, with the unit of its figure; what the engine does not title is absent."""
    return TraceEntry(
        label=entry.label,
        name=present(entry.name),
        reference=present(entry.reference),
        amount=entry.amount,
        text=entry.text,
        unit=None if entry.unit is None else unit_of(entry.unit),
    )


def _form(trace: EngineFormTrace) -> FormTrace:
    """The trace of one form, with its lines in order."""
    return FormTrace(
        form=trace.form,
        name=present(trace.name),
        lines=tuple(_entry(line) for line in trace.lines),
    )


class TaxEngineDeductions:
    """Implements DeductionsCalculator with tax-engine; only English text is available."""

    def __init__(self, engine: TakeHome | None = None) -> None:
        self._engine = build_take_home() if engine is None else engine

    async def calculate(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str,
        with_trace: bool,
        answers: Mapping[str, AnswerValue],
    ) -> Deductions:
        who = f"{jurisdiction_code} {year}"
        if language_code != ENGLISH:
            raise DeductionsUnavailableError(f"{who}: no trace text in {language_code}")
        try:
            return await asyncio.to_thread(
                self._calculate, jurisdiction_code, year, salary, with_trace, answers
            )
        except (
            InvalidCompositionError,
            EngineValidationError,
            InputBelowBoundError,
            CapabilityContractError,
            InvalidOperation,
        ) as exc:
            # Until the engine lists limits (tax-engine #2234) it is the authority on what an answer
            # may be: its refusal of the answers is the caller's. It words these with the value it
            # was given, so neither its text nor its cause may leave.
            if not answers:
                raise DeductionsUnavailableError(f"{who}: {type(exc).__name__}") from None
            raise InvalidArgumentError("answers", "the answers are not accepted") from None
        except (EngineError, ArithmeticError, KeyError, TypeError, ValueError) as exc:
            raise DeductionsUnavailableError(f"{who}: {type(exc).__name__}") from None

    def _calculate(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        with_trace: bool,
        answers: Mapping[str, AnswerValue],
    ) -> Deductions:
        who = f"{jurisdiction_code} {year}"
        result = self._engine.compute(
            TakeHomeRequest(
                JurisdictionCode(jurisdiction_code),
                year,
                salary,
                include_rates=True,
                include_trace=with_trace,
                inputs=answers,
            )
        )
        return Deductions(
            total_deductions=result.total_deductions,
            income_tax=result.income_tax,
            total_savings=result.total_savings.quantize(CENTS),
            trace=tuple(_form(t) for t in result.trace or ()),
            unit=unit_of(result.unit),
            average_income_tax_rate=_rate(result.average_tax_rate, who, "average"),
            marginal_income_tax_rate=_rate(result.marginal_tax_rate, who, "marginal"),
            savings=tuple(_saving(b) for b in result.savings),
            return_benefits=tuple(_benefit(b) for b in result.return_benefits),
            other_benefits=tuple(_benefit(b) for b in result.other_benefits),
        )
