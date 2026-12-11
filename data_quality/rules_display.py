"""
Contract rules in words, for the read-only "Rules in force" table on the
dataset page (December 2026).

Everything comes from the ValidationRule row: its column, its type and its
parameters JSON. This repository has no validation engine - runs and
violations are recorded data - so nothing here may say more than the rule
stores: no claim that a range includes its ends, that allowed values ignore
or respect case, how blanks are treated, or whether a pattern must match the
whole value.

parameters is editable in the admin, so only the exact shape each type is
stored in (the model's help text and the seeded contracts) is described:
nothing for NOT_NULL and UNIQUE, {"min", "max"} numbers for RANGE,
{"values": [...]} for ALLOWED_VALUES, {"pattern": "..."} for REGEX and
{"type": "..."} for TYPE_MATCH. Anything else - a malformed value, a missing
one, or an extra setting such as exclusive bounds or regex flags, which
would change the meaning - is shown as "Rule details are unavailable"
rather than half-described or guessed.
"""

from numbers import Real

from .models import ValidationRule

UNAVAILABLE = "Rule details are unavailable"
T = ValidationRule.RuleType
KNOWN_KEYS = {
    T.NOT_NULL: set(),
    T.UNIQUE: set(),
    T.RANGE: {"min", "max"},
    T.ALLOWED_VALUES: {"values"},
    T.REGEX: {"pattern"},
    T.TYPE_MATCH: {"type"},
}


def _is_number(value):
    return isinstance(value, Real) and not isinstance(value, bool)


def _summary(kind, params):
    if kind == T.NOT_NULL:
        return "Value must not be null"
    if kind == T.UNIQUE:
        return "Values must be unique"
    if kind == T.RANGE:
        if not params or not all(_is_number(value) for value in params.values()):
            return UNAVAILABLE
        parts = [f"{word} {params[key]}" for key, word in (("min", "minimum"), ("max", "maximum")) if key in params]
        text = ", ".join(parts)
        return text[:1].upper() + text[1:]
    if kind == T.ALLOWED_VALUES:
        values = params.get("values")
        if (isinstance(values, list) and values
                and all(isinstance(value, str) or _is_number(value) for value in values)):
            return "Allowed values: " + ", ".join(str(value) for value in values)
        return UNAVAILABLE
    if kind == T.REGEX:
        pattern = params.get("pattern")
        return "Must match the pattern" if isinstance(pattern, str) and pattern else UNAVAILABLE
    if kind == T.TYPE_MATCH:
        wanted = params.get("type")
        return f"Expected type: {wanted.strip()}" if isinstance(wanted, str) and wanted.strip() else UNAVAILABLE
    return UNAVAILABLE


def describe_rule(rule):
    """
    {"column", "type_label", "summary", "pattern"} for one rule.

    summary is a short statement of what the rule stores ("Minimum 0,
    maximum 24"); pattern is the stored regular expression of a usable
    REGEX rule (shown as code), otherwise "".
    """
    kind = rule.rule_type
    raw = rule.parameters
    if not raw:
        params = {}  # {} (the default), None or [] all mean "no settings"
    elif isinstance(raw, dict):
        params = raw
    else:
        params = None
    known = KNOWN_KEYS.get(kind)
    if params is None or known is None or not set(params) <= known:
        summary = UNAVAILABLE
    else:
        summary = _summary(kind, params)
    pattern = params["pattern"] if kind == T.REGEX and summary != UNAVAILABLE else ""
    return {
        "column": rule.column_name,
        "type_label": rule.get_rule_type_display(),
        "summary": summary,
        "pattern": pattern,
    }
