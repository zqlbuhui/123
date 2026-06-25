#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Alpha 搜索引擎 — 新版主入口

使用方法:
  python run.py generate    # 主搜索模式
  python run.py sweep       # 参数扫荡
  python run.py mutate      # 字段变异
  python run.py evolve      # 结构进化
  python run.py tune        # 参数调优
  python run.py pipeline    # 全自主流水线
  python run.py retry_oos   # OOS 重试
  python run.py migrate     # 数据迁移

兼容旧版:
  python 5.23.py generate   # 仍然可用
"""

import sys
import os

# 确保当前目录在路径中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modes import ModeDispatcher


def main():
    """主入口"""
    mode = sys.argv[1].lower() if len(sys.argv) > 1 else "generate"

    # 加载缓存和黑名单
    from alpha_search import _load_sim_cache, _load_field_blacklist
    _load_sim_cache()
    _load_field_blacklist()

    # 分发执行
    dispatcher = ModeDispatcher()
    dispatcher.dispatch(mode)


if __name__ == "__main__":
    main()
