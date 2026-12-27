# -*- coding: utf-8 -*-
"""统一入口（同时支持源码运行与打包后的单文件 GameTranslator.exe）："""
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
