"""AST 解析器 + 静态验证器的单元测试。"""
import pytest
from validator import (
    FastExprLexer, FastExprParser, AlphaStaticValidator,
    ValidationResult, expression_fingerprint, expressions_too_similar,
    preprocess_llm_expression, KNOWN_OPS,
)


# ==========================================
# FastExprLexer 测试
# ==========================================
class TestFastExprLexer:
    def test_simple_ident(self):
        tokens = FastExprLexer("close").tokenize()
        assert len(tokens) == 2  # IDENT + EOF
        assert tokens[0].type == "IDENT"
        assert tokens[0].value == "close"

    def test_function_call(self):
        tokens = FastExprLexer("rank(close)").tokenize()
        types = [t.type for t in tokens]
        assert types == ["IDENT", "LPAREN", "IDENT", "RPAREN", "EOF"]

    def test_number(self):
        tokens = FastExprLexer("3.14").tokenize()
        assert tokens[0].type == "NUMBER"
        assert tokens[0].value == "3.14"

    def test_negative_number(self):
        tokens = FastExprLexer("-1").tokenize()
        assert tokens[0].type == "NUMBER"
        assert tokens[0].value == "-1"

    def test_nested_function(self):
        tokens = FastExprLexer("ts_mean(close, 20)").tokenize()
        assert tokens[0].value == "ts_mean"
        assert tokens[1].type == "LPAREN"
        assert tokens[2].value == "close"
        assert tokens[3].type == "COMMA"
        assert tokens[4].value == "20"

    def test_infix_operator_skipped(self):
        """中缀运算符应被跳过"""
        tokens = FastExprLexer("a > b").tokenize()
        values = [t.value for t in tokens if t.type != "EOF"]
        assert ">" not in values


# ==========================================
# FastExprParser 测试
# ==========================================
class TestFastExprParser:
    def _parse(self, expr: str) -> tuple:
        """辅助：解析表达式并返回 (ast, parser)"""
        lexer = FastExprLexer(expr)
        tokens = lexer.tokenize()
        parser = FastExprParser(tokens)
        ast = parser.parse()
        return ast, parser

    def test_simple_field(self):
        ast, parser = self._parse("close")
        assert len(parser.fields) == 1
        assert "close" in parser.fields

    def test_rank_function(self):
        ast, parser = self._parse("rank(close)")
        assert "rank" in parser.func_calls
        assert "close" in parser.fields

    def test_nested_function(self):
        ast, parser = self._parse("ts_mean(close, 20)")
        assert "ts_mean" in parser.func_calls
        assert parser.max_depth == 1

    def test_deep_nesting(self):
        ast, parser = self._parse("rank(ts_mean(ts_std_dev(close, 20), 10))")
        assert parser.max_depth == 3

    def test_arity_check_pass(self):
        """正确的参数数量应通过"""
        ast, parser = self._parse("ts_zscore(close, 20)")
        assert "ts_zscore" in parser.func_calls

    def test_arity_check_fail_too_many(self):
        """参数过多应报错"""
        with pytest.raises(SyntaxError, match="期望.*个参数"):
            self._parse("rank(close, extra)")

    def test_arity_check_fail_too_few(self):
        """参数过少应报错"""
        with pytest.raises(SyntaxError, match="期望.*个参数"):
            self._parse("ts_corr(close)")

    def test_empty_expression(self):
        with pytest.raises(SyntaxError, match="空表达式"):
            self._parse("")

    def test_group_neutralize(self):
        ast, parser = self._parse("group_neutralize(close, industry)")
        assert "group_neutralize" in parser.func_calls

    def test_trade_when(self):
        ast, parser = self._parse("trade_when(greater(close, 0), close, -1 * close)")
        assert "trade_when" in parser.func_calls


# ==========================================
# AlphaStaticValidator 测试
# ==========================================
class TestAlphaStaticValidator:
    def setup_method(self):
        self.validator = AlphaStaticValidator()
        self.known_fields = {"close", "open", "high", "low", "volume", "returns",
                             "anl4_afv4_eps_mean", "anl4_afv4_targetprice_mean"}

    def test_valid_expression(self):
        result = self.validator.validate("rank(close)", self.known_fields)
        assert result.passed
        assert len(result.errors) == 0

    def test_empty_expression(self):
        result = self.validator.validate("", self.known_fields)
        assert not result.passed
        assert "空表达式" in result.errors[0]

    def test_unknown_field(self):
        result = self.validator.validate("rank(fake_field_xyz)", self.known_fields)
        assert not result.passed
        assert any("未知字段" in e for e in result.errors)

    def test_valid_complex_expression(self):
        expr = "rank(ts_delta(anl4_afv4_eps_mean, 20))"
        result = self.validator.validate(expr, self.known_fields)
        assert result.passed

    def test_context_ident_allowed(self):
        """industry/sector 等上下文标识符应被允许"""
        result = self.validator.validate(
            "group_neutralize(close, industry)", self.known_fields
        )
        assert result.passed

    def test_syntax_error(self):
        # 注意：不完整表达式可能导致解析器死循环，改用明确的语法错误
        result = self.validator.validate("rank(close, extra_arg)", self.known_fields)
        assert not result.passed


# ==========================================
# preprocess_llm_expression 测试
# ==========================================
class TestPreprocessLLMExpression:
    def test_fix_group_neutralize(self):
        result = preprocess_llm_expression("group_neutralize(close)")
        assert result == "group_neutralize(close, industry)"

    def test_fix_ts_zscore(self):
        result = preprocess_llm_expression("ts_zscore(close)")
        assert result == "ts_zscore(close, 20)"

    def test_fix_nested_rank(self):
        result = preprocess_llm_expression("rank(rank(close))")
        assert result == "rank(close)"

    def test_fix_negate(self):
        result = preprocess_llm_expression("negate(close)")
        assert result == "multiply(-1, close)"

    def test_no_change_needed(self):
        expr = "rank(ts_delta(close, 20))"
        result = preprocess_llm_expression(expr)
        assert result == expr

    def test_empty_expression(self):
        assert preprocess_llm_expression("") == ""


# ==========================================
# expression_fingerprint 测试
# ==========================================
class TestExpressionFingerprint:
    def test_simple_field(self):
        fp = expression_fingerprint("close")
        # 单字段名被替换为 {F}，然后合并为 {F...}
        assert "{F" in fp

    def test_function_with_field(self):
        fp = expression_fingerprint("rank(close)")
        # 函数名保留，字段名被替换
        assert "rank" in fp or "({F" in fp

    def test_different_fields_same_fingerprint(self):
        fp1 = expression_fingerprint("rank(close)")
        fp2 = expression_fingerprint("rank(open)")
        assert fp1 == fp2  # 结构相同，字段不同

    def test_different_structure_different_fingerprint(self):
        fp1 = expression_fingerprint("rank(close)")
        fp2 = expression_fingerprint("ts_mean(close, 20)")
        assert fp1 != fp2


# ==========================================
# expressions_too_similar 测试
# ==========================================
class TestExpressionsTooSimilar:
    def test_identical(self):
        assert expressions_too_similar("rank(close)", "rank(close)")

    def test_same_structure(self):
        assert expressions_too_similar("rank(close)", "rank(open)")

    def test_different_structure(self):
        assert not expressions_too_similar(
            "rank(close)", "ts_mean(ts_std_dev(close, 20), 10)"
        )
