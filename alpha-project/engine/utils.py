"""
通用工具函数模块 —— 消除跨模块的重复代码模式。

所有函数无外部依赖（仅 stdlib），可安全地被任何模块导入。
"""
from __future__ import annotations

import json
import re
import ast
import os
from typing import Any, Optional

from config import logger


# ── Pattern C: LLM JSON 响应解析（12处重复 → 1处） ──
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?```", re.DOTALL)


def extract_json_from_llm(content: str) -> str:
    """从 LLM 响应中提取纯 JSON 字符串，去掉可能的 markdown 包裹。

    Args:
        content: LLM 原始响应文本

    Returns:
        清理后的 JSON 字符串
    """
    if "```" in content:
        match = _JSON_BLOCK_RE.search(content)
        if match:
            return match.group(1).strip()
    return content


# ── Pattern D: 数据集前缀清理（3处重复 → 1处） ──
_DATASET_PREFIXES = [
    "fundamental6.", "fundamental2.", "analyst4.", "analyst2.",
    "model16.", "model51.", "news12.",
]


def clean_expression_prefix(expr: str) -> str:
    """去掉 LLM 表达式中可能的数据集前缀。

    Args:
        expr: 原始表达式

    Returns:
        清理后的表达式
    """
    for prefix in _DATASET_PREFIXES:
        expr = expr.replace(prefix, "")
    return expr


def clean_expressions_batch(expressions: list[str]) -> list[str]:
    """批量清理表达式列表，过滤非字符串元素。

    Args:
        expressions: 原始表达式列表

    Returns:
        清理后的表达式列表
    """
    return [clean_expression_prefix(e) for e in expressions if isinstance(e, str)]


# ── Pattern B: 黑名单警告构建（3处重复 → 1处） ──
def build_blacklist_warning(
    field_blacklist: dict[str, int],
    threshold: int,
    max_examples: int = 15,
) -> str:
    """构建黑名单警告文本，用于注入 LLM prompt。

    Args:
        field_blacklist: 字段名 → 拒绝次数 的映射
        threshold: 加入黑名单的拒绝次数阈值
        max_examples: 最多展示的示例数

    Returns:
        格式化的警告文本，无黑名单字段时返回空字符串
    """
    bl_count = sum(1 for c in field_blacklist.values() if c >= threshold)
    if bl_count <= 0:
        return ""

    recent_bl = sorted(field_blacklist.items(), key=lambda x: x[1], reverse=True)[:max_examples]
    bl_examples = [f for f, c in recent_bl if c >= threshold]
    return f"""
## ⚠️ 黑名单警告（已确认不存在的字段，共 {bl_count} 个）
以下字段已被 API 反复拒绝，绝对禁止使用：
{', '.join(bl_examples)}

重要：上面给出的字段列表已经是过滤后的安全列表。你【只能】使用列表中的字段。
如果你不确定某个字段是否存在，【不要猜测】，直接使用列表中你确定存在的字段。
"""


# ── Pattern G: 安全的 ast.literal_eval（6处重复 → 1处） ──
def safe_literal_eval(s: Any, default: Any = None) -> Any:
    """安全地将字符串解析为 Python 对象，失败时返回默认值。

    Args:
        s: 待解析的字符串（或其他类型，直接返回 default）
        default: 解析失败时的默认值

    Returns:
        解析结果或默认值
    """
    if not isinstance(s, str):
        return s if s is not None else default
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        return default


# ── Pattern H: 历史文件加载（8处重复 → 1处） ──
def load_history_set(path: str) -> set[str]:
    """从文本文件加载历史记录集合（每行一个条目）。

    Args:
        path: 文件路径

    Returns:
        历史记录集合，文件不存在时返回空集合
    """
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            return set(f.read().splitlines())
    except IOError as e:
        logger.warning(f"加载历史文件失败 {path}: {e}")
        return set()


# ── Pattern E: 任务构造工厂（18处重复 → 1处） ──
def make_task(
    expression: str,
    universe: str = "TOP3000",
    decay: int = 10,
    delay: int = 1,
    neutralization: str = "INDUSTRY",
    track: str = "S1",
    components: Optional[dict] = None,
    truncation: float = 0.08,
) -> dict:
    """构造模拟任务字典，统一格式。

    Args:
        expression: Alpha 表达式
        universe: 股票池
        decay: 衰减参数
        delay: 延迟参数
        neutralization: 中性化方式
        track: 追踪标签
        components: 结构化组件信息
        truncation: 截断值

    Returns:
        标准化的任务字典
    """
    return {
        "expression": expression,
        "universe": universe,
        "decay": decay,
        "delay": delay,
        "neutralization": neutralization,
        "truncation": truncation,
        "track": track,
        "components": components or {
            "field1": None, "field2": None, "field3": None,
            "ts_op": None, "day": None, "cs_op": None,
            "template": None, "dataset_type": None,
            "triple_combo": None, "horizon_pair": None,
            "subgroup_combo": None, "param_combo": None,
        },
    }


# ── Pattern A: 通用 TS 函数单参数修复（6处重复 → 1处） ──
def fix_single_arg_ts_func(func_name: str, default_second_arg: str = "20"):
    """生成一个修复函数，用于补全只有一个参数的 TS 函数调用。

    Args:
        func_name: 函数名（如 "ts_zscore", "ts_rank" 等）
        default_second_arg: 默认的第二参数值

    Returns:
        修复函数，接受 match 对象返回修复后的字符串
    """
    def fixer(match: re.Match) -> str:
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
            return f"{func_name}({inner}, {default_second_arg})"
        return match.group(0)

    return fixer


def apply_ts_fix_loop(expr: str, func_name: str, default_arg: str = "20") -> str:
    """循环修复单参数 TS 函数调用（最多 5 次）。

    Args:
        expr: 表达式
        func_name: 函数名
        default_arg: 默认第二参数

    Returns:
        修复后的表达式
    """
    pattern = re.compile(rf"{func_name}\(([^)]+(?:\([^)]*\))*[^)]*)\)")
    fixer = fix_single_arg_ts_func(func_name, default_arg)
    for _ in range(5):
        new_expr = pattern.sub(fixer, expr)
        if new_expr == expr:
            break
        expr = new_expr
    return expr


# ── Pattern F: 模拟结果处理（8处重复 → 1处） ──
def handle_simulation_result(
    r: dict,
    store_funnel,
    final_threshold: float,
    oos_check_enabled: bool,
    quick_oos_check_fn=None,
    submit_fn=None,
) -> bool:
    """统一的模拟结果处理：阈值检查 → OOS 验证 → 写入漏斗。

    Args:
        r: 模拟结果字典
        store_funnel: ResultStore 实例
        final_threshold: 最终 Sharpe 阈值
        oos_check_enabled: 是否启用 OOS 检查
        quick_oos_check_fn: OOS 检查函数（可选）
        submit_fn: 提交函数（可选）

    Returns:
        是否成功写入漏斗
    """
    if r.get("sharpe", 0) <= final_threshold:
        return False
    if not passes_risk_checks(r):
        return False

    if oos_check_enabled and quick_oos_check_fn:
        if not quick_oos_check_fn(r.get("alpha_id"), r.get("sharpe", 0), r):
            logger.warning(f"[OOS淘汰] IS:{r.get('sharpe', 0):.2f}")
            return False

    if store_funnel.append(r, base_threshold=final_threshold):
        if submit_fn:
            submit_fn(r)
        return True
    return False


def passes_risk_checks(r: dict) -> bool:
    """检查换手率、边际、Fitness 是否在可接受范围内。"""
    from config import Config
    return (
        r.get("turnover", 999) <= Config.MAX_TURNOVER
        and r.get("margin", 0) >= Config.MIN_MARGIN
        and r.get("fitness", 0) >= Config.MIN_FITNESS
    )


# ── 通用工具 ──
def safe_format(template: str, **kwargs) -> Optional[str]:
    """安全的字符串格式化，缺少键时返回 None。

    Args:
        template: 包含 {key} 占位符的模板
        **kwargs: 键值对

    Returns:
        格式化后的字符串，缺少必需键时返回 None
    """
    import string as _string
    needed = {f for _, f, _, _ in _string.Formatter().parse(template) if f}
    filtered = {k: v for k, v in kwargs.items() if k in needed}
    if needed - filtered.keys():
        return None
    return template.format(**filtered)
