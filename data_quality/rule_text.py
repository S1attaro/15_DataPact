"""
Rule changes typed in plain words - Hriday Agarwal.

apply_text(text, rows) reads sentences such as "credit_hours must be at most
30" and returns the changed rows of the rule editor, in the form's own field
names. It saves nothing: the person reviews the filled-in form and saves it.

A sentence must match a pattern from start to end. Anything left over ("unless
the student is part time") means it is not understood, and it is reported
rather than half-applied. No AI is involved, so nothing leaves the server.
"""

import difflib
import re

MAX_TEXT = 2000

FIELDS = ("column_name", "rule_type", "data_type", "minimum", "maximum", "values", "pattern")


class NotUnderstood(Exception):
    """Why one sentence was not applied, in words for the person who typed it."""


# --- Reading the pieces -----------------------------------------------------

def _clean(name):
    name = re.sub(r"^(?:(?:the|column|field)\s+)+", "", name.strip(), flags=re.I)
    name = re.sub(r"(?:'s)?(?:\s+(?:column|field))?$", "", name, flags=re.I)
    return name.strip()


def _key(name):
    return re.sub(r"[\s_-]+", "_", name.strip().lower())


def find_column(text, rows, may_be_new):
    """The column a phrase names. Case and spaces are forgiven ("credit hours"),
    but a near miss is a question, never a new column."""
    name = _clean(text)
    quoted = re.fullmatch(r"([\"'`])(.+)\1", name)
    if quoted:
        name = quoted.group(2)
    known = {_key(row["column_name"]): row["column_name"] for row in rows}
    if _key(name) in known:
        return known[_key(name)]
    close = difflib.get_close_matches(_key(name), known, n=1, cutoff=0.75)
    if close:
        raise NotUnderstood(f"There is no column {name}. Did you mean {known[close[0]]}?")
    if not quoted and not re.fullmatch(r"[A-Za-z_][\w.-]*", name):
        raise NotUnderstood("")
    if not may_be_new or name.lower() in ("it", "this", "that", "all", "everything", "rule", "rules"):
        raise NotUnderstood(f"No rule checks a column named {name}.")
    return name


def read_values(text):
    quoted = re.findall(r"\"([^\"]+)\"|'([^']+)'", text)
    if quoted:
        return [a or b for a, b in quoted]
    if re.search(r"\b(?:if|unless|except|when|not)\b", text, re.I):
        raise NotUnderstood("If that is part of a value, put quotes around the value.")
    values = re.split(r"\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+", text.strip())
    return [value.strip() for value in values if value.strip()]


def _number(text):
    return text.replace(",", "")


# --- Changing the rows ------------------------------------------------------

def _find(rows, column, kind):
    return next((row for row in rows if row["column_name"] == column and row["rule_type"] == kind), None)


def _find_or_add(rows, column, kind):
    row = _find(rows, column, kind)
    if row is None:
        row = {**dict.fromkeys(FIELDS, ""), "column_name": column, "rule_type": kind}
        rows.append(row)
    return row


def _remove(rows, column, kind, label):
    row = _find(rows, column, kind)
    if row is None:
        raise NotUnderstood(f"{column} has no {label} rule to remove.")
    rows.remove(row)


def _set_range(rows, column, low=None, high=None):
    row = _find_or_add(rows, column, "RANGE")
    if low is not None:
        row["minimum"] = _number(low)
    if high is not None:
        row["maximum"] = _number(high)


def do_minimum(rows, column, m):
    _set_range(rows, column, low=m["n"])
    return f"{column}: minimum set to {_number(m['n'])}"


def do_maximum(rows, column, m):
    _set_range(rows, column, high=m["n"])
    return f"{column}: maximum set to {_number(m['n'])}"


def do_range(rows, column, m):
    _set_range(rows, column, m["a"], m["b"])
    return f"{column}: range set to {_number(m['a'])} to {_number(m['b'])}"


def do_required(rows, column, m):
    _find_or_add(rows, column, "NOT_NULL")
    return f"{column}: a value is required"


def do_optional(rows, column, m):
    _remove(rows, column, "NOT_NULL", "Not null")
    return f"{column}: may be blank"


def do_unique(rows, column, m):
    _find_or_add(rows, column, "UNIQUE")
    return f"{column}: each value once"


def do_repeats(rows, column, m):
    _remove(rows, column, "UNIQUE", "Unique")
    return f"{column}: values may repeat"


def do_type(rows, column, m):
    word = m["type"].lower()
    kind = "date" if word.startswith("date") else "integer" if word.startswith(("whole", "integer")) else "decimal"
    _find_or_add(rows, column, "TYPE_MATCH")["data_type"] = kind
    label = {"date": "a date", "integer": "a whole number", "decimal": "a number"}[kind]
    return f"{column}: must be {label}"


def do_pattern(rows, column, m):
    pattern = m["pattern"].strip()
    _find_or_add(rows, column, "REGEX")["pattern"] = pattern
    return f"{column}: pattern set to {pattern}"


def do_one_of(rows, column, m):
    values = read_values(m["values"])
    _find_or_add(rows, column, "ALLOWED_VALUES")["values"] = "\n".join(values)
    return f"{column}: allowed values set to {', '.join(values)}"


def _value_list(rows, column, text):
    row = _find(rows, column, "ALLOWED_VALUES")
    if row is None:
        raise NotUnderstood(f"{column} has no list of allowed values yet. Try: {column} must be one of A, B, C")
    if re.match(r"(?:an?|the)\s", text, re.I) or re.search(r"\b(?:rules?|checks?)\b", text, re.I):
        raise NotUnderstood("")
    return row, [value.strip() for value in row["values"].splitlines() if value.strip()]


def do_add_values(rows, column, m):
    row, values = _value_list(rows, column, m["values"])
    new = [value for value in read_values(m["values"]) if value not in values]
    if not new:
        raise NotUnderstood(f"{column} already allows that.")
    row["values"] = "\n".join(values + new)
    return f"{column}: also allows {', '.join(new)}"


def do_remove_values(rows, column, m):
    row, values = _value_list(rows, column, m["values"])
    for gone in read_values(m["values"]):
        if gone not in values:
            raise NotUnderstood(f"{gone} is not one of the values allowed in {column}.")
        values.remove(gone)
    row["values"] = "\n".join(values)
    return f"{column}: no longer allows {m['values'].strip()}"


_KINDS = {
    "range": "RANGE", "limit": "RANGE", "unique": "UNIQUE", "uniqueness": "UNIQUE", "duplicate": "UNIQUE",
    "required": "NOT_NULL", "not null": "NOT_NULL", "type": "TYPE_MATCH", "type match": "TYPE_MATCH",
    "allowed values": "ALLOWED_VALUES", "pattern": "REGEX", "format": "REGEX", "regex": "REGEX",
}


def do_remove_kind(rows, column, m):
    word = m["kind"].lower()
    if word in ("minimum", "maximum", "min", "max"):
        key = "minimum" if word.startswith("min") else "maximum"
        row = _find(rows, column, "RANGE")
        if row is None or row[key] in ("", None):
            raise NotUnderstood(f"{column} has no {key} to remove.")
        row[key] = ""
        if row["minimum"] in ("", None) and row["maximum"] in ("", None):
            rows.remove(row)
        return f"{column}: {key} removed"
    _remove(rows, column, _KINDS[word], word)
    return f"{column}: {word} rule removed"


def do_remove_all(rows, column, m):
    mine = [row for row in rows if row["column_name"] == column]
    for row in mine:
        rows.remove(row)
    return f"{column}: no longer checked ({len(mine)} rule{'' if len(mine) == 1 else 's'} removed)"


# --- The sentences ----------------------------------------------------------

_COL = r"(?P<col>.+?)"
_N = r"(?P<n>[+-]?\d[\d,]*(?:\.\d+)?)"
_A, _B = _N.replace("<n>", "<a>"), _N.replace("<n>", "<b>")
_SET = r"(?:(?:set|change|make|raise|lower|increase|decrease|reduce|update)\s+)?(?:the\s+)?"
_TO = r"\s*(?:(?:from\s+[\d.,+-]+\s+)?to|is|=|:|(?:should|must)\s+be)?\s*"
_MUST = r"(?:must|should|has\s+to|have\s+to|needs?\s+to|can)"
_BE = rf"(?:{_MUST}\s+(?:only\s+)?be|is|are)"
_OF = r"\s+(?:of|for|on|in)\s+"
_REMOVE = r"(?:remove|delete|drop)\s+(?:the\s+)?"
_KIND = "(?P<kind>" + "|".join(sorted([*_KINDS, "minimum", "maximum", "min", "max"], key=len, reverse=True)) + ")"
_RULE = r"(?:\s+(?:rules?|checks?|limit))?"
_VALUES = r"(?P<values>.+)"
_SOME = r"(?P<values>.+?)"
_VALUE_WORDS = r"(?:(?:the\s+)?(?:allowed\s+values|list)(?:\s+(?:of|for)\s+))?"
_BLANK = r"(?:blank|empty|null|missing)"
_TYPE = r"(?P<type>whole\s+numbers?|integers?|numbers?|numeric|decimals?|dates?)"


def _limit(word, phrase):
    return [
        rf"{_SET}{word}(?:\s+value)?{_OF}{_COL}{_TO}{_N}",
        rf"{_SET}{_COL}\s+{word}(?:\s+value)?{_TO}{_N}",
        rf"{_COL}\s+{_BE}\s+{phrase}\s*{_N}",
    ]


# (what to do, whether the column may be one no rule checks yet, sentences)
_SENTENCES = [
    (do_remove_kind, False, [
        rf"{_REMOVE}{_KIND}{_RULE}\s+(?:from|of|for|on|in)\s+{_COL}",
        rf"{_REMOVE}{_COL}(?:'s)?\s+{_KIND}{_RULE}",
    ]),
    (do_remove_all, False, [
        rf"{_REMOVE}(?:all\s+|every\s+)(?:the\s+)?(?:rules?|checks?)\s+(?:from|of|for|on)\s+{_COL}",
        rf"stop\s+checking\s+{_COL}",
    ]),
    (do_one_of, True, [
        rf"{_COL}\s+(?:{_BE}\s+)?(?:one|any)\s+of:?\s+{_VALUES}",
        rf"{_COL}\s+{_MUST}\s+only\s+be\s+{_VALUES}",
        rf"{_SET}allowed\s+values{_OF}{_COL}\s*(?:to|are|=|:)\s*{_VALUES}",
        rf"only\s+allow\s+{_VALUES}\s+(?:in|for)\s+{_COL}",
    ]),
    (do_remove_values, False, [
        rf"(?:remove|delete|drop|disallow)\s+{_SOME}\s+(?:from|in)\s+{_VALUE_WORDS}{_COL}",
    ]),
    (do_add_values, False, [
        rf"(?:add|allow|permit|accept)\s+{_SOME}\s+(?:to|in|for)\s+{_VALUE_WORDS}{_COL}",
        rf"{_COL}\s+(?:can|may)\s+also\s+be\s+{_VALUES}",
    ]),
    (do_maximum, True, _limit(r"(?:max|maximum|upper\s+limit)", r"(?:at\s+most|no\s+more\s+than|up\s+to|<=)")),
    (do_minimum, True, _limit(r"(?:min|minimum|lower\s+limit)", r"(?:at\s+least|no\s+less\s+than|>=)")),
    (do_range, True, [
        rf"{_SET}range{_OF}{_COL}\s*(?:to|is|=|:)?\s*{_A}\s*(?:to|and|-)\s*{_B}",
        rf"{_SET}{_COL}(?:\s+range)?(?:\s+{_BE})?\s+(?:between|from|to)\s+{_A}\s*(?:to|and|-)\s*{_B}",
        rf"{_COL}\s+{_BE}\s+{_A}\s*(?:to|-)\s*{_B}",
    ]),
    (do_optional, False, [
        rf"{_COL}\s+(?:can|may)\s+be\s+{_BLANK}",
        rf"{_COL}\s+is\s+(?:now\s+)?(?:optional|not\s+required)",
        rf"make\s+{_COL}\s+optional",
    ]),
    (do_required, True, [
        rf"{_COL}\s+(?:{_BE}\s+)?(?:now\s+)?(?:required|mandatory|not\s+(?:null|blank|empty)|filled\s+in)",
        rf"{_COL}\s+(?:must\s+not|should\s+not|can\s*not|can't)\s+be\s+{_BLANK}",
        rf"{_COL}\s+{_MUST}\s+(?:always\s+)?have\s+a\s+value",
        rf"make\s+{_COL}\s+(?:required|mandatory)",
        rf"require\s+{_COL}",
    ]),
    (do_repeats, False, [rf"{_COL}\s+(?:can|may)\s+(?:have|contain)\s+duplicates?"]),
    (do_unique, True, [
        rf"{_COL}\s+{_BE}\s+unique",
        rf"make\s+{_COL}\s+unique",
        rf"no\s+duplicates?(?:\s+values?)?\s+(?:allowed\s+)?in\s+{_COL}",
        rf"{_COL}\s+(?:must\s+not|should\s+not|can\s*not|can't)\s+(?:have|contain|allow)\s+(?:duplicates?|repeats?)",
    ]),
    (do_type, True, [
        rf"{_COL}\s+{_BE}\s+(?:an?\s+)?{_TYPE}",
        rf"make\s+{_COL}\s+an?\s+{_TYPE}",
    ]),
    (do_pattern, True, [
        rf"{_COL}\s+{_MUST}\s+(?:match|follow)\s+(?:the\s+)?(?:pattern|format|regex)\s+(?P<pattern>.+)",
        rf"{_SET}(?:pattern|format|regex){_OF}{_COL}\s+to\s+(?P<pattern>.+)",
    ]),
]
_SENTENCES = [(do, new, [re.compile(p, re.I) for p in patterns]) for do, new, patterns in _SENTENCES]


def split_sentences(text):
    """One change per line or sentence. A line that sets a pattern is left
    whole, because a pattern may contain any punctuation."""
    for line in text.splitlines():
        if re.search(r"\b(?:pattern|format|regex)\b", line, re.I):
            parts = [line]
        else:
            parts = re.split(r";|[.](?:\s+|$)", line)
        for part in parts:
            part = re.sub(r"^\s*(?:(?:[-*•]|\d+[.)])\s+)?(?:please\s+)?", "", part, flags=re.I).strip()
            if part:
                yield part


def apply_sentence(sentence, rows):
    """Change rows in place and say what was done, or raise NotUnderstood."""
    reason = ""
    for do, may_be_new, patterns in _SENTENCES:
        for pattern in patterns:
            match = pattern.fullmatch(sentence)
            if not match:
                continue
            try:
                column = find_column(match["col"], rows, may_be_new)
                new = all(row["column_name"] != column for row in rows)
                done = do(rows, column, match)
                return done + (" (a new column)" if new else "")
            except NotUnderstood as error:
                # Another pattern may still fit; keep the first helpful reason.
                reason = reason or str(error)
    raise NotUnderstood(reason or "This was not understood.")


def apply_text(text, rows):
    """(changed rows, [what was done], [(sentence, why not)])."""
    rows = [dict(row) for row in rows]
    done, missed = [], []
    for sentence in split_sentences(text[:MAX_TEXT]):
        try:
            done.append(apply_sentence(sentence, rows))
        except NotUnderstood as error:
            missed.append((sentence, str(error)))
    return rows, done, missed
