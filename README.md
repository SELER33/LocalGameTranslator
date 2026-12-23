# LocalGameTranslator — 本地高速游戏翻译与补丁工具

[![CI Tests](https://github.com/SELER33/LocalGameTranslator/actions/workflows/ci.yml/badge.svg)](https://github.com/SELER33/LocalGameTranslator/actions/workflows/ci.yml)

参照 MTool 的游戏本地化流程思路开发，集 **多显卡自动部署 + 原生原文提取 + HY-MT1.5 本地高速翻译 + Ren'Py / NW.js 无损补丁** 于一体的单文件绿色工具，同时**完整兼容 MTool 导出的 `ManualTransFile.json`（`{原文: 译文}`）格式**。所有文件严格落在程序所在目录内，不污染系统。

## 快速上手（前往 [Releases](https://github.com/SELER33/LocalGameTranslator/releases) 下载 `GameTranslator.exe`）

1. **首次展开**：把 **`GameTranslator.exe`** 放进任意空文件夹双击 → 点击 **「一键展开部署」**，自动识别显卡（NVIDIA CUDA / AMD & Intel Vulkan / CPU），从最快源分片断点下载推理引擎与 `HY-MT1.5-1.8B` 模型，并强制通过官方 **SHA-256 哈希校验** 与 **防 Zip Slip 安全解压**。
2. **方式 A：一键一条龙汉化（适用 Ren'Py / RPG Maker MV&MZ&XP-VX-Ace / Kirikiri / Tyrano / Twine / Wolf RPG / Unity）**
   - 在第 3 栏选中 **游戏根目录** → 点击 **「一条龙汉化（提取→翻译→打补丁）」**；
   - 自动提取纯净原文（跳过 Ren'Py `tl/` 多语包、RPGM `@note`/插件代码，并生成侧车说话人元数据）→ 自动识别游戏第一源语言高速翻译 → 自动注入无损中文补丁；
   - 随时可在界面点击 **「卸载补丁」**（纯 Python 安全还原，不执行游戏目录外部脚本）或双击游戏目录内的 `uninstall_zh_patch.bat` 一键还原。
3. **方式 B：兼容 MTool 翻译文件（适用所有引擎与加密包）**
   - 直接将 MTool 导出的 `ManualTransFile.json` 放入 `00_input\`（或在第 2 栏选择）即可高速翻译；
   - 译文输出至 `50_output\<文件名>.zh.json`，既可一键安装为本地无损补丁（含 Unity BepInEx + XUnity.AutoTranslator 词典格式），也可按原格式直接导回 MTool 使用。
4. **进阶工作流（P1 已内置）**
   - **译文校对与一键热更新**：点击「译文校对与热更新」，按占位符警告 / 重试失败 / 译文长度异常 / 疑似未翻 / 关键字快速精修，保存后秒级热更新到已打补丁的游戏目录；
   - **增量翻译与版本升级迁移**：在第 2 栏选入旧版 `.zh.json`（或 CLI `--reuse-from`），仅翻译新增与改动句，快速完成游戏大版本更新汉化；
   - **说话人与滑窗上下文增强**：勾选「上下文增强模式」（或 CLI `--context-mode`），自动携带说话人与前文 2 句上下文，提升人物口吻与人称连贯性；
   - **外部 OpenAI 兼容 API 混合模式**：支持本地 Ollama / LM Studio / vLLM / 云端 OpenAI 兼容接口，可设为 `hybrid`（仅对本地质检失败的疑难长句二段精修）或 `external`（全程外接）。
5. **内置说明**：主界面右上角随时点击 **「使用说明书」** 与 **「游戏类型与补丁说明」** 查阅详细操作、术语表写法与还原方式。

## 安全与透明度设计
- **供应链强校验**：`30_src/deployer.py` 内置官方 `llama.cpp` 与 `HY-MT1.5-1.8B` SHA-256 白名单，任何镜像或代理下载的文件均先验哈希、校验不通过立即删除拒绝执行，解压全程防 Zip Slip / 符号链接穿越。
- **本机路径安全**：解析 NW.js `package.json` 的 `main` 字段时严格校验路径不可逃逸游戏目录；GUI 卸载全程采用纯 Python 实现，不静默执行目标目录中的 `.bat`；支持任意中文/日文等非 ASCII 游戏路径。
- **公开可重现构建**：提供 `app_entry.py`、`build_exe.py` 与 `.github/workflows/release.yml`，可由公开源码一键重现 `GameTranslator.exe`。

## 源码运行 / 命令行与批处理

```bat
:: 安装依赖
pip install -r requirements.txt

:: 启动图形界面（与直接双击 GameTranslator.exe 等效）
python app_entry.py

:: 命令行模式（源码与打包版 exe 参数完全一致）
python app_entry.py --cli --scan-only
python app_entry.py --cli --extract-from "<游戏根目录>"
python app_entry.py --cli --reuse-from "50_output\old_v1.zh.json" --context-mode
python app_entry.py --cli --api-mode hybrid --api-url "http://127.0.0.1:11434/v1" --api-model "qwen2.5:7b"
GameTranslator.exe --cli --extract-from "<游戏根目录>"

:: 批处理入口（支持拖放 JSON 或直接传命令行参数）
一键翻译.bat
一键翻译.bat --scan-only
安装游戏补丁.bat "<游戏根目录>"
```

## 运行测试与从源码构建 EXE

```bat
:: 运行全部单元测试
python -m unittest discover -s tests -v

:: 从源码重现单文件 GameTranslator.exe（Nuitka 原生编译，无 UPX）
pip install nuitka zstandard ordered-set
python build_exe.py --version 1.2.1.0
```

## 开源协议
本项目基于 [MIT License](LICENSE) 开源。
