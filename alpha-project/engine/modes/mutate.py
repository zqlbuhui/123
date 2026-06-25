# modes/mutate.py
"""
Mutate 模式 — 字段变异模式

功能：智能基因替换，探索新的字段组合

核心思想：
- 已经找到一个不错的 Alpha（比如用 anl4_eps 字段）
- 把字段替换成同类字段（比如 anl4_sales）
- 看看新组合是否更好

变异策略：
- 同子类别替换：保留 Alpha 逻辑，替换相似字段
- 跨子类别替换：探索新组合，发现新因子

代码行数：107 行
"""

import os
import sys
import ast
import random

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class MutateMode(IEngineMode):
    """
    字段变异模式

    工作流程：
    1. 读取种子库（已发现的优质 Alpha）
    2. 解析每个种子的 components（字段、模板等）
    3. 找到同子类别和跨子类别的替代字段
    4. 用替代字段生成新表达式
    5. 批量模拟
    6. 写入漏斗

    字段分类示例：
    - 类别: earnings_estimate（盈利预期）
      子类别: eps, sales, revenue
    - 类别: analyst_rating（分析师评级）
      子类别: recommend, rating
    """

    def execute(self):
        """
        执行字段变异（主函数）

        变异示例：
        原始: rank(ts_delta(anl4_eps, 20))
        变异: rank(ts_delta(anl4_sales, 20))  # 用 sales 替换 eps
        变异: rank(ts_delta(anl4_revenue, 20))  # 用 revenue 替换 eps
        """
        # ── 延迟导入 ──
        import pandas as pd
        from alpha_search import (
            Config,                        # 配置
            KnowledgeBase,                 # 知识库
            simulate_and_poll,             # 批量模拟
            store_funnel,                  # 漏斗存储器
            adaptive,                      # 自适应阈值
            _restore_adaptive_from_checkpoint,  # 从断点恢复
            passes_risk_checks,            # 风控检查
            quick_oos_check,               # OOS 检查
            categorize_field,              # 字段分类函数
            safe_format,                   # 安全的字符串格式化
            fields_grouped,                # 按类别分组的字段
            fields_subgrouped,             # 按子类别分组的字段
            SEED_FILE,                     # 种子文件路径
            KB_FILE,                       # 知识库文件路径
            HISTORY_FILE,                  # 历史文件路径
            _append_history,               # 追加历史记录函数
            OPERATORS                      # 操作符配置
        )

        # ── 1. 检查种子库 ──
        if not os.path.exists(SEED_FILE):
            print("❌ 没有找到种子库")
            return

        # ── 2. 初始化 ──
        _restore_adaptive_from_checkpoint()
        get_fields()  # 初始化字段分组（fields_grouped, fields_subgrouped）
        kb = KnowledgeBase(KB_FILE)

        # 加载已测试的表达式（避免重复）
        tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines()) if os.path.exists(HISTORY_FILE) else set()

        # 读取种子库
        seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
        tasks = []

        print(f"\n{'='*45}\n🧬 [Mutate] 智能基因替换模式\n{'='*45}")

        # ── 3. 遍历每个种子 ──
        for _, row in seeds.iterrows():
            # 跳过没有 components 的种子
            if pd.isna(row.get('components')):
                continue

            # 解析 components（可能是字符串或字典）
            try:
                comp = (ast.literal_eval(row['components']) if isinstance(row['components'], str)
                        else row['components'])
            except (ValueError, SyntaxError):
                continue

            # 提取原始字段和模板
            orig_f1 = comp.get('field1')      # 第一个字段
            orig_f2 = comp.get('field2')      # 第二个字段（可选）
            tpl = comp.get('template')         # 模板

            # 必须有字段和模板
            if not all([orig_f1, tpl]):
                continue

            # ── 4. 字段分类 ──
            # categorize_field 返回 (类别, 子类别)
            # 例如: categorize_field('anl4_eps') → ('earnings_estimate', 'eps')
            cat1, subcat1 = categorize_field(orig_f1)
            cat2, subcat2 = categorize_field(orig_f2) if orig_f2 else ("other", "other")

            # ── 5. 找替代字段 ──
            # 同子类别替换（保留 Alpha 逻辑）
            # 例如：anl4_eps → anl4_sales, anl4_revenue
            same_subcat = [f for f in fields_subgrouped.get(subcat1, []) if f != orig_f1][:6]

            # 跨子类别替换（探索新组合）
            # 例如：anl4_eps → anl4_recommend, anl4_rating
            cross_subcat = [f for f in fields_grouped.get(cat1, [])
                            if f not in fields_subgrouped.get(subcat1, []) and f != orig_f1][:4]

            # 合并去重
            alternatives = list(set(same_subcat + cross_subcat))

            # ── 6. 生成变异表达式 ──
            for alt_f1 in alternatives[:10]:  # 最多 10 个替代字段
                # 准备模板参数
                fmt_kwargs = {
                    "field1": alt_f1,           # 新字段
                    "field2": orig_f2,          # 保持原字段2
                    "day": comp.get('day', '20'),
                    "ts_op": comp.get('ts_op'),
                    "cs_op": "rank"
                }

                # 如果模板需要阈值，随机选择一个
                if '{threshold}' in tpl:
                    fmt_kwargs["threshold"] = random.choice(OPERATORS["thresholds"])

                # 安全格式化模板
                new_expr = safe_format(tpl, **fmt_kwargs)

                # 检查是否已测试
                if new_expr and new_expr not in tested:
                    tested.add(new_expr)
                    _append_history(new_expr)

                    # 添加到任务列表
                    tasks.append({
                        "expression": new_expr,
                        "universe": row.get('universe', 'TOP3000'),
                        "decay": int(row.get('decay', 10)),
                        "delay": int(row.get('delay', 1)),
                        "neutralization": row.get('neutralization', 'INDUSTRY'),
                        "track": "MUTATION",  # 标记：变异
                        "components": {**comp, "field1": alt_f1, "cs_op": "rank"}
                    })

        # 如果没有任务，返回
        if not tasks:
            return

        # ── 7. 批量模拟 ──
        results = simulate_and_poll(tasks, "Mutate", kb)

        # ── 8. 写入漏斗 ──
        final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
        for r in results:
            if r['sharpe'] > final_threshold and passes_risk_checks(r):
                # OOS 检查
                if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                    print(f"      ⚠️ [Mutate OOS淘汰] IS:{r['sharpe']:.2f}")
                else:
                    store_funnel.append(r, base_threshold=final_threshold)

        # 保存知识库和去重
        kb.periodic_save()
        store_funnel.dedup_by_structure()


def get_fields():
    """
    初始化字段分组

    从 alpha_search.py 导入 get_fields 函数并执行
    这会初始化 fields_grouped 和 fields_subgrouped 全局变量
    """
    from alpha_search import get_fields as _get_fields
    return _get_fields()
