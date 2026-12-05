"""The inbound request adapter on its own: what reaches the application when a field is omitted."""

from decimal import Decimal

from app.adapters.inbound.take_home_calculations_adapter import TakeHomeCalculationsRequestAdapter
from app.domain.take_home import Answers, FormTrace, Rate, TakeHomeResult, TraceEntry, Unit
from app.generated.models import ComputeTakeHomeCalculationRequest

CAD = Unit("ca/cad", "before", "CA$", "CA$", False, False)
PERCENT = Unit("core/percent", "after", "%", "%", False, True)
AVERAGE = Rate(Decimal("0.1642"), PERCENT)
MARGINAL = Rate(Decimal("0.2965"), PERCENT)


class Recorder:
    def __init__(self) -> None:
        self.language: str | None = "unset"
        self.answers = Answers()

    async def compute_take_home_calculation(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str | None,
        include_trace: bool,
        answers: Answers,
    ) -> TakeHomeResult:
        self.language = language_code
        self.answers = answers
        return TakeHomeResult(
            salary=salary,
            total_deductions=Decimal(0),
            income_tax=Decimal(0),
            take_home=salary,
            provisional=False,
            unit=CAD,
            average_income_tax_rate=AVERAGE,
            marginal_income_tax_rate=MARGINAL,
            trace=None,
        )


async def test_an_omitted_language_reaches_the_application_as_not_asked_for() -> None:
    recorder = Recorder()
    request = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00"
    )
    await TakeHomeCalculationsRequestAdapter(recorder).compute_take_home_calculation(request)
    assert recorder.language is None


async def test_a_language_that_was_sent_is_passed_on() -> None:
    recorder = Recorder()
    request = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00", language_code="fr"
    )
    await TakeHomeCalculationsRequestAdapter(recorder).compute_take_home_calculation(request)
    assert recorder.language == "fr"


class Tracing:
    async def compute_take_home_calculation(
        self,
        jurisdiction_code: str,
        year: int,
        salary: Decimal,
        language_code: str | None,
        include_trace: bool,
        answers: Answers,
    ) -> TakeHomeResult:
        trace = (
            FormTrace(
                "ex/form",
                None,
                (TraceEntry("ex_line", None, None, Decimal(1), "one", unit=None),),
            ),
        )
        return TakeHomeResult(
            salary=salary,
            total_deductions=Decimal(0),
            income_tax=Decimal(0),
            take_home=salary,
            provisional=False,
            unit=CAD,
            average_income_tax_rate=AVERAGE,
            marginal_income_tax_rate=MARGINAL,
            trace=trace,
        )


async def test_a_form_without_a_name_goes_out_under_its_identifier() -> None:
    request = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00", include_trace=True
    )
    response = await TakeHomeCalculationsRequestAdapter(Tracing()).compute_take_home_calculation(
        request
    )
    assert response.trace is not None
    (form,) = response.trace
    assert (form.form, form.name) == ("ex/form", "ex/form")
    (line,) = form.lines
    assert (line.name, line.reference) == (None, None)
    assert line.unit is None


async def test_the_unit_goes_out_with_the_result() -> None:
    request = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00"
    )
    response = await TakeHomeCalculationsRequestAdapter(Tracing()).compute_take_home_calculation(
        request
    )
    unit = response.unit
    assert (unit.name, unit.placement, unit.singular, unit.plural, unit.spaced) == (
        "ca/cad",
        "before",
        "CA$",
        "CA$",
        False,
    )
    assert unit.as_percentage is False


async def test_the_rates_go_out_as_plain_strings_with_their_unit() -> None:
    request = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00"
    )
    response = await TakeHomeCalculationsRequestAdapter(Tracing()).compute_take_home_calculation(
        request
    )
    assert response.income_tax == "0"
    for rate, amount in (
        (response.average_income_tax_rate, "0.1642"),
        (response.marginal_income_tax_rate, "0.2965"),
    ):
        assert rate.amount == amount
        unit = rate.unit
        assert (unit.name, unit.placement, unit.singular, unit.plural, unit.spaced) == (
            "core/percent",
            "after",
            "%",
            "%",
            False,
        )
        assert unit.as_percentage is True


async def test_the_answers_that_were_sent_reach_the_application_and_the_rest_are_not_asked() -> (
    None
):
    recorder = Recorder()
    adapter = TakeHomeCalculationsRequestAdapter(recorder)
    plain = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-ON", year=2025, salary="70000.00"
    )
    await adapter.compute_take_home_calculation(plain)
    assert recorder.answers == Answers()
    sent = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-BC", year=2025, salary="70000.00", months_rent_paid=0
    )
    await adapter.compute_take_home_calculation(sent)
    assert recorder.answers == Answers(months_rent_paid=0)


async def test_the_manitoba_home_answers_reach_the_application_as_decimals_and_whole_days() -> None:
    recorder = Recorder()
    adapter = TakeHomeCalculationsRequestAdapter(recorder)
    sent = ComputeTakeHomeCalculationRequest(
        jurisdiction_code="CA-MB",
        year=2025,
        salary="70000.00",
        rent_paid="9000.50",
        school_taxes_paid="1500",
        homeowner_credit_advance="0",
        days_at_address=200,
    )
    await adapter.compute_take_home_calculation(sent)
    assert recorder.answers == Answers(
        rent_paid=Decimal("9000.50"),
        school_taxes_paid=Decimal("1500"),
        homeowner_credit_advance=Decimal("0"),
        days_at_address=200,
    )
