"""
WorldQuant Brain Alpha 搜索引擎 — 高级技术模块
借鉴 worldquant-manager 的 5 个核心技术：
1. 占位符模板生成（解决 LLM 字段幻觉）
2. 横向移动（好 Alpha 的高效扩展）
3. 模板相似度检测（避免重复模拟）
4. Thompson Sampling（替代 UCB 选择）
5. 错误知识持久化（系统越跑越聪明）
"""

import os
import re
import json
import math
import random
import sqlite3
import hashlib
from collections import defaultdict
from difflib import SequenceMatcher
from datetime import datetime


# ═══════════════════════════════════════════════════════════════
# 1. 占位符模板生成 (Placeholder-Based Template Generation)
# ═══════════════════════════════════════════════════════════════

class PlaceholderGenerator:
    """
    LLM 生成时用 DATA_FIELD_1, DATA_FIELD_2 等占位符，
    然后用真实字段替换。消除 LLM 字段名幻觉。

    流程：
    1. 从知识库获取可用字段列表
    2. LLM 生成含占位符的表达式：rank(ts_delta(DATA_FIELD_1, 20))
    3. 系统用真实字段替换占位符：rank(ts_delta(anl4_eps_diluted_net, 20))
    """

    def __init__(self, fields_list):
        """
        Args:
            fields_list: 可用字段列表 ['anl4_eps_diluted_net', 'close', ...]
        """
        self.fields = list(fields_list)
        self.field_categories = self._categorize_fields()

    def _categorize_fields(self):
        """将字段按类别分组"""
        categories = defaultdict(list)
        for f in self.fields:
            if f.startswith('anl4_'):
                if 'eps' in f or 'earning' in f:
                    categories['earnings_estimate'].append(f)
                elif 'sales' in f or 'rev' in f:
                    categories['sales_estimate'].append(f)
                elif 'cash' in f or 'fcf' in f or 'cfps' in f:
                    categories['cashflow_estimate'].append(f)
                elif 'recommend' in f or 'rating' in f:
                    categories['analyst_rating'].append(f)
                elif 'std' in f or 'high' in f or 'low' in f:
                    categories['estimate_dispersion'].append(f)
                elif 'actual' in f or 'surprise' in f:
                    categories['actual_vs_estimate'].append(f)
                elif 'target' in f:
                    categories['target_price'].append(f)
                else:
                    categories['analyst_other'].append(f)
            elif f in ('close', 'open', 'high', 'low', 'volume', 'returns'):
                categories['price'].append(f)
            elif f.startswith('fundamental6_') or f.startswith('fnd_'):
                categories['fundamental'].append(f)
            else:
                categories['other'].append(f)
        return categories

    def get_placeholder_prompt(self, n_fields=2):
        """
        生成给 LLM 的占位符 prompt 片段。

        Returns:
            str: prompt 文本，告诉 LLM 用占位符
        """
        placeholders = [f"DATA_FIELD_{i+1}" for i in range(n_fields)]
        return f"""
<placeholder_generation>
你必须使用以下占位符来引用数据字段，不要使用真实字段名：
{', '.join(placeholders)}

示例：
- rank(ts_delta(DATA_FIELD_1, 20))
- group_neutralize(rank(DATA_FIELD_1), SUBINDUSTRY)
- divide(DATA_FIELD_1, add(DATA_FIELD_2, 0.001))

这些占位符将在后续被替换为真实字段。
</placeholder_generation>"""

    def replace_placeholders(self, expression, strategy='category_match'):
        """
        将占位符替换为真实字段。

        Args:
            expression: 含占位符的表达式
            strategy: 替换策略
                - 'random': 随机选择
                - 'category_match': 根据表达式语境选择匹配类别
                - 'ucb_score': 用 UCB 分数选择最优字段

        Returns:
            list[str]: 替换后的表达式列表（多个变体）
        """
        # 提取占位符
        placeholders = sorted(set(re.findall(r'DATA_FIELD_\d+', expression)),
                              key=lambda x: int(x.split('_')[-1]))

        if not placeholders:
            return [expression]

        if strategy == 'random':
            return self._replace_random(expression, placeholders)
        elif strategy == 'category_match':
            return self._replace_category_match(expression, placeholders)
        else:
            return self._replace_random(expression, placeholders)

    def _replace_random(self, expression, placeholders):
        """随机替换占位符，生成多个变体"""
        variants = []
        for _ in range(5):  # 生成 5 个变体
            expr = expression
            for ph in placeholders:
                field = random.choice(self.fields)
                expr = expr.replace(ph, field, 1)
            variants.append(expr)
        return variants

    def _replace_category_match(self, expression, placeholders):
        """根据表达式上下文选择匹配类别的字段"""
        # 分析表达式中的算子，推断合适的字段类别
        expr_lower = expression.lower()

        preferred_category = 'other'
        if 'anl' in expr_lower or 'eps' in expr_lower or 'est' in expr_lower:
            preferred_category = 'earnings_estimate'
        elif 'close' in expr_lower or 'price' in expr_lower:
            preferred_category = 'price'
        elif 'group_neutralize' in expr_lower:
            preferred_category = random.choice(['earnings_estimate', 'sales_estimate', 'analyst_rating'])

        # 优先从匹配类别选，不足则从全量选
        preferred_fields = self.field_categories.get(preferred_category, [])
        if len(preferred_fields) < len(placeholders):
            preferred_fields = self.fields

        variants = []
        for _ in range(5):
            expr = expression
            used = set()
            for ph in placeholders:
                available = [f for f in preferred_fields if f not in used]
                if not available:
                    available = [f for f in self.fields if f not in used]
                field = random.choice(available)
                used.add(field)
                expr = expr.replace(ph, field, 1)
            variants.append(expr)
        return variants


# ═══════════════════════════════════════════════════════════════
# 2. 横向移动 (Lateral Movement)
# ═══════════════════════════════════════════════════════════════

class LateralMovement:
    """
    当找到一个好 Alpha 时，系统性地探索其"邻居"：
    - 参数变体（窗口期 ±50%）
    - 算子替换（同族算子互换）
    - 包装叠加（加 winsorize/zscore/ts_backfill）
    - 中性化扫描（不同中性化方式）
    """

    # 同族算子映射
    OPERATOR_FAMILIES = {
        'ts_delta': ['ts_rank', 'ts_zscore', 'ts_corr'],
        'ts_rank': ['ts_delta', 'ts_zscore'],
        'ts_zscore': ['ts_delta', 'ts_rank'],
        'ts_mean': ['ts_sum', 'ts_product'],
        'ts_sum': ['ts_mean', 'ts_product'],
        'ts_std_dev': ['ts_mean'],
        'rank': ['zscore', 'normalize'],
        'zscore': ['rank', 'normalize'],
        'normalize': ['rank', 'zscore'],
        'log': ['abs', 'sqrt'],
        'abs': ['log', 'sqrt'],
        'negate': [],  # negate 特殊处理
    }

    # 包装算子
    WRAPPERS = [
        'zscore({})',
        'rank({})',
        'winsorize({}, std=4)',
        'ts_backfill({}, 5)',
        'abs({})',
        'negate({})',
    ]

    NEUTRALIZATIONS = ['INDUSTRY', 'SUBINDUSTRY', 'SECTOR', 'MARKET', 'NONE']

    def __init__(self, field_categories=None):
        self.field_categories = field_categories or {}

    def generate_variants(self, expression, current_sharpe=0, max_variants=20):
        """
        为一个好 Alpha 生成横向变体。

        Args:
            expression: 原始表达式
            current_sharpe: 当前 Sharpe（用于判断值不值得扩展）
            max_variants: 最大变体数

        Returns:
            list[dict]: 变体列表，每个含 expression 和 variant_type
        """
        variants = []

        # 1. 参数变体
        variants.extend(self._parameter_variants(expression))

        # 2. 算子替换
        variants.extend(self._operator_swap(expression))

        # 3. 包装叠加
        variants.extend(self._wrapper_addition(expression))

        # 4. 中性化扫描
        variants.extend(self._neutralization_scan(expression))

        # 去重
        seen = set()
        unique = []
        for v in variants:
            expr = v['expression']
            if expr not in seen and expr != expression:
                seen.add(expr)
                unique.append(v)

        return unique[:max_variants]

    def _parameter_variants(self, expression):
        """提取数字参数并生成 ±50% 的变体"""
        variants = []
        # 匹配函数中的数字参数：ts_delta(x, 20) 中的 20
        pattern = r'(\w+)\(([^)]*?)(\d+)([^)]*?)\)'
        matches = list(re.finditer(pattern, expression))

        for m in matches:
            num = int(m.group(3))
            func_name = m.group(1)

            # 只对常见窗口参数做变体
            if func_name in ('ts_delta', 'ts_rank', 'ts_zscore', 'ts_mean',
                             'ts_std_dev', 'ts_sum', 'ts_product', 'ts_corr',
                             'ts_decay_linear', 'ts_delay'):
                for new_num in [max(2, num // 2), max(2, int(num * 0.75)),
                                int(num * 1.25), int(num * 1.5), int(num * 2)]:
                    if new_num != num and 2 <= new_num <= 252:
                        new_expr = expression[:m.start(3)] + str(new_num) + expression[m.end(3):]
                        variants.append({
                            'expression': new_expr,
                            'variant_type': f'param_{func_name}_{num}→{new_num}',
                        })

        return variants

    def _operator_swap(self, expression):
        """将算子替换为同族算子"""
        variants = []
        for op, alternatives in self.OPERATOR_FAMILIES.items():
            if op + '(' in expression:
                for alt in alternatives:
                    # 简单替换：只替换第一个出现的
                    new_expr = expression.replace(op + '(', alt + '(', 1)
                    if new_expr != expression:
                        variants.append({
                            'expression': new_expr,
                            'variant_type': f'op_swap_{op}→{alt}',
                        })
        return variants

    def _wrapper_addition(self, expression):
        """在表达式外层添加包装算子"""
        variants = []
        for wrapper in self.WRAPPERS:
            try:
                new_expr = wrapper.format(expression)
                # 基本合法性检查：括号匹配
                if new_expr.count('(') == new_expr.count(')'):
                    variants.append({
                        'expression': new_expr,
                        'variant_type': f'wrap_{wrapper.split("(")[0]}',
                    })
            except (IndexError, KeyError):
                continue
        return variants

    def _neutralization_scan(self, expression):
        """生成不同中性化方式的变体"""
        variants = []
        # 检查是否已有 group_neutralize
        if 'group_neutralize' in expression:
            # 替换中性化方式
            for neut in self.NEUTRALIZATIONS:
                new_expr = re.sub(
                    r'group_neutralize\(([^,]+),\s*\w+\)',
                    f'group_neutralize(\\1, {neut})',
                    expression
                )
                if new_expr != expression:
                    variants.append({
                        'expression': new_expr,
                        'variant_type': f'neut_{neut}',
                    })
        else:
            # 添加中性化
            for neut in self.NEUTRALIZATIONS[:3]:  # 只试前 3 个
                variants.append({
                    'expression': f'group_neutralize({expression}, {neut})',
                    'variant_type': f'add_neut_{neut}',
                })
        return variants


# ═══════════════════════════════════════════════════════════════
# 3. 模板相似度检测 (Template Similarity Detection)
# ═══════════════════════════════════════════════════════════════

class TemplateSimilarityChecker:
    """
    4 维加权检测模板相似度，避免重复模拟。

    权重：
    - 字符串相似度 40%
    - 算子重叠度 30%
    - 字段重叠度 20%
    - 结构相似度 10%

    关键创新：占位符归一化
    rank(ts_delta(x, 20)) 和 ts_rank(ts_delta(x, 20))
    → 归一化为 OP_A(OP_B(DATA_A, N)) → 判定为相似
    """

    WEIGHTS = {'string': 0.4, 'operator': 0.3, 'field': 0.2, 'structure': 0.1}

    def __init__(self, threshold=0.75):
        """
        Args:
            threshold: 相似度阈值，超过则判定为重复
        """
        self.threshold = threshold
        self.seen_fingerprints = set()
        self.seen_expressions = {}

    def is_duplicate(self, expression, existing_expressions=None):
        """
        检查表达式是否与已有表达式重复。

        Args:
            expression: 待检查的表达式
            existing_expressions: 已有表达式列表（可选）

        Returns:
            tuple[bool, float, str]: (是否重复, 相似度, 最相似的表达式)
        """
        # 1. 快速指纹检查
        fingerprint = self._normalize(expression)
        if fingerprint in self.seen_fingerprints:
            return True, 1.0, fingerprint

        # 2. 与已有表达式逐一比较
        if existing_expressions:
            best_sim = 0
            best_match = ''
            for existing in existing_expressions:
                sim = self._compute_similarity(expression, existing)
                if sim > best_sim:
                    best_sim = sim
                    best_match = existing

            if best_sim >= self.threshold:
                return True, best_sim, best_match

        return False, 0, ''

    def register(self, expression):
        """注册一个表达式到已见集合"""
        fingerprint = self._normalize(expression)
        self.seen_fingerprints.add(fingerprint)
        self.seen_expressions[expression] = fingerprint

    def _normalize(self, expression):
        """
        占位符归一化：
        将具体字段名替换为 DATA_A, DATA_B, ...
        将具体算子替换为 OP_A, OP_B, ...
        将数字参数替换为 N
        """
        # 提取所有 token
        fields = []
        operators = []
        result = expression

        # 替换数字参数
        result = re.sub(r'\b\d+\.?\d*\b', 'N', result)

        # 替换字段名（非函数名的标识符）
        known_ops = {'rank', 'zscore', 'normalize', 'log', 'abs', 'sign', 'sqrt',
                     'ts_mean', 'ts_std_dev', 'ts_zscore', 'ts_delta', 'ts_rank',
                     'ts_sum', 'ts_product', 'ts_max', 'ts_min', 'ts_corr',
                     'ts_decay_linear', 'ts_delay', 'ts_arg_max', 'ts_arg_min',
                     'add', 'subtract', 'multiply', 'divide', 'max', 'min',
                     'group_neutralize', 'group_mean', 'group_rank', 'group_scale',
                     'trade_when', 'if_else', 'signed_power', 'negate', 'not',
                     'greater', 'less', 'equal', 'winsorize', 'ts_backfill'}

        # 用正则找到所有标识符
        tokens = re.findall(r'\b([a-zA-Z_]\w*)\b', result)
        field_idx = 0
        op_idx = 0
        for token in tokens:
            if token in known_ops:
                placeholder = f'OP_{chr(65 + op_idx)}'  # OP_A, OP_B, ...
                result = result.replace(token, placeholder, 1)
                op_idx += 1
            elif token not in ('N', 'std', 'industry', 'subindustry', 'sector',
                               'market', 'none', 'ON', 'OFF', 'VERIFY'):
                placeholder = f'DATA_{chr(65 + field_idx)}'  # DATA_A, DATA_B, ...
                result = result.replace(token, placeholder, 1)
                field_idx += 1

        return result

    def _compute_similarity(self, expr1, expr2):
        """计算两个表达式的综合相似度"""
        scores = {}

        # 1. 字符串相似度
        scores['string'] = SequenceMatcher(None, expr1, expr2).ratio()

        # 2. 算子重叠度
        ops1 = set(re.findall(r'([a-z_]+)\(', expr1))
        ops2 = set(re.findall(r'([a-z_]+)\(', expr2))
        if ops1 or ops2:
            scores['operator'] = len(ops1 & ops2) / len(ops1 | ops2)
        else:
            scores['operator'] = 1.0

        # 3. 字段重叠度
        known_ops = {'rank', 'zscore', 'ts_mean', 'ts_delta', 'ts_rank', 'add',
                     'subtract', 'multiply', 'divide', 'group_neutralize', 'abs'}
        fields1 = set(t for t in re.findall(r'\b([a-zA-Z_]\w*)\b', expr1)
                      if t not in known_ops and not t.isdigit())
        fields2 = set(t for t in re.findall(r'\b([a-zA-Z_]\w*)\b', expr2)
                      if t not in known_ops and not t.isdigit())
        if fields1 or fields2:
            scores['field'] = len(fields1 & fields2) / len(fields1 | fields2)
        else:
            scores['field'] = 1.0

        # 4. 结构相似度（归一化后的比较）
        norm1 = self._normalize(expr1)
        norm2 = self._normalize(expr2)
        scores['structure'] = SequenceMatcher(None, norm1, norm2).ratio()

        # 加权求和
        total = sum(scores[k] * self.WEIGHTS[k] for k in self.WEIGHTS)
        return total


# ═══════════════════════════════════════════════════════════════
# 4. Thompson Sampling (贝叶斯选择)
# ═══════════════════════════════════════════════════════════════

class ThompsonSamplingBandit:
    """
    Thompson Sampling 多臂老虎机：
    用 Beta 分布采样替代 UCB 的置信上界。

    优势：
    - 自动平衡探索与利用
    - 对非平稳奖励更鲁棒
    - 不需要手动调 exploration 常数

    每个臂维护 Beta(α, β) 分布：
    - 成功 → α += reward
    - 失败 → β += (1 - reward)
    - 选择时从每个臂的分布中采样，选最大的
    """

    def __init__(self, arms, prior_alpha=1.0, prior_beta=1.0):
        """
        Args:
            arms: 臂的名称列表 ['momentum', 'reversal', 'dispersion', ...]
            prior_alpha: 先验 α（初始成功次数）
            prior_beta: 先验 β（初始失败次数）
        """
        self.arms = list(arms)
        self.alpha = {arm: prior_alpha for arm in self.arms}
        self.beta = {arm: prior_beta for arm in self.arms}
        self.counts = {arm: 0 for arm in self.arms}
        self.total_reward = {arm: 0.0 for arm in self.arms}

    def select(self, n=1):
        """
        选择最优的 n 个臂。

        Args:
            n: 选择数量

        Returns:
            list[str]: 选中的臂名称
        """
        # 从每个臂的 Beta 分布中采样
        samples = {}
        for arm in self.arms:
            samples[arm] = random.betavariate(self.alpha[arm], self.beta[arm])

        # 选采样值最大的 n 个
        sorted_arms = sorted(samples.items(), key=lambda x: x[1], reverse=True)
        return [arm for arm, _ in sorted_arms[:n]]

    def update(self, arm, reward):
        """
        更新臂的参数。

        Args:
            arm: 臂名称
            reward: 奖励值 [0, 1]
        """
        if arm not in self.arms:
            return

        reward = max(0, min(1, reward))  # 确保在 [0, 1] 范围
        self.alpha[arm] += reward
        self.beta[arm] += (1 - reward)
        self.counts[arm] += 1
        self.total_reward[arm] += reward

    def get_stats(self):
        """获取所有臂的统计信息"""
        stats = {}
        for arm in self.arms:
            total = self.alpha[arm] + self.beta[arm]
            mean = self.alpha[arm] / total if total > 0 else 0.5
            # 95% 置信区间
            variance = (self.alpha[arm] * self.beta[arm]) / \
                       (total ** 2 * (total + 1)) if total > 0 else 0.25
            std = math.sqrt(variance) if variance > 0 else 0

            stats[arm] = {
                'mean': round(mean, 4),
                'std': round(std, 4),
                'count': self.counts[arm],
                'total_reward': round(self.total_reward[arm], 4),
                'alpha': round(self.alpha[arm], 2),
                'beta': round(self.beta[arm], 2),
            }
        return stats

    def to_dict(self):
        """序列化为字典"""
        return {
            'arms': self.arms,
            'alpha': self.alpha,
            'beta': self.beta,
            'counts': self.counts,
            'total_reward': self.total_reward,
        }

    @classmethod
    def from_dict(cls, data):
        """从字典反序列化"""
        bandit = cls(data['arms'])
        bandit.alpha = data['alpha']
        bandit.beta = data['beta']
        bandit.counts = data['counts']
        bandit.total_reward = data['total_reward']
        return bandit


class HierarchicalBandit:
    """
    分层 Thompson Sampling：
    S1(模板类别) → S2(算子选择) → S3(参数调优)

    每一层有独立的 Thompson Sampling bandit。
    """

    def __init__(self):
        self.bandits = {}

    def get_or_create(self, level, arms):
        """获取或创建某层的 bandit"""
        if level not in self.bandits:
            self.bandits[level] = ThompsonSamplingBandit(arms)
        return self.bandits[level]

    def select_path(self, levels_config):
        """
        选择一条从顶层到底层的路径。

        Args:
            levels_config: {'S1': ['momentum', 'reversal', ...], 'S2': [...], ...}

        Returns:
            dict: {'S1': 'momentum', 'S2': 'ts_delta', ...}
        """
        path = {}
        for level, arms in levels_config.items():
            bandit = self.get_or_create(level, arms)
            selected = bandit.select(1)
            path[level] = selected[0] if selected else arms[0]
        return path

    def update_path(self, path, reward):
        """更新路径上所有 bandit"""
        for level, arm in path.items():
            if level in self.bandits:
                self.bandits[level].update(arm, reward)

    def to_dict(self):
        return {level: b.to_dict() for level, b in self.bandits.items()}

    @classmethod
    def from_dict(cls, data):
        hb = cls()
        for level, bdata in data.items():
            hb.bandits[level] = ThompsonSamplingBandit.from_dict(bdata)
        return hb


# ═══════════════════════════════════════════════════════════════
# 5. 错误知识持久化 (Error Knowledge Persistence)
# ═══════════════════════════════════════════════════════════════

class ErrorKnowledgeBase:
    """
    系统越跑越聪明：将错误分类、存储修复方案，下次自动应用。

    错误类型：
    - unknown_field: 字段不存在
    - wrong_arity: 参数数量错误
    - unknown_operator: 算子不存在
    - nested_too_deep: 嵌套过深
    - missing_comma: 缺少逗号
    - missing_lookback: 缺少回看参数
    - api_rejected: API 拒绝（字段被移除等）
    - simulation_failed: 模拟失败
    """

    ERROR_CATEGORIES = {
        'unknown_field': '字段不存在',
        'wrong_arity': '参数数量错误',
        'unknown_operator': '算子不存在',
        'nested_too_deep': '嵌套过深',
        'missing_comma': '缺少逗号',
        'missing_lookback': '缺少回看参数',
        'api_rejected': 'API 拒绝',
        'simulation_failed': '模拟失败',
    }

    def __init__(self, db_path):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """初始化错误知识库表"""
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS error_knowledge (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                error_type TEXT NOT NULL,
                error_pattern TEXT NOT NULL,
                original_expression TEXT,
                fix_expression TEXT,
                fix_description TEXT,
                success_count INTEGER DEFAULT 0,
                fail_count INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime')),
                last_used TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_error_type ON error_knowledge(error_type);
            CREATE INDEX IF NOT EXISTS idx_error_pattern ON error_knowledge(error_pattern);

            CREATE TABLE IF NOT EXISTS error_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                expression TEXT NOT NULL,
                error_type TEXT,
                error_message TEXT,
                fix_applied TEXT,
                fix_success INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            );
        """)
        conn.commit()
        conn.close()

    def classify_error(self, expression, error_message):
        """
        分类错误类型。

        Args:
            expression: 出错的表达式
            error_message: 错误信息

        Returns:
            str: 错误类型
        """
        msg = error_message.lower()

        if 'unknown' in msg and ('field' in msg or 'variable' in msg):
            return 'unknown_field'
        elif 'input count' in msg or 'arity' in msg or 'argument' in msg:
            return 'wrong_arity'
        elif 'unknown' in msg and 'operator' in msg:
            return 'unknown_operator'
        elif 'depth' in msg or 'nested' in msg:
            return 'nested_too_deep'
        elif 'comma' in msg or 'missing' in msg:
            return 'missing_comma'
        elif 'lookback' in msg:
            return 'missing_lookback'
        elif '400' in msg or '422' in msg or 'rejected' in msg:
            return 'api_rejected'
        elif 'timeout' in msg or 'failed' in msg:
            return 'simulation_failed'
        else:
            return 'unknown'

    def record_error(self, expression, error_type, error_message, fix_expression=None, fix_success=False):
        """
        记录错误和修复方案。

        Args:
            expression: 原始表达式
            error_type: 错误类型
            error_message: 错误信息
            fix_expression: 修复后的表达式（如果有）
            fix_success: 修复是否成功
        """
        conn = sqlite3.connect(self.db_path, timeout=10)

        # 记录到日志
        conn.execute("""
            INSERT INTO error_log (expression, error_type, error_message, fix_applied, fix_success)
            VALUES (?, ?, ?, ?, ?)
        """, (expression, error_type, error_message, fix_expression, 1 if fix_success else 0))

        # 如果有成功的修复方案，记录到知识库
        if fix_expression and fix_success:
            # 提取错误模式（简化版：用错误类型 + 表达式结构作为模式）
            pattern = self._extract_pattern(expression, error_type)

            # 检查是否已有相同模式
            existing = conn.execute(
                "SELECT id, success_count FROM error_knowledge WHERE error_pattern=?",
                (pattern,)
            ).fetchone()

            if existing:
                conn.execute("""
                    UPDATE error_knowledge SET success_count=success_count+1,
                    fix_expression=?, last_used=datetime('now','localtime')
                    WHERE id=?
                """, (fix_expression, existing[0]))
            else:
                conn.execute("""
                    INSERT INTO error_knowledge (error_type, error_pattern, original_expression,
                        fix_expression, fix_description, success_count)
                    VALUES (?, ?, ?, ?, ?, 1)
                """, (error_type, pattern, expression, fix_expression,
                      f"自动学习的修复方案: {error_type}"))

        conn.commit()
        conn.close()

    def get_fix(self, expression, error_type):
        """
        查询已知修复方案。

        Args:
            expression: 出错的表达式
            error_type: 错误类型

        Returns:
            str or None: 修复后的表达式（如果没有则返回 None）
        """
        pattern = self._extract_pattern(expression, error_type)

        conn = sqlite3.connect(self.db_path, timeout=10)
        row = conn.execute("""
            SELECT fix_expression FROM error_knowledge
            WHERE error_pattern=? AND success_count > 0
            ORDER BY success_count DESC LIMIT 1
        """, (pattern,)).fetchone()
        conn.close()

        return row[0] if row else None

    def _extract_pattern(self, expression, error_type):
        """提取错误模式（用于匹配）"""
        # 将表达式中的具体字段替换为占位符
        pattern = expression
        known_ops = {'rank', 'zscore', 'ts_mean', 'ts_delta', 'ts_rank', 'add',
                     'subtract', 'multiply', 'divide', 'group_neutralize', 'abs'}
        for token in re.findall(r'\b([a-zA-Z_]\w*)\b', expression):
            if token not in known_ops and not token.isdigit():
                pattern = pattern.replace(token, '{FIELD}')

        return f"{error_type}::{pattern}"

    def get_stats(self):
        """获取知识库统计"""
        conn = sqlite3.connect(self.db_path, timeout=10)
        total = conn.execute("SELECT COUNT(*) FROM error_knowledge").fetchone()[0]
        total_fixes = conn.execute("SELECT SUM(success_count) FROM error_knowledge").fetchone()[0] or 0
        by_type = conn.execute("""
            SELECT error_type, COUNT(*) as cnt, SUM(success_count) as fixes
            FROM error_knowledge GROUP BY error_type ORDER BY cnt DESC
        """).fetchall()
        conn.close()

        return {
            'total_patterns': total,
            'total_fixes': total_fixes,
            'by_type': [{'type': r[0], 'count': r[1], 'fixes': r[2]} for r in by_type],
        }


# ═══════════════════════════════════════════════════════════════
# 工厂函数
# ═══════════════════════════════════════════════════════════════

def create_placeholder_generator(fields_cache_path):
    """从 fields_cache 创建 PlaceholderGenerator"""
    try:
        with open(fields_cache_path, encoding='utf-8') as f:
            cache = json.load(f)
        fields = cache.get('all_fields', [])
        if not fields:
            # 从 grouped 中提取
            for group_fields in cache.get('fields_grouped', {}).values():
                fields.extend(group_fields)
        return PlaceholderGenerator(fields)
    except (FileNotFoundError, json.JSONDecodeError):
        return PlaceholderGenerator([])


def create_error_kb(db_path):
    """创建 ErrorKnowledgeBase 实例"""
    return ErrorKnowledgeBase(db_path)
