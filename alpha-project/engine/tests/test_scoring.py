"""复合评分系统的单元测试。"""
import pytest
from scoring import (
    CompositeScore, compute_composite_score, composite_gate,
    _sigmoid_normalize,
)
from config import Config


class TestSigmoidNormalize:
    def test_at_target(self):
        """值等于目标时应返回约 0.5"""
        result = _sigmoid_normalize(1.0, 1.0)
        assert 0.45 < result < 0.55

    def test_above_target(self):
        """值高于目标时应返回 > 0.5"""
        result = _sigmoid_normalize(2.0, 1.0)
        assert result > 0.5

    def test_below_target(self):
        """值低于目标时应返回 < 0.5"""
        result = _sigmoid_normalize(0.5, 1.0)
        assert result < 0.5

    def test_zero_value(self):
        """值为 0 时应返回较小的值"""
        result = _sigmoid_normalize(0.0, 1.0)
        assert result < 0.3


class TestComputeCompositeScore:
    def test_disabled_scoring(self):
        """禁用评分时降级为 Sharpe-only"""
        original = Config.COMPOSITE_SCORING_ENABLED
        Config.COMPOSITE_SCORING_ENABLED = False
        try:
            r = {"sharpe": 1.0, "fitness": 0.5, "turnover": 0.3, "margin": 0.01}
            cs = compute_composite_score(r, delay=1)
            assert cs.passed
            assert cs.total > 0
        finally:
            Config.COMPOSITE_SCORING_ENABLED = original

    def test_good_alpha(self):
        """优质 alpha 应获得高分"""
        r = {
            "sharpe": 1.5, "fitness": 1.0, "turnover": 0.2,
            "margin": 0.01, "sub_universe_sharpe": 0.5,
            "self_correlation": 0.1,
        }
        cs = compute_composite_score(r, delay=1)
        assert cs.passed
        assert cs.total > 0.5
        assert cs.grade in ("A", "B")

    def test_bad_alpha_low_sharpe(self):
        """低 Sharpe 应被硬门控拒绝"""
        r = {"sharpe": -0.1, "fitness": 0.5, "turnover": 0.3, "margin": 0.01}
        cs = compute_composite_score(r, delay=1)
        assert not cs.passed
        assert cs.grade == "D"

    def test_bad_alpha_high_turnover(self):
        """高换手率应被硬门控拒绝"""
        r = {"sharpe": 1.0, "fitness": 0.5, "turnover": 0.9, "margin": 0.01}
        cs = compute_composite_score(r, delay=1)
        assert not cs.passed

    def test_delay0_stricter(self):
        """delay=0 应比 delay=1 更严格"""
        r = {
            "sharpe": 1.2, "fitness": 0.8, "turnover": 0.2,
            "margin": 0.01, "sub_universe_sharpe": 0.3,
            "self_correlation": 0.1,
        }
        cs_d0 = compute_composite_score(r, delay=0)
        cs_d1 = compute_composite_score(r, delay=1)
        # delay=0 目标更高，所以同样指标下得分更低
        assert cs_d0.sharpe_score <= cs_d1.sharpe_score

    def test_grade_thresholds(self):
        """验证评级阈值"""
        r = {
            "sharpe": 0.1, "fitness": 0.1, "turnover": 0.3,
            "margin": 0.001, "sub_universe_sharpe": 0.0,
            "self_correlation": 0.0,
        }
        cs = compute_composite_score(r, delay=1)
        # 刚过底线的 alpha 应该是低评级
        assert cs.grade in ("C", "D")


class TestCompositeGate:
    def test_pass_gate(self):
        r = {
            "sharpe": 1.5, "fitness": 1.0, "turnover": 0.2,
            "margin": 0.01, "sub_universe_sharpe": 0.5,
            "self_correlation": 0.1,
        }
        passed, cs, reason = composite_gate(r, min_grade="C", delay=1)
        assert passed
        assert reason == ""

    def test_fail_gate_low_grade(self):
        r = {
            "sharpe": 0.1, "fitness": 0.1, "turnover": 0.3,
            "margin": 0.001, "sub_universe_sharpe": 0.0,
            "self_correlation": 0.0,
        }
        passed, cs, reason = composite_gate(r, min_grade="A", delay=1)
        assert not passed
        assert "评级" in reason
