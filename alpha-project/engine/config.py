"""
全局配置模块 —— 集中管理所有可调参数和魔法数字。

所有硬编码的数字、阈值、超时值都应在此定义，便于统一调优。
"""
from __future__ import annotations

import os
import logging


class Config:
    """全局配置 —— 自适应阈值 + 扩展参数空间"""

    # ── WorldQuant Brain 账号 ──
    WQ_EMAIL: str = os.environ.get("WQ_EMAIL", "")
    WQ_PASSWORD: str = os.environ.get("WQ_PASSWORD", "")
    DATASETID: str = "analyst4"

    # ── 批处理 ──
    BATCH_SIZE: int = 3

    # ── Sharpe 阶梯阈值 ──
    SHARPE_S1_PASS: float = 0.06       # analyst4 截面信号偏弱，放低门槛给 Tune 留素材
    SHARPE_S2_PASS: float = 0.50
    SHARPE_FISSION: float = -0.8
    SHARPE_FINAL: float = 0.85
    MAX_S1_ATTEMPTS: int = 1200
    MAX_CONSECUTIVE_EMPTY: int = 8     # 容忍更多空代

    # ── 风控门控 ──
    MAX_TURNOVER: float = 0.5
    MIN_MARGIN: float = 0.0001
    MIN_FITNESS: float = 0.1

    # ── Universe / Neutralization 空间 ──
    UNIVERSES: list[str] = ["TOP200", "TOP500", "TOP1000", "TOP3000"]
    NEUTRALIZATIONS: list[str] = ["SUBINDUSTRY", "INDUSTRY", "SECTOR", "MARKET", "NONE"]
    SWEEP_UNIVERSES: list[str] = ["TOP500", "TOP1000", "TOP3000"]
    SWEEP_NEUTS: list[str] = ["SUBINDUSTRY", "INDUSTRY", "SECTOR"]
    SWEEP_DECAYS: list[int] = [10, 20, 50, 80]
    DECAYS_S1: list[int] = [4, 10, 20]
    DECAYS_S2_S3: list[int] = [10, 20, 50, 80]
    DELAYS: list[int] = [0, 1]

    # ── OOS 验证 ──
    OOS_CHECK_ENABLED: bool = True
    OOS_SAMPLE_YEARS: int = 2
    OOS_STRICT_MODE: bool = True
    OOS_MAX_RETRY_ATTEMPTS: int = 10
    OOS_SHARPE_DECAY_TOLERANCE: float = 0.3
    OOS_FITNESS_DECAY_TOLERANCE: float = 0.5

    # ── 自适应阈值系统 ──
    ADAPTIVE_THRESHOLD: bool = True
    TARGET_DISCOVERY_RATE: float = 0.05
    THRESHOLD_ADJUST_STEP: float = 0.02
    THRESHOLD_ADJUST_INTERVAL: int = 10
    SHARPE_FINAL_MIN: float = 0.70
    SHARPE_FINAL_MAX: float = 1.10

    # ── 相关性多样性 ──
    CORR_DIVERSITY_WEIGHT: float = 0.3
    MAX_SAME_STRUCTURE: int = 5

    # ── 多周期参数 ──
    MULTI_HORIZON_ENABLED: bool = True
    HORIZON_PAIRS: list[tuple[int, int]] = [(10, 20), (20, 60), (60, 120), (10, 120)]

    # ── 截断值 (BRAIN 小贴士14: Truncation <= 0.1) ──
    TRUNCATIONS: list[float] = [0.05, 0.08, 0.10]
    DEFAULT_TRUNCATION: float = 0.08

    # ── Tune 模式参数 ──
    TUNE_TARGET_MIN_SHARPE: float = 0.50
    TUNE_TARGET_MAX_FITNESS: float = 0.60
    TUNE_TARGET_MAX_TURNOVER: float = 0.60
    TUNE_MAX_TESTS_PER_ALPHA: int = 25
    TUNE_TOP_N: int = 50
    TUNE_DECAY_STEP: list[int] = [4, 10, 20]
    TUNE_NEUT_LADDER: list[str] = ["INDUSTRY", "SUBINDUSTRY", "SECTOR"]

    # ── LLM 配置 ──
    LLM_API_KEY: str = os.environ.get("LLM_API_KEY", "")
    LLM_API_URL: str = os.environ.get("LLM_API_URL", "https://token-plan-cn.xiaomimimo.com/anthropic")
    LLM_MODEL: str = os.environ.get("LLM_MODEL", "mimo-v2.5-pro")
    LLM_ENABLED: bool = os.environ.get("LLM_ENABLED", "true").lower() == "true"
    LLM_BATCH_SIZE: int = int(os.environ.get("LLM_BATCH_SIZE", "15"))
    LLM_FEEDBACK_ROUNDS: int = int(os.environ.get("LLM_FEEDBACK_ROUNDS", "5"))
    LLM_CONVERSATION_MEMORY: int = int(os.environ.get("LLM_CONVERSATION_MEMORY", "3"))
    LLM_API_MAX_RETRIES: int = 3
    LLM_BLACKLIST_EXAMPLES_N: int = 15
    LLM_CORRECTION_MAX_EXPRS: int = 10

    # ── API 通用 ──
    API_DEFAULT_RETRY_WAIT: int = 10       # 429 默认等待秒数
    API_ERROR_WAIT: int = 3                # 非 429 错误等待秒数
    API_TIMEOUT_WAIT: int = 5              # 超时等待秒数
    LOGIN_SUCCESS_CODES: list[int] = [200, 201]

    # ── 模拟引擎 ──
    SIM_MAX_POLL_ITERATIONS: int = 250
    SIM_POLL_INTERVAL: int = 2
    SIM_MAX_RETRIES: int = 3
    SEED_SHARPE_THRESHOLD: float = 0.60

    # ── 复合评分系统 ──
    COMPOSITE_SCORING_ENABLED: bool = True
    SCORE_WEIGHT_SHARPE: float = 0.50
    SCORE_WEIGHT_FITNESS: float = 0.20
    SCORE_WEIGHT_TURNOVER: float = 0.15
    SCORE_WEIGHT_SUBUNIV: float = 0.10
    SCORE_WEIGHT_SELFCORR: float = 0.05
    COMPOSITE_SHARPE_HARD_MIN: float = 0.0
    COMPOSITE_FITNESS_HARD_MIN: float = 0.05
    COMPOSITE_TURNOVER_HARD_MAX: float = 0.8
    DELAY0_SHARPE_TARGET: float = 2.0
    DELAY0_FITNESS_TARGET: float = 1.3
    DELAY1_SHARPE_TARGET: float = 1.25
    DELAY1_FITNESS_TARGET: float = 1.0
    TURNOVER_SCORE_MIN: float = 0.05
    TURNOVER_SCORE_RANGE: float = 0.55
    SUBUNIV_SCORE_TARGET: float = 0.3
    SELFCORR_ZERO_THRESHOLD: float = 0.3
    GRADE_THRESHOLDS: dict[str, float] = None  # 延迟到 __init_subclass__ 或模块级

    # ── 预模拟过滤器 ──
    PRESIM_FILTER_ENABLED: bool = True
    PRESIM_MAX_DEPTH: int = 6
    PRESIM_MIN_FIELD_DIVERSITY: bool = True
    PRESIM_TRAP_CHECK: bool = True
    PRESIM_BLACKLIST_CHECK: bool = True

    # ── 缓存配置 ──
    SIM_CACHE_FLUSH_INTERVAL: int = 50
    BLACKLIST_SAVE_INTERVAL: int = 10
    FINGERPRINT_CACHE_MAX_SIZE: int = 150_000
    FINGERPRINT_CACHE_EVICT_TO: int = 75_000

    # ── 知识库配置 ──
    UCB_SOFTMAX_TEMPERATURE: float = 0.25
    KB_EMA_ALPHA_NUMERATOR: float = 0.7
    KB_EMA_ALPHA_MIN: float = 0.03
    KB_RECENT_SCORES_WINDOW: int = 20
    NEGATIVE_KB_MAX_ENTRIES: int = 200

    # ── 解析器配置 ──
    PARSER_MAX_NEST_DEPTH: int = 8
    PREPROCESS_MAX_FIX_ITERATIONS: int = 5

    # ── 指纹配置 ──
    FINGERPRINT_MIN_FIELD_LEN: int = 3
    FINGERPRINT_HASH_LEN: int = 12

    # ── 搜索策略概率 ──
    CROSSOVER_PROBABILITY: float = 0.15
    MULTIHORIZON_PROBABILITY: float = 0.10
    TRIPLE_PROBABILITY: float = 0.22
    CROSS_PROBABILITY: float = 0.48
    COLD_FIELD_EXPLORE_PROB: float = 0.2
    FORCE_EXPLORE_GEN_INTERVAL: int = 8

    # ── 多样性提升因子 ──
    FIELD_PAIR_BOOST_FACTOR: float = 1.4
    STRUCTURE_BOOST_FACTOR: float = 1.25
    PENDING_EXPRS_MAX_SIZE: int = 5000

    # ── 异步写入 ──
    ASYNC_FLUSH_INTERVAL: float = 2.0
    ASYNC_MAX_BATCH: int = 50
    CSV_DEDUP_INTERVAL: int = 50

    # ── Pipeline 配置 ──
    PIPELINE_DEFAULT_GENERATIONS: int = 15
    PIPELINE_DEFAULT_SWEEP_TOP: int = 20

    # ── 数据库 ──
    SQLITE_TIMEOUT: int = 30

    # ── 字段获取 ──
    FIELD_FETCH_PAGE_DELAY: float = 1.5

    # ── 变体生成 ──
    VARIANT_DECAY_OPTIONS: list[int] = [4, 10, 20, 50, 80]


# 延迟初始化类属性（避免 mutable default 在类定义时共享）
Config.GRADE_THRESHOLDS = {"A": 0.80, "B": 0.60, "C": 0.35}


def setup_logging(log_level: int = logging.INFO) -> logging.Logger:
    """配置全局日志系统，替代所有 print 语句。

    Returns:
        根 logger 实例
    """
    logger = logging.getLogger("alpha_engine")
    if logger.handlers:
        return logger  # 已配置过

    logger.setLevel(log_level)

    # 文件 handler
    try:
        fh = logging.FileHandler(
            f"alpha_engine_{Config.DATASETID}.log",
            encoding="utf-8",
            mode="a",
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        logger.addHandler(fh)
    except Exception:
        pass  # 文件日志创建失败不影响控制台输出

    # 控制台 handler
    ch = logging.StreamHandler()
    ch.setLevel(log_level)
    ch.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    ))
    logger.addHandler(ch)

    return logger


# 全局 logger 实例
logger = setup_logging()
