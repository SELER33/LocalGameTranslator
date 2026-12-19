# LocalGameTranslator — 本地高速游戏翻译与补丁工具

参照 MTool 的游戏本地化流程思路开发，集 **多显卡自动部署 + 原生原文提取 + HY-MT1.5 本地高速翻译 + Ren'Py / NW.js 无损补丁** 于一体的单文件绿色工具（`GameTranslator.exe`，约 22.7 MB），同时**完全兼容 MTool 导出的 `ManualTransFile.json`（`{原文: 译文}`）格式**。所有文件严格落在程序所在目录内，不污染系统。

## 快速上手（前往 [Releases](https://github.com/SELER33/LocalGameTranslator/releases) 下载 `GameTranslator.exe`）

1. **首次展开**：把 **`GameTranslator.exe`** 放进任意空文件夹双击 → 点击 **「一键展开部署」**，自动识别显卡（NVIDIA CUDA / AMD & Intel Vulkan / CPU）并从最快镜像并发下载推理引擎与 `HY-MT1.5-1.8B` 翻译模型。
2. **方式 A：一键一条龙汉化（适用 Ren'Py / RPG Maker MV&MZ / Tyrano / Twine）**
   - 在第 3 栏选中 **游戏根目录** → 点击 **「一条龙汉化（提取→翻译→打补丁）」**；
   - 自动提取纯净原文（跳过 Ren'Py `tl/` 多语包与 RPGM 插件代码）→ 自动识别游戏第一源语言高速翻译 → 自动注入无损中文补丁并生成 `uninstall_zh_patch.bat` 一键还原脚本；
   - 完成后直接启动游戏即可体验中文版。
3. **方式 B：兼容 MTool 翻译文件（适用所有引擎与加密包）**
   - 直接将 MTool 或其他工具导出的 `ManualTransFile.json` 放入 `00_input\`（或在第 2 栏选择）即可高速翻译；
   - 译文输出至 `50_output\<文件名>.zh.json`，既可一键安装为本地无损补丁，也可按原格式直接导回 MTool 或其他本地化工具使用。
4. **内置说明**：主界面右上角随时点击 **「使用说明书」** 与 **「游戏类型与补丁说明」** 查阅详细操作、术语表写法与还原方式。

## 源码运行 / 批处理入口

```bat
pip install -r requirements.txt
python -m 30_src.gui
```

- **`一键翻译.bat`**：双击翻译 `00_input\` 最新 JSON（或拖放 JSON 到 bat 上）。
- **`安装游戏补丁.bat`**：把游戏根目录拖到 bat 上自动安装无损中文补丁。
- 命令行一条龙示例：`GameTranslator.exe --cli --extract-from "<游戏根目录>"`
