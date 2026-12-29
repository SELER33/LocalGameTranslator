# LocalGameTranslator — 单文件就地展开的本地无审查游戏翻译工具

[![CI Tests](https://github.com/SELER33/LocalGameTranslator/actions/workflows/ci.yml/badge.svg)](https://github.com/SELER33/LocalGameTranslator/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/SELER33/LocalGameTranslator)](https://github.com/SELER33/LocalGameTranslator/releases)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

> **一个 23 MB 的独立 EXE，放进任意空文件夹双击即可“像基地车一样就地展开”整套本地翻译工作站。**
> 无需配置 Python / CUDA 环境，不往 C 盘或注册表写垃圾文件；全部翻译均在你的电脑本地离线完成，**无内容审查、无拒答、无字数收费、不上传任何文本**，并内置**桥接式 Unity 实时去马赛克、rpg作弊游戏工具箱**等可选扩展能力。

---

## 为什么选择它？

- **2.0.0 现代化五页侧栏工作台**：深蓝灰扁平化桌面界面，左侧导航支持 `Ctrl+1` 至 `Ctrl+5` 快速切换「游戏汉化 / 文件翻译 / Android 打包 / 游戏工具 / 运行环境」，跨页自动同步游戏目录并保留输入状态；底部集成实时百分比进度条、动态「停止 / 取消」按钮与可折叠、支持一键复制及「跟随最新」的运行日志面板。
- **单文件就地展开（基地车模式）**
  下载单个 `GameTranslator.exe` 放入任意空文件夹并运行，点击「一键展开部署」，程序会自动检测你的显卡（NVIDIA / AMD / Intel 或纯 CPU）与当前分区可用磁盘空间，从最快节点拉取对应加速组件与本地翻译模型，并全部安放在当前文件夹内。界面内置**防误触三连击进入的「迁移 / 卸载」管理面板**，支持一键转移硬盘、极速打包便携转移包或安全卸载，零系统残留。
- **纯本地离线 · 无审查、无拒答、零隐私外泄**
  默认内置专用翻译模型 `HY-MT1.5-1.8B`，100% 运行在本机硬件上(首次使用需要进行下载，默认使用本作者自行编写的33Turbo高速下载器)：
  - **无云端内容审查**：对口语对白、激烈冲突、成人向剧情均正常直译，不会出现在线大模型常见的“抱歉，我无法翻译此类内容”拒答或篡改语义；
  - **完全离线隐私**：文本不出本机，不依赖联网账号，也没有 Token 费用与调用频率限制；
  - **高速吃满显存**：自动按本机空闲显存分配并发与短句微打包（主流笔记本显卡约 2,000–4,500 句/分钟，万字作品几分钟翻完，质量碾压在线翻译(bing或google翻译)）。
- **省心的自动识别与保护机制**
  自动识别作品第一源语言（英 / 日 / 韩 / 俄等），跳过自带的多语副包与程序代码，严格保护变量与排版标签不被译坏；内置断点续传，随时暂停不丢进度。
- **兼容 MTool 工作流，完整兼容其翻译文件**
  既支持对常见作品直接一键进行「提取原文 → 本地翻译 → 写入无损中文补丁」流程，也完整兼容 MTool 导出的 `ManualTransFile.json`（`{原文: 译文}`）格式，可无缝衔接外部导出与回填流程，但本程序输出的翻译补丁无需启动翻译程序即可默认直接使用。

---

## 推荐硬件与预留空间

> **最低甜点硬件推荐（性价比起步）**：**NVIDIA 6 GB 显存显卡**（如 `GTX 1660 Super 6G` / `RTX 2060 6G`）+ 任意 4 核以上 CPU + `16 GB` 内存 + 预留 **5 GB** SSD 空间。达到此门槛即可稳跑 **`CUDA + Q8_0` 高精度模式**（约 1,800–2,800 句/分钟，1 万句作品约 4–6 分钟翻完，比纯 CPU 快 20 倍以上）；若为 `RTX 4060 8G` / `RTX 3060 12G` 等主流 8 GB+ N 卡则可轻松拉满 64 并发槽（约 3,000–4,500 句/分钟），更高端显卡对 1.8B 本地翻译的边际收益已明显递减。

| 使用档位 | 适用配置（参考显卡 / 处理器） | 参考翻译速度 | 展开后实际占用 | 推荐预留磁盘空间 |
| :--- | :--- | :--- | :--- | :--- |
| **最低甜点（性价比推荐）** | NVIDIA `GTX 1660 Super 6G` / `RTX 2060 6G`（CUDA + `Q8_0`） | 约 1,800–2,800 句/分 | 约 3.5 GB（首次解压峰值约 4.1 GB） | **至少 5 GB** |
| **主流满血甜点** | NVIDIA `RTX 4060 8G` / `RTX 3060 12G` 及以上（CUDA + `Q8_0`） | 约 3,000–4,500+ 句/分 | 约 3.5 GB（首次解压峰值约 4.1 GB） | **至少 5 GB** |
| **A 卡 / 核显 / 轻度 CPU** | AMD/Intel 独显（如 `RX 6600` Vulkan）或纯 6 核 CPU（如 `i5-10500`）+ `Q4_K_M` | 独显约 1,200–2,200 句/分；纯 CPU 约 50–100 句/分 | 约 1.6 GB（首次解压峰值约 1.9 GB） | **至少 3 GB** |

> 提示：
> - 所有模型、推理引擎、断点缓存与译文输出均严格存放在 `GameTranslator.exe` 所在文件夹内，请将该文件夹放在预留空间充足的磁盘分区（任意磁盘）。首次部署前程序会自动检测当前分区可用空间，空间不足时会提前中文提示。
> - 若为纯 CPU 轻薄本且需要翻译 **1 万–3 万句以上**大型作品，可直接在主界面配置 **外部 OpenAI 兼容 API(如 deepseek)** 免部署加速。

---

## 三步快速上手

前往 [Releases 页面](https://github.com/SELER33/LocalGameTranslator/releases) 下载最新版 **`GameTranslator.exe`**（仅此一个文件）：

1. **就地展开环境（仅首次）**
   将 `GameTranslator.exe` 放进一个预留空间充足的空白文件夹双击打开 → 点击 **「一键展开部署」**，等待自动匹配显卡、检测磁盘空间并完成组件与模型展开。
2. **开始翻译（两种方式任选）**
   - **一键式全自动**：在「游戏汉化」页选择目标作品文件夹 → 点击 **「一键汉化」**，完成后直接启动即可游玩。
   - **导入 JSON 翻译**：将已导出的 `ManualTransFile.json`（或其他 `{原文: 原文}` JSON）放入 `00_input\` 或直接浏览选中 → 点击 **「开始翻译」**，译文输出在 `50_output\*.zh.json`，可一键安装无损补丁或按原格式导回 MTool。
3. **随时无损还原**
   补丁默认不破坏原文件并自动备份，随时可在软件内点击 **「卸载补丁」** 或运行目标目录下的 `uninstall_zh_patch.bat` 一键恢复原版。

### 展开后的目录一览（严格自包含在程序目录内）
```text
你的文件夹/
├── GameTranslator.exe   # 主程序（基地车核心）
├── 00_input/            # 待翻译原文 JSON
├── 10_model/            # 本地翻译模型权重（HY-MT1.5）
├── 20_env/              # 自动匹配的本地显卡加速引擎与运行缓存
├── 40_work/             # 按文件隔离的翻译断点缓存
├── 50_output/           # 译文 .zh.json 与便携补丁包
├── 60_logs/             # 翻译报告、抽样对照与异常复核清单
├── config.json          # 运行配置
└── glossary.json        # 自定义人名/专有名词术语表
```

---

## 内置实用功能

- **桥接式 Unity 游戏实时去马赛克（可选 · 图形化一键热切换）**
  在「游戏工具」页提供轻量化下拉开关（默认关闭），通过**桥接模式**按需从上游官方源（`UniversalUnityDemosaics`）经 SHA-256 强校验拉取至本地 `20_env\unity_runtime\`（本仓库与 EXE 本体零内置第三方 GPL 二进制，协议完全隔离）：
  - **自动识别架构**：Mono 游戏支持 6 种去码方案（`DumbRenderer` / `CombinedMesh` / `Live2D MaterialReplace` / `ShaderReplace` / `CubismModel` / `DumbType`）图形化一键热切换，IL2CPP 游戏自动适配 `net6` 版本；
  - **自动补齐与无损卸载**：若目标 Unity 游戏尚未安装 BepInEx，会自动无损补齐框架；全部文件登记至 `zh_patch_manifest.json`，点击「卸载补丁」一键还原且绝不误删玩家原有 Mod；
  - **生效范围说明**：仅对 Unity 实时渲染叠加的马赛克层（3D 遮罩、Shader/Material、Live2D Cubism 层）有效，对已写死在 2D CG 原图中的像素马赛克无效。
- **硬盘迁移 / 便携打包 / 一键卸载**：在「运行环境」页**点击「管理本地文件」**进入管理窗口：
  - **一键跨盘迁移**：跳过临时缓存，将程序、模型、加速引擎与译文直接无损复制到新硬盘/新文件夹，免去重新下载；
  - **极速打包转移包（`.zip`）**：以 0 压缩率 + ZIP64 在 5–10 秒内打成单个便携包，拷进 U 盘或换电脑解压即用；
  - **白名单安全卸载**：严格按白名单清理本工具文件，绝不误删桌面/下载区其他个人文件；默认保留 `50_output\` 译文与 `glossary.json` 术语表，也支持彻底清除。
- **译文校对、自动补译与一键热更新**：内置轻量校对窗口，自动识别源语言，支持按「异常警告 / 占位符问题 / 疑似未翻 / 关键字」快速筛查，并支持一键**「自动翻译当前条 / 自动翻译全部异常条」**（调用本地 HY-MT1.5 或已配置的外部 API 单条精翻），改完一键热更新到目标目录，无需重新翻译全文。
- **通用明文 / 多语言包翻译引擎（Phase 1 · 小众与自研游戏）**：在「游戏工具」页内置 **`通用明文 / 语言包工具...`**（纯 Python 标准库，零额外依赖），自动探测 `content/data/Localization/source`、`locales`、`i18n` 与内置 CJK 字体；覆盖 **`.json` / `.csv` / `.tsv` / `.po` / `.pot` / `.ini` / `.cfg` / `.lang` / `.properties` / `.xml` / `.resx` / `.yaml` / `.yml`** 结构化格式及 **`.scene` / `.yarn` / `.ink` / `.dlg`** 轻量明文剧本（严格保留原编码、无 BOM UTF-8 与 Unix `LF` 换行，自动提取 `[cast]` 说话人别名并保护占位符），支持导出独立中文 **`.zip` 语言包 / 目录**（自动将 `manifest.json` 更新为 `zh-Hans`）或原地无损覆写（自动 `.zh_bak` 备份与主界面一键还原）。
- **内置 RPG 数据修改箱与离线存档修改器（可选，默认关闭）**：
  - **游戏内悬浮修改箱**（纯自研 `MITNC-1.0`）：支持 **RPG Maker MV / MZ**（PC 与 Android APK 双端通用：金币、全员状态、无敌/秒杀、穿墙、移速、禁遇敌、角色属性、物品/装备搜索增减、开关/变量读写，自动走词典显示中文名）、**Twine / SugarCube**（`State.variables` 搜索与实时修改）以及 **Ren'Py**（PC 与 APK 注入双端通用：解锁开发者控制台 `Shift+O` 并挂载 `store` 变量修改面板）；所有注入文件均随「卸载补丁」无损清除。
  - **RPG 存档修改箱（离线 GUI）**：纯 Python 无损读写 MV `.rpgsave`（LZString Base64）与 MZ `.rmmzsave`（zlib），支持修改金币、角色属性、物品/武器/防具、开关与变量，保存前强制保留首次原始备份 `.orig.bak` 并支持一键还原。
  - **Unity 通用字段检查器桥接（可选 · GPL-3.0 外部按需拉取）**：复用去码插件同款 `33Turbo v1.6.1` + SHA-256 白名单桥接机制，可选按需部署 **`RuntimeUnityEditor v6.3.2.2`**（轻量，约 710 KB，按 `F12` 呼出）或 **`UnityExplorer v4.13.6`**（支持 IL2CPP/Unity 6 强搜索，约 3.4 MB，按 `F7` 呼出），登记至 `zh_patch_manifest.json` 随卸载补丁一键还原且绝不内置 GPL 二进制；注意这两款工具为通用对象/字段检查器，需按对象名或字段名定位数值，并非特定游戏专属修改器。
- **轻量化 APK 译文注入（一期：Ren'Py / RPGM WebView）**：支持将电脑端译好的 `.zh.json` 直接注入并重签名到 Ren'Py 与 RPG Maker MV/MZ / Tyrano / Twine HTML5 WebView APK。全程**纯 Python 零 Java / 零 Android SDK 依赖**，安卓端**自动使用手机系统默认字体**（不捆绑外挂字库），内置纯 Python `zipalign`（`.so` 4K 页对齐）与 **v1 + v2 双签名**（覆盖安装需保持包名和签名一致，存档兼容性取决于游戏）。
- **版本升级增量翻译**：作品发布新版本时，在「文件翻译」页选入旧版 `.zh.json`，自动复用全部旧译文，仅翻译新增和改动句子，几秒完成升级。
- **上下文增强模式**：可选开启「说话人 + 前文滑窗」模式，提升人物口吻、称谓与长剧情连贯性。
- **自定义术语表**：在 `glossary.json` 中固定人名、地名与固定短语，保持全文称呼统一。
- **可选外接 API 混合模式**：默认 100% 本地离线；有进阶需求的用户也可选配本地 Ollama / LM Studio 或其他 OpenAI 兼容接口，仅对极少数本地校验失败的疑难句做二段精修（`hybrid`）或全程外接（`external`）。
- **内置使用说明**：软件右上角随时可打开「使用说明书」与「支持类型说明」。

---

## 支持的作品格式与兼容范围

- **开箱即用全流程（提取 + 本地翻译 + 无损补丁 · 全引擎黑体锚定）**：Ren'Py、RPG Maker MV / MZ、TyranoBuilder、Twine / SugarCube、Kirikiri / KAG（未加密剧本）、Wolf RPG（已解包数据）、**Unity（Mono / IL2CPP，兼容 Unity 6）**。
  - **Unity 原生全链路**：纯 Python 直接只读提取 `.bundle` / `data.unity3d` / `.assets` / `Assembly-CSharp.dll` / `global-metadata.dat`；打补丁时自动识别 Mono/IL2CPP、x64/x86 与 Unity 版本号，按需拉取经 SHA-256 强校验的官方 `BepInEx` + `XUnity.AutoTranslator 5.6.4` 缓存至 `20_env\unity_runtime\`，自动保留原有 Mod、写入纯离线黑体配置（`OverrideFont=SimHei` + `FallbackFontTextMeshPro=SimHei` 或 `20_env\fonts\` 中匹配版本的黑体 TMP SDF 资源包），并内置轻量可选的 **Unity 实时去码插件管理**（按需从上游 `UniversalUnityDemosaics` 校验拉取，支持图形化一键热切换与清单无损卸载，不内置 GPL 二进制）。
- **提取与专用格式导出**：RPG Maker XP / VX / VX Ace（无损读取并导出外挂黑体挂钩脚本与词典）。
- **通用文件兼容**：所有其他引擎或加密封包，只要通过 MTool 等工具导出为标准 `{原文: 原文}` JSON，均可导入本工具高速离线翻译。

---

## 安全与开源透明

- **实验性 Win 版转 APK（仅第一梯队 HTML5 系）**：支持将 **独立 Twine / RPG Maker MV & MZ（NW.js）/ TyranoBuilder / 通用 HTML5** 打包为独立 APK（可选同步注入 `.zh.json` 译文，若 PC 游戏目录已安装中文补丁 `zh_patch.json` / `zh_patch_data.js` 则**自动检测并内嵌到 APK**；内置增强版折叠虚拟手柄：支持箭头 / WASD 十字方向键切换、确定 / 取消 / Z / X、冲刺（Shift）与快进（Ctrl）锁定开关、空格 / Tab 及可展开 22 键扩展栏与透明度调节；自动改写唯一包名、大小写索引、Web 模式存档垫片与 v1/v2 双签名）。暂不支持 Unity/Wolf/Kirikiri/RPGM XP-VX-Ace；**Ren'Py 游戏强烈建议上传官方安卓 APK 到电脑使用「注入到 APK...」**。
  - **译文选择**　自动继承按网页目录 JSON、游戏目录 JSON、网页目录 JS、游戏目录 JS 的顺序选择首份有效补丁。也可从下拉框选取其他候选或浏览文件。清空后转为“不含译文”。自动模式发现的补丁全部无效时会停止并提示。
  - **手柄 1.2.0**　点“键”展开手柄。方向区支持滑动换向，长按“更多”可将右侧六个普通按钮改为字母或数字，也可恢复默认。按键映射、方向模式和透明度随当前应用保存。
  - **离线和更新**　可选择本地壳模板。转换结果会列出实际壳版本、包名和译文数量。旧壳可能缺少新版手柄。重新打包请保留原游戏路径、应用名及签名密钥，先备份存档。打包成功后仍需在手机上检查首屏、按键和存读档。
- **下载文件强校验与 33Turbo 无感加速**：所有下载阶段（模型与 `llama.cpp` 展开、Unity 运行库及可选插件拉取）均优先通过按需引导的 **`33Turbo v1.6.1`** 纯 CLI 静默加速引擎执行多连接多镜像下载并实时联动界面进度条（严禁弹黑窗、不写注册表、不驻留后台服务；不可用时自动无缝回退内置多线程下载器）。所有下载组件均强制通过内置官方 SHA-256 校验白名单，任何校验失败立即删除拒绝运行，解压全程防路径穿越。
- **本机操作安全**：所有读写均限制在目标目录范围内；卸载补丁与卸载工作区均严格按白名单执行，完整支持中文/日文等非英文路径。
- **云端公开可重现构建**：每次发布均由 GitHub Actions 从公开源码直接编译生成 `GameTranslator.exe` 并附带 `SHA256SUMS.txt` 与构建流水线溯源链接（无 UPX 加壳，显著减少杀毒软件误报）。

---

## 开发者：源码运行、命令行与自行编译

```bat
:: 安装依赖并启动图形界面（亦可直接双击根目录 Launch.bat）
pip install -r requirements.txt
python app_entry.py

:: 命令行常用示例（源码与打包版 EXE 参数一致）
python app_entry.py --cli --scan-only
python app_entry.py --cli --extract-from "<目标目录>"
python app_entry.py --cli --reuse-from "50_output\old.zh.json" --context-mode
GameTranslator.exe --cli --extract-from "<目标目录>"

:: 运行全部单元测试
python -m unittest discover -s tests -v

:: 从源码重现单文件 EXE（Nuitka 原生编译，无 UPX）
pip install nuitka zstandard ordered-set
python build_exe.py --version 2.2.2
```

## 许可协议
本项目采用 [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)（SPDX: `LicenseRef-MITNC-1.0`，源自 [`the-shop/mitnc`](https://github.com/the-shop/mitnc)）。在保留 MIT 宽松使用、修改、分发与商用权限的基础上，明确排除 Anthropic, PBC 及其关联方与 Claude 相关系统/训练管线的任何使用权。
