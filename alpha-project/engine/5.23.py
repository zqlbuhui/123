#这个还没有使用
#但是真是神了，我想吃汉堡，这也被我看做一种心理活动的状态，多人必定会给我们更大的勇气吧算是。
#现在我认为我们现在在alpha_seeds_fundamental6.csv大部分都没有进行二次测试
#现在上面的问题解决了，但是如果要改到云端我的fundamental6的需要二阶测试的还要和我的那个存因子的文件，还有黑名单.
#这个是带有sqlite版本的，注意一下
import os
import sys
import time
import json
import random
import string
import signal
import threading
import queue
import traceback
import pandas as pd
import requests
import copy
import re
import ast
import concurrent.futures
import hashlib
import math
import sqlite3
from abc import ABC, abstractmethod
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field

# ── 引入新模块 ──
from config import Config as _NewConfig, logger as _module_logger, setup_logging
from utils import (
    extract_json_from_llm as _extract_json_from_llm,
    clean_expression_prefix as _clean_expression_prefix,
    clean_expressions_batch as _clean_expressions_batch,
    build_blacklist_warning as _build_blacklist_warning,
    safe_literal_eval as _safe_literal_eval,
    load_history_set as _load_history_set,
    make_task as _make_task,
    apply_ts_fix_loop as _apply_ts_fix_loop,
    passes_risk_checks as _passes_risk_checks,
    safe_format as _safe_format,
)
from validator import (
    ValidationResult as _ValidationResult,
    ASTNode as _ASTNode,
    LiteralNode as _LiteralNode,
    FieldRefNode as _FieldRefNode,
    FuncCallNode as _FuncCallNode,
    Token as _Token,
    TokenObj as _TokenObj,
    FastExprLexer as _FastExprLexer,
    FastExprParser as _FastExprParser,
    AlphaStaticValidator as _AlphaStaticValidator,
    preprocess_llm_expression as _preprocess_llm_expression,
    KNOWN_OPS as _KNOWN_OPS_NEW,
    expression_fingerprint as _expression_fingerprint,
    expressions_too_similar as _expressions_too_similar,
    infer_field_dimension as _infer_field_dimension,
)
from scoring import (
    CompositeScore as _CompositeScore,
    compute_composite_score as _compute_composite_score,
    composite_gate as _composite_gate,
    _sigmoid_normalize as _sigmoid_normalize,
)

_shutdown_event = threading.Event()  # 线程安全的关闭信号

# ==========================================
# 全局配置 —— 从 config.py 模块导入
# ==========================================
Config = _NewConfig  # 使用新模块的 Config（含所有配置项 + 魔法数字）


# ==========================================
# AI 反馈收集器 —— 收集运行时数据，生成结构化反馈
# ==========================================
class FeedbackCollector:
    """收集搜索反馈，生成 LLM 可理解的结构化报告。

    设计意图：
      - 记录每代的成功/失败数据
      - 分析成功模式和失败模式
      - 生成结构化反馈报告，注入 LLM prompt
    """

    def __init__(self, max_history=50):
        self.generation_log = []        # 每代的详细记录
        self.success_patterns = []      # 成功模式
        self.failure_patterns = []      # 失败模式
        self.field_effectiveness = {}   # 字段效果统计
        self.template_effectiveness = {}  # 模板效果统计
        self.max_history = max_history
        self._lock = threading.Lock()

    def record_generation(self, gen: int, tasks: list, results: list,
                          pass_s1: list, funnel_writes: int):
        """记录一代的完整数据。

        Args:
            gen: 世代号
            tasks: 本代生成的任务列表
            results: Stage 1 模拟结果
            pass_s1: 通过 Stage 1 的结果
            funnel_writes: 入漏斗数量
        """
        with self._lock:
            record = {
                "gen": gen,
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "tasks_count": len(tasks),
                "results_count": len(results),
                "pass_s1_count": len(pass_s1),
                "funnel_writes": funnel_writes,
                "success_rate": len(pass_s1) / max(len(tasks), 1),
                "tasks": [],
                "results_summary": [],
            }

            # 记录任务详情（最多保留前 20 个）
            for t in tasks[:20]:
                task_info = {
                    "expression": t.get("expression", "")[:100],
                    "track": t.get("track", ""),
                    "universe": t.get("universe", ""),
                    "neutralization": t.get("neutralization", ""),
                    "decay": t.get("decay", 0),
                    "components": {
                        k: str(v)[:50] for k, v in
                        (t.get("components") or {}).items()
                        if k in ("field1", "field2", "field3", "template",
                                 "dataset_type")
                    }
                }
                record["tasks"].append(task_info)

            # 记录结果详情
            for r in results[:20]:
                result_info = {
                    "expression": r.get("expression", "")[:100],
                    "sharpe": r.get("sharpe", 0),
                    "fitness": r.get("fitness", 0),
                    "turnover": r.get("turnover", 0),
                    "passed": r in pass_s1 if pass_s1 else False,
                    "track": r.get("track", ""),
                }
                record["results_summary"].append(result_info)

                # 更新字段效果统计
                comp = r.get("components", {})
                if isinstance(comp, str):
                    try:
                        comp = ast.literal_eval(comp)
                    except Exception:
                        comp = {}
                for field_key in ("field1", "field2", "field3"):
                    f = comp.get(field_key)
                    if f:
                        if f not in self.field_effectiveness:
                            self.field_effectiveness[f] = {
                                "attempts": 0, "successes": 0,
                                "total_sharpe": 0, "best_sharpe": 0
                            }
                        self.field_effectiveness[f]["attempts"] += 1
                        self.field_effectiveness[f]["total_sharpe"] += r.get("sharpe", 0)
                        self.field_effectiveness[f]["best_sharpe"] = max(
                            self.field_effectiveness[f]["best_sharpe"],
                            r.get("sharpe", 0)
                        )
                        if r.get("sharpe", 0) > 0.3:
                            self.field_effectiveness[f]["successes"] += 1

                # 更新模板效果统计
                tpl = comp.get("template")
                if tpl:
                    tpl_short = str(tpl)[:80]
                    if tpl_short not in self.template_effectiveness:
                        self.template_effectiveness[tpl_short] = {
                            "attempts": 0, "successes": 0, "total_sharpe": 0
                        }
                    self.template_effectiveness[tpl_short]["attempts"] += 1
                    self.template_effectiveness[tpl_short]["total_sharpe"] += r.get("sharpe", 0)
                    if r.get("sharpe", 0) > 0.3:
                        self.template_effectiveness[tpl_short]["successes"] += 1

            # 记录成功/失败模式
            if pass_s1:
                for r in pass_s1[:5]:
                    self.success_patterns.append({
                        "gen": gen,
                        "expression": r.get("expression", "")[:100],
                        "sharpe": r.get("sharpe", 0),
                        "track": r.get("track", ""),
                        "dataset_type": (r.get("components") or {}).get("dataset_type", ""),
                    })

            # 记录失败原因
            failed = [r for r in results if r.get("sharpe", 0) <= 0.1]
            for r in failed[:5]:
                self.failure_patterns.append({
                    "gen": gen,
                    "expression": r.get("expression", "")[:80],
                    "sharpe": r.get("sharpe", 0),
                    "reason": "low_sharpe",
                })

            self.generation_log.append(record)

            # 限制历史大小
            if len(self.generation_log) > self.max_history:
                self.generation_log = self.generation_log[-self.max_history:]
            if len(self.success_patterns) > 100:
                self.success_patterns = self.success_patterns[-100:]
            if len(self.failure_patterns) > 100:
                self.failure_patterns = self.failure_patterns[-100:]

    def get_feedback_summary(self, last_n: int = 5) -> str:
        """生成最近 N 代的反馈摘要，用于注入 LLM prompt。"""
        with self._lock:
            if not self.generation_log:
                return "暂无历史反馈数据。"

            recent = self.generation_log[-last_n:]
            lines = []
            lines.append(f"## 最近 {len(recent)} 代搜索反馈\n")

            # 汇总统计
            total_tasks = sum(r["tasks_count"] for r in recent)
            total_pass = sum(r["pass_s1_count"] for r in recent)
            total_funnel = sum(r["funnel_writes"] for r in recent)
            avg_success = sum(r["success_rate"] for r in recent) / max(len(recent), 1)

            lines.append(f"- 总测试数: {total_tasks}")
            lines.append(f"- S1通过数: {total_pass}")
            lines.append(f"- 入漏斗数: {total_funnel}")
            lines.append(f"- 平均通过率: {avg_success:.1%}")

            # 成功案例
            if self.success_patterns:
                lines.append(f"\n### 成功案例 (Top 5)")
                sorted_success = sorted(self.success_patterns,
                                       key=lambda x: x.get("sharpe", 0),
                                       reverse=True)[:5]
                for s in sorted_success:
                    lines.append(f"  - Sharpe={s['sharpe']:.2f} | "
                               f"Track={s['track']} | {s['expression'][:60]}")

            # 失败案例
            if self.failure_patterns:
                lines.append(f"\n### 失败案例 (最近 3 个)")
                for f in self.failure_patterns[-3:]:
                    lines.append(f"  - Sharpe={f['sharpe']:.2f} | "
                               f"原因={f['reason']} | {f['expression'][:60]}")

            return "\n".join(lines)

    def get_success_analysis(self) -> str:
        """分析成功因子的共性。"""
        with self._lock:
            if not self.success_patterns:
                return "暂无成功案例。"

            lines = ["## 成功模式分析\n"]

            # 按 track 分组统计
            track_stats = defaultdict(lambda: {"count": 0, "avg_sharpe": 0, "total_sharpe": 0})
            for s in self.success_patterns:
                track = s.get("track", "unknown")
                track_stats[track]["count"] += 1
                track_stats[track]["total_sharpe"] += s.get("sharpe", 0)

            lines.append("### 按来源分组")
            for track, stats in sorted(track_stats.items(),
                                       key=lambda x: x[1]["count"], reverse=True):
                avg = stats["total_sharpe"] / max(stats["count"], 1)
                lines.append(f"  - {track}: {stats['count']}个, 平均Sharpe={avg:.2f}")

            # 按 dataset_type 分组
            ds_stats = defaultdict(lambda: {"count": 0, "total_sharpe": 0})
            for s in self.success_patterns:
                ds = s.get("dataset_type", "unknown") or "unknown"
                ds_stats[ds]["count"] += 1
                ds_stats[ds]["total_sharpe"] += s.get("sharpe", 0)

            lines.append("\n### 按数据集类型分组")
            for ds, stats in sorted(ds_stats.items(),
                                    key=lambda x: x[1]["count"], reverse=True):
                avg = stats["total_sharpe"] / max(stats["count"], 1)
                lines.append(f"  - {ds}: {stats['count']}个, 平均Sharpe={avg:.2f}")

            return "\n".join(lines)

    def get_failure_analysis(self) -> str:
        """分析失败因子的共性。"""
        with self._lock:
            if not self.failure_patterns:
                return "暂无失败案例。"

            lines = ["## 失败模式分析\n"]
            lines.append(f"- 失败总数: {len(self.failure_patterns)}")

            # 失败原因统计
            reason_counts = defaultdict(int)
            for f in self.failure_patterns:
                reason_counts[f.get("reason", "unknown")] += 1

            lines.append("\n### 失败原因分布")
            for reason, count in sorted(reason_counts.items(),
                                        key=lambda x: x[1], reverse=True):
                lines.append(f"  - {reason}: {count}个")

            return "\n".join(lines)

    def get_field_effectiveness_report(self, top_n: int = 10) -> str:
        """生成字段效果报告。"""
        with self._lock:
            if not self.field_effectiveness:
                return "暂无字段效果数据。"

            lines = ["## 字段效果排名\n"]

            # 按成功率排序
            scored_fields = []
            for f, stats in self.field_effectiveness.items():
                if stats["attempts"] >= 3:  # 至少测试 3 次才有统计意义
                    success_rate = stats["successes"] / max(stats["attempts"], 1)
                    avg_sharpe = stats["total_sharpe"] / max(stats["attempts"], 1)
                    scored_fields.append((f, success_rate, avg_sharpe, stats))

            scored_fields.sort(key=lambda x: (x[1], x[2]), reverse=True)

            lines.append("### 最有效字段 (Top 10)")
            for f, sr, avg, stats in scored_fields[:top_n]:
                lines.append(f"  - {f}: 成功率={sr:.1%}, "
                           f"平均Sharpe={avg:.2f}, "
                           f"测试{stats['attempts']}次")

            lines.append("\n### 最差字段 (Bottom 5)")
            for f, sr, avg, stats in scored_fields[-5:]:
                lines.append(f"  - {f}: 成功率={sr:.1%}, "
                           f"平均Sharpe={avg:.2f}, "
                           f"测试{stats['attempts']}次")

            return "\n".join(lines)

    def get_template_effectiveness_report(self, top_n: int = 5) -> str:
        """生成模板效果报告。"""
        with self._lock:
            if not self.template_effectiveness:
                return "暂无模板效果数据。"

            lines = ["## 模板效果排名\n"]

            scored = []
            for tpl, stats in self.template_effectiveness.items():
                if stats["attempts"] >= 2:
                    success_rate = stats["successes"] / max(stats["attempts"], 1)
                    avg_sharpe = stats["total_sharpe"] / max(stats["attempts"], 1)
                    scored.append((tpl, success_rate, avg_sharpe, stats))

            scored.sort(key=lambda x: (x[1], x[2]), reverse=True)

            for tpl, sr, avg, stats in scored[:top_n]:
                lines.append(f"  - {tpl[:60]}: 成功率={sr:.1%}, "
                           f"平均Sharpe={avg:.2f}")

            return "\n".join(lines)

    @property
    def stats(self) -> dict:
        """返回统计摘要。"""
        with self._lock:
            return {
                "generations": len(self.generation_log),
                "success_patterns": len(self.success_patterns),
                "failure_patterns": len(self.failure_patterns),
                "fields_tracked": len(self.field_effectiveness),
                "templates_tracked": len(self.template_effectiveness),
            }


# ==========================================
# LLM 因子灵感生成代理 —— 带记忆和反馈的 AI
# ==========================================
class LLMAgent:
    """大模型因子灵感生成代理（增强版）

    调用 Anthropic 兼容 API 生成 alpha 表达式。
    增强功能：
      1. 反馈注入 —— 将历史成功/失败数据注入 prompt
      2. 多轮对话记忆 —— 保留最近 N 轮交互上下文
      3. 反思模式 —— 先分析历史，再生成新表达式
    """

    def __init__(self):
        self.api_key = Config.LLM_API_KEY
        self.base_url = Config.LLM_API_URL.rstrip('/')
        self.model = Config.LLM_MODEL
        self.enabled = Config.LLM_ENABLED and bool(self.api_key)
        self._call_count = 0
        self._success_count = 0
        self._fail_count = 0
        self.conversation_history = []  # 多轮对话记忆
        self.feedback_collector = None  # 注入的反馈收集器

        # ── 会话持久化 ──
        self.conversation_file = os.path.join(DATA_DIR, f"llm_conversation_{Config.DATASETID}.json")
        self._load_conversation_history()  # 启动时加载历史对话

        if self.enabled:
            print(f"🤖 LLM 代理已启用: {self.model} @ {self.base_url[:50]}...")
            print(f"   📝 对话历史: {len(self.conversation_history)} 条记录")
            # 启动时检查依赖文件
            self._check_dependencies()

    def _check_dependencies(self):
        """
        检查 LLM 所需的依赖文件是否存在

        这些文件是 LLM 生成高质量 Alpha 的关键：
        - fields_cache: 字段列表（告诉 LLM 哪些字段可用）
        - field_blacklist: 黑名单（告诉 LLM 哪些字段不能用）
        - kb_file: 知识库（历史经验）
        - negative_kb_file: 负面知识库（失败模式）
        - seed_file: 种子库（高分因子作为参考）
        """
        dependencies = [
            (FIELDS_CACHE_FILE, "字段缓存", "get_fields() 生成"),
            (FIELD_BLACKLIST_FILE, "字段黑名单", "_save_field_blacklist() 生成"),
            (KB_FILE, "知识库", "KnowledgeBase 生成"),
            (NEGATIVE_KB_FILE, "负面知识库", "NegativeKnowledge 生成"),
            (SEED_FILE, "种子库", "run_generate_mode() 生成"),
        ]

        missing = []
        for file_path, name, source in dependencies:
            if os.path.exists(file_path):
                size = os.path.getsize(file_path)
                print(f"   ✅ {name}: {os.path.basename(file_path)} ({size:,} 字节)")
            else:
                missing.append((name, source))
                print(f"   ⚠️ {name}: {os.path.basename(file_path)} (不存在)")

        if missing:
            print(f"\n   💡 提示: 缺少 {len(missing)} 个依赖文件，LLM 可能无法正常工作")
            print(f"      请先运行 python 5.23.py generate 生成这些文件")
        else:
            print(f"   ✅ 所有依赖文件就绪")

    def set_feedback_collector(self, collector: FeedbackCollector):
        """注入反馈收集器，让 LLM 能"记住"历史。"""
        self.feedback_collector = collector

    def _load_conversation_history(self):
        """
        从文件加载对话历史（启动时调用）

        这样程序重启后，LLM 还能"记住"之前的对话。
        类似网页版 mimo 的体验。
        """
        if not os.path.exists(self.conversation_file):
            self.conversation_history = []
            return

        try:
            with open(self.conversation_file, 'r', encoding='utf-8') as f:
                data = json.load(f)

            # 检查是否是同一个模型的对话（不同模型的对话不要混用）
            if data.get('model') == self.model:
                self.conversation_history = data.get('history', [])
                print(f"   📂 已加载 {len(self.conversation_history)} 条历史对话")
            else:
                print(f"   ⚠️ 模型已更换 ({data.get('model')} → {self.model})，清空历史对话")
                self.conversation_history = []
        except (json.JSONDecodeError, IOError) as e:
            print(f"   ⚠️ 加载对话历史失败: {e}")
            self.conversation_history = []

    def _save_conversation_history(self):
        """
        保存对话历史到文件（每次 API 调用后调用）

        保存格式：
        {
            "model": "mimo-v2.5-pro",
            "last_updated": "2026-06-25 14:30:00",
            "call_count": 42,
            "history": [
                {"role": "user", "content": "..."},
                {"role": "assistant", "content": "..."},
                ...
            ]
        }
        """
        try:
            data = {
                "model": self.model,
                "last_updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "call_count": self._call_count,
                "history": self.conversation_history
            }
            with open(self.conversation_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except IOError as e:
            print(f"   ⚠️ 保存对话历史失败: {e}")

    def clear_conversation_history(self):
        """
        清空对话历史（手动调用）

        使用场景：
        - 对话太长，想重新开始
        - 换了话题，不想受历史影响
        """
        self.conversation_history = []
        self._save_conversation_history()
        print("🗑️ 对话历史已清空")

    def get_conversation_summary(self) -> str:
        """
        获取对话历史摘要

        用于：
        - 显示当前会话状态
        - 调试时查看历史
        """
        if not self.conversation_history:
            return "暂无对话历史"

        total = len(self.conversation_history)
        user_msgs = len([m for m in self.conversation_history if m['role'] == 'user'])
        assistant_msgs = len([m for m in self.conversation_history if m['role'] == 'assistant'])

        # 计算总字符数
        total_chars = sum(len(m['content']) for m in self.conversation_history)

        return f"共 {total} 条消息 (用户:{user_msgs}, AI:{assistant_msgs}), 总字符:{total_chars:,}"

    def _get_negative_knowledge_text(self) -> str:
        """从负面知识库获取避坑指南文本，用于注入 LLM prompt。"""
        try:
            negative_kb = getattr(_run_generate_iteration, '_negative_kb', None)
            if negative_kb:
                return negative_kb.get_patterns_for_llm(10)
        except Exception:
            pass
        return "（无已知陷阱模式）"

    def _build_feedback_context(self) -> str:
        """构建反馈上下文，注入到 prompt 中。"""
        if not self.feedback_collector:
            return ""

        parts = []
        parts.append(self.feedback_collector.get_feedback_summary(
            last_n=Config.LLM_FEEDBACK_ROUNDS))
        parts.append(self.feedback_collector.get_success_analysis())
        parts.append(self.feedback_collector.get_field_effectiveness_report(top_n=8))

        return "\n\n".join(parts)

    def _call_api(self, prompt: str, max_tokens: int = 6000) -> str:
        """调用 LLM API，支持多轮对话。"""
        headers = {
            "x-api-key": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json"
        }

        # 构建消息列表（多轮对话）
        messages = []
        # 加入历史对话（保留最近 N 轮）
        memory_limit = Config.LLM_CONVERSATION_MEMORY * 2  # 每轮 = user + assistant
        if self.conversation_history:
            messages.extend(self.conversation_history[-memory_limit:])
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": messages
        }

        url = f"{self.base_url}/v1/messages"

        # 重试机制：最多重试 3 次
        last_error = None
        for attempt in range(3):
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=120)

                if resp.status_code == 200:
                    resp_json = resp.json()
                    # 兼容不同响应格式
                    if 'content' in resp_json and isinstance(resp_json['content'], list) and len(resp_json['content']) > 0:
                        content = resp_json['content'][0].get('text', '')
                    elif 'text' in resp_json:
                        content = resp_json['text']
                    elif 'choices' in resp_json and len(resp_json['choices']) > 0:
                        content = resp_json['choices'][0].get('message', {}).get('content', '')
                    else:
                        content = str(resp_json)
                    # 保存到对话历史
                    self.conversation_history.append({"role": "user", "content": prompt})
                    self.conversation_history.append({"role": "assistant", "content": content})
                    # 限制历史大小
                    if len(self.conversation_history) > memory_limit * 2:
                        self.conversation_history = self.conversation_history[-memory_limit * 2:]
                    # ── 持久化到文件（新增） ──
                    self._save_conversation_history()
                    return content
                elif resp.status_code == 429:
                    # 限频：等待后重试
                    wait = int(resp.headers.get('Retry-After', 10))
                    time.sleep(wait)
                    continue
                else:
                    last_error = f"API 返回 {resp.status_code}: {resp.text[:200]}"
                    if attempt < 2:
                        time.sleep(3)
                        continue
            except requests.exceptions.Timeout:
                last_error = "API 请求超时"
                if attempt < 2:
                    time.sleep(5)
                    continue
            except requests.exceptions.ConnectionError as e:
                last_error = f"连接错误: {e}"
                if attempt < 2:
                    time.sleep(5)
                    continue
            except Exception as e:
                last_error = str(e)
                if attempt < 2:
                    time.sleep(3)
                    continue

        raise Exception(last_error or "API 调用失败")

    def generate_alpha_ideas(self, available_fields: list, top_seeds: list = None,
                             count: int = 15, feedback_summary: str = None) -> list:
        """让大模型根据当前高分种子和字段，动态生成新的合规因子表达式。

        增强功能：
          - 注入反馈数据（成功/失败模式）
          - 注入字段效果报告
          - 支持外部传入额外反馈
        """
        if not self.enabled:
            return []

        self._call_count += 1

        # 构建种子上下文
        seeds_context = "\n".join([f"- {s}" for s in (top_seeds or [])]) if top_seeds else "暂无"

        # 传完整字段列表，避免 LLM 编造不存在的字段
        fields_text = ", ".join(available_fields)
        total_field_count = len(available_fields)

        # 构建黑名单警告（告诉 LLM 哪些字段绝对不能用）
        blacklist_warning = ""
        bl_count = sum(1 for c in _field_blacklist.values() if c >= FIELD_BLACKLIST_THRESHOLD)
        if bl_count > 0:
            # 取出最近被拉黑的 15 个字段作为示例
            recent_bl = sorted(_field_blacklist.items(), key=lambda x: x[1], reverse=True)[:15]
            bl_examples = [f for f, c in recent_bl if c >= FIELD_BLACKLIST_THRESHOLD]
            blacklist_warning = f"""
## ⚠️ 黑名单警告（已确认不存在的字段，共 {bl_count} 个）
以下字段已被 API 反复拒绝，绝对禁止使用：
{', '.join(bl_examples)}

重要：上面给出的字段列表已经是过滤后的安全列表。你【只能】使用列表中的字段。
如果你不确定某个字段是否存在，【不要猜测】，直接使用列表中你确定存在的字段。
"""

        # 构建反馈上下文
        feedback_context = feedback_summary or self._build_feedback_context()
        feedback_section = ""
        if feedback_context:
            feedback_section = f"""
## 历史反馈数据（请认真参考）
{feedback_context}

请根据以上反馈：
1. 借鉴成功案例中的字段组合和结构模式
2. 避免失败案例中提到的问题
3. 优先使用效果排名靠前的字段
4. 尝试新的组合，不要重复已有的表达式
"""

        # 结构化量化 Prompt（XML 标签隔离防幻觉）
        prompt = f"""你现在是华尔街顶尖的量化特征工程师（Quantitative Feature Engineer）。
你的任务是为 WorldQuant Brain 平台生成 {count} 个极具创意的 Alpha 因子表达式。
我们当前使用的数据集是分析师预期数据（Analyst Consensus & Estimates），共 {total_field_count} 个字段。

<financial_logic>
纯基本面的均值回归在此数据集无效。你必须围绕以下 3 种"预期差"核心金融逻辑来构建公式：
1. 预期修正动量 (Revision Momentum)：分析师上调预期的趋势。使用 ts_delta 或 ts_zscore 处理预期均值字段。
   - 示例思路: rank(ts_delta(anl4_afv4_eps_mean, 20))
2. 估值偏离度 (Target Price Gap)：分析师目标价与真实股价(close)的偏离空间。
   - 示例思路: rank(divide(anl4_afv4_targetprice_mean, add(close, 0.001)))
3. 意见分歧度 (Dispersion)：分析师预测标准差 / 预测均值。分歧越小通常确定性越高（加负号反转）。
   - 示例思路: -1 * rank(divide(ts_std_dev(anl4_afv4_eps_mean, 60), add(ts_mean(anl4_afv4_eps_mean, 60), 0.001)))
4. 戴维斯双击 (量价共振)：利用 trade_when 结合预期上调与价格趋势。
</financial_logic>

<allowed_fields>
你【只能】使用以下给出的合法字段，绝对禁止编造任何不在该列表中的字段名（如 actual_sales 等均不存在）：
{fields_text}
（注：同时允许使用基础价量字段：close, open, high, low, volume, returns, vwap）
</allowed_fields>
{blacklist_warning}

<negative_knowledge>
以下是系统在之前运行中自动记录的高频失败模式（同一模式反复失败≥3次）。
你【必须避免】生成与以下模式结构相似的表达式：
{self._get_negative_knowledge_text()}
</negative_knowledge>

<strict_syntax_rules>
你生成的公式必须通过极其严格的 AST 静态检查，违反任何一条都将被直接拦截：
1. 严禁使用点号：禁止写 analyst4.eps，必须写具体字段名如 anl4_afv4_eps_mean。
2. 禁用非法函数：绝对禁止使用 ts_ir, ts_product, ts_skewness, ts_kurtosis, group_vector_neut, group_vector_neutralize, negate。
3. 参数数量天条（最重要！违反必被拦截）：
   - trade_when(condition, true_expr, false_expr) 必须且只能包含 3 个参数！
   - group_neutralize(expr, group) 必须且只能包含 2 个参数！第二个参数必须是 industry/sector/subindustry 之一！
   - ts_zscore(field, window) 必须且只能包含 2 个参数！第二个参数是窗口期数字！
   - ts_rank(field, window) 必须且只能包含 2 个参数！
   - ts_delta(field, window) 必须且只能包含 2 个参数！
   - ts_mean(field, window) 必须且只能包含 2 个参数！
   - ts_std_dev(field, window) 必须且只能包含 2 个参数！
   - ts_corr(field1, field2, window) 必须且只能包含 3 个参数！
4. 深度限制：公式的嵌套层数（括号深度）绝对不可超过 6 层。
5. 所有最终输出的算子最外层，必须使用 rank() 或 zscore() 进行截面归一化。
6. 严禁重复嵌套：rank(rank(x)) 是错误的！直接写 rank(x)。
7. 负号写法：用 multiply(-1, x) 或 -1 * rank(x)，不要用 negate(x)。
</strict_syntax_rules>

<field_naming_rules>
字段命名规则（严禁猜测不存在的字段）：
- 字段必须从上面的 allowed_fields 列表中选取
- 常见错误字段（绝对不存在）：anl4_dts_ptp, anl4_afv4_dts_spe, anl4_qf_az_dts_spe, anl4_ebit_value, anl4_fcf_median, anl4_netdebt_median, anl4_basicconafv110_median, anl4_basicconqfv110_median
- 如果你不确定某个字段是否存在，【不要猜测】，直接使用列表中你确定存在的字段
</field_naming_rules>

<reference_seeds>
以下是你之前成功挖掘的高分因子范本，请学习其结构，但要求你进行举一反三的变异与深化：
{seeds_context}
</reference_seeds>

{feedback_section}

<output_format>
请不要提供任何解释、不要输出 Markdown 代码块符号。
请直接输出一个纯粹的 JSON 字符串数组格式，包含 {count} 个表达式。
示例格式：
["rank(ts_delta(anl4_afv4_eps_mean, 20))", "trade_when(greater(ts_delta(anl4_afv4_eps_mean, 20), 0), rank(divide(anl4_afv4_targetprice_mean, add(close, 0.001))), -1 * rank(close))"]
</output_format>
"""

        try:
            content = self._call_api(prompt)
            # 清理可能的 markdown 包裹
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            data = json.loads(content)
            expressions = data if isinstance(data, list) else data.get("expressions", [])
            # 后处理：去掉可能的 dataset 前缀
            cleaned = []
            for expr in expressions:
                if not isinstance(expr, str):
                    continue
                for prefix in ['fundamental6.', 'fundamental2.', 'analyst4.', 'analyst2.',
                               'model16.', 'model51.', 'news12.']:
                    expr = expr.replace(prefix, '')
                cleaned.append(expr)
            self._success_count += 1
            print(f"  🤖 LLM 生成 {len(cleaned)} 个表达式 (累计成功:{self._success_count})")
            return cleaned[:count]
        except json.JSONDecodeError as e:
            self._fail_count += 1
            print(f"  ⚠️ LLM JSON 解析失败: {e}")
        except Exception as e:
            self._fail_count += 1
            print(f"  ⚠️ LLM 调用异常: {e}")

        return []

    def reflect_and_generate(self, available_fields: list, top_seeds: list = None,
                              count: int = 15) -> list:
        """反思模式：先让 AI 分析历史，再生成新表达式。

        流程：
          Step 1: 让 AI 分析反馈数据，输出"反思笔记"
          Step 2: 基于反思笔记生成新表达式
        """
        if not self.enabled or not self.feedback_collector:
            return self.generate_alpha_ideas(available_fields, top_seeds, count)

        self._call_count += 1

        # Step 1: 反思分析
        feedback_context = self._build_feedback_context()
        reflect_prompt = f"""你是一个顶尖的量化特征工程师。请分析以下搜索历史数据，找出规律。

{feedback_context}

请分析：
1. 哪些字段组合效果最好？为什么？
2. 哪些模板结构最容易产生高 Sharpe 因子？
3. 当前搜索的主要瓶颈是什么？
4. 下一步应该重点尝试什么方向？

请用简洁的要点形式回答，不超过 500 字。"""

        try:
            reflection = self._call_api(reflect_prompt, max_tokens=1500)
            print(f"  🧠 AI 反思完成 ({len(reflection)} 字)")
        except Exception as e:
            print(f"  ⚠️ AI 反思失败: {e}")
            reflection = ""

        # Step 2: 基于反思生成
        seeds_context = "\n".join([f"- {s}" for s in (top_seeds or [])]) if top_seeds else "暂无"

        # 传完整字段列表，避免 LLM 编造不存在的字段
        fields_text = ", ".join(available_fields)
        dataset_name = Config.DATASETID
        total_field_count = len(available_fields)

        # 构建黑名单警告
        blacklist_warning = ""
        bl_count = sum(1 for c in _field_blacklist.values() if c >= FIELD_BLACKLIST_THRESHOLD)
        if bl_count > 0:
            recent_bl = sorted(_field_blacklist.items(), key=lambda x: x[1], reverse=True)[:15]
            bl_examples = [f for f, c in recent_bl if c >= FIELD_BLACKLIST_THRESHOLD]
            blacklist_warning = f"""
## ⚠️ 黑名单警告（已确认不存在的字段，共 {bl_count} 个）
以下字段已被 API 反复拒绝，绝对禁止使用：
{', '.join(bl_examples)}

重要：上面给出的字段列表已经是过滤后的安全列表。你【只能】使用列表中的字段。
"""

        generate_prompt = f"""你是一个顶尖的量化特征工程师。基于以下反思分析，请生成 {count} 个新的 Alpha 因子表达式。

<reflection_notes>
{reflection}
</reflection_notes>

<financial_logic>
当前数据集: {dataset_name}（分析师预期数据集），共 {total_field_count} 个字段。
核心金融逻辑：
1. 预期修正动量: 使用 ts_delta/ts_zscore 处理预期字段
2. 目标价空间: divide(目标价字段, add(close, 0.001))
3. 共识分歧度: ts_std_dev/ts_mean 加负号
</financial_logic>

<allowed_fields>
{fields_text}
（同时允许：close, open, high, low, volume, returns, vwap）
</allowed_fields>
{blacklist_warning}

<negative_knowledge>
以下是系统在之前运行中自动记录的高频失败模式（同一模式反复失败≥3次）。
你【必须避免】生成与以下模式结构相似的表达式：
{self._get_negative_knowledge_text()}
</negative_knowledge>

<strict_syntax_rules>
1. 严禁使用点号
2. 禁用非法函数：ts_ir, ts_product, ts_skewness, ts_kurtosis, group_vector_neut, group_vector_neutralize, negate
3. 参数数量天条（最重要！违反必被拦截）：
   - trade_when(condition, true_expr, false_expr) 必须 3 个参数！
   - group_neutralize(expr, group) 必须 2 个参数！第二个参数必须是 industry/sector/subindustry！
   - ts_zscore(field, window) 必须 2 个参数！第二个参数是窗口期数字！
   - ts_rank(field, window) 必须 2 个参数！
   - ts_delta(field, window) 必须 2 个参数！
   - ts_mean(field, window) 必须 2 个参数！
   - ts_std_dev(field, window) 必须 2 个参数！
   - ts_corr(field1, field2, window) 必须 3 个参数！
4. 嵌套深度不超过 6 层
5. 外层必须用 rank() 或 zscore() 归一化
6. 严禁重复嵌套：rank(rank(x)) 是错误的！直接写 rank(x)
7. 负号写法：用 multiply(-1, x) 或 -1 * rank(x)，不要用 negate(x)
</strict_syntax_rules>

<field_naming_rules>
字段命名规则（严禁猜测不存在的字段）：
- 字段必须从上面的 allowed_fields 列表中选取
- 常见错误字段（绝对不存在）：anl4_dts_ptp, anl4_afv4_dts_spe, anl4_qf_az_dts_spe, anl4_ebit_value, anl4_fcf_median, anl4_netdebt_median, anl4_basicconafv110_median, anl4_basicconqfv110_median
- 如果你不确定某个字段是否存在，【不要猜测】，直接使用列表中你确定存在的字段
</field_naming_rules>

<reference_seeds>
{seeds_context}
</reference_seeds>

<output_format>
直接输出纯 JSON 数组：["expr1", "expr2", ...]
</output_format>"""

        try:
            content = self._call_api(generate_prompt)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            data = json.loads(content)
            expressions = data if isinstance(data, list) else data.get("expressions", [])
            cleaned = []
            for expr in expressions:
                if not isinstance(expr, str):
                    continue
                for prefix in ['fundamental6.', 'fundamental2.', 'analyst4.', 'analyst2.',
                               'model16.', 'model51.', 'news12.']:
                    expr = expr.replace(prefix, '')
                cleaned.append(expr)
            self._success_count += 1
            print(f"  🤖 LLM 反思生成 {len(cleaned)} 个表达式 (累计成功:{self._success_count})")
            return cleaned[:count]
        except Exception as e:
            self._fail_count += 1
            print(f"  ⚠️ LLM 反思生成失败: {e}")

        return []

    def retry_with_correction(self, failed_exprs_with_errors: list,
                              available_fields: list) -> list:
        """纠错重试：将被拦截的表达式+错误信息发回 LLM，让它修正。

        Args:
            failed_exprs_with_errors: [(expr, [error1, error2]), ...] 被拦截的表达式及错误
            available_fields: 完整的真实字段列表

        Returns:
            修正后的表达式列表
        """
        if not self.enabled or not failed_exprs_with_errors:
            return []

        self._call_count += 1

        # 构建错误详情
        error_details = []
        for expr, errors in failed_exprs_with_errors[:10]:  # 最多 10 个
            error_details.append(f"表达式: {expr}\n错误: {', '.join(errors)}")
        error_text = "\n\n".join(error_details)

        # 过滤黑名单字段，发送全量安全字段
        bl_threshold = FIELD_BLACKLIST_THRESHOLD
        safe_fields = [f for f in available_fields
                       if _field_blacklist.get(f, 0) < bl_threshold]
        fields_text = ", ".join(safe_fields)
        dataset_name = Config.DATASETID
        total_count = len(safe_fields)

        # 构建黑名单警告
        blacklist_warning = ""
        bl_count = sum(1 for c in _field_blacklist.values() if c >= bl_threshold)
        if bl_count > 0:
            recent_bl = sorted(_field_blacklist.items(), key=lambda x: x[1], reverse=True)[:20]
            bl_examples = [f for f, c in recent_bl if c >= bl_threshold]
            blacklist_warning = f"""
## ⚠️ 黑名单警告（已确认不存在的字段，共 {bl_count} 个）
以下字段已被 API 反复拒绝，绝对禁止使用：
{', '.join(bl_examples)}

重要：上面给出的字段列表已经是过滤后的安全列表。你【只能】使用列表中的字段。
"""

        prompt = f"""以下 Alpha 表达式被系统拦截，请根据错误信息修正它们。

## 被拦截的表达式和错误
{error_text}

## 当前数据集: {dataset_name}，共 {total_count} 个可用字段
## 可用字段（只能从中选择，禁止编造）
{fields_text}
{blacklist_warning}

## 修正规则（最重要！）
1. 如果错误是"未知字段"：
   - 用上面列表中存在的同类别字段替换
   - 绝对不要猜测字段名！必须从列表中选取
   - 常见错误字段（绝对不存在）：anl4_dts_ptp, anl4_afv4_dts_spe, anl4_qf_az_dts_spe, anl4_ebit_value, anl4_fcf_median, anl4_netdebt_median, anl4_basicconafv110_median, anl4_basicconqfv110_median
2. 如果错误是"未知函数"，用合法算子替换（rank, zscore, scale, ts_mean, ts_std_dev, ts_rank, ts_delta, ts_corr, ts_delay, ts_decay_linear, ts_sum, ts_zscore, multiply, divide, subtract, add, sign, abs, log, sigmoid, power, signed_power, trade_when, group_neutralize, group_mean）
   - 禁止使用：negate, ts_ir, ts_product, ts_skewness, ts_kurtosis, ts_argmax, ts_argmin, group_vector_neut, group_vector_neutralize
3. 如果错误是"参数数量"：
   - group_neutralize(expr, group) 必须 2 个参数！第二个参数必须是 industry/sector/subindustry
   - ts_zscore(field, window) 必须 2 个参数！第二个参数是窗口期数字如 20
   - ts_rank(field, window) 必须 2 个参数！
   - ts_delta(field, window) 必须 2 个参数！
   - ts_mean(field, window) 必须 2 个参数！
   - ts_std_dev(field, window) 必须 2 个参数！
   - ts_corr(field1, field2, window) 必须 3 个参数！
   - trade_when(condition, true_expr, false_expr) 必须 3 个参数！
4. 严禁重复嵌套：rank(rank(x)) 是错误的！直接写 rank(x)
5. 负号写法：用 multiply(-1, x) 或 -1 * rank(x)，不要用 negate(x)
6. 保持原表达式的逻辑结构，只做最小修正

请直接返回修正后的 JSON 数组（只返回能修正的）：
["修正后的expr1", "修正后的expr2", ...]"""

        try:
            content = self._call_api(prompt)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            data = json.loads(content)
            expressions = data if isinstance(data, list) else data.get("expressions", [])
            cleaned = []
            for expr in expressions:
                if not isinstance(expr, str):
                    continue
                for prefix in ['fundamental6.', 'fundamental2.', 'analyst4.', 'analyst2.',
                               'model16.', 'model51.', 'news12.']:
                    expr = expr.replace(prefix, '')
                cleaned.append(expr)
            if cleaned:
                self._success_count += 1
                print(f"  🔧 LLM 纠错修正 {len(cleaned)} 个表达式")
            return cleaned
        except Exception as e:
            self._fail_count += 1
            print(f"  ⚠️ LLM 纠错失败: {e}")
        return []

    @property
    def stats(self) -> str:
        return (f"调用:{self._call_count} 成功:{self._success_count} "
                f"失败:{self._fail_count} 对话轮次:{len(self.conversation_history)//2}")


# ==========================================
# AI 顾问 —— 为各模式提供决策建议
# ==========================================
class AIAdvisor:
    """AI 顾问：分析搜索状态，为各模式提供智能建议。

    职责：
      - 分析漏斗库存，推荐 sweep/mutate/evolve 目标
      - 诊断低质量因子的根因
      - 推荐参数调优方向
      - 生成搜索策略报告
    """

    def __init__(self, llm_agent: LLMAgent, feedback_collector: FeedbackCollector):
        self.llm = llm_agent
        self.feedback = feedback_collector

    def advise_sweep_targets(self, seeds_df, top_n: int = 10) -> list:
        """推荐最值得 sweep 的种子。

        分析种子的特征（字段类别、模板类型、当前参数），
        让 LLM 推荐最有潜力的种子进行参数扫描。
        """
        if not self.llm.enabled or len(seeds_df) == 0:
            return seeds_df.head(top_n).to_dict('records')

        # 构建种子摘要
        seed_summaries = []
        for _, row in seeds_df.head(30).iterrows():
            summary = (f"Sharpe={row.get('sharpe', 0):.2f} | "
                      f"Fit={row.get('fitness', 0):.2f} | "
                      f"TO={row.get('turnover', 0):.2f} | "
                      f"N={row.get('neutralization', '?')} | "
                      f"D={row.get('decay', 0)} | "
                      f"Expr={str(row.get('expression', ''))[:60]}")
            seed_summaries.append(summary)

        prompt = f"""你是量化因子搜索专家。请从以下种子中选出 {top_n} 个最值得进行参数扫描（sweep）的候选。

选择标准：
1. Sharpe 较高但 Fitness 偏低的（通过中性化/decay 可能改善）
2. 换手率偏高但 Sharpe 不错的（通过 decay 调整可能改善）
3. 使用了有效字段组合的

种子列表：
{chr(10).join(seed_summaries)}

请返回 JSON 数组，包含选中种子的索引（0-based）：
[0, 3, 5, 7, ...]"""

        try:
            content = self.llm._call_api(prompt, max_tokens=1000)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            indices = json.loads(content)
            if isinstance(indices, list):
                selected = []
                for idx in indices[:top_n]:
                    if isinstance(idx, int) and 0 <= idx < len(seeds_df):
                        selected.append(seeds_df.iloc[idx].to_dict())
                if selected:
                    print(f"  🧠 AI 推荐了 {len(selected)} 个 sweep 目标")
                    return selected
        except Exception as e:
            print(f"  ⚠️ AI sweep 推荐失败: {e}")

        # 回退：按 Sharpe 排序取前 N
        return seeds_df.head(top_n).to_dict('records')

    def advise_mutate_fields(self, seed_expr: str, available_fields: list,
                              current_fields: list = None) -> list:
        """推荐字段变异方向。

        分析原表达式的字段，推荐同类别/跨类别替换候选。
        """
        if not self.llm.enabled:
            return []

        # 分析当前字段的类别
        field_categories = {}
        for f in (current_fields or []):
            cat, subcat = categorize_field(f)
            field_categories[f] = (cat, subcat)

        prompt = f"""你是量化因子变异专家。请为以下表达式推荐字段替换候选。

原表达式：{seed_expr[:100]}

当前字段及其类别：
{json.dumps(field_categories, ensure_ascii=False)}

请推荐 10 个字段替换候选，要求：
1. 保持同类替换（如 pe_ratio → pb_ratio）占 60%
2. 跨类别探索（如 value → quality）占 40%
3. 优先推荐效果好的字段类别

可用字段类别：
- value: pe, pb, ps, ev, yield, cap
- growth: growth, inc, delta, cagr
- quality: roe, roa, margin, debt, cash, profit
- momentum: close, volume, returns

请返回 JSON 数组：["field1", "field2", ...]"""

        try:
            content = self.llm._call_api(prompt, max_tokens=1000)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            fields = json.loads(content)
            if isinstance(fields, list):
                # 过滤出实际可用的字段
                valid = [f for f in fields if f in available_fields]
                if valid:
                    print(f"  🧠 AI 推荐了 {len(valid)} 个变异字段")
                    return valid[:10]
        except Exception as e:
            print(f"  ⚠️ AI 变异推荐失败: {e}")

        return []

    def advise_evolve_wrappers(self, seed_expr: str) -> list:
        """推荐结构进化方向。

        分析表达式结构，推荐最可能提升的 wrapper。
        """
        if not self.llm.enabled:
            return EVOLUTION_WRAPPERS[:5]

        prompt = f"""你是量化因子进化专家。请为以下表达式推荐结构包装（wrapper）。

原表达式：{seed_expr[:100]}

可用的包装类型：
1. group_neutralize(expr, sector/industry/subindustry) —— 截面中性化
2. subtract(expr, group_mean(expr, group)) —— 去除组均值
3. rank(expr) / zscore(expr) / scale(expr) —— 截面归一化
4. signed_power(expr, 2/3) —— 非线性放大
5. trade_when(condition, expr, fallback) —— 条件选择

请推荐 5 个最可能提升该因子的包装组合，按优先级排序。
考虑因素：
- 如果原表达式没有中性化，优先加中性化
- 如果 Sharpe 不错但 Fitness 低，优先加 rank/zscore
- 如果信号偏弱，考虑 signed_power 放大

请返回 JSON 数组，每个元素是包装模板字符串：
["group_neutralize({expr}, industry)", "rank({expr})", ...]"""

        try:
            content = self.llm._call_api(prompt, max_tokens=1500)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            wrappers = json.loads(content)
            if isinstance(wrappers, list) and wrappers:
                print(f"  🧠 AI 推荐了 {len(wrappers)} 个进化方向")
                return wrappers[:5]
        except Exception as e:
            print(f"  ⚠️ AI 进化推荐失败: {e}")

        return EVOLUTION_WRAPPERS[:5]

    def diagnose_low_quality(self, expr: str, metrics: dict) -> str:
        """诊断低质量因子的根因。

        Args:
            expr: 表达式
            metrics: {"sharpe": float, "fitness": float, "turnover": float, "margin": float}

        Returns:
            诊断报告字符串
        """
        if not self.llm.enabled:
            return "AI 诊断不可用"

        prompt = f"""你是量化因子诊断专家。请分析以下因子的问题。

表达式：{expr[:100]}

指标：
- Sharpe: {metrics.get('sharpe', 0):.3f}
- Fitness: {metrics.get('fitness', 0):.3f}
- Turnover: {metrics.get('turnover', 0):.3f}
- Margin: {metrics.get('margin', 0):.4f}

请诊断：
1. 主要问题是什么？（Sharpe低/Fitness低/换手高/边际薄）
2. 可能的根因是什么？（信号弱/噪声大/过拟合/换手过高）
3. 建议的修复方向是什么？（中性化/decay/截断/包装）

请用简洁的要点回答，不超过 200 字。"""

        try:
            content = self.llm._call_api(prompt, max_tokens=500)
            return content.strip()
        except Exception as e:
            return f"诊断失败: {e}"

    def advise_tune_direction(self, expr: str, metrics: dict) -> dict:
        """推荐参数调优方向。

        Returns:
            {"priority": "neutralization"|"decay"|"truncation",
             "reason": str,
             "suggestions": list}
        """
        if not self.llm.enabled:
            return {"priority": "neutralization", "reason": "默认", "suggestions": []}

        prompt = f"""你是量化因子调优专家。请推荐以下因子的调优方向。

表达式：{expr[:80]}

当前指标：
- Sharpe: {metrics.get('sharpe', 0):.3f}
- Fitness: {metrics.get('fitness', 0):.3f}
- Turnover: {metrics.get('turnover', 0):.3f}
- 当前中性化: {metrics.get('neutralization', 'NONE')}
- 当前 Decay: {metrics.get('decay', 0)}

调优选项：
1. 中性化阶梯: NONE → MARKET → SECTOR → INDUSTRY → SUBINDUSTRY
2. Decay 调整: 增加 decay 降低换手率
3. 截断调整: truncation 0.05/0.08/0.10
4. rank() 包裹

请返回 JSON：
{{
  "priority": "neutralization" 或 "decay" 或 "truncation",
  "reason": "推荐原因",
  "suggestions": ["具体建议1", "具体建议2"]
}}"""

        try:
            content = self.llm._call_api(prompt, max_tokens=800)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            result = json.loads(content)
            if isinstance(result, dict):
                print(f"  🧠 AI 调优建议: {result.get('priority', '?')}")
                return result
        except Exception as e:
            print(f"  ⚠️ AI 调优建议失败: {e}")

        return {"priority": "neutralization", "reason": "默认", "suggestions": []}


# ==========================================
# AI 策略家 —— 最高层自主决策
# ==========================================
class AIStrategist:
    """AI 策略家：自主决策搜索方向。

    职责：
      - 分析搜索状态，决定模式切换
      - 动态调整阈值/探索率
      - 定期自省，改进整体策略
      - 生成策略报告
    """

    def __init__(self, llm_agent: LLMAgent, feedback_collector: FeedbackCollector,
                 adaptive_thresholds: 'AdaptiveThresholds'):
        self.llm = llm_agent
        self.feedback = feedback_collector
        self.adaptive = adaptive_thresholds
        self.strategy_history = []
        self.current_strategy = {
            "mode": "generate",
            "exploration_rate": 0.15,
            "priority_fields": [],
            "avoid_patterns": [],
        }

    def decide_next_action(self, current_state: dict) -> dict:
        """决定下一步行动。

        Args:
            current_state: {
                "funnel_count": int,        # 漏斗库存
                "seed_count": int,          # 种子库存
                "recent_discovery_rate": float,  # 最近发现率
                "recent_success_rate": float,    # 最近成功率
                "total_tested": int,        # 总测试数
                "current_gen": int,         # 当前世代
                "db_count": int,            # 数据库记录数
            }

        Returns:
            {
                "action": "generate"|"sweep"|"mutate"|"evolve"|"tune",
                "params": {...},
                "reason": "决策原因"
            }
        """
        if not self.llm.enabled:
            return {"action": "generate", "params": {}, "reason": "LLM 未启用，默认生成"}

        feedback_summary = self.feedback.get_feedback_summary(last_n=3)

        prompt = f"""你是量化因子搜索的策略总监。请根据当前搜索状态决定下一步行动。

当前状态：
- 漏斗库存: {current_state.get('funnel_count', 0)} 个因子
- 种子库存: {current_state.get('seed_count', 0)} 个候选
- 最近发现率: {current_state.get('recent_discovery_rate', 0):.2f} 个/代
- 最近成功率: {current_state.get('recent_success_rate', 0):.1%}
- 总测试数: {current_state.get('total_tested', 0)}
- 当前世代: {current_state.get('current_gen', 0)}
- DB 记录: {current_state.get('db_count', 0)}

{feedback_summary}

可选行动：
1. generate —— 生成新表达式（发现率低时优先）
2. sweep —— 参数扫描（有好种子但参数未优化时）
3. mutate —— 字段变异（有成功模式但字段组合单一）
4. evolve —— 结构进化（有高 Sharpe 但结构简单）
5. tune —— 参数调优（Fitness 低或换手高时）

请返回 JSON：
{{
  "action": "generate|sweep|mutate|evolve|tune",
  "params": {{"focus": "具体关注点"}},
  "reason": "决策原因（50字以内）"
}}"""

        try:
            content = self.llm._call_api(prompt, max_tokens=500)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            decision = json.loads(content)
            if isinstance(decision, dict) and "action" in decision:
                self.strategy_history.append({
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "state": current_state,
                    "decision": decision,
                })
                print(f"  🧠 AI 策略决策: {decision['action']} — {decision.get('reason', '')}")
                return decision
        except Exception as e:
            print(f"  ⚠️ AI 策略决策失败: {e}")

        return {"action": "generate", "params": {}, "reason": "决策失败，默认生成"}

    def reflect_and_adjust(self, round_results: dict) -> dict:
        """每轮结束后的自省。

        Args:
            round_results: {
                "round": int,
                "generate_writes": int,
                "sweep_writes": int,
                "mutate_writes": int,
                "evolve_writes": int,
                "tune_writes": int,
                "total_tested": int,
            }

        Returns:
            {"adjustments": [...], "new_priorities": [...]}
        """
        if not self.llm.enabled:
            return {"adjustments": [], "new_priorities": []}

        prompt = f"""你是量化因子搜索的策略总监。请对本轮搜索结果进行自省。

本轮结果：
- 世代: {round_results.get('round', 0)}
- Generate 入漏斗: {round_results.get('generate_writes', 0)} 个
- Sweep 入漏斗: {round_results.get('sweep_writes', 0)} 个
- Mutate 入漏斗: {round_results.get('mutate_writes', 0)} 个
- Evolve 入漏斗: {round_results.get('evolve_writes', 0)} 个
- Tune 入漏斗: {round_results.get('tune_writes', 0)} 个
- 总测试数: {round_results.get('total_tested', 0)}

请分析：
1. 哪个模式效果最好？为什么？
2. 哪个模式效果最差？应该减少还是调整策略？
3. 下一轮应该调整什么参数？

请返回 JSON：
{{
  "adjustments": [
    {{"param": "参数名", "old": "旧值", "new": "新值", "reason": "原因"}}
  ],
  "new_priorities": ["优先方向1", "优先方向2"]
}}"""

        try:
            content = self.llm._call_api(prompt, max_tokens=800)
            if '```' in content:
                match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', content, re.DOTALL)
                if match:
                    content = match.group(1).strip()
            result = json.loads(content)
            if isinstance(result, dict):
                print(f"  🧠 AI 自省完成: {len(result.get('adjustments', []))} 项调整")
                return result
        except Exception as e:
            print(f"  ⚠️ AI 自省失败: {e}")

        return {"adjustments": [], "new_priorities": []}

    def generate_strategy_report(self) -> str:
        """生成策略报告。"""
        if not self.strategy_history:
            return "暂无策略历史。"

        lines = ["## AI 策略报告\n"]
        lines.append(f"- 决策次数: {len(self.strategy_history)}")

        # 统计各行动的频率
        action_counts = defaultdict(int)
        for h in self.strategy_history:
            action_counts[h["decision"].get("action", "unknown")] += 1

        lines.append("\n### 行动频率")
        for action, count in sorted(action_counts.items(),
                                     key=lambda x: x[1], reverse=True):
            lines.append(f"  - {action}: {count}次")

        # 最近 3 次决策
        lines.append("\n### 最近决策")
        for h in self.strategy_history[-3:]:
            lines.append(f"  - [{h['time']}] {h['decision'].get('action', '?')}: "
                        f"{h['decision'].get('reason', '')}")

        return "\n".join(lines)


# 数据目录（相对于本文件位置: engine/../data/analyst4）
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', Config.DATASETID)

# 文件路径
RESULTS_FILE = os.path.join(DATA_DIR, f"alpha_funnel_{Config.DATASETID}.csv")
SEED_FILE = os.path.join(DATA_DIR, f"alpha_seeds_{Config.DATASETID}.csv")
KB_FILE = os.path.join(DATA_DIR, f"kb_{Config.DATASETID}_optimized.json")
HISTORY_FILE = os.path.join(DATA_DIR, f"history_{Config.DATASETID}.txt")
SWEEP_HISTORY_FILE = os.path.join(DATA_DIR, f"sweep_history_{Config.DATASETID}.txt")
FIELDS_CACHE_FILE = os.path.join(DATA_DIR, f"fields_cache_{Config.DATASETID}.json")
SIM_CACHE_FILE = os.path.join(DATA_DIR, f"sim_cache_{Config.DATASETID}.json")
_history_lock = threading.Lock()

# ==========================================
# API 模拟结果缓存 —— 相同参数组合直接读取，避免重复请求
# ==========================================
_sim_cache = {}
_sim_cache_lock = threading.Lock()
_sim_cache_dirty = False

def _load_sim_cache():
    global _sim_cache
    if os.path.exists(SIM_CACHE_FILE):
        try:
            with open(SIM_CACHE_FILE, 'r', encoding='utf-8') as f:
                _sim_cache = json.load(f)
            print(f"📦 已加载模拟缓存: {len(_sim_cache)} 条")
        except Exception:
            _sim_cache = {}

def _save_sim_cache():
    global _sim_cache_dirty
    with _sim_cache_lock:
        if not _sim_cache_dirty:
            return
        try:
            with open(SIM_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(_sim_cache, f, ensure_ascii=False)
            _sim_cache_dirty = False
        except Exception as e:
            print(f"    ⚠️ 模拟缓存保存失败: {e}")

def _make_cache_key(task: dict) -> str:
    """根据表达式+全部参数生成缓存键"""
    parts = [
        task.get("expression", ""),
        task.get("universe", "TOP3000"),
        task.get("neutralization", "NONE"),
        str(task.get("decay", 0)),
        str(task.get("delay", 1)),
        str(task.get("truncation", 0.08)),
    ]
    return "|".join(parts)

def _get_cached_sim(task: dict):
    """查询缓存，命中则返回结果 dict，未命中返回 None"""
    key = _make_cache_key(task)
    with _sim_cache_lock:
        return _sim_cache.get(key)

def _put_cached_sim(task: dict, result: dict):
    """将成功结果写入缓存"""
    global _sim_cache_dirty
    key = _make_cache_key(task)
    with _sim_cache_lock:
        _sim_cache[key] = {
            "alpha_id": result.get("alpha_id"),
            "sharpe": result.get("sharpe"),
            "fitness": result.get("fitness"),
            "turnover": result.get("turnover"),
            "margin": result.get("margin"),
            "os_sharpe": result.get("os_sharpe"),
            "os_fitness": result.get("os_fitness"),
            "cached_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _sim_cache_dirty = True
    # 每 50 条落盘一次
    if len(_sim_cache) % 50 == 0:
        _save_sim_cache()


def _append_history(expr: str):
    """线程安全地追加表达式到历史文件"""
    with _history_lock:
        with open(HISTORY_FILE, 'a', encoding='utf-8') as f:
            f.write(expr + '\n')

# ==========================================
# 字段黑名单 —— 记录导致 API 拒绝的稀疏字段，避免重复浪费请求
# ==========================================
FIELD_BLACKLIST_FILE = os.path.join(DATA_DIR, f"field_blacklist_{Config.DATASETID}.json")
_field_blacklist = {}  # {field_name: rejection_count}
_field_blacklist_lock = threading.Lock()
FIELD_BLACKLIST_THRESHOLD = 1  # 被拒 1 次即加入黑名单（API 说 unknown 就绝不浪费第二次请求）
_session_rejected_fields = set()  # 本会话内被 API 拒绝过的字段（即时生效，不等 3 次）

def _load_field_blacklist():
    global _field_blacklist
    if os.path.exists(FIELD_BLACKLIST_FILE):
        try:
            with open(FIELD_BLACKLIST_FILE, 'r', encoding='utf-8') as f:
                _field_blacklist = json.load(f)
            blacklisted = [f for f, c in _field_blacklist.items() if c >= FIELD_BLACKLIST_THRESHOLD]
            if blacklisted:
                print(f"🚫 已加载字段黑名单: {len(blacklisted)} 个字段被屏蔽")
        except Exception as e:
            print(f"    ⚠️ 字段黑名单加载失败: {e}")
            _field_blacklist = {}

def _save_field_blacklist():
    try:
        with open(FIELD_BLACKLIST_FILE, 'w', encoding='utf-8') as f:
            json.dump(_field_blacklist, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"    ⚠️ 字段黑名单保存失败: {e}")

def _record_field_rejection(fields_in_expr: list):
    """记录表达式中字段的拒绝次数"""
    global _field_blacklist
    with _field_blacklist_lock:
        old_blacklisted = sum(1 for c in _field_blacklist.values() if c >= FIELD_BLACKLIST_THRESHOLD)
        for f in fields_in_expr:
            _field_blacklist[f] = _field_blacklist.get(f, 0) + 1
            _session_rejected_fields.add(f)  # 即时加入会话级拒绝集
        new_blacklisted = sum(1 for c in _field_blacklist.values() if c >= FIELD_BLACKLIST_THRESHOLD)
        # 每 10 次更新落盘，或者有新增黑名单字段时立即落盘
        if sum(_field_blacklist.values()) % 10 == 0 or new_blacklisted > old_blacklisted:
            _save_field_blacklist()
        # 黑名单有新增时重置验证器，使其排除新拉黑的字段
        if new_blacklisted > old_blacklisted:
            _reset_validator()

def _is_field_blacklisted(field_name: str) -> bool:
    """检查字段是否在黑名单中（永久黑名单 或 本会话被拒）"""
    with _field_blacklist_lock:
        return (field_name in _session_rejected_fields or
                _field_blacklist.get(field_name, 0) >= FIELD_BLACKLIST_THRESHOLD)

def _extract_fields_from_expr(expr: str) -> list:
    """从表达式中提取字段名"""
    # 匹配所有标识符，排除已知运算符
    tokens = re.findall(r'\b([a-z][a-z0-9_]*)\b', expr)
    return [t for t in tokens if t not in _KNOWN_OPS and t not in ('true', 'false', 'returns')]


CHECKPOINT_FILE = os.path.join(DATA_DIR, f"checkpoint_{Config.DATASETID}.json")
DB_FILE = os.path.join(DATA_DIR, f"alpha_db_{Config.DATASETID}.sqlite3")          # Stage 4: 结构化持久化数据库
PENDING_OOS_FILE = os.path.join(DATA_DIR, f"pending_oos_{Config.DATASETID}.json") # OOS 待重试队列

MDL_FIELDS = ["close", "open", "high", "low", "volume", "returns", "vwap"]
_fields_state_lock = threading.RLock()
fields_meta = {}
fields_grouped = {"value": [], "growth": [], "quality": [], "momentum": [], "other": []}

# 新增：子类别细分
fields_subgrouped = defaultdict(list)

_NEUT_TO_GROUP = {
    "MARKET": "sector",
    "SECTOR": "sector",
    "INDUSTRY": "industry",
    "SUBINDUSTRY": "subindustry",
    "NONE": None
}

sess = None
_sess_lock = threading.Lock()

# ==========================================
# 1. 基础工具库
# ==========================================
def auto_login():
    global sess
    print("\n🔄 正在向 WorldQuant 申请通行证...")
    for attempt in range(1, 6):
        try:
            new_sess = requests.Session()
            new_sess.auth = (Config.WQ_EMAIL, Config.WQ_PASSWORD)
            # 设置默认超时：避免请求无限挂起（云端网络不稳定时必须）
            _orig_send = new_sess.send
            def _send_with_timeout(*args, **kwargs):
                kwargs.setdefault('timeout', 30)
                return _orig_send(*args, **kwargs)
            new_sess.send = _send_with_timeout
            res = new_sess.post('https://api.worldquantbrain.com/authentication', timeout=30)
            if res.status_code in [200, 201]:
                with _sess_lock:
                    sess = new_sess
                print("✅ 登录成功！\n")
                return True
            time.sleep(5)
        except Exception as e:
            print(f"    ⚠️ 登录异常: {e}")
            time.sleep(10)
    return False


def categorize_field(f_id):
    """主分类 + 子分类（支持 analyst4 + fundamental6 数据集）"""
    n = f_id.lower()

    # ── analyst4 数据集专属分类（anl4_ 前缀） ──
    if n.startswith('anl4_'):
        # 盈利预测类
        if any(k in n for k in ['eps', 'earning', 'netincome', 'netprofit', 'ebit', 'ebitda']):
            return "value", "earnings_estimate"
        # 目标价 / 估值
        if any(k in n for k in ['targetprice', 'ptp', 'bvps', 'pe_', 'pb_']):
            return "value", "target_price"
        # 营收预测
        if any(k in n for k in ['sales', 'rev', 'grossincome', 'revenue']):
            return "growth", "sales_estimate"
        # 现金流预测
        if any(k in n for k in ['cash', 'fcf', 'cff', 'cfps', 'capex']):
            return "quality", "cashflow_estimate"
        # 分析师评级 / 一致性
        if any(k in n for k in ['recommend', 'rating', 'numest', 'person', 'pu_', 'bk']):
            return "momentum", "analyst_rating"
        # 分歧度 / 标准差
        if any(k in n for k in ['std', 'high', 'low', 'dispersion']):
            return "momentum", "estimate_dispersion"
        # 实际值 / surprise
        if any(k in n for k in ['actual', 'surprise', 'afv4']):
            return "growth", "actual_vs_estimate"
        # 其他 analyst4
        return "other", "analyst_other"

    # ── fundamental6 / 通用字段分类 ──
    # 子分类
    if any(k in n for k in ['pe_', 'pb_', 'ps_', 'pc_']): return "value", "price_ratio"
    if any(k in n for k in ['ev_', 'ebitda', 'enterprise']): return "value", "enterprise_value"
    if any(k in n for k in ['yield', 'dividend']): return "value", "yield"
    if any(k in n for k in ['cap', 'size']): return "value", "size"
    if any(k in n for k in ['growth', 'inc', 'cagr']): return "growth", "growth_rate"
    if any(k in n for k in ['delta', 'change']): return "growth", "delta"
    if any(k in n for k in ['roe', 'roa', 'roi', 'roc']): return "quality", "profitability"
    if any(k in n for k in ['margin']): return "quality", "margin"
    if any(k in n for k in ['debt', 'leverage', 'coverage']): return "quality", "leverage"
    if any(k in n for k in ['cash', 'liquidity', 'current_ratio']): return "quality", "liquidity"
    if any(k in n for k in ['turnover', 'efficiency']): return "quality", "efficiency"
    if any(k in n for k in ['momentum', 'return']): return "momentum", "momentum"
    if any(k in n for k in ['volume', 'liquidity']): return "momentum", "volume"
    if any(k in n for k in ['close', 'price', 'high', 'low', 'open']): return "momentum", "price"
    if any(k in n for k in ['pe', 'pb', 'ps', 'ev', 'ratio', 'sales', 'ebitda']): return "value", "value"
    if any(k in n for k in ['income', 'profit', 'asset', 'equity', 'liability']): return "quality", "fundamental"
    return "other", "other"


def _check_api_field_count():
    """向 API 查询当前数据集的字段总数（仅 1 次请求，用于校验缓存是否过期）"""
    try:
        with _sess_lock:
            current_sess = sess
        if not current_sess:
            return None
        resp = current_sess.get(
            f"https://api.worldquantbrain.com/data-fields?"
            f"dataset.id={Config.DATASETID}&instrumentType=EQUITY"
            f"&region=USA&delay=1&universe=TOP3000&limit=1",
            timeout=30
        )
        if resp.status_code == 200:
            return resp.json().get("count")
    except Exception:
        pass
    return None


def _load_fields_cache():
    """从本地缓存加载字段列表，并校验是否与 API 数据集字段数一致"""
    global fields_meta, fields_grouped, fields_subgrouped
    if not os.path.exists(FIELDS_CACHE_FILE):
        return False
    try:
        with open(FIELDS_CACHE_FILE, 'r', encoding='utf-8') as f:
            cache = json.load(f)
        cached_count = cache.get("total_fields", 0)
        cached_api_count = cache.get("api_total_count", 0)

        # 校验：查询 API 字段总数，与缓存时记录的比对
        api_count = _check_api_field_count()
        if api_count is not None and cached_api_count > 0 and api_count != cached_api_count:
            print(f"⚠️ 字段缓存已过期: 缓存时API总数={cached_api_count}, 当前API总数={api_count}")
            print(f"   需要重新拉取字段列表")
            return False

        with _fields_state_lock:
            fields_meta.update(cache.get("fields_meta", {}))
            for cat in cache.get("fields_grouped", {}):
                fields_grouped[cat] = cache["fields_grouped"][cat]
            for sub in cache.get("fields_subgrouped", {}):
                fields_subgrouped[sub] = cache["fields_subgrouped"][sub]
        n = len(fields_meta)
        print(f"📦 从本地缓存加载字段: {n} 个 (跳过 API 请求)")
        print(f"   分类分布: value={len(fields_grouped['value'])}, growth={len(fields_grouped['growth'])}, "
              f"quality={len(fields_grouped['quality'])}, momentum={len(fields_grouped['momentum'])}, "
              f"other={len(fields_grouped['other'])}")
        return True
    except Exception as e:
        print(f"⚠️ 字段缓存读取失败: {e}")
        return False


def _save_fields_cache(fields):
    """将拉取到的字段列表持久化到本地文件，同时记录 API 字段总数供校验"""
    try:
        api_count = _check_api_field_count()
        cache = {
            "fields_meta": fields_meta,
            "fields_grouped": {k: list(v) for k, v in fields_grouped.items()},
            "fields_subgrouped": {k: list(v) for k, v in fields_subgrouped.items()},
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "total_fields": len(fields),
            "api_total_count": api_count,
        }
        with open(FIELDS_CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False)
        print(f"💾 字段列表已保存到 {FIELDS_CACHE_FILE} (本地{len(fields)}个, API总数{api_count})")
    except Exception as e:
        print(f"⚠️ 字段缓存保存失败: {e}")


def get_fields():
    global fields_meta, fields_grouped, fields_subgrouped
    # 优先从本地缓存加载
    if _load_fields_cache():
        return list(fields_meta.keys())
    print(f"📡 正在获取 {Config.DATASETID} 字段与类型特征...")
    fields = []
    BANNED_KEYWORDS = ['event', 'caxts', 'announcement', 'date', 'id', 'dividend', 'donr', 'text']
    base_url = (f"https://api.worldquantbrain.com/data-fields?"
                f"dataset.id={Config.DATASETID}&instrumentType=EQUITY"
                f"&region=USA&delay=1&universe=TOP3000&limit=50")
    offset = 0
    while True:
        try:
            with _sess_lock:
                current_sess = sess
            if not current_sess: break
            resp = current_sess.get(f"{base_url}&offset={offset}", timeout=30)
            if resp.status_code == 429:
                wait = int(resp.headers.get('Retry-After', 10))
                print(f"    ⏳ 字段拉取限频，等待 {wait}s...")
                time.sleep(wait)
                continue
            if resp.status_code in [401, 403]:
                auto_login(); continue
            if resp.status_code != 200: break
            data = resp.json().get('results', [])
            if not data: break
            for item in data:
                f_id = item['id'].lower()
                f_type = item.get('type', 'FLOAT')
                if not any(key in f_id for key in BANNED_KEYWORDS) and f_type != 'STRING':
                    fields.append(f_id)
                    fields_meta[f_id] = f_type
                    cat, subcat = categorize_field(f_id)
                    fields_grouped[cat].append(f_id)
                    fields_subgrouped[subcat].append(f_id)
            if len(data) < 50: break
            offset += 50
            time.sleep(1.5)
        except Exception as e:
            print(f"    ⚠️ 获取字段异常: {e}"); break
    # 去重 & 统计
    fields = sorted(list(set(fields)))
    with _fields_state_lock:
        for cat in fields_grouped:
            fields_grouped[cat] = sorted(list(set(fields_grouped[cat])))
        for sub in fields_subgrouped:
            fields_subgrouped[sub] = sorted(list(set(fields_subgrouped[sub])))
    print(f"🛡️ 字段拉取完成: 共计 {len(fields)} 个字段")
    print(f"   分类分布: value={len(fields_grouped['value'])}, growth={len(fields_grouped['growth'])}, "
          f"quality={len(fields_grouped['quality'])}, momentum={len(fields_grouped['momentum'])}, "
          f"other={len(fields_grouped['other'])}")
    # 持久化到本地文件，下次启动直接读取
    _save_fields_cache(fields)
    return fields


# ==========================================
# 2. 核心引擎：表达式构建与模板
# ==========================================
FIELD_OP_RULES = {
    "FLOAT": ["ts_mean", "ts_std_dev", "ts_zscore", "ts_rank", "ts_delta",
              "ts_corr", "ts_decay_linear"],
    "INTEGER": ["ts_sum", "ts_mean", "ts_delta", "ts_rank"],
    "BOOLEAN": ["ts_sum"],
    "MATRIX": ["ts_mean", "ts_std_dev", "ts_zscore", "ts_rank", "ts_delta",
               "ts_corr", "ts_decay_linear"],   # MATRIX 与 FLOAT 算子兼容
    "VECTOR": ["ts_mean", "ts_std_dev", "ts_zscore", "ts_rank", "ts_delta",
               "ts_corr", "ts_decay_linear"],   # VECTOR 与 FLOAT 算子兼容
}

def valid_ops_for(field_id):
    ftype = fields_meta.get(field_id, "FLOAT")
    return FIELD_OP_RULES.get(ftype, FIELD_OP_RULES["FLOAT"])

OPERATORS = {
    "cs_ops": ["rank", "zscore", "normalize", "scale", "winsorize"],
    "days": ["5", "10", "20", "60", "120", "240"],
    "thresholds": ["0.1", "0.2", "0.5", "0.8"]
}

# ==========================================
# 2.1 大幅扩展模板池 —— 更多 alpha 结构
# ==========================================
# 2.1 模板池 —— Alpha 101 经典骨架抽象版（FASTEXPR 兼容）
# ==========================================
TEMPLATES_POOL = {
    "fundamental": {
        "stage1": [
            # ── 预期修正动量 (Revision Momentum) ──
            # 分析师连续上调盈利预期 → 股价右侧上涨动能
            "rank(ts_delta({field1}, {day}))",
            "rank(ts_zscore(ts_delta({field1}, {day}), {day}))",
            "rank(divide(ts_delta({field1}, {day}), add(abs({field1}), 0.001)))",
            "rank(ts_mean(ts_delta({field1}, 5), {day}))",
            "signed_power(rank(ts_delta({field1}, {day})), 2)",
            # ── 预期分歧度反转 (Dispersion) ──
            # 分析师分歧越小 → 确定性越高；分歧变大 → 风险前兆
            "-1 * rank(divide(ts_std_dev({field1}, {day}), add(ts_mean({field1}, {day}), 0.001)))",
            "rank(ts_delta(divide(ts_std_dev({field1}, 20), add(ts_mean({field1}, 20), 0.001)), 20))",
            # ── 估值偏离度 (Valuation Gap) ──
            # 目标价远高于当前股价 → 上涨空间
            "rank(divide({field1}, add(close, 0.001)))",
            "rank(subtract(divide({field1}, add(close, 0.001)), 1))",
            # ── 预期标准化 ──
            "rank(ts_zscore({field1}, {day}))",
            "rank(ts_rank({field1}, {day}))",
        ],
        "stage1_complex": [
            # ── 量价与预期共振 (戴维斯双击) ──
            "multiply(rank(ts_delta({field1}, {day})), rank(subtract(close, ts_mean(close, {day}))))",
            "rank(ts_corr(ts_rank(ts_delta({field1}, {day}), {day}), ts_rank(volume, {day}), 60))",
            # ── 条件触发：只有预期上调时才追随趋势 ──
            "trade_when(greater(ts_delta({field1}, {day}), 0), rank(ts_delta({field1}, {day})), -1 * rank(close))",
            "trade_when(greater(divide({field1}, add(close, 0.001)), 1.2), rank(ts_delta({field1}, 10)), -1 * rank(volume))",
            # ── 高阶预期分析 ──
            "rank(divide(ts_delta({field1}, {day}), add(ts_std_dev(ts_delta({field1}, 1), {day}), 0.001)))",
            "multiply(rank(ts_zscore({field1}, {day})), rank(ts_zscore({field2}, {day})))",
            "rank(ts_corr(ts_delta({field1}, {day}), ts_delta({field2}, {day}), {day}))",
            "rank(divide(ts_corr({field1}, {field2}, {day}), add(ts_std_dev(divide({field1}, add({field2}, 0.001)), {day}), 0.001)))",
        ]
    },
    "cross": {
        "stage1": [
            # ── 经典相关性 (致敬 Alpha 101 各种 correlation) ──
            "rank(ts_corr(rank({field1}), rank({field2}), {day}))",
            "rank(ts_corr(ts_rank({field1},{day}), ts_rank({field2},{day}), {day}))",
            # ── 动量方向背离 (致敬 Alpha 101 #4, #6) ──
            "multiply(rank(ts_delta({field1},{day})), sign(ts_delta({field2},{day})))",
            "rank(subtract(ts_rank({field1},{day}), ts_rank({field2},{day})))",
            "multiply(rank(ts_zscore({field1},{day})), rank(ts_zscore({field2},{day})))",
            # ── 极简比例 ──
            "zscore(divide(ts_mean({field1},{day}), add(ts_mean({field2},{day}), 0.001)))",
        ],
        "stage1_complex": [
            # ── 高阶相关性 ──
            "rank(ts_corr(ts_delta({field1},{day}), ts_delta({field2},{day}), {day}))",
            "rank(divide(ts_delta({field1},{day}), add(ts_delta({field2},{day}), 0.001)))",
            "multiply(sign(ts_delta({field1}, {day})), rank(ts_std_dev(rank({field2}), {day})))",
            "divide(rank(subtract({field1}, ts_delay({field1}, {day}))), rank(add(abs(ts_delta({field2}, {day})), 0.001)))",
            "rank(divide(ts_corr({field1},{field2},{day}), add(ts_std_dev(divide({field1}, add({field2},0.001)),{day}), 0.001)))",
            # ── 非线性交叉 (官方推崇的 sigmoid) ──
            "log(add(1, multiply(sigmoid(ts_zscore({field1},{day})), sigmoid(ts_zscore({field2},{day})))))",
        ]
    },
    "triple": {
        "stage1": [
            # ── 三变量复合动量 (Alpha 101 #15, #16) ──
            "rank(add(ts_corr({field1}, {field2}, {day}), ts_delta({field3}, {day})))",
            "multiply(rank(ts_zscore({field1},{day})), add(rank(ts_delta({field2},{day})), rank(ts_delta({field3},{day}))))",
            # ── 三变量均值回归 ──
            "rank(subtract(ts_corr({field1}, {field2}, {day}), ts_mean(ts_corr({field1}, {field2}, {day}), {day})))",
        ],
        "stage1_complex": [
            "rank(add(multiply(rank(ts_zscore({field1},{day})), rank(ts_zscore({field2},{day}))), rank(ts_delta({field3},{day}))))",
            "multiply(rank(subtract(ts_mean({field1},{day}), {field1})), rank(ts_corr({field2},{field3},{day})))",
        ]
    },
    "multihorizon": {
        "stage1": [
            # ── 长短周期错位碰撞 (Alpha 101 多周期核心) ──
            "rank(subtract(ts_delta({field1},{day_short}), ts_delta({field1},{day_long})))",
            "rank(divide(ts_mean({field1},{day_short}), add(ts_mean({field1},{day_long}), 0.001)))",
            # ── 短期反转 vs 长期趋势 ──
            "rank(divide(subtract(ts_mean({field1},{day_short}), {field1}), add(ts_std_dev({field1},{day_long}), 0.001)))",
        ],
        "stage1_complex": [
            "rank(ts_corr(ts_mean({field1},{day_short}), ts_mean({field2},{day_long}), {day_short}))",
            "multiply(rank(ts_delta({field1},{day_short})), sign(ts_delta({field2},{day_long})))",
            "rank(divide(ts_delta({field1},{day_short}), add(ts_std_dev({field1},{day_long}), 0.001)))",
        ]
    },
    "general": {
        "stage2": [
            # 截面中性化（不触发逻辑反转）
            "group_neutralize({expr}, {group})",
            "subtract({expr}, group_mean({expr}, {group}))",
            # 截面归一化（不触发逻辑反转）
            "rank({expr})",
            "zscore({expr})",
            "scale({expr})",
            # 符号/绝对值（不触发逻辑反转）
            "multiply({expr}, sign({expr}))",
            "signed_power({expr}, 2)",
            # 条件选择（不触发逻辑反转）
            "trade_when(greater({expr}, {threshold}), {expr}, multiply({expr}, -1))",
        ],
        "stage3": [
            "trade_when(greater({expr}, {threshold}), {expr}, -1)",
            "trade_when(less({expr}, 0), {expr}, multiply({expr}, -1))",
            "group_neutralize({expr}, {group})",
            "signed_power({expr}, 3)",
            "signed_power({expr}, 1.5)",          # 更温和的放大
            "rank({expr})",
            "zscore({expr})",
        ]
    }
}

# ==========================================
# Alpha 知识种子 —— 101 Formulaic Alphas + 学术因子经典结构
# 作为分层知识库 L0 层的先验知识，提供经过学术验证的因子骨架
# ==========================================
ALPHA101_KNOWLEDGE_SEEDS = [
    # ── 趋势/动量类 (Trend/Momentum) ──
    {"skeleton": "rank(ts_delta({field}, {day}))", "category": "momentum", "complexity": 1,
     "description": "时序变化率 — 捕捉字段的方向性趋势"},
    {"skeleton": "rank(ts_mean(ts_delta({field}, 5), {day}))", "category": "momentum", "complexity": 2,
     "description": "平滑动量 — 短期变化率的长期均值"},
    {"skeleton": "rank(subtract(ts_delta({field}, {day_short}), ts_delta({field}, {day_long})))", "category": "momentum", "complexity": 2,
     "description": "多周期动量差 — 短周期 vs 长周期动量背离"},

    # ── 反转/均值回归类 (Reversal/Mean Reversion) ──
    {"skeleton": "-1 * rank(ts_delta({field}, 5))", "category": "reversal", "complexity": 1,
     "description": "短期反转 — 最近变化的反向"},
    {"skeleton": "rank(subtract(ts_mean({field}, {day}), {field}))", "category": "reversal", "complexity": 1,
     "description": "均值回归 — 当前值偏离均值的程度"},
    {"skeleton": "-1 * rank(divide(ts_delta({field}, {day}), add(ts_std_dev({field}, {day}), 0.001)))", "category": "reversal", "complexity": 2,
     "description": "风险调整反转 — 波动率归一化的反向信号"},

    # ── 波动/分歧类 (Volatility/Dispersion) ──
    {"skeleton": "-1 * rank(divide(ts_std_dev({field}, {day}), add(ts_mean({field}, {day}), 0.001)))", "category": "dispersion", "complexity": 2,
     "description": "变异系数反转 — 分歧越小确定性越高"},
    {"skeleton": "rank(ts_zscore({field}, {day}))", "category": "dispersion", "complexity": 1,
     "description": "标准化偏离 — 以标准差度量偏离程度"},

    # ── 相关性/协动类 (Correlation/Co-movement) ──
    {"skeleton": "rank(ts_corr(rank({field1}), rank({field2}), {day}))", "category": "correlation", "complexity": 2,
     "description": "秩相关性 — 两个字段排名的时序关联"},
    {"skeleton": "rank(ts_corr(ts_rank({field1}, {day}), ts_rank({field2}, {day}), {day}))", "category": "correlation", "complexity": 3,
     "description": "滚动秩相关 — 双字段滚动排名的关联强度"},
    {"skeleton": "multiply(rank(ts_delta({field1}, {day})), sign(ts_delta({field2}, {day})))", "category": "correlation", "complexity": 2,
     "description": "方向共振 — 一个动量 × 另一个方向"},

    # ── 估值/比率类 (Valuation/Ratio) ──
    {"skeleton": "rank(divide({field1}, add({field2}, 0.001)))", "category": "valuation", "complexity": 1,
     "description": "比率 — 两字段的比值排名"},
    {"skeleton": "rank(divide({field}, add(close, 0.001)))", "category": "valuation", "complexity": 1,
     "description": "价格归一化 — 字段除以股价的估值空间"},

    # ── 非线性/高阶类 (Non-linear/Higher-order) ──
    {"skeleton": "signed_power(rank(ts_delta({field}, {day})), 2)", "category": "nonlinear", "complexity": 2,
     "description": "二次幂动量 — 保留方向的非线性放大"},
    {"skeleton": "log(add(1, multiply(sigmoid(ts_zscore({field1}, {day})), sigmoid(ts_zscore({field2}, {day})))))", "category": "nonlinear", "complexity": 3,
     "description": "Sigmoid交叉 — 双字段S型变换的非线性组合"},
    {"skeleton": "multiply(rank(ts_zscore({field1}, {day})), rank(ts_zscore({field2}, {day})))", "category": "nonlinear", "complexity": 2,
     "description": "标准化乘积 — 双字段Z-score的交互项"},

    # ── 条件/门槛类 (Conditional/Threshold) ──
    {"skeleton": "trade_when(greater(ts_delta({field}, {day}), 0), rank(ts_delta({field}, {day})), -1 * rank(close))", "category": "conditional", "complexity": 2,
     "description": "条件动量 — 预期上调时追趋势，否则防御"},
    {"skeleton": "trade_when(greater({expr}, {threshold}), {expr}, multiply({expr}, -1))", "category": "conditional", "complexity": 2,
     "description": "阈值翻转 — 信号超过阈值时保持，否则反转"},
]

EVOLUTION_WRAPPERS = [
    # ═══════════════════════════════════════════════════════
    # 截面中性化（消除市场/行业共同因素）
    # ═══════════════════════════════════════════════════════
    "subtract({expr}, group_mean({expr}, industry))",           # 行业去均值
    "subtract({expr}, group_mean({expr}, subindustry))",       # 子行业去均值
    "subtract({expr}, group_mean({expr}, sector))",            # 板块去均值
    "group_neutralize({expr}, industry)",                       # 行业中性化
    "group_neutralize({expr}, subindustry)",                    # 子行业中性化
    "group_neutralize({expr}, sector)",                         # 板块中性化
    "group_neutralize({expr}, market)",                         # 市场中性化

    # ═══════════════════════════════════════════════════════
    # 截面归一化（消除量纲差异）
    # ═══════════════════════════════════════════════════════
    "rank({expr})",                                             # 排名（0-1）
    "zscore({expr})",                                           # 标准化（均值0，标准差1）
    "scale({expr})",                                            # 缩放（绝对值之和=1）
    "normalize({expr})",                                        # 归一化

    # ═══════════════════════════════════════════════════════
    # 时序平滑（降低噪音）
    # ═══════════════════════════════════════════════════════
    "ts_mean({expr}, 5)",                                       # 5日均值
    "ts_mean({expr}, 10)",                                      # 10日均值
    "ts_mean({expr}, 20)",                                      # 20日均值
    "ts_decay_linear({expr}, 10)",                              # 10日线性衰减均值
    "ts_decay_linear({expr}, 20)",                              # 20日线性衰减均值
    "ts_sum({expr}, 5)",                                        # 5日累加
    "ts_sum({expr}, 10)",                                       # 10日累加

    # ═══════════════════════════════════════════════════════
    # 时序排名/标准化（相对历史水平）
    # ═══════════════════════════════════════════════════════
    "ts_rank({expr}, 20)",                                      # 20日时序排名
    "ts_rank({expr}, 60)",                                      # 60日时序排名
    "ts_zscore({expr}, 20)",                                    # 20日时序标准化
    "ts_zscore({expr}, 60)",                                    # 60日时序标准化

    # ═══════════════════════════════════════════════════════
    # 符号/幂次（非线性变换）
    # ═══════════════════════════════════════════════════════
    "signed_power({expr}, 2)",                                  # 二次幂（保持符号）
    "signed_power({expr}, 3)",                                  # 三次幂（保持符号）
    "multiply({expr}, sign({expr}))",                           # 符号 × 绝对值
    "abs({expr})",                                              # 绝对值
    "log(abs(add({expr}, 1)))",                                 # 对数（处理负值）

    # ═══════════════════════════════════════════════════════
    # 条件选择（根据条件切换值）
    # ═══════════════════════════════════════════════════════
    "trade_when(greater({expr}, 0), {expr}, multiply({expr}, -1))",  # 正值保持，负值翻转
    "trade_when(less({expr}, 0), {expr}, multiply({expr}, -1))",     # 负值保持，正值翻转
    "if_else(greater({expr}, 0), {expr}, 0)",                        # 只保留正值
    "if_else(less({expr}, 0), {expr}, 0)",                           # 只保留负值

    # ═══════════════════════════════════════════════════════
    # 波动率调整（除以波动率，得到单位风险收益）
    # ═══════════════════════════════════════════════════════
    "divide({expr}, add(ts_std_dev({expr}, 20), 0.001))",       # 20日波动率调整
    "divide({expr}, add(ts_std_dev({expr}, 60), 0.001))",       # 60日波动率调整
]


def safe_format(template: str, **kwargs) -> str:
    needed = {f for _, f, _, _ in string.Formatter().parse(template) if f}
    filtered = {k: v for k, v in kwargs.items() if k in needed}
    if needed - filtered.keys(): return None
    return template.format(**filtered)


_KNOWN_OPS = {
    'rank', 'zscore', 'normalize', 'scale', 'winsorize', 'ts_mean', 'ts_std', 'ts_std_dev',
    'ts_rank', 'ts_delta', 'ts_corr', 'ts_sum', 'ts_zscore', 'ts_decay', 'ts_decay_linear',
    'ts_delay', 'ts_quantile', 'ts_scale',
    'group_mean', 'group_rank', 'group_zscore', 'group_neutralize',
    'multiply', 'divide', 'subtract', 'add', 'sign', 'abs', 'trade_when', 'signed_power',
    'industry', 'sector', 'subindustry', 'if_else', 'inverse', 'reverse', 'hump',
    'power', 'market',
    'sigmoid', 'log', 'greater', 'less', 'greater_or_equal', 'less_or_equal'
}

# ==========================================
# Stage 1: AST 递归下降解析器 —— 精准结构级校验
# ==========================================
@dataclass
class ValidationResult:
    passed: bool
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


# ── AST 节点类型 ──
class ASTNode:
    """AST 基类"""
    pass


@dataclass
class LiteralNode(ASTNode):
    value: float
    raw: str


@dataclass
class FieldRefNode(ASTNode):
    name: str


@dataclass
class FuncCallNode(ASTNode):
    name: str
    args: list  # list[ASTNode]


# ── 词法分析器 ──
class Token:
    LPAREN = 'LPAREN'
    RPAREN = 'RPAREN'
    COMMA = 'COMMA'
    NUMBER = 'NUMBER'
    IDENT = 'IDENT'
    EOF = 'EOF'


@dataclass
class TokenObj:
    type: str
    value: str
    pos: int = 0


class FastExprLexer:
    """FASTEXPR 词法分析器"""

    def __init__(self, source: str):
        self.source = source
        self.pos = 0
        self.length = len(source)

    # FASTEXPR 中不标准但 WQ Brain 可接受的符号
    INFIX_SKIP = {'>', '<', '=', '!', '&', '|', '*', '/', '+', '%', '^'}
    # 注意：'-' 可能是负号，在 _read_number 中处理；'/' 也可能是路径，跳过即可

    def _skip_whitespace(self):
        while self.pos < self.length and self.source[self.pos] in ' \t\n\r':
            self.pos += 1

    def _skip_infix(self):
        """跳过中缀运算符（WQ Brain 宽松语法兼容）"""
        if self.pos < self.length and self.source[self.pos] in self.INFIX_SKIP:
            self.pos += 1
            return True
        return False

    def _read_number(self) -> str:
        start = self.pos
        if self.pos < self.length and self.source[self.pos] == '-':
            self.pos += 1
        while self.pos < self.length and (self.source[self.pos].isdigit() or
                                          self.source[self.pos] in '.eE+-'):
            if self.source[self.pos] in '+-' and self.pos > start and \
               self.source[self.pos - 1] not in 'eE':
                self.pos -= 1
                break
            self.pos += 1
        return self.source[start:self.pos]

    def _read_ident(self) -> str:
        start = self.pos
        while self.pos < self.length and (self.source[self.pos].isalnum() or
                                          self.source[self.pos] == '_'):
            self.pos += 1
        return self.source[start:self.pos]

    def tokenize(self) -> list:
        tokens = []
        while self.pos < self.length:
            self._skip_whitespace()
            if self.pos >= self.length:
                break

            ch = self.source[self.pos]

            if ch == '(':
                tokens.append(TokenObj(Token.LPAREN, '(', self.pos))
                self.pos += 1
            elif ch == ')':
                tokens.append(TokenObj(Token.RPAREN, ')', self.pos))
                self.pos += 1
            elif ch == ',':
                tokens.append(TokenObj(Token.COMMA, ',', self.pos))
                self.pos += 1
            elif ch == '-' and self.pos + 1 < self.length and \
                    self.source[self.pos + 1].isdigit():
                tokens.append(TokenObj(Token.NUMBER, self._read_number(), self.pos))
            elif ch.isdigit() or ch == '.':
                tokens.append(TokenObj(Token.NUMBER, self._read_number(), self.pos))
            elif ch.isalpha() or ch == '_':
                tokens.append(TokenObj(Token.IDENT, self._read_ident(), self.pos))
            elif ch in self.INFIX_SKIP:
                self.pos += 1  # 跳过中缀运算符（WQ Brain 宽松语法兼容）
            else:
                # 跳过未知字符但记录警告位置
                self.pos += 1

        tokens.append(TokenObj(Token.EOF, '', self.pos))
        return tokens


# ── 递归下降解析器 ──
class FastExprParser:
    """FASTEXPR 递归下降解析器

    文法:
      program  := expr
      expr     := func_call | NUMBER | IDENT
      func_call := IDENT '(' arg_list ')'
      arg_list := expr (',' expr)*

    相对于正则的优势:
      1. 精确区分函数名与字段名（函数名后必跟 '('）
      2. 可校验函数参数数量 (arity)
      3. 可检测嵌套深度
      4. 可在 AST 上做结构性变换（如注入中性化节点）
    """

    # 函数参数数量规则（None 表示可变参数）
    FUNC_ARITY = {
        'rank': 1, 'zscore': 1, 'normalize': 1, 'scale': 1, 'winsorize': 1,
        'sign': 1, 'abs': 1, 'ts_mean': 2, 'ts_std_dev': 2, 'ts_std': 2,
        'ts_zscore': 2, 'ts_rank': 2, 'ts_delta': 2, 'ts_sum': 2,
        'ts_delay': 2, 'ts_decay_linear': 2,
        'ts_quantile': 2, 'ts_scale': 2, 'signed_power': 2,
        'ts_corr': 3, 'ts_covariance': 3,
        'multiply': 2, 'divide': 2, 'subtract': 2, 'add': 2,
        'trade_when': None, 'group_neutralize': 2, 'group_mean': 2,
        'group_rank': 2, 'group_zscore': 2, 'if_else': 3,
        'ts_backfill': 2, 'densify': 3, 'ts_decay': 2,
        'inverse': 1, 'reverse': 1, 'hump': 1, 'sigmoid': 1, 'log': 1,
        'power': 1, 'market': 1,
        'industry': 0, 'sector': 0, 'subindustry': 0,
    }

    # 未来函数检测规则（函数名 → (参数索引, 禁止的符号/模式)）
    LOOKAHEAD_CHECKS = {
        'ts_delay': (1, lambda v: isinstance(v, LiteralNode) and v.value < 0),
    }

    MAX_NEST_DEPTH = 8  # 最大嵌套深度

    def __init__(self, tokens: list):
        self.tokens = tokens
        self.pos = 0
        self.fields = set()       # 收集到的字段引用
        self.func_calls = set()   # 收集到的函数调用
        self.max_depth = 0        # 实际嵌套深度

    def _peek(self) -> TokenObj:
        return self.tokens[self.pos]

    def _consume(self, expected_type: str = None) -> TokenObj:
        token = self.tokens[self.pos]
        if expected_type and token.type != expected_type:
            raise SyntaxError(f"位置 {token.pos}: 期望 {expected_type}, 实际 {token.type}('{token.value}')")
        self.pos += 1
        return token

    def parse(self) -> ASTNode:
        """入口：解析完整表达式"""
        if not self.tokens or (len(self.tokens) == 1 and
                               self.tokens[0].type == Token.EOF):
            raise SyntaxError("空表达式")
        ast = self._parse_expr(0)
        if self._peek().type != Token.EOF:
            token = self._peek()
            raise SyntaxError(f"位置 {token.pos}: 多余的 token '{token.value}'")
        return ast

    def _parse_expr(self, depth: int) -> ASTNode:
        """解析一个表达式节点（宽松模式：跳过无法识别的 token）"""
        self.max_depth = max(self.max_depth, depth)
        if depth > self.MAX_NEST_DEPTH:
            raise SyntaxError(f"嵌套深度 {depth} 超过上限 {self.MAX_NEST_DEPTH}")

        # 跳过意外的裸数字（如中缀运算符 `> 0.5` 中的 0.5）
        while self._peek().type == Token.NUMBER:
            self._consume(Token.NUMBER)
            if self._peek().type == Token.COMMA or self._peek().type == Token.RPAREN:
                # 裸数字后面是逗号或右括号，说明它是被跳过的中缀操作数
                # 返回一个占位节点
                return LiteralNode(value=0, raw='skipped')

        token = self._peek()

        if token.type == Token.NUMBER:
            self._consume(Token.NUMBER)
            try:
                val = float(token.value)
            except ValueError:
                val = 0.0
            return LiteralNode(value=val, raw=token.value)

        if token.type == Token.IDENT:
            name = token.value.lower()
            self._consume(Token.IDENT)

            # 函数调用：标识符后跟 '('
            if self._peek().type == Token.LPAREN:
                self._consume(Token.LPAREN)  # 吃掉 '('
                self.func_calls.add(name)
                args = self._parse_arg_list(depth + 1)
                self._consume(Token.RPAREN)  # 吃掉 ')'

                # 校验参数数量
                expected_arity = self.FUNC_ARITY.get(name)
                if expected_arity is not None and len(args) != expected_arity:
                    if len(args) > expected_arity:
                        raise SyntaxError(
                            f"函数 '{name}' 期望 {expected_arity} 个参数，实际传入 {len(args)} 个（多余参数会导致 API 拒收）"
                        )
                    if len(args) < expected_arity:
                        raise SyntaxError(
                            f"函数 '{name}' 期望 {expected_arity} 个参数，实际传入 {len(args)} 个"
                        )

                # 未来函数检测
                if name in self.LOOKAHEAD_CHECKS:
                    arg_idx, check_fn = self.LOOKAHEAD_CHECKS[name]
                    if arg_idx < len(args) and check_fn(args[arg_idx]):
                        raise SyntaxError(
                            f"检测到未来函数: '{name}' 第 {arg_idx + 1} 个参数使用了负值（look-ahead bias）"
                        )

                return FuncCallNode(name=name, args=args)

            # 否则是字段引用
            self.fields.add(name)
            return FieldRefNode(name=name)

        # 宽松模式：EOF、逗号等边界 token 直接返回占位节点
        if token.type in (Token.EOF, Token.COMMA, Token.RPAREN):
            return LiteralNode(value=0, raw='placeholder')

        raise SyntaxError(f"位置 {token.pos}: 意外的 token '{token.value}' (类型: {token.type})")

    def _parse_arg_list(self, depth: int) -> list:
        """解析参数列表（宽松模式：跳过中缀运算符残留的裸数字）"""
        args = []
        if self._peek().type == Token.RPAREN:
            return args  # 空参数列表

        args.append(self._parse_expr(depth))

        while True:
            # 跳过中缀运算符残留：裸数字、裸负号等
            while self._peek().type == Token.NUMBER:
                self._consume(Token.NUMBER)

            if self._peek().type == Token.COMMA:
                self._consume(Token.COMMA)
                # 跳过逗号后的噪声（如 `-1 *` 中的 `1`）
                while self._peek().type == Token.NUMBER:
                    self._consume(Token.NUMBER)
                args.append(self._parse_expr(depth))
                continue

            if self._peek().type == Token.RPAREN:
                break

            # 其他意外 token：跳过并继续（跟踪括号深度，避免将内部逗号误判为参数分隔符）
            skip_paren_depth = 0
            while self.pos < len(self.tokens) - 1:
                t = self._peek()
                if t.type == Token.LPAREN:
                    skip_paren_depth += 1
                elif t.type == Token.RPAREN:
                    if skip_paren_depth == 0:
                        break
                    skip_paren_depth -= 1
                elif t.type == Token.COMMA and skip_paren_depth == 0:
                    break
                elif t.type == Token.EOF:
                    break
                self.pos += 1

        return args


def preprocess_llm_expression(expr: str, available_fields: set = None) -> str:
    """预处理 LLM 生成的表达式，修复常见错误模式。

    修复规则：
    1. group_neutralize(x) → group_neutralize(x, industry)  （补全第二参数）
    2. ts_zscore(x) → ts_zscore(x, 20)  （补全第二参数）
    3. rank(rank(x)) → rank(x)  （去重）
    4. negate(x) → multiply(-1, x)  （替换非法函数）
    5. ts_product → product  （替换非法函数）
    """
    if not expr:
        return expr

    original = expr

    # 规则 1: group_neutralize(x) → group_neutralize(x, industry)
    # 匹配 group_neutralize( 后面跟一个完整表达式，然后直接跟 )
    # 需要括号匹配
    def fix_group_neutralize(match):
        inner = match.group(1)
        # 检查 inner 中是否有逗号（说明已经有两个参数）
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'group_neutralize({inner}, industry)'
        return match.group(0)

    # 使用循环处理嵌套的 group_neutralize
    for _ in range(5):  # 最多处理 5 层嵌套
        new_expr = re.sub(r'group_neutralize\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_group_neutralize, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 2: ts_zscore(x) → ts_zscore(x, 20)
    # 匹配 ts_zscore( 后面跟一个标识符或表达式，然后直接跟 )
    def fix_ts_zscore(match):
        inner = match.group(1)
        # 检查 inner 中是否有逗号
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'ts_zscore({inner}, 20)'
        return match.group(0)

    for _ in range(5):
        new_expr = re.sub(r'ts_zscore\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_ts_zscore, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 3: rank(rank(x)) → rank(x)（括号计数，支持任意深度嵌套）
    def _unwrap_nested_rank(e: str) -> str:
        """递归展开 rank(rank(...)) / zscore(zscore(...)) 等同类嵌套"""
        changed = True
        while changed:
            changed = False
            for op in ('rank', 'zscore', 'normalize', 'scale', 'winsorize'):
                prefix = op + '('
                if not e.startswith(prefix):
                    continue
                # 用括号计数找到外层 op(...) 的结束位置
                depth = 0
                end = -1
                for i, ch in enumerate(e):
                    if ch == '(':
                        depth += 1
                    elif ch == ')':
                        depth -= 1
                        if depth == 0:
                            end = i
                            break
                if end < 0:
                    continue
                inner = e[len(prefix):end]  # op( 和 ) 之间的内容
                # 检查 inner 是否也是 op(...) 形式
                if inner.startswith(prefix) and inner.endswith(')'):
                    # rank(rank(x)) → rank(x)：剥掉外层
                    e = inner
                    changed = True
        return e

    expr = _unwrap_nested_rank(expr)

    # 规则 4: negate(x) → multiply(-1, x)
    expr = re.sub(r'\bnegate\(', 'multiply(-1, ', expr)

    # 规则 5: ts_product → product (如果存在)
    expr = re.sub(r'\bts_product\b', 'product', expr)

    # 规则 6: 修复 ts_rank 只有一个参数的情况
    def fix_ts_rank(match):
        inner = match.group(1)
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'ts_rank({inner}, 20)'
        return match.group(0)

    for _ in range(5):
        new_expr = re.sub(r'ts_rank\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_ts_rank, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 7: 修复 ts_delta 只有一个参数的情况
    def fix_ts_delta(match):
        inner = match.group(1)
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'ts_delta({inner}, 20)'
        return match.group(0)

    for _ in range(5):
        new_expr = re.sub(r'ts_delta\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_ts_delta, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 8: 修复 ts_mean 只有一个参数的情况
    def fix_ts_mean(match):
        inner = match.group(1)
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'ts_mean({inner}, 20)'
        return match.group(0)

    for _ in range(5):
        new_expr = re.sub(r'ts_mean\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_ts_mean, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 9: 修复 ts_std_dev 只有一个参数的情况
    def fix_ts_std_dev(match):
        inner = match.group(1)
        depth = 0
        has_comma = False
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                has_comma = True
                break
        if not has_comma:
            return f'ts_std_dev({inner}, 20)'
        return match.group(0)

    for _ in range(5):
        new_expr = re.sub(r'ts_std_dev\(([^)]+(?:\([^)]*\))*[^)]*)\)', fix_ts_std_dev, expr)
        if new_expr == expr:
            break
        expr = new_expr

    # 规则 10: 修复 ts_corr 参数不足的情况
    def fix_ts_corr(match):
        inner = match.group(1)
        depth = 0
        comma_count = 0
        for ch in inner:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 0:
                comma_count += 1
        if comma_count < 2:
            # 参数不足，无法自动修复，返回原样
            return match.group(0)
        return match.group(0)

    # 规则 11: 验证字段名，尝试模糊匹配修正
    if available_fields and isinstance(available_fields, (set, list, frozenset)):
        field_set = set(available_fields) if not isinstance(available_fields, set) else available_fields
        # 提取表达式中所有标识符（非函数名的 token）
        _KNOWN_OPS = {'rank', 'zscore', 'normalize', 'scale', 'winsorize',
                      'ts_mean', 'ts_std_dev', 'ts_rank', 'ts_delta', 'ts_corr',
                      'ts_delay', 'ts_decay_linear', 'ts_sum', 'ts_zscore', 'ts_product',
                      'multiply', 'divide', 'subtract', 'add', 'sign', 'abs', 'log',
                      'sigmoid', 'power', 'signed_power', 'trade_when',
                      'group_neutralize', 'group_mean', 'negate',
                      'close', 'open', 'high', 'low', 'volume', 'returns', 'vwap'}
        # 匹配所有标识符
        tokens = set(re.findall(r'\b([a-zA-Z_]\w*)\b', expr))
        unknown = set()
        for tok in tokens:
            if tok in _KNOWN_OPS or tok in field_set or tok.isdigit():
                continue
            # 排除纯数字、布尔值等
            if tok in ('true', 'false', 'True', 'False', 'None', 'industry', 'sector',
                       'subindustry', 'market'):
                continue
            unknown.add(tok)

        if unknown:
            # 尝试模糊匹配：找同前缀的合法字段
            replacements = {}
            for bad_field in unknown:
                # 策略1: 找包含 bad_field 关键部分的合法字段
                prefix = bad_field[:15] if len(bad_field) > 15 else bad_field
                candidates = [f for f in field_set if prefix in f and f != bad_field]
                if candidates:
                    # 选最短的（通常是最通用的）
                    replacements[bad_field] = min(candidates, key=len)
                else:
                    # 策略2: 找前缀相同的字段
                    short = bad_field[:8]
                    candidates = [f for f in field_set if f.startswith(short)]
                    if candidates:
                        replacements[bad_field] = min(candidates, key=len)

            for bad, good in replacements.items():
                expr = re.sub(r'\b' + re.escape(bad) + r'\b', good, expr)

    return expr


# ── AST 校验器（替代原正则版 AlphaStaticValidator） ──
class AlphaStaticValidator:
    """Stage 1: 基于 AST 的表达式静态检查

    相比正则版的核心优势：
    1. 精确区分函数名与字段名（函数名后必跟 '('）
    2. 函数参数数量校验 (arity checking)
    3. 结构化的未来函数检测（直接检查 AST 节点值）
    4. 嵌套深度监控
    5. 为后续"中性化节点注入"等高阶操作提供 AST 基础
    """

    # 无需括号即可使用的上下文标识符（作为字段名合法）
    CONTEXT_IDENTS = {'sector', 'industry', 'subindustry', 'market'}

    @staticmethod
    def _preprocess_negation(expr: str) -> str:
        """预处理 -(expr) 和 -func(x) 模式，转换为 multiply(-1, ...) 形式。

        仅处理顶层负号（不在函数参数内部的），避免误伤 `subtract(x, -y)` 等合法用法。
        """
        result = []
        i = 0
        n = len(expr)
        while i < n:
            if expr[i] == '-' and i + 1 < n and expr[i + 1] == '(':
                # 找到 -( 的模式，匹配到对应的右括号
                depth = 1
                j = i + 2
                while j < n and depth > 0:
                    if expr[j] == '(':
                        depth += 1
                    elif expr[j] == ')':
                        depth -= 1
                    j += 1
                # expr[i+1:j] 是括号内容（包含外层括号）
                inner = expr[i + 1:j]  # 如 "(rank(x))"
                # 去掉外层括号：(rank(x)) → rank(x)
                if inner.startswith('(') and inner.endswith(')'):
                    inner = inner[1:-1]
                result.append(f"multiply(-1,{inner})")
                i = j
            elif expr[i] == '-' and i + 1 < n and (expr[i + 1].isalpha() or expr[i + 1] == '_'):
                # 找到 -func(...) 的模式
                j = i + 1
                while j < n and (expr[j].isalnum() or expr[j] == '_'):
                    j += 1
                func_name = expr[i + 1:j]
                if j < n and expr[j] == '(':
                    # 匹配到对应的右括号
                    depth = 1
                    k = j + 1
                    while k < n and depth > 0:
                        if expr[k] == '(':
                            depth += 1
                        elif expr[k] == ')':
                            depth -= 1
                        k += 1
                    func_call = expr[i + 1:k]  # 如 "rank(x)"
                    result.append(f"multiply(-1,{func_call})")
                    i = k
                else:
                    result.append(expr[i])
                    i += 1
            else:
                result.append(expr[i])
                i += 1
        return ''.join(result)

    def validate(self, expr: str, known_fields: set) -> ValidationResult:
        result = ValidationResult(passed=True)

        if not expr or not expr.strip():
            result.passed = False
            result.errors.append("表达式为空")
            return result

        # 预处理：-(expr) → multiply(-1, (expr))
        expr = self._preprocess_negation(expr)

        # Phase 1: 词法分析
        lexer = FastExprLexer(expr)
        try:
            tokens = lexer.tokenize()
        except Exception as e:
            result.passed = False
            result.errors.append(f"词法分析失败: {e}")
            return result

        # Phase 2: 语法分析 → AST
        parser = FastExprParser(tokens)
        try:
            ast = parser.parse()
        except SyntaxError as e:
            result.passed = False
            result.errors.append(str(e))
            return result
        except Exception as e:
            result.passed = False
            result.errors.append(f"语法分析失败: {e}")
            return result

        # Phase 3: 结构级校验
        # 3a. 未知函数名
        unknown_funcs = parser.func_calls - _KNOWN_OPS
        if unknown_funcs:
            result.passed = False
            result.errors.append(f"未知函数: {sorted(unknown_funcs)}")

        # 3b. 字段合法性（精确识别：非函数名、非上下文标识符）
        context_set = self.CONTEXT_IDENTS
        questionable_fields = parser.fields - known_fields - context_set
        # anl4_ 开头的字段放行：缓存中的字段不一定都能用于表达式，
        # 但 anl4_ 字段大概率合法，让 API 做最终裁决（配合黑名单自动学习）
        anl4_bypass = {f for f in questionable_fields if f.startswith('anl4_')}
        real_unknown = questionable_fields - anl4_bypass
        if anl4_bypass:
            result.warnings.append(
                f"[缓存外anl4字段] {sorted(anl4_bypass)[:5]}（交由API裁决）"
            )
        if real_unknown:
            result.passed = False
            result.errors.append(
                f"未知字段（拒绝发送API）: {sorted(real_unknown)[:10]}"
            )

        # 3c. 嵌套深度警告
        if parser.max_depth > 6:
            result.warnings.append(
                f"嵌套深度 {parser.max_depth} 较大，模拟可能较慢"
            )

        # 3d. 表达式长度
        if len(expr) > 2000:
            result.warnings.append(f"表达式过长（{len(expr)} 字符）")

        # 3e. 空参数警告
        if self._is_empty_func_call(ast):
            result.warnings.append("表达式中存在无参数的空函数调用")

        # Phase 4: 语义校验（量纲分析 + 算子嵌套规则）
        semantic_errors, semantic_warnings = self._check_semantics(ast)
        for e in semantic_errors:
            result.passed = False
            result.errors.append(e)
        for w in semantic_warnings:
            result.warnings.append(w)

        return result

    def _is_empty_func_call(self, node: ASTNode) -> bool:
        """递归检查是否存在无参函数调用"""
        if isinstance(node, FuncCallNode):
            if len(node.args) == 0:
                return True
            return any(self._is_empty_func_call(a) for a in node.args)
        return False

    def _infer_node_dim(self, node) -> str:
        """递归推断任意 AST 节点的量纲"""
        if isinstance(node, LiteralNode):
            return 'DIMENSIONLESS'
        if isinstance(node, FieldRefNode):
            return infer_field_dimension(node.name)
        if isinstance(node, FuncCallNode):
            child_dims = [self._infer_node_dim(a) for a in node.args]
            out_dim, err = _propagate_dimension(node.name, child_dims)
            return out_dim
        return 'UNKNOWN'

    def _check_operator_nesting(self, node, depth: int = 0):
        """递归检查算子嵌套的逻辑合理性。

        返回 (errors, warnings)，其中:
          - errors: 硬逻辑错误，表达式直接淘汰
          - warnings: 可疑模式，标注警告但放行
        """
        errors = []
        warnings = []
        if not isinstance(node, FuncCallNode):
            return errors, warnings

        name = node.name
        args = node.args

        # ── 规则 1: 同类归一化重复嵌套 rank(rank(x)) / zscore(zscore(x)) ──
        if args and isinstance(args[0], FuncCallNode):
            child = args[0].name
            if name in {'rank', 'zscore', 'normalize', 'scale', 'winsorize'} and child == name:
                errors.append(
                    f"[逻辑冗余] {name}({name}(...))——同一截面归一化算子重复嵌套，"
                    f"外层{name}对内层{name}的结果再做一次排序/标准化，零增量信息"
                )

        # ── 规则 2: 时序嵌套截面 ts_mean(rank(x)) —— 逻辑反转 ──
        if name.startswith('ts_') and name not in {'ts_corr', 'ts_skewness', 'ts_kurtosis'}:
            if args and isinstance(args[0], FuncCallNode):
                child = args[0].name
                if child in {'rank', 'zscore', 'group_neutralize', 'group_rank',
                             'group_zscore', 'normalize'}:
                    errors.append(
                        f"[逻辑反转] {name}({child}(...))——时序算子包截面算子，应先时序后截面"
                    )

        # ── 规则 3: 连续差分 >2 层 → 淘汰 ──
        if name == 'ts_delta':
            chain = 1
            cursor = node
            while (isinstance(cursor, FuncCallNode) and cursor.name == 'ts_delta'
                   and cursor.args and isinstance(cursor.args[0], FuncCallNode)):
                cursor = cursor.args[0]
                if cursor.name == 'ts_delta':
                    chain += 1
            if chain > 2:
                errors.append(
                    f"[过度求导] ts_delta 连续嵌套 {chain} 层——"
                    f"对变化率反复求变化率，信号退化为纯白噪声"
                )


        # 递归检查子节点
        for arg in args:
            child_errors, child_warnings = self._check_operator_nesting(arg, depth + 1)
            errors.extend(child_errors)
            warnings.extend(child_warnings)

        return errors, warnings

    def _check_semantics(self, ast) -> list:
        """聚合所有语义校验，返回 errors 列表 + warnings 列表。"""
        errors = []
        warnings = []

        # Layer 1: 量纲分析（在 AST 上遍历）
        self._dim_errors = []
        self._check_dimension_tree(ast)

        # Layer 2: 算子嵌套规则
        nesting_errors, nesting_warnings = self._check_operator_nesting(ast)

        errors.extend(self._dim_errors)
        errors.extend(nesting_errors)
        warnings.extend(nesting_warnings)

        return errors, warnings

    def _check_dimension_tree(self, node):
        """遍历 AST，检查每个函数调用节点的量纲兼容性。"""
        if not isinstance(node, FuncCallNode):
            return
        # 先递归子节点
        for arg in node.args:
            self._check_dimension_tree(arg)
        # 检查当前节点
        child_dims = [self._infer_node_dim(a) for a in node.args]
        out_dim, err = _propagate_dimension(node.name, child_dims)
        if err:
            self._dim_errors.append(err)

# ==========================================
# 2.1.5 语义层：量纲系统与算子兼容性
# ==========================================

# ── 字段 → 量纲推断 ──
def _word_match(needle: str, haystack: str) -> bool:
    """在 haystack 中匹配 needle 为独立词（前后是 _ 或边界）。"""
    return bool(re.search(rf'(?:^|_){re.escape(needle)}(?:$|_)', haystack))


def infer_field_dimension(field_name: str) -> str:
    """基于字段名字关键词推断其金融量纲。

    维度分类:
        PRICE         — 价格 / 市值（美元）
        VOLUME        — 成交量 / 持仓量
        PERCENTAGE    — 收益率 / 利润率 / 增长率（%）
        RATIO         — 估值倍数 / 财务比率（无量纲比值）
        DIMENSIONLESS — 截面打分结果
        UNKNOWN       — 无法判定
    """
    n = field_name.lower()
    # === PRICE 类 ===
    for kw in ['close', 'open', 'vwap']:
        if _word_match(kw, n): return 'PRICE'
    for kw in ['high', 'low']:
        if _word_match(kw, n) and 'higher' not in n and 'lower' not in n:
            return 'PRICE'
    for kw in ['price']:
        # price 本身是价格，但 price_to/price_earnings 等是比率
        if _word_match(kw, n) and not any(k in n for k in ['price_to', 'price_earn',
                                                            'price_book', 'price_sales',
                                                            'price_cash', 'price_fcf']):
            return 'PRICE'
    for kw in ['market_cap', 'mkt_cap', 'market_value', 'enterprise_value']:
        if kw in n: return 'PRICE'
    # === VOLUME 类 ===
    for kw in ['volume', 'shares_out', 'shares_traded', 'shares_basic',
               'turnover_ratio', 'turnover_rate']:
        if kw in n: return 'VOLUME'
    # === PERCENTAGE 类（% 量纲）===
    for kw in ['return', 'margin', 'yield', 'pct', 'growth', 'roe_', 'roa_',
               'roic', 'roce', 'cagr', 'delta_pct', 'change_pct', 'std_dev',
               'volatility', 'beta', 'skewness', 'kurtosis']:
        if kw in n: return 'PERCENTAGE'
    # === RATIO 类（估值倍数 / 财务比率）===
    for kw in ['pe_ratio', 'pb_ratio', 'ps_ratio', 'pcf_ratio', 'ev_ebitda',
               'ev_ebit', 'debt_equity', 'de_ratio', 'peg_ratio', 'payout_ratio',
               'price_to', 'price_earnings', 'price_book', 'price_sales',
               'earning_yield', 'current_ratio', 'quick_ratio',
               'interest_coverage', 'coverage_ratio', 'asset_turnover',
               'inventory_turnover']:
        if kw in n: return 'RATIO'
    # === 已知字段类型的兜底 ===
    ftype = fields_meta.get(field_name, 'FLOAT')
    if ftype == 'BOOLEAN':
        return 'DIMENSIONLESS'
    return 'UNKNOWN'


# ── 算子量纲传播规则 ──
# 每个算子: (输出量纲, 输入量纲约束)
# 输入约束格式: 对每个参数位置的允许量纲集合，None 表示不限制
def _propagate_dimension(op_name: str, arg_dims: list) -> tuple:
    """根据算子名和参数维度列表，返回 (output_dim, error_or_None)。

    返回 ('ERROR', reason_string) 表示维度不匹配。
    """
    n = arg_dims
    ac = len(n)  # argument count

    # ── 截面归一化算子 → 全部输出 DIMENSIONLESS ──
    if op_name in {'rank', 'zscore', 'normalize', 'scale', 'winsorize',
                   'group_rank', 'group_zscore', 'group_mean', 'group_neutralize'}:
        return ('DIMENSIONLESS', None)

    # ── 符号/绝对值算子 → 保持维度 ──
    if op_name in {'sign', 'abs', 'signed_power', 'power', 'inverse', 'reverse'}:
        return (n[0], None) if ac >= 1 else ('UNKNOWN', None)

    # ── 算术算子 ──
    if op_name == 'add':
        if ac < 2: return ('UNKNOWN', None)
        if n[0] == 'DIMENSIONLESS': return ('DIMENSIONLESS', None)  # rank 产物相加 OK
        if n[1] == 'DIMENSIONLESS': return ('DIMENSIONLESS', None)
        if n[0] == n[1]: return (n[0], None)
        if n[0] == 'UNKNOWN' or n[1] == 'UNKNOWN': return ('UNKNOWN', None)
        return ('ERROR', f"量纲不匹配: add({n[0]}, {n[1]})——{n[0]}与{n[1]}不可相加")

    if op_name == 'subtract':
        if ac < 2: return ('UNKNOWN', None)
        if n[0] == 'DIMENSIONLESS': return ('DIMENSIONLESS', None)
        if n[1] == 'DIMENSIONLESS': return ('DIMENSIONLESS', None)
        if n[0] == n[1]: return (n[0], None)
        if n[0] == 'UNKNOWN' or n[1] == 'UNKNOWN': return ('UNKNOWN', None)
        return ('ERROR', f"量纲不匹配: subtract({n[0]}, {n[1]})——{n[0]}与{n[1]}不可相减")

    if op_name in {'multiply', 'divide'}:
        if ac < 2: return ('UNKNOWN', None)
        # multiply/divide 可以混合任何量纲，输出 DIMENSIONLESS（金融意义上）
        if n[0] == n[1] and n[0] not in ('UNKNOWN', 'DIMENSIONLESS'):
            # 同量纲乘/除：multiply(PRICE, PRICE) 无金融意义，但不报错
            return ('DIMENSIONLESS', None)
        return ('DIMENSIONLESS', None)

    # ── 时序算子：保持输入量纲（除相关性类）──
    if op_name in {'ts_delta', 'ts_mean', 'ts_std_dev', 'ts_sum',
                   'ts_decay_linear', 'ts_delay'}:
        return (n[0], None) if ac >= 1 else ('UNKNOWN', None)

    # 时序算子：输出 DIMENSIONLESS
    if op_name in {'ts_rank', 'ts_zscore', 'ts_corr'}:
        return ('DIMENSIONLESS', None)

    # ── 条件选择 ──
    if op_name == 'trade_when':
        if ac >= 3:
            if n[1] == n[2]: return (n[1], None)
            if n[1] == 'DIMENSIONLESS' or n[2] == 'DIMENSIONLESS':
                return ('DIMENSIONLESS', None)
            return ('DIMENSIONLESS', None)
        return ('UNKNOWN', None)

    # ── if_else / hump ──
    if op_name in {'if_else', 'hump'}:
        if ac >= 3:
            # 结果分支量纲应与默认分支一致
            if n[1] == n[2]: return (n[1], None)
            return ('DIMENSIONLESS', None)
        return ('UNKNOWN', None)

    return ('UNKNOWN', None)



# ==========================================
# 2.2 指纹、相似度与多样性
# ==========================================
def expression_fingerprint(expr: str) -> str:
    """提取表达式结构骨架，忽略具体字段名"""
    skeleton = re.sub(r'[a-z][a-z0-9_]{3,}', 'X', expr)
    return hashlib.md5(skeleton.encode()).hexdigest()[:12]


def expressions_too_similar(expr1: str, expr2: str, strict: bool = False) -> bool:
    all1 = set(re.findall(r'[a-z][a-z0-9_]{3,}', expr1)) - _KNOWN_OPS
    all2 = set(re.findall(r'[a-z][a-z0-9_]{3,}', expr2)) - _KNOWN_OPS
    if not all1 or not all2: return False
    overlap = len(all1 & all2) / len(all1 | all2)
    if strict: return overlap > 0.55
    return overlap > 0.8


_fingerprint_cache = {}
_fingerprint_cache_lock = threading.Lock()

def get_fingerprint(expr: str) -> str:
    with _fingerprint_cache_lock:
        if len(_fingerprint_cache) > 150_000:
            for k in list(_fingerprint_cache.keys())[:75_000]:
                del _fingerprint_cache[k]
        if expr not in _fingerprint_cache:
            _fingerprint_cache[expr] = expression_fingerprint(expr)
        return _fingerprint_cache[expr]


# ==========================================
# 2.3 升级版知识库 —— UCB 探索 + 时间衰减
# ==========================================
class KnowledgeBase:
    def __init__(self, file_path):
        self.file_path = file_path
        self.weights = {}
        self._lock = threading.RLock()
        self.total_samples = 0                    # 全局采样计数
        self.load()

    def load(self):
        if os.path.exists(self.file_path):
            try:
                with open(self.file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if "weights" in data:
                    self.weights = data["weights"]
                    self.total_samples = data.get("total_samples", 0)
                else:
                    # 旧格式：顶层就是 weights，自动迁移
                    self.weights = data
                    self.total_samples = 0
            except (json.JSONDecodeError, IOError) as e:
                print(f"    ⚠️ 知识库加载失败，从空库开始: {e}")
                self.weights = {}

    def save(self):
        with self._lock:
            with open(self.file_path, 'w', encoding='utf-8') as f:
                json.dump({"weights": self.weights, "total_samples": self.total_samples}, f, indent=2)

    def periodic_save(self):
        self.save()

    def choose(self, category, items, diversity_penalty=None, exploration_bonus=0.15):
        """UCB-style 选择：score + exploration_bonus * sqrt(ln(N)/n)"""
        if not items: return None
        with self._lock:
            if category not in self.weights:
                self.weights[category] = {}
            self.total_samples += 1

            scores = []
            for item in items:
                key = str(item)
                if key not in self.weights[category]:
                    self.weights[category][key] = {"hits": 0, "attempts": 0, "score": 0.5,
                                                    "last_used": 0, "recent_scores": []}
                entry = self.weights[category][key]
                n = max(entry["attempts"], 1)
                # UCB: 利用 + 探索
                ucb_bonus = exploration_bonus * math.sqrt(math.log(max(self.total_samples, 2)) / n)
                s = entry["score"] + ucb_bonus

                # 多样性惩罚
                if diversity_penalty and key in diversity_penalty:
                    s *= max(0.1, 1.0 - diversity_penalty[key])
                # 未尝试过的项额外奖励
                if entry["attempts"] == 0:
                    s = max(s, 0.6)
                scores.append(s)

            # Softmax 采样
            max_s = max(scores)
            adjusted = [(s - max_s) / 0.25 for s in scores]   # temperature=0.25，更锐利
            probs = [math.exp(s) for s in adjusted]
            total = sum(probs)
            if total == 0: return random.choice(items)
            probs = [p / total for p in probs]
            r = random.random()
            cum = 0
            for i, p in enumerate(probs):
                cum += p
                if r <= cum:
                    # 更新使用时间
                    self.weights[category][str(items[i])]["last_used"] = self.total_samples
                    return items[i]
            return items[-1]

    def get_field_usage_counts(self):
        with self._lock:
            usage = {}
            if "fields" in self.weights:
                for k, v in self.weights["fields"].items():
                    usage[k] = v.get("attempts", 0)
            return usage

    def update(self, category, item, sharpe: float):
        if not item: return
        with self._lock:
            if category not in self.weights:
                self.weights[category] = {}
            key = str(item)
            if key not in self.weights[category]:
                self.weights[category][key] = {"hits": 0, "attempts": 0, "score": 0.5,
                                                "last_used": 0, "recent_scores": []}
            entry = self.weights[category][key]
            entry["attempts"] += 1
            if sharpe > 0.3: entry["hits"] += 1
            # EMA 更新，更快的学习率
            alpha = max(0.7 / (1 + entry["attempts"] * 0.03), 0.03)
            normalized = min(max(sharpe / 2.0 + 0.5, 0), 1)
            entry["score"] = (1 - alpha) * entry["score"] + alpha * normalized
            # 保留最近分数用于趋势判断
            entry["recent_scores"].append(normalized)
            if len(entry["recent_scores"]) > 20:
                entry["recent_scores"] = entry["recent_scores"][-20:]

    def get_trend(self, category, item) -> float:
        """返回该项最近分数的趋势（正值=改善，负值=恶化）"""
        with self._lock:
            key = str(item)
            if category not in self.weights or key not in self.weights[category]:
                return 0
            recent = self.weights[category][key].get("recent_scores", [])
            if len(recent) < 5: return 0
            half = len(recent) // 2
            return sum(recent[half:]) / len(recent[half:]) - sum(recent[:half]) / len(recent[:half])


# ==========================================
# 2.3b 负面知识库 —— 从失败中学习（避免重复踩坑）
# ==========================================
NEGATIVE_KB_FILE = os.path.join(DATA_DIR, f"negative_kb_{Config.DATASETID}.json")


class NegativeKnowledge:
    """追踪和分析失败模式，避免系统在同一类错误上反复浪费 API 配额。

    设计意图（借鉴 AIAC 2.0 的 negative_knowledge 模块）:
      - 记录失败表达式的结构化特征（字段组合、模板骨架、失败原因）
      - 自动提炼高频失败模式（同一模式失败 >= 3 次 → 拉黑该模式）
      - 在生成阶段提供"避坑指南"，注入 LLM prompt 或过滤阶段

    不同于字段黑名单（针对单个字段），负面知识库针对的是"模式级别"的陷阱：
      e.g. "ts_corr(field1, field1, d) 总是导致自相关报错" →
           新表达式如果包含 ts_corr(X, X, *) 模式 → 自动拦截
    """

    def __init__(self, file_path=NEGATIVE_KB_FILE):
        self.file_path = file_path
        self.entries = []          # [{pattern, fail_count, avg_sharpe, fail_reason, last_seen}]
        self._pattern_hashes = set()  # 快速去重
        self._lock = threading.RLock()
        self.load()

    def load(self):
        if os.path.exists(self.file_path):
            try:
                with open(self.file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.entries = data.get("entries", [])
                self._pattern_hashes = {self._hash_pattern(e["pattern"]) for e in self.entries}
            except Exception:
                self.entries = []
                self._pattern_hashes = set()

    def save(self):
        with self._lock:
            try:
                with open(self.file_path, 'w', encoding='utf-8') as f:
                    json.dump({"entries": self.entries, "total": len(self.entries),
                               "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, f, indent=2)
            except Exception:
                pass

    @staticmethod
    def _hash_pattern(pattern: str) -> str:
        return hashlib.md5(pattern.encode()).hexdigest()[:12]

    @staticmethod
    def _extract_structure_skeleton(expression: str) -> str:
        """提取表达式的结构骨架（替换具体字段名为占位符）"""
        # 替换字段引用为 {field} 占位符
        skeleton = re.sub(r'\b[a-z_][a-z0-9_]*\b', '{F}', expression)
        # 合并连续占位符
        skeleton = re.sub(r'(\{F\}(,\s*)?)+', '{F...}', skeleton)
        return skeleton

    def record_failure(self, expression: str, sharpe: float, reason: str = "",
                       components: dict = None):
        """记录一个失败的 alpha 表达式，自动提炼失败模式。

        Args:
            expression: 失败的表达式
            sharpe: 实际 Sharpe 值
            reason: 失败原因（如 'S1_reject', 'API_unknown_field', 'OOS_decay'）
            components: 表达式的结构化组件
        """
        skeleton = self._extract_structure_skeleton(expression)
        pattern_hash = self._hash_pattern(skeleton)

        with self._lock:
            if pattern_hash in self._pattern_hashes:
                # 更新已有模式
                for entry in self.entries:
                    if self._hash_pattern(entry["pattern"]) == pattern_hash:
                        entry["fail_count"] += 1
                        entry["avg_sharpe"] = (entry["avg_sharpe"] * (entry["fail_count"] - 1) + sharpe) / entry["fail_count"]
                        entry["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
                        if reason and reason not in entry.get("fail_reasons", []):
                            entry.setdefault("fail_reasons", []).append(reason)
                        break
            else:
                self._pattern_hashes.add(pattern_hash)
                self.entries.append({
                    "pattern": skeleton,
                    "example": expression[:120],
                    "fail_count": 1,
                    "avg_sharpe": sharpe,
                    "fail_reasons": [reason] if reason else [],
                    "components": components or {},
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"),
                })

            # 定期清理：保留最近 200 条
            if len(self.entries) > 200:
                self.entries.sort(key=lambda e: e["fail_count"], reverse=True)
                self.entries = self.entries[:200]
                self._pattern_hashes = {self._hash_pattern(e["pattern"]) for e in self.entries}

    def is_known_trap(self, expression: str) -> tuple:
        """检查表达式是否匹配已知的失败模式。

        Returns:
            (is_trap: bool, matched_pattern: str, fail_count: int)
        """
        skeleton = self._extract_structure_skeleton(expression)
        pattern_hash = self._hash_pattern(skeleton)

        with self._lock:
            for entry in self.entries:
                if (self._hash_pattern(entry["pattern"]) == pattern_hash
                        and entry["fail_count"] >= 3):
                    return True, entry["pattern"], entry["fail_count"]
        return False, "", 0

    def get_high_frequency_traps(self, min_fail_count: int = 3) -> list:
        """获取高频失败模式列表（用于注入 LLM prompt 或过滤阶段）。

        Returns:
            按 fail_count 降序排列的失败模式列表
        """
        with self._lock:
            traps = [e for e in self.entries if e["fail_count"] >= min_fail_count]
            traps.sort(key=lambda e: e["fail_count"], reverse=True)
            return traps

    def get_trap_warnings(self, max_items: int = 10) -> str:
        """生成人类可读的"避坑指南"文本。

        用于:
          - LLM prompt 注入：告诉 AI 不要生成某些模式
          - 日志输出：提醒开发者当前系统遇到了哪些坑
        """
        traps = self.get_high_frequency_traps(3)[:max_items]
        if not traps:
            return "暂无高频失败模式"

        lines = ["### ⚠️ 高频失败模式（累计 ≥3 次，请避免）"]
        for i, t in enumerate(traps, 1):
            reasons = ", ".join(t.get("fail_reasons", [])[:3])
            example = t.get("example", "")[:80]
            lines.append(f"{i}. [{t['fail_count']}次] `{t['pattern']}` — {reasons}")
            if example:
                lines.append(f"   示例: `{example}`")
        return "\n".join(lines)

    def get_patterns_for_llm(self, max_items: int = 15) -> str:
        """为 LLM prompt 准备的负面知识摘要（精简版）。"""
        traps = self.get_high_frequency_traps(2)[:max_items]
        if not traps:
            return "（无已知陷阱模式）"

        lines = []
        for t in traps[:max_items]:
            lines.append(f"- 禁止生成模式 `{t['pattern']}` (已失败{t['fail_count']}次, "
                        f"原因: {', '.join(t.get('fail_reasons', ['未知'])[:2])})")
        return "\n".join(lines)


# ==========================================
# 2.3c 分层知识库 —— 多层 RAG 检索（借鉴 AIAC 2.0 hierarchical_rag）
# ==========================================
class LayeredKnowledgeBase:
    """在原有 UCB 知识库之上叠加分层检索能力。

    四层检索（逐层 fallback）:
      L0: 精确表达式指纹匹配 → 直接返回缓存结果
      L1: 模板骨架 + 字段类别匹配 → UCB choose by "templates" category
      L2: 字段级灵活匹配 → UCB choose by "fields" category (with diversity penalty)
      L3: 负面知识排除 → 检查是否匹配已知失败模式

    设计意图:
      - 不破坏现有的 KnowledgeBase API（仍由 kb.choose/update 驱动）
      - 提供额外的分层查询能力和负面知识过滤
      - L0 已被 sim_cache 覆盖，此处主要增强 L1~L3
    """

    def __init__(self, kb: KnowledgeBase, negative_kb: NegativeKnowledge = None,
                 alpha_seeds: list = None):
        self.kb = kb                    # 底层 UCB 知识库
        self.negative = negative_kb or NegativeKnowledge()
        self.seeds = alpha_seeds or ALPHA101_KNOWLEDGE_SEEDS

        # ── 种子索引加速 L1 匹配 ──
        self._seed_by_category = defaultdict(list)
        for seed in self.seeds:
            self._seed_by_category[seed.get("category", "general")].append(seed)
        self._seed_by_complexity = defaultdict(list)
        for seed in self.seeds:
            self._seed_by_complexity[seed.get("complexity", 1)].append(seed)

    # ── L1: 模板骨架 + 字段类别匹配 ──
    def query_l1_templates(self, field_category: str = None, preferred_categories: list = None,
                           complexity_range: tuple = (1, 3)) -> list:
        """L1 层检索：根据字段类别推荐合适的模板骨架。

        Args:
            field_category: 当前选中的字段主类别 (value/quality/growth/momentum)
            preferred_categories: 偏好的种子类别列表
            complexity_range: 复杂度范围 (min, max)

        Returns:
            推荐的 seed 列表，按相关度排序
        """
        candidates = []

        # 从知识种子中按类别匹配
        if preferred_categories:
            for cat in preferred_categories:
                candidates.extend(self._seed_by_category.get(cat, []))

        # 按复杂度过滤
        min_c, max_c = complexity_range
        candidates = [s for s in candidates
                      if min_c <= s.get("complexity", 1) <= max_c]

        # 按 UCB 得分排序（利用底层 KB 的历史表现）
        if candidates:
            scored = []
            for s in candidates:
                key = f"seed:{s.get('category', '')}:{s.get('skeleton', '')[:40]}"
                trend = self.kb.get_trend("templates", key)
                scored.append((s, trend))
            scored.sort(key=lambda x: x[1], reverse=True)
            candidates = [s for s, _ in scored]

        return candidates[:10] if candidates else self.seeds[:5]

    # ── L2: 字段级灵活匹配 ──
    def query_l2_fields(self, target_category: str, exclude_fields: list = None,
                        diversity_penalty: dict = None, min_score: float = 0.3) -> list:
        """L2 层检索：在特定字段类别内进行 UCB 驱动的字段选择。

        与原有 kb.choose("fields", ...) 的区别:
          - 增加了最低分过滤（排除历史上表现太差的字段）
          - 返回排序列表而非单个选择（便于调用方做进一步决策）

        Args:
            target_category: 目标字段类别
            exclude_fields: 排除的字段列表
            diversity_penalty: 多样性惩罚字典
            min_score: 最低 UCB 分数阈值

        Returns:
            按 UCB 得分降序排列的候选字段列表
        """
        pool = list(set(fields_grouped.get(target_category, [])))
        if exclude_fields:
            pool = [f for f in pool if f not in exclude_fields]
        if not pool:
            return []

        scored = []
        for field in pool:
            key = str(field)
            entry = self.kb.weights.get("fields", {}).get(key, {})
            score = entry.get("score", 0.5)
            attempts = entry.get("attempts", 0)

            # 应用多样性惩罚
            if diversity_penalty and key in diversity_penalty:
                score *= max(0.1, 1.0 - diversity_penalty[key])

            # 未尝试过的字段给予探索奖励
            if attempts == 0:
                score = max(score, 0.55)

            if score >= min_score:
                scored.append((field, score, attempts))

        scored.sort(key=lambda x: x[1], reverse=True)
        return [s[0] for s in scored]

    # ── L3: 负面知识排除 ──
    def query_l3_safety_check(self, expression: str) -> tuple:
        """L3 层安全检查：表达式是否匹配已知失败模式。

        Returns:
            (is_safe: bool, warning_message: str)
        """
        is_trap, pattern, count = self.negative.is_known_trap(expression)
        if is_trap:
            return False, f"⚠️ 匹配已知失败模式 [{count}次]: {pattern}"
        return True, ""

    # ── 综合查询：L0→L1→L2→L3 逐层 fallback ──
    def layered_query(self, expression: str = None, field_category: str = None,
                      exclude_fields: list = None, diversity_penalty: dict = None,
                      preferred_seed_categories: list = None) -> dict:
        """执行完整的四层分层查询。

        Returns:
            {
                "l0_cache_hit": bool,
                "l1_recommended_seeds": list,
                "l2_recommended_fields": list,
                "l3_safety": (is_safe, warning),
                "negative_knowledge_summary": str,
            }
        """
        result = {
            "l0_cache_hit": False,
            "l1_recommended_seeds": [],
            "l2_recommended_fields": [],
            "l3_safety": (True, ""),
            "negative_knowledge_summary": "",
        }

        # L0: 检查 sim_cache（需要完整 task dict，此处仅标记）
        # 注意：无法仅凭 expression 查询缓存，因为缓存键包含 universe/neut/decay 等参数
        # L0 检查应由调用方在构造 task 后执行

        # L1: 模板骨架推荐
        seed_cats = preferred_seed_categories or ["momentum", "valuation", "correlation"]
        result["l1_recommended_seeds"] = self.query_l1_templates(
            field_category=field_category,
            preferred_categories=seed_cats,
        )

        # L2: 字段推荐
        if field_category:
            result["l2_recommended_fields"] = self.query_l2_fields(
                target_category=field_category,
                exclude_fields=exclude_fields,
                diversity_penalty=diversity_penalty,
            )

        # L3: 安全检查
        if expression:
            result["l3_safety"] = self.query_l3_safety_check(expression)

        # 负面知识摘要（用于 LLM prompt）
        result["negative_knowledge_summary"] = self.negative.get_trap_warnings(8)

        return result

    # ── 知识种子推荐（给 LLM 提供灵感）──
    def suggest_seeds_for_llm(self, field_categories: list = None, n: int = 5) -> str:
        """为 LLM prompt 生成推荐的知识种子描述。

        让 LLM 知道哪些经过验证的因子结构可以在当前数据集上尝试。
        """
        cats = field_categories or ["momentum", "valuation", "dispersion"]
        candidates = []
        for cat in cats:
            candidates.extend(self._seed_by_category.get(cat, []))

        if not candidates:
            candidates = self.seeds

        # 去重
        seen = set()
        unique = []
        for s in candidates:
            key = s["skeleton"][:40]
            if key not in seen:
                seen.add(key)
                unique.append(s)

        random.shuffle(unique)
        lines = []
        for s in unique[:n]:
            lines.append(f"  - [{s['category']}] {s['description']}: `{s['skeleton']}`")
        return "\n".join(lines)


# ==========================================
# 2.4 结果仓库 —— 增强多样性保护
# ==========================================
class ResultStore:
    def __init__(self, path, sort_by=["sharpe", "fitness"], ascending=False):
        self.path = path
        self.sort_by = sort_by
        self.ascending = ascending
        self._lock = threading.RLock()
        self._pending_exprs = set()    # 已入队但可能未刷盘的表达式

    def append(self, record: dict, base_threshold: float = 0,
               max_same_field_pair: int = 5, max_same_structure: int = None) -> bool:
        if max_same_structure is None:
            max_same_structure = Config.MAX_SAME_STRUCTURE

        with self._lock:
            comp = record.get('components', {})
            if isinstance(comp, str):
                try: comp = ast.literal_eval(comp)
                except (ValueError, SyntaxError): comp = {}
            f1 = str(comp.get('field1', ''))
            f2 = str(comp.get('field2', ''))
            field_key = '|'.join(sorted([f1, f2])) if f1 and f2 else None
            current_sharpe = record.get('sharpe', 0)
            current_fingerprint = get_fingerprint(record.get('expression', ''))
            current_expr = record.get('expression', '')

            # 快速路径：已在待写入队列中 → 跳过
            if current_expr in self._pending_exprs:
                return False

            if os.path.exists(self.path):
                df = pd.read_csv(self.path, on_bad_lines='skip', engine='python', encoding='utf-8')

                # 完全相同的表达式且现有更好 → 跳过
                existing = df[df['expression'] == current_expr]
                if len(existing) > 0 and existing.iloc[0]['sharpe'] >= current_sharpe:
                    return False

                # 字段对多样性检查
                if field_key and len(df) >= 3 and base_threshold > 0:
                    field_pair_count = 0
                    for _, row in df.iterrows():
                        try:
                            rc = row.get('components', {})
                            if isinstance(rc, str): rc = ast.literal_eval(rc)
                            if not isinstance(rc, dict): rc = {}
                        except (ValueError, SyntaxError): rc = {}
                        rf1 = str(rc.get('field1', ''))
                        rf2 = str(rc.get('field2', ''))
                        if '|'.join(sorted([rf1, rf2])) == field_key:
                            field_pair_count += 1
                    if field_pair_count >= max_same_field_pair:
                        boosted = base_threshold * 1.4
                        if current_sharpe < boosted:
                            print(f"      ⛔ 字段对 [{f1},{f2}] 已出现 {field_pair_count} 次, "
                                  f"需要 Sharpe>{boosted:.2f}, 当前 {current_sharpe:.2f} — 拒绝")
                            return False

                # 结构指纹多样性检查
                if len(df) >= 5:
                    struct_count = 0
                    for _, row in df.iterrows():
                        if get_fingerprint(str(row.get('expression', ''))) == current_fingerprint:
                            struct_count += 1
                    if struct_count >= max_same_structure:
                        boosted = base_threshold * 1.25
                        if current_sharpe < boosted:
                            print(f"      ⛔ 结构指纹重复 {struct_count} 次, "
                                  f"需要 Sharpe>{boosted:.2f} — 拒绝")
                            return False

            # 标记为 pending（防止并发重复入队）
            self._pending_exprs.add(current_expr)
            # 限制 pending 集合大小
            if len(self._pending_exprs) > 5000:
                self._pending_exprs.clear()

        # ── 锁外：非阻塞提交到异步写入队列 ──
        try:
            get_write_queue().enqueue(record)
        except Exception:
            # 降级：同步写入
            try:
                attribution = _compute_attribution(record)
                get_db().save(record, attribution)
            except Exception:
                pass

        return True

    def dedup_by_structure(self):
        if not os.path.exists(self.path): return
        with self._lock:
            df = pd.read_csv(self.path, on_bad_lines='skip', engine='python', encoding='utf-8')
            if len(df) == 0: return
            df['fingerprint'] = df['expression'].apply(get_fingerprint)
            df = df.sort_values('sharpe', ascending=False).drop_duplicates('fingerprint')
            df = df.drop(columns=['fingerprint'])
            df.to_csv(self.path, index=False)

    def get_correlation_penalty(self, expression: str) -> float:
        """返回与漏斗中已有 alpha 的最大字段重叠率"""
        if not os.path.exists(self.path): return 0
        try:
            df = pd.read_csv(self.path, on_bad_lines='skip', engine='python', encoding='utf-8')
            if len(df) == 0: return 0
            max_overlap = 0
            fields_new = set(re.findall(r'[a-z][a-z0-9_]{3,}', expression)) - _KNOWN_OPS
            for _, row in df.iterrows():
                fields_existing = set(re.findall(r'[a-z][a-z0-9_]{3,}',
                                                 str(row.get('expression', '')))) - _KNOWN_OPS
                if not fields_new or not fields_existing: continue
                overlap = len(fields_new & fields_existing) / len(fields_new | fields_existing)
                max_overlap = max(max_overlap, overlap)
            return max_overlap
        except Exception:
            return 0


store_funnel = ResultStore(RESULTS_FILE)
store_seeds = ResultStore(SEED_FILE)


# ==========================================
# Stage 4: 结构化持久化层 —— 替代平文件 CSV
# ==========================================
def _classify_signal_type(expr: str) -> str:
    """根据表达式判断信号类型，用于归因分析"""
    if not expr:
        return "unknown"
    if 'ts_corr' in expr and 'ts_delta' in expr:
        return "cross_sectional_momentum"
    if 'ts_delta' in expr and 'sign' in expr:
        return "direction_momentum"
    if 'group_neutralize' in expr:
        return "neutralized_value"
    if 'trade_when' in expr:
        return "conditional_timing"
    if 'ts_zscore' in expr:
        return "mean_reversion"
    if 'signed_power' in expr:
        return "nonlinear_amplification"
    return "composite"


def _compute_attribution(result: dict) -> dict:
    """Stage 4: 简版收益归因分析"""
    comp = result.get('components', {})
    if isinstance(comp, str):
        try:
            comp = ast.literal_eval(comp)
        except Exception:
            comp = {}

    oos_sharpe = result.get('os_sharpe', 0)
    is_sharpe = result.get('sharpe', 0)

    return {
        "signal_type": _classify_signal_type(result.get('expression', '')),
        "field_category": categorize_field(comp.get('field1', ''))[0] if comp.get('field1') else None,
        "dataset_type": comp.get('dataset_type'),
        "neutralization_level": result.get('neutralization'),
        "decay_regime": "long" if result.get('decay', 0) > 20 else "short",
        "oos_decay_ratio": (
            round(oos_sharpe / is_sharpe, 3)
            if is_sharpe and is_sharpe > 0 else None
        ),
        "template_used": str(comp.get('template', ''))[:80],
    }


class AlphaDatabase:
    """Stage 4: 结构化持久化层 —— SQLite 替代 CSV

    提供：
    - 跨 alpha 关联查询（哪些 alpha 来自同一字段对？）
    - 归因分析数据存储
    - 版本追踪（同一表达式不同参数的历史记录）
    - 高效排序/过滤
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS alphas (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        expression      TEXT NOT NULL,
        alpha_id        TEXT UNIQUE,
        stage           TEXT,
        is_sharpe       REAL,
        is_fitness      REAL,
        is_turnover     REAL,
        is_margin       REAL,
        os_sharpe       REAL,
        os_fitness      REAL,
        universe        TEXT,
        neutralization  TEXT,
        decay           INTEGER,
        delay           INTEGER,
        truncation      REAL,
        field1          TEXT,
        field2          TEXT,
        field3          TEXT,
        template        TEXT,
        dataset_type    TEXT,
        fingerprint     TEXT,
        attribution_json TEXT,
        created_at      TEXT DEFAULT (datetime('now')),
        updated_at      TEXT DEFAULT (datetime('now'))
    );

    CREATE INDEX IF NOT EXISTS idx_is_sharpe ON alphas(is_sharpe DESC);
    CREATE INDEX IF NOT EXISTS idx_fingerprint ON alphas(fingerprint);
    CREATE INDEX IF NOT EXISTS idx_field_pair ON alphas(field1, field2);
    CREATE INDEX IF NOT EXISTS idx_signal_type ON alphas(expression);
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self):
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(self.SCHEMA)

    def save(self, record: dict, attribution: dict = None) -> bool:
        """保存或更新一条 alpha 记录"""
        with self._lock:
            comp = record.get('components', {})
            if isinstance(comp, str):
                try:
                    comp = ast.literal_eval(comp)
                except Exception:
                    comp = {}

            fp = get_fingerprint(record.get('expression', ''))

            with self._conn() as conn:
                conn.execute("""
                    INSERT OR REPLACE INTO alphas
                    (expression, alpha_id, stage, is_sharpe, is_fitness,
                     is_turnover, is_margin, universe, neutralization,
                     decay, delay, truncation, field1, field2, field3, template,
                     dataset_type, fingerprint, attribution_json, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                """, (
                    record.get('expression'), record.get('alpha_id'),
                    record.get('stage'), record.get('sharpe'),
                    record.get('fitness'), record.get('turnover'),
                    record.get('margin'), record.get('universe'),
                    record.get('neutralization'), record.get('decay'),
                    record.get('delay'), record.get('truncation', 0.08),
                    comp.get('field1'), comp.get('field2'), comp.get('field3'),
                    str(comp.get('template', ''))[:200],
                    comp.get('dataset_type'), fp,
                    json.dumps(attribution) if attribution else None
                ))
            return True

    def query_top(self, n: int = 20, min_sharpe: float = 0.85) -> list:
        """查询 Top N 因子"""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT * FROM alphas
                WHERE is_sharpe >= ?
                ORDER BY is_sharpe DESC LIMIT ?
            """, (min_sharpe, n)).fetchall()
            return [dict(r) for r in rows]

    def query_by_field(self, field: str) -> list:
        """查询使用特定字段的所有 alpha"""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT expression, is_sharpe, neutralization, decay
                FROM alphas WHERE field1 = ? OR field2 = ?
                ORDER BY is_sharpe DESC
            """, (field, field)).fetchall()
            return [dict(r) for r in rows]

    def get_field_pair_stats(self) -> list:
        """字段对统计：哪些字段组合产出最多"""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT field1, field2, COUNT(*) as cnt,
                       AVG(is_sharpe) as avg_sharpe, MAX(is_sharpe) as max_sharpe
                FROM alphas WHERE field1 IS NOT NULL
                GROUP BY field1, field2
                ORDER BY cnt DESC LIMIT 30
            """).fetchall()
            return [dict(r) for r in rows]

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM alphas").fetchone()[0]


# 全局数据库实例（惰性初始化，双重检查锁）
_db_instance = None
_db_init_lock = threading.Lock()

def get_db():
    global _db_instance
    if _db_instance is None:
        with _db_init_lock:
            if _db_instance is None:
                _db_instance = AlphaDatabase(DB_FILE)
    return _db_instance


def migrate_csv_to_db():
    """将现有 CSV 文件（漏斗 + 种子）一键迁移到 SQLite 数据库"""
    db = get_db()
    migrated = 0
    skipped = 0

    for csv_path, label in [(RESULTS_FILE, "漏斗"), (SEED_FILE, "种子")]:
        if not os.path.exists(csv_path):
            print(f"⏭️ {label} CSV 不存在: {csv_path}")
            continue

        df = pd.read_csv(csv_path, on_bad_lines='skip', engine='python', encoding='utf-8')
        if len(df) == 0:
            print(f"⏭️ {label} CSV 为空")
            continue

        print(f"📥 迁移 {label} CSV: {len(df)} 条记录...")
        for _, row in df.iterrows():
            record = row.to_dict()
            # 兼容旧格式：列名可能是 'sharpe' 或 'is_sharpe'
            if 'sharpe' in record and 'is_sharpe' not in record:
                record['is_sharpe'] = record['sharpe']

            try:
                attribution = _compute_attribution(record)
                db.save(record, attribution)
                migrated += 1
            except Exception as e:
                skipped += 1
                if skipped <= 3:
                    print(f"  ⚠️ 跳过: {str(record.get('expression', ''))[:60]}... ({e})")

    print(f"\n✅ 迁移完成: {migrated} 条入库, {skipped} 条跳过")
    print(f"🗄️  数据库当前总量: {db.count()} 条")
    # 打印字段对统计
    try:
        stats = db.get_field_pair_stats()
        if stats:
            print(f"📊 Top 5 字段对:")
            for s in stats[:5]:
                print(f"    {s['field1']} × {s['field2']}: {s['cnt']}个 "
                      f"均值Sharpe={s['avg_sharpe']:.2f} 最佳={s['max_sharpe']:.2f}")
    except Exception:
        pass


# ==========================================
# 生产者-消费者写入队列 —— 解耦计算线程与 IO 线程，消除锁竞争
# ==========================================
class AsyncWriteQueue:
    """线程安全的生产者-消费者写入队列

    计算线程（生产者）只负责提交 alpha 结果到队列，不等待 IO。
    守护线程（消费者）独占写入 SQLite + CSV，无锁竞争。

    用法:
      write_queue = AsyncWriteQueue(csv_store, db)
      write_queue.start()                          # 启动消费线程
      write_queue.enqueue(record)                  # 非阻塞提交
      write_queue.enqueue_batch([r1, r2, r3])     # 批量提交
      write_queue.stop()                           # 优雅关闭（等待队列清空）
    """

    def __init__(self, csv_store, db: AlphaDatabase,
                 flush_interval: float = 2.0, max_batch: int = 50):
        self.csv_store = csv_store       # ResultStore 实例
        self.db = db                     # AlphaDatabase 实例
        self.flush_interval = flush_interval
        self.max_batch = max_batch
        self._q = queue.Queue()
        self._consumer_thread = None
        self._running = False
        self._batch_buffer = []
        self._buffer_lock = threading.Lock()
        self._total_written = 0
        self._total_failed = 0
        self._csv_append_count = 0
        self._DEDUP_INTERVAL = 50
        self._csv_columns = None  # 首次写入时确定的列顺序，后续 append 必须对齐

    def start(self):
        """启动守护消费线程"""
        if self._running:
            return
        # 从已有 CSV 恢复列顺序，避免 append 列错位
        path = self.csv_store.path
        if os.path.exists(path) and self._csv_columns is None:
            try:
                hdr = pd.read_csv(path, nrows=0, encoding='utf-8')
                self._csv_columns = list(hdr.columns)
            except Exception:
                pass
        self._running = True
        self._consumer_thread = threading.Thread(
            target=self._consumer_loop, name="AsyncWriteConsumer", daemon=True
        )
        self._consumer_thread.start()
        print(f"📮 异步写入队列已启动 (consumer: {self._consumer_thread.name})")

    def stop(self, drain: bool = True):
        """停止消费线程

        Args:
            drain: True=等待队列清空后再退出, False=立即退出（丢弃未写入数据）
        """
        if not self._running:
            return
        if drain:
            # 先 flush buffer
            self._flush_buffer()
            # 等待队列清空
            pending = self._q.qsize()
            if pending > 0:
                print(f"⏳ 等待写入队列清空 ({pending} 条)...")
            self._q.join()  # 阻塞直到所有 task_done()
        self._running = False
        self._q.put(None)  # 毒丸信号
        if self._consumer_thread and self._consumer_thread.is_alive():
            self._consumer_thread.join(timeout=30)
        # 关闭前做一次全量去重排序，确保 CSV 干净
        self._csv_full_dedup()
        print(f"📮 异步写入队列已关闭 (成功:{self._total_written} 失败:{self._total_failed})")

    def enqueue(self, record: dict):
        """非阻塞提交单条记录"""
        if not self._running:
            # 队列未启动时降级为同步写入
            self._sync_write(record)
            return
        self._q.put(record)

    def enqueue_batch(self, records: list):
        """非阻塞批量提交"""
        for r in records:
            self.enqueue(r)

    def _consumer_loop(self):
        """消费线程主循环 —— 独占写入权，无需 RLock"""
        last_flush = time.time()
        while self._running:
            try:
                item = self._q.get(timeout=1.0)  # 1 秒超时，允许检查 _running
            except queue.Empty:
                # 空闲时定期 flush buffer
                if time.time() - last_flush > self.flush_interval:
                    self._flush_buffer()
                    last_flush = time.time()
                continue

            if item is None:  # 毒丸
                self._q.task_done()
                break

            try:
                with self._buffer_lock:
                    self._batch_buffer.append(item)

                # buffer 满了或超时则 flush
                if len(self._batch_buffer) >= self.max_batch or \
                   time.time() - last_flush > self.flush_interval:
                    self._flush_buffer()
                    last_flush = time.time()

            except Exception as e:
                self._total_failed += 1
            finally:
                self._q.task_done()

        # 退出前最后一次 flush
        self._flush_buffer()

    def _flush_buffer(self):
        """将缓冲区批量写入 CSV + SQLite"""
        with self._buffer_lock:
            if not self._batch_buffer:
                return
            batch = self._batch_buffer[:]
            self._batch_buffer.clear()

        for record in batch:
            try:
                # CSV 写入（直接操作，消费者线程独占）
                self._csv_append_direct(record)
                # SQLite 写入
                attribution = _compute_attribution(record)
                self.db.save(record, attribution)
                self._total_written += 1
            except Exception:
                self._total_failed += 1

    def _csv_append_direct(self, record: dict):
        """消费者线程 CSV 追加（加锁防主线程 dedup 并发写花文件）

        增量追加模式：直接 append 新行，每 _DEDUP_INTERVAL 次做一次全量去重排序。
        列对齐：首次写入确定列顺序，后续记录按该顺序对齐（缺失填空值，多余丢弃），
        避免不同批次 record 字段数不同导致 CSV 列错位。
        """
        with self.csv_store._lock:
            path = self.csv_store.path

            if not os.path.exists(path) or self._csv_columns is None:
                df = pd.DataFrame([record])
                self._csv_columns = list(df.columns)
                df.to_csv(path, index=False)
            else:
                # 对齐列顺序：按首次写入的列集，缺失填 None，多余丢弃
                aligned = {col: record.get(col) for col in self._csv_columns}
                pd.DataFrame([aligned]).to_csv(path, mode='a', header=False, index=False)

            self._csv_append_count += 1
            # 定期全量去重排序
            if self._csv_append_count >= self._DEDUP_INTERVAL:
                self._csv_full_dedup()
                self._csv_append_count = 0

    def _csv_full_dedup(self):
        """全量去重排序：读取整个 CSV，按 expression 去重（保留 Sharpe 最高），排序后重写"""
        with self.csv_store._lock:
            path = self.csv_store.path
            if not os.path.exists(path):
                return
            try:
                df = pd.read_csv(path, on_bad_lines='skip', engine='python', encoding='utf-8')
                if len(df) == 0:
                    return
                # 按 expression 去重，保留 Sharpe 最高的记录
                if 'expression' in df.columns and 'sharpe' in df.columns:
                    df = df.sort_values('sharpe', ascending=False).drop_duplicates('expression', keep='first')
                # 排序
                sort_cols = [c for c in self.csv_store.sort_by if c in df.columns]
                if sort_cols:
                    df = df.sort_values(sort_cols, ascending=self.csv_store.ascending)
                df.to_csv(path, index=False)
                self._csv_columns = list(df.columns)
            except Exception as e:
                print(f"    ⚠️ CSV全量去重失败: {e}")

    def _sync_write(self, record: dict):
        """降级同步写入（队列未启动时使用）"""
        try:
            self._csv_append_direct(record)
            attribution = _compute_attribution(record)
            self.db.save(record, attribution)
        except Exception as e:
            print(f"    ⚠️ 同步写入失败: {e}")

    @property
    def stats(self) -> dict:
        return {
            'queue_size': self._q.qsize(),
            'buffer_size': len(self._batch_buffer),
            'total_written': self._total_written,
            'total_failed': self._total_failed,
        }


# 全局写入队列实例（惰性初始化，双重检查锁）
_write_queue = None
_write_queue_lock = threading.Lock()

def get_write_queue():
    global _write_queue
    if _write_queue is None:
        with _write_queue_lock:
            if _write_queue is None:
                _write_queue = AsyncWriteQueue(store_funnel, get_db())
                _write_queue.start()
    return _write_queue

class AdaptiveThresholds:
    def __init__(self):
        self.discovery_history = []     # 每代的发现数
        self.current_final = Config.SHARPE_FINAL
        self.current_s2 = Config.SHARPE_S2_PASS
        self.current_s1 = Config.SHARPE_S1_PASS

    def record_generation(self, discoveries: int, s1_pass: int):
        self.discovery_history.append({"disc": discoveries, "s1": s1_pass})

    def maybe_adjust(self, gen: int):
        """每 THRESHOLD_ADJUST_INTERVAL 代调整阈值"""
        if gen % Config.THRESHOLD_ADJUST_INTERVAL != 0 or gen == 0:
            return
        if len(self.discovery_history) < Config.THRESHOLD_ADJUST_INTERVAL:
            return

        recent = self.discovery_history[-Config.THRESHOLD_ADJUST_INTERVAL:]
        avg_disc = sum(r["disc"] for r in recent) / len(recent)
        avg_s1 = sum(r["s1"] for r in recent) / len(recent)

        # S1 通过太少 → 降低 S1 阈值
        if avg_s1 < 1.0:
            self.current_s1 = max(0.12, self.current_s1 - Config.THRESHOLD_ADJUST_STEP)
        elif avg_s1 > 8.0:
            self.current_s1 = min(0.30, self.current_s1 + Config.THRESHOLD_ADJUST_STEP)

        # 最终发现太少 → 降低 FINAL 阈值；太多 → 提高
        if avg_disc < 0.2:
            self.current_final = max(Config.SHARPE_FINAL_MIN,
                                     self.current_final - Config.THRESHOLD_ADJUST_STEP * 1.5)
        elif avg_disc > 3.0:
            self.current_final = min(Config.SHARPE_FINAL_MAX,
                                     self.current_final + Config.THRESHOLD_ADJUST_STEP)

        # S2 联动调整
        self.current_s2 = max(0.35, self.current_final * 0.55)

        print(f"  🔧 自适应阈值: S1={self.current_s1:.2f} S2={self.current_s2:.2f} "
              f"FINAL={self.current_final:.2f} (发现率:{avg_disc:.1f}/代)")


adaptive = AdaptiveThresholds()


# ==========================================
# 2.6 断点续跑
# ==========================================
class Checkpoint:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self.data = self.load()

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if "adaptive_final" in data:
                    adaptive.current_final = data["adaptive_final"]
                    adaptive.current_s1 = data.get("adaptive_s1", Config.SHARPE_S1_PASS)
                    adaptive.current_s2 = data.get("adaptive_s2", Config.SHARPE_S2_PASS)
                return data
            except Exception as e:
                print(f"  ⚠️ 断点文件损坏，从头开始: {e}")
        return {"gen": 0, "tested_count": 0, "last_saved": None}

    def save_checkpoint(self, gen, tested_count):
        with self._lock:
            self.data = {"gen": gen, "tested_count": tested_count,
                         "last_saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "adaptive_final": adaptive.current_final,
                         "adaptive_s1": adaptive.current_s1,
                         "adaptive_s2": adaptive.current_s2}
            with open(self.path, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, indent=2)


# ==========================================
# 3. 模拟引擎
# ==========================================
# 全局静态验证器实例（惰性初始化）
_static_validator = None
_validator_known_fields = None
_validator_blacklist_size = -1  # 上次构建时的黑名单大小，用于检测变化

def _get_validator():
    global _static_validator, _validator_known_fields, _validator_blacklist_size
    current_bl_size = sum(1 for c in _field_blacklist.values() if c >= FIELD_BLACKLIST_THRESHOLD)
    if _static_validator is None or _validator_known_fields is None:
        _static_validator = AlphaStaticValidator()
        # 排除黑名单字段：只用实际可用的字段作为合法字段集
        _validator_known_fields = {f for f in fields_meta if not _is_field_blacklisted(f)} | set(MDL_FIELDS)
        _validator_blacklist_size = current_bl_size
    elif current_bl_size != _validator_blacklist_size:
        # 黑名单有变化，重建合法字段集
        _validator_known_fields = {f for f in fields_meta if not _is_field_blacklisted(f)} | set(MDL_FIELDS)
        _validator_blacklist_size = current_bl_size
    return _static_validator, _validator_known_fields


def _reset_validator():
    """重置验证器（在黑名单更新后调用，使其重新计算合法字段集）"""
    global _static_validator, _validator_known_fields
    _static_validator = None
    _validator_known_fields = None


def _simulate_single(task, stage_name, kb=None):
    # Stage 1: 静态检查（本地，零 API 消耗）
    expr = task["expression"]
    validator, known_fields = _get_validator()
    val_result = validator.validate(expr, known_fields)
    if not val_result.passed:
        print(f"    ❌ [静态拦截] {expr[:60]}... → {val_result.errors}")
        return None
    if val_result.warnings:
        print(f"    ⚠️  [静态警告] {expr[:60]}... → {val_result.warnings}")

    # 额外拦截：FASTEXPR 不支持中缀运算符（> < = !），含这些的表达式 API 必拒
    _INFIX_OPS = re.compile(r'[><=!&|]')
    # 排除字符串字面量和负号，只检测真正的中缀运算符
    # 简单策略：如果表达式中出现 > < = 且不在函数名内部，直接拦截
    if _INFIX_OPS.search(expr):
        # 进一步确认：排除 ">=" 在函数参数中的误判
        # 实际上 FASTEXPR 的 trade_when 条件中 > < 是中缀，会被 API 拒绝
        print(f"    ❌ [静态拦截] 含中缀运算符(FASTEXPR不支持): {expr[:60]}...")
        return None

    # 缓存命中检查：相同表达式+参数组合直接返回，不发 API 请求
    cached = _get_cached_sim(task)
    if cached:
        expr_short = task['expression'][:50]
        print(f"    📦 [缓存命中] {expr_short}... → Sharpe:{cached['sharpe']:.2f}")
        res_data = {
            **task, 'alpha_id': cached.get('alpha_id'), 'stage': stage_name,
            'sharpe': cached.get('sharpe', 0), 'fitness': cached.get('fitness', 0),
            'turnover': cached.get('turnover', 0), 'margin': cached.get('margin', 0),
            'os_sharpe': cached.get('os_sharpe', 0), 'os_fitness': cached.get('os_fitness', 0),
        }
        return res_data

    with _sess_lock:
        current_sess = sess
    if not current_sess: return None

    payload = {
        'type': 'REGULAR',
        'settings': {
            'instrumentType': 'EQUITY', 'region': 'USA',
            'universe': task.get('universe', 'TOP3000'),
            'delay': int(task.get('delay', 1)),
            'decay': int(task.get('decay', 0)),
            'neutralization': task.get('neutralization', 'NONE'),
            'truncation': task.get('truncation', Config.DEFAULT_TRUNCATION),
            'pasteurization': 'ON', 'unitHandling': 'VERIFY',
            'nanHandling': 'OFF', 'language': 'FASTEXPR', 'visualization': False
        },
        "regular": task["expression"]
    }

    expr_short = task['expression'][:70]

    for attempt in range(3):
        try:
            resp = current_sess.post("https://api.worldquantbrain.com/simulations", json=payload, timeout=30)
            if resp.status_code in [201, 202]:
                poll_url = resp.headers['Location']
                print(f"    [{stage_name}] 📡 {task.get('universe'):8s} | "
                      f"N:{task.get('neutralization','NONE'):12s} | "
                      f"D:{task.get('decay',0):3d} | Del:{task.get('delay',0)} | {expr_short}...")

                for _ in range(250):
                    try:
                        with _sess_lock:
                            poll_sess = sess
                        if not poll_sess:
                            time.sleep(3); continue
                        status_resp = poll_sess.get(poll_url, timeout=30)
                    except Exception:
                        time.sleep(3); continue
                    if float(status_resp.headers.get("Retry-After", 0)) == 0: break
                    time.sleep(2)
                else:
                    print(f"    ⚠️ 模拟超时: {expr_short}..."); return None

                data = status_resp.json()
                if data.get('status') in ['COMPLETE', 'WARNING']:
                    alpha_id = data.get("alpha")
                    try:
                        with _sess_lock:
                            detail_sess = sess
                        if not detail_sess:
                            print(f"    ⚠️ 会话失效，无法获取 alpha 详情: {alpha_id}"); return None
                        alpha_resp = detail_sess.get(f"https://api.worldquantbrain.com/alphas/{alpha_id}",
                                                      timeout=30)
                        perf = alpha_resp.json().get("is", {})
                    except Exception:
                        print(f"    ⚠️ 无法获取 alpha 详情: {alpha_id}"); return None

                    sharpe_val = float(perf.get("sharpe") or 0)
                    fitness_val = float(perf.get("fitness") or 0)
                    turnover_val = float(perf.get("turnover") or 0)
                    margin_val = float(perf.get("margin") or 0)

                    res_data = {
                        **task, 'alpha_id': alpha_id, 'stage': stage_name,
                        'sharpe': sharpe_val, 'fitness': fitness_val,
                        'turnover': turnover_val, 'margin': margin_val
                    }
                    # 复合评分计算
                    cs = compute_composite_score(res_data, res_data.get('delay', 1))
                    res_data['_composite_score'] = cs
                    grade_icon = {"A": "🟢", "B": "🔵", "C": "🟡", "D": "🔴"}.get(cs.grade, "⚪")
                    print(f"      ✅ Sharpe:{res_data['sharpe']:.2f} | "
                          f"Fit:{res_data['fitness']:.2f} | TO:{res_data['turnover']:.2f} | "
                          f"Margin:{res_data['margin']:.4f} | {grade_icon}{cs.grade}({cs.total:.2f})")

                    # KB 更新
                    if kb and task.get("track") == "S1" and task.get("components") is not None:
                        c = task["components"]
                        for cat, val in [("fields", c.get("field1")), ("fields", c.get("field2")),
                                         ("fields", c.get("field3")), ("templates", c.get("template")),
                                         ("param_combos", c.get("param_combo")),
                                         ("decays", str(task.get("decay"))),
                                         ("ts_ops", c.get("ts_op")), ("cs_ops", c.get("cs_op")),
                                         ("triple_combos", c.get("triple_combo")),
                                         ("horizon_pairs", c.get("horizon_pair")),
                                         ("subgroups", c.get("subgroup_combo"))]:
                            if val:
                                # 优先使用复合评分总分（更全面），否则用 Sharpe 归一化
                                cs = res_data.get('_composite_score')
                                kb_score = cs.total if cs else max(0, min(1, (sharpe_val + 1) / 3))
                                kb.update(cat, val, kb_score)

                    if res_data['sharpe'] > 0.60:
                        store_seeds.append(res_data)
                    # 写入本地缓存，下次相同参数组合直接读取
                    _put_cached_sim(task, res_data)
                    return res_data
                elif data.get('status') == 'ERROR':
                    # 打印详细的错误信息，帮助定位问题
                    error_detail = data.get('message', data.get('error', ''))
                    error_type = data.get('type', '')
                    logs = data.get('log', [])
                    print(f"      ❌ [API拒收] {expr_short}...")
                    if error_detail:
                        print(f"         错误详情: {error_detail}")
                    if error_type:
                        print(f"         错误类型: {error_type}")
                    if logs:
                        # 只打印前3条日志
                        for log_line in logs[:3]:
                            print(f"         日志: {log_line}")
                    # 从 API 错误信息中提取具体被拒的字段名，只拉黑它（不连坐）
                    if error_detail:
                        rejected_fields = re.findall(r'unknown variable "([^"]+)"', error_detail)
                        if rejected_fields:
                            _record_field_rejection(rejected_fields)
                            print(f"         🚫 字段已加入黑名单: {rejected_fields}")
                        else:
                            # 尝试更宽松的匹配模式
                            rejected_fields = re.findall(r'unknown variable[^"]*"([^"]+)"', error_detail)
                            if rejected_fields:
                                _record_field_rejection(rejected_fields)
                                print(f"         🚫 字段已加入黑名单: {rejected_fields}")
                            # 匹配不到具体字段时，宁可不拉黑，也不连坐合法字段
                    return None
                break
            elif resp.status_code in [401, 403]:
                auto_login()
                with _sess_lock: current_sess = sess
            elif resp.status_code == 429:
                time.sleep(5 + attempt * 4)
            else:
                if attempt < 2: time.sleep(3 * (attempt + 1))
        except Exception as e:
            if attempt < 2:
                print(f"    ⚠️ 模拟异常 (重试{attempt+1}): {e}")
                time.sleep(5 * (attempt + 1))
            else:
                print(f"    ⚠️ 模拟异常 (放弃): {expr_short}...")
    return None


def simulate_and_poll(tasks, stage_name, kb=None):
    if not tasks: return []
    completed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=Config.BATCH_SIZE) as executor:
        futures = [executor.submit(_simulate_single, task, stage_name, kb) for task in tasks]
        for future in concurrent.futures.as_completed(futures):
            res = future.result()
            if res: completed.append(res)
    return completed


def passes_risk_checks(r):
    return (r.get('turnover', 999) <= Config.MAX_TURNOVER and
            r.get('margin', 0) >= Config.MIN_MARGIN and
            r.get('fitness', 0) >= Config.MIN_FITNESS)


def filter_and_fission(results, pass_threshold, fission_threshold):
    """过滤 + 负向翻转 + 指纹去重"""
    passed = []
    seen_expr = set()
    seen_fingerprints = set()
    sorted_results = sorted(results, key=lambda x: x['sharpe'], reverse=True)
    for r in sorted_results:
        expr = r['expression']
        if r['sharpe'] > pass_threshold and passes_risk_checks(r) and expr not in seen_expr:
            fp = get_fingerprint(expr)
            if fp not in seen_fingerprints:
                passed.append(r)
                seen_expr.add(expr)
                seen_fingerprints.add(fp)
        if r['sharpe'] < fission_threshold:
            flipped_expr = f"-({expr})"
            if flipped_expr not in seen_expr:
                flipped_r = copy.deepcopy(r)
                flipped_r['expression'] = flipped_expr
                fp = get_fingerprint(flipped_expr)
                if fp not in seen_fingerprints:
                    passed.append(flipped_r)
                    seen_expr.add(flipped_expr)
                    seen_fingerprints.add(fp)
    return passed


# ==========================================
# 3.5 复合评分系统 —— 从 scoring.py 模块导入
# ==========================================
# CompositeScore, compute_composite_score, composite_gate, _sigmoid_normalize
# 已在文件顶部从 scoring.py 导入，旧代码已删除


class CompositeScore(_CompositeScore):
    """继承 scoring.py 的 CompositeScore，保持向后兼容。"""
    pass


def compute_composite_score(r: dict, delay: int = 1):
    """委托给 scoring.py 模块。"""
    return _compute_composite_score(r, delay)


def _sigmoid_normalize(value: float, target: float, steepness: float = 3.0) -> float:
    """委托给 scoring.py 模块。"""
    return _sigmoid_normalize(value, target, steepness)


def composite_gate(r: dict, min_grade: str = 'C', delay: int = 1):
    """委托给 scoring.py 模块。"""
    return _composite_gate(r, min_grade, delay)


class _CompositeScore_PLACEHOLDER:
    """多维度 Alpha 质量评分结果。"""
    total: float = 0.0           # 加权总分 (0-1, 越高越好)
    sharpe_score: float = 0.0    # Sharpe 维度得分
    fitness_score: float = 0.0   # Fitness 维度得分
    turnover_score: float = 0.0  # Turnover 维度得分（低换手=高分）
    subuniv_score: float = 0.0   # Sub-universe Sharpe 维度得分
    selfcorr_score: float = 0.0  # 自相关维度得分（低自相关=高分）
    passed: bool = True          # 是否通过硬门控
    fail_reasons: list = field(default_factory=list)
    grade: str = "C"             # A/B/C/D 评级


def compute_composite_score(r: dict, delay: int = 1) -> CompositeScore:
    """计算多维度复合评分。

    借鉴 AIAC 2.0 的 multi-objective scoring:
      - 不仅看 Sharpe，综合 Fitness/Turnover/SubUniverse/SelfCorrelation
      - Per-delay 差异化阈值（delay=0 比 delay=1 更严格）
      - 硬门控：任一维度跌破绝对底线 → 直接淘汰

    Args:
        r: 模拟结果字典 (sharpe, fitness, turnover, sub_universe_sharpe, self_correlation)
        delay: BRAIN 延迟参数 (0 或 1)

    Returns:
        CompositeScore 对象
    """
    if not Config.COMPOSITE_SCORING_ENABLED:
        # 降级模式：仅看 Sharpe
        s = float(r.get('sharpe', 0) or 0)
        return CompositeScore(
            total=max(0, min(1, (s + 1) / 3)),
            sharpe_score=s, passed=(s > 0),
        )

    # ── 提取指标 ──
    sharpe = float(r.get('sharpe', 0) or 0)
    fitness = float(r.get('fitness', 0) or 0)
    turnover = float(r.get('turnover', 0) or 0)
    subuniv = float(r.get('sub_universe_sharpe', 0) or 0)
    selfcorr = float(r.get('self_correlation', 0) or 0)
    margin = float(r.get('margin', 0) or 0)

    result = CompositeScore()
    fail_reasons = []

    # ── 硬门控检查（任一不通过 → 直接淘汰）──
    # Sharpe 绝对底线
    if sharpe < Config.COMPOSITE_SHARPE_HARD_MIN:
        fail_reasons.append(f"Sharpe={sharpe:.2f}<{Config.COMPOSITE_SHARPE_HARD_MIN}")
    # Fitness 底线
    if fitness < Config.COMPOSITE_FITNESS_HARD_MIN:
        fail_reasons.append(f"Fitness={fitness:.2f}<{Config.COMPOSITE_FITNESS_HARD_MIN}")
    # 换手率上限
    if turnover > Config.COMPOSITE_TURNOVER_HARD_MAX:
        fail_reasons.append(f"Turnover={turnover:.2f}>{Config.COMPOSITE_TURNOVER_HARD_MAX}")
    # Margin 必须为正（扣掉成本后不赚钱的 alpha 没有提交价值）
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
    # Sharpe: 以目标值为满分基准，sigmoid 平滑
    result.sharpe_score = _sigmoid_normalize(sharpe, sharpe_target, steepness=3.0)
    # Fitness: 以目标值为满分基准
    result.fitness_score = _sigmoid_normalize(fitness, fitness_target, steepness=2.5)
    # Turnover: 越低越好，0.05 为满分，0.6 为零分
    result.turnover_score = max(0, 1 - (turnover - 0.05) / 0.55)
    # Sub-universe Sharpe: 以 0.3 为满分基准
    result.subuniv_score = _sigmoid_normalize(subuniv, 0.3, steepness=4.0)
    # Self-correlation: 越低越好，0.3 为零分，0 为满分
    result.selfcorr_score = max(0, 1 - selfcorr / 0.3)

    # ── 加权总分 ──
    weights = [
        (result.sharpe_score, Config.SCORE_WEIGHT_SHARPE),
        (result.fitness_score, Config.SCORE_WEIGHT_FITNESS),
        (result.turnover_score, Config.SCORE_WEIGHT_TURNOVER),
        (result.subuniv_score, Config.SCORE_WEIGHT_SUBUNIV),
        (result.selfcorr_score, Config.SCORE_WEIGHT_SELFCORR),
    ]
    result.total = sum(s * w for s, w in weights)

    # ── 评级 ──
    if result.total >= 0.80:
        result.grade = "A"
    elif result.total >= 0.60:
        result.grade = "B"
    elif result.total >= 0.35:
        result.grade = "C"
    else:
        result.grade = "D"
        result.passed = False

    return result


def _sigmoid_normalize(value: float, target: float, steepness: float = 3.0) -> float:
    """Sigmoid 归一化：以 target 为中心，输出 0-1 区间。

    当 value == target 时输出 ≈ 0.73（良好）
    当 value >= 2*target 时输出 ≈ 0.95（优秀）
    当 value <= 0 时输出 ≈ 0.05（差）
    """
    if target <= 0:
        return 0.5
    x = steepness * (value / target - 1.0)
    try:
        return 1.0 / (1.0 + math.exp(-x))
    except OverflowError:
        return 1.0 if x > 0 else 0.0


def composite_gate(r: dict, min_grade: str = "C", delay: int = 1) -> tuple:
    """复合门控：替代简单的 Sharpe 阈值比较。

    Returns:
        (passed: bool, score: CompositeScore, reason: str)
    """
    score = compute_composite_score(r, delay)
    if not score.passed:
        return False, score, f"硬门控失败: {', '.join(score.fail_reasons)}"
    grade_order = {"A": 3, "B": 2, "C": 1, "D": 0}
    if grade_order.get(score.grade, 0) < grade_order.get(min_grade, 0):
        return False, score, f"评级不足: {score.grade} < {min_grade} (总分={score.total:.3f})"
    return True, score, ""


# ==========================================
# 3.6 预模拟过滤器 —— 规则引擎在 API 调用前拦截垃圾 alpha（借鉴 AIAC 2.0 pre_simulate_filter）
# ==========================================
def pre_simulate_filter(expression: str, components: dict = None,
                        universe: str = None, neutralization: str = None) -> tuple:
    """在发送昂贵的 BRAIN API 请求之前，用零成本规则过滤明显不合格的 alpha。

    过滤层级（按开销从低到高）:
      1. 空表达式检查
      2. 嵌套深度检查（> PRESIM_MAX_DEPTH → 拒绝）
      3. 字段黑名单检查
      4. 负面知识库陷阱匹配
      5. 字段多样性检查（单字段 → 降低评分但不拒绝）

    借鉴 AIAC 2.0 的 pre_simulate_filter.py + pre_simulate_classifier.pkl:
      - 外部系统用 ML 分类器，我们先用规则引擎（更透明、零训练成本）
      - 后续可收集数据训练 XGBoost 替代规则引擎

    Returns:
        (passed: bool, reason: str, score_penalty: float)
        score_penalty: 0=无惩罚, 0.1=轻微, 0.3=中等, 1.0=拒绝
    """
    if not Config.PRESIM_FILTER_ENABLED:
        return True, "", 0.0

    # L1: 空表达式
    if not expression or not expression.strip():
        return False, "空表达式", 1.0

    expr = expression.strip()

    # L2: 嵌套深度检查
    depth = 0
    max_depth = 0
    for ch in expr:
        if ch == '(':
            depth += 1
            max_depth = max(max_depth, depth)
        elif ch == ')':
            depth -= 1
    if max_depth > Config.PRESIM_MAX_DEPTH:
        return False, f"嵌套深度={max_depth}>{Config.PRESIM_MAX_DEPTH}", 1.0

    # L3: 字段黑名单检查
    if Config.PRESIM_BLACKLIST_CHECK and components:
        for fk in ('field1', 'field2', 'field3'):
            f = (components or {}).get(fk)
            if f and _is_field_blacklisted(str(f)):
                return False, f"字段{f}在黑名单中", 1.0

    # L4: 负面知识库陷阱匹配
    if Config.PRESIM_TRAP_CHECK:
        try:
            negative_kb = getattr(_run_generate_iteration, '_negative_kb', None)
            if negative_kb:
                is_trap, pattern, count = negative_kb.is_known_trap(expr)
                if is_trap:
                    return False, f"匹配已知陷阱[{count}次]: {pattern[:60]}", 1.0
        except Exception:
            pass

    # L5: 字段多样性检查（单字段 alpha 通常信号弱）
    if components and Config.PRESIM_MIN_FIELD_DIVERSITY:
        fields = [str(components.get(k, '')) for k in ('field1', 'field2', 'field3')]
        fields = [f for f in fields if f and f not in ('None', '')]
        if len(fields) == 1:
            # 单字段不拒绝，但增加惩罚分
            return True, "单字段(轻微惩罚)", 0.1

    return True, "", 0.0


# ==========================================
# 4. S2/S3 任务构建
# ==========================================
def build_stage_n_tasks(source_results, stage_num, kb, templates_key="stage2"):
    tasks = []
    for r in source_results:
        group = _NEUT_TO_GROUP.get(r['neutralization'])
        eligible = [t for t in TEMPLATES_POOL["general"][templates_key]
                    if not ('{group}' in t and group is None)]
        if not eligible: continue

        tpl = kb.choose("templates", eligible)
        kwargs = {"expr": r['expression']}
        if '{day}' in tpl:
            kwargs["day"] = kb.choose("days", OPERATORS["days"])
        if '{group}' in tpl:
            kwargs["group"] = group
        if '{threshold}' in tpl:
            kwargs["threshold"] = kb.choose("thresholds", OPERATORS["thresholds"])

        new_expr = safe_format(tpl, **kwargs)
        if new_expr:
            tasks.append({
                "expression": new_expr, "universe": r['universe'],
                "decay": random.choice(Config.DECAYS_S2_S3),
                "delay": r['delay'], "neutralization": r['neutralization'],
                "track": "S2" if templates_key == "stage2" else "S3",
                "components": r.get('components', {})
            })
    return tasks


# ==========================================
# 5. OOS 检查
# ==========================================
def _load_pending_oos():
    """加载待重试的 OOS 队列"""
    if os.path.exists(PENDING_OOS_FILE):
        try:
            with open(PENDING_OOS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return []


def _save_pending_oos(pending_list):
    """持久化待重试 OOS 队列"""
    with open(PENDING_OOS_FILE, 'w', encoding='utf-8') as f:
        json.dump(pending_list, f, indent=2)


def quick_oos_check(alpha_id: str, is_sharpe: float, result_record: dict = None) -> bool:
    """Stage 3: OOS 直读验证 —— 双重衰减检查（Sharpe + Fitness）

    严格模式 (OOS_STRICT_MODE=True):
      - OOS 数据不可用 (sharpe==0) → 标记为 PENDING，返回 False
      - 不盲目放行，避免伪优质因子污染数据库

    同时将 OOS 数据回写到 result_record 中，供 Stage 4 持久化使用。
    """
    with _sess_lock:
        current_sess = sess
    if not current_sess:
        return True  # 未登录，不阻塞主流程

    try:
        full = current_sess.get(f"https://api.worldquantbrain.com/alphas/{alpha_id}", timeout=30).json()
        os_sharpe = float(full.get("os", {}).get("sharpe") or 0)
        is_fitness = float(full.get("is", {}).get("fitness") or 0)
        os_fitness = float(full.get("os", {}).get("fitness") or 0)

        # 回写 OOS 数据到结果记录
        if result_record is not None:
            result_record['os_sharpe'] = os_sharpe
            result_record['os_fitness'] = os_fitness

        # ── 严格模式：OOS 数据不可用 ≠ 通过 ──
        if os_sharpe == 0:
            if Config.OOS_STRICT_MODE:
                pending = _load_pending_oos()
                # 检查是否已在队列中
                existing = [p for p in pending if p.get('alpha_id') == alpha_id]
                if not existing:
                    pending.append({
                        'alpha_id': alpha_id,
                        'expression': result_record.get('expression', '') if result_record else '',
                        'is_sharpe': is_sharpe,
                        'first_seen': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'retry_count': 0,
                        'result_snapshot': {
                            k: str(v)[:200] for k, v in (result_record or {}).items()
                            if k not in ('components',)
                        }
                    })
                    _save_pending_oos(pending)
                    print(f"      🔴 [OOS严格模式] OOS数据不可用 → 已加入待重试队列 (队列规模:{len(pending)})")
                return False
            else:
                return True  # 宽松模式：无 OOS 数据时放行

        # 判断1: OOS Sharpe 衰减不超过 70%
        sharpe_ok = os_sharpe > is_sharpe * 0.3

        # 判断2: Fitness 衰减不超过 50%（防止仅 Sharpe 好但 Fitness 崩塌）
        fitness_ok = (os_fitness == 0) or (os_fitness > is_fitness * 0.5)

        if not sharpe_ok:
            print(f"      ⚠️ [OOS Sharpe衰减] IS={is_sharpe:.2f} → OOS={os_sharpe:.2f} "
                  f"(衰减{1 - os_sharpe / max(is_sharpe, 0.01):.0%})")
        if not fitness_ok:
            print(f"      ⚠️ [OOS Fitness崩塌] IS={is_fitness:.2f} → OOS={os_fitness:.2f} "
                  f"(衰减{1 - os_fitness / max(is_fitness, 0.01):.0%})")

        return sharpe_ok and fitness_ok
    except Exception:
        # 网络异常：快速重试一次，避免网络抖动误杀好因子
        time.sleep(3)
        try:
            with _sess_lock:
                current_sess = sess
            if current_sess:
                full = current_sess.get(f"https://api.worldquantbrain.com/alphas/{alpha_id}", timeout=30).json()
                os_sharpe = float(full.get("os", {}).get("sharpe") or 0)
                is_fitness = float(full.get("is", {}).get("fitness") or 0)
                os_fitness = float(full.get("os", {}).get("fitness") or 0)
                if result_record is not None:
                    result_record['os_sharpe'] = os_sharpe
                    result_record['os_fitness'] = os_fitness
                if os_sharpe == 0:
                    pass  # 数据仍不可用，走下面的 PENDING 逻辑
                else:
                    sharpe_ok = os_sharpe > is_sharpe * 0.3
                    fitness_ok = (os_fitness == 0) or (os_fitness > is_fitness * 0.5)
                    if sharpe_ok and fitness_ok:
                        print(f"      ✅ [OOS重试成功] IS:{is_sharpe:.2f} → OOS:{os_sharpe:.2f}")
                        return True
        except Exception:
            pass
        # 重试仍失败，加入待重试队列
        if Config.OOS_STRICT_MODE:
            pending = _load_pending_oos()
            existing = [p for p in pending if p.get('alpha_id') == alpha_id]
            if not existing:
                pending.append({
                    'alpha_id': alpha_id,
                    'expression': result_record.get('expression', '') if result_record else '',
                    'is_sharpe': is_sharpe,
                    'first_seen': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'retry_count': 0,
                    'error': 'network_exception'
                })
                _save_pending_oos(pending)
                print(f"      🔴 [OOS严格模式] 网络异常 → 已加入待重试队列")
            return False
        return True


# ==========================================
# Alpha 创建到 WQ Brain 平台（仅创建，不提交审核）
# ==========================================
def submit_alpha_to_brain(alpha_record: dict) -> dict:
    """将通过测试的 alpha 创建到 WQ Brain 平台（仅创建草稿，不提交审核）。

    API 流程:
      POST /alphas — 创建 alpha，返回 alpha_id
    用户在平台上手动检查后决定是否提交审核。

    Returns:
      {"success": bool, "alpha_id": str, "expression": str, "error": str}
    """
    with _sess_lock:
        current_sess = sess
    if not current_sess:
        return {"success": False, "error": "未登录"}

    expression = alpha_record.get('expression', '')
    if not expression:
        return {"success": False, "error": "表达式为空"}

    settings = {
        'instrumentType': 'EQUITY',
        'region': 'USA',
        'universe': alpha_record.get('universe', 'TOP3000'),
        'delay': int(alpha_record.get('delay', 1)),
        'decay': int(alpha_record.get('decay', 0)),
        'neutralization': alpha_record.get('neutralization', 'NONE'),
        'truncation': alpha_record.get('truncation', Config.DEFAULT_TRUNCATION),
        'pasteurization': 'ON',
        'unitHandling': 'VERIFY',
        'nanHandling': 'OFF',
        'language': 'FASTEXPR',
    }

    try:
        # 创建 alpha（不提交审核）
        resp = current_sess.post(
            'https://api.worldquantbrain.com/alphas',
            json={'type': 'REGULAR', 'regular': expression, 'settings': settings},
            timeout=60
        )
        if resp.status_code in (200, 201):
            data = resp.json()
            alpha_id = data.get('id', '')
            if alpha_id:
                return {"success": True, "alpha_id": alpha_id, "expression": expression}
            else:
                return {"success": False, "error": f"API 未返回 id: {resp.text[:100]}"}
        elif resp.status_code == 409:
            # Alpha 已存在
            return {"success": False, "error": "Alpha 已存在(409)"}
        else:
            return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text[:100]}"}
    except Exception as e:
        return {"success": False, "error": str(e)[:100]}


def generate_param_variants(alpha_record: dict) -> list:
    """为通过测试的 alpha 生成 2-3 个参数变体。

    策略:
      变体1: 换 universe（如 TOP200/ TOP500）
      变体2: 换 neutralization（进阶中性化）
      变体3: 调 decay（增大 decay 降低换手）

    Returns:
      list of alpha_record copies with modified params
    """
    base = alpha_record.copy()
    variants = []

    # 变体 1: 换 universe
    current_universe = base.get('universe', 'TOP3000')
    universe_ladder = ['TOP200', 'TOP500', 'TOP1000', 'TOP3000']
    for u in universe_ladder:
        if u != current_universe:
            v = base.copy()
            v['universe'] = u
            v['track'] = f"variant_universe_{u}"
            variants.append(v)
            break

    # 变体 2: 换 neutralization
    current_neut = base.get('neutralization', 'NONE')
    neut_ladder = ['NONE', 'SECTOR', 'INDUSTRY', 'SUBINDUSTRY']
    for n in neut_ladder:
        if n != current_neut:
            v = base.copy()
            v['neutralization'] = n
            v['track'] = f"variant_neut_{n}"
            variants.append(v)
            break

    # 变体 3: 调 decay
    current_decay = int(base.get('decay', 0))
    decay_options = [4, 10, 20, 50, 80]
    for d in decay_options:
        if d != current_decay:
            v = base.copy()
            v['decay'] = d
            v['track'] = f"variant_decay_{d}"
            variants.append(v)
            break

    return variants[:3]  # 最多 3 个变体


def submit_with_variants(alpha_record: dict, simulate_fn=None, kb=None) -> int:
    """为通过测试的 alpha 创建到平台，并生成参数变体一并创建。

    Args:
        alpha_record: 通过测试的 alpha 记录
        simulate_fn: 模拟函数（用于测试变体），如果为 None 则直接创建
        kb: 知识库

    Returns:
        成功创建的数量
    """
    created_count = 0

    # 1. 先创建原始 alpha
    result = submit_alpha_to_brain(alpha_record)
    if result['success']:
        print(f"      🚀 [已创建] alpha_id={result['alpha_id']} | "
              f"Sharpe={alpha_record.get('sharpe', 0):.2f} | "
              f"Expr={alpha_record.get('expression', '')[:50]}...")
        created_count += 1
    else:
        print(f"      ⚠️ [创建失败] {result.get('error', '')}")

    # 2. 生成 2-3 个参数变体
    variants = generate_param_variants(alpha_record)
    for i, v in enumerate(variants):
        variant_result = submit_alpha_to_brain(v)
        if variant_result['success']:
            print(f"      🚀 [变体{i+1}已创建] alpha_id={variant_result['alpha_id']} | "
                  f"Universe={v.get('universe')} Neut={v.get('neutralization')} "
                  f"Decay={v.get('decay')}")
            created_count += 1
        else:
            print(f"      ⚠️ [变体{i+1}失败] {variant_result.get('error', '')}")

    return created_count


def retry_pending_oos():
    """重试 PENDING_OOS 队列中所有待验证的 alpha

    可在流水线空闲期或手动调用，对之前因 OOS 数据不可用而被拦截的因子进行补验。
    超过 MAX_RETRY_ATTEMPTS 的条目将被清除。
    """
    pending = _load_pending_oos()
    if not pending:
        print("✅ PENDING OOS 队列为空，无需重试")
        return

    print(f"\n🔄 OOS 重试验证 — 队列规模: {len(pending)}")
    retried, passed, failed, purged = 0, 0, 0, 0
    new_pending = []

    for entry in pending:
        if entry['retry_count'] >= Config.OOS_MAX_RETRY_ATTEMPTS:
            print(f"  🗑️ 超过最大重试次数({Config.OOS_MAX_RETRY_ATTEMPTS}): {entry['alpha_id']}")
            purged += 1
            continue

        entry['retry_count'] += 1
        time.sleep(2)  # 避免请求过快

        with _sess_lock:
            current_sess = sess
        if not current_sess:
            new_pending.append(entry)
            continue

        try:
            full = current_sess.get(
                f"https://api.worldquantbrain.com/alphas/{entry['alpha_id']}", timeout=30
            ).json()
            os_sharpe = float(full.get("os", {}).get("sharpe") or 0)
            is_fitness = float(full.get("is", {}).get("fitness") or 0)
            os_fitness = float(full.get("os", {}).get("fitness") or 0)
            retried += 1

            if os_sharpe == 0:
                # 仍然不可用，放回队列
                new_pending.append(entry)
                print(f"  ⏳ 仍不可用 (重试{entry['retry_count']}): {entry['alpha_id']}")
                continue

            # 执行衰减检查
            is_sharpe = entry['is_sharpe']
            sharpe_ok = os_sharpe > is_sharpe * 0.3
            fitness_ok = (os_fitness == 0) or (os_fitness > is_fitness * 0.5)

            if sharpe_ok and fitness_ok:
                passed += 1
                print(f"  ✅ OOS补验通过: {entry['alpha_id']} | "
                      f"IS={is_sharpe:.2f} → OOS={os_sharpe:.2f}")
                # 尝试写入漏斗
                snapshot = entry.get('result_snapshot', {})
                if snapshot:
                    snapshot['alpha_id'] = entry['alpha_id']
                    snapshot['os_sharpe'] = os_sharpe
                    snapshot['os_fitness'] = os_fitness
                    snapshot['sharpe'] = is_sharpe
                    store_funnel.append(snapshot, base_threshold=Config.SHARPE_FINAL)
            else:
                failed += 1
                print(f"  ❌ OOS补验淘汰: {entry['alpha_id']} | "
                      f"IS={is_sharpe:.2f} → OOS={os_sharpe:.2f}")
        except Exception:
            new_pending.append(entry)

    _save_pending_oos(new_pending)
    print(f"📊 OOS 重试完成: 重试{retried} | 通过{passed} | 淘汰{failed} | 清除{purged} | "
          f"剩余队列: {len(new_pending)}\n")


# ==========================================
# 5.5 智能字段选择器
# ==========================================
class SmartFieldSelector:
    """智能字段选择：考虑互补性、冷门探索、子类别轮换"""

    def __init__(self, kb, all_fields):
        self.kb = kb
        self.all_fields = all_fields
        self.subgroup_rotation = list(fields_subgrouped.keys())
        random.shuffle(self.subgroup_rotation)
        self.subgroup_idx = 0

    def pick_pair(self, div_penalty=None, force_explore=False, underused=None):
        """智能选择字段对，确保跨类别互补"""
        # 类别配对策略：value×quality, momentum×value, growth×quality 等
        pair_strategies = [
            (["value", "growth", "quality"], ["quality", "momentum", "growth"]),
            (["momentum", "value"], ["value", "quality"]),
            (["quality", "growth"], ["momentum", "value"]),
        ]

        strategy = random.choice(pair_strategies)
        cat1_pool = []
        for c in strategy[0]:
            cat1_pool.extend(fields_grouped.get(c, []))
        if not cat1_pool: cat1_pool = self.all_fields

        f1 = self.kb.choose("fields", list(set(cat1_pool)), diversity_penalty=div_penalty)
        if not f1: f1 = random.choice(self.all_fields)

        cat2_pool = []
        for c in strategy[1]:
            cat2_pool.extend(fields_grouped.get(c, []))
        safe_pool2 = [x for x in list(set(cat2_pool)) if x != f1]
        if not safe_pool2: safe_pool2 = [x for x in self.all_fields if x != f1]
        f2 = self.kb.choose("fields", safe_pool2, diversity_penalty=div_penalty)
        if not f2: f2 = random.choice(safe_pool2)

        # 冷门探索：20% 概率强制使用冷门字段
        if force_explore and underused and random.random() < 0.2 and self.all_fields:
            f1 = random.choice(underused)
            remaining = [x for x in self.all_fields if x != f1]
            f2 = random.choice(remaining) if remaining else f1

        return f1, f2

    def pick_triple(self, div_penalty=None, force_explore=False, underused=None):
        """三字段选择，确保三个不同维度"""
        cats = random.sample(["value", "quality", "growth", "momentum"], 3)
        picks = []
        for c in cats:
            pool = list(set(fields_grouped.get(c, self.all_fields)))
            pool = [x for x in pool if x not in picks]
            if not pool: pool = [x for x in self.all_fields if x not in picks]
            if not pool: pool = list(self.all_fields)  # 允许重复优先于崩溃
            if not pool:
                continue
            f = self.kb.choose("fields", pool, diversity_penalty=div_penalty)
            if not f: f = random.choice(pool)
            picks.append(f)

        # 确保 picks 有 3 个元素
        while len(picks) < 3 and self.all_fields:
            remaining = [x for x in self.all_fields if x not in picks]
            picks.append(random.choice(remaining) if remaining else random.choice(self.all_fields))

        if force_explore and underused and random.random() < 0.2 and len(picks) >= 1:
            picks[0] = random.choice(underused)

        # 安全兜底：确保始终返回 3 个字段
        while len(picks) < 3:
            picks.append(random.choice(self.all_fields) if self.all_fields else "close")

        return picks[0], picks[1], picks[2]


# ==========================================
# 6. 核心搜索循环 —— 全面升级
# ==========================================
def _save_all(kb, ckp, gen, tested_count):
    kb.periodic_save()
    if ckp: ckp.save_checkpoint(gen, tested_count)
    _save_field_blacklist()
    # 保存负面知识库
    try:
        negative_kb = getattr(_run_generate_iteration, '_negative_kb', None)
        if negative_kb:
            negative_kb.save()
    except Exception:
        pass

def _signal_handler(signum, frame):
    _shutdown_event.set()
    print("\n⏸️ 收到终止信号，正在优雅退出...")

def _print_summary(start_time, total_generations, total_tested):
    elapsed = time.time() - start_time
    print(f"\n{'='*55}")
    print(f"📊 最终汇总报告")
    print(f"{'='*55}")
    print(f"⏱️  运行时间: {elapsed/3600:.2f} 小时 ({elapsed/60:.0f} 分钟)")
    print(f"🧬 完成世代: {total_generations}")
    print(f"📝 总计测试: {total_tested} 个表达式")
    if os.path.exists(RESULTS_FILE):
        df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
        print(f"🏆 漏斗库存: {len(df)} 个因子")
        if len(df) > 0:
            best = df.iloc[0]
            print(f"👑 最优因子: Sharpe={best['sharpe']:.3f} | {best.get('expression','')[:80]}")
            if len(df) >= 5:
                top5 = df.head(5)['sharpe'].tolist()
                print(f"📈 Top5 Sharpe: {[f'{s:.3f}' for s in top5]}")
    else:
        print(f"🏆 漏斗库存: 0 个因子")
    if os.path.exists(SEED_FILE):
        df_s = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
        print(f"🌱 种子库存: {len(df_s)} 个候选")
    try:
        db = get_db()
        print(f"🗄️  DB记录: {db.count()} 条 (Stage 4)")
    except Exception:
        pass
    # LLM 统计
    llm_agent = getattr(_run_generate_iteration, '_llm_agent', None)
    if llm_agent and llm_agent.enabled:
        print(f"🤖 LLM统计: {llm_agent.stats}")
    print(f"{'='*55}\n")

def _compute_diversity_penalty(kb):
    usage = kb.get_field_usage_counts()
    if not usage: return {}
    total = sum(usage.values())
    if total == 0: return {}
    n_fields = len(usage)
    expected = total / max(n_fields, 1)
    penalty = {}
    for field, count in usage.items():
        overuse = count / max(expected, 1)
        if overuse > 1.8:
            penalty[field] = min(0.9, (overuse - 1.8) * 0.25)
    return penalty

def _get_underused_fields(kb, all_fields, top_n=20):
    usage = kb.get_field_usage_counts()
    scored = [(f, usage.get(f, 0)) for f in all_fields]
    scored.sort(key=lambda x: x[1])
    return [f for f, c in scored[:top_n]]


# ==========================================
# 7.4b 交叉育种 —— 从已有高 Sharpe alpha 中"杂交"新表达式
# ==========================================
_FIELD_RE = re.compile(r'\b([a-z_][a-z0-9_]*)\b', re.IGNORECASE)
_OP_NAMES = _KNOWN_OPS | {
    'multiply', 'divide', 'subtract', 'add', 'sign', 'abs', 'log',
    'sigmoid', 'rank', 'zscore', 'normalize', 'scale', 'winsorize',
}


def _extract_fields(expr: str) -> list:
    """从表达式中提取所有数据字段名（排除操作符名）"""
    return [m.group(1) for m in _FIELD_RE.finditer(expr)
            if m.group(1).lower() not in _OP_NAMES
            and not m.group(1).isdigit()]


def _crossover_breed(store_funnel, fields_meta, tested, n=5) -> list:
    """从漏斗中读取高 Sharpe alpha，通过字段替换 + sigmoid 平滑产生新表达式。

    原理（对标官方 machine_lib.py 思路）：
    - 从已有成功 alpha 中提取表达式结构
    - 替换同类字段生成新 alpha（字段杂交）
    - 用 sigmoid + log 平滑组合两个成功 alpha（结构杂交）
    """
    if not os.path.exists(RESULTS_FILE):
        return []
    try:
        df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
    except Exception:
        return []

    if df.empty or 'expression' not in df.columns:
        return []

    # 取 Sharpe 前 30 的表达式
    top = df.sort_values('sharpe', ascending=False).drop_duplicates('expression').head(30)
    if len(top) < 2:
        return []

    exprs = top['expression'].tolist()
    all_fields = [f for f in fields_meta.keys() if not _is_field_blacklisted(f)]
    if not all_fields:
        return []

    results = []

    # 策略 1: 字段替换杂交 —— 取一个成功表达式，替换其中 1-2 个字段
    for _ in range(n * 2):
        base_expr = random.choice(exprs)
        fields_in_expr = _extract_fields(base_expr)
        if not fields_in_expr:
            continue
        new_expr = base_expr
        n_replace = min(random.randint(1, 2), len(fields_in_expr))
        replace_fields = random.sample(fields_in_expr, n_replace)
        for old_f in replace_fields:
            # 同类别替换概率 70%，随机替换 30%
            cat1, _ = categorize_field(old_f)
            same_cat = [f for f in fields_grouped.get(cat1, [])
                        if f != old_f]
            if same_cat and random.random() < 0.7:
                new_f = random.choice(same_cat)
            else:
                new_f = random.choice(all_fields)
            new_expr = new_expr.replace(old_f, new_f, 1)

        if new_expr != base_expr and new_expr not in tested:
            results.append(new_expr)

    # 策略 2: sigmoid 结构杂交 —— 组合两个成功 alpha 的核心字段
    for _ in range(n):
        e1, e2 = random.sample(exprs, 2)
        f1_list = _extract_fields(e1)
        f2_list = _extract_fields(e2)
        if not f1_list or not f2_list:
            continue
        f1 = random.choice(f1_list)
        f2 = random.choice(f2_list)
        if f1 == f2:
            continue
        day = random.choice(OPERATORS["days"])
        child = f"log(add(1, multiply(sigmoid(ts_zscore({f1},{day})), sigmoid(ts_zscore({f2},{day})))))"
        if child not in tested:
            results.append(child)

    return results[:n]


def _run_generate_iteration(gen, tested, kb, field_selector, consecutive_empty,
                            include_s4_flip=True):
    """执行一代生成 + S1 + S2 + S3 + S4 的完整搜索迭代。

    Args:
        gen: 当前世代号
        tested: 已测试表达式集合（会被原地修改）
        kb: KnowledgeBase 实例
        field_selector: SmartFieldSelector 实例
        consecutive_empty: 连续空世代计数
        include_s4_flip: 是否执行 Stage 4 翻转（generate 模式用 True，pipeline 用 False）

    Returns:
        dict: {
            'empty': bool,          # 本代是否为空
            'exhausted': bool,      # 搜索空间是否枯竭
            'funnel_writes': int,   # 入漏斗数
            'pass_s1_count': int,   # S1 通过数
        }
    """
    result = {'empty': False, 'exhausted': False, 'funnel_writes': 0, 'pass_s1_count': 0}

    div_penalty = _compute_diversity_penalty(kb)
    force_explore = (gen % 8 == 0)
    safe_all = [f for f in fields_meta.keys() if not _is_field_blacklisted(f)]
    underused = _get_underused_fields(kb, safe_all, top_n=20) if force_explore else []

    if force_explore and underused:
        print(f"  🔭 探索世代 #{gen} — 冷门字段: {', '.join(underused[:6])}...")

    tasks_s1 = []
    attempts = 0

    # ── LLM 灵感注入：每代先让大模型生成一批表达式 ──
    llm_agent = getattr(_run_generate_iteration, '_llm_agent', None)
    feedback_collector = getattr(_run_generate_iteration, '_feedback_collector', None)
    if llm_agent is None:
        _run_generate_iteration._llm_agent = LLMAgent()
        llm_agent = _run_generate_iteration._llm_agent
    if feedback_collector is None:
        _run_generate_iteration._feedback_collector = FeedbackCollector()
        feedback_collector = _run_generate_iteration._feedback_collector
        llm_agent.set_feedback_collector(feedback_collector)

    # 分层知识库 + 负面知识库引用
    negative_kb = getattr(_run_generate_iteration, '_negative_kb', None)
    layered_kb = getattr(_run_generate_iteration, '_layered_kb', None)

    # 每 5 代输出一次避坑指南
    if negative_kb and gen % 5 == 0:
        traps = negative_kb.get_high_frequency_traps(3)
        if traps:
            print(f"  ⚠️ 当前有 {len(traps)} 个高频失败模式（累计 ≥3 次）")
            for t in traps[:3]:
                print(f"     - [{t['fail_count']}次] {t['pattern'][:60]}")

    # LLM 触发策略：
    # - 奇数代：反馈增强生成（注入历史数据）
    # - 4 的倍数代：反思模式（先分析再生成）
    # - 其他偶数代：纯模板（节省 API）
    should_use_llm = llm_agent.enabled and (gen % 2 == 1 or gen % 4 == 0)

    if should_use_llm:
        # 从种子库取高分因子作为参考
        top_seeds = []
        if os.path.exists(SEED_FILE):
            try:
                df_seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
                if len(df_seeds) > 0 and 'expression' in df_seeds.columns and 'sharpe' in df_seeds.columns:
                    top_seeds = df_seeds.sort_values('sharpe', ascending=False)['expression'].head(5).tolist()
            except Exception:
                pass

        # 每 4 代使用反思模式（代号能被 4 整除时），其余使用反馈增强模式
        # 动态过滤：排除黑名单 + 本会话被拒字段
        safe_fields = [f for f in fields_meta.keys() if not _is_field_blacklisted(f)]

        if gen % 4 == 0 and feedback_collector.generation_log:
            print(f"  🧠 [AI 反思模式] 分析历史数据后生成...")
            llm_exprs = llm_agent.reflect_and_generate(
                safe_fields, top_seeds=top_seeds, count=Config.LLM_BATCH_SIZE
            )
        else:
            print(f"  🤖 [AI 反馈增强模式] 注入历史反馈...")
            llm_exprs = llm_agent.generate_alpha_ideas(
                safe_fields, top_seeds=top_seeds, count=Config.LLM_BATCH_SIZE
            )

        # 第一轮验证：收集通过和失败的表达式
        llm_failed = []  # [(expr, [errors]), ...]
        validator, known_fields = _get_validator()

        for cxpr in llm_exprs:
            if len(tasks_s1) >= Config.BATCH_SIZE:
                break
            if cxpr in tested:
                continue
            # 预处理：修复 LLM 常见错误（补全参数、去重 rank(rank)、替换非法函数）
            cxpr = preprocess_llm_expression(cxpr, known_fields)
            # 本地静态安检：大模型生成的公式必须通过 AST 校验
            val_result = validator.validate(cxpr, known_fields)
            if not val_result.passed:
                print(f"    🛡️ [LLM安检拦截] {cxpr[:50]}... → {val_result.errors}")
                tested.add(cxpr)
                # 收集可纠错的错误（未知字段/函数/参数数量）
                if any("未知" in e or "期望" in e or "参数" in e for e in val_result.errors):
                    llm_failed.append((cxpr, val_result.errors))
                    # 记录到负面知识库（LLM 反复生成同样的错误模式）
                    if negative_kb:
                        negative_kb.record_failure(cxpr, -999, reason='LLM_validation_failed')
                continue
            tested.add(cxpr)
            _append_history(cxpr)
            u = random.choice(Config.UNIVERSES)
            n = (random.choice(["SECTOR", "INDUSTRY", "MARKET"]) if u in ["TOP200", "TOP500"]
                 else random.choice(Config.NEUTRALIZATIONS))
            d = random.choice(Config.DECAYS_S1)
            tasks_s1.append({
                "expression": cxpr, "universe": u, "decay": d,
                "delay": random.choice(Config.DELAYS), "neutralization": n,
                "track": "S1_LLM",
                "components": {
                    "field1": None, "field2": None, "field3": None,
                    "ts_op": None, "day": None,
                    "cs_op": None, "template": "llm_generated",
                    "dataset_type": "llm",
                    "triple_combo": None, "horizon_pair": None,
                    "subgroup_combo": None,
                    "param_combo": f"{u}_{n}_{d}"
                }
            })

        # 纠错重试：将被拦截的表达式+错误发回 LLM 修正
        if llm_failed and len(tasks_s1) < Config.BATCH_SIZE:
            print(f"  🔧 [LLM纠错] {len(llm_failed)} 个表达式被拦截，发送回 LLM 修正...")
            corrected = llm_agent.retry_with_correction(
                llm_failed, safe_fields
            )
            for cxpr in corrected:
                if len(tasks_s1) >= Config.BATCH_SIZE:
                    break
                if cxpr in tested:
                    continue
                # 预处理：修复 LLM 常见错误
                cxpr = preprocess_llm_expression(cxpr, known_fields)
                val_result = validator.validate(cxpr, known_fields)
                if not val_result.passed:
                    print(f"    🛡️ [纠错后仍拦截] {cxpr[:50]}... → {val_result.errors}")
                    tested.add(cxpr)
                    continue
                tested.add(cxpr)
                _append_history(cxpr)
                u = random.choice(Config.UNIVERSES)
                n = (random.choice(["SECTOR", "INDUSTRY", "MARKET"]) if u in ["TOP200", "TOP500"]
                     else random.choice(Config.NEUTRALIZATIONS))
                d = random.choice(Config.DECAYS_S1)
                tasks_s1.append({
                    "expression": cxpr, "universe": u, "decay": d,
                    "delay": random.choice(Config.DELAYS), "neutralization": n,
                    "track": "S1_LLM_CORRECTED",
                    "components": {
                        "field1": None, "field2": None, "field3": None,
                        "ts_op": None, "day": None,
                        "cs_op": None, "template": "llm_corrected",
                        "dataset_type": "llm",
                        "triple_combo": None, "horizon_pair": None,
                        "subgroup_combo": None,
                        "param_combo": f"{u}_{n}_{d}"
                    }
                })

        if tasks_s1:
            print(f"  🤖 LLM 贡献 {len(tasks_s1)} 个通过安检的表达式")
        else:
            print(f"  🛟 LLM 本轮无有效贡献，启动本地模板池兜底...")

    while len(tasks_s1) < Config.BATCH_SIZE and attempts < Config.MAX_S1_ATTEMPTS:
        attempts += 1
        roll = random.random()

        # ── 交叉育种分支: 15% 概率从已有高 Sharpe alpha 中杂交 ──
        if roll < 0.15 and gen > 10 and os.path.exists(RESULTS_FILE):
            crossover_exprs = _crossover_breed(store_funnel, fields_meta, tested, n=3)
            for cxpr in crossover_exprs:
                if len(tasks_s1) >= Config.BATCH_SIZE:
                    break
                if cxpr in tested:
                    continue
                tested.add(cxpr)
                _append_history(cxpr)
                validator, known_fields = _get_validator()
                if not validator.validate(cxpr, known_fields).passed:
                    tested.discard(cxpr)
                    continue
                u = random.choice(Config.UNIVERSES)
                n = (random.choice(["SECTOR", "INDUSTRY", "MARKET"]) if u in ["TOP200", "TOP500"]
                     else random.choice(Config.NEUTRALIZATIONS))
                d = random.choice(Config.DECAYS_S1)
                tasks_s1.append({
                    "expression": cxpr, "universe": u, "decay": d,
                    "delay": random.choice(Config.DELAYS), "neutralization": n,
                    "track": "S1_Crossover",
                    "components": {
                        "field1": None, "field2": None, "field3": None,
                        "ts_op": None, "day": None,
                        "cs_op": None, "template": "crossover",
                        "dataset_type": "crossover",
                        "triple_combo": None, "horizon_pair": None,
                        "subgroup_combo": None,
                        "param_combo": f"{u}_{n}_{d}"
                    }
                })
            continue

        # 预初始化，防止分支异常导致变量未定义
        sub1, sub2, sub3 = "", "", ""
        f1, f2, f3 = None, None, None
        f1_cat, f2_cat, f3_cat = "other", "other", "other"

        if roll < 0.10 and Config.MULTI_HORIZON_ENABLED:
            dataset_type = "multihorizon"
            f1, f2 = field_selector.pick_pair(div_penalty, force_explore, underused)
            f3 = None
            f1_cat, sub1 = categorize_field(f1)
            f2_cat, sub2 = categorize_field(f2) if f2 else ("other", "other")
            f3_cat, sub3 = None, ""
            horizon = random.choice(Config.HORIZON_PAIRS)
        elif roll < 0.22:
            dataset_type = "triple"
            cats = random.sample(["value", "quality", "growth", "momentum"], 3)
            f1_cat, f2_cat, f3_cat = cats[0], cats[1], cats[2]
            f1, f2, f3 = field_selector.pick_triple(div_penalty, force_explore, underused)
            sub1 = categorize_field(f1)[1] if f1 else ""
            sub2 = categorize_field(f2)[1] if f2 else ""
            sub3 = categorize_field(f3)[1] if f3 else ""
            horizon = None
        elif roll < 0.48:
            f2 = random.choice(MDL_FIELDS)
            f1_cat = random.choice(["value", "quality", "growth"])
            f2_cat = "momentum"
            f3_cat = None
            safe_pool = [f for f in fields_meta.keys() if not _is_field_blacklisted(f)]
            f1_pool = fields_grouped.get(f1_cat, safe_pool) or safe_pool
            f1 = kb.choose("fields", f1_pool, diversity_penalty=div_penalty) or random.choice(f1_pool)
            sub1 = categorize_field(f1)[1] if f1 else ""
            sub2 = "market_price"
            sub3 = ""
            dataset_type = "cross"
            f3 = None
            horizon = None
        else:
            f1, f2 = field_selector.pick_pair(div_penalty, force_explore, underused)
            f1_cat, sub1 = categorize_field(f1)
            f2_cat, sub2 = categorize_field(f2) if f2 else ("other", "other")
            f3_cat, sub3 = None, ""
            dataset_type = "fundamental"
            f3 = None
            horizon = None

        # S1 只用简单模板（2-3层），复杂模板留给进化阶段
        stage1_simple = TEMPLATES_POOL[dataset_type].get("stage1", [])
        tpl_pool = stage1_simple if stage1_simple else TEMPLATES_POOL[dataset_type]["stage1"]
        tpl = kb.choose("templates", tpl_pool)
        t_op = kb.choose("ts_ops", valid_ops_for(f1)) if '{ts_op}' in tpl else None
        cs_op_val = kb.choose("cs_ops", OPERATORS["cs_ops"])

        fmt_kwargs = {"field1": f1, "field2": f2, "field3": f3,
                      "ts_op": t_op, "cs_op": cs_op_val,
                      "day": kb.choose("days", OPERATORS["days"])}
        if '{threshold}' in tpl:
            fmt_kwargs["threshold"] = kb.choose("thresholds", OPERATORS["thresholds"])
        if '{day_short}' in tpl and horizon:
            fmt_kwargs["day_short"] = str(horizon[0])
        if '{day_long}' in tpl and horizon:
            fmt_kwargs["day_long"] = str(horizon[1])

        expr = safe_format(tpl, **fmt_kwargs)
        if not expr or any(expressions_too_similar(expr, t["expression"])
                           for t in tasks_s1) or expr in tested:
            continue

        if store_funnel.get_correlation_penalty(expr) > 0.85:
            continue

        tested.add(expr)
        _append_history(expr)

        validator, known_fields = _get_validator()
        if not validator.validate(expr, known_fields).passed:
            tested.discard(expr)
            continue

        u = random.choice(Config.UNIVERSES)
        n = (random.choice(["SECTOR", "INDUSTRY", "MARKET"]) if u in ["TOP200", "TOP500"]
             else random.choice(Config.NEUTRALIZATIONS))
        d = int(kb.choose("decays", [str(x) for x in Config.DECAYS_S1])
                or random.choice(Config.DECAYS_S1))

        subgroup_combo = f"{sub1}_{sub2}" if sub1 and sub2 else None
        if sub3 and subgroup_combo:
            subgroup_combo = f"{sub1}_{sub2}_{sub3}"

        tasks_s1.append({
            "expression": expr, "universe": u, "decay": d,
            "delay": random.choice(Config.DELAYS), "neutralization": n,
            "track": "S1",
            "components": {
                "field1": f1, "field2": f2, "field3": f3,
                "ts_op": t_op, "day": fmt_kwargs.get("day"),
                "cs_op": cs_op_val if '{cs_op}' in tpl else None,
                "template": tpl, "dataset_type": dataset_type,
                "triple_combo": (f"{f1_cat}_{f2_cat}_{f3_cat}"
                                 if dataset_type == "triple" else None),
                "horizon_pair": str(horizon) if horizon else None,
                "subgroup_combo": subgroup_combo,
                "param_combo": f"{u}_{n}_{d}"
            }
        })

    if not tasks_s1:
        result['empty'] = True
        new_empty = consecutive_empty + 1
        print(f"  ⚠️ 空世代 #{new_empty}")
        if new_empty >= Config.MAX_CONSECUTIVE_EMPTY:
            print("  🛑 连续空世代达到上限，搜索空间枯竭")
            result['exhausted'] = True
        return result

    # === 逐条流水线：S1 → S2 → S3，不等批次 ===
    s1_threshold = adaptive.current_s1 if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_S1_PASS
    s2_threshold = adaptive.current_s2 if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_S2_PASS
    final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
    funnel_writes = 0
    s1_passed_count = 0
    s2_passed_count = 0
    pass_s1 = []  # 收集通过 S1 的结果，用于反馈记录

    # 批量跑 S1
    # ── 预模拟过滤：API 调用前用规则引擎拦截明显垃圾 ──
    tasks_s1_filtered = []
    for t in tasks_s1:
        passed_pre, reason, penalty = pre_simulate_filter(
            t.get('expression', ''), t.get('components', {}),
            t.get('universe', ''), t.get('neutralization', ''),
        )
        if passed_pre:
            if penalty > 0:
                t['_presim_penalty'] = penalty  # 标记惩罚分
            tasks_s1_filtered.append(t)
        else:
            print(f"    🛡️ [预过滤] {t.get('expression','')[:40]}... → {reason}")
    tasks_s1 = tasks_s1_filtered

    results_s1 = simulate_and_poll(tasks_s1, "Stage_1", kb)

    for r1 in results_s1:
        # S1 筛选（复合评分增强）
        if Config.COMPOSITE_SCORING_ENABLED:
            delay = r1.get('delay', 1)
            passed_cs, cs, cs_reason = composite_gate(r1, min_grade='C', delay=delay)
            r1['_composite_score'] = cs  # 附加到结果上供后续使用

        # 原始 Sharpe 门控（保留向后兼容）
        if r1.get('sharpe', 0) < s1_threshold:
            # 记录到负面知识库（Sharpe 极低的模式值得记录）
            if negative_kb and r1.get('sharpe', 0) < -1.0:
                negative_kb.record_failure(
                    r1.get('expression', ''), r1.get('sharpe', 0),
                    reason='S1_low_sharpe',
                    components=r1.get('components', {}),
                )
            continue
        if r1.get('turnover', 1) > Config.MAX_TURNOVER:
            continue
        s1_passed_count += 1
        pass_s1.append(r1)

        # S1 通过 → 立即进 S2（不等其他 S1 结果）
        tasks_s2 = build_stage_n_tasks([r1], 2, kb, "stage2")
        if not tasks_s2:
            continue
        results_s2 = simulate_and_poll(tasks_s2, "Stage_2", kb)

        for r2 in results_s2:
            # 复合评分检查
            if Config.COMPOSITE_SCORING_ENABLED:
                delay = r2.get('delay', 1)
                passed_cs, cs, cs_reason = composite_gate(r2, min_grade='C', delay=delay)
                r2['_composite_score'] = cs
            if r2.get('sharpe', 0) < s2_threshold:
                continue
            s2_passed_count += 1
            store_seeds.append(r2)

            # S2 高质直通（增强：也检查复合评分）
            if r2['sharpe'] > final_threshold and passes_risk_checks(r2):
                corr_penalty = store_funnel.get_correlation_penalty(r2['expression'])
                adjusted_threshold = final_threshold * (1 + corr_penalty * Config.CORR_DIVERSITY_WEIGHT)

                if r2['sharpe'] > adjusted_threshold:
                    if Config.OOS_CHECK_ENABLED and not quick_oos_check(r2['alpha_id'], r2['sharpe'], r2):
                        print(f"      ⚠️ [S2 OOS淘汰] IS:{r2['sharpe']:.2f}")
                    elif store_funnel.append(r2, base_threshold=final_threshold):
                        funnel_writes += 1
                        print(f"      🏆 [S2 高质直通] Sharpe={r2['sharpe']:.2f}")
                        submit_with_variants(r2)
                    continue

            # S2 不够强 → 立即进 S3
            tasks_s3 = build_stage_n_tasks([r2], 3, kb, "stage3")
            if not tasks_s3:
                continue
            results_s3 = simulate_and_poll(tasks_s3, "Stage_3", kb)

            for r3 in results_s3:
                if r3['sharpe'] > final_threshold and passes_risk_checks(r3):
                    corr_penalty = store_funnel.get_correlation_penalty(r3['expression'])
                    adjusted_threshold = final_threshold * (1 + corr_penalty * Config.CORR_DIVERSITY_WEIGHT)
                    if r3['sharpe'] > adjusted_threshold:
                        if Config.OOS_CHECK_ENABLED:
                            if quick_oos_check(r3['alpha_id'], r3['sharpe'], r3):
                                if store_funnel.append(r3, base_threshold=final_threshold):
                                    funnel_writes += 1
                                    print(f"      🏆 [S3+OOS] Sharpe={r3['sharpe']:.2f}")
                                    submit_with_variants(r3)
                            else:
                                print(f"      ⚠️ [OOS淘汰] IS:{r3['sharpe']:.2f}")
                        else:
                            if store_funnel.append(r3, base_threshold=final_threshold):
                                funnel_writes += 1
                                print(f"      🏆 [S3金矿] Sharpe={r3['sharpe']:.2f}")
                                submit_with_variants(r3)

                # S4 翻转
                if include_s4_flip and r3.get('sharpe', 0) < Config.SHARPE_FISSION:
                    flip_task = {
                        "expression": f"-({r3['expression']})",
                        "universe": r3['universe'], "decay": r3['decay'],
                        "delay": r3['delay'], "neutralization": r3['neutralization'],
                        "track": "S4_Flip", "components": r3.get('components', {})
                    }
                    for r4 in simulate_and_poll([flip_task], "Stage_4_Flip", kb):
                        if r4['sharpe'] > final_threshold and passes_risk_checks(r4):
                            if store_funnel.append(r4, base_threshold=final_threshold):
                                funnel_writes += 1
                                print(f"      👑 [翻转金矿] Sharpe={r4['sharpe']:.2f}")
                                submit_with_variants(r4)

    if s1_passed_count == 0:
        print(f"  ❌ S1 全部阵亡 (阈值: {s1_threshold:.2f})")
        adaptive.record_generation(0, 0)
        adaptive.maybe_adjust(gen)
        result['empty'] = True
        return result

    result['pass_s1_count'] = s1_passed_count
    print(f"  ✅ S1 通过: {s1_passed_count} 个 | S2 通过: {s2_passed_count} 个")

    result['funnel_writes'] = funnel_writes

    # ── 记录反馈数据 ──
    feedback_collector = getattr(_run_generate_iteration, '_feedback_collector', None)
    if feedback_collector:
        feedback_collector.record_generation(
            gen=gen,
            tasks=tasks_s1,
            results=results_s1,
            pass_s1=pass_s1,
            funnel_writes=funnel_writes
        )

    return result


def run_generate_mode():
    """主搜索模式 —— 增强版：更多模板类型、自适应阈值、智能字段选择"""
    # _shutdown_event is module-level, no global declaration needed
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    start_time = time.time()
    all_fields = get_fields()
    if not all_fields:
        print("❌ 未获取到任何字段，请检查网络连接和 API 登录状态")
        return

    # 过滤黑名单字段
    blacklisted_fields = [f for f in all_fields if _is_field_blacklisted(f)]
    if blacklisted_fields:
        all_fields = [f for f in all_fields if not _is_field_blacklisted(f)]
        print(f"🚫 已过滤 {len(blacklisted_fields)} 个黑名单字段，剩余 {len(all_fields)} 个可用字段")

    kb = KnowledgeBase(KB_FILE)
    negative_kb = NegativeKnowledge(NEGATIVE_KB_FILE)
    layered_kb = LayeredKnowledgeBase(kb, negative_kb, ALPHA101_KNOWLEDGE_SEEDS)
    ckp = Checkpoint(CHECKPOINT_FILE)
    field_selector = SmartFieldSelector(kb, all_fields)

    tested = set()
    if os.path.exists(HISTORY_FILE):
        try:
            tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
        except IOError as e:
            print(f"    ⚠️ 历史文件加载失败: {e}")
            tested = set()

    gen = ckp.data.get("gen", 0) + 1
    consecutive_empty = 0
    print(f"📌 从第 {gen} 代恢复 (已测 {len(tested)} 条)" if gen > 1
          else f"🚀 全新启动 (已测 {len(tested)} 条)")

    # ── AI 组件初始化（延迟初始化，首次调用 _run_generate_iteration 时创建） ──
    print(f"🧠 AI 自主性已启用：反馈收集 + 反思生成 + 反馈增强")
    # 分层知识库 + 负面知识库引用（供 _run_generate_iteration 内部使用）
    _run_generate_iteration._negative_kb = negative_kb
    _run_generate_iteration._layered_kb = layered_kb

    while True:
        if _shutdown_event.is_set():
            print("🛑 退出循环 — 保存所有状态...")
            _save_all(kb, ckp, gen, len(tested))
            _print_summary(start_time, gen, len(tested)); return

        print(f"\n{'='*45}\n🧬 [Generate] 世代 {gen} | 已测: {len(tested)} 条\n{'='*45}")

        iter_result = _run_generate_iteration(gen, tested, kb, field_selector,
                                              consecutive_empty, include_s4_flip=True)

        if iter_result['exhausted']:
            _save_all(kb, ckp, gen, len(tested))
            break
        if iter_result['empty']:
            consecutive_empty += 1
            _save_all(kb, ckp, gen, len(tested)); gen += 1; time.sleep(5); continue

        consecutive_empty = 0
        _save_all(kb, ckp, gen, len(tested))
        if gen % 5 == 0:
            store_funnel.dedup_by_structure()

        if gen % 20 == 0 and os.path.exists(RESULTS_FILE):
            df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
            print(f"  📊 漏斗健康: {len(df)} 因子 | "
                  f"均值 Sharpe={df['sharpe'].mean():.2f} | "
                  f"中位数 Sharpe={df['sharpe'].median():.2f}")

        # ── AI 反馈报告（每 10 代） ──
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

        gen += 1
        time.sleep(3)

    _print_summary(start_time, gen, len(tested))


# ==========================================
# 7. Sweep / Mutate / Evolve 模式
# ==========================================
def _restore_adaptive_from_checkpoint():
    """从断点文件恢复自适应阈值（sweep/mutate/evolve 模式用）"""
    if os.path.exists(CHECKPOINT_FILE):
        try:
            with open(CHECKPOINT_FILE, 'r', encoding='utf-8') as f:
                ckp_data = json.load(f)
            if "adaptive_final" in ckp_data:
                adaptive.current_final = ckp_data["adaptive_final"]
                adaptive.current_s1 = ckp_data.get("adaptive_s1", Config.SHARPE_S1_PASS)
                adaptive.current_s2 = ckp_data.get("adaptive_s2", Config.SHARPE_S2_PASS)
                print(f"📌 从断点恢复自适应阈值: S1={adaptive.current_s1:.2f} "
                      f"S2={adaptive.current_s2:.2f} FINAL={adaptive.current_final:.2f}")
        except (json.JSONDecodeError, IOError) as e:
            print(f"    ⚠️ 断点恢复失败: {e}")


def run_sweep_mode():
    """扫描模式 —— 遵循 BRAIN 小贴士16: 优先中性化阶梯，再测 Decay+截断"""
    if not os.path.exists(SEED_FILE): print("❌ 没有找到种子库"); return
    _restore_adaptive_from_checkpoint()
    kb = KnowledgeBase(KB_FILE)
    seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
    # sweep 扫描种子数上限，可通过命令行第二个参数覆盖
    sweep_top_n = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    top_seeds = seeds.sort_values('sharpe', ascending=False).drop_duplicates('expression').head(sweep_top_n)
    sweep_tested = (set(open(SWEEP_HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
                    if os.path.exists(SWEEP_HISTORY_FILE) else set())

    print(f"\n{'='*55}\n🔬 [Sweep] 智能参数扫荡模式 (BRAIN方法论)\n{'='*55}")
    print(f"   优先级: ①中性化递进 → ②Decay+截断微调")
    print(f"   理论: 小贴士16 - 更小分组中性化提升Sharpe/Fitness\n")
    SWEEP_TRUNCATIONS = Config.TRUNCATIONS  # [0.05, 0.08, 0.10]
    # delay=0 仅在 D0 数据集中有意义，sweep 固定使用 delay=1

    for _, row in top_seeds.iterrows():
        expr = row['expression']
        base_neut = row.get('neutralization', 'NONE')
        base_decay = int(row.get('decay', 10))
        base_universe = row.get('universe', 'TOP3000')

        print(f"\n🎯 扫描: {expr[:60]}...")
        print(f"   基线: N={base_neut} D={base_decay}")

        tasks = []

        # Phase A: 中性化阶梯扫描 (小贴士16: 最有效的 Sharpe 提升器)
        # 固定 decay/delay/truncation，只变中性化
        for u in Config.SWEEP_UNIVERSES:
            for n in Config.SWEEP_NEUTS:
                combo_key = f"{expr}|{u}|{n}|{base_decay}|1|0.08|SWP_NEUT"
                if combo_key not in sweep_tested:
                    tasks.append({
                        "expression": expr, "universe": u, "neutralization": n,
                        "decay": base_decay, "delay": 1, "truncation": 0.08,
                        "track": "SWEEP_NEUT",
                        "combo_key": combo_key,
                        "components": {"tune_phase": "sweep_neut", "neutralization": n}
                    })

        # Phase B: Decay + Truncation 联合扫描 (小贴士14/6)
        # 用最佳中性化（SUBINDUSTRY）测 Decay×Truncation
        for d in Config.SWEEP_DECAYS:
            for trunc in SWEEP_TRUNCATIONS:
                for dl in [1]:  # delay 固定为 1，减少组合爆炸
                    combo_key = f"{expr}|TOP3000|SUBINDUSTRY|{d}|{dl}|{trunc}|SWP_DECAY"
                    if combo_key not in sweep_tested:
                        tasks.append({
                            "expression": expr, "universe": "TOP3000",
                            "neutralization": "SUBINDUSTRY", "decay": d,
                            "delay": dl, "truncation": trunc,
                            "track": "SWEEP_DECAY",
                            "combo_key": combo_key,
                            "components": {"tune_phase": "sweep_decay", "decay": d,
                                          "truncation": trunc}
                        })

        if not tasks:
            print(f"  ⏭️ 所有组合已测，跳过")
            continue

        print(f"  🚀 {len(tasks)} 个组合 (中性化:{len([t for t in tasks if t['track']=='SWEEP_NEUT'])} + "
              f"Decay×Trunc:{len([t for t in tasks if t['track']=='SWEEP_DECAY'])})")

        results = simulate_and_poll(tasks, "Sweep", kb)

        for r in results:
            if r and "combo_key" in r:
                with open(SWEEP_HISTORY_FILE, 'a', encoding='utf-8') as f:
                    f.write(r['combo_key'] + '\n')
                sweep_tested.add(r['combo_key'])

        # 分析中性化阶梯效果
        neut_results = [r for r in results if r.get('track') == 'SWEEP_NEUT' and passes_risk_checks(r)]
        if neut_results:
            print(f"  📊 中性化阶梯效果:")
            for n in Config.SWEEP_NEUTS:
                n_results = [r for r in neut_results if r.get('neutralization') == n]
                if n_results:
                    best = max(n_results, key=lambda r: r['sharpe'])
                    print(f"      {n:14s}: Sharpe={best['sharpe']:.3f} Fit={best['fitness']:.3f}")

        # 写入漏斗
        final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
        writes = 0
        for r in sorted([x for x in results if x and passes_risk_checks(x)],
                       key=lambda x: x['sharpe'], reverse=True):
            if r['sharpe'] > final_threshold:
                if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                    print(f"      ⚠️ [Sweep OOS淘汰] IS:{r['sharpe']:.2f}")
                elif store_funnel.append(r, base_threshold=final_threshold):
                    writes += 1
                    print(f"  🏆 扫描斩获: Sharpe={r['sharpe']:.3f} | "
                          f"N={r.get('neutralization','?')} | D={r.get('decay','?')} | "
                          f"Trunc={r.get('truncation', 0.08)}")

        if writes == 0:
            print(f"  ➖ 本轮无新因子入漏斗")

        kb.periodic_save()
        time.sleep(10)

    store_funnel.dedup_by_structure()


def run_mutate_mode():
    """变异模式 —— 字段平替 + 子类别交叉"""
    if not os.path.exists(SEED_FILE): print("❌ 没有找到种子库"); return
    _restore_adaptive_from_checkpoint()
    get_fields()
    kb = KnowledgeBase(KB_FILE)
    tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines()) if os.path.exists(HISTORY_FILE) else set()
    seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
    tasks = []

    print(f"\n{'='*45}\n🧬 [Mutate] 智能基因替换模式\n{'='*45}")
    for _, row in seeds.iterrows():
        if pd.isna(row.get('components')): continue
        try:
            comp = (ast.literal_eval(row['components']) if isinstance(row['components'], str)
                    else row['components'])
        except (ValueError, SyntaxError): continue

        orig_f1, orig_f2, tpl = comp.get('field1'), comp.get('field2'), comp.get('template')
        if not all([orig_f1, tpl]): continue

        # 同子类别 + 跨子类别替换
        cat1, subcat1 = categorize_field(orig_f1)
        cat2, subcat2 = categorize_field(orig_f2) if orig_f2 else ("other", "other")

        # 同子类替换（保留 alpha 逻辑）
        same_subcat = [f for f in fields_subgrouped.get(subcat1, []) if f != orig_f1][:6]
        # 跨子类替换（探索新组合）
        cross_subcat = [f for f in fields_grouped.get(cat1, [])
                        if f not in fields_subgrouped.get(subcat1, []) and f != orig_f1][:4]

        alternatives = list(set(same_subcat + cross_subcat))

        for alt_f1 in alternatives[:10]:
            fmt_kwargs = {"field1": alt_f1, "field2": orig_f2,
                          "day": comp.get('day', '20'),
                          "ts_op": comp.get('ts_op'), "cs_op": "rank"}
            if '{threshold}' in tpl:
                fmt_kwargs["threshold"] = random.choice(OPERATORS["thresholds"])
            new_expr = safe_format(tpl, **fmt_kwargs)
            if new_expr and new_expr not in tested:
                tested.add(new_expr)
                _append_history(new_expr)
                tasks.append({
                    "expression": new_expr,
                    "universe": row.get('universe', 'TOP3000'),
                    "decay": int(row.get('decay', 10)),
                    "delay": int(row.get('delay', 1)),
                    "neutralization": row.get('neutralization', 'INDUSTRY'),
                    "track": "MUTATION",
                    "components": {**comp, "field1": alt_f1, "cs_op": "rank"}
                })

    if not tasks: return
    results = simulate_and_poll(tasks, "Mutate", kb)
    final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
    for r in results:
        if r['sharpe'] > final_threshold and passes_risk_checks(r):
            if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                print(f"      ⚠️ [Mutate OOS淘汰] IS:{r['sharpe']:.2f}")
            else:
                store_funnel.append(r, base_threshold=final_threshold)
    kb.periodic_save()
    store_funnel.dedup_by_structure()


def run_evolve_mode():
    """进化模式 —— 结构壳包装 + 组合进化

    改进说明：
    - 种子范围：所有 Sharpe > 1 的因子（而不是只取 Top 20）
    - 包装函数：30+ 种（从 11 种扩展）
    - 嵌套层数：最多 3 层（避免过度嵌套导致过拟合）
    - 随机采样：每个种子随机选择包装函数，控制组合爆炸
    """
    if not os.path.exists(SEED_FILE): print("❌ 没有找到种子库"); return
    _restore_adaptive_from_checkpoint()
    kb = KnowledgeBase(KB_FILE)

    # ── 改进1: 扩大种子范围 ──
    # 读取所有种子，筛选 Sharpe > 1 的因子
    all_seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
    seeds = all_seeds[all_seeds['sharpe'] > 1.0].sort_values('sharpe', ascending=False)

    # 限制最大种子数，避免组合爆炸（最多 100 个）
    MAX_SEEDS = 100
    if len(seeds) > MAX_SEEDS:
        print(f"📌 Sharpe>1 的种子有 {len(seeds)} 个，取 Top {MAX_SEEDS}")
        seeds = seeds.head(MAX_SEEDS)

    tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines()) if os.path.exists(HISTORY_FILE) else set()
    tasks = []

    print(f"\n{'='*45}\n🌌 [Evolve] 高阶结构进化模式\n{'='*45}")
    print(f"📊 种子范围: Sharpe>1 的因子 {len(seeds)} 个")
    print(f"📦 包装函数: {len(EVOLUTION_WRAPPERS)} 种")
    print(f"🔢 嵌套层数: 最多 3 层\n")

    # ── 改进2: 控制嵌套层数的配置 ──
    MAX_NESTING_DEPTH = 3  # 最大嵌套层数
    WRAPPERS_PER_SEED = 8  # 每个种子随机选择的包装函数数

    # Phase 1: 单壳包装（所有 Sharpe>1 的种子）
    print(f"📌 Phase 1: 单壳包装 ({len(seeds)} 个种子 × {WRAPPERS_PER_SEED} 个随机包装)")
    phase1_count = 0
    for _, row in seeds.iterrows():
        base_expr = row['expression']

        # ── 改进3: 随机选择包装函数，避免组合爆炸 ──
        # 从所有包装函数中随机选 WRAPPERS_PER_SEED 个
        selected_wrappers = random.sample(
            EVOLUTION_WRAPPERS,
            min(WRAPPERS_PER_SEED, len(EVOLUTION_WRAPPERS))
        )

        for wrapper in selected_wrappers:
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
                    "track": "EVOLUTION",
                    "components": {"template": wrapper, "param_combo": "EVO_STRUCT"}
                })
                phase1_count += 1

    print(f"  ✅ Phase 1 生成 {phase1_count} 个表达式")

    # Phase 2: 双层包装（对 Top 20 种子做深层包装）
    print(f"\n📌 Phase 2: 双层包装 (Top 20 种子)")
    phase2_count = 0
    top20 = list(seeds.head(20)['expression'])

    # 随机选择包装函数组合
    w1_pool = random.sample(EVOLUTION_WRAPPERS, min(6, len(EVOLUTION_WRAPPERS)))
    w2_pool = random.sample(EVOLUTION_WRAPPERS, min(6, len(EVOLUTION_WRAPPERS)))

    for base_expr in top20:
        for w1 in w1_pool:
            inner = safe_format(w1, expr=base_expr)
            if not inner:
                continue
            for w2 in w2_pool:
                # 检查嵌套深度（简单估算：计算函数调用层数）
                new_expr = safe_format(w2, expr=inner)
                if not new_expr or new_expr in tested:
                    continue

                # 简单的深度检查：统计函数调用数量
                depth = new_expr.count('(') - new_expr.count(')')
                if depth > MAX_NESTING_DEPTH:
                    continue  # 跳过过深的嵌套

                tested.add(new_expr)
                _append_history(new_expr)
                tasks.append({
                    "expression": new_expr,
                    "universe": "TOP3000", "decay": 20, "delay": 1,
                    "neutralization": "SUBINDUSTRY", "track": "EVOLUTION_DEEP",
                    "components": {"template": f"{w1}|{w2}", "param_combo": "EVO_DEEP"}
                })
                phase2_count += 1

    print(f"  ✅ Phase 2 生成 {phase2_count} 个表达式")

    # Phase 3: 三层包装（对 Top 5 种子做最深层包装）
    if MAX_NESTING_DEPTH >= 3:
        print(f"\n📌 Phase 3: 三层包装 (Top 5 种子)")
        phase3_count = 0
        top5 = list(seeds.head(5)['expression'])

        # 随机选择包装函数
        w1_pool = random.sample(EVOLUTION_WRAPPERS, min(4, len(EVOLUTION_WRAPPERS)))
        w2_pool = random.sample(EVOLUTION_WRAPPERS, min(4, len(EVOLUTION_WRAPPERS)))
        w3_pool = random.sample(EVOLUTION_WRAPPERS, min(4, len(EVOLUTION_WRAPPERS)))

        for base_expr in top5:
            for w1 in w1_pool:
                inner1 = safe_format(w1, expr=base_expr)
                if not inner1:
                    continue
                for w2 in w2_pool:
                    inner2 = safe_format(w2, expr=inner1)
                    if not inner2:
                        continue
                    for w3 in w3_pool:
                        new_expr = safe_format(w3, expr=inner2)
                        if not new_expr or new_expr in tested:
                            continue

                        # 深度检查
                        depth = new_expr.count('(') - new_expr.count(')')
                        if depth > MAX_NESTING_DEPTH:
                            continue

                        tested.add(new_expr)
                        _append_history(new_expr)
                        tasks.append({
                            "expression": new_expr,
                            "universe": "TOP3000", "decay": 20, "delay": 1,
                            "neutralization": "SUBINDUSTRY", "track": "EVOLUTION_DEEP3",
                            "components": {"template": f"{w1}|{w2}|{w3}", "param_combo": "EVO_DEEP3"}
                        })
                        phase3_count += 1

        print(f"  ✅ Phase 3 生成 {phase3_count} 个表达式")

    if not tasks: return
    results = simulate_and_poll(tasks, "Evolve", kb)
    final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
    for r in results:
        if r['sharpe'] > final_threshold and passes_risk_checks(r):
            if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                print(f"      ⚠️ [Evolve OOS淘汰] IS:{r['sharpe']:.2f}")
            else:
                store_funnel.append(r, base_threshold=final_threshold)
    kb.periodic_save()
    store_funnel.dedup_by_structure()


# ==========================================
# 7.5 系统化参数调优模式 (Tune) —— 遵循 BRAIN 小贴士方法论
# ==========================================
def run_tune_mode():
    """系统化参数调优模式 —— 遵循 BRAIN 小贴士16/6/14 的方法论

    调优优先级（按官方推荐的顺序）：
    Phase 1: 极值处理 → rank()包裹、截断调整 (小贴士14/6)
    Phase 2: 中性化阶梯 → 更细粒度中性化提升 Fitness (小贴士16)
    Phase 3: Decay校准 → 仅在换手率过高时适度增加 (小贴士6/16)
    Phase 4: 组合最佳 → Phase1最佳 + Phase2最佳 联合测试
    """
    if not os.path.exists(RESULTS_FILE):
        print("❌ 没有找到漏斗因子库"); return

    _restore_adaptive_from_checkpoint()
    kb = KnowledgeBase(KB_FILE)

    df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
    if len(df) == 0:
        print("❌ 漏斗为空，无可调优因子"); return

    # 筛选调优目标：Sharpe 还行但 Fitness 不好，或者换手率太高
    targets = df[
        ((df['sharpe'] > Config.TUNE_TARGET_MIN_SHARPE) &
         (df['fitness'] < Config.TUNE_TARGET_MAX_FITNESS)) |
        (df['turnover'] > Config.TUNE_TARGET_MAX_TURNOVER)
    ].head(Config.TUNE_TOP_N)

    if len(targets) == 0:
        # 回退：取漏斗中所有因子
        targets = df.head(Config.TUNE_TOP_N // 2)
        print(f"📌 未找到符合条件的调优目标（Sharpe>{Config.TUNE_TARGET_MIN_SHARPE} & "
              f"Fitness<{Config.TUNE_TARGET_MAX_FITNESS}），回退至 Top {len(targets)} 因子")

    print(f"\n{'='*55}\n🎯 [Tune] 系统化参数调优模式 (BRAIN方法论)\n{'='*55}")
    print(f"📊 调优目标: {len(targets)} 个因子")
    print(f"   筛选条件: Sharpe>{Config.TUNE_TARGET_MIN_SHARPE} | "
          f"Fitness<{Config.TUNE_TARGET_MAX_FITNESS} | "
          f"Turnover>{Config.TUNE_TARGET_MAX_TURNOVER}")
    print(f"   调优阶梯: ①极值处理 → ②中性化递进 → ③Decay校准 → ④组合测试")
    print(f"   理论依据: 小贴士16(中性化提升Fitness) + 小贴士14(截断≤0.1) + 小贴士6(避免滥用Decay)\n")

    tune_tested = set()
    tune_history_file = f"tune_history_{Config.DATASETID}.txt"
    if os.path.exists(tune_history_file):
        try:
            tune_tested = set(open(tune_history_file, 'r', encoding='utf-8').read().splitlines())
        except IOError:
            pass

    total_improvements = 0
    best_overall_improvement = 0

    for idx, (_, row) in enumerate(targets.iterrows()):
        expr = row['expression']
        base_sharpe = float(row['sharpe'])
        base_fitness = float(row['fitness'])
        base_turnover = float(row.get('turnover', 0.5))
        base_neut = row.get('neutralization', 'NONE')
        base_decay = int(row.get('decay', 0))
        base_delay = int(row.get('delay', 1))
        base_universe = row.get('universe', 'TOP3000')

        print(f"\n{'─'*50}")
        print(f"[{idx+1}/{len(targets)}] 🔧 {expr[:65]}...")
        print(f"    基准: Sharpe={base_sharpe:.3f} | Fit={base_fitness:.3f} | "
              f"TO={base_turnover:.3f} | N={base_neut} | D={base_decay}")

        tasks = []
        task_meta = []  # 记录每个任务的调优类别

        # ============================================
        # Phase 1: 极值处理 (小贴士14: 通过排名、截断削减极值)
        # ============================================
        phase1_count = 0

        # 1a. rank() 包裹 —— 小贴士6: 查看 rank(Alpha) 的表现
        rank_expr = f"rank({expr})"
        if rank_expr not in tune_tested:
            for trunc in Config.TRUNCATIONS:
                key = f"{rank_expr}|{base_universe}|{base_neut}|{base_decay}|{base_delay}|{trunc}"
                if key not in tune_tested:
                    tasks.append({
                        "expression": rank_expr, "universe": base_universe,
                        "neutralization": base_neut, "decay": base_decay,
                        "delay": base_delay, "truncation": trunc,
                        "track": "TUNE_P1_RANK",
                        "components": {"tune_phase": "1_rank", "truncation": trunc}
                    })
                    task_meta.append(f"P1:rank(α) trunc={trunc}")
                    phase1_count += 1

        # 1b. 不同截断值（保持原表达式）
        for trunc in Config.TRUNCATIONS:
            key = f"{expr}|{base_universe}|{base_neut}|{base_decay}|{base_delay}|{trunc}"
            if key not in tune_tested:
                tasks.append({
                    "expression": expr, "universe": base_universe,
                    "neutralization": base_neut, "decay": base_decay,
                    "delay": base_delay, "truncation": trunc,
                    "track": "TUNE_P1_TRUNC",
                    "components": {"tune_phase": "1_trunc", "truncation": trunc}
                })
                task_meta.append(f"P1:trunc={trunc}")
                phase1_count += 1

        if phase1_count > 0:
            print(f"  📐 Phase 1 极值处理: {phase1_count} 个测试 (rank包裹 + 截断{Config.TRUNCATIONS})")

        # ============================================
        # Phase 2: 中性化阶梯 (小贴士16: 更小分组→更高Sharpe和Fitness)
        # ============================================
        phase2_count = 0
        all_neuts = ["NONE", "MARKET", "SECTOR", "INDUSTRY", "SUBINDUSTRY"]
        try:
            current_neut_idx = all_neuts.index(base_neut)
        except ValueError:
            current_neut_idx = 0

        # 尝试所有更细粒度的中性化
        finer_neuts = all_neuts[current_neut_idx + 1:]
        # 也尝试 rank 包裹 + 更细中性化 的组合
        for neut in finer_neuts:
            # 2a. 原表达式 + 更细中性化
            key = f"{expr}|{base_universe}|{neut}|{base_decay}|{base_delay}|0.08"
            if key not in tune_tested:
                tasks.append({
                    "expression": expr, "universe": base_universe,
                    "neutralization": neut, "decay": base_decay,
                    "delay": base_delay, "truncation": 0.08,
                    "track": "TUNE_P2_NEUT",
                    "components": {"tune_phase": "2_neut", "neutralization": neut}
                })
                task_meta.append(f"P2:N={neut}")
                phase2_count += 1

            # 2b. rank() + 更细中性化 (Phase 1+2 组合)
            rank_expr = f"rank({expr})"
            key2 = f"{rank_expr}|{base_universe}|{neut}|{base_decay}|{base_delay}|0.08"
            if key2 not in tune_tested:
                tasks.append({
                    "expression": rank_expr, "universe": base_universe,
                    "neutralization": neut, "decay": base_decay,
                    "delay": base_delay, "truncation": 0.08,
                    "track": "TUNE_P2_RANKNEUT",
                    "components": {"tune_phase": "2_rank_neut", "neutralization": neut}
                })
                task_meta.append(f"P2:rank+N={neut}")
                phase2_count += 1

        if phase2_count > 0:
            print(f"  🎚️  Phase 2 中性化阶梯: {phase2_count} 个测试 "
                  f"({' → '.join(finer_neuts) if finer_neuts else '已是最细粒度'})")

        # ============================================
        # Phase 3: Decay校准 (小贴士6: 仅在换手率过高时适度增加)
        # ============================================
        phase3_count = 0
        if base_turnover > 0.30:
            # 只尝试比当前 decay 更大的值
            higher_decays = [d for d in Config.TUNE_DECAY_STEP if d > base_decay]
            for decay in higher_decays[:3]:
                key = f"{expr}|{base_universe}|{base_neut}|{decay}|{base_delay}|0.08"
                if key not in tune_tested:
                    tasks.append({
                        "expression": expr, "universe": base_universe,
                        "neutralization": base_neut, "decay": decay,
                        "delay": base_delay, "truncation": 0.08,
                        "track": "TUNE_P3_DECAY",
                        "components": {"tune_phase": "3_decay", "decay": decay}
                    })
                    task_meta.append(f"P3:D={decay} (TO={base_turnover:.2f})")
                    phase3_count += 1

            if phase3_count > 0:
                print(f"  ⏳ Phase 3 Decay校准: {phase3_count} 个测试 "
                      f"(当前D={base_decay}, TO={base_turnover:.2f}偏高)")
        else:
            print(f"  ✓ Decay跳过: 换手率 {base_turnover:.2f} 正常，无需校准")

        # ============================================
        # 限制测试总数
        # ============================================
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

        # ============================================
        # 执行模拟
        # ============================================
        print(f"  🚀 执行 {len(tasks)} 个调优测试...")
        results = simulate_and_poll(tasks, "Tune", kb)

        # 记录已测 —— 只记录成功返回的，失败的可重试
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

        # ============================================
        # 分析结果
        # ============================================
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
        best_p1 = None
        best_p2 = None

        for label, phase_results in [("P1极值", p1_results), ("P2中性化", p2_results),
                                       ("P3 Decay", p3_results)]:
            if not phase_results: continue
            best = max(phase_results, key=lambda r: r['sharpe'])
            delta_s = best['sharpe'] - base_sharpe
            delta_f = best['fitness'] - base_fitness
            flag = "✅" if delta_s > 0.01 else ("➖" if delta_s > -0.01 else "❌")
            print(f"  {flag} {label} 最佳: Sharpe={best['sharpe']:.3f} (Δ{delta_s:+.3f}) | "
                  f"Fit={best['fitness']:.3f} (Δ{delta_f:+.3f}) | "
                  f"N={best.get('neutralization','?')} D={best.get('decay','?')} "
                  f"Trunc={best.get('truncation', 0.08)}")

            if best['sharpe'] > best_sharpe:
                best_sharpe = best['sharpe']
                best_result = best

            if 'P1' in label: best_p1 = best
            if 'P2' in label: best_p2 = best

        # ============================================
        # Phase 4: 组合测试 —— P1最优表达式 × P2最优中性化 (小贴士16)
        # ============================================
        if best_p1 and best_p2:
            combo_expr = best_p1['expression']           # rank(expr) 或原表达式
            combo_neut = best_p2.get('neutralization')    # 最细粒度中性化
            combo_trunc = best_p1.get('truncation', 0.08)
            combo_key = f"{combo_expr}|{base_universe}|{combo_neut}|{base_decay}|{base_delay}|{combo_trunc}"

            if combo_key not in tune_tested and combo_neut != base_neut:
                combo_tasks = [{
                    "expression": combo_expr, "universe": base_universe,
                    "neutralization": combo_neut, "decay": base_decay,
                    "delay": base_delay, "truncation": combo_trunc,
                    "track": "TUNE_P4_COMBO",
                    "components": {"tune_phase": "4_combo",
                                  "neutralization": combo_neut,
                                  "truncation": combo_trunc}
                }]
                combo_results = simulate_and_poll(combo_tasks, "Tune_P4", kb)
                if combo_results:
                    for cr in combo_results:
                        if cr:
                            key = (f"{cr['expression']}|{cr['universe']}|"
                                   f"{cr['neutralization']}|{cr['decay']}|"
                                   f"{cr['delay']}|{cr.get('truncation', 0.08)}")
                            tune_tested.add(key)
                            with open(tune_history_file, 'a', encoding='utf-8') as f:
                                f.write(key + '\n')
                            if passes_risk_checks(cr):
                                valid_results.append(cr)
                                delta = cr['sharpe'] - base_sharpe
                                flag = "✅" if delta > 0.01 else "➖"
                                print(f"  {flag} P4组合 最佳: Sharpe={cr['sharpe']:.3f} "
                                      f"(Δ{delta:+.3f}) | Fit={cr['fitness']:.3f} | "
                                      f"N={combo_neut} Trunc={combo_trunc}")
                                best_sharpe = max(best_sharpe, cr['sharpe'])

        # 尝试写入漏斗
        final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
        improved_count = 0
        for r in sorted(valid_results, key=lambda x: x['sharpe'], reverse=True):
            if r['sharpe'] > final_threshold and r['sharpe'] > base_sharpe * 1.02:
                if store_funnel.append(r, base_threshold=final_threshold):
                    improved_count += 1
                    delta = r['sharpe'] - base_sharpe
                    print(f"  🏆 入漏斗: Sharpe={r['sharpe']:.3f} (↑{delta:+.3f}) | "
                          f"{r.get('track','')} | N={r.get('neutralization','?')}")

        if improved_count > 0:
            total_improvements += improved_count
            best_delta = max(
                (r['sharpe'] - base_sharpe for r in valid_results
                 if r['sharpe'] > final_threshold and r['sharpe'] > base_sharpe * 1.02),
                default=0
            )
            best_overall_improvement = max(best_overall_improvement, best_delta)

        # 定期保存
        if (idx + 1) % 5 == 0:
            kb.periodic_save()
            store_funnel.dedup_by_structure()
            print(f"  💾 已保存进度 ({idx+1}/{len(targets)})")

        time.sleep(3)

    # ============================================
    # 最终报告
    # ============================================
    print(f"\n{'='*55}")
    print(f"📊 Tune 调优最终报告")
    print(f"{'='*55}")
    print(f"🔍 扫描因子: {len(targets)}")
    print(f"🏆 入漏斗改善: {total_improvements} 个")
    print(f"📈 最佳改善幅度: +{best_overall_improvement:.3f} Sharpe")
    if os.path.exists(RESULTS_FILE):
        df = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
        print(f"📦 漏斗当前库存: {len(df)} 个因子")
    kb.periodic_save()
    store_funnel.dedup_by_structure()
    print(f"{'='*55}\n")


# ==========================================
# 7.6 四段式完整流水线 —— 静态检查 → IS扫参 → OOS验证 → 归因持久化
# ==========================================
def run_pipeline_mode():
    """四段式全自主流水线 —— 无需人工干预，自动串联全部五种模式

    每轮执行节奏：
      Phase A: Generate (N 代)       — 每次必跑
      Phase B: Sweep (Top 种子扫参)  — 每次必跑
      Phase C: Tune   (漏斗调优)     — 每 3 轮
      Phase D: Mutate (字段替换变异) — 每 5 轮
      Phase E: Evolve (结构壳进化)   — 每 5 轮
      → 循环

    Stage 1: 静态检查（本地，零API消耗）—— 已在 _simulate_single 中集成
    Stage 2: IS 快速筛选 (generate/sweep)
    Stage 3: OOS 直读验证（已集成在 quick_oos_check 中）
    Stage 4: 归因分析 + SQLite 持久化（已集成在 ResultStore.append 中）
    """
    # _shutdown_event is module-level, no global declaration needed
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    start_time = time.time()
    all_fields = get_fields()
    if not all_fields:
        print("❌ 未获取到任何字段，请检查网络连接和 API 登录状态")
        return

    # 过滤黑名单字段
    blacklisted_fields = [f for f in all_fields if _is_field_blacklisted(f)]
    if blacklisted_fields:
        all_fields = [f for f in all_fields if not _is_field_blacklisted(f)]
        print(f"🚫 已过滤 {len(blacklisted_fields)} 个黑名单字段，剩余 {len(all_fields)} 个可用字段")

    kb = KnowledgeBase(KB_FILE)
    ckp = Checkpoint(CHECKPOINT_FILE)
    field_selector = SmartFieldSelector(kb, all_fields)
    db = get_db()

    # ── AI 自主性组件初始化 ──
    feedback_collector = FeedbackCollector()
    llm_agent = LLMAgent()
    llm_agent.set_feedback_collector(feedback_collector)
    ai_advisor = AIAdvisor(llm_agent, feedback_collector)
    ai_strategist = AIStrategist(llm_agent, feedback_collector, adaptive)
    # 注入到 _run_generate_iteration 供 Generate 阶段使用
    _run_generate_iteration._llm_agent = llm_agent
    _run_generate_iteration._feedback_collector = feedback_collector

    tested = set()
    if os.path.exists(HISTORY_FILE):
        try:
            tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
        except Exception:
            tested = set()

    gen = ckp.data.get("gen", 0) + 1
    consecutive_empty = 0

    # 流水线参数
    PIPELINE_GENERATIONS = int(sys.argv[2]) if len(sys.argv) > 2 else 15   # 每轮 generate 代数
    PIPELINE_SWEEP_TOP = int(sys.argv[3]) if len(sys.argv) > 3 else 20     # sweep 种子数
    PIPELINE_ROUNDS = int(sys.argv[4]) if len(sys.argv) > 4 else 0         # 总轮数（0=无限）

    round_num = 1
    print(f"\n{'='*60}")
    print(f"🚀 四段式全自主流水线启动")
    print(f"{'='*60}")
    print(f"  Stage 1: 静态检查 — 括号/未来函数/字段名验证（零API消耗）")
    print(f"  Stage 2: IS模拟 — 每轮 {PIPELINE_GENERATIONS} 代 generate + Top{PIPELINE_SWEEP_TOP} sweep")
    print(f"  Stage 3: OOS直读 — Sharpe+Fitness 双重衰减检查")
    print(f"  Stage 4: 归因持久化 — SQLite ({DB_FILE})")
    print(f"  每轮必跑: Generate + Sweep")
    print(f"  每3轮附加: Tune (参数调优)")
    print(f"  每5轮附加: Mutate (字段变异) + Evolve (结构进化)")
    print(f"  总轮数: {'无限' if PIPELINE_ROUNDS == 0 else PIPELINE_ROUNDS}")
    print(f"  数据库现有: {db.count()} 条记录")
    print(f"{'='*60}\n")

    while True:
        if _shutdown_event.is_set():
            print("🛑 退出流水线 — 保存所有状态...")
            _save_all(kb, ckp, gen, len(tested))
            break

        if PIPELINE_ROUNDS > 0 and round_num > PIPELINE_ROUNDS:
            print(f"✅ 已完成 {PIPELINE_ROUNDS} 轮流水线，正常退出")
            break

        print(f"\n{'#'*55}")
        print(f"# 流水线 第 {round_num} 轮")
        print(f"{'#'*55}")

        # ── AI 策略决策 ──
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

        # ── Phase A: Generate（Stage 1+2 前半） ──
        print(f"\n📌 Phase A: Generate ({PIPELINE_GENERATIONS} 代)")
        phase_a_start = time.time()
        round_funnel_writes = 0

        for g in range(PIPELINE_GENERATIONS):
            if _shutdown_event.is_set():
                break

            print(f"\n{'─'*40}\n🧬 [Pipeline Gen] 世代 {gen} | 已测: {len(tested)} 条\n{'─'*40}")

            iter_result = _run_generate_iteration(gen, tested, kb, field_selector,
                                                  consecutive_empty, include_s4_flip=False)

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

        # ── Phase B: Sweep（Stage 2 后半 —— 参数扫描） ──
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

                        for r in sweep_results:
                            if r and "combo_key" in r:
                                with open(SWEEP_HISTORY_FILE, 'a', encoding='utf-8') as f:
                                    f.write(r['combo_key'] + '\n')
                                sweep_tested.add(r['combo_key'])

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

        # ── Phase C: Tune（每 3 轮执行一次，参数调优） ──
        if round_num % 3 == 0 and os.path.exists(RESULTS_FILE):
            print(f"\n📌 Phase C: Tune (漏斗候选参数调优)")
            phase_c_start = time.time()
            tune_writes = 0
            try:
                df_funnel = pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8')
                if len(df_funnel) > 0:
                    tune_targets = df_funnel[
                        ((df_funnel['sharpe'] > Config.TUNE_TARGET_MIN_SHARPE) &
                         (df_funnel['fitness'] < Config.TUNE_TARGET_MAX_FITNESS)) |
                        (df_funnel['turnover'] > Config.TUNE_TARGET_MAX_TURNOVER)
                    ].head(Config.TUNE_TOP_N)
                    if len(tune_targets) == 0:
                        tune_targets = df_funnel.head(Config.TUNE_TOP_N // 2)

                    tune_history_file = f"tune_history_{Config.DATASETID}.txt"
                    tune_tested_set = set()
                    if os.path.exists(tune_history_file):
                        try:
                            tune_tested_set = set(open(tune_history_file, 'r', encoding='utf-8').read().splitlines())
                        except IOError:
                            pass

                    for _, row in tune_targets.iterrows():
                        if _shutdown_event.is_set(): break
                        expr = row['expression']
                        base_sharpe = float(row['sharpe'])
                        base_neut = row.get('neutralization', 'NONE')
                        base_decay = int(row.get('decay', 0))
                        base_delay = int(row.get('delay', 1))
                        base_universe = row.get('universe', 'TOP3000')

                        # AI 诊断：分析因子问题
                        if llm_agent.enabled:
                            metrics = {
                                "sharpe": base_sharpe,
                                "fitness": float(row.get('fitness', 0)),
                                "turnover": float(row.get('turnover', 0)),
                                "margin": float(row.get('margin', 0)),
                                "neutralization": base_neut,
                                "decay": base_decay,
                            }
                            diagnosis = ai_advisor.diagnose_low_quality(expr, metrics)
                            if diagnosis and diagnosis != "AI 诊断不可用":
                                print(f"  🩺 AI 诊断: {diagnosis[:80]}...")

                        tune_tasks = []
                        # 中性化阶梯
                        all_neuts = ["NONE", "MARKET", "SECTOR", "INDUSTRY", "SUBINDUSTRY"]
                        try:
                            cur_idx = all_neuts.index(base_neut)
                        except ValueError:
                            cur_idx = 0
                        for neut in all_neuts[cur_idx + 1:]:
                            key = f"{expr}|{base_universe}|{neut}|{base_decay}|{base_delay}|0.08"
                            if key not in tune_tested_set:
                                tune_tasks.append({
                                    "expression": expr, "universe": base_universe,
                                    "neutralization": neut, "decay": base_decay,
                                    "delay": base_delay, "truncation": 0.08,
                                    "track": "PIPE_TUNE",
                                    "components": {"tune_phase": "pipeline_tune"}
                                })

                        # rank 包裹
                        rank_expr = f"rank({expr})"
                        for trunc in Config.TRUNCATIONS:
                            key = f"{rank_expr}|{base_universe}|{base_neut}|{base_decay}|{base_delay}|{trunc}"
                            if key not in tune_tested_set:
                                tune_tasks.append({
                                    "expression": rank_expr, "universe": base_universe,
                                    "neutralization": base_neut, "decay": base_decay,
                                    "delay": base_delay, "truncation": trunc,
                                    "track": "PIPE_TUNE",
                                    "components": {"tune_phase": "pipeline_tune"}
                                })

                        if not tune_tasks: continue

                        tune_results = simulate_and_poll(tune_tasks[:Config.TUNE_MAX_TESTS_PER_ALPHA], "PipeTune", kb)
                        for r in tune_results:
                            if r:
                                key = (f"{r['expression']}|{r['universe']}|{r['neutralization']}|"
                                       f"{r['decay']}|{r['delay']}|{r.get('truncation', 0.08)}")
                                tune_tested_set.add(key)
                                with open(tune_history_file, 'a', encoding='utf-8') as f: f.write(key + '\n')

                        final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
                        for r in sorted([x for x in tune_results if x and passes_risk_checks(x)],
                                        key=lambda x: x['sharpe'], reverse=True):
                            if r['sharpe'] > final_threshold and r['sharpe'] > base_sharpe * 1.02:
                                if Config.OOS_CHECK_ENABLED and not quick_oos_check(r['alpha_id'], r['sharpe'], r):
                                    print(f"      ⚠️ [Tune OOS淘汰] IS:{r['sharpe']:.2f}")
                                elif store_funnel.append(r, base_threshold=final_threshold):
                                    tune_writes += 1
                                    print(f"  🏆 Tune改善: Sharpe={r['sharpe']:.3f} (↑{r['sharpe']-base_sharpe:+.3f})")

                        time.sleep(2)

                phase_c_elapsed = time.time() - phase_c_start
                print(f"  ⏱️  Phase C 完成: {phase_c_elapsed:.0f}s | Tune入漏斗: {tune_writes} 个")
            except Exception as e:
                print(f"  ⚠️ Phase C tune 异常: {e}")

        # ── Phase D: Mutate（每 5 轮执行一次，字段替换变异） ──
        if round_num % 5 == 0 and os.path.exists(SEED_FILE):
            print(f"\n📌 Phase D: Mutate (种子字段替换变异)")
            phase_d_start = time.time()
            mutate_writes = 0
            try:
                seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8').head(30)
                mutate_tasks = []
                for _, row in seeds.iterrows():
                    if _shutdown_event.is_set(): break
                    try:
                        comp = (ast.literal_eval(row['components']) if isinstance(row['components'], str)
                                else row['components'])
                    except (ValueError, SyntaxError): continue
                    orig_f1, tpl = comp.get('field1'), comp.get('template')
                    if not all([orig_f1, tpl]): continue
                    cat1, subcat1 = categorize_field(orig_f1)
                    same_subcat = [f for f in fields_subgrouped.get(subcat1, []) if f != orig_f1][:6]
                    cross_subcat = [f for f in fields_grouped.get(cat1, [])
                                    if f not in fields_subgrouped.get(subcat1, []) and f != orig_f1][:4]
                    alternatives = list(set(same_subcat + cross_subcat))
                    for alt_f1 in alternatives[:10]:
                        fmt = {"field1": alt_f1, "field2": comp.get('field2'),
                               "day": comp.get('day', '20'), "ts_op": comp.get('ts_op'), "cs_op": "rank"}
                        if '{threshold}' in tpl:
                            fmt["threshold"] = random.choice(OPERATORS["thresholds"])
                        new_expr = safe_format(tpl, **fmt)
                        if new_expr and new_expr not in tested:
                            tested.add(new_expr)
                            _append_history(new_expr)
                            mutate_tasks.append({
                                "expression": new_expr, "universe": row.get('universe', 'TOP3000'),
                                "decay": int(row.get('decay', 10)), "delay": int(row.get('delay', 1)),
                                "neutralization": row.get('neutralization', 'INDUSTRY'),
                                "track": "PIPE_MUTATE",
                                "components": {**comp, "field1": alt_f1, "cs_op": "rank"}
                            })

                if mutate_tasks:
                    print(f"  🧬 {len(mutate_tasks)} 个变异候选")
                    mutate_results = simulate_and_poll(mutate_tasks, "PipeMutate", kb)
                    final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
                    for r in mutate_results:
                        if r['sharpe'] > final_threshold and passes_risk_checks(r):
                            if store_funnel.append(r, base_threshold=final_threshold):
                                mutate_writes += 1
                                print(f"  🏆 变异斩获: Sharpe={r['sharpe']:.3f}")

                phase_d_elapsed = time.time() - phase_d_start
                print(f"  ⏱️  Phase D 完成: {phase_d_elapsed:.0f}s | 变异入漏斗: {mutate_writes} 个")
            except Exception as e:
                print(f"  ⚠️ Phase D mutate 异常: {e}")

        # ── Phase E: Evolve（每 5 轮执行一次，结构壳进化） ──
        if round_num % 5 == 0 and os.path.exists(SEED_FILE):
            print(f"\n📌 Phase E: Evolve (种子结构进化)")
            phase_e_start = time.time()
            evolve_writes = 0
            try:
                seeds = pd.read_csv(SEED_FILE, on_bad_lines='skip', engine='python', encoding='utf-8').sort_values('sharpe', ascending=False).head(15)
                evolve_tasks = []
                for _, row in seeds.iterrows():
                    if _shutdown_event.is_set(): break
                    base_expr = row['expression']
                    # 单层包装
                    for wrapper in EVOLUTION_WRAPPERS[:10]:
                        new_expr = safe_format(wrapper, expr=base_expr)
                        if new_expr and new_expr not in tested:
                            tested.add(new_expr)
                            _append_history(new_expr)
                            evolve_tasks.append({
                                "expression": new_expr, "universe": row.get('universe', 'TOP1000'),
                                "decay": int(row.get('decay', 20)), "delay": int(row.get('delay', 1)),
                                "neutralization": row.get('neutralization', 'SUBINDUSTRY'),
                                "track": "PIPE_EVOLVE",
                                "components": {"template": wrapper}
                            })

                if evolve_tasks:
                    print(f"  🌌 {len(evolve_tasks)} 个进化候选")
                    evolve_results = simulate_and_poll(evolve_tasks, "PipeEvolve", kb)
                    final_threshold = adaptive.current_final if Config.ADAPTIVE_THRESHOLD else Config.SHARPE_FINAL
                    for r in evolve_results:
                        if r['sharpe'] > final_threshold and passes_risk_checks(r):
                            if store_funnel.append(r, base_threshold=final_threshold):
                                evolve_writes += 1
                                print(f"  🏆 进化斩获: Sharpe={r['sharpe']:.3f}")

                phase_e_elapsed = time.time() - phase_e_start
                print(f"  ⏱️  Phase E 完成: {phase_e_elapsed:.0f}s | 进化入漏斗: {evolve_writes} 个")
            except Exception as e:
                print(f"  ⚠️ Phase E evolve 异常: {e}")

        # ── 轮次报告 ──
        if gen % 5 == 0:
            store_funnel.dedup_by_structure()

        db_count = db.count()
        elapsed = time.time() - start_time
        print(f"\n{'─'*50}")
        print(f"📊 第 {round_num} 轮完成 | 总耗时: {elapsed/60:.0f}min | "
              f"世代: {gen} | 漏斗CSV: {'?' if not os.path.exists(RESULTS_FILE) else len(pd.read_csv(RESULTS_FILE, on_bad_lines='skip', engine='python', encoding='utf-8'))} | "
              f"DB记录: {db_count}")
        print(f"{'─'*50}")

        # ── AI 自省（每 3 轮执行一次） ──
        if llm_agent.enabled and round_num % 3 == 0:
            round_results = {
                "round": round_num,
                "generate_writes": round_funnel_writes,
                "total_tested": len(tested),
            }
            reflection = ai_strategist.reflect_and_adjust(round_results)
            if reflection.get("adjustments"):
                print(f"  🧠 AI 自省建议:")
                for adj in reflection["adjustments"]:
                    print(f"    - {adj.get('param', '?')}: {adj.get('old', '?')} → {adj.get('new', '?')}")
                    print(f"      原因: {adj.get('reason', '')}")

            # 打印反馈统计
            fb_stats = feedback_collector.stats
            print(f"  📈 反馈统计: 代数={fb_stats['generations']}, "
                  f"成功模式={fb_stats['success_patterns']}, "
                  f"字段追踪={fb_stats['fields_tracked']}")

        # ── 每轮末尾：重试 PENDING OOS 队列 ──
        pending = _load_pending_oos()
        if pending and round_num % 2 == 0:  # 每 2 轮重试一次
            print(f"\n📌 OOS 补验: 队列 {len(pending)} 条待重试")
            retry_pending_oos()

        round_num += 1
        time.sleep(5)

    # 最终报告
    _print_summary(start_time, gen, len(tested))
    # 最终清空 OOS 队列
    final_pending = _load_pending_oos()
    if final_pending:
        print(f"\n📌 最终 OOS 补验: 队列 {len(final_pending)} 条")
        retry_pending_oos()
    # 数据库统计
    print(f"\n📦 数据库统计 (Stage 4):")
    print(f"   总记录: {db.count()}")
    try:
        field_stats = db.get_field_pair_stats()
        if field_stats:
            print(f"   Top 3 字段对:")
            for fs in field_stats[:3]:
                print(f"      {fs['field1']} × {fs['field2']}: {fs['cnt']}个, "
                      f"均值Sharpe={fs['avg_sharpe']:.2f}, 最佳={fs['max_sharpe']:.2f}")
    except Exception:
        pass

    # AI 策略报告
    if llm_agent.enabled:
        print(f"\n🧠 AI 策略报告:")
        strategy_report = ai_strategist.generate_strategy_report()
        print(strategy_report)
        print(f"\n📊 AI 反馈统计:")
        fb_stats = feedback_collector.stats
        print(f"   追踪代数: {fb_stats['generations']}")
        print(f"   成功模式: {fb_stats['success_patterns']}")
        print(f"   失败模式: {fb_stats['failure_patterns']}")
        print(f"   字段追踪: {fb_stats['fields_tracked']}")
        print(f"   模板追踪: {fb_stats['templates_tracked']}")
        print(f"\n{llm_agent.stats}")


# ==========================================
# 8. 策略模式引擎调度
# ==========================================


class EngineContext:
    """引擎上下文 —— 持有所有模式的共享资源（依赖注入容器）

    设计意图：
      - 将全局状态集中管理，消除隐式依赖
      - 新增模式只需注入 Context，无需访问全局变量
      - 测试时可替换 Context 中的任意组件

    TODO: 当前仍有大量模块级全局状态（sess, fields_meta, fields_grouped,
          _db_instance, _write_queue, store_funnel, store_seeds, adaptive 等）
          未纳入 EngineContext。未来重构应将这些状态迁移到 Context 中，
          由各模式通过 ctx.xxx 访问，彻底消除隐式全局依赖。
    """

    def __init__(self):
        self.kb: KnowledgeBase = None
        self.ckp: Checkpoint = None
        self.all_fields: list = None
        self.field_selector: SmartFieldSelector = None
        self.db: AlphaDatabase = None
        self.tested: set = None
        self.gen: int = 1
        self.start_time: float = None

    def initialize(self):
        """首次运行时的初始化"""
        self.start_time = time.time()
        self.all_fields = get_fields()

        # 过滤黑名单字段
        blacklisted_fields = [f for f in self.all_fields if _is_field_blacklisted(f)]
        if blacklisted_fields:
            self.all_fields = [f for f in self.all_fields if not _is_field_blacklisted(f)]
            print(f"🚫 已过滤 {len(blacklisted_fields)} 个黑名单字段，剩余 {len(self.all_fields)} 个可用字段")

        self.kb = KnowledgeBase(KB_FILE)
        self.ckp = Checkpoint(CHECKPOINT_FILE)
        self.field_selector = SmartFieldSelector(self.kb, self.all_fields)
        self.db = get_db()

        self.tested = set()
        if os.path.exists(HISTORY_FILE):
            try:
                self.tested = set(open(HISTORY_FILE, 'r', encoding='utf-8').read().splitlines())
            except Exception:
                self.tested = set()

        self.gen = self.ckp.data.get("gen", 0) + 1
        _restore_adaptive_from_checkpoint()
        return self


class IEngineMode(ABC):
    """引擎模式接口（策略模式）

    所有运行模式必须实现此接口。
    新增模式只需:
      1. 继承 IEngineMode
      2. 实现 execute()
      3. 在 ModeDispatcher 中注册
    """

    def __init__(self, ctx: EngineContext):
        self.ctx = ctx

    @abstractmethod
    def execute(self) -> None:
        """执行该模式的全部逻辑"""
        ...

    @property
    def name(self) -> str:
        return self.__class__.__name__


class GenerateMode(IEngineMode):
    """策略: 主搜索模式"""

    def execute(self):
        run_generate_mode()


class SweepMode(IEngineMode):
    """策略: 参数扫荡模式"""

    def execute(self):
        run_sweep_mode()


class MutateMode(IEngineMode):
    """策略: 字段变异模式"""

    def execute(self):
        run_mutate_mode()


class EvolveMode(IEngineMode):
    """策略: 结构进化模式"""

    def execute(self):
        run_evolve_mode()


class TuneMode(IEngineMode):
    """策略: 参数调优模式"""

    def execute(self):
        run_tune_mode()


class PipelineMode(IEngineMode):
    """策略: 全自主流水线模式"""

    def execute(self):
        run_pipeline_mode()


class RetryOosMode(IEngineMode):
    """策略: OOS 重试模式"""

    def execute(self):
        retry_pending_oos()


class MigrateMode(IEngineMode):
    """策略: 数据迁移模式"""

    def execute(self):
        migrate_csv_to_db()


class ModeDispatcher:
    """策略分发器 —— 根据命令行参数选择并执行对应的策略

    用法:
      dispatcher = ModeDispatcher()
      dispatcher.dispatch('generate')
    """

    # 注册表：模式名 → 策略类
    REGISTRY = {
        'generate': GenerateMode,
        'sweep': SweepMode,
        'mutate': MutateMode,
        'evolve': EvolveMode,
        'tune': TuneMode,
        'pipeline': PipelineMode,
        'retry_oos': RetryOosMode,
        'migrate': MigrateMode,
    }

    @classmethod
    def list_modes(cls) -> list:
        return sorted(cls.REGISTRY.keys())

    def dispatch(self, mode_name: str) -> None:
        """根据模式名分派执行"""
        mode_cls = self.REGISTRY.get(mode_name)
        if mode_cls is None:
            print(f"❌ 未知模式: {mode_name}")
            print(f"   可用模式: {', '.join(self.list_modes())}")
            sys.exit(1)

        # 创建上下文并注入
        ctx = EngineContext().initialize()

        # 实例化策略
        strategy = mode_cls(ctx)

        print(f"\n🎯 执行策略: {strategy.name} (模式: {mode_name})")
        strategy.execute()


# ==========================================
# 9. 入口
# ==========================================
_MAX_RETRIES = 50
_RETRY_DELAY = 30  # 秒


def _cleanup():
    """清理资源：去重 CSV、关闭写入队列、保存模拟缓存"""
    try:
        _save_sim_cache()
    except Exception:
        pass
    try:
        _save_field_blacklist()
    except Exception:
        pass
    try:
        store_funnel.dedup_by_structure()
    except Exception:
        pass
    try:
        if _write_queue is not None:
            _write_queue.stop(drain=True)
    except Exception:
        pass
    try:
        _export_unique_expressions()
    except Exception:
        pass


def _export_unique_expressions():
    """导出所有唯一表达式到单独文件，避免重复测试"""
    if not os.path.exists(DB_FILE):
        return
    try:
        conn = sqlite3.connect(DB_FILE, timeout=60, check_same_thread=False)
        df = pd.read_sql_query('''
            SELECT expression,
                   MAX(is_sharpe) as best_sharpe,
                   MAX(is_fitness) as best_fitness,
                   MAX(is_turnover) as best_turnover,
                   MAX(is_margin) as best_margin,
                   COUNT(*) as param_count,
                   GROUP_CONCAT(DISTINCT universe) as universes,
                   GROUP_CONCAT(DISTINCT neutralization) as neutralizations,
                   GROUP_CONCAT(DISTINCT decay) as decays,
                   GROUP_CONCAT(DISTINCT delay) as delays
            FROM alphas
            GROUP BY expression
            ORDER BY best_sharpe DESC
        ''', conn)
        conn.close()
        output_path = f"tested_expressions_{Config.DATASETID}.csv"
        df.to_csv(output_path, index=False)
        print(f"📝 已导出 {len(df)} 个唯一表达式到: {output_path}")
    except Exception as e:
        print(f"⚠️ 导出唯一表达式失败: {e}")


if __name__ == "__main__":
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else "generate"
    _load_sim_cache()  # 启动时加载模拟结果缓存
    _load_field_blacklist()  # 启动时加载字段黑名单

    for _attempt in range(1, _MAX_RETRIES + 1):
        try:
            if not auto_login():
                sys.exit(1)

            dispatcher = ModeDispatcher()
            dispatcher.dispatch(mode)
            # 正常结束（不应到达，pipeline 模式是无限循环）
            break

        except KeyboardInterrupt:
            print("\n🛑 用户中断")
            break

        except Exception as e:
            print(f"\n💥 未捕获的异常 (第 {_attempt} 次): {e}")
            traceback.print_exc()

            _cleanup()
            # 重置写入队列，下次重新创建
            _write_queue = None

            if _attempt >= _MAX_RETRIES:
                print(f"\n❌ 已达最大重试次数 ({_MAX_RETRIES})，退出")
                break

            print(f"\n🔄 {_RETRY_DELAY}s 后自动重启 (第 {_attempt + 1}/{_MAX_RETRIES} 次)...")
            time.sleep(_RETRY_DELAY)

    _cleanup()
    print("👋 结束")

