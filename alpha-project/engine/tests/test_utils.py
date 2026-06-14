"""通用工具函数的单元测试。"""
import pytest
import tempfile
import os

from utils import (
    extract_json_from_llm, clean_expression_prefix, clean_expressions_batch,
    build_blacklist_warning, safe_literal_eval, load_history_set,
    make_task, fix_single_arg_ts_func, apply_ts_fix_loop,
    passes_risk_checks, safe_format,
)


class TestExtractJsonFromLlm:
    def test_plain_json(self):
        content = '["expr1", "expr2"]'
        assert extract_json_from_llm(content) == content

    def test_markdown_wrapped(self):
        content = '```json\n["expr1", "expr2"]\n```'
        result = extract_json_from_llm(content)
        assert result == '["expr1", "expr2"]'

    def test_markdown_no_lang(self):
        content = '```\n["expr1"]\n```'
        result = extract_json_from_llm(content)
        assert result == '["expr1"]'

    def test_text_before_json(self):
        content = 'Here is the result:\n```json\n["expr1"]\n```'
        result = extract_json_from_llm(content)
        assert result == '["expr1"]'


class TestCleanExpressionPrefix:
    def test_remove_analyst4(self):
        assert clean_expression_prefix("analyst4.close") == "close"

    def test_remove_fundamental6(self):
        assert clean_expression_prefix("fundamental6.pe_ratio") == "pe_ratio"

    def test_no_prefix(self):
        assert clean_expression_prefix("rank(close)") == "rank(close)"

    def test_multiple_prefixes(self):
        result = clean_expression_prefix("rank(analyst4.close, fundamental6.open)")
        assert result == "rank(close, open)"


class TestCleanExpressionsBatch:
    def test_normal_list(self):
        exprs = ["analyst4.close", "rank(open)"]
        result = clean_expressions_batch(exprs)
        assert result == ["close", "rank(open)"]

    def test_filter_non_strings(self):
        exprs = ["close", None, 123, "open"]
        result = clean_expressions_batch(exprs)
        assert result == ["close", "open"]

    def test_empty_list(self):
        assert clean_expressions_batch([]) == []


class TestBuildBlacklistWarning:
    def test_no_blacklisted_fields(self):
        result = build_blacklist_warning({}, threshold=1)
        assert result == ""

    def test_with_blacklisted_fields(self):
        bl = {"fake_field1": 3, "fake_field2": 1, "good_field": 0}
        result = build_blacklist_warning(bl, threshold=1)
        assert "fake_field1" in result
        assert "fake_field2" in result
        assert "good_field" not in result

    def test_max_examples(self):
        bl = {f"field_{i}": i + 1 for i in range(20)}
        result = build_blacklist_warning(bl, threshold=1, max_examples=5)
        assert result.count("field_") <= 5 + 5  # examples + "共 N 个" text


class TestSafeLiteralEval:
    def test_dict_string(self):
        result = safe_literal_eval("{'a': 1}")
        assert result == {"a": 1}

    def test_list_string(self):
        result = safe_literal_eval("[1, 2, 3]")
        assert result == [1, 2, 3]

    def test_invalid_string(self):
        result = safe_literal_eval("not valid python", default={})
        assert result == {}

    def test_non_string_input(self):
        result = safe_literal_eval(42, default=0)
        assert result == 42

    def test_none_input(self):
        result = safe_literal_eval(None, default="fallback")
        assert result == "fallback"


class TestLoadHistorySet:
    def test_existing_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("line1\nline2\nline3\n")
            path = f.name
        try:
            result = load_history_set(path)
            assert result == {"line1", "line2", "line3"}
        finally:
            os.unlink(path)

    def test_nonexistent_file(self):
        result = load_history_set("/nonexistent/path.txt")
        assert result == set()

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
            path = f.name
        try:
            result = load_history_set(path)
            assert result == {""} or result == set()
        finally:
            os.unlink(path)


class TestMakeTask:
    def test_defaults(self):
        task = make_task("rank(close)")
        assert task["expression"] == "rank(close)"
        assert task["universe"] == "TOP3000"
        assert task["decay"] == 10
        assert task["delay"] == 1
        assert task["neutralization"] == "INDUSTRY"
        assert task["track"] == "S1"

    def test_custom_values(self):
        task = make_task(
            "ts_mean(close, 20)",
            universe="TOP500",
            decay=20,
            delay=0,
            neutralization="SECTOR",
            track="S2",
        )
        assert task["universe"] == "TOP500"
        assert task["decay"] == 20
        assert task["delay"] == 0

    def test_components_provided(self):
        comp = {"field1": "close", "field2": "open"}
        task = make_task("rank(close)", components=comp)
        assert task["components"]["field1"] == "close"


class TestApplyTsFixLoop:
    def test_fix_ts_zscore(self):
        result = apply_ts_fix_loop("ts_zscore(close)", "ts_zscore", "20")
        assert result == "ts_zscore(close, 20)"

    def test_already_has_two_args(self):
        expr = "ts_zscore(close, 10)"
        result = apply_ts_fix_loop(expr, "ts_zscore", "20")
        assert result == expr

    def test_no_match(self):
        expr = "rank(close)"
        result = apply_ts_fix_loop(expr, "ts_zscore", "20")
        assert result == expr


class TestPassesRiskChecks:
    def test_pass(self):
        r = {"turnover": 0.3, "margin": 0.01, "fitness": 0.5}
        assert passes_risk_checks(r) is True

    def test_fail_turnover(self):
        r = {"turnover": 0.9, "margin": 0.01, "fitness": 0.5}
        assert passes_risk_checks(r) is False

    def test_fail_margin(self):
        r = {"turnover": 0.3, "margin": 0.0, "fitness": 0.5}
        assert passes_risk_checks(r) is False

    def test_fail_fitness(self):
        r = {"turnover": 0.3, "margin": 0.01, "fitness": 0.01}
        assert passes_risk_checks(r) is False


class TestSafeFormat:
    def test_all_keys_provided(self):
        result = safe_format("{a} and {b}", a="hello", b="world")
        assert result == "hello and world"

    def test_missing_key(self):
        result = safe_format("{a} and {b}", a="hello")
        assert result is None

    def test_extra_keys_ignored(self):
        result = safe_format("{a}", a="hello", b="world")
        assert result == "hello"

    def test_no_placeholders(self):
        result = safe_format("no placeholders", a="hello")
        assert result == "no placeholders"
