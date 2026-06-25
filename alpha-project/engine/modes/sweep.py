# modes/sweep.py
"""
Sweep 模式 — 参数扫荡模式

功能：对已发现的优质种子进行系统化参数扫描

核心思想：
- 已经找到一个不错的 Alpha（比如 Sharpe=1.5）
- 但它的参数可能不是最优的
- 通过遍历不同的参数组合，找到最优配置

扫描策略（遵循 BRAIN 小贴士 16）：
- Phase A: 中性化阶梯（最有效的 Sharpe 提升器）
- Phase B: Decay + Truncation 联合扫描

代码行数：136 行
"""

import os
import sys
import time

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class SweepMode(IEngineMode):
    """
    参数扫荡模式

    工作流程：
    1. 读取种子库（已发现的优质 Alpha）
    2. 取 Top N 个种子（默认 50）
    3. 对每个种子：
       a. Phase A: 中性化阶梯扫描
       b. Phase B: Decay + Truncation 联合扫描
    4. 批量模拟
    5. 分析结果，写入漏斗
    """

    def execute(self):
        """
        执行参数扫荡（主函数）

        参数说明：
        - 中性化 (Neutralization): 消除市场/行业等共同因素的影响
          * NONE: 不中性化
          * MARKET: 市场中性化
          * SECTOR: 行业中性化
          * INDUSTRY: 产业中性化
          * SUBINDUSTRY: 子产业中性化（最细粒度）

        - Decay: 衰减参数，控制信号的衰减速度
          * 小 decay: 信号衰减快，适合短期交易
          * 大 decay: 信号衰减慢，适合长期持有

        - Truncation: 截断参数，控制极端值的处理
          * 小 truncation: 更激进地截断极端值
          * 大 truncation: 保留更多极端值
        """
        # ── 延迟导入 ──
        import pandas as pd
        from alpha_search import (
            Config,                        # 配置
            KnowledgeBase,                 # 知识库
            simulate_and_poll,             # 批量模拟函数
            passes_risk_checks,            # 风控检查函数
            quick_oos_check,               # OOS 检查函数
            adaptive,                      # 自适应阈值
            store_funnel,                  # 漏斗存储器
            _restore_adaptive_from_checkpoint,  # 从断点恢复自适应阈值
            SEED_FILE,                     # 种子 CSV 路径
            KB_FILE,                       # 知识库文件路径
            SWEEP_HISTORY_FILE             # 扫荡历史文件路径
        )

        # ── 1. 检查种子库是否存在 ──
        if not os.path.exists(SEED_FILE):
            print("❌ 没有找到种子库")
            return

        # ── 2. 初始化 ──
        _restore_adaptive_from_checkpoint()  # 从断点恢复自适应阈值
        kb = KnowledgeBase(KB_FILE)          # 加载知识库

        # 读取种子库
        seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')

        # 扫描种子数上限（可通过命令行参数覆盖）
        # 用法：python run.py sweep 100  （扫描 Top 100 种子）
        sweep_top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 50

        # 取 Top N 种子，按 Sharpe 降序排列，去重
        top_seeds = seeds.sort_values('sharpe', ascending=False).drop_duplicates('expression').head(sweep_top_n)

        # 加载已测试的组合（避免重复测试）
        sweep_tested = (set(open(SWEEP_HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
                        if os.path.exists(SWEEP_HISTORY_FILE) else set())

        # 打印启动信息
        print(f"\n{'='*55}\n🔬 [Sweep] 智能参数扫荡模式 (BRAIN方法论)\n{'='*55}")
        print(f"   优先级: ①中性化递进 → ②Decay+截断微调")
        print(f"   理论: 小贴士16 - 更小分组中性化提升Sharpe/Fitness\n")

        # 可用的截断值列表
        SWEEP_TRUNCATIONS = Config.TRUNCATIONS  # [0.05, 0.08, 0.10]

        # ── 3. 遍历每个种子 ──
        for _, row in top_seeds.iterrows():
            expr = row['expression']                              # 表达式
            base_neut = row.get('neutralization', 'NONE')        # 当前中性化
            base_decay = int(row.get('decay', 10))               # 当前 Decay
            base_universe = row.get('universe', 'TOP3000')       # 当前股票池

            print(f"\n🎯 扫描: {expr[:60]}...")
            print(f"   基线: N={base_neut} D={base_decay}")

            tasks = []  # 本种子的测试任务列表

            # ── Phase A: 中性化阶梯扫描 ──
            # 策略：固定 decay/delay/truncation，只变中性化
            # 原因：中性化是最有效的 Sharpe 提升器（小贴士 16）
            for u in Config.SWEEP_UNIVERSES:       # 遍历股票池（TOP3000, TOP1000 等）
                for n in Config.SWEEP_NEUTS:        # 遍历中性化级别
                    # 生成唯一 key，避免重复测试
                    combo_key = f"{expr}|{u}|{n}|{base_decay}|1|0.08|SWP_NEUT"

                    if combo_key not in sweep_tested:
                        tasks.append({
                            "expression": expr,
                            "universe": u,
                            "neutralization": n,
                            "decay": base_decay,
                            "delay": 1,           # sweep 固定 delay=1
                            "truncation": 0.08,   # 固定截断值
                            "track": "SWEEP_NEUT", # 标记：中性化扫描
                            "combo_key": combo_key,
                            "components": {"tune_phase": "sweep_neut", "neutralization": n}
                        })

            # ── Phase B: Decay + Truncation 联合扫描 ──
            # 策略：用最佳中性化（SUBINDUSTRY）测 Decay×Truncation
            for d in Config.SWEEP_DECAYS:          # 遍历 Decay 值
                for trunc in SWEEP_TRUNCATIONS:    # 遍历截断值
                    for dl in [1]:                 # delay 固定为 1
                        combo_key = f"{expr}|TOP3000|SUBINDUSTRY|{d}|{dl}|{trunc}|SWP_DECAY"

                        if combo_key not in sweep_tested:
                            tasks.append({
                                "expression": expr,
                                "universe": "TOP3000",
                                "neutralization": "SUBINDUSTRY",  # 固定用最细粒度
                                "decay": d,
                                "delay": dl,
                                "truncation": trunc,
                                "track": "SWEEP_DECAY",  # 标记：Decay扫描
                                "combo_key": combo_key,
                                "components": {"tune_phase": "sweep_decay", "decay": d,
                                              "truncation": trunc}
                            })

            # 如果没有新任务，跳过
            if not tasks:
                print(f"  ⏭️ 所有组合已测，跳过")
                continue

            # 打印任务统计
            neut_count = len([t for t in tasks if t['track'] == 'SWEEP_NEUT'])
            decay_count = len([t for t in tasks if t['track'] == 'SWEEP_DECAY'])
            print(f"  🚀 {len(tasks)} 个组合 (中性化:{neut_count} + Decay×Trunc:{decay_count})")

            # ── 4. 批量模拟 ──
            # simulate_and_poll 会并发提交所有任务到 WorldQuant Brain API
            results = simulate_and_poll(tasks, "Sweep", kb)

            # 记录已测试的组合
            for r in results:
                if r and "combo_key" in r:
                    with open(SWEEP_HISTORY_FILE, 'a', encoding='utf-8') as f:
                        f.write(r['combo_key'] + '\n')
                    sweep_tested.add(r['combo_key'])

            # ── 5. 分析中性化阶梯效果 ──
            neut_results = [r for r in results
                           if r.get('track') == 'SWEEP_NEUT' and passes_risk_checks(r)]
            if neut_results:
                print(f"  📊 中性化阶梯效果:")
                for n in Config.SWEEP_NEUTS:
                    n_results = [r for r in neut_results if r.get('neutralization') == n]
                    if n_results:
                        best = max(n_results, key=lambda r: r['sharpe'])
                        print(f"      {n:14s}: Sharpe={best['sharpe']:.3f} Fit={best['fitness']:.3f}")

            # ── 6. 写入漏斗 ──
            # 获取当前的最终阈值（自适应或固定）
            final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
            writes = 0

            # 按 Sharpe 降序排列，逐个检查
            for r in sorted([x for x in results if x and passes_risk_checks(x)],
                           key=lambda x: x['sharpe'], reverse=True):
                if r['sharpe'] > final_threshold:
                    # OOS 检查
                    if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                        print(f"      ⚠️ [Sweep OOS淘汰] IS:{r['sharpe']:.2f}")
                    elif store_funnel.append(r, base_threshold=final_threshold):
                        writes += 1
                        print(f"  🏆 扫描斩获: Sharpe={r['sharpe']:.3f} | "
                              f"N={r.get('neutralization','?')} | D={r.get('decay','?')} | "
                              f"Trunc={r.get('truncation', 0.08)}")

            if writes == 0:
                print(f"  ➖ 本轮无新因子入漏斗")

            # 保存知识库
            kb.periodic_save()

            # 等待 10 秒，避免 API 限流
            time.sleep(10)

        # ── 7. 最终去重 ──
        store_funnel.dedup_by_structure()
