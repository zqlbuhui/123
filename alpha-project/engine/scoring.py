"""
复合评分系统 —— 多维度 Alpha 质量评估。

借鉴 AIAC 2.0 的 multi-objective scoring:
  - 不仅看 Sharpe，综合 Fitness/Turnover/SubUniverse/SelfCorrelation
  - Per-delay 差异化阈值
  - 硬门控：任一维度跌破绝对底线 → 直接淘汰
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from config import Config


@dataclass
class CompositeScore:
    """多维度 Alpha 质量评分结果。"""
    total: float = 0.0
    sharpe_score: float = 0.0
    fitness_score: float = 0.0
    turnover_score: float = 0.0
    subuniv_score: float = 0.0
    selfcorr_score: float = 0.0
    passed: bool = True
    fail_reasons: list[str] = field(default_factory=list)
    grade: str = "C"


def _sigmoid_normalize(value: float, target: float, steepness: float = 3.0) -> float:
    """Sigmoid 归一化：将指标映射到 0-1 区间。

    Args:
        value: 原始值
        target: 目标值（sigmoid 中心点）
        steepness: 陡峭程度

    Returns:
        0-1 之间的归一化分数
    """
    x = (value / max(target, 0.01) - 1.0) * steepness
    return 1.0 / (1.0 + math.exp(-max(min(x, 10), -10)))


def compute_composite_score(r: dict, delay: int = 1) -> CompositeScore:
    """计算多维度复合评分。

    Args:
        r: 模拟结果字典 (sharpe, fitness, turnover, sub_universe_sharpe, self_correlation)
        delay: BRAIN 延迟参数 (0 或 1)

    Returns:
        CompositeScore 对象
    """
    if not Config.COMPOSITE_SCORING_ENABLED:
        s = float(r.get("sharpe", 0) or 0)
        return CompositeScore(
            total=max(0, min(1, (s + 1) / 3)),
            sharpe_score=s,
            passed=(s > 0),
        )

    sharpe = float(r.get("sharpe", 0) or 0)
    fitness = float(r.get("fitness", 0) or 0)
    turnover = float(r.get("turnover", 0) or 0)
    subuniv = float(r.get("sub_universe_sharpe", 0) or 0)
    selfcorr = float(r.get("self_correlation", 0) or 0)
    margin = float(r.get("margin", 0) or 0)

    result = CompositeScore()
    fail_reasons: list[str] = []

    # ── 硬门控检查 ──
    if sharpe < Config.COMPOSITE_SHARPE_HARD_MIN:
        fail_reasons.append(f"Sharpe={sharpe:.2f}<{Config.COMPOSITE_SHARPE_HARD_MIN}")
    if fitness < Config.COMPOSITE_FITNESS_HARD_MIN:
        fail_reasons.append(f"Fitness={fitness:.2f}<{Config.COMPOSITE_FITNESS_HARD_MIN}")
    if turnover > Config.COMPOSITE_TURNOVER_HARD_MAX:
        fail_reasons.append(f"Turnover={turnover:.2f}>{Config.COMPOSITE_TURNOVER_HARD_MAX}")
    if margin < Config.MIN_MARGIN:
        fail_reasons.append(f"Margin={margin:.6f}<{Config.MIN_MARGIN}")

    if fail_reasons:
        result.passed = False
        result.fail_reasons = fail_reasons
        result.grade = "D"
        return result

    # ── Per-delay 差异化目标 ──
    if delay == 0:
        sharpe_target = Config.DELAY0_SHARPE_TARGET
        fitness_target = Config.DELAY0_FITNESS_TARGET
    else:
        sharpe_target = Config.DELAY1_SHARPE_TARGET
        fitness_target = Config.DELAY1_FITNESS_TARGET

    # ── 各维度归一化评分 (0-1) ──
    result.sharpe_score = _sigmoid_normalize(sharpe, sharpe_target, steepness=3.0)
    result.fitness_score = _sigmoid_normalize(fitness, fitness_target, steepness=2.5)
    result.turnover_score = max(
        Config.TURNOVER_SCORE_MIN,
        Config.TURNOVER_SCORE_RANGE * (1.0 - turnover),
    )
    result.subuniv_score = _sigmoid_normalize(
        subuniv, Config.SUBUNIV_SCORE_TARGET, steepness=4.0
    ) if subuniv != 0 else 0.5
    result.selfcorr_score = max(0, 1.0 - abs(selfcorr) / max(Config.SELFCORR_ZERO_THRESHOLD, 0.01))

    # ── 加权总分 ──
    result.total = (
        Config.SCORE_WEIGHT_SHARPE * result.sharpe_score
        + Config.SCORE_WEIGHT_FITNESS * result.fitness_score
        + Config.SCORE_WEIGHT_TURNOVER * result.turnover_score
        + Config.SCORE_WEIGHT_SUBUNIV * result.subuniv_score
        + Config.SCORE_WEIGHT_SELFCORR * result.selfcorr_score
    )

    # ── 评级 ──
    if result.total >= Config.GRADE_THRESHOLDS["A"]:
        result.grade = "A"
    elif result.total >= Config.GRADE_THRESHOLDS["B"]:
        result.grade = "B"
    elif result.total >= Config.GRADE_THRESHOLDS["C"]:
        result.grade = "C"
    else:
        result.grade = "D"

    return result


def composite_gate(
    r: dict, min_grade: str = "C", delay: int = 1
) -> tuple[bool, CompositeScore, str]:
    """复合质量门控。

    Args:
        r: 模拟结果
        min_grade: 最低通过评级
        delay: 延迟参数

    Returns:
        (passed, score, reason)
    """
    cs = compute_composite_score(r, delay)
    if not cs.passed:
        return False, cs, f"硬门控失败: {', '.join(cs.fail_reasons)}"

    grade_order = {"A": 4, "B": 3, "C": 2, "D": 1}
    if grade_order.get(cs.grade, 0) < grade_order.get(min_grade, 0):
        return False, cs, f"评级 {cs.grade} < {min_grade}"

    return True, cs, ""
