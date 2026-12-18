"""A small evaluator for the formulas the statistics tool writes (no spreadsheet program needed in the tests).

It knows exactly what the tool uses: numbers, texts, cell and range references (also on other sheets, with $),
+ - * / > (and unary minus, so '--'), SUM, MAX, SUBTOTAL(9, ...), IF, SUMPRODUCT and EXACT. Anything else raises,
so a new kind of formula is noticed. evaluate_workbook(path) -> {sheet: {cell: value}} of every formula cell.
"""
import re

import openpyxl
from openpyxl.utils import get_column_letter, range_boundaries

TOKEN = re.compile(r"""\s*(?:
    (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?) |
    (?P<str>"(?:[^"]|"")*") |
    (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?) |
    (?P<func>[A-Z][A-Z0-9.]*)\( |
    (?P<op>[-+*/(),>])
)""", re.VERBOSE)


class Evaluator:
    def __init__(self, wb):
        self.wb = wb
        self.memo = {}

    def cell(self, sheet, coord):
        key = (sheet, coord)
        if key not in self.memo:
            v = self.wb[sheet][coord].value
            if isinstance(v, str) and v.startswith("="):
                self.memo[key] = None                 # (a loop would read as empty)
                v = self.formula(sheet, v[1:])
            self.memo[key] = v
        return self.memo[key]

    def formula(self, sheet, text):
        saved = getattr(self, "toks", None), getattr(self, "i", 0), getattr(self, "sheet", None)
        self.toks, self.i, self.sheet = self.tokenize(text), 0, sheet
        try:
            v = self.compare()
            if self.i != len(self.toks):
                raise ValueError(f"cannot read the formula {text!r}")
            return v
        finally:
            self.toks, self.i, self.sheet = saved          # a formula may read another formula cell

    @staticmethod
    def tokenize(text):
        out, pos = [], 0
        text = text.strip()
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m or m.end() == pos:
                raise ValueError(f"unknown part in {text!r} at {pos}")
            kind = m.lastgroup
            out.append((kind, m.group(kind)))
            pos = m.end()
        return out

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, value=None):
        t = self.toks[self.i]
        if value is not None and t[1] != value:
            raise ValueError(f"expected {value}, got {t[1]}")
        self.i += 1
        return t

    def compare(self):
        a = self.additive()
        while self.peek() == ("op", ">"):
            self.take()
            b = self.additive()
            a = num(a) > num(b)
        return a

    def additive(self):
        a = self.term()
        while self.peek()[1] in ("+", "-") and self.peek()[0] == "op":
            op = self.take()[1]
            b = self.term()
            a = vec(a, b, (lambda x, y: x + y) if op == "+" else (lambda x, y: x - y))
        return a

    def term(self):
        a = self.unary()
        while self.peek()[1] in ("*", "/") and self.peek()[0] == "op":
            op = self.take()[1]
            b = self.unary()
            a = vec(a, b, (lambda x, y: x * y) if op == "*" else (lambda x, y: x / y))
        return a

    def unary(self):
        if self.peek() == ("op", "-"):
            self.take()
            v = self.unary()
            return [-num(x) for x in v] if isinstance(v, list) else -num(v)
        return self.atom()

    def atom(self):
        kind, text = self.take()
        if kind == "num":
            return float(text)
        if kind == "str":
            return text[1:-1].replace('""', '"')
        if kind == "ref":
            return self.ref(text)
        if kind == "op" and text == "(":
            v = self.compare()
            self.take(")")
            return v
        if kind == "func":
            args = []
            if self.peek() != ("op", ")"):
                while True:
                    args.append(self.compare())
                    if self.peek() == ("op", ","):
                        self.take()
                        continue
                    break
            self.take(")")
            return self.call(text, args)
        raise ValueError(f"unexpected {text!r}")

    def ref(self, text):
        sheet = self.sheet
        if "!" in text:
            s, text = text.rsplit("!", 1)
            sheet = s[1:-1].replace("''", "'") if s.startswith("'") else s
        text = text.replace("$", "")
        if ":" not in text:
            return self.cell(sheet, text)
        c0, r0, c1, r1 = range_boundaries(text)
        return [self.cell(sheet, f"{get_column_letter(c)}{r}") for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]

    @staticmethod
    def call(name, args):
        if name == "SUM":
            return sum(num(x) for a in args for x in (a if isinstance(a, list) else [a]))
        if name == "MAX":
            return max(num(x) for a in args for x in (a if isinstance(a, list) else [a]))
        if name == "SUBTOTAL":
            if int(args[0]) != 9:
                raise ValueError("only SUBTOTAL(9, ...)")
            return sum(num(x) for a in args[1:] for x in (a if isinstance(a, list) else [a]))
        if name == "IF":
            return args[1] if args[0] else (args[2] if len(args) > 2 else False)
        if name == "EXACT":
            a, b = args
            if isinstance(a, list):
                return [text(x) == text(b) for x in a]
            return text(a) == text(b)
        if name == "SUMPRODUCT":
            n = len(args[0])
            total = 0.0
            for k in range(n):
                p = 1.0
                for a in args:
                    p *= num(a[k])
                total += p
            return total
        raise ValueError(f"function {name} is not known to the test evaluator")


class FormulaError(Exception):
    pass


DIV0 = "#DIV/0!"          # an error value: it travels through the formula; IF may leave it unused


def num(v):
    if v is DIV0:
        raise FormulaError(DIV0)
    if v is None or v == "":
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    raise ValueError(f"not a number: {v!r}")


def text(v):
    """A value as text, as Excel converts it in EXACT: a number in the General format, 15 significant digits
    (1234567890123456 -> '1.23456789012346E+15', 0.1 + 0.2 -> '0.3')."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        f = float(v)
        if f == 0:
            return "0"
        t = f"{f:.15g}"
        if "e" in t:
            m, e = t.split("e")
            return f"{m}E{int(e):+03d}"
        return t
    return str(v)


def vec(a, b, f):
    if a is DIV0 or b is DIV0:
        return DIV0
    if f(2.0, 1.0) == 2.0 and f(1.0, 2.0) == 0.5 and not isinstance(b, list) and num(b) == 0:
        return DIV0                                   # a division by zero
    if isinstance(a, list) or isinstance(b, list):
        n = len(a) if isinstance(a, list) else len(b)
        a = a if isinstance(a, list) else [a] * n
        b = b if isinstance(b, list) else [b] * n
        return [f(num(x), num(y)) for x, y in zip(a, b)]
    return f(num(a), num(b))


def evaluate_workbook(path):
    """{sheet: {cell: value}} of every formula cell of the workbook at path, computed from its other cells."""
    wb = openpyxl.load_workbook(path)
    ev = Evaluator(wb)
    out = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    v = ev.cell(ws.title, c.coordinate)
                    if v is DIV0:
                        raise FormulaError(f"{ws.title}!{c.coordinate} {c.value} gives {DIV0}")
                    out.setdefault(ws.title, {})[c.coordinate] = v
    wb.close()
    return out


def cached_values(path):
    """{sheet: {cell: value}} as saved in the file (what a program that does not calculate shows)."""
    wb = openpyxl.load_workbook(path, data_only=True)
    out = {ws.title: {c.coordinate: c.value for row in ws.iter_rows() for c in row} for ws in wb.worksheets}
    wb.close()
    return out


def same(a, b, rel=1e-9, abs_=1e-9):
    """Two cell values equal (numbers within rounding, '' and None the same)."""
    if a in (None, "") and b in (None, ""):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))
    return a == b

