"""pytest 共享 fixtures。"""
import sys
import os

# 将 engine 目录加入 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
