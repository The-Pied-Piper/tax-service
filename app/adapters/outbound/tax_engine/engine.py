"""Driven adapter: asks tax-engine's take-home service for the deductions of a salary.

The engine decides what a take-home answer is made of: its manifests say where the income tax, each
contribution and the two rates are read, and it sums them. This adapter only asks once (rates and
trace included when wanted) and maps the answer into the domain: the total deductions, the income
tax, the unit the money is in, the trace with the unit of each line, and the two rates, each with
its own unit. A jurisdiction whose engine declares no rates makes the deductions unavailable here,
since the API cannot answer without them yet. The engine is synchronous, so it runs on a worker
thread here; the application only sees an async port. Everything the engine raises is translated
into the port's own errors.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Protocol

from tax_engine import build_take_home
from tax_engine.application.models.take_home import FormTrace as EngineFormTrace
from tax_engine.application.models.take_home import Rate as EngineRate
from tax_engine.application.models.take_home import TakeHomeResult as EngineResult
from tax_engine.application.models.take_home import TraceEntry as EngineTraceEntry
from tax_engine.application.models.take_home import UnitDescription
from tax_engine.application.models.take_home_request import TakeHomeRequest
from tax_engine.domain.errors import DomainError as EngineError
from tax_engine.domain.errors import InvalidCompositionError
from tax_engine.domain.jurisdiction_code import JurisdictionCode

from app.application.ports.deductions import DeductionsUnavailableError
from app.domain.errors import InvalidArgumentError
from app.domain.take_home import Answers, Deductions, FormTrace, Rate, TraceEntry, Unit

ENGLISH = "en"

# The engine inputs each answer sets. One days answer sets both lines of the northern residents
# deduction. Months of rent are a line of each province's own credit form, so they are named by
# jurisdiction; any other jurisdiction is sent the first, which its return does not have, so the
# engine refuses it. Manitoba's lines take their counts as numbers of the same kind as the dollars.
BIRTH_YEAR = "ca/birth_year"
MONTHS_RENT_PAID = {
    "CA-BC": "ca-bc/bc479_renters_months_line_37",
    "CA-MB": "ca-mb/mb479_months_rented_line_37",
}
DAYS_LIVED_IN_TERRITORY = ("ca/t2222_line_1_days", "ca/t2222_line_2_days")
RENT_PAID = "ca-mb/mb479_rent_paid_line_30"
SCHOOL_TAXES_PAID = "ca-mb/mb479_school_taxes_line_20"
HOMEOWNER_CREDIT_ADVANCE = "ca-mb/mb479_homeowners_advance_line_21"
DAYS_AT_ADDRESS = "ca-mb/mb479_days_at_address_line_24"


class TakeHome(Protocol):
    """The part of tax-engine's take-home service this adapter uses."""

    def compute(self, request: TakeHomeRequest) -> EngineResult: ...


def _inputs(jurisdiction_code: str, answers: Answers) -> dict[str, int | Decimal]:
    """The engine inputs for the answers given; one not asked has no entry."""
    inputs: dict[str, int | Decimal] = {}
    if answers.birth_year is not None:
        inputs[BIRTH_YEAR] = answers.birth_year
    if answers.months_rent_paid is not None:
        name = MONTHS_RENT_PAID.get(jurisdiction_code, MONTHS_RENT_PAID["CA-BC"])
        inputs[name] = (
            Decimal(answers.months_rent_paid)
            if jurisdiction_code == "CA-MB"
            else answers.months_rent_paid
        )
    if answers.days_lived_in_territory is not None:
        for name in DAYS_LIVED_IN_TERRITORY:
            inputs[name] = answers.days_lived_in_territory
    if answers.rent_paid is not None:
        inputs[RENT_PAID] = answers.rent_paid
    if answers.school_taxes_paid is not None:
        inputs[SCHOOL_TAXES_PAID] = answers.school_taxes_paid
    if answers.homeowner_credit_advance is not None:
        inputs[HOMEOWNER_CREDIT_ADVANCE] = answers.homeowner_credit_advance
    if answers.days_at_address is not None:
        inputs[DAYS_AT_ADDRESS] = Decimal(answers.days_at_address)
    return inputs


ANSWER_FIELDS = (
    "birth_year",
    "months_rent_paid",
    "days_lived_in_territory",
    "rent_paid",
    "school_taxes_paid",
    "homeowner_credit_advance",
    "days_at_address",
)


def _only(answers: Answers, field: str) -> Answers:
    """The answers with just this one kept."""
    return Answers(**{field: getattr(answers, field)})


def _present(text: str | None) -> str | None:
    """The text, or None when there is none (the engine may give nothing or an empty string)."""
    return text or None


def _unit(unit: UnitDescription) -> Unit:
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
    return Rate(rate.value, _unit(rate.unit))


def _entry(entry: EngineTraceEntry) -> TraceEntry:
    """One trace line, with the unit of its figure; what the engine does not title is absent."""
    return TraceEntry(
        label=entry.label,
        name=_present(entry.name),
        reference=_present(entry.reference),
        amount=entry.amount,
        text=entry.text,
        unit=None if entry.unit is None else _unit(entry.unit),
    )


def _form(trace: EngineFormTrace) -> FormTrace:
    """The trace of one form, with its lines in order."""
    return FormTrace(
        form=trace.form,
        name=_present(trace.name),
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
        answers: Answers,
    ) -> Deductions:
        who = f"{jurisdiction_code} {year}"
        if language_code != ENGLISH:
            raise DeductionsUnavailableError(f"{who}: no trace text in {language_code}")
        try:
            return await asyncio.to_thread(
                self._calculate, jurisdiction_code, year, salary, with_trace, answers
            )
        except InvalidCompositionError as exc:
            field = await asyncio.to_thread(
                self._refused_field, jurisdiction_code, year, salary, answers
            )
            if field is None:
                raise DeductionsUnavailableError(f"{who}: {type(exc).__name__}") from exc
            raise InvalidArgumentError(
                field, f"{field} is not taken for {jurisdiction_code}"
            ) from exc
        except (EngineError, ArithmeticError, KeyError, TypeError, ValueError) as exc:
            raise DeductionsUnavailableError(f"{who}: {type(exc).__name__}") from exc

    def _refused_field(
        self, jurisdiction_code: str, year: int, salary: Decimal, answers: Answers
    ) -> str | None:
        """The first answer given that the engine refuses on its own, found by asking again with
        each alone, so nothing depends on how the engine words its refusal."""
        for field in ANSWER_FIELDS:
            if getattr(answers, field) is None:
                continue
            try:
                self._calculate(jurisdiction_code, year, salary, False, _only(answers, field))
            except InvalidCompositionError:
                return field
        return None

    def _calculate(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        with_trace: bool,
        answers: Answers,
    ) -> Deductions:
        who = f"{jurisdiction_code} {year}"
        result = self._engine.compute(
            TakeHomeRequest(
                JurisdictionCode(jurisdiction_code),
                year,
                salary,
                include_rates=True,
                include_trace=with_trace,
                inputs=_inputs(jurisdiction_code, answers),
            )
        )
        return Deductions(
            total_deductions=result.total_deductions,
            income_tax=result.income_tax,
            trace=tuple(_form(t) for t in result.trace or ()),
            unit=_unit(result.unit),
            average_income_tax_rate=_rate(result.average_tax_rate, who, "average"),
            marginal_income_tax_rate=_rate(result.marginal_tax_rate, who, "marginal"),
        )
