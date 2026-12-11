"""Checking answers against the inputs of a return: no HTTP, no engine, made-up names."""

from decimal import Decimal

import pytest

from app.domain.errors import InvalidArgumentError
from app.domain.take_home_inputs import Answer, TakeHomeInput, TakeHomeInputs

INPUTS = TakeHomeInputs(
    (
        TakeHomeInput("ex/salary", None, None, "amount", None, optional=False),
        TakeHomeInput("ex/count", None, None, "count", None, optional=True),
        TakeHomeInput("ex/amount", None, None, "amount", None, optional=True),
        TakeHomeInput("ex/rate", None, None, "rate", None, optional=True),
        TakeHomeInput("ex/text", None, None, "text", None, optional=True),
        TakeHomeInput("ex/digits", None, None, "digits", None, optional=True),
        TakeHomeInput("ex/list", None, None, "record_list", None, optional=True),
    )
)


def test_the_required_inputs_are_the_ones_not_optional() -> None:
    assert [i.name for i in INPUTS.required] == ["ex/salary"]


def test_values_become_the_kind_of_their_input() -> None:
    answers = [
        Answer("ex/count", "0"),
        Answer("ex/amount", "10.5"),
        Answer("ex/rate", "0.0525"),
    ]
    assert INPUTS.check(answers) == {
        "ex/count": 0,
        "ex/amount": Decimal("10.5"),
        "ex/rate": Decimal("0.0525"),
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ex/count", "1.0"),
        ("ex/count", "-1"),
        ("ex/count", " 1"),
        ("ex/count", ""),
        ("ex/count", "١٢"),
        ("ex/amount", "1.001"),
        ("ex/amount", "-1"),
        ("ex/amount", "1e3"),
        ("ex/amount", "NaN"),
        ("ex/rate", "Infinity"),
        ("ex/rate", ".5"),
        ("ex/text", "a"),
        ("ex/digits", "12"),
        ("ex/list", "[]"),
    ],
)
def test_a_value_not_written_as_its_kind_is_refused_naming_its_field(name: str, value: str) -> None:
    with pytest.raises(InvalidArgumentError) as error:
        INPUTS.check([Answer(name, value)])
    assert error.value.field == "answers[0].value"
    assert name in str(error.value)


def test_the_field_names_the_position_of_the_answer() -> None:
    with pytest.raises(InvalidArgumentError) as error:
        INPUTS.check([Answer("ex/count", "1"), Answer("ex/amount", "x")])
    assert error.value.field == "answers[1].value"


def test_an_answer_repr_leaves_the_value_out() -> None:
    assert "1955" not in repr(Answer("ex/count", "1955"))
