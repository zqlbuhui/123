import argparse
import requests
import json
import os
from time import sleep
from requests.auth import HTTPBasicAuth
from typing import List, Dict
import time
import re
import logging
from queue import Queue
from threading import Thread
from concurrent.futures import ThreadPoolExecutor, as_completed
import random
from pydantic import BaseModel

# Configure logger
logger = logging.getLogger(__name__)

# Configure Ollama conversation logger
ollama_logger = logging.getLogger('ollama_conversation')
ollama_logger.setLevel(logging.INFO)
ollama_handler = logging.FileHandler('ollama_conversation.log')
ollama_handler.setFormatter(logging.Formatter('%(asctime)s - %(message)s'))
ollama_logger.addHandler(ollama_handler)
ollama_logger.propagate = False  # Prevent duplicate logs

# ── 101 Formulaic Alphas (Kakushadze, 2015) ──
# Adapted for WorldQuant Brain syntax. Used as few-shot examples for the LLM.
ALPHA_101_FORMULAS = [
    "rank(ts_argmax(power(where(returns < 0, ts_std_dev(returns, 20), close), 2), 5)) - 0.5",
    "-1 * correlation(rank(ts_delta(log(volume), 2)), rank((close - open) / open), 6)",
    "-1 * correlation(rank(open), rank(volume), 10)",
    "-1 * ts_rank(rank(low), 9)",
    "rank(open - (ts_mean(vwap, 10))) * (-1 * abs(rank(close - vwap)))",
    "-1 * correlation(open, volume, 10)",
    "where(ts_mean(volume, 20) < volume, -1 * ts_rank(abs(ts_delta(close, 7)), 60) * sign(ts_delta(close, 7)), -1)",
    "-1 * rank((ts_sum(open, 5) * ts_sum(returns, 5)) - ts_delay((ts_sum(open, 5) * ts_sum(returns, 5)), 10))",
    "where(0 < ts_min(ts_delta(close, 1), 5), ts_delta(close, 1), where(ts_max(ts_delta(close, 1), 5) < 0, ts_delta(close, 1), -1 * ts_delta(close, 1)))",
    "rank(where(0 < ts_min(ts_delta(close, 1), 4), ts_delta(close, 1), where(ts_max(ts_delta(close, 1), 4) < 0, ts_delta(close, 1), -1 * ts_delta(close, 1))))",
    "(rank(ts_max(vwap - close, 3)) + rank(ts_min(vwap - close, 3))) * rank(ts_delta(volume, 3))",
    "sign(ts_delta(volume, 1)) * (-1 * ts_delta(close, 1))",
    "-1 * rank(covariance(rank(close), rank(volume), 5))",
    "-1 * rank(ts_delta(returns, 3)) * correlation(open, volume, 10)",
    "-1 * ts_sum(rank(correlation(rank(high), rank(volume), 3)), 3)",
    "-1 * rank(covariance(rank(high), rank(volume), 5))",
    "-1 * rank(ts_rank(close, 10)) * rank(ts_delta(ts_delta(close, 1), 1)) * rank(ts_rank(volume / ts_mean(volume, 20), 5))",
    "-1 * rank(ts_std_dev(abs(close - open), 5) + (close - open) + correlation(close, open, 10))",
    "-1 * sign(ts_delta(close, 7) + ts_delta(close, 7)) * (1 + rank(1 + ts_sum(returns, 250)))",
    "-1 * rank(open - ts_delay(high, 1)) * rank(open - ts_delay(close, 1)) * rank(open - ts_delay(low, 1))",
    "where((ts_mean(close, 8) / 8 + ts_std_dev(close, 8)) < (ts_mean(close, 2) / 2), -1, where((ts_mean(close, 2) / 2) < ((ts_mean(close, 8) / 8) - ts_std_dev(close, 8)), 1, where(1 < (volume / ts_mean(volume, 20)), 1, -1)))",
    "-1 * (ts_delta(correlation(high, volume, 5), 5) * rank(ts_std_dev(close, 20)))",
    "where((ts_mean(high, 20) / 20) < high, -1 * ts_delta(high, 2), 0)",
    "where((ts_delta(ts_mean(close, 100) / 100, 100) / ts_delay(close, 100)) < 0.05, -1 * (close - ts_min(close, 100)), -1 * ts_delta(close, 3))",
    "rank(((-1 * returns) * ts_mean(volume, 20) * vwap * (high - close)))",
    "-1 * ts_max(correlation(ts_rank(volume, 5), ts_rank(high, 5), 5), 3)",
    "where(0.5 < rank((ts_sum(correlation(rank(volume), rank(vwap), 6), 2) / 2.0)), -1, 1)",
    "scale(((correlation(ts_mean(volume, 20), low, 5) + ((high + low) / 2)) - close))",
    "(1.0 - rank(((sign(close - ts_delay(close, 1)) + sign(ts_delay(close, 1) - ts_delay(close, 2))) + sign(ts_delay(close, 2) - ts_delay(close, 3))))) * ts_sum(volume, 5) / ts_sum(volume, 20)",
    "(rank(rank(rank(decay_linear(-1 * rank(rank(ts_delta(close, 10))), 10)))) + rank(-1 * ts_delta(close, 3))) + sign(scale(correlation(ts_mean(volume, 20), low, 12)))",
    "scale((ts_mean(close, 7) / 7 - close)) + (20 * scale(correlation(vwap, ts_delay(close, 5), 230)))",
    "rank(-1 * (1 - (open / close)))",
    "rank((1 - rank(ts_std_dev(returns, 2) / ts_std_dev(returns, 5))) + (1 - rank(ts_delta(close, 1))))",
    "(ts_rank(volume, 32) * (1 - ts_rank((close + high - low), 16))) * (1 - ts_rank(returns, 32))",
    "(((2.21 * rank(correlation((close - open), ts_delay(volume, 1), 15))) + (0.7 * rank((open- close)))) + (0.73 * rank(ts_rank(ts_delay(-1 * returns, 6), 5)))) + rank(abs(correlation(vwap, ts_mean(volume, 20), 6))) + (0.6 * rank((ts_mean(close, 200) / 200 - open) * (close - open)))",
    "rank(correlation(ts_delay(open - close, 1), close, 200)) + rank(open - close)",
    "-1 * rank(ts_rank(close, 10)) * rank(close / open)",
    "-1 * rank(ts_delta(close, 7) * (1 - rank(decay_linear(volume / ts_mean(volume, 20), 9))))) * (1 + rank(ts_sum(returns, 250)))",
    "-1 * rank(ts_std_dev(high, 10)) * correlation(high, volume, 10)",
    "power((high * low), 0.5) - vwap",
    "rank((vwap - close)) / rank((vwap + close))",
    "ts_rank((volume / ts_mean(volume, 20)), 20) * ts_rank((-1 * ts_delta(close, 7)), 8)",
    "-1 * correlation(high, rank(volume), 5)",
    "-1 * ((rank(ts_mean(ts_delay(close, 5), 20) / 20) * correlation(close, volume, 2)) * rank(correlation(ts_sum(close, 5), ts_sum(close, 20), 2)))",
    "where(0.25 < (ts_delta(ts_delay(close, 20), 10) / 10 - ts_delta(ts_delay(close, 10), 10) / 10), -1, where((ts_delta(ts_delay(close, 20), 10) / 10 - ts_delta(ts_delay(close, 10), 10) / 10) < 0, 1, -1 * ts_delta(close, 1)))",
    "((rank(1 / close) * volume / ts_mean(volume, 20)) * ((high * rank(high - close)) / (ts_mean(high, 5) / 5))) - rank(ts_delta(vwap, 5))",
    "(correlation(ts_delta(close, 1), ts_delta(ts_delay(close, 1), 1), 250) * ts_delta(close, 1)) / close",
    "where((ts_delta(ts_delay(close, 20), 10) / 10 - ts_delta(ts_delay(close, 10), 10) / 10) < -0.1, 1, -1 * ts_delta(close, 1))",
    "-1 * ts_max(rank(correlation(rank(volume), rank(vwap), 5)), 5)",
    "where((ts_delta(ts_delay(close, 20), 10) / 10 - ts_delta(ts_delay(close, 10), 10) / 10) < -0.05, 1, -1 * ts_delta(close, 1))",
    "-1 * ((ts_min(low, 5) - ts_delay(ts_min(low, 5), 5)) * rank((ts_sum(returns, 240) - ts_sum(returns, 20)) / 220)) * ts_rank(volume, 5)",
    "-1 * ts_delta((((close - low) - (high - close)) / (close - low)), 9)",
    "-1 * ((low - close) * power(open, 5)) / ((low - high) * power(close, 5))",
    "-1 * correlation(rank((close - ts_min(low, 12)) / (ts_max(high, 12) - ts_min(low, 12))), rank(volume), 6)",
    "-1 * (rank((ts_sum(returns, 10) / ts_sum(ts_sum(returns, 2), 3))) * rank(returns))",
    "-1 * ((close - vwap) / decay_linear(rank(ts_argmax(close, 30)), 2))",
    "-1 * ts_rank(decay_linear(correlation(vwap, volume, 4), 8), 6)",
    "-1 * ts_rank(decay_linear(correlation(((vwap * 0.728317) + (vwap * (1 - 0.728317))), volume, 4), 16), 8)",
    "-1 * (2 * scale(rank(((close - low) - (high - close)) / (high - low) * volume)) - scale(rank(ts_argmax(close, 10))))",
    "where(rank(vwap - ts_min(vwap, 16)) < rank(correlation(vwap, ts_mean(volume, 180), 18)), 1, -1)",
    "where(rank(correlation(vwap, ts_sum(ts_mean(volume, 20), 22), 10)) < rank(((rank(open) + rank(open)) < (rank((high + low) / 2) + rank(high)))), 1, -1)",
    "-1 * (rank(decay_linear(ts_delta(close, 2), 8)) - rank(decay_linear(correlation(((vwap * 0.318108) + (open * (1 - 0.318108))), ts_sum(ts_mean(volume, 180), 37), 14), 12)))",
    "-1 * where(rank(correlation(ts_sum(((open * 0.178404) + (low * (1 - 0.178404))), 13), ts_sum(ts_mean(volume, 120), 13), 17)) < rank(ts_delta(((high + low) / 2 * 0.178404) + (vwap * (1 - 0.178404)), 4)), 1, -1)",
    "-1 * where(rank(correlation(((open * 0.00817205) + (vwap * (1 - 0.00817205))), ts_sum(ts_mean(volume, 60), 9), 6)) < rank(open - ts_min(open, 14)), 1, -1)",
    "-1 * (rank(decay_linear(ts_delta(vwap, 4), 7)) + ts_rank(decay_linear(((low * 0.96633) + (low * (1 - 0.96633)) - vwap) / (open - (high + low) / 2), 11), 7))",
    "-1 * power(rank(high - ts_min(high, 2)), rank(correlation(vwap, ts_mean(volume, 120), 6)))",
    "-1 * where(ts_rank(correlation(rank(high), rank(ts_mean(volume, 15)), 9), 14) < rank(ts_delta((close * 0.518371) + (low * (1 - 0.518371)), 1)), 1, -1)",
    "-1 * power(rank(ts_max(ts_delta(vwap, 3), 5)), ts_rank(correlation(((close * 0.490655) + (vwap * (1 - 0.490655))), ts_mean(volume, 20), 5), 9))",
    "-1 * power(rank(ts_delta(vwap, 1)), ts_rank(correlation(close, ts_mean(volume, 50), 18), 18))",
    "max(ts_rank(decay_linear(correlation(ts_rank(close, 3), ts_rank(ts_mean(volume, 180), 12), 18), 4), ts_rank(decay_linear(rank((low + open) - (vwap + vwap)), 16), 4))",
    "rank(decay_linear(correlation((high + low) / 2, ts_mean(volume, 40), 9), 10)) / rank(decay_linear(correlation(ts_rank(vwap, 4), ts_rank(volume, 19), 7), 3))",
    "max(rank(decay_linear(ts_delta(vwap, 5), 3)), ts_rank(decay_linear(((ts_delta(((open * 0.147155) + (low * (1 - 0.147155))), 2) / ((open * 0.147155) + (low * (1 - 0.147155)))) * -1), 3), 17)) * -1",
    "-1 * where(rank(correlation(close, ts_sum(ts_mean(volume, 30), 37), 15)) < rank(correlation(rank((high * 0.0261661) + (vwap * (1 - 0.0261661))), rank(volume), 11)), 1, -1)",
    "where(rank(correlation(vwap, volume, 4)) < rank(correlation(rank(low), rank(ts_mean(volume, 50)), 12)), 1, -1)",
    "-1 * max(rank(decay_linear(ts_delta(vwap, 1), 12)), ts_rank(decay_linear(ts_rank(correlation(low, ts_mean(volume, 81), 8), 20), 17), 19))",
    "min(rank(decay_linear(((high + low) / 2 + high - (vwap + high)), 20)), rank(decay_linear(correlation((high + low) / 2, ts_mean(volume, 40), 3), 6)))",
    "power(rank(correlation(ts_sum(((low * 0.352233) + (vwap * (1 - 0.352233))), 20), ts_sum(ts_mean(volume, 40), 20), 7)), rank(correlation(rank(vwap), rank(volume), 6)))",
    "where(rank(ts_delta(((close * 0.60733) + (open * (1 - 0.60733))), 1)) < rank(correlation(ts_rank(vwap, 4), ts_rank(ts_mean(volume, 150), 9), 15)), 1, -1)",
    "-1 * power(rank(sign(ts_delta(((open * 0.868128) + (high * (1 - 0.868128))), 4))), ts_rank(correlation(high, ts_mean(volume, 10), 5), 6))",
    "-1 * where(rank(log(product(rank(correlation(vwap, ts_sum(ts_mean(volume, 10), 50), 8)), 15))) < rank(correlation(rank(vwap), rank(volume), 5)), 1, -1)",
    "-1 * min(rank(decay_linear(ts_delta(open, 1), 15)), ts_rank(decay_linear(correlation(volume, ((open * 0.634196) + (open * (1 - 0.634196))), 17), 7), 13))",
    "((rank(ts_delay((high - low) / (ts_sum(close, 5) / 5), 2)) * rank(rank(volume))) / ((high - low) / (ts_sum(close, 5) / 5)) / (vwap - close))",
    "power(ts_rank((vwap - ts_max(vwap, 15)), 21), ts_delta(close, 5))",
    "power(rank(correlation(((high * 0.876703) + (close * (1 - 0.876703))), ts_mean(volume, 30), 10)), rank(correlation(ts_rank((high + low) / 2, 4), ts_rank(volume, 7), 7)))",
    "-1 * where(ts_rank(correlation(close, ts_sum(ts_mean(volume, 20), 15), 6), 20) < rank((open + close) - (vwap + open)), 1, -1)",
    "-1 * max(rank(decay_linear(ts_delta(((close * 0.369701) + (vwap * (1 - 0.369701))), 2), 3)), ts_rank(decay_linear(abs(correlation(ts_mean(volume, 81), close, 13)), 5), 14))",
    "min(rank(decay_linear(((rank(open) + rank(low)) - (rank(high) + rank(close))), 8)), ts_rank(decay_linear(correlation(ts_rank(close, 8), ts_rank(ts_mean(volume, 60), 21), 8), 7), 3))",
    "(ts_rank(decay_linear(correlation(((low * 0.967285) + (low * (1 - 0.967285))), ts_mean(volume, 10), 7), 6), 4) - ts_rank(decay_linear(ts_delta(vwap, 3), 10), 15))",
    "-1 * power(rank(close - ts_max(close, 5)), ts_rank(correlation(ts_mean(volume, 40), low, 5), 3))",
    "-1 * (ts_rank(decay_linear(decay_linear(correlation(close, volume, 10), 16), 4), 5) - rank(decay_linear(correlation(vwap, ts_mean(volume, 30), 4), 3)))",
    "min(ts_rank(decay_linear(((high + low) / 2 + close < (low + open)), 15), 19), ts_rank(decay_linear(correlation(rank(low), rank(ts_mean(volume, 30)), 8), 7), 7))",
    "(ts_rank(decay_linear(correlation(vwap, ts_mean(volume, 81), 17), 20), 8) / rank(decay_linear(ts_delta(((close * 0.524434) + (vwap * (1 - 0.524434))), 3), 16)))",
    "-1 * power(rank(vwap - ts_min(vwap, 12)), ts_rank(correlation(ts_rank(vwap, 20), ts_rank(ts_mean(volume, 60), 4), 18), 3))",
    "where(rank(open - ts_min(open, 12)) < ts_rank(rank(correlation(ts_sum((high + low) / 2, 19), ts_sum(ts_mean(volume, 40), 19), 13)), 12), 1, -1)",
    "-1 * max(ts_rank(decay_linear(correlation(rank(vwap), rank(volume), 4), 4), 8), ts_rank(decay_linear(ts_argmax(correlation(ts_rank(close, 7), ts_rank(ts_mean(volume, 60), 4), 13), 14), 13))",
    "-1 * (rank(decay_linear(ts_delta(((low * 0.721001) + (vwap * (1 - 0.721001))), 3), 20)) - ts_rank(decay_linear(ts_rank(correlation(ts_rank(low, 8), ts_rank(ts_mean(volume, 60), 17), 5), 19), 7))",
    "(rank(decay_linear(correlation(vwap, ts_sum(ts_mean(volume, 5), 26), 5), 7)) - rank(decay_linear(ts_rank(ts_argmin(correlation(rank(open), rank(ts_mean(volume, 15)), 21), 9), 8)))",
    "-1 * where(rank(correlation(ts_sum((high + low) / 2, 20), ts_sum(ts_mean(volume, 60), 20), 9)) < rank(correlation(low, volume, 6)), 1, -1)",
    "-1 * (1.5 * scale(rank(((close - low) - (high - close)) / (high - low) * volume)) - scale(rank(ts_argmin(close, 30))))",
    "divide(subtract(close, open), add(subtract(high, low), 0.001))",
]

# System prompt for LLM alpha generation
ALPHA_SYSTEM_PROMPT = """You are an expert quantitative researcher specializing in alpha factor discovery for the WorldQuant Brain platform.

Your expertise includes:
- Constructing alpha expressions using WorldQuant Brain FASTEXPR syntax
- Combining time-series operators (ts_mean, ts_std_dev, ts_rank, ts_delta, ts_delay, decay_linear, etc.)
- Using cross-sectional operators (rank, zscore, scale)
- Applying conditional logic (where)
- Mixing fundamental data fields with price/volume data

Key principles for good alphas:
1. LOW CORRELATION: Avoid duplicating well-known factors. Aim for orthogonal alpha sources.
2. HIGH INFORMATION RATIO: Combine signals to maximize IR = mean_return / std_return.
3. STABLE DECAY: Prefer alphas with gradual signal decay (not sudden drops).
4. DIVERSIFIED SOURCES: Use different data categories — fundamental, analyst, price/volume, news.
5. ROBUSTNESS: Test across time windows; avoid overfitting to specific periods.

Common alpha patterns:
- Momentum: ts_delta(close, N), ts_rank(returns, N)
- Reversal: -1 * ts_delta(close, N), mean reversion via where()
- Volatility: ts_std_dev(returns, N), rank(ts_std_dev(...))
- Liquidity: correlation(volume, returns, N), volume / ts_mean(volume, N)
- Value: fundamental fields like book_value, earnings, revenue ratios
- Quality: roe, roa, profit margins from fundamental datasets

When generating expressions:
- Use semi-colons (;) to chain intermediate variables for complex multi-step alphas
- Pay attention to operator types (SCALAR, VECTOR, MATRIX) for compatibility
- Normalize outputs with rank() or zscore() for cross-sectional comparability
- Use multiple time windows (5, 10, 20, 60, 120, 250 days) for robustness
"""

class AlphaExpressions(BaseModel):
    """Structured output schema for alpha expressions."""
    expressions: List[str]

class RetryQueue:
    def __init__(self, generator, max_retries=3, retry_delay=60):
        self.queue = Queue()
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.generator = generator  # Store reference to generator
        self.worker = Thread(target=self._process_queue, daemon=True)
        self.worker.start()
    
    def add(self, alpha: str, retry_count: int = 0):
        self.queue.put((alpha, retry_count))
    
    def _process_queue(self):
        while True:
            if not self.queue.empty():
                alpha, retry_count = self.queue.get()
                if retry_count >= self.max_retries:
                    logging.error(f"Max retries exceeded for alpha: {alpha}")
                    continue
                    
                try:
                    result = self.generator._test_alpha_impl(alpha)  # Use _test_alpha_impl to avoid recursion
                    if result.get("status") == "error" and "SIMULATION_LIMIT_EXCEEDED" in result.get("message", ""):
                        logging.info(f"Simulation limit exceeded, requeueing alpha: {alpha}")
                        time.sleep(self.retry_delay)
                        self.add(alpha, retry_count + 1)
                    else:
                        self.generator.results.append({
                            "alpha": alpha,
                            "result": result
                        })
                except Exception as e:
                    logging.error(f"Error processing alpha: {str(e)}")
                    
            time.sleep(1)  # Prevent busy waiting

class AlphaGenerator:
    def __init__(self, credentials_path: str, ollama_url: str = "http://localhost:11434", max_concurrent: int = 2,
                 llm_provider: str = "ollama", llm_api_key: str = None, llm_api_url: str = None):
        self.sess = requests.Session()
        self.credentials_path = credentials_path  # Store path for reauth
        self.setup_auth(credentials_path)
        self.ollama_url = ollama_url
        self.results = []
        self.pending_results = {}
        self.retry_queue = RetryQueue(self)
        # Reduce concurrent workers to prevent VRAM issues
        self.executor = ThreadPoolExecutor(max_workers=max_concurrent)  # For concurrent simulations
        self.vram_cleanup_interval = 5  # Cleanup every 5 operations for larger batches
        self.operation_count = 0

        # LLM provider: "ollama" (local) or "deepseek" / "openai" / "anthropic" (cloud API)
        self.llm_provider = llm_provider
        self.llm_api_key = (llm_api_key
                            or os.environ.get("LLM_API_KEY")
                            or os.environ.get("DEEPSEEK_API_KEY")
                            or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        self.llm_api_url = (llm_api_url
                            or os.environ.get("LLM_API_URL")
                            or ("https://api.deepseek.com/v1" if self.llm_provider == "deepseek"
                                else "https://api.anthropic.com"))

        # Model downgrade tracking
        self.initial_model = getattr(self, 'model_name', 'deepseek-r1:8b')
        self.error_count = 0
        self.max_errors_before_downgrade = 3
        if self.llm_provider == "ollama":
            self.model_fleet = [
                'deepseek-r1:8b',   # Primary model
                'deepseek-r1:7b',   # First fallback
                'deepseek-r1:1.5b', # Second fallback
                'llama3:3b',        # Third fallback
                'phi3:mini'         # Emergency fallback
            ]
        elif self.llm_provider == "anthropic":
            self.model_fleet = [
                'mimo-v2.5-pro',            # Xiaomi proxy model
            ]
        else:
            # Cloud API model names (DeepSeek / OpenAI compatible)
            self.model_fleet = [
                'deepseek-reasoner',  # DeepSeek R1 (best reasoning)
                'deepseek-chat',      # DeepSeek V3 (fast)
                'gpt-4o-mini',        # OpenAI fallback
            ]
        self.current_model_index = 0
        
    def setup_auth(self, credentials_path: str) -> None:
        """Set up authentication with WorldQuant Brain."""
        logging.info(f"Loading credentials from {credentials_path}")
        with open(credentials_path) as f:
            credentials = json.load(f)
        
        username, password = credentials
        self.sess.auth = HTTPBasicAuth(username, password)
        
        logging.info("Authenticating with WorldQuant Brain...")
        response = self.sess.post('https://api.worldquantbrain.com/authentication')
        logging.info(f"Authentication response status: {response.status_code}")
        logging.debug(f"Authentication response: {response.text[:500]}...")
        
        if response.status_code != 201:
            raise Exception(f"Authentication failed: {response.text}")
    
    def cleanup_vram(self):
        """Perform VRAM cleanup by forcing garbage collection and waiting."""
        try:
            import gc
            gc.collect()
            logging.info("Performed VRAM cleanup")
            # Add a small delay to allow GPU memory to be freed
            time.sleep(2)
        except Exception as e:
            logging.warning(f"VRAM cleanup failed: {e}")
        
    def _api_get_with_retry(self, url: str, params: dict, max_retries: int = 5) -> requests.Response:
        """GET request with retry on 429 (rate limit) with exponential backoff."""
        for attempt in range(max_retries):
            resp = self.sess.get(url, params=params)
            if resp.status_code == 429:
                wait = max(5, int(resp.headers.get('Retry-After', 5 * (2 ** attempt))))
                print(f"    Rate limited (429), waiting {wait}s before retry {attempt+1}/{max_retries}...")
                time.sleep(wait)
                continue
            return resp
        return resp

    def get_data_fields(self, use_cache: bool = True, cache_path: str = 'data_fields_cache.json') -> List[Dict]:
        """Load data fields — prefer local cache from 5.18.py, then own cache, then API."""
        # ── 1) Try loading from 5.18.py's fields_cache_fundamental6.json ──
        local_cache = os.path.join(os.path.dirname(__file__), '..', '..', '..', '我的量化分析代码', 'fields_cache_fundamental6.json')
        local_cache = os.path.normpath(local_cache)
        if os.path.exists(local_cache):
            try:
                with open(local_cache, 'r', encoding='utf-8') as f:
                    cache = json.load(f)
                fields_meta = cache.get('fields_meta', {})
                fields_grouped = cache.get('fields_grouped', {})
                if len(fields_meta) > 0:
                    fields = []
                    for f_id, f_type in fields_meta.items():
                        category = 'other'
                        for cat, cat_fields in fields_grouped.items():
                            if f_id in cat_fields:
                                category = cat
                                break
                        # Use field ID as description (human-readable enough)
                        desc = f_id.replace('_', ' ')
                        fields.append({
                            'id': f_id,
                            'type': f_type,
                            'description': desc,
                            'dataset': 'fundamental6'
                        })
                    print(f"Loaded {len(fields)} fields from local cache ({local_cache})")
                    return fields
            except Exception as e:
                logger.warning(f"Failed to load local cache: {e}")

        # ── 2) Try own cache ──
        if use_cache and os.path.exists(cache_path):
            try:
                with open(cache_path, 'r', encoding='utf-8') as f:
                    cache = json.load(f)
                fields = cache.get('fields', [])
                if len(fields) > 0:
                    print(f"Loaded {len(fields)} fields from {cache_path}")
                    return fields
            except Exception:
                pass

        # ── 3) Fetch from API (with rate-limit retry) ──
        datasets = ['fundamental6', 'fundamental2', 'analyst4', 'analyst2', 'model16', 'model51', 'news12']
        base_params = {'delay': 1, 'instrumentType': 'EQUITY', 'region': 'USA', 'universe': 'TOP3000'}
        all_fields = []
        PAGE_SIZE = 50

        try:
            print("Fetching data fields from WorldQuant Brain API...")
            for dataset in datasets:
                time.sleep(3)
                params = {**base_params, 'dataset.id': dataset, 'limit': 1}
                count_resp = self._api_get_with_retry('https://api.worldquantbrain.com/data-fields', params)
                if count_resp.status_code != 200:
                    print(f"  {dataset}: failed ({count_resp.status_code})")
                    continue
                total = count_resp.json().get('count', 0)
                print(f"  {dataset}: {total} fields total")
                offset = 0
                while offset < total:
                    params = {**base_params, 'dataset.id': dataset, 'limit': PAGE_SIZE, 'offset': offset}
                    resp = self._api_get_with_retry('https://api.worldquantbrain.com/data-fields', params)
                    if resp.status_code != 200:
                        break
                    results = resp.json().get('results', [])
                    for f in results:
                        f['dataset'] = dataset
                    all_fields.extend(results)
                    offset += PAGE_SIZE
                    if len(results) < PAGE_SIZE:
                        break
                    time.sleep(3)

            unique = {f['id']: f for f in all_fields}
            fields = list(unique.values())
            print(f"Total unique fields: {len(fields)}")
            if len(fields) > 0:
                try:
                    with open(cache_path, 'w', encoding='utf-8') as f:
                        json.dump({'timestamp': time.time(), 'fields': fields}, f, ensure_ascii=False, indent=1)
                except Exception:
                    pass
            return fields
        except Exception as e:
            logger.error(f"Failed to fetch data fields: {e}")
            return []

    def get_operators(self) -> List[Dict]:
        """Fetch available operators from WorldQuant Brain."""
        print("Requesting operators...")
        response = self.sess.get('https://api.worldquantbrain.com/operators')
        print(f"Operators response status: {response.status_code}")
        print(f"Operators response: {response.text[:500]}...")  # Print first 500 chars
        
        if response.status_code != 200:
            raise Exception(f"Failed to get operators: {response.text}")
        
        data = response.json()
        # The operators endpoint might return a direct array instead of an object with 'items' or 'results'
        if isinstance(data, list):
            return data
        elif 'results' in data:
            return data['results']
        else:
            raise Exception(f"Unexpected operators response format. Response: {data}")

    def _strip_dataset_prefixes(self, ideas: List[str]) -> List[str]:
        """Remove dataset prefixes like 'fundamental6.' from field names in expressions."""
        cleaned = []
        # Known dataset prefixes to strip
        prefixes = ['fundamental6.', 'fundamental2.', 'analyst4.', 'analyst2.',
                     'model16.', 'model51.', 'news12.', 'fundamental.']
        for expr in ideas:
            for prefix in prefixes:
                expr = expr.replace(prefix, '')
            # Also strip patterns like [fundamental6] from descriptions
            expr = re.sub(r'\[fundamental\d+\]\s*', '', expr)
            expr = re.sub(r'\[analyst\d+\]\s*', '', expr)
            expr = re.sub(r'\[model\d+\]\s*', '', expr)
            expr = re.sub(r'\[news\d+\]\s*', '', expr)
            cleaned.append(expr)
        return cleaned

    def clean_alpha_ideas(self, ideas: List[str]) -> List[str]:
        """Clean and validate alpha ideas, keeping only valid expressions."""
        # First strip dataset prefixes
        ideas = self._strip_dataset_prefixes(ideas)
        cleaned_ideas = []
        
        for idea in ideas:
            # Skip if idea is just a number or single word
            if re.match(r'^\d+\.?$|^[a-zA-Z]+$', idea):
                continue
            
            # Skip if idea is a description (contains common English words)
            common_words = ['it', 'the', 'is', 'are', 'captures', 'provides', 'measures']
            if any(word in idea.lower() for word in common_words):
                continue
            
            # Verify idea contains valid operators/functions
            valid_functions = ['ts_mean', 'divide', 'subtract', 'add', 'multiply', 'zscore', 
                              'ts_rank', 'ts_std_dev', 'rank', 'log', 'sqrt']
            if not any(func in idea for func in valid_functions):
                continue
            
            cleaned_ideas.append(idea)  # Just append the expression string
        
        return cleaned_ideas

    def generate_alpha_ideas_with_ollama(self, data_fields: List[Dict], operators: List[Dict], target_count: int = 100) -> List[str]:
        """Generate alpha ideas using Ollama with FinGPT model."""
        print("Organizing operators by category...")
        operator_by_category = {}
        for op in operators:
            category = op['category']
            if category not in operator_by_category:
                operator_by_category[category] = []
            operator_by_category[category].append({
                'name': op['name'],
                'type': op.get('type', 'SCALAR'),
                'definition': op['definition'],
                'description': op['description']
            })

        try:
            # Clear tested expressions if we hit token limit in previous attempt
            if hasattr(self, '_hit_token_limit'):
                logger.info("Clearing tested expressions due to previous token limit")
                self.results = []
                delattr(self, '_hit_token_limit')

            print("Building enhanced prompt with 101 Alphas & full field metadata...")

            # ── Format data fields by dataset with descriptions ──
            fields_by_dataset = {}
            for f in data_fields:
                ds = f.get('dataset', 'unknown')
                if ds not in fields_by_dataset:
                    fields_by_dataset[ds] = []
                desc = f.get('description', '')
                ftype = f.get('type', '')
                fields_by_dataset[ds].append(f"  {f['id']} ({ftype}) - {desc}")

            field_lines = []
            for ds, flist in sorted(fields_by_dataset.items()):
                field_lines.append(f"\n[{ds}] ({len(flist)} fields):")
                field_lines.extend(flist[:60])  # Cap per dataset to control token count
                if len(flist) > 60:
                    field_lines.append(f"  ... and {len(flist)-60} more fields")
            fields_text = "\n".join(field_lines)

            # ── Format operators by category (ALL, not sampled) ──
            def format_operators(ops):
                formatted = []
                for op in ops:
                    formatted.append(f"  {op['name']} ({op.get('type','SCALAR')}): {op['definition']}")
                return formatted

            op_sections = []
            for category in ['Time Series', 'Cross Sectional', 'Arithmetic', 'Logical', 'Vector', 'Transformational', 'Group']:
                ops = operator_by_category.get(category, [])
                if ops:
                    op_sections.append(f"\n{category} ({len(ops)} ops):")
                    op_sections.extend(format_operators(ops))
            operators_text = "\n".join(op_sections)

            # ── Sample 25 formulas from 101 as few-shot examples ──
            sample_formulas = random.sample(ALPHA_101_FORMULAS, min(25, len(ALPHA_101_FORMULAS)))
            formulas_text = "\n".join(f"  {i+1}. {f}" for i, f in enumerate(sample_formulas))

            prompt = f"""Generate {target_count} unique, novel alpha factor expressions for WorldQuant Brain.

=== AVAILABLE DATA FIELDS (by dataset) ===
{fields_text}

=== AVAILABLE OPERATORS ===
{operators_text}

=== REFERENCE: 101 Formulaic Alphas (Kakushadze 2015) — sample for inspiration ===
{formulas_text}

=== DESIGN GUIDELINES ===
- Use DIVERSE data sources: mix fundamental fields (earnings, book value, cash flow) with price/volume data
- Combine TIME-SERIES and CROSS-SECTIONAL operators for richer signals
- Use multiple TIME WINDOWS: short (1-5d), medium (10-20d), long (60-250d)
- Apply WHERE() for conditional logic and non-linear transformations
- Use RANK() or ZSCORE() to normalize outputs for cross-sectional comparability
- For complex multi-step alphas, chain intermediate variables with SEMICOLONS (;)
- Avoid trivial expressions; aim for expressions that capture non-obvious market patterns
- DIVERSITY: Do NOT repeat the same pattern with slight parameter changes. Each expression should use a DIFFERENT combination of fields and operators.

=== CRITICAL: FIELD NAME RULES ===
- Use ONLY the field ID (e.g., eps, bookvalue_ps, revenue, close, volume, returns, open, high, low, vwap)
- Do NOT include dataset prefixes. WRONG: fundamental6.eps  CORRECT: eps
- Do NOT include category prefixes. WRONG: [fundamental6] eps  CORRECT: eps
- Built-in price/volume fields: close, open, high, low, volume, returns, vwap, cap, industries, sectors

=== OUTPUT FORMAT ===
Return ONLY a JSON object with an "expressions" array containing {target_count} alpha expressions.
Each expression must be a valid WorldQuant Brain FASTEXPR string.
Do NOT include explanations, comments, or markdown — just the JSON.
"""

            # Log the prompt to conversation file
            ollama_logger.info("=" * 80)
            ollama_logger.info("LLM CONVERSATION START")
            ollama_logger.info("=" * 80)
            ollama_logger.info(f"PROMPT (Target: {target_count} expressions):")
            ollama_logger.info("-" * 40)
            ollama_logger.info(prompt)
            ollama_logger.info("-" * 40)

            # Prepare API request
            model_name = getattr(self, 'model_name', self.model_fleet[self.current_model_index])

            if self.llm_provider == "ollama":
                # ── Ollama 本地调用 ──
                api_url = f'{self.ollama_url}/api/generate'
                api_data = {
                    'model': model_name,
                    'prompt': prompt,
                    'stream': False,
                    'temperature': 0.3,
                    'top_p': 0.9,
                    'num_predict': 8000,
                    'format': AlphaExpressions.model_json_schema()
                }
                api_headers = {}
            elif self.llm_provider == "anthropic":
                # ── Anthropic API（Claude）──
                base = self.llm_api_url.rstrip('/')
                api_url = f'{base}/v1/messages' if '/v1' not in base else f'{base}/messages'
                api_data = {
                    'model': model_name,
                    'max_tokens': 8000,
                    'system': ALPHA_SYSTEM_PROMPT,
                    'messages': [
                        {"role": "user", "content": prompt}
                    ]
                }
                api_headers = {
                    'x-api-key': self.llm_api_key,
                    'anthropic-version': '2023-06-01',
                    'Content-Type': 'application/json'
                }
            else:
                # ── 云端 API 调用（DeepSeek / OpenAI 兼容）──
                api_url = f'{self.llm_api_url}/chat/completions'
                api_data = {
                    'model': model_name,
                    'messages': [
                        {"role": "system", "content": ALPHA_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    'temperature': 0.3,
                    'top_p': 0.9,
                    'max_tokens': 8000,
                    'response_format': {"type": "json_object"}
                }
                api_headers = {
                    'Authorization': f'Bearer {self.llm_api_key}',
                    'Content-Type': 'application/json'
                }

            # Log the API request
            ollama_logger.info("API REQUEST:")
            ollama_logger.info("-" * 40)
            ollama_logger.info(f"Provider: {self.llm_provider}")
            ollama_logger.info(f"Model: {model_name}")
            ollama_logger.info(f"URL: {api_url}")
            ollama_logger.info(f"Request Data: {json.dumps(api_data, indent=2)}")
            ollama_logger.info("-" * 40)

            print(f"Sending request to {self.llm_provider} API ({model_name})...")
            try:
                response = requests.post(api_url, json=api_data, headers=api_headers, timeout=360)

                print(f"API response status: {response.status_code}")
                print(f"API response: {response.text[:500]}...")

                if response.status_code == 500:
                    logging.error(f"API returned 500 error: {response.text}")
                    ollama_logger.error("API ERROR (500):")
                    ollama_logger.error("-" * 40)
                    ollama_logger.error(f"Status Code: {response.status_code}")
                    ollama_logger.error(f"Response Text: {response.text}")
                    ollama_logger.error("=" * 80)
                    ollama_logger.info("CONVERSATION END (ERROR)")
                    ollama_logger.info("=" * 80)
                    ollama_logger.info("")
                    self._handle_ollama_error("500_error")
                    return []
                elif response.status_code != 200:
                    ollama_logger.error("API ERROR:")
                    ollama_logger.error("-" * 40)
                    ollama_logger.error(f"Status Code: {response.status_code}")
                    ollama_logger.error(f"Response Text: {response.text}")
                    ollama_logger.error("=" * 80)
                    ollama_logger.info("CONVERSATION END (ERROR)")
                    ollama_logger.info("=" * 80)
                    ollama_logger.info("")
                    raise Exception(f"API request failed: {response.text}")

            except requests.exceptions.Timeout:
                logging.error("API request timed out (360s)")
                ollama_logger.error("API TIMEOUT ERROR:")
                ollama_logger.error("-" * 40)
                ollama_logger.error("Request timed out after 360 seconds")
                ollama_logger.error("=" * 80)
                ollama_logger.info("CONVERSATION END (TIMEOUT)")
                ollama_logger.info("=" * 80)
                ollama_logger.info("")
                # Trigger model downgrade for timeouts
                self._handle_ollama_error("timeout")
                return []
            except requests.exceptions.ConnectionError as e:
                if "Read timed out" in str(e):
                    logging.error("Ollama API read timeout")
                    ollama_logger.error("API READ TIMEOUT ERROR:")
                    ollama_logger.error("-" * 40)
                    ollama_logger.error(f"Read timeout error: {str(e)}")
                    ollama_logger.error("=" * 80)
                    ollama_logger.info("OLLAMA CONVERSATION END (READ_TIMEOUT)")
                    ollama_logger.info("=" * 80)
                    ollama_logger.info("")
                    # Trigger model downgrade for read timeouts
                    self._handle_ollama_error("read_timeout")
                    return []
                else:
                    ollama_logger.error("API CONNECTION ERROR:")
                    ollama_logger.error("-" * 40)
                    ollama_logger.error(f"Connection error: {str(e)}")
                    ollama_logger.error("=" * 80)
                    ollama_logger.info("OLLAMA CONVERSATION END (CONNECTION_ERROR)")
                    ollama_logger.info("=" * 80)
                    ollama_logger.info("")
                    raise e

            response_data = response.json()
            print(f"API response JSON keys: {list(response_data.keys())}")

            # Log the API response
            ollama_logger.info("API RESPONSE:")
            ollama_logger.info("-" * 40)
            ollama_logger.info(f"Status Code: {response.status_code}")
            ollama_logger.info(f"Response Data: {json.dumps(response_data, indent=2)}")
            ollama_logger.info("-" * 40)

            # Extract content based on provider
            if self.llm_provider == "ollama":
                # Ollama: response_data['response']
                if 'response' not in response_data:
                    ollama_logger.error(f"Unexpected API response format: {response_data}")
                    raise Exception(f"Unexpected API response format: {response_data}")
                content = response_data['response']
            elif self.llm_provider == "anthropic":
                # Anthropic: response_data['content'][0]['text']
                if 'content' not in response_data or not response_data['content']:
                    ollama_logger.error(f"Unexpected API response format: {response_data}")
                    raise Exception(f"Unexpected API response format: {response_data}")
                content = response_data['content'][0]['text']
            else:
                # OpenAI-compatible: response_data['choices'][0]['message']['content']
                if 'choices' not in response_data or not response_data['choices']:
                    ollama_logger.error(f"Unexpected API response format: {response_data}")
                    raise Exception(f"Unexpected API response format: {response_data}")
                content = response_data['choices'][0]['message']['content']

            print(f"Processing {self.llm_provider} API structured response...")

            try:
                # Extract JSON from content (handle markdown code blocks from Claude)
                json_str = content.strip()
                # Remove ```json ... ``` wrapping
                if '```' in json_str:
                    import re
                    match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', json_str, re.DOTALL)
                    if match:
                        json_str = match.group(1).strip()

                # Parse the structured JSON response
                alpha_data = AlphaExpressions.model_validate_json(json_str)
                alpha_ideas = alpha_data.expressions
                
                # Log parsing results
                ollama_logger.info("PARSING RESULTS:")
                ollama_logger.info("-" * 40)
                ollama_logger.info(f"Successfully parsed structured output")
                ollama_logger.info(f"Generated {len(alpha_ideas)} alpha ideas from structured output")
                for i, alpha in enumerate(alpha_ideas, 1):
                    ollama_logger.info(f"Alpha {i}: {alpha}")
                ollama_logger.info("-" * 40)
                
                print(f"Generated {len(alpha_ideas)} alpha ideas from structured output")
                for i, alpha in enumerate(alpha_ideas, 1):
                    print(f"Alpha {i}: {alpha}")
                
                # Clean and validate ideas (still needed for basic validation)
                cleaned_ideas = self.clean_alpha_ideas(alpha_ideas)
                logging.info(f"Found {len(cleaned_ideas)} valid alpha expressions")
                
                # Log final results
                ollama_logger.info("FINAL RESULTS:")
                ollama_logger.info("-" * 40)
                ollama_logger.info(f"Valid expressions after cleaning: {len(cleaned_ideas)}")
                for i, alpha in enumerate(cleaned_ideas, 1):
                    ollama_logger.info(f"Valid Alpha {i}: {alpha}")
                ollama_logger.info("=" * 80)
                ollama_logger.info("OLLAMA CONVERSATION END")
                ollama_logger.info("=" * 80)
                ollama_logger.info("")  # Empty line for readability
                
                return cleaned_ideas
                
            except Exception as e:
                logging.error(f"Failed to parse structured output: {e}")
                logging.error(f"Raw response content: {content}")
                
                # Log fallback attempt
                ollama_logger.error("STRUCTURED OUTPUT PARSING FAILED:")
                ollama_logger.error("-" * 40)
                ollama_logger.error(f"Error: {e}")
                ollama_logger.error(f"Raw response content: {content}")
                ollama_logger.info("Falling back to legacy parsing method...")
                ollama_logger.info("-" * 40)
                
                # Fallback to old parsing method if structured output fails
                logging.info("Falling back to legacy parsing method")
                alpha_ideas = []
                for line in content.split('\n'):
                    line = line.strip()
                    if not line or line.startswith('#') or line.startswith('*'):
                        continue
                    # Remove numbering and backticks
                    line = line.replace('`', '')
                    if '. ' in line:
                        line = line.split('. ', 1)[1]
                    if line and not line.startswith('Comment:'):
                        alpha_ideas.append(line)
                
                cleaned_ideas = self.clean_alpha_ideas(alpha_ideas)
                logging.info(f"Fallback: Found {len(cleaned_ideas)} valid alpha expressions")
                
                # Log fallback results
                ollama_logger.info("FALLBACK RESULTS:")
                ollama_logger.info("-" * 40)
                ollama_logger.info(f"Fallback parsing successful")
                ollama_logger.info(f"Valid expressions after fallback: {len(cleaned_ideas)}")
                for i, alpha in enumerate(cleaned_ideas, 1):
                    ollama_logger.info(f"Fallback Alpha {i}: {alpha}")
                ollama_logger.info("=" * 80)
                ollama_logger.info("OLLAMA CONVERSATION END (FALLBACK)")
                ollama_logger.info("=" * 80)
                ollama_logger.info("")  # Empty line for readability
                
                return cleaned_ideas

        except Exception as e:
            if "token limit" in str(e).lower():
                self._hit_token_limit = True  # Mark that we hit token limit
            logging.error(f"Error generating alpha ideas: {str(e)}")
            return []
    
    def _handle_ollama_error(self, error_type: str):
        """Handle Ollama errors by downgrading model if needed."""
        self.error_count += 1
        logging.warning(f"Ollama error ({error_type}) - Count: {self.error_count}/{self.max_errors_before_downgrade}")
        
        if self.error_count >= self.max_errors_before_downgrade:
            self._downgrade_model()
            self.error_count = 0  # Reset error count after downgrade
    
    def _downgrade_model(self):
        """Downgrade to the next smaller model in the fleet."""
        if self.current_model_index >= len(self.model_fleet) - 1:
            logging.error("Already using the smallest model in the fleet!")
            # Reset to initial model if we've exhausted all options
            self.current_model_index = 0
            self.model_name = self.initial_model
            logging.info(f"Reset to initial model: {self.initial_model}")
            return
        
        old_model = self.model_fleet[self.current_model_index]
        self.current_model_index += 1
        new_model = self.model_fleet[self.current_model_index]
        
        logging.warning(f"Downgrading model: {old_model} -> {new_model}")
        self.model_name = new_model
        
        # Update the model in the orchestrator if it exists
        try:
            # Try to update the orchestrator's model fleet manager
            if hasattr(self, 'orchestrator') and hasattr(self.orchestrator, 'model_fleet_manager'):
                self.orchestrator.model_fleet_manager.current_model_index = self.current_model_index
                self.orchestrator.model_fleet_manager.save_state()
                logging.info(f"Updated orchestrator model fleet to use: {new_model}")
        except Exception as e:
            logging.warning(f"Could not update orchestrator model fleet: {e}")
        
        logging.info(f"Successfully downgraded to {new_model}")

    def test_alpha_batch(self, alphas: List[str]) -> int:
        """Submit alphas 3 at a time, wait for completion, then next 3. Returns successful count."""
        logging.info(f"Starting batch test of {len(alphas)} alphas")
        for alpha in alphas:
            logging.info(f"Alpha expression: {alpha}")

        CONCURRENT = 5  # Simultaneous simulations per chunk
        total_successful = 0

        for i in range(0, len(alphas), CONCURRENT):
            chunk = alphas[i:i + CONCURRENT]
            logging.info(f"Submitting chunk {i//CONCURRENT + 1}/{(len(alphas)-1)//CONCURRENT + 1} ({len(chunk)} alphas)")

            # Submit chunk concurrently
            futures = []
            for j, alpha in enumerate(chunk, 1):
                logging.info(f"Submitting alpha {i+j}/{len(alphas)}")
                future = self.executor.submit(self._test_alpha_impl, alpha)
                futures.append((alpha, future))

            # Collect sim_ids from this chunk
            chunk_sims = {}
            for alpha, future in futures:
                try:
                    result = future.result()
                    if result.get("status") == "error":
                        if "SIMULATION_LIMIT_EXCEEDED" in result.get("message", ""):
                            self.retry_queue.add(alpha)
                            logging.info(f"Queued for retry: {alpha}")
                        else:
                            logging.error(f"Simulation error for {alpha}: {result.get('message')}")
                        continue
                    sim_id = result.get("result", {}).get("id")
                    if sim_id:
                        chunk_sims[sim_id] = alpha
                        logging.info(f"Successfully submitted {alpha} (ID: {sim_id})")
                except Exception as e:
                    logging.error(f"Error submitting alpha {alpha}: {str(e)}")

            # Wait for this chunk to complete before submitting next
            if chunk_sims:
                logging.info(f"Waiting for {len(chunk_sims)} simulations to complete...")
                chunk_ok = self._wait_for_chunk(chunk_sims)
                total_successful += chunk_ok
                logging.info(f"Chunk done: {chunk_ok} successful")

        logging.info(f"Batch complete: {total_successful} successful")
        return total_successful

    def _wait_for_chunk(self, sim_map: dict, timeout: int = 600) -> int:
        """Poll simulations until all in this chunk finish. Returns count of successful."""
        pending = dict(sim_map)
        successful = 0
        start = time.time()

        while pending and (time.time() - start) < timeout:
            done_ids = []
            for sim_id, alpha in pending.items():
                try:
                    resp = self.sess.get(f"https://api.worldquantbrain.com/simulations/{sim_id}")
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                    if "progress" in data:
                        continue  # still running
                    if data.get("status") == "COMPLETE" and data.get("alpha"):
                        alpha_id = data["alpha"]
                        # Fetch alpha details for metrics
                        alpha_resp = self.sess.get(f"https://api.worldquantbrain.com/alphas/{alpha_id}")
                        alpha_data = alpha_resp.json() if alpha_resp.status_code == 200 else {}
                        is_data = alpha_data.get("is", {})
                        sharpe = is_data.get("sharpe", 0)
                        fitness = is_data.get("fitness", 0)
                        turnover = is_data.get("turnover", 0)
                        margin = is_data.get("margin", 0)
                        grade = alpha_data.get("grade", "UNKNOWN")

                        logging.info(f"Alpha {alpha_id} | sharpe={sharpe:.3f} fitness={fitness:.3f} "
                                     f"turnover={turnover:.3f} margin={margin:.3f} grade={grade} | {alpha[:50]}...")

                        # Save ALL results
                        self._save_all_result(alpha, alpha_id, sharpe, fitness, turnover, margin, grade)

                        # Save submittable alphas (sharpe > 1.25 and fitness > 1.0)
                        if sharpe > 1.25 and fitness > 1.0:
                            self._save_submittable(alpha, alpha_id, sharpe, fitness, turnover, margin, grade)
                            logging.info(f"  >> SUBMITTABLE! Saved to submittable_alphas.json")

                        self.results.append({"alpha": alpha, "result": alpha_data})
                        successful += 1
                    elif data.get("status") in ["FAILED", "ERROR"]:
                        logging.error(f"Simulation failed for: {alpha[:60]}...")
                        self._save_all_result(alpha, sim_id, 0, 0, 0, 0, "FAILED")
                    done_ids.append(sim_id)
                except Exception as e:
                    logging.warning(f"Error checking sim {sim_id}: {e}")

            for sid in done_ids:
                pending.pop(sid, None)

            if pending:
                sleep(5)

        return successful

    def _save_all_result(self, expression: str, alpha_id: str, sharpe: float,
                         fitness: float, turnover: float, margin: float, grade: str):
        """Append one result to all_results.json."""
        path = 'all_results.json'
        try:
            data = []
            if os.path.exists(path):
                with open(path, 'r') as f:
                    data = json.load(f)
            data.append({
                "expression": expression,
                "alpha_id": alpha_id,
                "sharpe": sharpe,
                "fitness": fitness,
                "turnover": turnover,
                "margin": margin,
                "grade": grade,
                "timestamp": int(time.time())
            })
            with open(path, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save all_results: {e}")

    def _save_submittable(self, expression: str, alpha_id: str, sharpe: float,
                          fitness: float, turnover: float, margin: float, grade: str):
        """Append one result to submittable_alphas.json."""
        path = 'submittable_alphas.json'
        try:
            data = []
            if os.path.exists(path):
                with open(path, 'r') as f:
                    data = json.load(f)
            data.append({
                "expression": expression,
                "alpha_id": alpha_id,
                "sharpe": sharpe,
                "fitness": fitness,
                "turnover": turnover,
                "margin": margin,
                "grade": grade,
                "url": f"https://platform.worldquantbrain.com/alpha/{alpha_id}",
                "timestamp": int(time.time())
            })
            with open(path, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save submittable: {e}")

    def multi_simulate_batch(self, alphas: List[str]) -> int:
        """Use multi_simulate approach for large batches of alphas."""
        logging.info(f"Using multi_simulate approach for {len(alphas)} alphas")
        
        # Group alphas into pools (chunks of 10 for better management)
        pool_size = 10
        alpha_pools = []
        for i in range(0, len(alphas), pool_size):
            pool = alphas[i:i + pool_size]
            alpha_pools.append(pool)
        
        logging.info(f"Created {len(alpha_pools)} pools of size {pool_size}")
        
        total_successful = 0
        
        for pool_idx, pool in enumerate(alpha_pools):
            logging.info(f"Processing pool {pool_idx + 1}/{len(alpha_pools)} with {len(pool)} alphas")
            
            progress_urls = []
            alpha_mapping = {}  # Map progress URLs to alpha expressions
            
            # Submit all alphas in this pool
            for alpha_idx, alpha in enumerate(pool):
                logging.info(f"Submitting alpha {alpha_idx + 1}/{len(pool)} in pool {pool_idx + 1}")
                
                try:
                    # Generate simulation data
                    simulation_data = {
                        'type': 'REGULAR',
                        'settings': {
                            'instrumentType': 'EQUITY',
                            'region': 'USA',
                            'universe': 'TOP3000',
                            'delay': 1,
                            'decay': 0,
                            'neutralization': 'INDUSTRY',
                            'truncation': 0.08,
                            'pasteurization': 'ON',
                            'unitHandling': 'VERIFY',
                            'nanHandling': 'OFF',
                            'language': 'FASTEXPR',
                            'visualization': False,
                        },
                        'regular': alpha
                    }
                    
                    # Submit simulation
                    simulation_response = self.sess.post('https://api.worldquantbrain.com/simulations', 
                                                       json=simulation_data)
                    
                    # Handle authentication errors
                    if simulation_response.status_code == 401:
                        logging.info("Session expired, re-authenticating...")
                        self.setup_auth(self.credentials_path)
                        simulation_response = self.sess.post('https://api.worldquantbrain.com/simulations', 
                                                           json=simulation_data)
                    
                    if simulation_response.status_code != 201:
                        logging.error(f"Simulation API error for alpha {alpha}: {simulation_response.text}")
                        continue
                    
                    simulation_progress_url = simulation_response.headers.get('Location')
                    if not simulation_progress_url:
                        logging.error(f"No Location header in response for alpha {alpha}")
                        continue
                    
                    progress_urls.append(simulation_progress_url)
                    alpha_mapping[simulation_progress_url] = alpha
                    logging.info(f"Successfully submitted alpha {alpha_idx + 1}, got progress URL: {simulation_progress_url}")
                    
                except Exception as e:
                    logging.error(f"Error submitting alpha {alpha}: {str(e)}")
                    continue
            
            # Monitor progress for this pool
            if progress_urls:
                pool_successful = self._monitor_pool_progress(progress_urls, alpha_mapping)
                total_successful += pool_successful
                logging.info(f"Pool {pool_idx + 1} completed with {pool_successful} successful simulations")
            
            # Wait between pools to avoid overwhelming the API
            if pool_idx + 1 < len(alpha_pools):
                logging.info(f"Waiting 30 seconds before next pool...")
                sleep(30)
        
        logging.info(f"Multi-simulate batch complete: {total_successful} successful simulations")
        return total_successful

    def _monitor_pool_progress(self, progress_urls: List[str], alpha_mapping: Dict[str, str]) -> int:
        """Monitor progress for a pool of simulations."""
        successful = 0
        max_wait_time = 3600  # 1 hour maximum wait time
        start_time = time.time()
        
        while progress_urls and (time.time() - start_time) < max_wait_time:
            logging.info(f"Monitoring {len(progress_urls)} simulations in pool...")
            
            completed_urls = []
            for progress_url in progress_urls:
                try:
                    # Check simulation status
                    sim_progress_resp = self.sess.get(progress_url)
                    
                    # Handle rate limits
                    if sim_progress_resp.status_code == 429:
                        retry_after = sim_progress_resp.headers.get("Retry-After", "60")
                        logging.info(f"Rate limit hit, waiting {retry_after} seconds...")
                        time.sleep(int(float(retry_after)))
                        continue
                    
                    if sim_progress_resp.status_code != 200:
                        logging.error(f"Failed to check progress for {progress_url}: {sim_progress_resp.status_code}")
                        completed_urls.append(progress_url)
                        continue
                    
                    sim_result = sim_progress_resp.json()
                    status = sim_result.get("status")
                    
                    if status == "COMPLETE":
                        alpha_id = sim_result.get("alpha")
                        if alpha_id:
                            # Fetch alpha details
                            alpha_resp = self.sess.get(f'https://api.worldquantbrain.com/alphas/{alpha_id}')
                            if alpha_resp.status_code == 200:
                                alpha_data = alpha_resp.json()
                                alpha_expression = alpha_mapping.get(progress_url, "unknown")
                                
                                self.results.append({
                                    "alpha": alpha_expression,
                                    "result": sim_result,
                                    "alpha_data": alpha_data
                                })
                                
                                fitness = alpha_data.get("is", {}).get("fitness")
                                if fitness is not None and fitness > 0.5:
                                    logging.info(f"Found promising alpha! Fitness: {fitness}")
                                    self.log_hopeful_alpha(alpha_expression, alpha_data)
                                    successful += 1
                        
                        completed_urls.append(progress_url)
                        
                    elif status == "ERROR":
                        logging.error(f"Simulation failed for alpha: {alpha_mapping.get(progress_url, 'unknown')}")
                        completed_urls.append(progress_url)
                    
                    # Handle simulation limits
                    elif "SIMULATION_LIMIT_EXCEEDED" in sim_progress_resp.text:
                        alpha_expression = alpha_mapping.get(progress_url, "unknown")
                        logging.info(f"Simulation limit exceeded for alpha: {alpha_expression}")
                        self.retry_queue.add(alpha_expression)
                        completed_urls.append(progress_url)
                
                except Exception as e:
                    logging.error(f"Error monitoring progress for {progress_url}: {str(e)}")
                    completed_urls.append(progress_url)
            
            # Remove completed URLs
            for url in completed_urls:
                progress_urls.remove(url)
            
            # Wait before next check
            if progress_urls:
                sleep(10)
        
        if progress_urls:
            logging.warning(f"Pool monitoring timeout reached, {len(progress_urls)} simulations still pending")
        
        return successful

    def check_pending_results(self) -> int:
        """Check status of all pending simulations with proper retry handling."""
        completed = []
        retry_queue = []
        successful = 0
        
        for sim_id, info in self.pending_results.items():
            if info["status"] == "pending":
                # Check if simulation has been pending too long (30 minutes)
                if "start_time" not in info:
                    info["start_time"] = time.time()
                elif time.time() - info["start_time"] > 1800:  # 30 minutes
                    logging.warning(f"Simulation {sim_id} has been pending for too long, marking as failed")
                    completed.append(sim_id)
                    continue
                try:
                    sim_progress_resp = self.sess.get(info["progress_url"])
                    logging.info(f"Checking simulation {sim_id} for alpha: {info['alpha'][:50]}...")
                    
                    # Handle rate limits
                    if sim_progress_resp.status_code == 429:
                        logging.info("Rate limit hit, will retry later")
                        continue
                        
                    # Handle simulation limits
                    if "SIMULATION_LIMIT_EXCEEDED" in sim_progress_resp.text:
                        logging.info(f"Simulation limit exceeded for alpha: {info['alpha']}")
                        retry_queue.append((info['alpha'], sim_id))
                        continue
                        
                    # Handle retry-after
                    retry_after = sim_progress_resp.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait_time = int(float(retry_after))  # Handle decimal values like "2.5"
                            logging.info(f"Need to wait {wait_time}s before next check")
                            time.sleep(wait_time)
                        except (ValueError, TypeError):
                            logging.warning(f"Invalid Retry-After header: {retry_after}, using default 5s")
                            time.sleep(5)
                        continue
                    
                    sim_result = sim_progress_resp.json()
                    status = sim_result.get("status")
                    logging.info(f"Simulation {sim_id} status: {status}")
                    
                    # Log additional details for debugging
                    if status == "PENDING":
                        logging.debug(f"Simulation {sim_id} still pending...")
                    elif status == "RUNNING":
                        logging.debug(f"Simulation {sim_id} is running...")
                    elif status not in ["COMPLETE", "ERROR"]:
                        logging.warning(f"Simulation {sim_id} has unknown status: {status}")
                    
                    if status == "COMPLETE":
                        alpha_id = sim_result.get("alpha")
                        if alpha_id:
                            alpha_resp = self.sess.get(f'https://api.worldquantbrain.com/alphas/{alpha_id}')
                            if alpha_resp.status_code == 200:
                                alpha_data = alpha_resp.json()
                                fitness = alpha_data.get("is", {}).get("fitness")
                                logging.info(f"Alpha {alpha_id} completed with fitness: {fitness}")
                                
                                self.results.append({
                                    "alpha": info["alpha"],
                                    "result": sim_result,
                                    "alpha_data": alpha_data
                                })
                                
                                # Check if fitness is not None and greater than threshold
                                if fitness is not None and fitness > 0.5:
                                    logging.info(f"Found promising alpha! Fitness: {fitness}")
                                    self.log_hopeful_alpha(info["alpha"], alpha_data)
                                    successful += 1
                                elif fitness is None:
                                    logging.warning(f"Alpha {alpha_id} has no fitness data, skipping hopeful alpha logging")
                    elif status == "ERROR":
                        logging.error(f"Simulation failed for alpha: {info['alpha']}")
                    completed.append(sim_id)
                    
                except Exception as e:
                    logging.error(f"Error checking result for {sim_id}: {str(e)}")
        
        # Remove completed simulations
        for sim_id in completed:
            del self.pending_results[sim_id]
        
        # Requeue failed simulations
        for alpha, sim_id in retry_queue:
            del self.pending_results[sim_id]
            self.retry_queue.add(alpha)
        
        return successful

    def test_alpha(self, alpha: str) -> Dict:
        result = self._test_alpha_impl(alpha)
        if result.get("status") == "error" and "SIMULATION_LIMIT_EXCEEDED" in result.get("message", ""):
            self.retry_queue.add(alpha)
            return {"status": "queued", "message": "Added to retry queue"}
        return result

    def _test_alpha_impl(self, alpha_expression: str) -> Dict:
        """Implementation of alpha testing with proper URL handling."""
        def submit_simulation():
            simulation_data = {
                'type': 'REGULAR',
                'settings': {
                    'instrumentType': 'EQUITY',
                    'region': 'USA',
                    'universe': 'TOP3000',
                    'delay': 1,
                    'decay': 0,
                    'neutralization': 'INDUSTRY',
                    'truncation': 0.08,
                    'pasteurization': 'ON',
                    'unitHandling': 'VERIFY',
                    'nanHandling': 'OFF',
                    'language': 'FASTEXPR',
                    'visualization': False,
                },
                'regular': alpha_expression
            }
            return self.sess.post('https://api.worldquantbrain.com/simulations', json=simulation_data)

        try:
            sim_resp = submit_simulation()
            
            # Handle authentication error
            if sim_resp.status_code == 401 or (
                sim_resp.status_code == 400 and 
                "authentication credentials" in sim_resp.text.lower()
            ):
                logger.warning("Authentication expired, refreshing session...")
                self.setup_auth(self.credentials_path)  # Refresh authentication
                sim_resp = submit_simulation()  # Retry with new auth
            
            if sim_resp.status_code != 201:
                return {"status": "error", "message": sim_resp.text}

            sim_progress_url = sim_resp.headers.get('location')
            if not sim_progress_url:
                return {"status": "error", "message": "No progress URL received"}

            # Extract real simulation ID from URL: .../simulations/3OGzBs4Ws4DU9NA1e6xarlff
            real_sim_id = sim_progress_url.rstrip('/').split('/')[-1]

            return {
                "status": "success",
                "result": {
                    "id": real_sim_id,
                    "progress_url": sim_progress_url
                }
            }
            
        except Exception as e:
            logger.error(f"Error testing alpha {alpha_expression}: {str(e)}")
            return {"status": "error", "message": str(e)}

    def log_hopeful_alpha(self, expression: str, alpha_data: Dict) -> None:
        """Log promising alphas to a JSON file."""
        log_file = 'hopeful_alphas.json'
        
        # Load existing data
        existing_data = []
        if os.path.exists(log_file):
            try:
                with open(log_file, 'r') as f:
                    existing_data = json.load(f)
            except json.JSONDecodeError:
                print(f"Warning: Could not parse {log_file}, starting fresh")
        
        # Add new alpha with timestamp
        entry = {
            "expression": expression,  # Store just the expression string
            "timestamp": int(time.time()),
            "alpha_id": alpha_data.get("id", "unknown"),
            "fitness": alpha_data.get("is", {}).get("fitness"),
            "sharpe": alpha_data.get("is", {}).get("sharpe"),
            "turnover": alpha_data.get("is", {}).get("turnover"),
            "returns": alpha_data.get("is", {}).get("returns"),
            "grade": alpha_data.get("grade", "UNKNOWN"),
            "checks": alpha_data.get("is", {}).get("checks", [])
        }
        
        existing_data.append(entry)
        
        # Save updated data
        with open(log_file, 'w') as f:
            json.dump(existing_data, f, indent=2)
        
        print(f"Logged promising alpha to {log_file}")

    def get_results(self) -> List[Dict]:
        """Get all processed results including retried alphas."""
        return self.results

    def fetch_submitted_alphas(self):
        """Fetch submitted alphas from the WorldQuant API with retry logic"""
        url = "https://api.worldquantbrain.com/users/self/alphas"
        params = {
            "limit": 100,
            "offset": 0,
            "status!=": "UNSUBMITTED%1FIS-FAIL",
            "order": "-dateCreated",
            "hidden": "false"
        }
        
        max_retries = 3
        retry_delay = 60  # seconds
        
        for attempt in range(max_retries):
            try:
                response = self.sess.get(url, params=params)
                if response.status_code == 429:  # Too Many Requests
                    wait_time = int(response.headers.get('Retry-After', retry_delay))
                    logger.info(f"Rate limited. Waiting {wait_time} seconds before retry...")
                    time.sleep(wait_time)
                    continue
                    
                response.raise_for_status()
                return response.json()["results"]
                
            except Exception as e:
                if attempt < max_retries - 1:
                    logger.warning(f"Attempt {attempt + 1} failed: {str(e)}. Retrying...")
                    time.sleep(retry_delay)
                else:
                    logger.error(f"Failed to fetch submitted alphas after {max_retries} attempts: {e}")
                    return []
        
        return []

def extract_expressions(alphas):
    """Extract expressions from submitted alphas"""
    expressions = []
    for alpha in alphas:
        if alpha.get("regular") and alpha["regular"].get("code"):
            expressions.append({
                "expression": alpha["regular"]["code"],
                "performance": {
                    "sharpe": alpha["is"].get("sharpe", 0),
                    "fitness": alpha["is"].get("fitness", 0)
                }
            })
    return expressions

def is_similar_to_existing(new_expression, existing_expressions, similarity_threshold=0.7):
    """Check if new expression is too similar to existing ones"""
    for existing in existing_expressions:
        # Basic similarity checks
        if new_expression == existing["expression"]:
            return True
            
        # Check for structural similarity
        if structural_similarity(new_expression, existing["expression"]) > similarity_threshold:
            return True
    
    return False

def calculate_similarity(expr1: str, expr2: str) -> float:
    """Calculate similarity between two expressions using token-based comparison."""
    # Normalize expressions
    expr1_tokens = set(tokenize_expression(normalize_expression(expr1)))
    expr2_tokens = set(tokenize_expression(normalize_expression(expr2)))
    
    if not expr1_tokens or not expr2_tokens:
        return 0.0
    
    # Calculate Jaccard similarity
    intersection = len(expr1_tokens.intersection(expr2_tokens))
    union = len(expr1_tokens.union(expr2_tokens))
    
    return intersection / union

def structural_similarity(expr1, expr2):
    """Calculate structural similarity between two expressions"""
    return calculate_similarity(expr1, expr2)  # Use our new similarity function

def normalize_expression(expr):
    """Normalize expression for comparison"""
    # Remove whitespace and convert to lowercase
    expr = re.sub(r'\s+', '', expr.lower())
    return expr

def tokenize_expression(expr):
    """Split expression into meaningful tokens"""
    # Split on operators and parentheses while keeping them
    tokens = re.findall(r'[\w._]+|[(),*/+-]', expr)
    return tokens

def generate_alpha():
    """Generate new alpha expression"""
    generator = AlphaGenerator(
        "./credential.txt", "http://localhost:11434",
        llm_provider=os.environ.get("LLM_PROVIDER", "ollama")
    )
    data_fields = generator.get_data_fields()
    operators = generator.get_operators()
    
    # Fetch existing alphas first
    submitted_alphas = generator.fetch_submitted_alphas()
    existing_expressions = extract_expressions(submitted_alphas)
    
    max_attempts = 50
    attempts = 0
    
    while attempts < max_attempts:
        alpha_ideas = generator.generate_alpha_ideas_with_ollama(data_fields, operators, 5)  # Generate 5 for single alpha
        for idea in alpha_ideas:
            if not is_similar_to_existing(idea, existing_expressions):
                logger.info(f"Generated unique expression: {idea}")
                return idea
                
        attempts += 1
        logger.debug(f"Attempt {attempts}: All expressions were too similar")
    
    logger.warning("Failed to generate unique expression after maximum attempts")
    return None

def main():
    parser = argparse.ArgumentParser(description='Generate and test alpha factors using WorldQuant Brain API with Ollama/Cloud LLM')
    parser.add_argument('--credentials', type=str, default='./credential.txt',
                      help='Path to credentials file (default: ./credential.txt)')
    parser.add_argument('--output-dir', type=str, default='./results',
                      help='Directory to save results (default: ./results)')
    parser.add_argument('--batch-size', type=int, default=10,
                      help='Number of alpha factors to simulate per batch (default: 10)')
    parser.add_argument('--sleep-time', type=int, default=60,
                      help='Sleep time between batches in seconds (default: 60)')
    parser.add_argument('--log-level', type=str, default='INFO',
                      choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
                      help='Set the logging level (default: INFO)')
    parser.add_argument('--ollama-url', type=str, default='http://localhost:11434',
                      help='Ollama API URL (default: http://localhost:11434)')
    parser.add_argument('--ollama-model', type=str, default='deepseek-r1:8b',
                      help='Ollama model to use (default: deepseek-r1:8b for RTX A4000)')
    parser.add_argument('--max-concurrent', type=int, default=5,
                      help='Maximum concurrent simulations (default: 5)')
    parser.add_argument('--llm-provider', type=str, default='ollama',
                      choices=['ollama', 'deepseek', 'openai', 'anthropic'],
                      help='LLM provider: ollama (local), deepseek, openai, anthropic (cloud API)')
    parser.add_argument('--llm-api-key', type=str, default=None,
                      help='Cloud LLM API key (or set LLM_API_KEY / ANTHROPIC_AUTH_TOKEN env var)')
    parser.add_argument('--llm-api-url', type=str, default=None,
                      help='Cloud LLM API URL (default: auto based on provider)')
    parser.add_argument('--no-cache', action='store_true',
                      help='Force re-fetch data fields (ignore 24h cache)')

    args = parser.parse_args()
    
    # Configure logging
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),  # Log to console
            logging.FileHandler('alpha_generator_ollama.log')  # Also log to file
        ]
    )
    
    # Create output directory if it doesn't exist
    os.makedirs(args.output_dir, exist_ok=True)
    
    try:
        # Initialize alpha generator
        generator = AlphaGenerator(
            credentials_path=args.credentials,
            ollama_url=args.ollama_url,
            max_concurrent=args.max_concurrent,
            llm_provider=args.llm_provider,
            llm_api_key=args.llm_api_key,
            llm_api_url=args.llm_api_url
        )
        # Set model name: use provider-specific default if not explicitly overridden
        if args.llm_provider == "ollama":
            generator.model_name = args.ollama_model
            generator.initial_model = args.ollama_model
        else:
            # Cloud provider: use first model in fleet (don't override with ollama default)
            generator.model_name = generator.model_fleet[0]
            generator.initial_model = generator.model_fleet[0]

        # Get data fields and operators once
        print("Fetching data fields and operators...")
        data_fields = generator.get_data_fields(use_cache=not args.no_cache)
        operators = generator.get_operators()

        batch_number = 1
        total_successful = 0

        print(f"Starting continuous alpha mining with batch size {args.batch_size}")
        print(f"Results will be saved to {args.output_dir}")
        if args.llm_provider == "ollama":
            print(f"Using Ollama at {args.ollama_url}")
        else:
            print(f"Using cloud API: {args.llm_provider} | URL: {generator.llm_api_url}")
        
        while True:
            try:
                logging.info(f"\nProcessing batch #{batch_number}")
                logging.info("-" * 50)
                
                # Generate 30 alpha ideas per round (quality over quantity)
                alpha_ideas = generator.generate_alpha_ideas_with_ollama(data_fields, operators, 30)
                logging.info(f"Generated {len(alpha_ideas)} alpha ideas, will process in batches of {args.batch_size}")
                
                # Process alpha ideas in smaller batches for simulation
                total_batch_successful = 0
                batch_successful = 0
                for i in range(0, len(alpha_ideas), args.batch_size):
                    batch = alpha_ideas[i:i + args.batch_size]
                    logging.info(f"Processing batch {i//args.batch_size + 1}/{(len(alpha_ideas)-1)//args.batch_size + 1} ({len(batch)} alphas)")
                    batch_successful = generator.test_alpha_batch(batch)
                    total_batch_successful += batch_successful
                    logging.info(f"Batch {i//args.batch_size + 1} completed: {batch_successful} successful")
                
                total_successful += total_batch_successful
                
                # Perform VRAM cleanup every few batches
                generator.operation_count += 1
                if generator.operation_count % generator.vram_cleanup_interval == 0:
                    generator.cleanup_vram()
                
                # Save batch results
                results = generator.get_results()
                timestamp = int(time.time())
                output_file = os.path.join(args.output_dir, f'batch_{batch_number}_{timestamp}.json')
                with open(output_file, 'w') as f:
                    json.dump(results, f, indent=2)
                
                logging.info(f"Batch {batch_number} results saved to {output_file}")
                logging.info(f"Batch successful: {batch_successful}")
                logging.info(f"Total successful alphas: {total_successful}")
                
                batch_number += 1
                
                # Sleep between batches
                print(f"Sleeping for {args.sleep_time} seconds...")
                sleep(args.sleep_time)
                
            except Exception as e:
                logging.error(f"Error in batch {batch_number}: {str(e)}")
                logging.info("Sleeping for 5 minutes before retrying...")
                sleep(300)
                continue
        
    except KeyboardInterrupt:
        logging.info("\nStopping alpha mining...")
        logging.info(f"Total batches processed: {batch_number - 1}")
        logging.info(f"Total successful alphas: {total_successful}")
        return 0
        
    except Exception as e:
        logging.error(f"Fatal error: {str(e)}")
        return 1

if __name__ == "__main__":
    exit(main())
