# modes/tune.py
"""
Tune 模式 — 系统化参数调优模式

功能：对漏斗中的因子进行精细化参数优化

核心思想（遵循 BRAIN 小贴士方法论）：
- 小贴士14: 通过 rank() 包裹和截断削减极值
- 小贴士16: 更小分组中性化提升 Sharpe/Fitness
- 小贴士6: 避免滥用 Decay，仅在换手率过高时适度增加

调优阶梯（按优先级）：
  Phase 1: 极值处理 → rank()包裹、截断调整
  Phase 2: 中性化阶梯 → 更细粒度中性化提升 Fitness
  Phase 3: Decay校准 → 仅在换手率过高时适度增加
  Phase 4: 组合最佳 → Phase1最佳 + Phase2最佳 联合测试

代码行数：281 行
"""

import os
import sys
import time

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TuneMode(IEngineMode):
    """
    参数调优模式

    工作流程：
    1. 读取漏斗，筛选调优目标（Sharpe 还行但 Fitness 不好，或换手率太高）
    2. 对每个目标：
       a. Phase 1: 极值处理（rank 包裹 + 不同截断值）
       b. Phase 2: 中性化阶梯（从中性化级别往上递进）
       c. Phase 3: Decay 校准（仅当换手率 > 0.30 时）
    3. 分析结果，找到各阶段最佳
    4. 如果改进显著，写入漏斗

    筛选条件：
    - Sharpe > 1.0 且 Fitness < 0.8（Fitness 有提升空间）
    - 或 Turnover > 0.5（换手率太高，需要优化）
    """

    def execute(self):
        """
        执行参数调优（主函数）

        参数说明：
        - rank(): 排名函数，将值映射到 0-1 之间
          * 好处：消除极端值的影响
          * 例子：rank(ts_delta(close, 20))

        - Truncation: 截断参数
          * 0.05: 截断 5% 的极端值（更激进）
          * 0.08: 截断 8% 的极端值（默认）
          * 0.10: 截断 10% 的极端值（更保守）

        - Neutralization: 中性化
          * NONE: 不中性化
          * MARKET: 市场中性化
          * SECTOR: 行业中性化
          * INDUSTRY: 产业中性化
          * SUBINDUSTRY: 子产业中性化（最细粒度，效果最好）
        """
        # ── 延迟导入 ──
        import pandas as pd
        from alpha_search import (
            Config,                        # 配置
            KnowledgeBase,                 # 知识库
            simulate_and_poll,             # 批量模拟
            passes_risk_checks,            # 风控检查
            quick_oos_check,               # OOS 检查
            store_funnel,                  # 漏斗存储器
            adaptive,                      # 自适应阈值
            _restore_adaptive_from_checkpoint,  # 从断点恢复
            RESULTS_FILE,                  # 漏斗文件路径
            KB_FILE,                       # 知识库文件路径
            _append_history,               # 追加历史记录
            HISTORY_FILE                   # 历史文件路径
        )

        # ── 1. 检查漏斗是否存在 ──
        if not os.path.exists(RESULTS_FILE):
            print("❌ 没有找到漏斗因子库")
            return

        # ── 2. 初始化 ──
        _restore_adaptive_from_checkpoint()
        kb = KnowledgeBase(KB_FILE)

        # 读取漏斗
        df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
        if len(df) == 0:
            print("❌ 漏斗为空，无可调优因子")
            return

        # ── 3. 筛选调优目标 ──
        # 条件：Sharpe > 1.0 且 Fitness < 0.8，或 Turnover > 0.5
        targets = df[
            ((df['sharpe'] > Config.TUNE_TARGET_MIN_SHARPE) &   # Sharpe > 1.0
             (df['fitness'] < Config.TUNE_TARGET_MAX_FITNESS)) | # Fitness < 0.8
            (df['turnover'] > Config.TUNE_TARGET_MAX_TURNOVER)   # Turnover > 0.5
        ].head(Config.TUNE_TOP_N)  # 取前 N 个

        # 如果没有符合条件的，回退到 Top N/2
        if len(targets) == 0:
            targets = df.head(Config.TUNE_TOP_N // 2)
            print(f"📌 未找到符合条件的调优目标（Sharpe>{Config.TUNE_TARGET_MIN_SHARPE} & "
                  f"Fitness<{Config.TUNE_TARGET_MAX_FITNESS}），回退至 Top {len(targets)} 因子")

        # 打印启动信息
        print(f"\n{'='*55}\n🎯 [Tune] 系统化参数调优模式 (BRAIN方法论)\n{'='*55}")
        print(f"📊 调优目标: {len(targets)} 个因子")
        print(f"   筛选条件: Sharpe>{Config.TUNE_TARGET_MIN_SHARPE} | "
              f"Fitness<{Config.TUNE_TARGET_MAX_FITNESS} | "
              f"Turnover>{Config.TUNE_TARGET_MAX_TURNOVER}")
        print(f"   调优阶梯: ①极值处理 → ②中性化递进 → ③Decay校准 → ④组合测试")
        print(f"   理论依据: 小贴士16(中性化提升Fitness) + 小贴士14(截断≤0.1) + 小贴士6(避免滥用Decay)\n")

        # 加载已测试的组合
        tune_tested = set()
        tune_history_file = f"tune_history_{Config.DATASETID}.txt"
        if os.path.exists(tune_history_file):
            try:
                tune_tested = set(open(tune_history_file, 'r', encoding='utf-8').read().splitlines())
            except IOError:
                pass

        total_improvements = 0
        best_overall_improvement = 0

        # ── 4. 遍历每个调优目标 ──
        for idx, (_, row) in enumerate(targets.iterrows()):
            # 提取基准参数
            expr = row['expression']                              # 表达式
            base_sharpe = float(row['sharpe'])                   # 基准 Sharpe
            base_fitness = float(row['fitness'])                 # 基准 Fitness
            base_turnover = float(row.get('turnover', 0.5))     # 基准换手率
            base_neut = row.get('neutralization', 'NONE')       # 基准中性化
            base_decay = int(row.get('decay', 0))               # 基准 Decay
            base_delay = int(row.get('delay', 1))               # 基准 Delay
            base_universe = row.get('universe', 'TOP3000')      # 基准股票池

            print(f"\n{'─'*50}")
            print(f"[{idx+1}/{len(targets)}] 🔧 {expr[:65]}...")
            print(f"    基准: Sharpe={base_sharpe:.3f} | Fit={base_fitness:.3f} | "
                  f"TO={base_turnover:.3f} | N={base_neut} | D={base_decay}")

            tasks = []      # 本目标的测试任务
            task_meta = []  # 每个任务的调优类别描述

            # ============================================
            # Phase 1: 极值处理 (小贴士14)
            # ============================================
            phase1_count = 0

            # 1a. rank() 包裹
            # 原理：rank() 将值映射到 0-1，消除极端值影响
            rank_expr = f"rank({expr})"
            if rank_expr not in tune_tested:
                for trunc in Config.TRUNCATIONS:  # [0.05, 0.08, 0.10]
                    key = f"{rank_expr}|{base_universe}|{base_neut}|{base_decay}|{base_delay}|{trunc}"
                    if key not in tune_tested:
                        tasks.append({
                            "expression": rank_expr,
                            "universe": base_universe,
                            "neutralization": base_neut,
                            "decay": base_decay,
                            "delay": base_delay,
                            "truncation": trunc,
                            "track": "TUNE_P1_RANK",  # 标记：Phase 1 rank包裹
                            "components": {"tune_phase": "1_rank", "truncation": trunc}
                        })
                        task_meta.append(f"P1:rank(α) trunc={trunc}")
                        phase1_count += 1

            # 1b. 不同截断值（保持原表达式）
            for trunc in Config.TRUNCATIONS:
                key = f"{expr}|{base_universe}|{base_neut}|{base_decay}|{base_delay}|{trunc}"
                if key not in tune_tested:
                    tasks.append({
                        "expression": expr,
                        "universe": base_universe,
                        "neutralization": base_neut,
                        "decay": base_decay,
                        "delay": base_delay,
                        "truncation": trunc,
                        "track": "TUNE_P1_TRUNC",  # 标记：Phase 1 截断
                        "components": {"tune_phase": "1_trunc", "truncation": trunc}
                    })
                    task_meta.append(f"P1:trunc={trunc}")
                    phase1_count += 1

            if phase1_count > 0:
                print(f"  📐 Phase 1 极值处理: {phase1_count} 个测试 (rank包裹 + 截断{Config.TRUNCATIONS})")

            # ============================================
            # Phase 2: 中性化阶梯 (小贴士16)
            # ============================================
            phase2_count = 0
            all_neuts = ["NONE", "MARKET", "SECTOR", "INDUSTRY", "SUBINDUSTRY"]

            # 找到当前中性化级别的索引
            try:
                current_neut_idx = all_neuts.index(base_neut)
            except ValueError:
                current_neut_idx = 0

            # 尝试所有更细粒度的中性化
            finer_neuts = all_neuts[current_neut_idx + 1:]

            for neut in finer_neuts:
                # 2a. 原表达式 + 更细中性化
                key = f"{expr}|{base_universe}|{neut}|{base_decay}|{base_delay}|0.08"
                if key not in tune_tested:
                    tasks.append({
                        "expression": expr,
                        "universe": base_universe,
                        "neutralization": neut,
                        "decay": base_decay,
                        "delay": base_delay,
                        "truncation": 0.08,
                        "track": "TUNE_P2_NEUT",  # 标记：Phase 2 中性化
                        "components": {"tune_phase": "2_neut", "neutralization": neut}
                    })
                    task_meta.append(f"P2:N={neut}")
                    phase2_count += 1

                # 2b. rank() + 更细中性化 (Phase 1+2 组合)
                rank_expr = f"rank({expr})"
                key2 = f"{rank_expr}|{base_universe}|{neut}|{base_decay}|{base_delay}|0.08"
                if key2 not in tune_tested:
                    tasks.append({
                        "expression": rank_expr,
                        "universe": base_universe,
                        "neutralization": neut,
                        "decay": base_decay,
                        "delay": base_delay,
                        "truncation": 0.08,
                        "track": "TUNE_P2_RANKNEUT",  # 标记：Phase 2 rank+中性化
                        "components": {"tune_phase": "2_rank_neut", "neutralization": neut}
                    })
                    task_meta.append(f"P2:rank+N={neut}")
                    phase2_count += 1

            if phase2_count > 0:
                print(f"  🎚️  Phase 2 中性化阶梯: {phase2_count} 个测试 "
                      f"({' → '.join(finer_neuts) if finer_neuts else '已是最细粒度'})")

            # ============================================
            # Phase 3: Decay校准 (小贴士6)
            # ============================================
            phase3_count = 0

            # 仅当换手率 > 0.30 时才调整 Decay
            if base_turnover > 0.30:
                # 只尝试比当前 decay 更大的值
                higher_decays = [d for d in Config.TUNE_DECAY_STEP if d > base_decay]
                for decay in higher_decays[:3]:  # 最多 3 个
                    key = f"{expr}|{base_universe}|{base_neut}|{decay}|{base_delay}|0.08"
                    if key not in tune_tested:
                        tasks.append({
                            "expression": expr,
                            "universe": base_universe,
                            "neutralization": base_neut,
                            "decay": decay,
                            "delay": base_delay,
                            "truncation": 0.08,
                            "track": "TUNE_P3_DECAY",  # 标记：Phase 3 Decay
                            "components": {"tune_phase": "3_decay", "decay": decay}
                        })
                        task_meta.append(f"P3:D={decay} (TO={base_turnover:.2f})")
                        phase3_count += 1

                if phase3_count > 0:
                    print(f"  ⏳ Phase 3 Decay校准: {phase3_count} 个测试 "
                          f"(当前D={base_decay}, TO={base_turnover:.2f}偏高)")
            else:
                print(f"  ✓ Decay跳过: 换手率 {base_turnover:.2f} 正常，无需校准")

            # ── 限制测试总数 ──
            if len(tasks) > Config.TUNE_MAX_TESTS_PER_ALPHA:
                # 优先保留 Phase2（最重要），然后是 Phase1，最后是 Phase3
                p2_tasks = [(t, m) for t, m in zip(tasks, task_meta) if t['track'].startswith('TUNE_P2')]
                p1_tasks = [(t, m) for t, m in zip(tasks, task_meta) if t['track'].startswith('TUNE_P1')]
                p3_tasks = [(t, m) for t, m in zip(tasks, task_meta) if t['track'].startswith('TUNE_P3')]
                selected = p2_tasks + p1_tasks + p3_tasks
                selected = selected[:Config.TUNE_MAX_TESTS_PER_ALPHA]
                tasks = [t for t, _ in selected]
                task_meta = [m for _, m in selected]
                print(f"  ⚠️ 测试数超限，截断至 {len(tasks)} 个 (优先P2中性化)")

            if not tasks:
                print(f"  ⏭️ 无可调优组合，跳过")
                continue

            # ── 5. 执行模拟 ──
            print(f"  🚀 执行 {len(tasks)} 个调优测试...")
            results = simulate_and_poll(tasks, "Tune", kb)

            # 记录已测试的组合
            succeeded_exprs = set()
            for r in results:
                if r:
                    key = (f"{r['expression']}|{r['universe']}|{r['neutralization']}|"
                           f"{r['decay']}|{r['delay']}|{r.get('truncation', 0.08)}")
                    tune_tested.add(key)
                    with open(tune_history_file, 'a', encoding='utf-8') as f:
                        f.write(key + '\n')
                    succeeded_exprs.add(r['expression'])

            # 同步写入 HISTORY_FILE，防止 generate 模式重复提交
            for sexpr in succeeded_exprs:
                _append_history(sexpr)

            if not results:
                print(f"  ❌ 所有调优测试失败")
                continue

            # ── 6. 分析结果 ──
            valid_results = [r for r in results if passes_risk_checks(r)]
            if not valid_results:
                print(f"  ❌ 所有结果未通过风控检查")
                continue

            # 按调优阶段分组
            p1_results = [r for r in valid_results if 'TUNE_P1' in r.get('track', '')]
            p2_results = [r for r in valid_results if 'TUNE_P2' in r.get('track', '')]
            p3_results = [r for r in valid_results if 'TUNE_P3' in r.get('track', '')]

            # 找各阶段最佳
            best_sharpe = base_sharpe
            best_result = None

            for label, phase_results in [("P1极值", p1_results), ("P2中性化", p2_results),
                                           ("P3 Decay", p3_results)]:
                if not phase_results:
                    continue
                best = max(phase_results, key=lambda r: r['sharpe'])
                delta_s = best['sharpe'] - base_sharpe
                if delta_s > 0:
                    print(f"    ✅ {label} 最佳: Sharpe={best['sharpe']:.3f} (+{delta_s:.3f})")
                    if best['sharpe'] > best_sharpe:
                        best_sharpe = best['sharpe']
                        best_result = best

            # ── 7. 处理改进结果 ──
            if best_result and best_sharpe > base_sharpe + 0.05:
                improvement = best_sharpe - base_sharpe
                total_improvements += 1
                best_overall_improvement = max(best_overall_improvement, improvement)
                print(f"  🏆 调优成功: {base_sharpe:.3f} → {best_sharpe:.3f} (+{improvement:.3f})")

                # 写入漏斗
                final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
                if best_sharpe > final_threshold:
                    if Config.OOS_CHECK_ENABLED and not quick_oos_check(best_result['alpha_id'], best_sharpe, best_result):
                        print(f"      ⚠️ [Tune OOS淘汰] IS:{best_sharpe:.2f}")
                    else:
                        store_funnel.append(best_result, base_threshold=final_threshold)
            else:
                print(f"  ➖ 无显著改进")

        # ── 8. 打印总结 ──
        print(f"\n{'='*55}")
        print(f"📊 调优总结: {total_improvements} 个因子改进 | 最大改进: +{best_overall_improvement:.3f}")
        print(f"{'='*55}")

        # 保存知识库和去重
        kb.periodic_save()
        store_funnel.dedup_by_structure()
