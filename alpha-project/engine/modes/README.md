# 八大运行模式

## 目录结构

```
modes/
├── __init__.py      # 模块导出
├── base.py          # IEngineMode 抽象接口 + ModeDispatcher 分发器
├── generate.py      # Generate 模式 — 主搜索
├── sweep.py         # Sweep 模式 — 参数扫荡
├── mutate.py        # Mutate 模式 — 字段变异
├── evolve.py        # Evolve 模式 — 结构进化
├── tune.py          # Tune 模式 — 参数调优
├── pipeline.py      # Pipeline 模式 — 全自主流水线
├── retry_oos.py     # RetryOos 模式 — OOS 重试
├── migrate.py       # Migrate 模式 — 数据迁移
└── README.md        # 本文件
```

## 使用方法

### 新版入口 (推荐)

```bash
cd alpha-project/engine
python run.py generate    # 主搜索模式
python run.py sweep       # 参数扫荡
python run.py mutate      # 字段变异
python run.py evolve      # 结构进化
python run.py tune        # 参数调优
python run.py pipeline    # 全自主流水线
python run.py retry_oos   # OOS 重试
python run.py migrate     # 数据迁移
```

### 旧版入口 (兼容)

```bash
python 5.23.py generate   # 仍然可用
```

## 模式说明

### 1. Generate — 主搜索模式
- **核心**: LLM 生成 + 模板生成 + 知识库驱动
- **流程**: 逐代生成 → 静态验证 → IS 模拟 → OOS 检查 → 归因持久化
- **特点**: 反馈收集、负面知识库、智能字段选择

### 2. Sweep — 参数扫荡模式
- **核心**: 对优质种子进行系统化参数扫描
- **Phase A**: 中性化阶梯 (NONE → MARKET → SECTOR → INDUSTRY → SUBINDUSTRY)
- **Phase B**: Decay + Truncation 联合扫描

### 3. Mutate — 字段变异模式
- **核心**: 智能基因替换
- **同子类别替换**: 保留 Alpha 逻辑
- **跨子类别替换**: 探索新组合

### 4. Evolve — 结构进化模式
- **核心**: 高阶结构包装
- **Phase 1**: 单壳包装 (zscore/rank/winsorize/ts_backfill)
- **Phase 2**: 双层包装

### 5. Tune — 参数调优模式
- **核心**: 系统化参数优化
- **Phase 1**: 极值处理 (rank 包裹 + 截断)
- **Phase 2**: 中性化阶梯
- **Phase 3**: Decay 校准
- **Phase 4**: 组合最佳

### 6. Pipeline — 全自主流水线
- **核心**: 自动串联全部模式
- **每轮必跑**: Generate + Sweep
- **每 3 轮**: Tune
- **每 5 轮**: Mutate + Evolve

### 7. RetryOos — OOS 重试模式
- **核心**: 重试因 OOS 数据不可用而被拦截的因子
- **检查**: Sharpe 衰减 < 70%, Fitness 衰减 < 50%

### 8. Migrate — 数据迁移模式
- **核心**: CSV 迁移到 SQLite
- **内容**: 漏斗 + 种子 + 归因信息

## 架构设计

### 策略模式
所有模式实现 `IEngineMode` 接口：

```python
class IEngineMode(ABC):
    @abstractmethod
    def execute(self) -> None:
        ...
```

### 延迟导入
`ModeDispatcher` 使用延迟导入，避免启动时加载所有模式：

```python
class ModeDispatcher:
    REGISTRY = {
        'generate': 'modes.generate.GenerateMode',
        'sweep': 'modes.sweep.SweepMode',
        # ...
    }

    @classmethod
    def _load_mode_class(cls, mode_name: str):
        # 动态导入，只在需要时加载
        ...
```

### 依赖关系

```
run.py
  └── modes/__init__.py
        └── modes/base.py (IEngineMode, ModeDispatcher)

modes/generate.py ─┐
modes/sweep.py     │
modes/mutate.py    ├──→ alpha_search.py (核心逻辑)
modes/evolve.py    │
modes/tune.py      │
modes/pipeline.py  │
modes/retry_oos.py │
modes/migrate.py ──┘
```

## 新增模式

1. 创建 `modes/new_mode.py`:

```python
from .base import IEngineMode

class NewMode(IEngineMode):
    def execute(self):
        # 实现逻辑
        ...
```

2. 在 `modes/base.py` 注册:

```python
REGISTRY = {
    # ...
    'new_mode': 'modes.new_mode.NewMode',
}
```

3. 使用:

```bash
python run.py new_mode
```
