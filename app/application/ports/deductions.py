"""Driven port: what a salary costs in contributions and tax in one jurisdiction and year."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from app.domain.take_home import Deductions
from app.domain.take_home_inputs import AnswerValue


class DeductionsUnavailableError(Exception):
    """The deductions could not be calculated."""


class DeductionsCalculator(Protocol):
    async def calculate(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str,
        with_trace: bool,
        answers: Mapping[str, AnswerValue],
    ) -> Deductions:
        """What `salary` pays in contributions and income tax, with the explaining trace (empty
        unless `with_trace`) and the average and marginal rates, from one calculation.

        Raises InvalidArgumentError naming `answers` when the calculation refuses them, and
        DeductionsUnavailableError when the language is unknown to it or the calculation
        itself fails.
        """
