
from decimal import Decimal, InvalidOperation

from ..exceptions import MensageriaError


SCALE = Decimal("1000000")

MAX_SQLITE_INTEGER = 9223372036854775807


def to_micros(value):

    try:

        text = str(value).strip().replace(",", ".")

        amount = Decimal(text)

        if not amount.is_finite():

            raise ValueError()

        if amount < 0:

            raise ValueError()

        scaled = amount * SCALE

        if scaled != scaled.to_integral_value():

            raise MensageriaError(
                "Valor possui mais de seis casas decimais."
            )

        if scaled > MAX_SQLITE_INTEGER:

            raise ValueError()

        return int(scaled)

    except (
        InvalidOperation,
        ValueError,
        TypeError,
        OverflowError
    ) as exc:

        raise MensageriaError(
            "Valor monetario invalido."
        ) from exc


def from_micros(value):

    return Decimal(value) / SCALE


def format_money(value):

    amount = from_micros(value)

    return format(amount, ".6f")


def format_brl(value):

    amount = from_micros(value)

    text = f"{amount:,.2f}"

    text = (
        text.replace(",", "#")
            .replace(".", ",")
            .replace("#", ".")
    )

    return f"R$ {text}"

