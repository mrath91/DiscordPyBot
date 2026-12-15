"""How money is written out for people and the model, in one place."""


def format_dollars(dollars: float, signed: bool = False) -> str:
    """1234.5 -> "$1,234.50"; negative as "-$3.00". signed adds + to gains too: "+$1,234.50"."""
    sign = ("+" if dollars >= 0 else "-") if signed else ("-" if dollars < 0 else "")
    return f"{sign}${abs(dollars):,.2f}"


def format_cents(cents: float, signed: bool = False) -> str:
    """12345 -> "$123.45": format_dollars for an amount in cents."""
    return format_dollars(cents / 100, signed)
