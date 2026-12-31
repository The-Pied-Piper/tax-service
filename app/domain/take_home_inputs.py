"""The inputs of a take-home return and the answers checked against them.

The calculator lists every input of a jurisdiction's return for a tax year, each with the kind of
value it takes and whether it is optional. The salary is the one required input; every other input
is answered, or left out, through a list of named answers.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from app.domain.errors import InvalidArgumentError
from app.domain.take_home import Unit

# What a count, an amount (in cents) and a rate are written as: plain digits, no sign. An amount has
# at most 15 whole digits, as many as the salary the service accepts, so that no sum of answers
# outgrows the precision the figures are written in.
_COUNT = re.compile(r"[0-9]+")
_AMOUNT = re.compile(r"[0-9]{1,15}(\.[0-9]{1,2})?")
_RATE = re.compile(r"[0-9]+(\.[0-9]+)?")

AnswerValue = int | Decimal


@dataclass(frozen=True)
class TakeHomeInput:
    """One input of the return, as its form declares it. `name` is the calculator's identifier of
    the input, opaque: compare it, do not parse it. `kind` is what it takes (`count`, `amount`,
    `rate`, `text`, `digits` or `record_list`); `title` and `reference` are the figure's printed
    title and line, and `unit` its unit, each when the calculator gives one."""

    name: str
    title: str | None
    reference: str | None
    kind: str
    unit: Unit | None
    optional: bool


@dataclass(frozen=True)
class Answer:
    """A value given for the input `name`, as sent. This service never logs it (the value is left
    out of repr)."""

    name: str
    value: str = field(repr=False)


@dataclass(frozen=True)
class TakeHomeInputs:
    """Every input of one jurisdiction's return for one tax year, in the calculator's order."""

    inputs: tuple[TakeHomeInput, ...]

    @property
    def required(self) -> tuple[TakeHomeInput, ...]:
        return tuple(i for i in self.inputs if not i.optional)

    def check(self, answers: Sequence[Answer]) -> Mapping[str, AnswerValue]:
        """The answers as the calculator takes them, by input name.

        Refuses, naming `answers[i].name` or `answers[i].value`, an answer for a name that is not
        an input, one already answered, a required input (the salary has its own field), one whose
        kind cannot be answered here, or a value that is not written as its kind. Naming an input
        the calculator does not take is refused; no range is checked. The value is never in a
        message.
        """
        by_name = {i.name: i for i in self.inputs}
        required = {i.name for i in self.required}
        checked: dict[str, AnswerValue] = {}
        for index, answer in enumerate(answers):
            name_field = f"answers[{index}].name"
            found = by_name.get(answer.name)
            if found is None:
                raise InvalidArgumentError(
                    name_field, f"{name_field} is not an input of the return"
                )
            if answer.name in required:
                raise InvalidArgumentError(
                    name_field, f"{name_field}: {answer.name} is not an answer; send it as itself"
                )
            if answer.name in checked:
                raise InvalidArgumentError(
                    name_field, f"{name_field}: {answer.name} is answered more than once"
                )
            checked[answer.name] = _value(found, answer, f"answers[{index}].value")
        return checked


def _value(found: TakeHomeInput, answer: Answer, value_field: str) -> AnswerValue:
    """The value of `answer` as its input's kind, or a refusal naming `value_field`."""
    if found.kind == "count" and _COUNT.fullmatch(answer.value):
        return int(answer.value)
    if found.kind == "amount" and _AMOUNT.fullmatch(answer.value):
        return Decimal(answer.value)
    if found.kind == "rate" and _RATE.fullmatch(answer.value):
        return Decimal(answer.value)
    wanted = {
        "count": "a whole number",
        "amount": "an amount with at most two decimal places",
        "rate": "a decimal number",
    }.get(found.kind)
    if wanted is None:
        raise InvalidArgumentError(
            value_field, f"{value_field}: {found.name} cannot be answered here yet"
        )
    raise InvalidArgumentError(value_field, f"{value_field}: {found.name} must be {wanted}")
