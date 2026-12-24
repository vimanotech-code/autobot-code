"""Linear-time matching for JSON Schema `pattern` (ECMA-262 regular expressions) supplied by MCP servers.

Python's `re` backtracks, so a server could send a pattern such as `(a+)+$` that takes exponential time. This module
parses the ECMA-262 subset that needs no backtracking and runs it as a Thompson NFA (Pike VM): the work is at most
(program size x string length), and a step budget bounds it further. What cannot be matched that way is refused,
never approximated:

Supported: literals, `.`, classes `[...]` / `[^...]` with ranges, `\\d \\D \\w \\W \\s \\S`, `\\b \\B`, `^ $`,
groups `( )`, `(?: )`, `(?<name> )`, alternation, `* + ? {n} {n,} {n,m}` (greedy or lazy: same yes/no answer),
escapes `\\t \\n \\v \\f \\r \\0 \\cX \\xHH \\uHHHH \\u{...}`, Unicode general categories `\\p{L}` / `\\P{Lu}`.
Refused (PatternError): backreferences, lookahead/lookbehind, inline flags, other `\\p{...}`, unknown letter escapes,
invalid syntax, and patterns too large to compile within the limits below.

Semantics are ECMA-262's: a pattern matches if it matches anywhere in the string (anchors are explicit)."""
from __future__ import annotations

import unicodedata
from functools import lru_cache

MAX_PATTERN_CHARS = 1000
MAX_PROGRAM = 5000  # NFA instructions after expanding counted repetition
MAX_REPEAT = 1000  # largest {n,m} bound
MAX_GROUP_DEPTH = 50
DEFAULT_STEPS = 1_000_000  # NFA state visits for one search


class PatternError(ValueError):
    """The pattern is invalid, uses a feature that cannot be matched safely, or is too large."""


class TooExpensive(Exception):
    """Checking this string would exceed the step budget."""


# ---------------- character predicates ----------------
_LINE_TERMINATORS = "\n\r\u2028\u2029"
_SPACE = set("\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff") | {chr(c) for c in range(0x2000, 0x200b)}


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_word(c: str) -> bool:
    return c == "_" or "0" <= c <= "9" or "a" <= c <= "z" or "A" <= c <= "Z"


def _is_space(c: str) -> bool:
    return c in _SPACE


_CLASS_ESCAPES = {"d": _is_digit, "w": _is_word, "s": _is_space}
_CATEGORY_NAMES = {  # long names of the general categories ECMA-262 accepts
    "Letter": "L", "Cased_Letter": "LC", "Uppercase_Letter": "Lu", "Lowercase_Letter": "Ll", "Titlecase_Letter": "Lt",
    "Modifier_Letter": "Lm", "Other_Letter": "Lo", "Mark": "M", "Nonspacing_Mark": "Mn", "Spacing_Mark": "Mc",
    "Enclosing_Mark": "Me", "Number": "N", "Decimal_Number": "Nd", "Letter_Number": "Nl", "Other_Number": "No",
    "Punctuation": "P", "Connector_Punctuation": "Pc", "Dash_Punctuation": "Pd", "Open_Punctuation": "Ps",
    "Close_Punctuation": "Pe", "Initial_Punctuation": "Pi", "Final_Punctuation": "Pf", "Other_Punctuation": "Po",
    "Symbol": "S", "Math_Symbol": "Sm", "Currency_Symbol": "Sc", "Modifier_Symbol": "Sk", "Other_Symbol": "So",
    "Separator": "Z", "Space_Separator": "Zs", "Line_Separator": "Zl", "Paragraph_Separator": "Zp", "Other": "C",
    "Control": "Cc", "Format": "Cf", "Surrogate": "Cs", "Private_Use": "Co", "Unassigned": "Cn"}
_CATEGORIES = set(_CATEGORY_NAMES.values())


def _category(name: str):
    if name.startswith(("General_Category=", "gc=")):
        name = name.split("=", 1)[1]
    cat = _CATEGORY_NAMES.get(name, name)
    if cat not in _CATEGORIES:
        raise PatternError(f"unsupported Unicode property \\p{{{name}}}")
    if cat == "LC":
        return lambda c: unicodedata.category(c) in ("Lu", "Ll", "Lt")
    if len(cat) == 1:
        return lambda c: unicodedata.category(c)[0] == cat
    return lambda c: unicodedata.category(c) == cat


# ---------------- parser (pattern -> AST) ----------------
# AST nodes: ("set", pred) ("cat", [n]) ("alt", [n]) ("rep", n, lo, hi|None) ("assert", kind) ("empty",)
class _Parser:
    def __init__(self, src: str) -> None:
        self.s, self.i, self.depth = src, 0, 0

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if j < len(self.s) else ""

    def take(self) -> str:
        if self.i >= len(self.s):
            raise PatternError("the pattern ends unexpectedly")
        c = self.s[self.i]
        self.i += 1
        return c

    def parse(self):
        node = self.alternation()
        if self.i < len(self.s):
            raise PatternError(f"unmatched ')' at position {self.i}")
        return node

    def alternation(self):
        branches = [self.sequence()]
        while self.peek() == "|":
            self.i += 1
            branches.append(self.sequence())
        return branches[0] if len(branches) == 1 else ("alt", branches)

    def sequence(self):
        items = []
        while self.peek() not in ("", "|", ")"):
            atom = self.atom()
            q = self.quantifier()
            if q:
                if atom[0] == "assert":
                    raise PatternError("nothing to repeat")
                atom = ("rep", atom, q[0], q[1])
            items.append(atom)
        return ("cat", items) if items else ("empty",)

    def quantifier(self):
        c = self.peek()
        if c and c in "*+?":
            self.i += 1
            q = {"*": (0, None), "+": (1, None), "?": (0, 1)}[c]
        elif c == "{":
            q = self.braces()
            if q is None:
                return None
        else:
            return None
        if self.peek() == "?":  # lazy: same yes/no answer for matching
            self.i += 1
        if self.peek() and self.peek() in "*+?":  # e.g. a** or a???
            raise PatternError("nothing to repeat")
        lo, hi = q
        if lo > MAX_REPEAT or (hi is not None and hi > MAX_REPEAT):
            raise PatternError(f"a repetition count is larger than {MAX_REPEAT}")
        if hi is not None and hi < lo:
            raise PatternError("a repetition range is out of order")
        return q

    def braces(self):
        """{n} {n,} {n,m}; anything else is a literal '{' (as in ECMA-262 without the u flag)."""
        j, s = self.i + 1, self.s

        def digits(k):
            e = k
            while e < len(s) and s[e].isdigit() and s[e].isascii():
                e += 1
            return e
        e = digits(j)
        if e == j:
            return None
        lo = int(s[j:e][:6])
        if e < len(s) and s[e] == "}":
            self.i = e + 1
            return lo, lo
        if e < len(s) and s[e] == ",":
            f = digits(e + 1)
            if f < len(s) and s[f] == "}":
                self.i = f + 1
                return lo, (int(s[e + 1:f][:6]) if f > e + 1 else None)
        return None

    def atom(self):
        c = self.take()
        if c == ".":
            return ("set", lambda ch: ch not in _LINE_TERMINATORS)
        if c == "^":
            return ("assert", "bol")
        if c == "$":
            return ("assert", "eol")
        if c == "(":
            return self.group()
        if c == "[":
            return self.char_class()
        if c == "\\":
            return self.escape()
        if c in "*+?":
            raise PatternError("nothing to repeat")
        if c == "{" and self.braces_at(self.i - 1):
            raise PatternError("nothing to repeat")
        return ("set", _literal(c))

    def braces_at(self, k: int) -> bool:
        save = self.i
        self.i = k
        try:
            return self.braces() is not None
        finally:
            self.i = save

    def group(self):
        self.depth += 1
        if self.depth > MAX_GROUP_DEPTH:
            raise PatternError(f"groups are nested more than {MAX_GROUP_DEPTH} deep")
        if self.peek() == "?":
            nxt = self.peek(1)
            if nxt == ":":
                self.i += 2
            elif nxt == "<" and self.peek(2) not in ("=", "!"):
                end = self.s.find(">", self.i)
                name = self.s[self.i + 2:end] if end > 0 else ""
                if not name or not all(ch.isalnum() or ch in "_$" for ch in name):
                    raise PatternError("invalid group name")
                self.i = end + 1
            elif nxt in ("=", "!") or (nxt == "<" and self.peek(2) in ("=", "!")):
                raise PatternError("lookahead and lookbehind are not supported")
            else:
                raise PatternError("inline flags and other (?...) groups are not supported")
        node = self.alternation()
        if self.peek() != ")":
            raise PatternError("missing ')'")
        self.i += 1
        self.depth -= 1
        return node

    def escape(self):
        c = self.take()
        if c in _CLASS_ESCAPES:
            return ("set", _CLASS_ESCAPES[c])
        if c.lower() in _CLASS_ESCAPES:
            f = _CLASS_ESCAPES[c.lower()]
            return ("set", lambda ch: not f(ch))
        if c == "b":
            return ("assert", "word")
        if c == "B":
            return ("assert", "nonword")
        if c in "pP":
            f = self.property()
            return ("set", f if c == "p" else (lambda ch: not f(ch)))
        return ("set", _literal(self.char_escape(c)))

    def property(self):
        if self.peek() != "{":
            raise PatternError("\\p needs a {property}")
        end = self.s.find("}", self.i)
        if end < 0:
            raise PatternError("missing '}' after \\p{")
        name = self.s[self.i + 1:end]
        self.i = end + 1
        return _category(name)

    def char_escape(self, c: str) -> str:
        """The character a single-character escape stands for (shared by atoms and classes)."""
        simple = {"t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r"}
        if c in simple:
            return simple[c]
        if c == "0":
            if self.peek().isdigit():
                raise PatternError("octal escapes are not supported")
            return "\0"
        if c.isdigit():
            raise PatternError("backreferences are not supported")
        if c == "k":
            raise PatternError("named backreferences are not supported")
        if c == "c":
            letter = self.take()
            if not ("a" <= letter.lower() <= "z"):
                raise PatternError("invalid \\c escape")
            return chr(ord(letter) % 32)
        if c == "x":
            return self.hex_digits(2)
        if c == "u":
            if self.peek() == "{":
                end = self.s.find("}", self.i)
                h = self.s[self.i + 1:end] if end > 0 else ""
                if not h or len(h) > 6 or any(ch not in "0123456789abcdefABCDEF" for ch in h) or int(h, 16) > 0x10FFFF:
                    raise PatternError("invalid \\u{...} escape")
                self.i = end + 1
                return chr(int(h, 16))
            return self.hex_digits(4)
        if c.isalnum() or c == "_":
            raise PatternError(f"unknown escape \\{c}")
        return c  # \. \/ \\ \- and other punctuation stand for themselves

    def hex_digits(self, n: int) -> str:
        h = self.s[self.i:self.i + n]
        if len(h) != n or any(ch not in "0123456789abcdefABCDEF" for ch in h):
            raise PatternError("invalid hexadecimal escape")
        self.i += n
        return chr(int(h, 16))

    def char_class(self):
        negate = self.peek() == "^"
        if negate:
            self.i += 1
        ranges: list[tuple[str, str]] = []
        preds = []
        while True:
            c = self.take()
            if c == "]":
                break
            lo, pred = self.class_atom(c)
            if pred is not None:
                preds.append(pred)
                if self.peek() == "-" and self.peek(1) not in ("]", ""):
                    raise PatternError("a class escape cannot start a range")
                continue
            if self.peek() == "-" and self.peek(1) not in ("]", ""):
                self.i += 1
                hi, hpred = self.class_atom(self.take())
                if hpred is not None:
                    raise PatternError("a class escape cannot end a range")
                if hi < lo:
                    raise PatternError("a character range is out of order")
                ranges.append((lo, hi))
            else:
                ranges.append((lo, lo))

        def member(ch: str) -> bool:
            return any(a <= ch <= b for a, b in ranges) or any(p(ch) for p in preds)
        return ("set", (lambda ch: not member(ch)) if negate else member)

    def class_atom(self, c: str):
        """(char, None) for a character, or (None, predicate) for a class escape such as \\d."""
        if c != "\\":
            return c, None
        e = self.take()
        if e in _CLASS_ESCAPES:
            return None, _CLASS_ESCAPES[e]
        if e.lower() in _CLASS_ESCAPES:
            f = _CLASS_ESCAPES[e.lower()]
            return None, (lambda ch: not f(ch))
        if e in "pP":
            f = self.property()
            return None, (f if e == "p" else (lambda ch: not f(ch)))
        if e == "b":
            return "\b", None
        if e == "-":
            return "-", None
        return self.char_escape(e), None


def _literal(c: str):
    return lambda ch: ch == c


# ---------------- compiler (AST -> NFA program) ----------------
_CHAR, _SPLIT, _JMP, _ASSERT, _MATCH = range(5)


class _Compiler:
    def __init__(self) -> None:
        self.prog: list[list] = []

    def emit(self, *ins) -> int:
        if len(self.prog) >= MAX_PROGRAM:
            raise PatternError("the pattern is too complex to check safely")
        self.prog.append(list(ins))
        return len(self.prog) - 1

    def node(self, n) -> None:
        kind = n[0]
        if kind == "set":
            self.emit(_CHAR, n[1])
        elif kind == "assert":
            self.emit(_ASSERT, n[1])
        elif kind == "empty":
            pass
        elif kind == "cat":
            for x in n[1]:
                self.node(x)
        elif kind == "alt":
            jumps = []
            for x in n[1][:-1]:
                split = self.emit(_SPLIT, None, None)
                self.prog[split][1] = len(self.prog)
                self.node(x)
                jumps.append(self.emit(_JMP, None))
                self.prog[split][2] = len(self.prog)
            self.node(n[1][-1])
            for j in jumps:
                self.prog[j][1] = len(self.prog)
        elif kind == "rep":
            _, x, lo, hi = n
            for _ in range(lo):
                self.node(x)
            if hi is None:  # star: L: split body, out; body; jmp L
                loop = self.emit(_SPLIT, None, None)
                self.prog[loop][1] = len(self.prog)
                self.node(x)
                self.emit(_JMP, loop)
                self.prog[loop][2] = len(self.prog)
            else:
                for _ in range(hi - lo):  # optional copies
                    split = self.emit(_SPLIT, None, None)
                    self.prog[split][1] = len(self.prog)
                    self.node(x)
                    self.prog[split][2] = len(self.prog)


class Pattern:
    def __init__(self, source: str, prog: list[list]) -> None:
        self.source, self.prog = source, prog

    def search(self, text: str, budget: list[int] | None = None) -> bool:
        """True if the pattern matches somewhere in `text`. `budget` is a one-item list of remaining steps, shared
        across calls and decremented; TooExpensive is raised when it runs out."""
        budget = budget if budget is not None else [DEFAULT_STEPS]
        prog, n = self.prog, len(text)

        def add(threads: list[int], seen: set[int], pc: int, i: int) -> bool:
            stack = [pc]
            while stack:
                pc = stack.pop()
                if pc in seen:
                    continue
                seen.add(pc)
                budget[0] -= 1
                if budget[0] < 0:
                    raise TooExpensive
                ins = prog[pc] if pc < len(prog) else (_MATCH,)
                op = ins[0]
                if op == _MATCH:
                    return True
                if op == _CHAR:
                    threads.append(pc)
                elif op == _JMP:
                    stack.append(ins[1])
                elif op == _SPLIT:
                    stack.append(ins[2])
                    stack.append(ins[1])
                elif _holds(ins[1], text, i, n):
                    stack.append(pc + 1)
            return False

        threads: list[int] = []
        seen: set[int] = set()
        for i in range(n + 1):
            if add(threads, seen, 0, i):  # a new attempt starting here (unanchored search)
                return True
            if i == n:
                return False
            ch = text[i]
            nxt: list[int] = []
            nseen: set[int] = set()
            for pc in threads:
                if prog[pc][1](ch) and add(nxt, nseen, pc + 1, i + 1):
                    return True
            threads, seen = nxt, nseen
        return False


def _holds(kind: str, s: str, i: int, n: int) -> bool:
    if kind == "bol":
        return i == 0
    if kind == "eol":
        return i == n
    at_word = (i > 0 and _is_word(s[i - 1])) != (i < n and _is_word(s[i]))
    return at_word if kind == "word" else not at_word


@lru_cache(maxsize=512)
def _compile_cached(source: str) -> Pattern | str:
    try:
        if len(source) > MAX_PATTERN_CHARS:
            raise PatternError(f"the pattern is longer than {MAX_PATTERN_CHARS} characters")
        c = _Compiler()
        c.node(_Parser(source).parse())
        c.emit(_MATCH)
        return Pattern(source, c.prog)
    except PatternError as exc:
        return str(exc)
    except RecursionError:
        return "the pattern is too complex to check safely"


def compile_pattern(source: object) -> Pattern:
    """Compile an ECMA-262 pattern for safe matching, or raise PatternError saying why it cannot be."""
    if not isinstance(source, str):
        raise PatternError("the pattern is not a string")
    result = _compile_cached(source)
    if isinstance(result, str):
        raise PatternError(result)
    return result
