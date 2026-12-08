"""Driven port: the inputs of a jurisdiction's take-home return in one tax year."""

from __future__ import annotations

from typing import Protocol

from app.application.ports.deductions import DeductionsUnavailableError
from app.domain.take_home_inputs import TakeHomeInputs


class InputsUnavailableError(DeductionsUnavailableError):
    """The inputs could not be listed."""


class TakeHomeInputsSource(Protocol):
    async def inputs(self, jurisdiction_code: str, year: int) -> TakeHomeInputs:
        """Every input of the return, each flagged optional or not.

        Raises InputsUnavailableError when the calculator cannot list them.
        """
