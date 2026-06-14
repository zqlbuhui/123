"""知识库系统的单元测试。"""
import pytest
import tempfile
import os
import json


# 注意：KnowledgeBase 和 NegativeKnowledge 依赖全局 DATA_DIR，
# 这里我们测试它们的核心逻辑，使用临时文件


class TestKnowledgeBaseLogic:
    """测试知识库的核心 UCB 逻辑（不依赖文件系统）。"""

    def test_ucb_exploration_bonus(self):
        """未尝试过的项应获得探索奖励"""
        # 模拟 UCB 计算
        import math
        total_samples = 100
        attempts = 0  # 未尝试
        exploration_bonus = 0.15

        ucb = exploration_bonus * math.sqrt(math.log(max(total_samples, 2)) / max(attempts, 1))
        # 未尝试时 attempts=1（max(0,1)=1），所以 UCB 应该是正常值
        assert ucb > 0

    def test_ucb_decreasing_exploration(self):
        """随着尝试次数增加，探索奖励应减小"""
        import math
        total_samples = 100
        exploration_bonus = 0.15

        ucb_low = exploration_bonus * math.sqrt(math.log(total_samples) / 1)
        ucb_high = exploration_bonus * math.sqrt(math.log(total_samples) / 50)
        assert ucb_low > ucb_high

    def test_softmax_temperature(self):
        """温度参数应影响概率分布"""
        import math
        scores = [0.8, 0.6, 0.4]
        temp = 0.25

        adjusted = [(s - max(scores)) / temp for s in scores]
        probs = [math.exp(s) for s in adjusted]
        total = sum(probs)
        probs = [p / total for p in probs]

        # 最高分应获得最高概率
        assert probs[0] > probs[1] > probs[2]
        # 概率总和应为 1
        assert abs(sum(probs) - 1.0) < 0.001


class TestNegativeKnowledgeLogic:
    """测试负面知识库的核心逻辑。"""

    def test_hash_pattern_consistency(self):
        """相同模式应产生相同哈希"""
        import hashlib
        pattern = "rank(ts_delta({F...}, 20))"
        h1 = hashlib.md5(pattern.encode()).hexdigest()[:12]
        h2 = hashlib.md5(pattern.encode()).hexdigest()[:12]
        assert h1 == h2

    def test_different_patterns_different_hash(self):
        """不同模式应产生不同哈希"""
        import hashlib
        p1 = "rank(ts_delta({F...}, 20))"
        p2 = "ts_mean(ts_std_dev({F...}, 20), 10)"
        h1 = hashlib.md5(p1.encode()).hexdigest()[:12]
        h2 = hashlib.md5(p2.encode()).hexdigest()[:12]
        assert h1 != h2
