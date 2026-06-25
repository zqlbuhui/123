# modes/pipeline.py
"""
Pipeline 模式 — 全自主流水线

功能：自动串联全部模式，无需人工干预

核心思想：
- 把 Generate, Sweep, Tune, Mutate, Evolve 五个模式串起来
- 按照固定节奏自动执行
- 实现真正的"无人值守" Alpha 搜索

执行节奏：
  每轮必跑: Generate (N 代) + Sweep (Top 种子扫参)
  每 3 轮: Tune (参数调优)
  每 5 轮: Mutate (字段变异) + Evolve (结构进化)

代码行数：265 行
"""

import os
import sys
import time
import signal

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class PipelineMode(IEngineMode):
    """
    全自主流水线模式

    工作流程：
    1. 初始化：获取字段、知识库、AI 组件
    2. 主循环（每轮）：
       a. Phase A: Generate（生成 N 代）
       b. Phase B: Sweep（Top 种子扫参）
       c. Phase C: Tune（每 3 轮，参数调优）
       d. Phase D: Mutate（每 5 轮，字段变异）
       e. Phase E: Evolve（每 5 轮，结构进化）
    3. 保存状态，进入下一轮

    命令行参数：
    - argv[2]: Generate 代数（默认 15）
    - argv[3]: Sweep 种子数（默认 20）
    - argv[4]: 总轮数（默认 0 = 无限）
    """

    def execute(self):
        """
        执行全自主流水线（主函数）

        四段式流水线说明：
        - Stage 1: 静态检查（零 API 消耗）
          * 括号匹配
          * 函数名合法性
          * 参数数量
          * 未来函数检查
          * 字段名黑名单

        - Stage 2: IS 模拟（调用 WorldQuant Brain API）
          * Generate: LLM + 模板生成
          * Sweep: 参数扫描
          * Tune: 参数调优
          * Mutate: 字段变异
          * Evolve: 结构进化

        - Stage 3: OOS 衰减检查
          * Sharpe 衰减 < 70%
          * Fitness 衰减 < 50%

        - Stage 4: 归因持久化
          * 写入 SQLite 数据库
          * 写入 CSV 漏斗
          * 计算归因信息（信号类型、字段类别等）
        """
        # ── 延迟导入 ──
        import pandas as pd
        from alpha_search import (
            Config,                        # 配置
            _shutdown_event,               # 关闭信号
            _signal_handler,               # 信号处理器
            get_fields,                    # 获取字段
            KnowledgeBase,                 # 知识库
            Checkpoint,                    # 检查点
            SmartFieldSelector,            # 智能字段选择器
            LLMAgent,                      # LLM 代理
            FeedbackCollector,             # 反馈收集器
            AIAdvisor,                     # AI 顾问
            AIStrategist,                  # AI 策略师
            adaptive,                      # 自适应阈值
            _is_field_blacklisted,         # 字段黑名单检查
            _run_generate_iteration,       # 核心迭代函数
            _save_all,                     # 保存所有状态
            simulate_and_poll,             # 批量模拟
            passes_risk_checks,            # 风控检查
            quick_oos_check,               # OOS 检查
            store_funnel,                  # 漏斗存储器
            get_db,                        # 获取数据库
            _restore_adaptive_from_checkpoint,  # 从断点恢复
            KB_FILE,                       # 知识库文件路径
            CHECKPOINT_FILE,               # 检查点文件路径
            HISTORY_FILE,                  # 历史文件路径
            SEED_FILE,                     # 种子文件路径
            RESULTS_FILE,                  # 漏斗文件路径
            SWEEP_HISTORY_FILE,            # 扫荡历史文件路径
            _append_history                # 追加历史记录
        )

        # ── 1. 注册信号处理器 ──
        signal.signal(signal.SIGINT, _signal_handler)
        signal.signal(signal.SIGTERM, _signal_handler)

        start_time = time.time()

        # ── 2. 获取字段 ──
        all_fields = get_fields()
        if not all_fields:
            print("❌ 未获取到任何字段，请检查网络连接和 API 登录状态")
            return

        # 过滤黑名单字段
        blacklisted_fields = [f for f in all_fields if _is_field_blacklisted(f)]
        if blacklisted_fields:
            all_fields = [f for f in all_fields if not _is_field_blacklisted(f)]
            print(f"🚫 已过滤 {len(blacklisted_fields)} 个黑名单字段，剩余 {len(all_fields)} 个可用字段")

        # ── 3. 初始化组件 ──
        kb = KnowledgeBase(KB_FILE)
        ckp = Checkpoint(CHECKPOINT_FILE)
        field_selector = SmartFieldSelector(kb, all_fields)
        db = get_db()

        # ── 4. AI 自主性组件初始化 ──
        feedback_collector = FeedbackCollector()
        llm_agent = LLMAgent()
        llm_agent.set_feedback_collector(feedback_collector)
        ai_advisor = AIAdvisor(llm_agent, feedback_collector)
        ai_strategist = AIStrategist(llm_agent, feedback_collector, adaptive)

        # 注入到 _run_generate_iteration 供 Generate 阶段使用
        _run_generate_iteration._llm_agent = llm_agent
        _run_generate_iteration._feedback_collector = feedback_collector

        # ── 5. 加载历史记录 ──
        tested = set()
        if os.path.exists(HISTORY_FILE):
            try:
                tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
            except Exception:
                tested = set()

        # ── 6. 从断点恢复 ──
        gen = ckp.data.get("gen", 0) + 1
        consecutive_empty = 0

        # ── 7. 流水线参数 ──
        # 可通过命令行参数覆盖默认值
        # 用法：python run.py pipeline 20 30 10
        # 含义：每轮 20 代，扫描 30 个种子，总共 10 轮
        PIPELINE_GENERATIONS = int(sys.argv[2]) if len(sys.argv) > 2 else 15   # 每轮 generate 代数
        PIPELINE_SWEEP_TOP = int(sys.argv[3]) if len(sys.argv) > 3 else 20     # sweep 种子数
        PIPELINE_ROUNDS = int(sys.argv[4]) if len(sys.argv) > 4 else 0         # 总轮数（0=无限）

        round_num = 1

        # ── 8. 打印启动信息 ──
        print(f"\n{'='*60}")
        print(f"🚀 四段式全自主流水线启动")
        print(f"{'='*60}")
        print(f"  Stage 1: 静态检查 — 括号/未来函数/字段名验证（零API消耗）")
        print(f"  Stage 2: IS模拟 — 每轮 {PIPELINE_GENERATIONS} 代 generate + Top{PIPELINE_SWEEP_TOP} sweep")
        print(f"  Stage 3: OOS直读 — Sharpe+Fitness 双重衰减检查")
        print(f"  Stage 4: 归因持久化 — SQLite ({db.db_path})")
        print(f"  每轮必跑: Generate + Sweep")
        print(f"  每3轮附加: Tune (参数调优)")
        print(f"  每5轮附加: Mutate (字段变异) + Evolve (结构进化)")
        print(f"  总轮数: {'无限' if PIPELINE_ROUNDS == 0 else PIPELINE_ROUNDS}")
        print(f"  数据库现有: {db.count()} 条记录")
        print(f"{'='*60}\n")

        # ── 9. 主循环 ──
        while True:
            # 检查退出信号
            if _shutdown_event.is_set():
                print("🛑 退出流水线 — 保存所有状态...")
                _save_all(kb, ckp, gen, len(tested))
                break

            # 检查是否完成所有轮次
            if PIPELINE_ROUNDS > 0 and round_num > PIPELINE_ROUNDS:
                print(f"✅ 已完成 {PIPELINE_ROUNDS} 轮流水线，正常退出")
                break

            print(f"\n{'#'*55}")
            print(f"# 流水线 第 {round_num} 轮")
            print(f"{'#'*55}")

            # ── 9.1 AI 策略决策 ──
            # AI 策略师会根据当前状态决定下一步行动
            current_state = {
                "funnel_count": len(pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8'))
                               if os.path.exists(RESULTS_FILE) else 0,
                "seed_count": len(pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8'))
                              if os.path.exists(SEED_FILE) else 0,
                "recent_discovery_rate": feedback_collector.stats.get("generations", 0),
                "recent_success_rate": 0,
                "total_tested": len(tested),
                "current_gen": gen,
                "db_count": db.count(),
            }
            ai_decision = ai_strategist.decide_next_action(current_state)

            # ============================================
            # Phase A: Generate（Stage 1+2 前半）
            # ============================================
            print(f"\n📌 Phase A: Generate ({PIPELINE_GENERATIONS} 代)")
            phase_a_start = time.time()
            round_funnel_writes = 0

            for g in range(PIPELINE_GENERATIONS):
                if _shutdown_event.is_set():
                    break

                print(f"\n{'─'*40}\n🧬 [Pipeline Gen] 世代 {gen} | 已测: {len(tested)} 条\n{'─'*40}")

                # 执行一次迭代
                iter_result = _run_generate_iteration(
                    gen, tested, kb, field_selector,
                    consecutive_empty, include_s4_flip=False  # Pipeline 不用 S4 Flip
                )

                if iter_result['exhausted']:
                    _save_all(kb, ckp, gen, len(tested))
                    break

                if iter_result['empty']:
                    consecutive_empty += 1
                    _save_all(kb, ckp, gen, len(tested))
                    gen += 1
                    time.sleep(5)
                    continue

                consecutive_empty = 0
                round_funnel_writes += iter_result['funnel_writes']
                _save_all(kb, ckp, gen, len(tested))
                gen += 1
                time.sleep(3)

            phase_a_elapsed = time.time() - phase_a_start
            print(f"\n  ⏱️  Phase A 完成: {phase_a_elapsed:.0f}s | 入漏斗: {round_funnel_writes} 个")

            # ============================================
            # Phase B: Sweep（Stage 2 后半 —— 参数扫描）
            # ============================================
            if os.path.exists(SEED_FILE) and PIPELINE_SWEEP_TOP > 0:
                print(f"\n📌 Phase B: Sweep (Top {PIPELINE_SWEEP_TOP} 种子)")
                phase_b_start = time.time()

                try:
                    seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
                    if len(seeds) > 0:
                        # AI 推荐 sweep 目标
                        if llm_agent.enabled:
                            recommended = ai_advisor.advise_sweep_targets(seeds, top_n=PIPELINE_SWEEP_TOP)
                            if recommended:
                                top_seeds = pd.DataFrame(recommended)
                                print(f"  🧠 AI 推荐了 {len(top_seeds)} 个 sweep 目标")
                            else:
                                top_seeds = seeds.sort_values('sharpe', ascending=False).drop_duplicates('expression').head(PIPELINE_SWEEP_TOP)
                        else:
                            top_seeds = seeds.sort_values('sharpe', ascending=False).drop_duplicates('expression').head(PIPELINE_SWEEP_TOP)

                        sweep_tested = (set(open(SWEEP_HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
                                        if os.path.exists(SWEEP_HISTORY_FILE) else set())
                        sweep_writes = 0

                        for _, row in top_seeds.iterrows():
                            if _shutdown_event.is_set():
                                break

                            expr = row['expression']
                            base_decay = int(row.get('decay', 10))

                            sweep_tasks = []

                            # 中性化扫描
                            for u in Config.SWEEP_UNIVERSES:
                                for n in Config.SWEEP_NEUTS:
                                    combo_key = f"{expr}|{u}|{n}|{base_decay}|1|0.08|SWP_PIPE"
                                    if combo_key not in sweep_tested:
                                        sweep_tasks.append({
                                            "expression": expr, "universe": u, "neutralization": n,
                                            "decay": base_decay, "delay": 1, "truncation": 0.08,
                                            "track": "PIPE_SWEEP",
                                            "combo_key": combo_key,
                                            "components": {"tune_phase": "pipeline_sweep"}
                                        })

                            # Decay 扫描
                            for d in Config.SWEEP_DECAYS:
                                combo_key = f"{expr}|TOP3000|SUBINDUSTRY|{d}|1|0.08|SWP_PIPE"
                                if combo_key not in sweep_tested:
                                    sweep_tasks.append({
                                        "expression": expr, "universe": "TOP3000",
                                        "neutralization": "SUBINDUSTRY", "decay": d,
                                        "delay": 1, "truncation": 0.08,
                                        "track": "PIPE_SWEEP",
                                        "combo_key": combo_key,
                                        "components": {"tune_phase": "pipeline_sweep"}
                                    })

                            if not sweep_tasks:
                                continue

                            print(f"  🔬 扫描: {expr[:55]}... ({len(sweep_tasks)} 组合)")
                            sweep_results = simulate_and_poll(sweep_tasks, "PipeSweep", kb)

                            # 记录已测试
                            for r in sweep_results:
                                if r and "combo_key" in r:
                                    with open(SWEEP_HISTORY_FILE, 'a', encoding='utf-8') as f:
                                        f.write(r['combo_key'] + '\n')
                                    sweep_tested.add(r['combo_key'])

                            # 写入漏斗
                            final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
                            for r in sorted([x for x in sweep_results if x and passes_risk_checks(x)],
                                            key=lambda x: x['sharpe'], reverse=True):
                                if r['sharpe'] > final_threshold:
                                    if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                                        print(f"      ⚠️ [Sweep OOS淘汰] IS:{r['sharpe']:.2f}")
                                    elif store_funnel.append(r, base_threshold=final_threshold):
                                        sweep_writes += 1
                                        print(f"  🏆 扫描斩获: Sharpe={r['sharpe']:.3f} | "
                                              f"N={r.get('neutralization','?')} | D={r.get('decay','?')}")

                            time.sleep(5)

                        phase_b_elapsed = time.time() - phase_b_start
                        print(f"  ⏱️  Phase B 完成: {phase_b_elapsed:.0f}s | 扫插入漏斗: {sweep_writes} 个")
                except Exception as e:
                    print(f"  ⚠️ Phase B sweep 异常: {e}")

            # ============================================
            # Phase C: Tune（每 3 轮执行一次）
            # ============================================
            if round_num % 3 == 0:
                print(f"\n📌 Phase C: Tune (漏斗候选参数调优)")
                from .tune import TuneMode
                TuneMode().execute()

            # ============================================
            # Phase D: Mutate（每 5 轮执行一次）
            # ============================================
            if round_num % 5 == 0:
                print(f"\n📌 Phase D: Mutate (字段变异)")
                from .mutate import MutateMode
                MutateMode().execute()

            # ============================================
            # Phase E: Evolve（每 5 轮执行一次）
            # ============================================
            if round_num % 5 == 0:
                print(f"\n📌 Phase E: Evolve (结构进化)")
                from .evolve import EvolveMode
                EvolveMode().execute()

            # ── 下一轮 ──
            round_num += 1
            time.sleep(5)

        # ── 10. 保存所有状态 ──
        _save_all(kb, ckp, gen, len(tested))
