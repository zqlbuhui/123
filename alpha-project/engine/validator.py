"""
AST 递归下降解析器 + 静态验证器 + 表达式预处理。

提供 Stage 1 的零 API 消耗静态检查能力。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional, Set

from config import Config, logger
from utils import apply_ts_fix_loop


# ==========================================
# AST 节点类型
# ==========================================
class ASTNode:
    """AST 基类"""
    pass


@dataclass
class LiteralNode(ASTNode):
    value: float
    raw: str


@dataclass
class FieldRefNode(ASTNode):
    name: str


@dataclass
class FuncCallNode(ASTNode):
    name: str
    args: list  # list[ASTNode]


@dataclass
class ValidationResult:
    passed: bool
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


# ==========================================
# 词法分析器
# ==========================================
class Token:
    LPAREN = "LPAREN"
    RPAREN = "RPAREN"
    COMMA = "COMMA"
    NUMBER = "NUMBER"
    IDENT = "IDENT"
    EOF = "EOF"


@dataclass
class TokenObj:
    type: str
    value: str
    pos: int = 0


class FastExprLexer:
    """FASTEXPR 词法分析器"""

    INFIX_SKIP = {">", "<", "=", "!", "&", "|", "*", "/", "+", "%", "^"}

    def __init__(self, source: str):
        self.source = source
        self.pos = 0
        self.length = len(source)

    def _skip_whitespace(self) -> None:
        while self.pos < self.length and self.source[self.pos] in " \t\n\r":
            self.pos += 1

    def _read_number(self) -> str:
        start = self.pos
        if self.pos < self.length and self.source[self.pos] == "-":
            self.pos += 1
        while self.pos < self.length and (
            self.source[self.pos].isdigit() or self.source[self.pos] in ".eE+-"
        ):
            if (
                self.source[self.pos] in "+-"
                and self.pos > start
                and self.source[self.pos - 1] not in "eE"
            ):
                self.pos -= 1
                break
            self.pos += 1
        return self.source[start : self.pos]

    def _read_ident(self) -> str:
        start = self.pos
        while self.pos < self.length and (
            self.source[self.pos].isalnum() or self.source[self.pos] == "_"
        ):
            self.pos += 1
        return self.source[start : self.pos]

    def tokenize(self) -> list[TokenObj]:
        tokens: list[TokenObj] = []
        while self.pos < self.length:
            self._skip_whitespace()
            if self.pos >= self.length:
                break

            ch = self.source[self.pos]

            if ch == "(":
                tokens.append(TokenObj(Token.LPAREN, "(", self.pos))
                self.pos += 1
            elif ch == ")":
                tokens.append(TokenObj(Token.RPAREN, ")", self.pos))
                self.pos += 1
            elif ch == ",":
                tokens.append(TokenObj(Token.COMMA, ",", self.pos))
                self.pos += 1
            elif ch == "-" and self.pos + 1 < self.length and self.source[self.pos + 1].isdigit():
                tokens.append(TokenObj(Token.NUMBER, self._read_number(), self.pos))
            elif ch.isdigit() or ch == ".":
                tokens.append(TokenObj(Token.NUMBER, self._read_number(), self.pos))
            elif ch.isalpha() or ch == "_":
                tokens.append(TokenObj(Token.IDENT, self._read_ident(), self.pos))
            elif ch in self.INFIX_SKIP:
                self.pos += 1
            else:
                self.pos += 1

        tokens.append(TokenObj(Token.EOF, "", self.pos))
        return tokens


# ==========================================
# 递归下降解析器
# ==========================================
class FastExprParser:
    """FASTEXPR 递归下降解析器

    文法:
      program  := expr
      expr     := func_call | NUMBER | IDENT
      func_call := IDENT '(' arg_list ')'
      arg_list := expr (',' expr)*
    """

    FUNC_ARITY: dict[str, Optional[int]] = {
        "rank": 1, "zscore": 1, "normalize": 1, "scale": 1, "winsorize": 1,
        "sign": 1, "abs": 1, "ts_mean": 2, "ts_std_dev": 2, "ts_std": 2,
        "ts_zscore": 2, "ts_rank": 2, "ts_delta": 2, "ts_sum": 2,
        "ts_delay": 2, "ts_decay_linear": 2,
        "ts_quantile": 2, "ts_scale": 2, "signed_power": 2,
        "ts_corr": 3, "ts_covariance": 3,
        "multiply": 2, "divide": 2, "subtract": 2, "add": 2,
        "trade_when": None, "group_neutralize": 2, "group_mean": 2,
        "group_rank": 2, "group_zscore": 2, "if_else": 3,
        "ts_backfill": 2, "densify": 3, "ts_decay": 2,
        "inverse": 1, "reverse": 1, "hump": 1, "sigmoid": 1, "log": 1,
        "power": 1, "market": 1,
        "industry": 0, "sector": 0, "subindustry": 0,
    }

    LOOKAHEAD_CHECKS = {
        "ts_delay": (1, lambda v: isinstance(v, LiteralNode) and v.value < 0),
    }

    def __init__(self, tokens: list[TokenObj]):
        self.tokens = tokens
        self.pos = 0
        self.fields: set[str] = set()
        self.func_calls: set[str] = set()
        self.max_depth = 0

    def _peek(self) -> TokenObj:
        return self.tokens[self.pos]

    def _consume(self, expected_type: Optional[str] = None) -> TokenObj:
        token = self.tokens[self.pos]
        if expected_type and token.type != expected_type:
            raise SyntaxError(
                f"位置 {token.pos}: 期望 {expected_type}, "
                f"实际 {token.type}('{token.value}')"
            )
        self.pos += 1
        return token

    def parse(self) -> ASTNode:
        """入口：解析完整表达式"""
        if not self.tokens or (
            len(self.tokens) == 1 and self.tokens[0].type == Token.EOF
        ):
            raise SyntaxError("空表达式")
        ast = self._parse_expr(0)
        if self._peek().type != Token.EOF:
            token = self._peek()
            raise SyntaxError(f"位置 {token.pos}: 多余的 token '{token.value}'")
        return ast

    def _parse_expr(self, depth: int) -> ASTNode:
        self.max_depth = max(self.max_depth, depth)
        if depth > Config.PARSER_MAX_NEST_DEPTH:
            raise SyntaxError(
                f"嵌套深度 {depth} 超过上限 {Config.PARSER_MAX_NEST_DEPTH}"
            )

        while self._peek().type == Token.NUMBER:
            self._consume(Token.NUMBER)
            if self._peek().type in (Token.COMMA, Token.RPAREN):
                return LiteralNode(value=0, raw="skipped")

        token = self._peek()

        if token.type == Token.NUMBER:
            self._consume(Token.NUMBER)
            try:
                val = float(token.value)
            except ValueError:
                val = 0.0
            return LiteralNode(value=val, raw=token.value)

        if token.type == Token.IDENT:
            name = token.value.lower()
            self._consume(Token.IDENT)

            if self._peek().type == Token.LPAREN:
                self._consume(Token.LPAREN)
                self.func_calls.add(name)
                args = self._parse_arg_list(depth + 1)
                self._consume(Token.RPAREN)

                expected_arity = self.FUNC_ARITY.get(name)
                if expected_arity is not None and len(args) != expected_arity:
                    if len(args) > expected_arity:
                        raise SyntaxError(
                            f"函数 '{name}' 期望 {expected_arity} 个参数，"
                            f"实际传入 {len(args)} 个（多余参数会导致 API 拒收）"
                        )
                    if len(args) < expected_arity:
                        raise SyntaxError(
                            f"函数 '{name}' 期望 {expected_arity} 个参数，"
                            f"实际传入 {len(args)} 个"
                        )

                if name in self.LOOKAHEAD_CHECKS:
                    arg_idx, check_fn = self.LOOKAHEAD_CHECKS[name]
                    if arg_idx < len(args) and check_fn(args[arg_idx]):
                        raise SyntaxError(
                            f"检测到未来函数: '{name}' 第 {arg_idx + 1} "
                            f"个参数使用了负值（look-ahead bias）"
                        )

                return FuncCallNode(name=name, args=args)

            self.fields.add(name)
            return FieldRefNode(name=name)

        if token.type in (Token.EOF, Token.COMMA, Token.RPAREN):
            return LiteralNode(value=0, raw="placeholder")

        raise SyntaxError(
            f"位置 {token.pos}: 意外的 token '{token.value}' (类型: {token.type})"
        )

    def _parse_arg_list(self, depth: int) -> list[ASTNode]:
        args: list[ASTNode] = []
        if self._peek().type == Token.RPAREN:
            return args

        args.append(self._parse_expr(depth))

        while True:
            while self._peek().type == Token.NUMBER:
                self._consume(Token.NUMBER)

            if self._peek().type == Token.COMMA:
                self._consume(Token.COMMA)
                while self._peek().type == Token.NUMBER:
                    self._consume(Token.NUMBER)
                args.append(self._parse_expr(depth))
                continue

            if self._peek().type == Token.RPAREN:
                break

            skip_paren_depth = 0
            while self.pos < len(self.tokens) - 1:
                t = self._peek()
                if t.type == Token.LPAREN:
                    skip_paren_depth += 1
                elif t.type == Token.RPAREN:
                    if skip_paren_depth == 0:
                        break
                    skip_paren_depth -= 1
                elif t.type == Token.COMMA and skip_paren_depth == 0:
                    break
                elif t.type == Token.EOF:
                    break
                self.pos += 1

        return args


# ==========================================
# 已知合法算子集合
# ==========================================
KNOWN_OPS: set[str] = {
    "rank", "zscore", "normalize", "scale", "winsorize",
    "ts_mean", "ts_std", "ts_std_dev", "ts_rank", "ts_delta",
    "ts_corr", "ts_sum", "ts_zscore", "ts_decay", "ts_decay_linear",
    "ts_delay", "ts_quantile", "ts_scale",
    "group_mean", "group_rank", "group_zscore", "group_neutralize",
    "multiply", "divide", "subtract", "add", "sign", "abs",
    "trade_when", "signed_power",
    "industry", "sector", "subindustry", "if_else",
    "inverse", "reverse", "hump", "power", "market",
    "sigmoid", "log", "greater", "less", "greater_or_equal", "less_or_equal",
}


# ==========================================
# 表达式预处理器
# ==========================================
def preprocess_llm_expression(
    expr: str, available_fields: Optional[Set[str]] = None
) -> str:
    """预处理 LLM 生成的表达式，修复常见错误模式。

    修复规则：
    1. group_neutralize(x) → group_neutralize(x, industry)
    2. ts_zscore(x) → ts_zscore(x, 20)
    3. rank(rank(x)) → rank(x)
    4. negate(x) → multiply(-1, x)
    5. ts_product → product
    6-10. 补全 ts_rank/ts_delta/ts_mean/ts_std_dev 的单参数调用
    11. 模糊匹配修正字段名
    """
    if not expr:
        return expr

    # 规则 1: group_neutralize(x) → group_neutralize(x, industry)
    def _fix_group_neutralize(match: re.Match) -> str:
        inner = match.group(1)
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f"group_neutralize({inner}, industry)"
        return match.group(0)

    _GN_RE = re.compile(r"group_neutralize\(([^)]+(?:\([^)]*\))*[^)]*)\)")
    for _ in range(Config.PREPROCESS_MAX_FIX_ITERATIONS):
        new_expr = _GN_RE.sub(_fix_group_neutralize, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 2-10: 使用通用 TS 函数修复器
    expr = apply_ts_fix_loop(expr, "ts_zscore", "20")
    expr = apply_ts_fix_loop(expr, "ts_rank", "20")
    expr = apply_ts_fix_loop(expr, "ts_delta", "20")
    expr = apply_ts_fix_loop(expr, "ts_mean", "20")
    expr = apply_ts_fix_loop(expr, "ts_std_dev", "20")

    # 规则 3: rank(rank(x)) → rank(x)
    expr = _unwrap_nested_rank(expr)

    # 规则 4: negate(x) → multiply(-1, x)
    expr = re.sub(r"\bnegate\(", "multiply(-1, ", expr)

    # 规则 5: ts_product → product
    expr = re.sub(r"\bts_product\b", "product", expr)

    # 规则 11: 模糊匹配修正字段名
    if available_fields and isinstance(available_fields, (set, list, frozenset)):
        expr = _fuzzy_fix_fields(expr, available_fields)

    return expr


def _unwrap_nested_rank(e: str) -> str:
    """递归展开 rank(rank(...)) / zscore(zscore(...)) 等同类嵌套"""
    changed = True
    while changed:
        changed = False
        for op in ("rank", "zscore", "normalize", "scale", "winsorize"):
            prefix = op + "("
            if not e.startswith(prefix):
                continue
            depth = 0
            end = -1
            for i, ch in enumerate(e):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            if end < 0:
                continue
            inner = e[len(prefix) : end]
            if inner.startswith(prefix) and inner.endswith(")"):
                e = inner
                changed = True
    return e


_FIELD_TOKEN_RE = re.compile(r"\b([a-zA-Z_]\w*)\b")
_FIELD_OP_WHITELIST = {
    "true", "false", "True", "False", "None",
    "industry", "sector", "subindustry", "market",
}


def _fuzzy_fix_fields(expr: str, available_fields) -> str:
    """尝试模糊匹配修正表达式中的未知字段名。"""
    field_set = set(available_fields) if not isinstance(available_fields, set) else available_fields
    tokens = set(_FIELD_TOKEN_RE.findall(expr))
    unknown = set()
    for tok in tokens:
        if tok in KNOWN_OPS or tok in field_set or tok.isdigit():
            continue
        if tok in _FIELD_OP_WHITELIST:
            continue
        unknown.add(tok)

    if not unknown:
        return expr

    replacements: dict[str, str] = {}
    for bad_field in unknown:
        prefix = bad_field[:15] if len(bad_field) > 15 else bad_field
        candidates = [f for f in field_set if prefix in f and f != bad_field]
        if candidates:
            replacements[bad_field] = min(candidates, key=len)
        else:
            short = bad_field[:8]
            candidates = [f for f in field_set if f.startswith(short)]
            if candidates:
                replacements[bad_field] = min(candidates, key=len)

    for bad, good in replacements.items():
        expr = re.sub(r"\b" + re.escape(bad) + r"\b", good, expr)

    return expr


# ==========================================
# 维度推断（用于结构级校验）
# ==========================================
_DIMENSION_RULES: dict[str, str] = {
    "pe": "valuation", "pb": "valuation", "ps": "valuation",
    "ev": "valuation", "yield": "valuation", "cap": "size",
    "growth": "growth", "inc": "growth", "delta": "growth",
    "roe": "quality", "roa": "quality", "margin": "quality",
    "debt": "quality", "cash": "quality", "profit": "quality",
    "close": "price", "open": "price", "high": "price",
    "low": "price", "volume": "volume", "returns": "momentum",
}


def infer_field_dimension(field_name: str) -> str:
    """推断字段的金融维度。"""
    name_lower = field_name.lower()
    for keyword, dimension in _DIMENSION_RULES.items():
        if keyword in name_lower:
            return dimension
    return "other"


def _propagate_dimension(op_name: str, arg_dims: list[str]) -> str:
    """根据算子传播维度信息。"""
    if op_name in ("rank", "zscore", "scale", "winsorize"):
        return arg_dims[0] if arg_dims else "other"
    if op_name in ("ts_mean", "ts_std_dev", "ts_rank", "ts_delta", "ts_sum"):
        return arg_dims[0] if arg_dims else "other"
    if op_name in ("divide", "subtract", "add"):
        return arg_dims[0] if arg_dims else "other"
    if op_name == "multiply":
        return "composite"
    return "other"


# ==========================================
# 表达式指纹（结构骨架提取）
# ==========================================
_FINGERPRINT_FIELD_RE = re.compile(r"\b[a-z_][a-z0-9_]{2,}\b", re.IGNORECASE)


def expression_fingerprint(expr: str) -> str:
    """提取表达式的结构骨架（替换字段名为占位符）。"""
    skeleton = _FINGERPRINT_FIELD_RE.sub("{F}", expr)
    skeleton = re.sub(r"(\{F\}(,\s*)?)+", "{F...}", skeleton)
    return skeleton


def expressions_too_similar(
    expr1: str, expr2: str, strict: bool = False
) -> bool:
    """检查两个表达式是否结构过于相似。"""
    fp1 = expression_fingerprint(expr1)
    fp2 = expression_fingerprint(expr2)
    if fp1 == fp2:
        return True
    # 简单的 token 重叠率检查
    tokens1 = set(re.findall(r"\w+", fp1))
    tokens2 = set(re.findall(r"\w+", fp2))
    if not tokens1 or not tokens2:
        return False
    overlap = len(tokens1 & tokens2) / max(len(tokens1), len(tokens2))
    if strict:
        return overlap > 0.55
    return overlap > 0.8


# ==========================================
# 静态验证器
# ==========================================
class AlphaStaticValidator:
    """Stage 1: 基于 AST 的表达式静态检查。"""

    CONTEXT_IDENTS = {"sector", "industry", "subindustry", "market"}

    @staticmethod
    def _preprocess_negation(expr: str) -> str:
        """预处理 -(expr) 和 -func(x) 模式。"""
        result = []
        i = 0
        n = len(expr)
        while i < n:
            if expr[i] == "-" and i + 1 < n and expr[i + 1] == "(":
                depth = 1
                j = i + 2
                while j < n and depth > 0:
                    if expr[j] == "(":
                        depth += 1
                    elif expr[j] == ")":
                        depth -= 1
                    j += 1
                inner = expr[i + 1 : j]
                result.append(f"multiply(-1, {inner})")
                i = j
            else:
                result.append(expr[i])
                i += 1
        return "".join(result)

    def validate(self, expr: str, known_fields: Set[str]) -> ValidationResult:
        """执行完整的静态验证。"""
        errors: list[str] = []
        warnings: list[str] = []

        if not expr or not expr.strip():
            return ValidationResult(passed=False, errors=["空表达式"])

        # 预处理负号
        expr = self._preprocess_negation(expr.strip())

        # 词法分析 + 语法解析
        try:
            lexer = FastExprLexer(expr)
            tokens = lexer.tokenize()
            parser = FastExprParser(tokens)
            ast_root = parser.parse()
        except SyntaxError as e:
            return ValidationResult(passed=False, errors=[f"语法错误: {e}"])

        # 收集解析器信息
        if parser.max_depth > Config.PRESIM_MAX_DEPTH:
            errors.append(
                f"嵌套深度 {parser.max_depth} 超过限制 {Config.PRESIM_MAX_DEPTH}"
            )

        # 校验字段名
        for field_name in parser.fields:
            if field_name in self.CONTEXT_IDENTS:
                continue
            if field_name not in known_fields:
                errors.append(f"未知字段: {field_name}")

        # 校验外层归一化
        if isinstance(ast_root, FuncCallNode):
            if ast_root.name not in ("rank", "zscore", "normalize", "scale"):
                warnings.append(f"外层未归一化: {ast_root.name}")

        return ValidationResult(
            passed=len(errors) == 0, errors=errors, warnings=warnings
        )
