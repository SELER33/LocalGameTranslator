# LocalGameTranslator — 本地高速游戏翻译基地车（全程免 MTool 一条龙）

集 **多显卡自动部署 + 原生原文提取 + HY-MT1.5 高速本地翻译 + Ren'Py / NW.js 免 MTool 补丁** 于一体的单文件绿色工具（`GameTranslator.exe`，约 22.7 MB）。所有文件严格落在所在目录内，不污染系统。

## 快速上手（前往 [Releases](https://github.com/SELER33/LocalGameTranslator/releases) 下载 `GameTranslator.exe`）

1. **首次展开**：把 **`GameTranslator.exe`** 放进任意空文件夹双击 → 点 **「一键展开部署」**，自动识别显卡（N 卡 CUDA / A&I 卡 Vulkan / CPU）并从最快国内/国外源并发下载运行引擎与 `HY-MT1.5-1.8B` 模型。
2. **一条龙免 MTool 汉化（推荐，适用 Ren'Py / RPG Maker MV&MZ / Tyrano / Twine）**：
   - 在第 3 栏选中 **游戏根目录** → 直接点击 **「一条龙汉化（提取→翻译→打补丁）」**；
   - 自动提取纯净原文（自动跳过 Ren'Py `tl/` 多语包与 RPGM 插件代码）→ 自动识别第一源语言高速翻译 → 自动打上无损中文补丁并生成 `uninstall_zh_patch.bat`；
   - 完成后直接双击游戏主程序游玩，全程无需打开 MTool。
3. **万能兜底（其他引擎或加密包）**：
   - 仍可在第 2 栏直接导入 MTool 导出的 `ManualTransFile.json` 翻译，再按需安装补丁或导入目标工具。
4. **内置说明书**：主界面右上角随时点击 **「使用说明书」** 与 **「游戏类型与补丁说明」** 查阅详细操作、术语表写法与还原方式。

## 源码运行 / 批处理入口

```bat
pip install -r requirements.txt
python -m 30_src.gui
```

- **`一键翻译.bat`**：双击翻译 `00_input\` 最新 JSON（或拖放 JSON 到 bat 上）。
- **`安装游戏补丁.bat`**：把游戏根目录拖到 bat 上自动安装免 MTool 补丁。
- 命令行一条龙示例：`GameTranslator.exe --cli --extract-from "<游戏根目录>"`
