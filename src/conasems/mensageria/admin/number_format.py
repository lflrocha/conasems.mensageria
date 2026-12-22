"""Formatação de apresentação pt-BR; não modifica valores armazenados."""
from decimal import Decimal

_TRANSLATION = str.maketrans(",.", ".,")


def br_decimal(value, places=2):
    if value is None:
        return "—"
    return f"{Decimal(str(value)):,.{places}f}".translate(_TRANSLATION)


def br_currency_micros(value):
    if value is None:
        return "—"
    return "R$ " + br_decimal(Decimal(value) / Decimal(1000000))
