"""Driven adapter to the tax-engine library."""

from app.adapters.outbound.tax_engine.engine import TaxEngineDeductions
from app.adapters.outbound.tax_engine.inputs import TaxEngineTakeHomeInputs

__all__ = ["TaxEngineDeductions", "TaxEngineTakeHomeInputs"]
