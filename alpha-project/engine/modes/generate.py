# modes/generate.py
"""
Generate 模式 — 主搜索模式

功能：LLM 生成 + 模板生成 + 知识库驱动的 Alpha 因子搜索
开始想只全部用ast树生成的但是发现用这个生成的话就太复杂了，所以就舍弃了。


核心思想：
- 用 LLM（大语言模型）生成 Alpha 表达式创意
- 结合知识库的历史数据，选择最优的字段和参数
- 逐代迭代，不断优化

代码行数：123 行
"""

import os
import sys
import time
import signal

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class GenerateMode(IEngineMode):
    """
    主搜索模式

    工作流程：
    1. 初始化：获取字段、知识库、检查点
    2. 主循环：
       a. LLM 生成表达式（奇数代：反馈增强，4的倍数代：反思模式）
       b. 本地模板生成（补充 LLM 不足）
       c. 静态验证（AST 解析）
       d. IS 模拟（调用 WorldQuant Brain API）
       e. OOS 检查（样本外衰减检查）
       f. 归因持久化（写入 SQLite + CSV）
    3. 每 5 代输出 AI 反馈报告
    4. 每 20 代输出漏斗健康报告
    """

    def execute(self):
        """
        执行主搜索（主函数）

        LLM 触发策略：
        - 奇数代：反馈增强模式（注入历史数据，告诉 LLM 什么有效）
        - 4 的倍数代：反思模式（先分析历史失败，再生成新创意）
        - 其他偶数代：纯模板（节省 API 配额）

        静态验证（Stage 1，零 API 消耗）：
        - 括号匹配检查
        - 函数名合法性检查
        - 参数数量检查
        - 未来函数检查（不能用未来数据）
        - 字段名黑名单检查
        """
        # ── 延迟导入 ──
        from alpha_search import (
            Config,                        # 配置
            _shutdown_event,               # 关闭信号（Ctrl+C 触发）
            _signal_handler,               # 信号处理器
            get_fields,                    # 获取所有可用字段
            KnowledgeBase,                 # 知识库
            NegativeKnowledge,             # 负面知识库
            LayeredKnowledgeBase,          # 分层知识库
            SmartFieldSelector,            # 智能字段选择器
            Checkpoint,                    # 检查点管理
            _is_field_blacklisted,         # 字段黑名单检查
            _run_generate_iteration,       # 核心迭代函数
            _save_all,                     # 保存所有状态
            _print_summary,                # 打印总结
            store_funnel,                  # 漏斗存储器
            KB_FILE,                       # 知识库文件路径
            NEGATIVE_KB_FILE,              # 负面知识库文件路径
            CHECKPOINT_FILE,               # 检查点文件路径
            HISTORY_FILE,                  # 历史文件路径
            RESULTS_FILE                   # 漏斗文件路径
        )

        # ── 1. 注册信号处理器 ──
        # 捕获 Ctrl+C 和 kill 信号，优雅退出
        signal.signal(signal.SIGINT, _signal_handler)
        signal.signal(signal.SIGTERM, _signal_handler)

        start_time = time.time()

        # ── 2. 获取所有可用字段 ──
        # 从 WorldQuant Brain API 获取字段列表
        all_fields = get_fields()
        if not all_fields:
            print("❌ 未获取到任何字段，请检查网络连接和 API 登录状态")
            return

        # ── 3. 过滤黑名单字段 ──
        # 黑名单字段：之前被 API 拒绝的字段（不存在或已改名）
        blacklisted_fields = [f for f in all_fields if _is_field_blacklisted(f)]
        if blacklisted_fields:
            all_fields = [f for f in all_fields if not _is_field_blacklisted(f)]
            print(f"🚫 已过滤 {len(blacklisted_fields)} 个黑名单字段，剩余 {len(all_fields)} 个可用字段")

        # ── 4. 初始化组件 ──
        kb = KnowledgeBase(KB_FILE)                    # UCB 知识库
        negative_kb = NegativeKnowledge(NEGATIVE_KB_FILE)  # 负面知识库
        layered_kb = LayeredKnowledgeBase(kb, negative_kb, [])  # 分层知识库
        ckp = Checkpoint(CHECKPOINT_FILE)              # 检查点（断点恢复）
        field_selector = SmartFieldSelector(kb, all_fields)  # 智能字段选择

        # ── 5. 加载已测试的历史记录 ──
        tested = set()
        if os.path.exists(HISTORY_FILE):
            try:
                tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
            except IOError as e:
                print(f"    ⚠️ 历史文件加载失败: {e}")
                tested = set()

        # ── 6. 从断点恢复 ──
        gen = ckp.data.get("gen", 0) + 1  # 当前世代号
        consecutive_empty = 0              # 连续空世代计数

        print(f"📌 从第 {gen} 代恢复 (已测 {len(tested)} 条)" if gen > 1
              else f"🚀 全新启动 (已测 {len(tested)} 条)")

        # ── 7. AI 组件初始化 ──
        print(f"🧠 AI 自主性已启用：反馈收集 + 反思生成 + 反馈增强")
        _run_generate_iteration._negative_kb = negative_kb
        _run_generate_iteration._layered_kb = layered_kb

        # ── 8. 主循环 ──
        while True:
            # 检查是否收到退出信号
            if _shutdown_event.is_set():
                print("🛑 退出循环 — 保存所有状态...")
                _save_all(kb, ckp, gen, len(tested))
                _print_summary(start_time, gen, len(tested))
                return

            # 打印世代信息
            print(f"\n{'='*45}\n🧬 [Generate] 世代 {gen} | 已测: {len(tested)} 条\n{'='*45}")

            # ── 9. 执行一次迭代 ──
            # _run_generate_iteration 是核心函数，包含：
            # - LLM 生成
            # - 模板生成
            # - 静态验证
            # - IS 模拟
            # - OOS 检查
            # - 归因持久化
            iter_result = _run_generate_iteration(
                gen, tested, kb, field_selector,
                consecutive_empty, include_s4_flip=True
            )

            # ── 10. 处理迭代结果 ──
            if iter_result['exhausted']:
                # 搜索空间枯竭，退出
                _save_all(kb, ckp, gen, len(tested))
                break

            if iter_result['empty']:
                # 本代为空，增加计数器
                consecutive_empty += 1
                _save_all(kb, ckp, gen, len(tested))
                gen += 1
                time.sleep(5)
                continue

            # 本代有结果，重置计数器
            consecutive_empty = 0

            # 保存状态
            _save_all(kb, ckp, gen, len(tested))

            # 每 5 代去重漏斗
            if gen % 5 == 0:
                store_funnel.dedup_by_structure()

            # 每 20 代输出漏斗健康报告
            if gen % 20 == 0 and os.path.exists(RESULTS_FILE):
                import pandas as pd
                df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
                print(f"  📊 漏斗健康: {len(df)} 因子 | "
                      f"均值 Sharpe={df['sharpe'].mean():.2f} | "
                      f"中位数 Sharpe={df['sharpe'].median():.2f}")

            # ── 11. AI 反馈报告（每 10 代） ──
            if gen % 10 == 0:
                feedback_collector = getattr(_run_generate_iteration, '_feedback_collector', None)
                if feedback_collector and feedback_collector.generation_log:
                    fb_stats = feedback_collector.stats
                    print(f"\n  🧠 AI 反馈报告:")
                    print(f"     追踪代数: {fb_stats['generations']}")
                    print(f"     成功模式: {fb_stats['success_patterns']}")
                    print(f"     字段追踪: {fb_stats['fields_tracked']}")

                    # 显示 Top 3 成功字段
                    field_report = feedback_collector.get_field_effectiveness_report(top_n=3)
                    if field_report and "暂无" not in field_report:
                        print(f"     {field_report[:200]}...")

            # ── 12. 下一代 ──
            gen += 1
            time.sleep(3)  # 等待 3 秒，避免 API 限流

        # ── 13. 打印最终总结 ──
        _print_summary(start_time, gen, len(tested))
