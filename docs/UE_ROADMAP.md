# Unreal Engine 4 / 5 独立适配路线图

> **状态**：第一期、第二期与第三期（3A + 3B）核心模块已全部完成（`30_src/ue_locres.py`、`30_src/ue_pak.py`、`30_src/ue_repak.py`、`30_src/ue_uasset.py`）。

## 为什么单独拆分
与其他已接入的轻量化引擎相比，Unreal Engine 4/5 作品常见以下工程复杂度：
1. **归档加密与格式差异**：UE4/5 使用 `.pak`（v4–v11）与 IoStore（`.utoc` / `.ucas`），大量商业与独立发行版启用了 Oodle 压缩或 AES-256 加密。
2. **双轨文本来源**：规范项目使用官方本地化表（`.locres`），但相当比例的独立/同人作品将对白直接硬编码在蓝图 `.uasset` 或 `DialogueWave` 中。
3. **字体与打包体积**：未提供 CJK Fallback 的项目需要额外挂载中文字体资产并在 `~mods/_P.pak` 中同路径覆盖。

## 分期计划

### 第一期（已完成）：深度预检 + 未加密 `.pak` / 松散 `.locres` 静态无损汉化（纯 Python）
- `inspect_unreal_project()` 自动分级：`T1_PURE_PYTHON` / `T2_NEEDS_REPAK` / `T2_NEEDS_AES_KEY` / `T3_UASSET_PATCHABLE` / `T3_NO_LOCRES` / `T4_SIGNED_OR_BLOCKED`。
- 解析标准 `.pak` 索引（v4–v11 无加密，含 V8A/V8B 与 None/Zlib/Gzip 解压、多块 `FPakEntry` 动态头读取）定位游戏本体 `*/Localization/*/*.locres`（自动跳过 `Engine/` 内置词条）与可替换字体挂点。
- 实现 `.locres`（v0–v3，保留全部哈希与 RefCount）纯 Python 无损读写器。
- 生成独立的 `~mods/lgt_zh_patch_P.pak`（按原包版本兼容输出 Pak v4 / V8B 无压缩），零改动原始 `.pak`，删除即无损卸载。

### 第二期（已完成）：33Turbo 按需拉取 MIT `repak` + 可选本地 AES Key
- 通过 `33Turbo` + 双重 SHA-256 白名单按需缓存 `trumank/repak`（`v0.2.3`，MIT/Apache-2.0），解锁 Oodle/LZ4/Zstd 解压读取，不增加主程序体积。
- 在 GUI/CLI 提供**仅本地内存使用**的可选 AES-256 Key 输入框（不内置、不联网查询、不写入日志或默认 `config.json`）。

### 第三期（已完成：3A + 3B）：无 `.locres` 游戏资产直读与无损补丁
- **3A（`FText → Game.locres + Game.locmeta`）**：纯 Python 只读扫描 `.uasset/.umap/.uexp` 中的 `FText(HistoryType=Base + 32 位 GUID Key)` 三元组（自动过滤单字符、版本号、占位词与内部标识符），按精确 UE `FCrc::StrCrc32` 合成 `<Project>/Content/Localization/Game/Game.locmeta` 及 `<culture>/Game.locres`（同时写入 `zh-Hans/Game.locres`），零改写原资产。
- **3B（`DialogueWave` 精准补丁）**：对单导出对象 `DialogueWave` 的 `SpokenText`（`StrProperty`）执行精准二进制替换（UTF-16LE 中文写回），同步更新 `PropertySize`、`SerialSize` 与 `BulkDataStartOffset`，自动归一化分卷 `mount_point` 写入同一个 `~mods/lgt_zh_patch_P.pak`。
- 未来可选方向：仅针对纯 `FString` 硬编码蓝图或严格 UE5 IoStore 容器按真实样本再评估实验性运行时方案（如 UE4SS），绝不默认内置第三方二进制。
