"""Shared validation for workflow input values."""


def parse_optional_max_results(value):
    """Return None for all-results mode, otherwise a positive integer limit."""
    text = str(value or "").strip()
    if text == "":
        return None
    try:
        number = int(text)
    except ValueError as exc:
        raise ValueError(
            "Max Results Per Seed must be blank, 0, or a positive whole number."
        ) from exc
    if number < 0:
        raise ValueError("Max Results Per Seed cannot be negative.")
    return None if number == 0 else number
