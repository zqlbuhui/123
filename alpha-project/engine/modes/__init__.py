# modes/__init__.py
"""八大运行模式模块"""

from .base import IEngineMode, ModeDispatcher

__all__ = [
    'IEngineMode',
    'ModeDispatcher',
]

# 注意：具体模式类通过 ModeDispatcher._load_mode_class() 延迟导入
# 避免启动时加载所有模式，减少依赖冲突
