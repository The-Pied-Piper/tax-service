"""Application port for the ``TakeHomeCalculations`` tag.

The inbound adapter calls this; a service in `application/services` implements it.
`service-gen sync` never overwrites this file.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol

from app.domain.take_home import TakeHomeResult
from app.domain.take_home_inputs import Answer


class TakeHomeCalculationsPort(Protocol):
    async def compute_take_home_calculation(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str | None,
        include_trace: bool,
        answers: Sequence[Answer],
    ) -> TakeHomeResult:
        """Raises InvalidArgumentError for a request value the service does not support, or an
        answer that is not an input of the return or not written as its kind, and
        DeductionsUnavailableError when the deductions cannot be calculated."""
        ...
