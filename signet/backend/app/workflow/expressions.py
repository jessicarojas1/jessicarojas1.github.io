"""Rules and calculated values. Both are interpreted; nothing is ever passed to ``eval``."""

from __future__ import annotations

import ast
import operator
import re
from datetime import date, datetime
from decimal import Decimal, DecimalException
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field


class Rule(BaseModel):
    field: str = Field(max_length=120, pattern=r"^[A-Za-z0-9_.\- ]+$")
    op: Literal[
        "eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "contains", "is_empty",
        "is_not_empty",
    ]  # fmt: skip
    value: Any = None


class Logic(BaseModel):
    match: Literal["all", "any"] = "all"
    rules: list[Annotated[Union[Rule, Logic], Field(union_mode="left_to_right")]] = Field(  # noqa: UP007
        min_length=1, max_length=50
    )


Logic.model_rebuild()


def lookup(context: dict[str, Any], path: str) -> Any:
    node: Any = context
    parts = path.split(".")
    for i, part in enumerate(parts):
        if not isinstance(node, dict):
            return None
        rest = ".".join(parts[i:])
        if rest in node:  # field and metadata names may contain dots
            return node[rest]
        node = node.get(part)
    return node


def _reasonable(value: Decimal) -> bool:
    """1e999999999 is a short text and a gigabyte of digits. Real amounts need far less."""
    return value.is_finite() and abs(value.adjusted()) <= 30 and len(value.as_tuple().digits) <= 60


def number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = Decimal(re.sub(r"[,\s$€£]", "", str(value)))
    except DecimalException:
        return None
    return out if _reasonable(out) else None


def _day(value: Any) -> str | None:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, str) and re.match(r"^\d{4}-\d\d-\d\d", value):
        return value
    return None


def _compare(left: Any, right: Any) -> int | None:
    a, b = number(left), number(right)
    if a is not None and b is not None:
        return (a > b) - (a < b)
    x, y = _day(left), _day(right)
    if x and y:
        x, y = x[: len(y)], y[: len(x)]
        return (x > y) - (x < y)
    return None


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value).strip().casefold()


def _equal(left: Any, right: Any) -> bool:
    order = _compare(left, right)
    return order == 0 if order is not None else _text(left) == _text(right)


def evaluate(logic: Logic, context: dict[str, Any]) -> bool:
    results = (
        evaluate(r, context) if isinstance(r, Logic) else check(r, context) for r in logic.rules
    )
    return all(results) if logic.match == "all" else any(results)


def check(rule: Rule, context: dict[str, Any]) -> bool:
    left, right = lookup(context, rule.field), rule.value
    match rule.op:
        case "is_empty":
            return left in (None, "", [])
        case "is_not_empty":
            return left not in (None, "", [])
        case "eq":
            return _equal(left, right)
        case "ne":
            return not _equal(left, right)
        case "in" | "not_in":
            options = right if isinstance(right, list) else str(right or "").split(",")
            found = any(_equal(left, o) for o in options)
            return found if rule.op == "in" else not found
        case "contains":
            if isinstance(left, list):
                return any(_equal(i, right) for i in left)
            return _text(right) in _text(left)
    order = _compare(left, right)
    if order is None:  # not comparable, so an amount rule cannot pass on a missing amount
        return False
    return {"gt": order > 0, "gte": order >= 0, "lt": order < 0, "lte": order <= 0}[rule.op]


_BIN = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv
}  # fmt: skip
_REF = re.compile(r"\{([^{}]+)\}")


class CalcError(ValueError):
    pass


def parse(formula: str) -> tuple[ast.expr, list[str]]:
    names = _REF.findall(formula)
    source = _REF.sub(lambda m, it=iter(range(len(names))): f"v{next(it)}", formula)
    if len(source) > 500:
        raise CalcError("The formula is too long.")
    try:
        tree = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise CalcError("The formula is not valid.") from exc
    for node in ast.walk(tree):
        ok = isinstance(
            node,
            ast.BinOp | ast.UnaryOp | ast.Name | ast.Constant | ast.Load | ast.Add | ast.Sub
            | ast.Mult | ast.Div | ast.USub | ast.UAdd,
        )  # fmt: skip
        if not ok or (isinstance(node, ast.Constant) and type(node.value) not in (int, float)):
            raise CalcError("Use only numbers, {fields}, + - * / and parentheses.")
        if isinstance(node, ast.Name) and not re.fullmatch(r"v\d+", node.id):
            raise CalcError("Put field names in braces, for example {Quantity}.")
    return tree, names


def calculate(formula: str, values: dict[str, Any]) -> Decimal | None:
    """Result of the formula, or None while an input is missing."""
    tree, names = parse(formula)
    inputs = [number(values.get(n.strip())) for n in names]
    if any(v is None for v in inputs):
        return None

    def run(node: ast.expr) -> Decimal:
        match node:
            case ast.Constant():
                return Decimal(str(node.value))
            case ast.Name():
                return inputs[int(node.id[1:])]  # type: ignore[return-value]
            case ast.UnaryOp():
                value = run(node.operand)
                return -value if isinstance(node.op, ast.USub) else value
            case ast.BinOp():
                return _BIN[type(node.op)](run(node.left), run(node.right))
        raise CalcError("The formula is not valid.")

    try:
        result = run(tree)
        if not _reasonable(result):
            raise CalcError("The result of the formula is too large.")
        return result
    except DecimalException as exc:
        raise CalcError("The formula divides by zero or overflows.") from exc
