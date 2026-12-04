"""pt-BR text and message fields for the engine protocol."""

from datetime import datetime
from functools import cache
from math import isfinite
from string import Formatter

from . import app, backups, capture, costs, prices, quality, sessions


MESSAGES = {
    **app.MESSAGES,
    **backups.MESSAGES,
    **capture.MESSAGES,
    **costs.MESSAGES,
    **prices.MESSAGES,
    **quality.MESSAGES,
    **sessions.MESSAGES,
}

EMPTY_MESSAGE = {"message": None}
JsonScalar = str | int | float | bool | None
_FORMATTER = Formatter()
_COST_FIELDS = {"price": "Preço", "quantity": "Quantidade", "uses": "Usos"}
_FEEDS = {"ninja": "poe.ninja", "community": "comunitário"}


@cache
def parameters(code: str) -> tuple[str, ...]:
    """Parameter names in the order in which they appear in the text."""
    return tuple(dict.fromkeys(field for _, field, _, _ in _FORMATTER.parse(MESSAGES[code]) if field is not None))


def _portuguese(name: str, value: JsonScalar) -> JsonScalar:
    """Formats the pt-BR version of the message without changing protocol parameters."""
    if isinstance(value, str):
        if name == "field":
            return _COST_FIELDS.get(value, value)
        if name == "feeds":
            return ", ".join(_FEEDS.get(feed, feed) for feed in value.split(","))
        if name == "unit" and value:
            return f" {value}"
        if name == "at":
            return datetime.fromisoformat(value).strftime("%d/%m %H:%M")
    if name == "limit" and type(value) in (int, float):
        return f"{value:,.0f}".replace(",", ".")
    return value


def say(code: str, **params: JsonScalar) -> dict:
    """Fields to merge into a JSON event, keeping pt-BR text for older clients."""
    if params.keys() != set(parameters(code)):
        raise TypeError(f"Parâmetros inválidos para {code}: esperados {parameters(code)}.")
    for name, value in params.items():
        if value is not None and type(value) not in (str, int, float, bool):
            raise TypeError(f"{code}: {name} precisa ser um valor JSON simples.")
        if isinstance(value, float) and not isfinite(value):
            raise ValueError(f"{code}: {name} precisa ser finito.")
    display = {name: _portuguese(name, value) for name, value in params.items()}
    return {"code": code, "params": params, "message": MESSAGES[code].format(**display)}


class MessageText(str):
    """Text for interfaces that also use it in logs, exceptions, or comparisons."""

    fields: dict

    def __new__(cls, code: str, **params: JsonScalar):
        fields = say(code, **params)
        text = super().__new__(cls, fields["message"])
        text.fields = fields
        return text


def message_text(code: str, **params: JsonScalar) -> MessageText:
    return MessageText(code, **params)
