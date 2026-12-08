"""Take-home pay for a gross salary. Implements TakeHomeCalculationsPort.

Checks the request against what is supported and against the inputs of the return, asks for the
deductions and subtracts them.
`service-gen sync` never overwrites this file.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from app.application.ports.deductions import DeductionsCalculator
from app.application.ports.take_home_inputs import InputsUnavailableError, TakeHomeInputsSource
from app.domain.errors import InvalidArgumentError
from app.domain.take_home import (
    SupportedJurisdiction,
    SupportedYear,
    TakeHomeResult,
    check_salary,
    find_jurisdiction,
)
from app.domain.take_home_inputs import Answer


class TakeHomeCalculationsService:
    def __init__(self, deductions: DeductionsCalculator, inputs: TakeHomeInputsSource) -> None:
        self._deductions = deductions
        self._inputs = inputs

    async def compute_take_home_calculation(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str | None,
        include_trace: bool,
        answers: Sequence[Answer],
    ) -> TakeHomeResult:
        check_salary(salary)
        jurisdiction, supported_year = _supported(jurisdiction_code, year)
        language = _language(jurisdiction, language_code)
        listed = await self._inputs.inputs(jurisdiction_code, year)
        if len(listed.required) != 1:
            # The salary has its own field and is the one required input; any other number of
            # required inputs is not a list this service can answer for.
            raise InputsUnavailableError(
                f"{jurisdiction_code} {year}: {len(listed.required)} required inputs listed"
            )
        checked = listed.check(answers)
        deductions = await self._deductions.calculate(
            jurisdiction_code,
            year,
            salary,
            language,
            include_trace,
            checked,
        )
        return TakeHomeResult.of(
            salary,
            deductions,
            supported_year.provisional,
            deductions.trace if include_trace else None,
        )


def _supported(jurisdiction_code: str, year: int) -> tuple[SupportedJurisdiction, SupportedYear]:
    """The supported jurisdiction and year; rejects an unsupported jurisdiction or year."""
    jurisdiction = find_jurisdiction(jurisdiction_code)
    if jurisdiction is None:
        raise InvalidArgumentError(
            "jurisdiction_code", f"jurisdiction_code {jurisdiction_code} is not supported yet"
        )
    supported = jurisdiction.year(year)
    if supported is None:
        raise InvalidArgumentError(
            "year", f"year {year} is not supported for {jurisdiction_code} yet"
        )
    return jurisdiction, supported


def _language(jurisdiction: SupportedJurisdiction, language_code: str | None) -> str:
    """The language asked for, or the default; rejects one the text cannot be written in."""
    if language_code is None:
        return jurisdiction.default_language
    if language_code not in jurisdiction.languages:
        raise InvalidArgumentError(
            "language_code",
            f"language_code {language_code} is not supported; use "
            + " or ".join(jurisdiction.languages),
        )
    return language_code
