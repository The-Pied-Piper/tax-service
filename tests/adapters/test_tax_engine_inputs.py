"""The tax-engine inputs adapter on its own: no HTTP; the real engine, or a fake one."""

from typing import NoReturn

import pytest
from tax_engine.application.models.take_home import UnitDescription
from tax_engine.application.models.take_home_inputs import TakeHomeInput as EngineInput
from tax_engine.application.models.take_home_inputs import TakeHomeInputsResult
from tax_engine.application.models.take_home_inputs_request import TakeHomeInputsRequest
from tax_engine.domain.errors import NotFoundError

from app.adapters.outbound.tax_engine import TaxEngineTakeHomeInputs
from app.application.ports.take_home_inputs import InputsUnavailableError
from app.domain.take_home import SUPPORTED_JURISDICTIONS, Unit

CAD = Unit("ca/cad", "before", "CA$", "CA$", False, False)
CAD_UNIT = UnitDescription("ca/cad", "before", "CA$", "CA$", False, False)


class FakeEngine:
    def __init__(self, *inputs: EngineInput) -> None:
        self.requests: list[TakeHomeInputsRequest] = []
        self._inputs = inputs

    def inputs(self, request: TakeHomeInputsRequest) -> TakeHomeInputsResult:
        self.requests.append(request)
        return TakeHomeInputsResult(self._inputs)


class FailingEngine:
    def inputs(self, request: TakeHomeInputsRequest) -> NoReturn:
        raise NotFoundError("no take-home figures")


async def test_the_engine_list_is_mapped_in_order_with_its_flags_and_unit() -> None:
    engine = FakeEngine(
        EngineInput("ex/salary", "Salary", "1", "amount", CAD_UNIT, False),
        EngineInput("ex/years", "", "", "count", None, True),
    )
    listed = await TaxEngineTakeHomeInputs(engine).inputs("CA-ON", 2025)
    salary, years = listed.inputs
    assert (salary.name, salary.title, salary.reference, salary.kind) == (
        "ex/salary",
        "Salary",
        "1",
        "amount",
    )
    assert (salary.unit, salary.optional) == (CAD, False)
    assert (years.title, years.reference, years.unit, years.optional) == (None, None, None, True)
    (request,) = engine.requests
    assert (str(request.jurisdiction), request.tax_year) == ("CA-ON", 2025)


async def test_an_engine_failure_becomes_the_ports_error() -> None:
    with pytest.raises(InputsUnavailableError):
        await TaxEngineTakeHomeInputs(FailingEngine()).inputs("CA-ON", 2025)


@pytest.mark.parametrize("required", [0, 2])
async def test_a_list_without_exactly_one_required_input_is_unavailable(required: int) -> None:
    salary = EngineInput("ex/salary", None, None, "amount", None, False)
    optional = EngineInput("ex/years", None, None, "count", None, True)
    engine = FakeEngine(*([salary] * required), optional)
    with pytest.raises(InputsUnavailableError):
        await TaxEngineTakeHomeInputs(engine).inputs("CA-ON", 2025)


async def test_the_real_engine_lists_the_questions_of_the_return() -> None:
    names = {i.name: i for i in (await TaxEngineTakeHomeInputs().inputs("CA-ON", 2025)).inputs}
    assert names["ca/birth_year"].optional is True
    assert names["ca/birth_year"].kind == "count"
    (salary,) = [i for i in names.values() if not i.optional]
    assert salary.unit == CAD


async def test_every_supported_jurisdiction_and_year_has_one_required_input() -> None:
    source = TaxEngineTakeHomeInputs()
    for jurisdiction in SUPPORTED_JURISDICTIONS:
        for supported in jurisdiction.years:
            listed = await source.inputs(jurisdiction.code, supported.year)
            assert len(listed.required) == 1, (jurisdiction.code, supported.year)
