# modes/evolve.py
"""
Evolve 模式 — 结构进化模式

功能：高阶结构包装 + 组合进化，提升因子复杂度

核心思想：
- 已经找到一个不错的 Alpha（比如 rank(ts_delta(close, 20))）
- 在外面再包一层函数，看是否能提升效果
- 就像俄罗斯套娃一样，层层嵌套

进化策略：
- Phase 1: 单壳包装（zscore/rank/winsorize/ts_backfill）
- Phase 2: 双层包装（两个函数嵌套）

代码行数：93 行
"""

import os
import sys
import random

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class EvolveMode(IEngineMode):
    """
    结构进化模式

    工作流程：
    1. 读取种子库，取 Top 20
    2. Phase 1: 对每个种子，用 EVOLUTION_WRAPPERS 包装
    3. Phase 2: 对 Top 5 种子，做双层包装
    4. 批量模拟
    5. 写入漏斗

    包装函数示例（EVOLUTION_WRAPPERS）：
    - zscore({expr})           # 标准化
    - rank({expr})             # 排名
    - winsorize({expr}, 3)     # 去极值
    - ts_backfill({expr}, 5)   # 填充缺失值
    - ts_mean({expr}, 20)      # 20日均值
    - ts_std_dev({expr}, 20)   # 20日标准差
    """

    def execute(self):
        """
        执行结构进化（主函数）

        进化示例：
        原始: rank(ts_delta(close, 20))
        Phase 1: zscore(rank(ts_delta(close, 20)))
        Phase 2: ts_mean(zscore(rank(ts_delta(close, 20))), 10)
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
            safe_format,                   # 安全格式化
            EVOLUTION_WRAPPERS,            # 进化包装函数列表
            SEED_FILE,                     # 种子文件路径
            KB_FILE,                       # 知识库文件路径
            HISTORY_FILE,                  # 历史文件路径
            _append_history                # 追加历史记录
        )

        # ── 1. 检查种子库 ──
        if not os.path.exists(SEED_FILE):
            print("❌ 没有找到种子库")
            return

        # ── 2. 初始化 ──
        _restore_adaptive_from_checkpoint()
        kb = KnowledgeBase(KB_FILE)

        # 读取种子库，取 Top 20
        seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8') \
                  .sort_values('sharpe', ascending=False).head(20)

        # 加载已测试的表达式
        tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines()) if os.path.exists(HISTORY_FILE) else set()
        tasks = []

        print(f"\n{'='*45}\n🌌 [Evolve] 高阶结构进化模式\n{'='*45}")

        # ── 3. Phase 1: 单壳包装 ──
        # 对每个种子，用 EVOLUTION_WRAPPERS 中的每个函数包装一次
        for _, row in seeds.iterrows():
            base_expr = row['expression']

            for wrapper in EVOLUTION_WRAPPERS:
                # safe_format 会把 {expr} 替换为 base_expr
                # 例如：wrapper = "zscore({expr})"
                #       base_expr = "rank(ts_delta(close, 20))"
                #       new_expr = "zscore(rank(ts_delta(close, 20)))"
                new_expr = safe_format(wrapper, expr=base_expr)

                if new_expr and new_expr not in tested:
                    tested.add(new_expr)
                    _append_history(new_expr)

                    tasks.append({
                        "expression": new_expr,
                        "universe": row.get('universe', 'TOP1000'),
                        "decay": int(row.get('decay', 20)),
                        "delay": int(row.get('delay', 1)),
                        "neutralization": row.get('neutralization', 'SUBINDUSTRY'),
                        "track": "EVOLUTION",  # 标记：进化
                        "components": {"template": wrapper, "param_combo": "EVO_STRUCT"}
                    })

        # ── 4. Phase 2: 双层包装 ──
        # 对 Top 5 种子，做两层嵌套
        top5 = list(seeds.head(5)['expression'])

        # 随机选择包装函数（避免组合爆炸）
        # w1_pool: 前 8 个包装函数中随机选 4 个
        # w2_pool: 后 8 个包装函数中随机选 4 个
        w1_pool = random.sample(EVOLUTION_WRAPPERS[:8], min(4, len(EVOLUTION_WRAPPERS[:8])))
        w2_pool = random.sample(EVOLUTION_WRAPPERS[8:], min(4, len(EVOLUTION_WRAPPERS[8:])))

        for base_expr in top5:
            for w1 in w1_pool:
                # 第一层包装
                inner = safe_format(w1, expr=base_expr)
                if not inner:
                    continue

                for w2 in w2_pool:
                    # 第二层包装
                    # 例如：w1 = "zscore({expr})", w2 = "ts_mean({expr}, 10)"
                    #       base_expr = "rank(ts_delta(close, 20))"
                    #       inner = "zscore(rank(ts_delta(close, 20)))"
                    #       new_expr = "ts_mean(zscore(rank(ts_delta(close, 20))), 10)"
                    new_expr = safe_format(w2, expr=inner)

                    if new_expr and new_expr not in tested:
                        tested.add(new_expr)
                        _append_history(new_expr)

                        tasks.append({
                            "expression": new_expr,
                            "universe": "TOP3000",
                            "decay": 20,
                            "delay": 1,
                            "neutralization": "SUBINDUSTRY",
                            "track": "EVOLUTION_DEEP",  # 标记：深度进化
                            "components": {"template": f"{w1}|{w2}", "param_combo": "EVO_DEEP"}
                        })

        # 如果没有任务，返回
        if not tasks:
            return

        # ── 5. 批量模拟 ──
        results = simulate_and_poll(tasks, "Evolve", kb)

        # ── 6. 写入漏斗 ──
        final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
        for r in results:
            if r['sharpe'] > final_threshold and passes_risk_checks(r):
                # OOS 检查
                if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                    print(f"      ⚠️ [Evolve OOS淘汰] IS:{r['sharpe']:.2f}")
                else:
                    store_funnel.append(r, base_threshold=final_threshold)

        # 保存知识库和去重
        kb.periodic_save()
        store_funnel.dedup_by_structure()
