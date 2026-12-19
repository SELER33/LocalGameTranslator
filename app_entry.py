# -*- coding: utf-8 -*-
"""统一入口（同时支持源码运行与打包后的单文件 GameTranslator.exe）：
- 默认启动桌面 GUI
- 传入 --cli 时透传参数至命令行翻译器（如: --cli --scan-only / --cli --extract-from <游戏目录>）
"""
from __future__ import annotations

import importlib
import sys


def main():
    if "--cli" in sys.argv:
        sys.argv.remove("--cli")
        tr = importlib.import_module("30_src.translator")
        tr.main()
    else:
        gui = importlib.import_module("30_src.gui")
        gui.main()


if __name__ == "__main__":
    main()
