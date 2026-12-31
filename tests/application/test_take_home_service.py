"""The take-home service against a fake deductions calculator: no HTTP, no engine."""

from collections.abc import Mapping, Sequence
from decimal import Decimal

import pytest

from app.application.ports.take_home_inputs import InputsUnavailableError
from app.application.services.take_home_calculations_service import TakeHomeCalculationsService
from app.domain.errors import InvalidArgumentError
from app.domain.take_home import (
    Benefit,
    Deductions,
    FormTrace,
    Rate,
    TakeHomeResult,
    TraceEntry,
    Unit,
)
from app.domain.take_home_inputs import Answer, AnswerValue, TakeHomeInput, TakeHomeInputs

CAD = Unit("ca/cad", "before", "CA$", "CA$", False, False)
PERCENT = Unit("core/percent", "after", "%", "%", False, True)
AVERAGE = Rate(Decimal("0.1642"), PERCENT)
MARGINAL = Rate(Decimal("0.2965"), PERCENT)
TRACE = (
    FormTrace(
        "ex/form",
        "Example form",
        (TraceEntry("ex_line", "Example line", "1", Decimal("1.00"), "one", unit=CAD),),
    ),
)
NO_ANSWERS: tuple[Answer, ...] = ()
# A made-up list: the salary and one optional question of each kind answered here.
SALARY = TakeHomeInput("ex/salary", "Salary", "1", "amount", CAD, optional=False)
YEAR_OF_BIRTH = TakeHomeInput("ex/birth_year", None, None, "count", None, optional=True)
RENT = TakeHomeInput("ex/rent", "Rent", "7", "amount", CAD, optional=True)
NOTE = TakeHomeInput("ex/note", None, None, "text", None, optional=True)
INPUTS = TakeHomeInputs((SALARY, YEAR_OF_BIRTH, RENT, NOTE))
# What a $70,000 salary pays in CA-ON 2025: income tax 11497.09, the contributions the rest.
INCOME_TAX = "11497.09"
TOTAL = "16531.32"


class FakeDeductions:
    def __init__(self, total: str = TOTAL, income_tax: str = INCOME_TAX) -> None:
        self.total = Decimal(total)
        self.income_tax = Decimal(income_tax)
        self.calls: list[tuple[str, int, Decimal, str, bool]] = []
        self.answers: list[Mapping[str, AnswerValue]] = []
        self.return_benefits: tuple[Benefit, ...] = ()
        self.savings: tuple[Benefit, ...] = ()

    async def calculate(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str,
        with_trace: bool,
        answers: Mapping[str, AnswerValue],
    ) -> Deductions:
        self.calls.append((jurisdiction_code, year, salary, language_code, with_trace))
        self.answers.append(answers)
        return Deductions(
            self.total,
            self.income_tax,
            sum((part.amount for part in self.savings), Decimal(0)),
            TRACE if with_trace else (),
            unit=CAD,
            average_income_tax_rate=AVERAGE,
            marginal_income_tax_rate=MARGINAL,
            savings=self.savings,
            return_benefits=self.return_benefits,
            other_benefits=(),
        )


class FakeInputs:
    def __init__(self, inputs: TakeHomeInputs = INPUTS) -> None:
        self.listed = inputs
        self.asked: list[tuple[str, int]] = []

    async def inputs(self, jurisdiction_code: str, year: int) -> TakeHomeInputs:
        self.asked.append((jurisdiction_code, year))
        return self.listed


async def compute(
    fake: FakeDeductions,
    salary: str = "70000",
    year: int = 2025,
    code: str = "CA-ON",
    trace: bool = False,
    language: str | None = "en",
    answers: Sequence[Answer] = NO_ANSWERS,
    inputs: FakeInputs | None = None,
) -> TakeHomeResult:
    service = TakeHomeCalculationsService(fake, FakeInputs() if inputs is None else inputs)
    return await service.compute_take_home_calculation(
        code, year, Decimal(salary), language, trace, answers
    )


async def test_take_home_is_salary_minus_the_total_deductions() -> None:
    result = await compute(FakeDeductions())
    assert (result.salary, result.total_deductions, result.take_home) == (
        Decimal("70000.00"),
        Decimal("16531.32"),
        Decimal("53468.68"),
    )


async def test_savings_come_out_of_take_home_but_not_out_of_total_deductions() -> None:
    fake = FakeDeductions()
    fake.savings = (
        Benefit("Example plan", "20800", Decimal("1000.00"), CAD),
        Benefit("Example account", None, Decimal("250.50"), CAD),
    )
    result = await compute(fake)
    assert result.savings == fake.savings
    assert result.total_savings == Decimal("1250.50")
    assert result.take_home == Decimal("52218.18")
    assert (result.total_deductions, result.income_tax) == (
        Decimal("16531.32"),
        Decimal("11497.09"),
    )


async def test_a_savings_amount_without_cents_is_written_to_the_cent() -> None:
    fake = FakeDeductions()
    fake.savings = (Benefit("Example plan", None, Decimal(0), CAD),)
    result = await compute(fake)
    assert [str(part.amount) for part in result.savings] == ["0.00"]
    assert str(result.total_savings) == "0.00"


async def test_a_savings_amount_too_large_to_write_to_the_cent_is_not_accepted() -> None:
    fake = FakeDeductions()
    fake.savings = (Benefit("Example plan", None, Decimal("9" * 28), CAD),)
    with pytest.raises(InvalidArgumentError) as error:
        await compute(fake)
    assert error.value.field == "answers"


async def test_no_savings_is_a_zero_total_and_an_unchanged_take_home() -> None:
    result = await compute(FakeDeductions())
    assert (result.savings, result.total_savings) == ((), Decimal("0.00"))
    assert result.take_home == Decimal("53468.68")


async def test_income_tax_is_the_tax_part_of_the_total_on_its_own() -> None:
    result = await compute(FakeDeductions())
    assert result.income_tax == Decimal("11497.09")
    assert result.total_deductions - result.income_tax == Decimal("5034.23")


async def test_the_benefit_lists_come_through_and_do_not_change_take_home() -> None:
    paid = Benefit("Example benefit", "45300", Decimal("1633.00"), CAD)
    without = await compute(FakeDeductions())
    fake = FakeDeductions()
    fake.return_benefits = (paid,)
    result = await compute(fake)
    assert result.return_benefits == (paid,)
    assert result.other_benefits == ()
    assert (result.take_home, result.total_deductions) == (
        without.take_home,
        without.total_deductions,
    )


async def test_provisional_follows_the_supported_year() -> None:
    assert (await compute(FakeDeductions(), year=2025)).provisional is False
    assert (await compute(FakeDeductions(), year=2026)).provisional is True


async def test_trace_only_when_asked() -> None:
    fake = FakeDeductions()
    assert (await compute(fake, trace=False)).trace is None
    assert (await compute(fake, trace=True)).trace == TRACE
    assert [call[4] for call in fake.calls] == [False, True]


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"code": "CA-XX"}, "jurisdiction_code"),
        ({"year": 2024}, "year"),
        ({"salary": "0"}, "salary"),
        ({"salary": "1000000000000000"}, "salary"),
    ],
)
async def test_refuses_what_is_not_supported_before_asking_for_deductions(
    kwargs: dict[str, object], field: str
) -> None:
    fake = FakeDeductions()
    with pytest.raises(InvalidArgumentError) as error:
        await compute(fake, **kwargs)  # type: ignore[arg-type]
    assert error.value.field == field
    assert fake.calls == []


async def test_the_unit_and_each_trace_units_are_passed_through() -> None:
    result = await compute(FakeDeductions(), trace=True)
    assert result.unit == CAD
    assert result.trace is not None
    assert result.trace[0].lines[0].unit == CAD


async def test_the_rates_are_passed_through_and_are_not_deductions() -> None:
    result = await compute(FakeDeductions(), trace=True)
    assert result.average_income_tax_rate == AVERAGE
    assert result.marginal_income_tax_rate == MARGINAL
    assert result.unit == CAD
    assert result.take_home == Decimal("53468.68")


async def test_a_negative_total_means_take_home_can_exceed_the_salary() -> None:
    # Whatever a port returns is taken off like any other total (made-up split).
    result = await compute(FakeDeductions("-165.16", "-1565.16"), salary="20000")
    assert (result.total_deductions, result.take_home) == (Decimal("-165.16"), Decimal("20165.16"))
    assert result.income_tax == Decimal("-1565.16")


async def test_an_unsupported_language_is_refused_naming_the_field() -> None:
    with pytest.raises(InvalidArgumentError) as error:
        await compute(FakeDeductions(), language="fr")
    assert error.value.field == "language_code"


async def test_no_language_asked_means_the_jurisdictions_default() -> None:
    fake = FakeDeductions()
    await compute(fake, language=None)
    assert fake.calls[0][3] == "en"


async def test_the_salary_limit_message_states_the_limit() -> None:
    with pytest.raises(InvalidArgumentError, match="below 1,000,000,000,000,000"):
        await compute(FakeDeductions(), salary="1000000000000000")


@pytest.mark.parametrize("salary", ["NaN", "Infinity", "-Infinity", "70000.001", "1e30"])
async def test_a_salary_that_is_not_plain_cents_below_the_limit_is_refused(salary: str) -> None:
    with pytest.raises(InvalidArgumentError) as error:
        await compute(FakeDeductions(), salary=salary)
    assert error.value.field == "salary"


async def test_the_inputs_asked_for_are_those_of_the_jurisdiction_and_year() -> None:
    inputs = FakeInputs()
    await compute(FakeDeductions(), code="CA-BC", year=2026, inputs=inputs)
    assert inputs.asked == [("CA-BC", 2026)]


async def test_answers_reach_the_calculation_as_the_kind_of_their_input() -> None:
    fake = FakeDeductions()
    answers = [Answer("ex/birth_year", "1950"), Answer("ex/rent", "1200.50")]
    await compute(fake, answers=answers)
    assert fake.answers == [{"ex/birth_year": 1950, "ex/rent": Decimal("1200.50")}]


async def test_no_answers_is_an_empty_mapping_for_the_calculation() -> None:
    fake = FakeDeductions()
    await compute(fake)
    assert fake.answers == [{}]


async def test_an_input_added_to_the_list_is_taken_without_a_code_change() -> None:
    listed = TakeHomeInputs(
        (*INPUTS.inputs, TakeHomeInput("ex/new", None, None, "count", None, True))
    )
    fake = FakeDeductions()
    await compute(fake, answers=[Answer("ex/new", "3")], inputs=FakeInputs(listed))
    assert fake.answers == [{"ex/new": 3}]
    with pytest.raises(InvalidArgumentError):
        await compute(fake, answers=[Answer("ex/new", "3")])


@pytest.mark.parametrize(
    ("answers", "field"),
    [
        ([Answer("ex/other", "1")], "answers[0].name"),
        ([Answer("ex/birth_year", "1"), Answer("ex/birth_year", "2")], "answers[1].name"),
        ([Answer("ex/salary", "1")], "answers[0].name"),
        ([Answer("ex/birth_year", "19.5")], "answers[0].value"),
        ([Answer("ex/rent", "1.234")], "answers[0].value"),
        ([Answer("ex/note", "x")], "answers[0].value"),
    ],
)
async def test_a_wrong_answer_is_a_400_naming_the_field_before_any_calculation(
    answers: list[Answer], field: str
) -> None:
    fake = FakeDeductions()
    with pytest.raises(InvalidArgumentError) as error:
        await compute(fake, answers=answers)
    assert error.value.field == field
    assert fake.calls == []


async def test_a_refusal_never_contains_the_value() -> None:
    with pytest.raises(InvalidArgumentError) as error:
        await compute(FakeDeductions(), answers=[Answer("ex/birth_year", "SECRET-4321")])
    assert "SECRET" not in str(error.value) and "4321" not in str(error.value)


@pytest.mark.parametrize("required", [0, 2])
async def test_a_list_without_exactly_one_required_input_is_unavailable(required: int) -> None:
    listed = TakeHomeInputs(((SALARY,) * required) + INPUTS.inputs[1:])
    fake = FakeDeductions()
    with pytest.raises(InputsUnavailableError):
        await compute(fake, inputs=FakeInputs(listed))
    assert fake.calls == []
