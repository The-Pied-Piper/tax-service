"""Request body validation that never repeats what a person entered.

Connexion's own message for a value of the wrong type contains the value, and it logs it. The
optional answers are what a person entered about themselves and are never logged, so a wrong type
there is answered with a fixed message naming the field. Everything else is left to connexion.
"""

from __future__ import annotations

from typing import Any

from connexion.datastructures import MediaTypeDict
from connexion.validators import VALIDATOR_MAP
from connexion.validators.json import JSONRequestBodyValidator

from app.adapters.inbound.invalid_request import InvalidRequestError

ANSWER_FIELDS = ("birth_year", "months_rent_paid", "days_lived_in_territory")


# connexion ships no type information, so its base class is Any to mypy.
class AnswerSafeBodyValidator(JSONRequestBodyValidator):  # type: ignore[misc]
    """The JSON body validator, except that an invalid answer is an InvalidRequestError."""

    async def _parse(self, stream: Any, scope: Any) -> Any:
        try:
            parsed: Any = await super()._parse(stream, scope)
        except UnicodeDecodeError:
            raise InvalidRequestError("body", "body must be UTF-8 text") from None
        return parsed

    def _validate(self, body: Any) -> dict[str, Any] | None:
        if body is not None and not isinstance(body, dict):
            raise InvalidRequestError("body", "body must be a JSON object")
        for error in self._validator.iter_errors(body):
            field = error.path[0] if len(error.path) == 1 else None
            if field in ANSWER_FIELDS:
                raise InvalidRequestError(str(field), f"{field} must be a whole number")
        validated: dict[str, Any] | None = super()._validate(body)
        return validated


def validator_map() -> dict[str, Any]:
    """The validators to give connexion: its own, with the JSON body validator replaced."""
    body = MediaTypeDict(dict(VALIDATOR_MAP["body"]))
    body["*/*json"] = AnswerSafeBodyValidator
    return {"body": body}
