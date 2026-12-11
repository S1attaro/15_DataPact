"""
Check an uploaded CSV file against a contract's rules - Hriday Agarwal.

check_file(rules, data) reads the bytes of one file and returns an Outcome:
passed, failed (with one Breach per broken rule) or error (the file could not
be checked at all). It touches neither the database nor the disk, so the file
itself is never stored; the view records the Outcome.

What each rule means follows the handbook (rag_system/knowledge_base/
rule_types.md and validation_runs.md):
  - a blank cell breaks only a Not-null rule; every other rule skips it;
  - an unreadable file, a missing header or a missing column is an error,
    never a failure, because the check did not happen.

The file and the rules both come from users, so both are bounded: file size,
rows, time, and the shape of a regular expression (check_pattern).
"""

import csv
import datetime
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from io import StringIO

try:
    from re import _parser as sre_parse
except ImportError:  # Python 3.10 and earlier
    import sre_parse

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 100_000
MAX_SECONDS = 20
MAX_SAMPLES = 5
MAX_SAMPLE_CHARS = 100
MAX_PATTERN_CHARS = 200
MAX_MATCH_CHARS = 500
MAX_VARIABLE_REPEATS = 3
MAX_ALTERNATIONS = 5

PASSED, FAILED, ERROR = "PASSED", "FAILED", "ERROR"


class FileProblem(Exception):
    """Why a file could not be checked, in words the person who sent it can use."""


@dataclass
class Breach:
    rule: object
    count: int = 0
    samples: list = field(default_factory=list)
    message: str = ""


@dataclass
class Outcome:
    status: str
    row_count: int = 0
    breaches: list = field(default_factory=list)
    problem: str = ""


# --- Regular expressions ----------------------------------------------------

_PLAIN = {"LITERAL", "NOT_LITERAL", "ANY", "AT", "IN", "CATEGORY"}
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}


def check_pattern(pattern):
    """
    The compiled pattern, or ValueError saying what is wrong with it.

    Python's re has no time limit, and a pattern such as (a+)+$ can take
    years on a short value and hang the server. So the parts that make that
    possible are refused: repeats inside repeats, alternatives inside repeats,
    back-references and look-arounds.
    """
    if not pattern:
        raise ValueError("Enter a pattern.")
    if len(pattern) > MAX_PATTERN_CHARS:
        raise ValueError(f"The pattern is longer than {MAX_PATTERN_CHARS} characters.")
    try:
        compiled = re.compile(pattern)
        tree = sre_parse.parse(pattern)
    except (re.error, OverflowError, RecursionError) as error:
        raise ValueError(f"This is not a valid pattern: {error}.") from error

    counts = {"variable": 0, "alternations": 0}

    def walk(items, repeated):
        for op, value in items:
            name = str(op)
            if name in _PLAIN:
                continue
            if name in _REPEATS:
                low, high, inner = value
                if low != high:
                    if repeated:
                        raise ValueError("The pattern repeats something that already repeats, such as (a+)+, "
                                         "which can take too long to check.")
                    counts["variable"] += 1
                walk(inner, repeated or high > 1)
            elif name == "SUBPATTERN":
                walk(value[-1], repeated)
            elif name == "ATOMIC_GROUP":
                walk(value, repeated)
            elif name == "BRANCH":
                if repeated:
                    raise ValueError("The pattern repeats a choice, such as (a|b)+, which can take too long "
                                     "to check. Try a character set such as [ab]+.")
                counts["alternations"] += 1
                for branch in value[1]:
                    walk(branch, repeated)
            else:
                raise ValueError("The pattern uses a look-around or back-reference, which is not supported.")

    walk(tree, False)
    if counts["variable"] > MAX_VARIABLE_REPEATS:
        raise ValueError(f"The pattern has more than {MAX_VARIABLE_REPEATS} variable repeats (+, *, ? or {{2,5}}).")
    if counts["alternations"] > MAX_ALTERNATIONS:
        raise ValueError(f"The pattern has more than {MAX_ALTERNATIONS} choices (|).")
    return compiled


# --- One test per rule type -------------------------------------------------

_INTEGER = re.compile(r"[+-]?[0-9]+")
_DECIMAL = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# The names a TYPE_MATCH rule may carry; older rules were typed by hand.
TYPE_NAMES = {
    "integer": "integer", "int": "integer",
    "decimal": "decimal", "number": "decimal", "float": "decimal",
    "date": "date",
}


def _is_integer(value):
    return bool(_INTEGER.fullmatch(value.strip()))


def _is_decimal(value):
    return bool(_DECIMAL.fullmatch(value.strip()))


def _is_date(value):
    value = value.strip()
    if not _DATE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


_TYPE_TESTS = {"integer": _is_integer, "decimal": _is_decimal, "date": _is_date}
_TYPE_WORDS = {"integer": "whole numbers", "decimal": "numbers", "date": "dates written YYYY-MM-DD"}


def _bound(params, key):
    value = params.get(key)
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        raise ValueError(f"its {key} is not a number")
    return number


def build_test(rule):
    """(test, sentence) for a rule: test(value) is True when the value is fine.
    ValueError when the rule's own parameters cannot be used."""
    params = rule.parameters if isinstance(rule.parameters, dict) else {}
    kind = rule.rule_type

    if kind == "NOT_NULL":
        return (lambda value: bool(value.strip())), "The rule requires a value in every row."

    if kind == "TYPE_MATCH":
        name = TYPE_NAMES.get(str(params.get("type", "")).lower())
        if not name:
            raise ValueError("it does not name a known type")
        return _TYPE_TESTS[name], f"The rule requires {_TYPE_WORDS[name]}."

    if kind == "RANGE":
        low, high = _bound(params, "min"), _bound(params, "max")
        if low is None and high is None:
            raise ValueError("it has no minimum or maximum")

        def in_range(value):
            if not _is_decimal(value):
                return False
            number = Decimal(value.strip())
            return (low is None or number >= low) and (high is None or number <= high)

        if low is None:
            words = f"at most {high}"
        elif high is None:
            words = f"at least {low}"
        else:
            words = f"{low} to {high}"
        return in_range, f"The rule requires {words}."

    if kind == "ALLOWED_VALUES":
        listed = params.get("values")
        if not isinstance(listed, list) or not listed:
            raise ValueError("it lists no values")
        allowed = {str(value) for value in listed}
        return (lambda value: value in allowed), "The rule permits only: " + ", ".join(map(str, listed)) + "."

    if kind == "REGEX":
        compiled = check_pattern(str(params.get("pattern", "")))
        return (
            lambda value: len(value) <= MAX_MATCH_CHARS and compiled.fullmatch(value) is not None,
            f"The rule requires the format {params['pattern']}.",
        )

    raise ValueError("its type is not known")


# --- Reading the file -------------------------------------------------------

def decode(data):
    if b"\x00" in data:
        raise FileProblem("This does not look like a CSV file. If it is a spreadsheet, save it as CSV first.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        # What Excel on Windows writes for plain "CSV".
        return data.decode("cp1252")
    except UnicodeDecodeError:
        raise FileProblem("The file's text could not be read. Save it as CSV with UTF-8 encoding.") from None


def read_rows(data):
    """(header, iterator of (row number, values)). Row numbers are the ones a
    spreadsheet shows: the header is row 1. Blank rows are counted, not yielded."""
    text = decode(data)
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    if not first_line:
        raise FileProblem("The file is empty.")
    delimiter = max(",;\t|", key=first_line.count)
    reader = enumerate(csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True), start=1)

    def filled():
        for number, values in reader:
            if any(value.strip() for value in values):
                yield number, values

    rows = filled()
    try:
        _, header = next(rows)
    except (csv.Error, StopIteration):
        raise FileProblem("The file has no readable header row.") from None
    return [name.strip() for name in header], rows


# --- The check --------------------------------------------------------------

def _subject(count, column):
    return f"{count:,} row{'' if count == 1 else 's'} in {column}"


_FAULT = {
    "NOT_NULL": "with no value",
    "TYPE_MATCH": "with a value of the wrong type",
    "RANGE": "outside the permitted range",
    "ALLOWED_VALUES": "with a value that is not on the list",
    "REGEX": "in the wrong format",
    "UNIQUE": "with a value that appears more than once",
}


def check_file(rules, data):
    """Check one file's bytes against a list of ValidationRules."""
    rows_seen = 0
    try:
        if not rules:
            raise FileProblem("The contract has no rules to check.")
        header, rows = read_rows(data)

        wanted = sorted({rule.column_name for rule in rules})
        missing = [name for name in wanted if name not in header]
        if missing:
            raise FileProblem("The file is missing column(s) the contract checks: " + ", ".join(missing) + ".")
        doubled = [name for name in wanted if header.count(name) > 1]
        if doubled:
            raise FileProblem("The file has more than one column named: " + ", ".join(doubled) + ".")

        checks = []
        for rule in rules:
            at = header.index(rule.column_name)
            if rule.rule_type == "UNIQUE":
                checks.append((Breach(rule), at, None, "The rule allows each value once.", []))
                continue
            try:
                test, sentence = build_test(rule)
            except ValueError as error:
                raise FileProblem(
                    f"The {rule.get_rule_type_display()} rule on {rule.column_name} cannot be used: {error}."
                ) from None
            checks.append((Breach(rule), at, test, sentence, None))

        deadline = time.monotonic() + MAX_SECONDS
        for number, values in rows:
            if len(values) > len(header):
                raise FileProblem(f"Row {number} has {len(values)} values, but the header has {len(header)} columns.")
            rows_seen += 1
            if rows_seen > MAX_ROWS:
                rows_seen = MAX_ROWS
                raise FileProblem(f"The file has more than {MAX_ROWS:,} rows.")
            if time.monotonic() > deadline:
                raise FileProblem("Checking the file took too long, so it was stopped.")
            for breach, at, test, _, seen in checks:
                value = values[at] if at < len(values) else ""
                blank = not value.strip()
                if blank and breach.rule.rule_type != "NOT_NULL":
                    continue
                if seen is not None:
                    seen.append((number, value))
                elif not test(value):
                    _add(breach, number, value)

        if not rows_seen:
            raise FileProblem("The file has a header but no data rows.")
    except csv.Error as error:
        return Outcome(ERROR, rows_seen, problem=f"The file is not valid CSV ({error}).")
    except FileProblem as error:
        return Outcome(ERROR, rows_seen, problem=str(error))

    for breach, _, _, sentence, seen in checks:
        if seen:
            times = Counter(value for _, value in seen)
            for number, value in seen:
                if times[value] > 1:
                    _add(breach, number, value)
        if breach.count:
            rule = breach.rule
            breach.message = f"{_subject(breach.count, rule.column_name)} {_FAULT[rule.rule_type]}. {sentence}"
            if len(breach.message) > 255:
                breach.message = breach.message[:254] + "…"

    breaches = [check[0] for check in checks if check[0].count]
    return Outcome(FAILED if breaches else PASSED, rows_seen, breaches)


def _add(breach, number, value):
    breach.count += 1
    if len(breach.samples) < MAX_SAMPLES:
        # A missing value is recorded as null, which the AI prompts understand.
        shown = None if breach.rule.rule_type == "NOT_NULL" else value[:MAX_SAMPLE_CHARS]
        breach.samples.append({"row": number, "value": shown})
