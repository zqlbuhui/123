# modes/retry_oos.py
"""
RetryOos 模式 — OOS 重试模式

功能：重试因 OOS 数据不可用而被拦截的 Alpha 因子

背景知识：
- OOS = Out-of-Sample（样本外数据）
- WorldQuant Brain 会先计算 IS（样本内）指标，再计算 OOS（样本外）指标
- 有时候 OOS 数据还没准备好（sharpe=0），这时候因子会被"暂缓"
- 这个模式就是重新检查这些"暂缓"的因子

使用场景：
- 流水线空闲期自动运行
- 手动触发：python run.py retry_oos

代码行数：94 行
"""

import os
import sys
import time

from .base import IEngineMode

# 添加父目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class RetryOosMode(IEngineMode):
    """
    OOS 重试模式

    工作流程：
    1. 加载 PENDING_OOS 队列（之前因 OOS 数据不可用而被拦截的因子）
    2. 逐个检查 OOS 数据是否已可用
    3. 如果可用，执行衰减检查（Sharpe 衰减 < 70%, Fitness 衰减 < 50%）
    4. 通过的因子写入漏斗
    5. 超过最大重试次数的因子被清除
    """

    def execute(self):
        """
        执行 OOS 重试验证（主函数）

        工作原理：
        - PENDING_OOS 队列是一个 JSON 文件，记录了所有"暂缓"的因子
        - 每个条目包含：alpha_id, is_sharpe, retry_count, result_snapshot
        - 最大重试次数由 Config.OOS_MAX_RETRY_ATTEMPTS 控制（默认 3 次）
        """
        # ── 延迟导入 ──
        from alpha_search import (
            Config,              # 配置（OOS_MAX_RETRY_ATTEMPTS, SHARPE_FINAL 等）
            _load_pending_oos,   # 加载待重试队列
            _save_pending_oos,   # 保存待重试队列
            _sess_lock,          # 会话锁（线程安全）
            sess,                # 全局 requests.Session（已登录的 API 会话）
            store_funnel         # 漏斗存储器
        )

        # ── 1. 加载待重试队列 ──
        pending = _load_pending_oos()

        # 如果队列为空，直接返回
        if not pending:
            print("✅ PENDING OOS 队列为空，无需重试")
            return

        print(f"\n🔄 OOS 重试验证 — 队列规模: {len(pending)}")

        # 统计变量
        retried = 0   # 已重试数
        passed = 0    # 通过数
        failed = 0    # 失败数
        purged = 0    # 清除数
        new_pending = []  # 新的待重试队列

        # ── 2. 逐个检查 ──
        for entry in pending:
            # 检查重试次数是否超限
            if entry['retry_count'] >= Config.OOS_MAX_RETRY_ATTEMPTS:
                print(f"  🗑️ 超过最大重试次数({Config.OOS_MAX_RETRY_ATTEMPTS}): {entry['alpha_id']}")
                purged += 1
                continue  # 跳过这个因子

            # 增加重试计数
            entry['retry_count'] += 1

            # 等待 2 秒，避免请求过快（API 限流）
            time.sleep(2)

            # 获取当前会话（线程安全）
            with _sess_lock:
                current_sess = sess

            # 如果会话不可用，放回队列
            if not current_sess:
                new_pending.append(entry)
                continue

            try:
                # ── 3. 调用 API 获取 OOS 数据 ──
                # GET /alphas/{alpha_id} 返回 alpha 的完整信息
                full = current_sess.get(
                    f"https://api.worldquantbrain.com/alphas/{entry['alpha_id']}",
                    timeout=30
                ).json()

                # 提取 OOS 指标
                os_sharpe = float(full.get("os", {}).get("sharpe") or 0)    # OOS Sharpe
                is_fitness = float(full.get("is", {}).get("fitness") or 0)  # IS Fitness
                os_fitness = float(full.get("os", {}).get("fitness") or 0)  # OOS Fitness
                retried += 1

                # ── 4. 检查 OOS 数据是否可用 ──
                if os_sharpe == 0:
                    # OOS 数据仍然不可用，放回队列等待下次重试
                    new_pending.append(entry)
                    print(f"  ⏳ 仍不可用 (重试{entry['retry_count']}): {entry['alpha_id']}")
                    continue

                # ── 5. 执行衰减检查 ──
                # 获取 IS Sharpe（之前保存的）
                is_sharpe = entry['is_sharpe']

                # 判断 1：OOS Sharpe 衰减不超过 70%
                # 公式：OOS > IS × 0.3
                # 例子：IS=2.0, OOS 必须 > 0.6 才算通过
                sharpe_ok = os_sharpe > is_sharpe * 0.3

                # 判断 2：OOS Fitness 衰减不超过 50%
                # 公式：OOS > IS × 0.5
                # 如果 OOS Fitness 为 0，视为通过（可能是数据问题）
                fitness_ok = (os_fitness == 0) or (os_fitness > is_fitness * 0.5)

                # ── 6. 处理结果 ──
                if sharpe_ok and fitness_ok:
                    # 通过！写入漏斗
                    passed += 1
                    print(f"  ✅ OOS补验通过: {entry['alpha_id']} | "
                          f"IS={is_sharpe:.2f} → OOS={os_sharpe:.2f}")

                    # 获取之前保存的结果快照
                    snapshot = entry.get('result_snapshot', {})
                    if snapshot:
                        # 补充 OOS 数据
                        snapshot['alpha_id'] = entry['alpha_id']
                        snapshot['os_sharpe'] = os_sharpe
                        snapshot['os_fitness'] = os_fitness
                        snapshot['sharpe'] = is_sharpe

                        # 写入漏斗
                        store_funnel.append(snapshot, base_threshold=Config.SHARPE_FINAL)
                else:
                    # 衰减太严重，淘汰
                    failed += 1
                    print(f"  ❌ OOS补验淘汰: {entry['alpha_id']} | "
                          f"IS={is_sharpe:.2f} → OOS={os_sharpe:.2f}")

            except Exception:
                # 网络异常等，放回队列
                new_pending.append(entry)

        # ── 7. 保存更新后的队列 ──
        _save_pending_oos(new_pending)

        # ── 8. 打印统计 ──
        print(f"📊 OOS 重试完成: 重试{retried} | 通过{passed} | 淘汰{failed} | 清除{purged} | "
              f"剩余队列: {len(new_pending)}\n")
