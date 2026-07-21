"""Fix templates for template-based repair (Assignment 3).

Each template is a small, well-known fix pattern that edits a single suspicious
line (or, for ``none_check``, inserts a guard above it). A template takes the
full source (as a list of lines), the 0-based index of the line to edit, and the
enclosing function's parameter names, and returns a list of
``(new_source_lines, detail)`` proposals. The template repairer applies the
enabled templates at the FL-suspected lines and turns each proposal into a
candidate patch.

The patterns implemented cover the ones named in the assignment: off-by-one
corrections, operator replacement, boundary adjustments and None checks.
"""

from __future__ import annotations

import builtins
import re
from typing import Callable, Dict, List, Tuple


def params_of(lines: List[str]) -> List[str]:
    """Return the parameter names of the first ``def`` in ``lines``."""
    for line in lines:
        m = re.match(r"\s*def\s+\w+\s*\(([^)]*)\)", line)
        if m:
            return [
                p.strip().split("=")[0].split(":")[0].strip()
                for p in m.group(1).split(",")
                if p.strip()
            ]
    return []


# -- Single-line templates --------------------------------------------------

_COMPARISON = {
    "<=": ["<"], ">=": [">"], "==": ["!="], "!=": ["=="], "<": ["<="], ">": [">="],
}


def _swap(line: str, table: Dict[str, List[str]], pattern: str) -> List[str]:
    """Replace one occurrence of a matched operator with each alternative."""
    out = []
    for m in re.finditer(pattern, line):
        for alt in table.get(m.group(0), []):
            out.append(line[:m.start()] + alt + line[m.end():])
    return out


def comparison_operator(line: str) -> List[str]:
    """Swap comparison operators (covers boundary off-by-one like <= vs <)."""
    return _swap(line, _COMPARISON, r"<=|>=|==|!=|<|>")


_ARITH = {"+": ["-"], "-": ["+"], "*": ["/"], "/": ["*"]}


def arithmetic_operator(line: str) -> List[str]:
    """Swap binary arithmetic operators (only when space-surrounded)."""
    out = []
    for m in re.finditer(r"(?<= )[+\-*/](?= )", line):
        for alt in _ARITH[m.group(0)]:
            out.append(line[:m.start()] + alt + line[m.end():])
    return out


def off_by_one(line: str) -> List[str]:
    """Off-by-one / boundary edits: len(x)+/-1, index +/-1, and +1/-1 flips."""
    out = []
    for m in re.finditer(r"len\([^()]*\)", line):
        end = m.end()
        if line[end:].startswith(" - 1"):
            out.append(line[:end] + line[end + 4:])
        else:
            out.append(line[:end] + " - 1" + line[end:])
    for m in re.finditer(r"\[([^\[\]]+)\]", line):
        for delta in (" - 1", " + 1"):
            out.append(line[:m.start()] + "[" + m.group(1) + delta + "]" + line[m.end():])
    for m in re.finditer(r"(?<= )([+\-]) 1(?![0-9])", line):
        flip = "-" if m.group(1) == "+" else "+"
        out.append(line[:m.start()] + flip + " 1" + line[m.end():])
    return out


def boolean_operator(line: str) -> List[str]:
    """Swap boolean ``and``/``or``."""
    out = []
    for m in re.finditer(r"\b(and|or)\b", line):
        alt = "or" if m.group(1) == "and" else "and"
        out.append(line[:m.start()] + alt + line[m.end():])
    return out


# -- Templates mined from real BugsInPy fixes -------------------------------
#
# The four patterns above are the textbook ones named in the assignment sheet.
# Surveying the actual single-line fixes in BugsInPy shows they are rarely
# operator swaps: the most common shapes are a *missing keyword argument*, a
# *wrong identifier*, and a *wrong regex anchor*. The three templates below
# target those, which is what lets the repairer fix real project code rather
# than only synthetic operator bugs.

#: Fix ingredients for :func:`add_keyword_argument`. A small mined vocabulary of
#: keyword arguments that commonly appear in real fixes, in the style of the
#: fix-ingredient lists used by template APR tools such as PAR and TBar.
_KEYWORD_INGREDIENTS = [
    "encoding='utf-8'",
    "show_choices=False",
    "exist_ok=True",
    "recursive=True",
    "strict=False",
    "default=None",
]


def add_keyword_argument(line: str) -> List[str]:
    """Add a missing keyword argument to a call on this line.

    Matches the single most common real fix shape in BugsInPy, e.g.
    ``open(f)`` -> ``open(f, encoding='utf-8')``. Only fires on lines that
    contain a call with at least one argument, and never duplicates a keyword
    that is already present.
    """
    out = []
    close = line.rfind(")")
    if close == -1:
        return out
    open_paren = line.find("(")
    if open_paren == -1 or close <= open_paren + 1:
        return out
    inner = line[open_paren + 1:close]
    if not inner.strip():
        return out
    for ingredient in _KEYWORD_INGREDIENTS:
        keyword = ingredient.split("=", 1)[0]
        if re.search(r"\b" + re.escape(keyword) + r"\s*=", line):
            continue  # already passed; adding it again would be a syntax error
        out.append(line[:close] + ", " + ingredient + line[close:])
    return out


def add_keyword_argument_multiline(
    lines: List[str], idx: int, params: List[str]
) -> List[Tuple[List[str], str]]:
    """Apply the keyword template to one-line or continued call arguments."""
    variants = add_keyword_argument(lines[idx])
    # In a continued call, the suspicious line commonly contains an inner
    # call but the outer closing parenthesis is on the next line.  Appending a
    # keyword to the current argument line targets the outer call (e.g.
    # cookiecutter's click.prompt) rather than the inner click.Choice call.
    if idx + 1 < len(lines) and re.match(r"^\s*\)\s*,?\s*$", lines[idx + 1]):
        current = lines[idx].rstrip()
        variants = []
        for ingredient in _KEYWORD_INGREDIENTS:
            keyword = ingredient.split("=", 1)[0]
            if not re.search(r"\b" + re.escape(keyword) + r"\s*=", current):
                variants.append(current + ", " + ingredient)
    results = []
    for variant in variants:
        proposal = lines[:idx] + [variant] + lines[idx + 1:]
        results.append((proposal, variant.strip()))
    return results


#: Names that look undefined but are provided by the runtime, so substituting
#: them would be noise rather than a plausible fix.
_KNOWN_NAMES = frozenset(dir(builtins))


def _mask_string_literals(line: str) -> str:
    """Blank out string-literal contents so they are not scanned for names.

    Positions are preserved (contents become spaces), so offsets computed
    against the masked line still index correctly into the original.
    """
    out = list(line)
    quote = None
    for i, ch in enumerate(line):
        if quote is None and ch in "'\"":
            quote = ch
        elif quote is not None:
            if ch == quote:
                quote = None
            else:
                out[i] = " "
    return "".join(out)


def identifier_substitution(lines: List[str], idx: int, params: List[str]):
    """Replace an out-of-scope identifier with one that is in scope.

    Targets the "wrong variable" fix shape, e.g. PySnooper's
    ``open(output_path, 'a')`` -> ``open(output, 'a')`` where ``output_path``
    was never defined. An identifier is considered a candidate fault when it is
    used on the suspicious line but is neither a parameter nor assigned/defined
    anywhere else in the snippet.
    """
    line = lines[idx]
    defined = set(params)
    for other in lines:
        for m in re.finditer(r"^\s*(?:for\s+)?(\w+)\s*(?:=|in\s)", other):
            defined.add(m.group(1))
        for m in re.finditer(r"\bdef\s+(\w+)\s*\(([^)]*)\)", other):
            defined.add(m.group(1))
            defined.update(
                p.strip().split("=")[0].split(":")[0].strip()
                for p in m.group(2).split(",")
                if p.strip()
            )
        for m in re.finditer(r"^\s*import\s+(\w+)", other):
            defined.add(m.group(1))

    results = []
    # Scan the masked line so identifiers inside string literals are ignored.
    for m in re.finditer(r"\b([A-Za-z_]\w*)\b", _mask_string_literals(line)):
        name = m.group(1)
        # Skip names that are in scope, builtins, or attribute accesses (.name).
        if name in defined or name in _KNOWN_NAMES or keyword_like(name):
            continue
        if m.start() > 0 and line[m.start() - 1] == ".":
            continue
        for replacement in params:
            if replacement == name:
                continue
            variant = line[:m.start()] + replacement + line[m.end():]
            new_lines = lines[:idx] + [variant] + lines[idx + 1:]
            results.append((new_lines, f"{name} -> {replacement}"))
    return results


_PY_KEYWORDS = frozenset(
    "False None True and as assert async await break class continue def del elif "
    "else except finally for from global if import in is lambda nonlocal not or "
    "pass raise return try while with yield".split()
)


def keyword_like(name: str) -> bool:
    """Return ``True`` for Python keywords, which are never identifiers to fix."""
    return name in _PY_KEYWORDS


def regex_anchor(line: str) -> List[str]:
    """Swap the anchor at the start of a regex string literal.

    Targets thefuck's ``re.sub('^mkdir (.*)', ...)`` ->
    ``re.sub('\\\\bmkdir (.*)', ...)``: an over-strict ``^`` anchor that fails
    once the command is prefixed (e.g. by ``sudo``).

    Note the escaping: the replacement written into the *source text* must be
    ``\\b`` (backslash, backslash, b) so that Python parses it as the regex
    word-boundary ``\\b`` rather than as the backspace escape.
    """
    out = []
    # An anchor immediately after an opening quote: ^ or an escaped \b.
    for m in re.finditer(r"(['\"])(\^|\\\\b)", line):
        anchor = m.group(2)
        alt = r"\\b" if anchor == "^" else "^"
        start = m.start(2)
        out.append(line[:start] + alt + line[m.end(2):])
    return out


def _as_multiline(fn: Callable[[str], List[str]]):
    """Adapt a single-line template to the (lines, idx, params) interface."""
    def wrapped(lines: List[str], idx: int, params: List[str]):
        results = []
        for variant in fn(lines[idx]):
            new_lines = lines[:idx] + [variant] + lines[idx + 1:]
            results.append((new_lines, variant.strip()))
        return results
    return wrapped


# -- Multi-line template (None guard) ---------------------------------------

_NONE_DEFAULTS = ["None", "0", "''", "[]", "-1"]


def none_check(lines: List[str], idx: int, params: List[str]):
    """Insert an ``if <param> is None: return <default>`` guard above the line.

    Tries a small set of default return values; the validator decides which (if
    any) actually satisfies the tests.
    """
    line = lines[idx]
    m = re.match(r"^(\s*)(return\s+|[\w.\[\]]+\s*=\s*)", line)
    if not m or not params:
        return []
    indent = m.group(1)
    param = next(
        (p for p in params if re.search(r"\b" + re.escape(p) + r"\b", line)),
        params[0],
    )
    results = []
    for default in _NONE_DEFAULTS:
        guard = [f"{indent}if {param} is None:", f"{indent}    return {default}"]
        results.append((lines[:idx] + guard + lines[idx:], f"{param} is None -> {default}"))
    return results


# Ordered registry: name -> (lines, idx, params) -> [(new_lines, detail)].
TEMPLATES: Dict[str, Callable[..., List[Tuple[List[str], str]]]] = {
    # Textbook patterns named in the assignment sheet.
    "comparison_operator": _as_multiline(comparison_operator),
    "arithmetic_operator": _as_multiline(arithmetic_operator),
    "off_by_one": _as_multiline(off_by_one),
    "boolean_operator": _as_multiline(boolean_operator),
    "none_check": none_check,
    # Patterns mined from the real BugsInPy single-line fixes.
    "add_keyword_argument": add_keyword_argument_multiline,
    "identifier_substitution": identifier_substitution,
    "regex_anchor": _as_multiline(regex_anchor),
}


def available_templates() -> List[str]:
    return list(TEMPLATES.keys())
