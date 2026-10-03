"""Exact-integer reading of Socrata ``number`` literals.

SODA serialises a ``number`` column as a JSON string. Dataset 6cat-2gcs declares
``nit`` and ``a_o_de_corte`` as ``number`` with ``.`` as the decimal separator
(https://www.datos.gov.co/api/views/6cat-2gcs.json). Until its 2026-09-16 update
it returned ``"899999068"`` and ``"2024"``; since then it returns
``"899999068.00"`` and ``"2025.00"`` (checked 2026-10-03). Both forms denote
the same integer.

Only a fractional part made entirely of zeros is dropped. Any other fraction,
sign, exponent, whitespace, grouping separator or empty part is not an exact
integer, so the caller keeps rejecting it. Leading zeros are kept: whether they
are acceptable is the caller's own identifier rule, never decided here.
"""

from __future__ import annotations

import re

_EXACT_INTEGER = re.compile(r"([0-9]+)(?:\.0+)?")


def integer_literal(value: object) -> str | None:
    """Return the digits of an exact-integer ``number`` literal, or ``None``.

    ``"899999068"`` and ``"899999068.00"`` both give ``"899999068"``;
    ``"899999068.50"``, ``"899999068."``, ``" 2025"`` and non-strings give ``None``.
    """

    if not isinstance(value, str):
        return None
    match = _EXACT_INTEGER.fullmatch(value)
    return match[1] if match else None
