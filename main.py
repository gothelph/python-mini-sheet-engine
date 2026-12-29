"""Evaluate a small CSV sheet with Decimal arithmetic and cell dependencies."""
import argparse
import ast
import csv
import io
import re
import sys
from decimal import Decimal, DecimalException, localcontext
from pathlib import Path

CELL = re.compile(r"([A-Z])([1-9][0-9]{0,2})\Z")
RANGE = re.compile(r"\b([A-Z][1-9][0-9]{0,2})\s*:\s*([A-Z][1-9][0-9]{0,2})\b")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


def depth(node):
    return 1 + max((depth(child) for child in ast.iter_child_nodes(node)), default=0)


class Sheet:
    def __init__(self, rows):
        if not rows or not 1 <= len(rows) <= 100 or not 1 <= len(rows[0]) <= 26:
            raise ValueError("sheet dimensions must be 1..100 rows and 1..26 columns")
        if any(len(row) != len(rows[0]) for row in rows) or any(not isinstance(cell, str) or len(cell) > 256 for row in rows for cell in row):
            raise ValueError("rows must have equal widths; cells are strings up to 256 characters")
        self.rows = rows
        self.cache = {}
        self.stack = []
        self.operations = 0

    def tick(self):
        self.operations += 1
        if self.operations > 200000:
            raise ValueError("evaluation exceeds 200000 operations")

    def position(self, name):
        match = CELL.fullmatch(name)
        if not match:
            raise ValueError(f"invalid cell reference: {name}")
        column, row = ord(match[1]) - ord("A"), int(match[2]) - 1
        if row >= len(self.rows) or column >= len(self.rows[0]):
            raise ValueError(f"cell outside the sheet: {name}")
        return row, column

    @staticmethod
    def checked(value):
        if not isinstance(value, Decimal):
            raise ValueError("a range must be used inside SUM, AVG, MIN or MAX")
        magnitude = value.copy_abs()
        if not value.is_finite() or value != 0 and not Decimal("1e-30") <= magnitude <= Decimal("1e30"):
            raise ValueError("nonzero values must have magnitude 1e-30..1e30")
        return +value

    def resolve(self, name):
        self.tick()
        row, column = self.position(name)
        if name in self.cache:
            return self.cache[name]
        if name in self.stack:
            raise ValueError("dependency cycle: " + " -> ".join([*self.stack, name]))
        if len(self.stack) >= 20:
            raise ValueError("dependency depth exceeds 20")
        self.stack.append(name)
        try:
            text = self.rows[row][column].strip()
            if text.startswith("="):
                expression = RANGE.sub(lambda m: f'RANGE("{m[1]}","{m[2]}")', text[1:].strip())
                try:
                    tree = ast.parse(expression, mode="eval")
                except SyntaxError as error:
                    raise ValueError(f"invalid formula in {name}") from error
                if sum(1 for _ in ast.walk(tree)) > 128 or depth(tree) > 20:
                    raise ValueError("formula exceeds 128 AST nodes or depth 20")
                value = self.checked(self.evaluate(tree.body, expression))
            elif not text:
                value = Decimal(0)
            elif NUMBER.fullmatch(text):
                value = self.checked(Decimal(text))
            else:
                raise ValueError(f"cell {name} must contain a number or formula")
            self.cache[name] = value
            return value
        finally:
            self.stack.pop()

    def evaluate(self, node, source):
        self.tick()
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            text = ast.get_source_segment(source, node)
            if not NUMBER.fullmatch(text):
                raise ValueError("use decimal numeric literals")
            return self.checked(Decimal(text))
        if isinstance(node, ast.Name):
            return self.resolve(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = self.checked(self.evaluate(node.operand, source))
            return self.checked(-value if isinstance(node.op, ast.USub) else value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left = self.checked(self.evaluate(node.left, source))
            right = self.checked(self.evaluate(node.right, source))
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            else:
                result = left / right
            return self.checked(result)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            function = node.func.id
            if function == "RANGE":
                if len(node.args) != 2 or any(not isinstance(arg, ast.Constant) or type(arg.value) is not str for arg in node.args):
                    raise ValueError("invalid range")
                first = self.position(node.args[0].value)
                last = self.position(node.args[1].value)
                if first[0] > last[0] or first[1] > last[1]:
                    raise ValueError("range endpoints must go from top-left to bottom-right")
                return [self.resolve(f"{chr(65 + column)}{row + 1}") for row in range(first[0], last[0] + 1) for column in range(first[1], last[1] + 1)]
            if function in {"SUM", "AVG", "MIN", "MAX"}:
                values = []
                for arg in node.args:
                    value = self.evaluate(arg, source)
                    values.extend(value if isinstance(value, list) else [self.checked(value)])
                if not values:
                    raise ValueError("aggregate needs at least one value")
                result = sum(values, Decimal(0)) if function in {"SUM", "AVG"} else min(values) if function == "MIN" else max(values)
                if function == "AVG":
                    result /= len(values)
                return self.checked(result)
        raise ValueError("unsupported formula syntax")

    def calculate(self):
        with localcontext() as context:
            context.prec = 28
            result = []
            for row in range(len(self.rows)):
                values = []
                for column in range(len(self.rows[0])):
                    number = self.resolve(f"{chr(65 + column)}{row + 1}")
                    text = format(number, "f")
                    if "." in text:
                        text = text.rstrip("0").rstrip(".")
                    values.append("0" if number == 0 else text)
                result.append(values)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        with args.file.open("rb") as source:
            data = source.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("input exceeds 1 MiB")
        rows = [row for row in csv.reader(io.StringIO(data.decode("utf-8-sig")), strict=True) if row]
        result = Sheet(rows).calculate()
        csv.writer(sys.stdout, lineterminator="\n").writerows(result)
    except (OSError, ValueError, csv.Error, DecimalException) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
