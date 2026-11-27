"""Mobile number handling shared by the sandbox and the policy code.

Normalising strips separators, adds the country code and drops one leading zero (INFO-03).
The format check is `+8801` followed by nine digits (INFO-07). Letters survive normalising,
so the format check can reject them.
"""

import re

SEPARATORS = re.compile(r"[\s\-.()]")
BD_MOBILE = re.compile(r"\+8801\d{9}")


def normalise_mobile(
    raw: str, *, country_code: str = "+880", drop_leading_zero: bool = True
) -> str:
    text = SEPARATORS.sub("", raw)
    if text.startswith("+"):
        return text
    code_digits = country_code.lstrip("+")
    if text.startswith(code_digits):
        return "+" + text
    if drop_leading_zero and text.startswith("0"):
        text = text[1:]
    return country_code + text


def is_valid_bd_mobile(number: str) -> bool:
    return BD_MOBILE.fullmatch(number) is not None
