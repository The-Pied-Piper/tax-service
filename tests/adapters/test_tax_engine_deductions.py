"""The tax-engine adapter on its own: no HTTP; the real engine, or a fake one that fails."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, NoReturn

import pytest
from tax_engine.application.models.take_home import Benefit as EngineBenefit
from tax_engine.application.models.take_home import FormTrace as EngineFormTrace
from tax_engine.application.models.take_home import Rate as EngineRate
from tax_engine.application.models.take_home import TakeHomeResult as EngineResult
from tax_engine.application.models.take_home import TraceEntry as EngineTraceEntry
from tax_engine.application.models.take_home import UnitDescription
from tax_engine.application.models.take_home_request import TakeHomeRequest
from tax_engine.domain.errors import InputAboveBoundError, InvalidCompositionError
from tax_engine.domain.jurisdiction_code import JurisdictionCode

from app.adapters.outbound.tax_engine import TaxEngineDeductions
from app.application.ports.deductions import DeductionsUnavailableError
from app.domain.errors import InvalidArgumentError
from app.domain.take_home import SUPPORTED_JURISDICTIONS, Rate, Unit
from app.domain.take_home_inputs import AnswerValue

NO_ANSWERS: dict[str, AnswerValue] = {}
CAD = Unit("ca/cad", "before", "CA$", "CA$", False, False)
MONTHS = Unit("core/months", "after", "month", "months", True, False)
PERCENT = Unit("core/percent", "after", "%", "%", False, True)


async def calculate(
    calculator: TaxEngineDeductions,
    year: int = 2025,
    language: str = "en",
    trace: bool = False,
    code: str = "CA-ON",
    salary: int = 70000,
    answers: Mapping[str, AnswerValue] = NO_ANSWERS,
) -> Any:
    return await calculator.calculate(code, year, Decimal(salary), language, trace, answers)


async def test_70000_in_ontario() -> None:
    deductions = await calculate(TaxEngineDeductions())
    assert deductions.total_deductions == Decimal("16531.32")
    assert deductions.income_tax == Decimal("11497.09")
    assert deductions.unit == CAD
    assert deductions.trace == ()


@pytest.mark.parametrize("year", [2025, 2026])
async def test_the_rates_come_with_their_unit_from_the_same_answer(year: int) -> None:
    deductions = await calculate(TaxEngineDeductions(), year=year)
    assert deductions.average_income_tax_rate.unit == PERCENT
    assert deductions.marginal_income_tax_rate.unit == PERCENT
    assert deductions.average_income_tax_rate.unit.as_percentage is True


# The average rate is the total taken off over the salary (income tax, CPP, CPP2 and EI): the
# figure it is printed to four decimals, so it is checked against the total, not a pinned number.
@pytest.mark.parametrize("code", [j.code for j in SUPPORTED_JURISDICTIONS])
@pytest.mark.parametrize("year", [2025, 2026])
@pytest.mark.parametrize("salary", [20000, 70000, 200000])
async def test_the_average_rate_is_the_total_deductions_over_the_salary(
    code: str, year: int, salary: int
) -> None:
    deductions = await calculate(TaxEngineDeductions(), year, code=code, salary=salary)
    exact = deductions.total_deductions / salary
    assert abs(deductions.average_income_tax_rate.amount - exact) <= Decimal("0.00005")


# The marginal rate is the change of the total per extra dollar: checked against the answer for
# $100 more salary, away from any band edge.
@pytest.mark.parametrize("code", [j.code for j in SUPPORTED_JURISDICTIONS])
@pytest.mark.parametrize("year", [2025, 2026])
@pytest.mark.parametrize("salary", [30000, 70000, 150000])
async def test_the_marginal_rate_is_the_change_of_the_total_per_extra_dollar(
    code: str, year: int, salary: int
) -> None:
    calculator = TaxEngineDeductions()
    low = await calculate(calculator, year, code=code, salary=salary)
    high = await calculate(calculator, year, code=code, salary=salary + 100)
    change = (high.total_deductions - low.total_deductions) / 100
    assert abs(low.marginal_income_tax_rate.amount - change) <= Decimal("0.005")


async def test_it_asks_the_engine_once_with_the_rates_and_the_trace_flags() -> None:
    engine = RecordingEngine()
    calculator = TaxEngineDeductions(engine)
    await calculator.calculate("CA-ON", 2025, Decimal("70000"), "en", True, {})
    await calculator.calculate("CA-ON", 2025, Decimal("70000"), "en", False, {})
    assert [(r.include_rates, r.include_trace) for r in engine.requests] == [
        (True, True),
        (True, False),
    ]
    assert all(str(r.jurisdiction) == "CA-ON" and r.tax_year == 2025 for r in engine.requests)


async def test_trace_lines_are_text_with_a_figure() -> None:
    deductions = await calculate(TaxEngineDeductions(), trace=True)
    assert deductions.trace
    assert all(line.text for form in deductions.trace for line in form.lines)


async def test_a_language_it_cannot_write_is_the_ports_error() -> None:
    with pytest.raises(DeductionsUnavailableError):
        await calculate(TaxEngineDeductions(), language="fr")


async def test_an_engine_failure_becomes_the_ports_error() -> None:
    with pytest.raises(DeductionsUnavailableError):
        await calculate(TaxEngineDeductions(), year=2024)


async def test_trace_lines_carry_the_unit_of_their_figure() -> None:
    deductions = await calculate(TaxEngineDeductions(), trace=True)
    (t2204,) = (form for form in deductions.trace if form.form == "ca/t2204")
    ei = [line for line in t2204.lines if line.amount == Decimal("1077.48")]
    assert ei
    assert all(line.unit == CAD for line in ei)
    lines = [line for form in deductions.trace for line in form.lines]
    assert MONTHS in [line.unit for line in lines]
    assert None in [line.unit for line in lines]
    assert PERCENT in [line.unit for line in lines]
    assert {line.unit for line in lines} <= {CAD, MONTHS, PERCENT, None}


async def test_the_real_engine_titles_its_forms() -> None:
    deductions = await calculate(TaxEngineDeductions(), trace=True)
    names = {form.form: form.name for form in deductions.trace}
    assert (names["ca/schedule_8"] or "").startswith("Schedule 8")


async def test_both_t1_parts_carry_the_one_t1_title() -> None:
    deductions = await calculate(TaxEngineDeductions(), trace=True)
    names = {form.form: form.name for form in deductions.trace}
    assert names["ca/t1_taxable_income"] == "T1 Income Tax and Benefit Return"
    assert names["ca/t1_tax_and_credits"] == "T1 Income Tax and Benefit Return"


async def test_sentences_name_figures_the_way_the_form_prints_them() -> None:
    deductions = await calculate(TaxEngineDeductions(), trace=True)
    (sheet,) = (form for form in deductions.trace if form.form == "ca/schedule_6")
    (line,) = (line for line in sheet.lines if line.label == "cwb_reduction_line_27")
    assert (
        line.text
        == "Line 26 (15%) of line 25 (CA$42480.00) gives CA$6372.00 (rounded to the nearest cent)."
    )


async def test_every_supported_jurisdiction_year_and_language_works_with_the_real_engine() -> None:
    # The domain lists what is on offer; this keeps that list and the engine in step.
    calculator = TaxEngineDeductions()
    for jurisdiction in SUPPORTED_JURISDICTIONS:
        for supported in jurisdiction.years:
            for language in jurisdiction.languages:
                deductions = await calculator.calculate(
                    jurisdiction.code, supported.year, Decimal(70000), language, False, {}
                )
                assert deductions.total_deductions > deductions.income_tax > 0
                assert deductions.average_income_tax_rate.amount > 0


CAD_UNIT = UnitDescription("ca/cad", "before", "CA$", "CA$", False, False)
PERCENT_UNIT = UnitDescription("core/percent", "after", "%", "%", False, True)


AVERAGE_RATE = EngineRate(Decimal("0.2362"), PERCENT_UNIT)
MARGINAL_RATE = EngineRate(Decimal("0.3433"), PERCENT_UNIT)


def engine_result(
    average: EngineRate | None = AVERAGE_RATE,
    marginal: EngineRate | None = MARGINAL_RATE,
    trace: tuple[EngineFormTrace, ...] | None = None,
    return_benefits: tuple[EngineBenefit, ...] = (),
    other_benefits: tuple[EngineBenefit, ...] = (),
    savings: tuple[EngineBenefit, ...] = (),
) -> EngineResult:
    return EngineResult(
        salary=Decimal("70000.00"),
        figures=(),
        total_deductions=Decimal("16531.32"),
        income_tax=Decimal("11497.09"),
        savings=savings,
        total_savings=sum((part.amount for part in savings), Decimal(0)),
        take_home=Decimal("53468.68"),
        unit=CAD_UNIT,
        average_tax_rate=average,
        marginal_tax_rate=marginal,
        return_benefits=return_benefits,
        other_benefits=other_benefits,
        trace=trace,
    )


class RecordingEngine:
    def __init__(self, result: EngineResult | None = None) -> None:
        self.requests: list[TakeHomeRequest] = []
        self._result = engine_result() if result is None else result

    def compute(self, request: TakeHomeRequest) -> EngineResult:
        self.requests.append(request)
        return self._result


async def test_what_the_engine_does_not_title_is_absent() -> None:
    entry = EngineTraceEntry(None, "", "", Decimal("1.00"), "one", None)
    trace = (EngineFormTrace("ca/t2204", None, (entry,)),)
    calculator = TaxEngineDeductions(RecordingEngine(engine_result(trace=trace)))
    deductions = await calculator.calculate("CA-ON", 2025, Decimal(70000), "en", True, {})
    (form,) = deductions.trace
    assert form.name is None
    (line,) = form.lines
    assert (line.label, line.name, line.reference, line.unit) == (None, None, None, None)


async def test_the_benefit_lists_are_mapped_in_order_with_their_unit() -> None:
    returned = (
        EngineBenefit("First", "45000", Decimal("0.00"), CAD_UNIT),
        EngineBenefit("Second", "", Decimal("12.50"), CAD_UNIT),
    )
    other = (EngineBenefit("Other", None, Decimal("363.00"), CAD_UNIT),)
    result = engine_result(return_benefits=returned, other_benefits=other)
    deductions = await TaxEngineDeductions(RecordingEngine(result)).calculate(
        "CA-ON", 2025, Decimal(70000), "en", False, {}
    )
    assert [(b.title, b.reference, b.amount, b.unit) for b in deductions.return_benefits] == [
        ("First", "45000", Decimal("0.00"), CAD),
        ("Second", None, Decimal("12.50"), CAD),
    ]
    assert [(b.title, b.reference, b.amount) for b in deductions.other_benefits] == [
        ("Other", None, Decimal("363.00"))
    ]


async def test_the_savings_are_mapped_in_order_with_their_unit() -> None:
    saved = (
        EngineBenefit("First", "20800", Decimal("0.00"), CAD_UNIT),
        EngineBenefit("Second", None, Decimal("500.00"), CAD_UNIT),
    )
    deductions = await TaxEngineDeductions(RecordingEngine(engine_result(savings=saved))).calculate(
        "CA-ON", 2025, Decimal(70000), "en", False, {}
    )
    assert [(b.title, b.reference, b.amount, b.unit) for b in deductions.savings] == [
        ("First", "20800", Decimal("0.00"), CAD),
        ("Second", None, Decimal("500.00"), CAD),
    ]


async def test_a_savings_amount_without_cents_is_written_to_the_cent() -> None:
    saved = (EngineBenefit("Example", None, Decimal(0), CAD_UNIT),)
    deductions = await TaxEngineDeductions(RecordingEngine(engine_result(savings=saved))).calculate(
        "CA-ON", 2025, Decimal(70000), "en", False, {}
    )
    assert [str(b.amount) for b in deductions.savings] == ["0.00"]
    assert str(deductions.total_savings) == "0.00"


@pytest.mark.parametrize("amount", ["9" * 28, "9" * 27])
async def test_a_savings_amount_too_large_to_write_to_the_cent_is_not_accepted(
    amount: str,
) -> None:
    saved = (EngineBenefit("Example", None, Decimal(amount), CAD_UNIT),)
    calculator = TaxEngineDeductions(RecordingEngine(engine_result(savings=saved)))
    with pytest.raises(InvalidArgumentError):
        await calculator.calculate("CA-ON", 2025, Decimal(70000), "en", False, {"x": 1})


async def test_every_jurisdiction_lists_its_savings_at_zero_with_none_given() -> None:
    for jurisdiction in SUPPORTED_JURISDICTIONS:
        deductions = await calculate(TaxEngineDeductions(), code=jurisdiction.code)
        assert deductions.savings
        assert {b.amount for b in deductions.savings} == {Decimal(0)}
        assert deductions.total_savings == Decimal(0)


async def test_ontario_savings_answers_come_from_the_real_engine_with_their_total() -> None:
    deductions = await calculate(
        TaxEngineDeductions(),
        answers={
            "ca/rrsp_contributions_march_to_december": Decimal("5000.00"),
            "ca/fhsa_contributions_in_2025": Decimal("2000.00"),
        },
    )
    assert [(b.reference, b.amount) for b in deductions.savings] == [
        ("4", Decimal("5000.00")),
        ("1", Decimal("2000.00")),
    ]
    assert deductions.total_savings == Decimal("7000.00")


async def test_ontario_20000_has_the_three_return_parts_from_the_real_engine() -> None:
    deductions = await calculate(TaxEngineDeductions(), salary=20000)
    assert [(b.reference, b.amount) for b in deductions.return_benefits] == [
        ("45300", Decimal("1633.00")),
        ("45200", Decimal("0.00")),
        ("47900", Decimal("0.00")),
    ]
    assert deductions.other_benefits == ()


@pytest.mark.parametrize(("average", "marginal"), [(None, "x"), ("x", None), (None, None)])
async def test_a_jurisdiction_without_rates_is_the_ports_error(
    average: str | None, marginal: str | None
) -> None:
    rate = EngineRate(Decimal("0.1"), PERCENT_UNIT)
    result = engine_result(
        average=None if average is None else rate, marginal=None if marginal is None else rate
    )
    calculator = TaxEngineDeductions(RecordingEngine(result))
    with pytest.raises(DeductionsUnavailableError):
        await calculator.calculate("CA-ON", 2025, Decimal(70000), "en", False, NO_ANSWERS)


async def test_the_rates_and_unit_are_mapped_from_the_engine_answer() -> None:
    calculator = TaxEngineDeductions(RecordingEngine())
    deductions = await calculator.calculate("CA-ON", 2025, Decimal(70000), "en", False, NO_ANSWERS)
    assert deductions.average_income_tax_rate == Rate(Decimal("0.2362"), PERCENT)
    assert deductions.marginal_income_tax_rate == Rate(Decimal("0.3433"), PERCENT)
    assert deductions.unit == CAD


class FailingEngine:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def compute(self, request: TakeHomeRequest) -> NoReturn:
        raise self._error


@pytest.mark.parametrize(
    "error",
    [
        InvalidOperation("too many digits"),
        TypeError("no rendering"),
        KeyError("form"),
        ValueError(),
    ],
)
async def test_other_engine_failures_become_the_ports_error(error: Exception) -> None:
    calculator = TaxEngineDeductions(FailingEngine(error))
    with pytest.raises(DeductionsUnavailableError):
        await calculate(calculator)


async def test_no_answers_is_the_engine_request_of_a_salary_only_calculation() -> None:
    engine = RecordingEngine()
    await TaxEngineDeductions(engine).calculate(
        "CA-ON", 2025, Decimal(70000), "en", False, NO_ANSWERS
    )
    (request,) = engine.requests
    assert request == TakeHomeRequest(
        JurisdictionCode("CA-ON"), 2025, Decimal(70000), include_rates=True
    )
    assert request.inputs == {}


async def test_the_answers_are_the_engine_inputs_by_name() -> None:
    engine = RecordingEngine()
    calculator = TaxEngineDeductions(engine)
    answers: dict[str, AnswerValue] = {
        "ca/birth_year": 1950,
        "ca/t2222_line_1_days": 200,
        "ex/amount": Decimal("1.50"),
    }
    await calculator.calculate("CA-ON", 2025, Decimal(70000), "en", False, answers)
    (request,) = engine.requests
    assert dict(request.inputs) == answers


async def test_the_real_engine_takes_the_answers_by_name() -> None:
    calculator = TaxEngineDeductions()
    ontario = await calculate(calculator, answers={"ca/birth_year": 1950})
    assert ontario.total_deductions == Decimal("12503.66")
    bc = await calculate(
        calculator, code="CA-BC", answers={"ca-bc/bc479_renters_months_line_37": 12}
    )
    assert bc.total_deductions == Decimal("15782.26")
    days = {"ca/t2222_line_1_days": 200, "ca/t2222_line_2_days": 200}
    nunavut = await calculate(calculator, code="CA-NU", answers=days)
    assert nunavut.total_deductions == Decimal("13676.38")


async def test_answers_the_engine_refuses_are_the_ports_invalid_argument_without_the_value() -> (
    None
):
    calculator = TaxEngineDeductions(FailingEngine(InvalidCompositionError("987654 refused")))
    with pytest.raises(InvalidArgumentError) as refused:
        await calculate(calculator, answers={"ca/birth_year": 987654})
    assert refused.value.field == "answers"
    assert "987654" not in str(refused.value)


async def test_a_refusal_with_no_answers_given_is_the_ports_unavailable_error() -> None:
    calculator = TaxEngineDeductions(FailingEngine(InvalidCompositionError("x")))
    with pytest.raises(DeductionsUnavailableError):
        await calculate(calculator)


class LeakingEngine:
    def compute(self, request: TakeHomeRequest) -> NoReturn:
        raise InputAboveBoundError("ca/days 987654 is above 365")


async def test_a_value_the_engine_refuses_is_a_400_and_neither_text_nor_cause_leaves() -> None:
    calculator = TaxEngineDeductions(LeakingEngine())
    with pytest.raises(InvalidArgumentError) as refused:
        await calculate(calculator, answers={"ca/t2222_line_1_days": 987654})
    assert refused.value.field == "answers"
    assert "987654" not in str(refused.value)
    assert refused.value.__cause__ is None and refused.value.__suppress_context__


async def test_an_engine_failure_cause_is_not_chained() -> None:
    with pytest.raises(DeductionsUnavailableError) as failed:
        await calculate(TaxEngineDeductions(FailingEngine(ValueError("987654"))))
    assert failed.value.__cause__ is None


async def test_a_value_beyond_what_the_engine_can_take_is_a_400_not_a_failure() -> None:
    # The real engine: an amount too large for its exact arithmetic is the caller's value.
    calculator = TaxEngineDeductions()
    answers: dict[str, AnswerValue] = {"ca/medical_expenses": Decimal("1" + "0" * 28)}
    with pytest.raises(InvalidArgumentError) as refused:
        await calculate(calculator, answers=answers)
    assert refused.value.field == "answers"
