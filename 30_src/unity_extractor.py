# -*- coding: utf-8 -*-
"""纯 Python 原生 Unity 二进制文本提取器（零 C 扩展重依赖，只读无执行）。

支持架构与格式：
1. UnityFS 归档（.bundle Addressables 资源包 / data.unity3d，含纯 Python LZ4/LZ4HC 与 stdlib LZMA 流式解压，自动跳过 .resS/.resource 音视频贴图块）
2. Unity SerializedFile（resources.assets / sharedassets*.assets / level* / globalgamemanagers.assets，兼容 v15~v22+ 含 Unity 6）：
   - class_id 49 (TextAsset)：JSON / CSV / XML / Yarn / Ink / 剧本与本地化表
   - class_id 114 (MonoBehaviour)：TextMeshPro (TMP_Text)、UGUI Text、Unity Localization StringTable、Dialogue / ScriptableObject 对白与道具描述
3. Mono 编译脚本（Managed/Assembly-CSharp.dll）#US User Strings 堆读取
4. IL2CPP 元数据（il2cpp_data/Metadata/global-metadata.dat，v24~v31+）stringLiteral 读取
5. BepInEx + XUnity.AutoTranslator 词典（BepInEx/Translation/*/Text/*.txt）与 StreamingAssets 非系统配置文本表
"""
from __future__ import annotations

import csv
import io
import json
import lzma
import os
import re
import struct
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Set, Tuple

from .detector import is_code_or_non_text

# ============================================================================
# Unity 噪音过滤器（严防系统配置、程序集名、Shader、骨骼名、C# 标识符污染词典）
# ============================================================================
_UNITY_INTERNAL_JSON_NAMES = frozenset({
    "settings.json",
    "catalog.json",
    "unityservicesprojectconfiguration.json",
    "runtimeinitializeonloads.json",
    "scriptingassemblies.json",
    "boot.config",
    "link.xml",
    "manifest.json",
})

_UNITY_NOISE_RE = re.compile(
    r"(?:"
    r"Version=\d+\.\d+\.\d+\.\d+"
    r"|Culture=neutral|PublicKeyToken="
    r"|,\s*(?:Assembly-CSharp(?:-\w+)?|UnityEngine(?:\.\w+)*|Unity\.\w+(?:\.\w+)*|mscorlib|System(?:\.\w+)*|TMPro|Newtonsoft\.Json)\b"
    r"|^(?:com\.unity|unityengine|unityeditor|tmpro|system|microsoft|newtonsoft|cinemachine|bepinex|xunity|fmod|wwise|spine|live2d|addressables)\."
    r"|^[0-9a-fA-F]{16,64}$"
    r"|^(?=[0-9a-fA-F]{8}$)(?=.*\d)[0-9a-fA-F]{8}$"
    r"|^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    r"|^[a-z]{2,3}-[A-Z]{2}(?:-[A-Za-z]{2,8})?$"
    r"|^<(?:Gamepad|Keyboard|Mouse|Joystick|Touchscreen|Pointer|XRController|Pen|Sensor|TrackedDevice)>/.*"
    r"|^;?Keyboard&Mouse$"
    r"|^(?:Hidden|Sprites|Shaders|UI|Legacy Shaders|Universal Render Pipeline|HDRP|URP|TextMeshPro|Assets|Packages|Resources|StreamingAssets|Library|ProjectSettings)/"
    r"|\{UnityEngine\.|\{Addressables\."
    r"|^(?:mixamorig|Bip01|Armature|RootNode|Main Camera|Directional Light|EventSystem|Canvas|Panel|Viewport|Scrollbar|Content|Background|Checkmark|Placeholder|Text \(TMP\))$"
    r"|^Base Layer\."
    r"|_vmd$"
    r"|(?:\b|[\u3040-\u30ff\u4e00-\u9fff0-9A-Za-z])Camera$"
    r"|^(?:Shader not found|Attempting to remove a RenderTexture|Ambient Occlusion|Builtin Debug Views|Chromatic Aberration Spectrum Lookup|Internal Curves Texture|Color Grading Log LUT|Grain Lookup Texture|Motion Blur|Screen Space Reflection|TAA History|Raymarcher|AreaLight Gizmo|PointLight Gizmo|Line Quad|Wire Cube|Mouse ScrollWheels)\b"
    r"|^\d+\.[a-z][a-z0-9_\-]+$"
    r"|^\[Singleton\]"
    r"|^(?:Noto Sans(?:\s+[A-Z]{2,3})?|LiberationSans|Arial|Helvetica|Times New Roman|Consolas|Courier New|Segoe UI|Microsoft YaHei|SimHei|SimSun|Meiryo|Yu Gothic)$"
    r"|(?:\bSDF\b|\bTMP\b|Material$|Shader$|Prefab$|Controller$|Manager$|Handler$|Listener$|Provider$|Factory$|Registry$|Catalog$|Bundle$|Asset$|Collider$|Rigidbody$|Animator$|Renderer$)"
    r"|\.(?:png|jpe?g|webp|bmp|tga|psd|gif|svg|ico|mp3|ogg|wav|flac|mp4|webm|mov|avi|prefab|mat|asset|anim|controller|unity|shader|cginc|hlsl|ttf|otf|fbx|obj|bytes|meta|dll|exe|so|dylib)$"
    r"|^@[A-Za-z_]\w+\s"
    r"|^#[0-9a-fA-F]{6,8}$"
    r"|^(?:StandaloneWindows|StandaloneLinux|StandaloneOSX|Android|iOS|WebGL)\d*$"
    r"|^(?:production|development|staging|default|none|null|true|false|undefined|nan|infinity)$"
    r")",
    re.I,
)

# 明显是开发者日志/序列化调试/引擎异常的特征（用于严格过滤代码常量池）
# 前缀规则仅拦截 camelCase / PascalCase / snake_case / ALL_CAPS 日志标签（如 AudioManager: / my_var: / DEBUG:），
# 避免误伤正常的英文 UI 单词标题（如 Gender: / Bonus: / Growth: / Difficulty:）
_CODE_LOG_NOISE_RE = re.compile(
    r"(?:"
    r"^[❌🔸🔹🚀🟢🔴🟡⚠️✅]"
    r"|\b(?:Inspector|GameObject|MonoBehaviour|ScriptableObject|GetComponent|Coroutine|UI Toolkit|GUILayout|Deserialize|Deserialized|Serialize|Int32|Int64|UInt32|NullReference|ArgumentNull|IndexOutOfRange|InvalidOperation|NotImplemented|StackOverflow|OutOfMemory|Binding path|destIndex|lower bounds)\b"
    r"|^(?:[a-z]+[A-Z][A-Za-z0-9_]*|[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+|[A-Za-z0-9]*_[A-Za-z0-9_]*|[A-Z0-9_]{3,}):\s"
    r"|^\[(?:UI Toolkit|Unity|Debug|Error|Warn|Warning|Info|Log|检测|SS\d+LV\d+)\]"
    r")",
)

# Unity / TextMeshPro 富文本标签（用于判断代码堆文本真实可读内容，避免 <color=yellow> 被误判成代码符号噪音）
_UNITY_RICH_TAG_RE = re.compile(
    r"</?(?:color|b|i|u|s|size|material|quad|sprite|link|align|indent|margin|mspace|nobr|noparse|page|pos|rotate|space|style|sub|sup|voffset|width|alpha|cspace|font|line-height|line-indent|lowercase|uppercase|smallcaps|br)(?:=[^>\n]{0,40})?>",
    re.I,
)

# 双词首字母大写斜杠 UI 按钮（如 Confirm/Start、Combat/Arena、Yes/No），避免被误判为文件路径
_SLASH_UI_LABEL_RE = re.compile(r"^[A-Z][a-z]{1,18}/[A-Z][a-z]{1,18}$")
# 短横线包裹的分区标题（如 -Other-、-Quests-、-SexSkills-、-Bodyfeatures-）
_HYPHEN_HEADER_RE = re.compile(r"^-[A-Z][A-Za-z]{2,22}-$")
# 编号短 UI 按钮（如 Starter 1、Starter 2、Stage 1、Slot 3）
_NUMBERED_UI_LABEL_RE = re.compile(r"^[A-Z][a-z]{2,18}\s+\d{1,3}$")
# 带括号数值/时长/倍率的操作按钮（如 sleep(6h)、nap(3h)、Death (x1.3)、IronMan (x1.3)）
_PAREN_UNIT_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z]{2,20}\s*\([+\-x×*]?\d[\d.,%a-zA-Z]{0,8}\)$")
# 首字母大写/PascalCase 冒号属性标签（如 Growth:、Bonus: +500g、LustDamage:、LustResistance:、MaxLV:、Base: 100%）
_COLON_STAT_LABEL_RE = re.compile(r"^[A-Z][A-Za-z]{2,22}:(?:\s*[+\-]?\d[\d.,%a-zA-Z]{0,6})?$")

# .NET 枚举提取黑名单（引擎/第三方命名空间与明显技术枚举类型）
_SKIP_ENUM_NS_PREFIXES = (
    "UnityEngine", "UnityEditor", "TMPro", "System", "Microsoft", "Mono",
    "Newtonsoft", "LitJson", "FMOD", "Spine", "Live2D", "DG.", "DOTween",
    "ES3", "InControl", "Rewired", "Steamworks", "LeanTween", "Cysharp",
    "UniTask", "Sirenix", "Odin",
)
_SKIP_ENUM_TYPE_RE = re.compile(
    r"(?:^_|^<|Flags?$|Mask$|KeyCode|Input|Cursor|Mouse|Touch|Audio|Sound|"
    r"Shader|Material|Render|Camera|Light|Mesh|Anim|Tween|Ease|Align|Anchor|"
    r"Pivot|Layout|Canvas|LogLevel|Debug|ErrorCode|Format$|Encoding|Compression|"
    r"Protocol|Packet|Blend|Stencil|Depth|Cull|WrapMode|FilterMode|TextureFormat|"
    r"PixelFormat|Shadow|MipMap|BuildTarget|Platform|Runtime)",
    re.I,
)
_ENUM_MEMBER_CLEAN_RE = re.compile(
    r"^(?:[A-Z][a-z]{2,20}|[A-Z][a-z]{1,14}(?:[A-Z][a-z]{1,14}){1,2})$"
)
_ENUM_SENTINEL_SKIP = frozenset({
    "none", "null", "empty", "default", "custom", "auto", "other", "unknown", "invalid",
    "count", "total", "max", "min", "length", "size", "all", "any", "start", "end",
    "last", "first", "left", "right", "up", "down", "top", "bottom", "center", "middle",
    "north", "south", "east", "west", "true", "false", "yes", "no", "on", "off",
    "open", "close", "init", "idle", "running", "paused", "stopped", "finished",
    "error", "success", "failed", "normal", "debug", "info", "warning", "fatal",
    "black", "white", "red", "green", "blue", "yellow", "orange", "purple", "pink",
    "gray", "grey", "brown", "cyan", "magenta", "horizontal", "vertical", "linear",
    "point", "loop", "once", "pingpong", "clamp", "repeat", "static", "dynamic",
    "local", "global", "world", "screen", "overlay", "value",
})

_SKIP_SINGLE_CODE_LABELS = frozenset({
    "error:", "debug:", "warning:", "info:", "trace:", "fatal:", "assert:", "exception:", "null:", "none:",
})

# 跳过显然不含对白的巨型 MonoBehaviour（字体字形表、后处理配置、输入映射等）
_SKIP_MONOBEHAVIOUR_NAME_RE = re.compile(
    r"(?:SDF|Font(?:Asset)?|Atlas|InputActions|ActionAsset|VolumeProfile|PostProcess|RenderPipeline|URP|HDRP|LightData|NavMesh|ShaderGraph|ColorPalette|SpriteAtlas)$",
    re.I,
)

# 纯英文 PascalCase / camelCase / 蛇形 / 含点号命名空间标识符（无空格）
_CODE_IDENT_RE = re.compile(
    r"^(?:"
    r"[a-z]+[A-Z][A-Za-z0-9]*"                       # camelCase
    r"|[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*){1,}"      # PascalCase (2+ humps, e.g. MainMenuCanvas)
    r"|[A-Z0-9_]{3,}"                                 # ALL_CAPS_CONST
    r"|[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){1,}"  # foo.bar.baz
    r"|[A-Za-z0-9_]+/[A-Za-z0-9_/\-.]+"              # path/like/this
    r")$"
)

# 2~3 词 PascalCase 游戏道具/技能名（仅在 MonoBehaviour 等非代码堆资产中放行，且严禁命中引擎/UI 技术词）
_PASCAL_GAME_TERM_RE = re.compile(r"^[A-Z][a-z]{2,14}(?:[A-Z][a-z]{2,14}){1,2}$")
_PASCAL_HUMP_RE = re.compile(r"[A-Z][a-z]+")
_PASCAL_TECH_HUMPS = frozenset({
    "canvas", "panel", "button", "slider", "toggle", "text", "image", "sprite",
    "shader", "material", "mesh", "camera", "light", "audio", "sound", "anim",
    "animator", "controller", "manager", "handler", "system", "service", "helper",
    "util", "config", "setting", "settings", "data", "info", "state", "event",
    "events", "trigger", "collider", "rigidbody", "transform", "rect", "layout",
    "group", "scroll", "scrollbar", "view", "viewport", "content", "container",
    "holder", "root", "node", "object", "prefab", "asset", "assets", "scene",
    "menu", "window", "dialog", "popup", "tooltip", "header", "footer",
    "background", "foreground", "border", "frame", "icon", "mask", "outline",
    "gradient", "particle", "renderer", "filter", "input", "mouse", "touch",
    "key", "axis", "debug", "test", "mock", "editor", "script", "component",
    "behaviour", "module", "plugin", "loader", "cache", "pool", "factory",
    "builder", "parser", "writer", "reader", "client", "server", "socket",
    "stream", "buffer", "queue", "stack", "list", "dict", "map", "set", "array",
    "table", "grid", "cell", "row", "column", "slot", "bar", "fill", "handle",
    "area", "zone", "point", "target", "source", "base", "default", "main",
    "sub", "temp", "tmp", "prev", "top", "bottom", "left", "right", "center",
    "middle", "upper", "lower", "open", "close", "show", "hide", "enable",
    "disable", "click", "hover", "focus", "blur", "select", "drag", "drop",
    "resize", "move", "rotate", "fade", "tween", "ease", "color", "font",
    "style", "theme", "layer", "tag", "name", "value", "index", "count", "size",
    "width", "height", "depth", "min", "max", "check", "flag", "mode", "type",
    "kind", "class", "enum", "struct", "field", "prop", "method", "func",
    "action", "callback", "listener", "observer", "notifier", "provider",
    "resolver", "registry", "store", "repo", "model", "entity", "record",
    "entry", "log", "error", "warn", "trace", "assert", "verify", "valid",
    "init", "setup", "reset", "clear", "flush", "sync", "async", "task", "job",
    "thread", "lock", "signal", "timer", "clock", "tick", "update", "fixed",
    "late", "awake", "destroy", "create", "delete", "add", "remove", "get",
    "find", "load", "save", "read", "send", "recv", "query", "search", "sort",
    "match", "split", "join", "format", "parse", "encode", "decode", "hash",
    "sign", "encrypt", "decrypt", "compress", "pack", "mount", "bind", "attach",
    "connect", "push", "pop", "slice", "merge", "diff", "clone", "copy", "swap",
    "invert", "flip", "mirror", "wrap", "clamp", "lerp", "smooth", "step",
    "noise", "random", "seed", "math", "vec", "mat", "quat", "ray", "hit",
    "cast", "box", "sphere", "capsule", "plane", "line", "curve", "spline",
    "nav", "obstacle", "link", "unity", "sdf", "atlas", "preset", "profile",
    "volume", "post", "process", "pipeline", "render", "baked", "realtime",
    "skybox", "lightmap", "probe", "fog", "clip", "track", "timeline", "blend",
    "bone", "rig", "skin", "avatar", "physics", "joint", "wheel", "terrain",
    "navmesh", "dropdown", "checkbox", "radio", "tab", "tabs", "page", "pager",
    "badge", "label", "title", "caption", "prompt", "alert", "toast", "modal",
    "drawer", "sidebar", "toolbar", "navbar", "statusbar", "overlay",
    "backdrop", "spacer", "divider", "separator", "wrapper", "card", "cursor",
    "pointer", "hotkey", "shortcut", "pref", "prefs", "player",
})


def _is_pascal_game_term(s: str) -> bool:
    if not _PASCAL_GAME_TERM_RE.match(s):
        return False
    return not any(h.lower() in _PASCAL_TECH_HUMPS for h in _PASCAL_HUMP_RE.findall(s))


_RICH_INNER_WORD_RE = re.compile(r"<(?:b|color=[^>\n]+)>([A-Z][a-z]{2,16})</(?:b|color)>", re.I)
_RICH_TRAILING_NOUN_RE = re.compile(r"</b>\s+([a-z]{3,16})\s*\($", re.I)

# 含自然语言特征的判断：CJK/假名/谚文/西里尔，或包含空格的多词拉丁句子，或首字母大写的普通英文词/带标点短语
_NON_LATIN_HUMAN_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_HTML_XML_NOISE_RE = re.compile(r"^\s*<\?xml\b|^\s*<(?:linker|assembly|type|shader|unity)\b", re.I)
_SHADER_OR_CODE_BLOB_RE = re.compile(
    r"\b(?:CGPROGRAM|ENDCG|HLSLPROGRAM|SubShader|Pass\s*\{|Properties\s*\{|#pragma|#include|public\s+class|private\s+void|namespace\s+\w+|using\s+UnityEngine)\b"
)


def is_unity_translatable_text(text: str, strict_code_strings: bool = False) -> bool:
    """判断从 Unity 二进制资产/代码堆中抽出的字符串是否为可翻译的自然语言游戏文本。"""
    if not isinstance(text, str):
        return False
    s = text.strip()
    if not s or len(s) > 4000:
        return False
    if "\x00" in s:
        return False
    # 排除控制字符（允许 \n \r \t）
    if any((ord(ch) < 32 and ch not in "\r\n\t") or ord(ch) == 0x7F for ch in s):
        return False
    if is_code_or_non_text(s):
        return False
    if _UNITY_NOISE_RE.search(s) or _HTML_XML_NOISE_RE.search(s) or _SHADER_OR_CODE_BLOB_RE.search(s):
        return False
    # 排除过多的斜杠/分号/花括号代码串
    if s.count("/") >= 2 and " " not in s:
        return False
    if s.count(";") >= 2 and "=" in s and not _NON_LATIN_HUMAN_RE.search(s):
        return False
    # 排除高比例乱码或替换字符
    if "\ufffd" in s:
        return False

    # 剥离 Unity / TMP 富文本标签后再判定自然语言特征（避免 <color=yellow> 被误判为代码符号，也拦截纯 "</color>" 空标签）
    plain_s = _UNITY_RICH_TAG_RE.sub("", s).strip()
    if not plain_s:
        return False

    if _NON_LATIN_HUMAN_RE.search(plain_s):
        # 排除含未分配码位（如 \u3040）或 .NET CharUnicodeInfo 2 字符 Unicode 区块范围对（如 ゠\u3100、䷀一、一ꀀ、가ힰ）
        if any(unicodedata.category(ch) == "Cn" for ch in plain_s):
            return False
        if strict_code_strings:
            if len(plain_s) == 2 and (ord(plain_s[0]) % 0x10 == 0 and ord(plain_s[1]) % 0x10 == 0 and ord(plain_s[1]) - ord(plain_s[0]) >= 0x40):
                return False
            if _CODE_LOG_NOISE_RE.search(plain_s):
                return False
        # 含中日韩/俄文字符：排除明显单字垃圾
        return len(plain_s) >= 2

    # 纯拉丁字母文本（豁免 Confirm/Start 等双词斜杠按钮、-Other- 分区标题、LustDamage: 属性冒号标签及非技术 2~3 词 PascalCase 道具/技能名）
    is_slash_ui = bool(_SLASH_UI_LABEL_RE.match(plain_s))
    is_hyphen_hdr = bool(_HYPHEN_HEADER_RE.match(plain_s))
    is_colon_stat = bool(_COLON_STAT_LABEL_RE.match(plain_s))
    is_pascal_game = (not strict_code_strings) and _is_pascal_game_term(plain_s)
    if not (is_slash_ui or is_hyphen_hdr or is_colon_stat or is_pascal_game) and _CODE_IDENT_RE.match(plain_s):
        return False
    words = _LATIN_WORD_RE.findall(plain_s)
    if not words:
        return False

    if strict_code_strings:
        # C# 代码堆（Assembly-CSharp / global-metadata）噪音极高，要求至少 2 个英文单词且像人话
        # （额外放行极短的首字母大写/PascalCase 冒号 UI 标签如 Growth:/LustDamage: 与带括号时长/倍率按钮如 sleep(6h)）
        if len(words) < 2:
            if is_colon_stat and plain_s.split(":", 1)[0].lower() + ":" not in _SKIP_SINGLE_CODE_LABELS:
                return True
            if _PAREN_UNIT_LABEL_RE.match(plain_s):
                return True
            return False
        if re.search(r"^[a-z0-9_.\-/]+$", plain_s):
            return False
        if _CODE_LOG_NOISE_RE.search(plain_s):
            return False
        # 排除典型引擎异常/日志消息
        if re.match(r"^(?:Failed to|Cannot |Can't |Could not |Invalid |Error:|Warning:|Unable to |NullReference|Argument|IndexOutOfRange|NotImplemented|Assertion|Debug|Log|Valid range|Length of |Length \+|Empty path|Object of type|Multiple members|Specify |Precondition |Player save )", plain_s):
            return False
        # 排除含大量代码符号的表达式（基于去富文本标签后的 plain_s 统计）
        if sum(plain_s.count(c) for c in "{}[]<>\\|=;^~`") >= 4:
            return False
        return True

    # MonoBehaviour / TextAsset 文本：允许单词 UI 标签、双词斜杠按钮、短横线标题、编号按钮、冒号数值、括号时长/倍率标签与 2~3 词 PascalCase 道具/技能名
    if len(words) == 1:
        if not (
            re.match(r"^[A-Z][a-z]{2,18}[.!?…:]*$", plain_s)
            or is_colon_stat
            or is_hyphen_hdr
            or is_pascal_game
            or _NUMBERED_UI_LABEL_RE.match(plain_s)
            or _PAREN_UNIT_LABEL_RE.match(plain_s)
        ):
            return False
        base_word = (
            plain_s.strip("-")
            .split("(", 1)[0]
            .split(":", 1)[0]
            .strip()
            .rstrip(".!?…0123456789 ")
            .lower()
        )
        # 排除极常见的 Unity 内部单词属性名 / Button AnimationTriggers / Font weights
        if base_word in {
            "default", "none", "null", "true", "false", "auto", "custom", "linear", "gamma",
            "clamp", "repeat", "mirror", "point", "bilinear", "trilinear", "opaque", "transparent",
            "fade", "cutout", "multiply", "additive", "alpha", "normal", "specular", "metallic",
            "albedo", "emission", "occlusion", "height", "detail", "mask", "screen", "overlay",
            "camera", "world", "local", "global", "static", "dynamic", "kinematic", "trigger",
            "horizontal", "vertical", "center", "middle", "upper", "lower", "stretch", "scroll",
            "button", "toggle", "slider", "dropdown", "input", "image", "sprite", "texture",
            "material", "shader", "mesh", "prefab", "scene", "audio", "video", "animation",
            "animator", "canvas", "panel", "window", "dialog", "popup", "header", "footer",
            "string", "integer", "float", "boolean", "object", "array", "vector", "color",
            "transform", "rect", "bounds", "layer", "tag", "name", "value", "index", "count",
            "width", "height", "scale", "offset", "margin", "padding", "spacing", "font",
            "highlighted", "pressed", "selected", "disabled", "transition", "thin", "regular",
            "bold", "medium", "light", "semibold", "extrabold", "italic", "dpad", "delta",
            "gamepad", "joystick", "touch", "keyboard", "mouse", "pointer",
        }:
            return False
    return True


# ============================================================================
# 1. 纯 Python LZ4 原始块解压 & Unity LZMA 解压
# ============================================================================
def lz4_decompress_block(src: bytes, expected_size: int) -> bytes:
    """纯 Python 高速 LZ4 raw block 解压（用于 UnityFS LZ4 / LZ4HC 块）。"""
    out = bytearray()
    n = len(src)
    ip = 0
    while ip < n:
        token = src[ip]
        ip += 1

        lit_len = token >> 4
        if lit_len == 15:
            while ip < n:
                b = src[ip]
                ip += 1
                lit_len += b
                if b != 255:
                    break
        if lit_len:
            out.extend(src[ip : ip + lit_len])
            ip += lit_len
        if ip >= n:
            break

        if ip + 2 > n:
            break
        offset = src[ip] | (src[ip + 1] << 8)
        ip += 2
        if offset == 0 or offset > len(out):
            raise ValueError(f"LZ4 块偏移非法: offset={offset}, out_len={len(out)}")

        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while ip < n:
                b = src[ip]
                ip += 1
                match_len += b
                if b != 255:
                    break

        start = len(out) - offset
        if match_len <= offset:
            out.extend(out[start : start + match_len])
        else:
            # 重叠拷贝（RLE 重复模式）
            chunk = bytes(out[start:])
            reps, rem = divmod(match_len, len(chunk))
            out.extend(chunk * reps)
            if rem:
                out.extend(chunk[:rem])

    if expected_size > 0 and len(out) > expected_size:
        return bytes(out[:expected_size])
    return bytes(out)


def _decompress_unity_block(raw: bytes, comp_type: int, uncomp_size: int) -> bytes:
    if comp_type == 0:
        return raw
    if comp_type in (2, 3):
        return lz4_decompress_block(raw, uncomp_size)
    if comp_type == 1:
        if len(raw) < 5:
            raise ValueError("Unity LZMA 块长度不足")
        prop = raw[0]
        lc = prop % 9
        rem = prop // 9
        lp = rem % 5
        pb = rem // 5
        dict_size = struct.unpack_from("<I", raw, 1)[0]
        filters = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": max(dict_size, 4096)}]
        return lzma.decompress(raw[5:], format=lzma.FORMAT_RAW, filters=filters)[:uncomp_size]
    raise ValueError(f"不支持的 UnityFS 压缩类型: {comp_type}")


# ============================================================================
# 2. 流式 UnityFS (.bundle / data.unity3d) 解包器
# ============================================================================
def _read_cstr_from_file(f) -> str:
    buf = bytearray()
    while True:
        b = f.read(1)
        if not b or b == b"\x00":
            break
        buf.append(b[0])
        if len(buf) > 512:
            break
    return buf.decode("utf-8", errors="replace")


def _read_cstr_buf(buf: bytes, pos: int) -> Tuple[str, int]:
    end = buf.find(b"\x00", pos)
    if end < 0:
        return buf[pos:].decode("utf-8", errors="replace"), len(buf)
    return buf[pos:end].decode("utf-8", errors="replace"), end + 1


def iter_unityfs_nodes(
    file_path: str,
    max_node_bytes: int = 80 * 1024 * 1024,
) -> Iterable[Tuple[str, bytes]]:
    """流式读取 UnityFS (.bundle / data.unity3d) 中的非媒体资源节点，自动跳过 .resS / .resource 大块。"""
    with open(file_path, "rb") as f:
        sig = _read_cstr_from_file(f)
        if sig != "UnityFS":
            return
        ver = struct.unpack(">I", f.read(4))[0]
        _unity_ver = _read_cstr_from_file(f)
        _unity_rev = _read_cstr_from_file(f)
        size, comp_info_sz, uncomp_info_sz, flags = struct.unpack(">QIII", f.read(20))

        comp_type = flags & 0x3F
        info_at_end = bool(flags & 0x80)
        align_header = (ver >= 7) or bool(flags & 0x200)

        if info_at_end:
            data_start = f.tell()
            if flags & 0x200:
                data_start = (data_start + 15) & ~15
            f.seek(max(0, size - comp_info_sz))
            comp_info = f.read(comp_info_sz)
        else:
            if align_header:
                cur = f.tell()
                aligned = (cur + 15) & ~15
                if aligned > cur:
                    f.seek(aligned)
            comp_info = f.read(comp_info_sz)
            data_start = f.tell()
            if flags & 0x200:
                data_start = (data_start + 15) & ~15

        info_buf = _decompress_unity_block(comp_info, comp_type, uncomp_info_sz)
        pos = 16  # 16-byte uncompressed data hash
        block_count = struct.unpack_from(">I", info_buf, pos)[0]
        pos += 4

        blocks: List[Tuple[int, int, int, int, int]] = []  # (u_start, u_size, c_start, c_size, b_comp)
        u_cur = 0
        c_cur = data_start
        for _ in range(block_count):
            u_sz, c_sz, b_flags = struct.unpack_from(">IIH", info_buf, pos)
            pos += 10
            blocks.append((u_cur, u_sz, c_cur, c_sz, b_flags & 0x3F))
            u_cur += u_sz
            c_cur += c_sz

        node_count = struct.unpack_from(">I", info_buf, pos)[0]
        pos += 4
        nodes: List[Tuple[int, int, int, str]] = []
        for _ in range(node_count):
            n_off, n_sz, n_flags = struct.unpack_from(">QQI", info_buf, pos)
            pos += 20
            n_path, pos = _read_cstr_buf(info_buf, pos)
            nodes.append((n_off, n_sz, n_flags, n_path))

        # 仅解压覆盖非媒体节点与非内置引擎节点的块（跳过 .resS / .resource / 内置 shader 与字体块）
        for n_off, n_sz, _n_flags, n_path in nodes:
            low = n_path.lower()
            base = low.rsplit("/", 1)[-1]
            if (
                low.endswith((".ress", ".resource", ".png", ".jpg", ".ogg", ".wav", ".mp4", ".webm"))
                or base in ("globalgamemanagers", "globalgamemanagers.assets", "unity default resources", "unity_builtin_extra")
                or base in _UNITY_INTERNAL_JSON_NAMES
            ):
                continue
            if n_sz <= 0 or n_sz > max_node_bytes:
                continue
            n_end = n_off + n_sz
            out = bytearray()
            for u_start, u_sz, c_start, c_sz, b_comp in blocks:
                u_end = u_start + u_sz
                if u_end <= n_off:
                    continue
                if u_start >= n_end:
                    break
                f.seek(c_start)
                raw_blk = f.read(c_sz)
                dec_blk = _decompress_unity_block(raw_blk, b_comp, u_sz)
                sl_s = max(0, n_off - u_start)
                sl_e = min(u_sz, n_end - u_start)
                out.extend(dec_blk[sl_s:sl_e])
            if len(out) == n_sz:
                yield n_path, bytes(out)


# ============================================================================
# 3. Unity SerializedFile (.assets / level* / 解包节点) 解析器（v15 ~ v22+）
# ============================================================================
def _align4(pos: int) -> int:
    return (pos + 3) & ~3


def _read_unity_str(buf: memoryview, pos: int, endian: str) -> Tuple[str | None, int]:
    if pos + 4 > len(buf):
        return None, pos
    slen = struct.unpack_from(endian + "I", buf, pos)[0]
    pos += 4
    if slen > len(buf) - pos:
        return None, pos
    raw = bytes(buf[pos : pos + slen])
    pos = _align4(pos + slen)
    try:
        return raw.decode("utf-8"), pos
    except UnicodeDecodeError:
        return None, pos


def _extract_from_text_asset_script(name: str, script: str, add_fn: Callable[[str], None]):
    low_name = (name or "").lower()
    if low_name in _UNITY_INTERNAL_JSON_NAMES or low_name.endswith((".shader", ".cginc", ".hlsl", ".glsl", ".cs", ".js")):
        return
    st = script.strip()
    if not st or _SHADER_OR_CODE_BLOB_RE.search(st[:1024]):
        return

    # 1) JSON 格式 TextAsset（常见剧情表/本地化 JSON）
    if st.startswith(("{", "[")):
        try:
            obj = json.loads(st)
            _walk_unity_json(obj, add_fn)
            return
        except Exception:
            pass

    # 2) CSV / TSV 本地化表
    lines = st.splitlines()
    if len(lines) >= 2 and (low_name.endswith((".csv", ".tsv")) or (lines[0].count(",") >= 2 and lines[1].count(",") >= 2)):
        delim = "\t" if low_name.endswith(".tsv") else ","
        try:
            reader = csv.reader(io.StringIO(st), delimiter=delim)
            for row in reader:
                for cell in row:
                    if is_unity_translatable_text(cell):
                        add_fn(cell)
            return
        except Exception:
            pass

    # 3) 普通剧本 / Ink / Yarn / Naninovel / TXT
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith(("//", "#", ";", "/*", "*", "---", "===")):
            continue
        # 若是 key=value 或 key: value 形式，取右侧值
        if "=" in line and not line.startswith("http"):
            k, v = line.split("=", 1)
            if re.match(r"^[A-Za-z0-9_.\-]{1,60}$", k.strip()) and is_unity_translatable_text(v.strip()):
                add_fn(v.strip())
                continue
        if is_unity_translatable_text(line):
            add_fn(line)


def _walk_unity_json(obj: Any, add_fn: Callable[[str], None], key_hint: str = ""):
    skip_keys = {
        "id", "guid", "uuid", "hash", "path", "file", "filename", "filepath", "url", "uri",
        "sprite", "texture", "image", "icon", "audio", "sound", "bgm", "se", "voice", "clip",
        "prefab", "shader", "material", "font", "anim", "animation", "scene", "tag", "layer",
        "type", "classname", "assembly", "version", "platform", "m_InternalId", "m_ProviderId",
        "m_ResourceType", "m_AssemblyName", "m_ClassName",
    }
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in skip_keys or kl.endswith(("_id", "_path", "_guid", "_hash", "_key", "prefab", "sprite", "icon")):
                continue
            _walk_unity_json(v, add_fn, kl)
    elif isinstance(obj, list):
        for item in obj:
            _walk_unity_json(item, add_fn, key_hint)
    elif isinstance(obj, str):
        if is_unity_translatable_text(obj):
            add_fn(obj)


_UNITY_ARRAY_DECOR_LINE_RE = re.compile(r"^[\s\-_=~*・。、…！？!?.0-9０-９()（）\[\]【】]+$")


def _try_read_unity_string_array(
    buf: memoryview,
    arr_pos: int,
    endian: str,
) -> Tuple[List[str] | None, int]:
    """检测并解析 MonoBehaviour 中连续存储的 Unity `string[]` / `List<string>` 多行文本块。

    许多 Unity 游戏把日记、告示牌、书页、说明文本存为 Inspector `string[]`（允许含空字符串 `""` 充当空行），
    运行时再以 `\\n` 拼成整块赋给单个 `UI.Text` / `TMP_Text`。同时提取单行与整块多行文本，
    可确保 XUnity.AutoTranslator 完整命中整页多行文本而不漏翻。
    """
    n = len(buf)
    if arr_pos + 12 > n:
        return None, arr_pos
    unpack_u32 = struct.Struct(endian + "I").unpack_from
    cnt = unpack_u32(buf, arr_pos)[0]
    if not (2 <= cnt <= 64):
        return None, arr_pos
    # 快速预筛第 1 个元素的字节长度，过滤掉 99.9% 的普通字段
    first_len = unpack_u32(buf, arr_pos + 4)[0]
    if first_len > 2000:
        return None, arr_pos

    cur = arr_pos + 4
    items: List[str] = []
    valid_cnt = 0
    total_chars = 0
    for _ in range(cnt):
        if cur + 4 > n:
            return None, arr_pos
        slen = unpack_u32(buf, cur)[0]
        if slen > 2000 or cur + 4 + slen > n:
            return None, arr_pos
        str_start = cur + 4
        str_end = str_start + slen
        pad_end = _align4(str_end)
        if pad_end > n:
            return None, arr_pos
        for p in range(str_end, pad_end):
            if buf[p] != 0:
                return None, arr_pos
        if slen == 0:
            items.append("")
            cur = pad_end
            continue
        raw = bytes(buf[str_start:str_end])
        if b"\x00" in raw:
            return None, arr_pos
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None, arr_pos
        if any(ord(c) < 32 and c not in "\r\n\t" for c in s):
            return None, arr_pos
        if is_unity_translatable_text(s):
            valid_cnt += 1
        elif len(s.strip()) <= 10 and _UNITY_ARRAY_DECOR_LINE_RE.match(s):
            pass  # 允许极短的分隔符/纯标点/序号行（如 "---" / "・・・"）
        else:
            # 只要数组里夹杂 GUID、路径或技术标识符，就不是多行文本块
            return None, arr_pos
        items.append(s)
        total_chars += len(s) + 1
        if total_chars > 4000:
            return None, arr_pos
        cur = pad_end

    if valid_cnt < 2:
        return None, arr_pos
    return items, cur


def _scan_unity_aligned_strings(buf: memoryview, start_pos: int, endian: str, add_fn: Callable[[str], None]):
    """在 MonoBehaviour 二进制体中高速扫描 4 字节对齐的 Unity 字符串（u32 len + UTF-8 + pad4）及 `string[]` 多行块。"""
    n = len(buf)
    pos = _align4(start_pos)
    if pos + 8 > n:
        return

    def _emit_string_array(items: List[str]):
        for s in items:
            if s and is_unity_translatable_text(s):
                add_fn(s)
        joined = "\n".join(items).strip("\r\n")
        if "\n" in joined and len(joined) <= 4000 and is_unity_translatable_text(joined):
            add_fn(joined)

    # 小端 PC 平台用 memoryview.cast('I') 实现近似 C 速度的 uint32 长度预筛
    if endian == "<":
        aligned_end = pos + ((n - pos) & ~3)
        u32 = buf[pos:aligned_end].cast("I")
        u_len = len(u32)
        idx = 0
        while idx + 1 < u_len:
            val = u32[idx]
            # 优先识别 string[] / List<string> 多行文本块（u32 count 在 2~64 且下一项为合理字符串长度）
            if 2 <= val <= 64 and idx + 2 < u_len and u32[idx + 1] <= 2000:
                arr_items, arr_end = _try_read_unity_string_array(buf, pos + idx * 4, "<")
                if arr_items is not None:
                    _emit_string_array(arr_items)
                    idx = (arr_end - pos) >> 2
                    continue
            slen = val
            if 2 <= slen <= 3000:
                str_start = pos + (idx + 1) * 4
                str_end = str_start + slen
                if str_end <= n:
                    pad_end = (str_end + 3) & ~3
                    if pad_end <= n:
                        # 检查尾部对齐填充字节全为 0
                        pad_ok = True
                        for p in range(str_end, pad_end):
                            if buf[p] != 0:
                                pad_ok = False
                                break
                        if pad_ok:
                            raw = bytes(buf[str_start:str_end])
                            if b"\x00" not in raw:
                                try:
                                    s = raw.decode("utf-8")
                                except UnicodeDecodeError:
                                    s = None
                                if s and is_unity_translatable_text(s):
                                    add_fn(s)
                                    idx = (pad_end - pos) >> 2
                                    continue
            idx += 1
        return

    # 大端回退路径
    unpack_u32 = struct.Struct(">I").unpack_from
    while pos + 8 <= n:
        val = unpack_u32(buf, pos)[0]
        if 2 <= val <= 64 and pos + 12 <= n and unpack_u32(buf, pos + 4)[0] <= 2000:
            arr_items, arr_end = _try_read_unity_string_array(buf, pos, ">")
            if arr_items is not None:
                _emit_string_array(arr_items)
                pos = arr_end
                continue
        slen = val
        if 2 <= slen <= 3000 and pos + 4 + slen <= n:
            end_str = pos + 4 + slen
            pad_end = _align4(end_str)
            if pad_end <= n and all(buf[p] == 0 for p in range(end_str, pad_end)):
                raw = bytes(buf[pos + 4 : end_str])
                if b"\x00" not in raw:
                    try:
                        s = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        s = None
                    if s and is_unity_translatable_text(s):
                        add_fn(s)
                        pos = pad_end
                        continue
        pos += 4


def _skip_type_tree_blob(buf: memoryview, pos: int, ver: int, endian: str) -> int:
    """安全跳过 SerializedFile TypeTree 节点定义。"""
    if ver == 10 or ver >= 12:
        n_nodes, str_buf_len = struct.unpack_from(endian + "II", buf, pos)
        pos += 8
        node_size = 32 if ver >= 19 else 24
        pos += n_nodes * node_size + str_buf_len
        return pos
    # 极旧版本回退
    raise ValueError(f"Unsupported legacy TypeTree version {ver}")


def extract_from_serialized_bytes(
    blob: bytes,
    add_fn: Callable[[str], None],
) -> Tuple[int, int]:
    """解析单个 Unity SerializedFile，仅提取 TextAsset (49) 与 MonoBehaviour (114) 文本。
    返回 (scanned_text_objects, total_objects)。
    """
    if len(blob) < 48:
        return 0, 0
    mv = memoryview(blob)
    meta_sz, file_sz, ver, data_off = struct.unpack_from(">IIII", mv, 0)
    if ver < 14 or ver > 30:
        return 0, 0

    pos = 16
    if ver >= 22:
        endian_flag = mv[pos]
        pos += 4  # endian + 3 reserved
        meta_sz, file_sz, data_off, _unk = struct.unpack_from(">IQQQ", mv, pos)
        pos += 28
    else:
        endian_flag = mv[pos]
        pos += 4

    if data_off >= len(blob) or file_sz > len(blob) + 64:
        return 0, 0
    endian = ">" if endian_flag else "<"

    # Unity 版本字符串 + targetPlatform + enableTypeTree
    _uver, pos = _read_cstr_buf(blob, pos)
    if pos + 5 > len(blob):
        return 0, 0
    pos += 4  # target_platform
    enable_type_tree = bool(mv[pos])
    pos += 1

    # Types 表
    type_count = struct.unpack_from(endian + "I", mv, pos)[0]
    pos += 4
    if type_count > 100000:
        return 0, 0
    type_class_ids: List[int] = []
    for _ in range(type_count):
        class_id = struct.unpack_from(endian + "i", mv, pos)[0]
        pos += 4
        if ver >= 16:
            pos += 1  # is_stripped_type
        script_type_index = -1
        if ver >= 17:
            script_type_index = struct.unpack_from(endian + "h", mv, pos)[0]
            pos += 2
        if ver >= 13:
            if (ver < 16 and class_id < 0) or (ver >= 16 and class_id == 114) or (ver >= 17 and script_type_index >= 0):
                pos += 16  # script_id hash
            pos += 16  # old_type_hash
        if enable_type_tree:
            pos = _skip_type_tree_blob(mv, pos, ver, endian)
            if ver >= 21:
                # type_dependencies array
                dep_cnt = struct.unpack_from(endian + "I", mv, pos)[0]
                pos += 4 + dep_cnt * 4
        type_class_ids.append(class_id)

    # Objects 表
    obj_count = struct.unpack_from(endian + "I", mv, pos)[0]
    pos += 4
    if obj_count > 2_000_000:
        return 0, 0

    scanned_text_objs = 0
    for _ in range(obj_count):
        pos = _align4(pos)
        if ver >= 14:
            if pos + 8 > len(blob):
                break
            _path_id = struct.unpack_from(endian + "q", mv, pos)[0]
            pos += 8
        else:
            _path_id = struct.unpack_from(endian + "i", mv, pos)[0]
            pos += 4

        if ver >= 22:
            byte_start, byte_size, type_id = struct.unpack_from(endian + "qIi", mv, pos)
            pos += 16
        else:
            byte_start, byte_size, type_id = struct.unpack_from(endian + "IIi", mv, pos)
            pos += 12

        if ver < 16:
            pos += 2  # class_id
        if ver <= 10:
            pos += 2  # is_destroyed
        if 11 <= ver <= 16:
            pos += 2  # script_type_index
        if ver in (15, 16):
            pos += 1  # stripped

        if not (0 <= type_id < len(type_class_ids)):
            continue
        cid = type_class_ids[type_id]
        if cid not in (49, 114):
            continue

        abs_start = data_off + byte_start
        abs_end = abs_start + byte_size
        if abs_start < 0 or abs_end > len(blob) or byte_size <= 8 or byte_size > 8 * 1024 * 1024:
            continue

        obj_mv = mv[abs_start:abs_end]
        scanned_text_objs += 1

        if cid == 49:  # TextAsset
            name, op = _read_unity_str(obj_mv, 0, endian)
            if name is None:
                continue
            script, _ = _read_unity_str(obj_mv, op, endian)
            if script:
                _extract_from_text_asset_script(name, script, add_fn)
        elif cid == 114:  # MonoBehaviour (TMP_Text, UGUI Text, Localization StringTable, ScriptableObject dialogue)
            # 跳过 PPtr<GameObject>(12B) + m_Enabled(4B) + PPtr<MonoScript>(12B) = 28B
            if len(obj_mv) <= 32:
                continue
            mb_name, op = _read_unity_str(obj_mv, 28, endian)
            if mb_name and _SKIP_MONOBEHAVIOUR_NAME_RE.search(mb_name):
                continue
            start_scan = op if mb_name is not None else 28
            _scan_unity_aligned_strings(obj_mv, start_scan, endian, add_fn)

    return scanned_text_objs, obj_count


# ============================================================================
# 4. Mono Assembly-CSharp.dll (#US User Strings 堆) 纯 Python 读取
# ============================================================================
def _rva_to_offset(rva: int, sections: List[Tuple[int, int, int, int]]) -> int | None:
    for v_addr, v_size, r_ptr, r_size in sections:
        span = max(v_size, r_size)
        if v_addr <= rva < v_addr + span:
            return r_ptr + (rva - v_addr)
    return None


def _emit_code_string(s: str, add_fn: Callable[[str], None]) -> int:
    """将代码堆中通过校验的字符串及其按行拆分的独立子行、富文本剥离短标签一并写入词典源（兼容运行时拼接文本）。"""
    add_fn(s)
    st = s.strip()
    if st and st != s and is_unity_translatable_text(st, strict_code_strings=True):
        add_fn(st)
    if _UNITY_RICH_TAG_RE.search(s):
        plain_clean = _UNITY_RICH_TAG_RE.sub("", s).strip()
        if plain_clean:
            if plain_clean.endswith("("):
                plain_no_paren = plain_clean.rstrip(" \t(").strip()
                if plain_no_paren and plain_no_paren != st and is_unity_translatable_text(plain_no_paren, strict_code_strings=True):
                    add_fn(plain_no_paren)
            elif plain_clean != s and plain_clean != st and is_unity_translatable_text(plain_clean, strict_code_strings=True):
                add_fn(plain_clean)
            if len(plain_clean) <= 36 and "\n" not in plain_clean:
                for m_word in _RICH_INNER_WORD_RE.finditer(s):
                    word = m_word.group(1)
                    if word and word.lower() not in _ENUM_SENTINEL_SKIP:
                        add_fn(word)
                if plain_clean.endswith("("):
                    m_noun = _RICH_TRAILING_NOUN_RE.search(st)
                    if m_noun:
                        noun = m_noun.group(1).lower()
                        if noun not in _ENUM_SENTINEL_SKIP:
                            add_fn(noun)
    if "\n" in s:
        for ln in s.replace("\r\n", "\n").split("\n"):
            lns = ln.strip()
            if lns and lns != s and lns != st and is_unity_translatable_text(lns, strict_code_strings=True):
                add_fn(lns)
    return 1


def extract_dotnet_us_strings(dll_path: str, add_fn: Callable[[str], None]) -> int:
    """只读解析 .NET PE 的 CLI 元数据 #US 堆，提取编译在 C# 代码里的自然语言字符串常量。"""
    with open(dll_path, "rb") as f:
        data = f.read()
    if len(data) < 256 or data[:2] != b"MZ":
        return 0
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return 0
    n_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    dd_off = opt_off + (112 if magic == 0x20B else 96)  # PE32+ vs PE32
    if dd_off + 15 * 8 > len(data):
        return 0
    cli_rva, cli_sz = struct.unpack_from("<II", data, dd_off + 14 * 8)
    if cli_rva == 0 or cli_sz == 0:
        return 0

    sec_off = opt_off + opt_sz
    sections: List[Tuple[int, int, int, int]] = []
    for i in range(n_sec):
        so = sec_off + i * 40
        if so + 40 > len(data):
            break
        v_sz, v_addr, r_sz, r_ptr = struct.unpack_from("<IIII", data, so + 8)
        sections.append((v_addr, v_sz, r_ptr, r_sz))

    cli_off = _rva_to_offset(cli_rva, sections)
    if cli_off is None or cli_off + 16 > len(data):
        return 0
    meta_rva, meta_sz = struct.unpack_from("<II", data, cli_off + 8)
    meta_off = _rva_to_offset(meta_rva, sections)
    if meta_off is None or data[meta_off : meta_off + 4] != b"BSJB":
        return 0

    ver_len = struct.unpack_from("<I", data, meta_off + 12)[0]
    pos = meta_off + 16 + ver_len
    pos = _align4(pos)
    pos += 2  # flags
    n_streams = struct.unpack_from("<H", data, pos)[0]
    pos += 2

    us_off = us_sz = 0
    for _ in range(n_streams):
        s_off, s_sz = struct.unpack_from("<II", data, pos)
        pos += 8
        name, pos = _read_cstr_buf(data, pos)
        pos = _align4(pos)
        if name == "#US":
            us_off = meta_off + s_off
            us_sz = s_sz
            break

    if not us_off or not us_sz or us_off + us_sz > len(data):
        return 0

    count = 0
    p = us_off + 1  # index 0 is always empty
    end = us_off + us_sz
    while p < end:
        b0 = data[p]
        if (b0 & 0x80) == 0:
            slen = b0
            p += 1
        elif (b0 & 0xC0) == 0x80 and p + 1 < end:
            slen = ((b0 & 0x3F) << 8) | data[p + 1]
            p += 2
        elif (b0 & 0xE0) == 0xC0 and p + 3 < end:
            slen = ((b0 & 0x1F) << 24) | (data[p + 1] << 16) | (data[p + 2] << 8) | data[p + 3]
            p += 4
        else:
            break
        if slen <= 0 or p + slen > end:
            p += max(slen, 1)
            continue
        # .NET #US 每条末尾有 1 字节标志位，前面是 UTF-16LE
        if slen >= 3:
            raw_u16 = data[p : p + slen - 1]
            try:
                s = raw_u16.decode("utf-16-le")
            except UnicodeDecodeError:
                s = None
            if s and is_unity_translatable_text(s, strict_code_strings=True):
                count += _emit_code_string(s, add_fn)
        p += slen
    return count


def _parse_dotnet_pe_streams(data: bytes) -> Tuple[int, Dict[str, Tuple[int, int]]] | None:
    """解析 .NET PE 的 BSJB 元数据偏移与各流偏移字典。"""
    if len(data) < 256 or data[:2] != b"MZ":
        return None
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return None
    n_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", data, opt_off)[0]
    dd_off = opt_off + (112 if magic == 0x20B else 96)
    if dd_off + 15 * 8 > len(data):
        return None
    cli_rva, cli_sz = struct.unpack_from("<II", data, dd_off + 14 * 8)
    if cli_rva == 0 or cli_sz == 0:
        return None
    sec_off = opt_off + opt_sz
    sections: List[Tuple[int, int, int, int]] = []
    for i in range(n_sec):
        so = sec_off + i * 40
        if so + 40 > len(data):
            break
        v_sz, v_addr, r_sz, r_ptr = struct.unpack_from("<IIII", data, so + 8)
        sections.append((v_addr, v_sz, r_ptr, r_sz))
    cli_off = _rva_to_offset(cli_rva, sections)
    if cli_off is None or cli_off + 16 > len(data):
        return None
    meta_rva, _meta_sz = struct.unpack_from("<II", data, cli_off + 8)
    meta_off = _rva_to_offset(meta_rva, sections)
    if meta_off is None or meta_off + 16 > len(data) or data[meta_off : meta_off + 4] != b"BSJB":
        return None
    ver_len = struct.unpack_from("<I", data, meta_off + 12)[0]
    pos = _align4(meta_off + 16 + ver_len) + 2
    if pos + 2 > len(data):
        return None
    n_streams = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    streams: Dict[str, Tuple[int, int]] = {}
    for _ in range(n_streams):
        if pos + 8 > len(data):
            break
        s_off, s_sz = struct.unpack_from("<II", data, pos)
        pos += 8
        name, pos = _read_cstr_buf(data, pos)
        pos = _align4(pos)
        streams[name] = (meta_off + s_off, s_sz)
    return meta_off, streams


def extract_dotnet_enum_names(dll_path: str, add_fn: Callable[[str], None]) -> int:
    """只读解析 .NET 程序集 #~ / #Strings 元数据，精准提取游戏自定义 System.Enum 成员名（用于 Enum.ToString() 动态按钮）。"""
    with open(dll_path, "rb") as f:
        data = f.read()
    parsed = _parse_dotnet_pe_streams(data)
    if not parsed:
        return 0
    _meta_off, streams = parsed
    tbl_stream = streams.get("#~") or streams.get("#-")
    str_stream = streams.get("#Strings")
    if not tbl_stream or not str_stream:
        return 0

    t_off, t_sz = tbl_stream
    s_off, s_sz = str_stream
    if t_off + 24 > len(data) or s_off + s_sz > len(data):
        return 0

    heap_sizes = data[t_off + 6]
    str_idx_sz = 4 if (heap_sizes & 0x01) else 2
    guid_idx_sz = 4 if (heap_sizes & 0x02) else 2
    blob_idx_sz = 4 if (heap_sizes & 0x04) else 2
    valid_mask = struct.unpack_from("<Q", data, t_off + 8)[0]

    p = t_off + 24
    row_counts: Dict[int, int] = {}
    for tid in range(64):
        if (valid_mask >> tid) & 1:
            if p + 4 > t_off + t_sz:
                return 0
            row_counts[tid] = struct.unpack_from("<I", data, p)[0]
            p += 4

    n_typeref = row_counts.get(1, 0)
    n_typedef = row_counts.get(2, 0)
    n_fields = row_counts.get(4, 0)
    if not n_typeref or not n_typedef or not n_fields:
        return 0

    def _get_str(idx: int) -> str:
        if idx <= 0 or idx >= s_sz:
            return ""
        end = data.find(b"\x00", s_off + idx, s_off + s_sz)
        if end < 0:
            end = s_off + s_sz
        return data[s_off + idx : end].decode("utf-8", errors="ignore")

    def _read_idx(pos: int, sz: int) -> int:
        return struct.unpack_from("<I" if sz == 4 else "<H", data, pos)[0]

    def _coded_sz(tag_bits: int, tids: Tuple[int, ...]) -> int:
        m = max((row_counts.get(t, 0) for t in tids), default=0)
        return 2 if m < (1 << (16 - tag_bits)) else 4

    def _tid_sz(tid: int) -> int:
        return 2 if row_counts.get(tid, 0) < 65536 else 4

    res_sz = _coded_sz(2, (0, 0x1A, 0x23, 1))
    ext_sz = _coded_sz(2, (2, 1, 0x1B))
    fld_idx_sz = _tid_sz(4)
    mtd_idx_sz = _tid_sz(6)

    rs0 = 2 + str_idx_sz + guid_idx_sz * 3
    rs1 = res_sz + str_idx_sz * 2
    rs2 = 4 + str_idx_sz * 2 + ext_sz + fld_idx_sz + mtd_idx_sz
    rs3 = fld_idx_sz
    rs4 = 2 + str_idx_sz + blob_idx_sz

    off0 = p
    off1 = off0 + row_counts.get(0, 0) * rs0
    off2 = off1 + n_typeref * rs1
    off3 = off2 + n_typedef * rs2
    off4 = off3 + row_counts.get(3, 0) * rs3
    if off4 + n_fields * rs4 > t_off + t_sz:
        return 0

    enum_typeref = 0
    for i in range(n_typeref):
        q = off1 + i * rs1 + res_sz
        nm = _get_str(_read_idx(q, str_idx_sz))
        ns = _get_str(_read_idx(q + str_idx_sz, str_idx_sz))
        if ns == "System" and nm == "Enum":
            enum_typeref = i + 1
            break
    if not enum_typeref:
        return 0

    tdefs: List[Tuple[str, str, int, int]] = []
    for i in range(n_typedef):
        q = off2 + i * rs2 + 4
        nm = _get_str(_read_idx(q, str_idx_sz))
        q += str_idx_sz
        ns = _get_str(_read_idx(q, str_idx_sz))
        q += str_idx_sz
        ext = _read_idx(q, ext_sz)
        q += ext_sz
        flist = _read_idx(q, fld_idx_sz)
        tdefs.append((nm, ns, ext, flist))

    count = 0
    for i, (nm, ns, ext, flist) in enumerate(tdefs):
        if (ext & 3) != 1 or (ext >> 2) != enum_typeref:
            continue
        if ns and any(ns == pfx or ns.startswith(pfx + ".") for pfx in _SKIP_ENUM_NS_PREFIXES):
            continue
        if _SKIP_ENUM_TYPE_RE.search(nm):
            continue
        f_end = tdefs[i + 1][3] if i + 1 < len(tdefs) else (n_fields + 1)
        if flist < 1 or f_end < flist or f_end > n_fields + 1:
            continue
        for fi in range(flist, f_end):
            fq = off4 + (fi - 1) * rs4
            fflags = struct.unpack_from("<H", data, fq)[0]
            if (fflags & 0x50) != 0x50:
                continue
            fnm = _get_str(_read_idx(fq + 2, str_idx_sz))
            if not fnm or fnm.lower() in _ENUM_SENTINEL_SKIP:
                continue
            if not _ENUM_MEMBER_CLEAN_RE.match(fnm):
                continue
            add_fn(fnm)
            count += 1
    return count


# ============================================================================
# 5. IL2CPP global-metadata.dat (v24 ~ v31+) stringLiteral 读取
# ============================================================================
def extract_il2cpp_string_literals(meta_path: str, add_fn: Callable[[str], None]) -> int:
    """只读解析 IL2CPP global-metadata.dat 的 stringLiteral 节，提取编译内嵌的剧情/界面字符串。"""
    with open(meta_path, "rb") as f:
        hdr = f.read(64)
        if len(hdr) < 24:
            return 0
        magic, ver, lit_off, lit_sz, data_off, data_sz = struct.unpack_from("<IIIIII", hdr, 0)
        if magic != 0xFAB11BAF or lit_sz < 8 or data_sz == 0:
            return 0
        f.seek(lit_off)
        lit_blob = f.read(lit_sz)
        f.seek(data_off)
        str_blob = f.read(data_sz)

    n_entries = len(lit_blob) // 8
    if n_entries == 0:
        return 0

    # 自动判定字段顺序 (length, dataIndex) vs (dataIndex, length)
    sample_n = min(16, n_entries)
    pairs = [struct.unpack_from("<II", lit_blob, i * 8) for i in range(sample_n)]
    b_mono = sum(1 for i in range(1, sample_n) if pairs[i][1] >= pairs[i - 1][1])
    a_mono = sum(1 for i in range(1, sample_n) if pairs[i][0] >= pairs[i - 1][0])
    len_first = b_mono >= a_mono

    count = 0
    for i in range(n_entries):
        a, b = struct.unpack_from("<II", lit_blob, i * 8)
        slen, sidx = (a, b) if len_first else (b, a)
        if slen < 2 or slen > 3000 or sidx + slen > len(str_blob):
            continue
        raw = str_blob[sidx : sidx + slen]
        if b"\x00" in raw:
            continue
        try:
            s = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if is_unity_translatable_text(s, strict_code_strings=True):
            count += _emit_code_string(s, add_fn)
    return count


# ============================================================================
# 6. Unity 原生提取总入口
# ============================================================================
def _unescape_xunity(s: str) -> str:
    return (
        s.replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\=", "=")
        .replace("\\\\", "\\")
    )


def extract_unity_native(
    game_dir: str,
    add_fn: Callable[[str], None],
    log_cb: Callable[[str], None] | None = None,
) -> Tuple[int, List[str]]:
    """全链路原生 Unity 原文提取：BepInEx 词典 + StreamingAssets 文本 + .bundle/data.unity3d + .assets + Mono/IL2CPP。"""
    scanned = 0
    warnings: List[str] = []

    def emit(m: str):
        if log_cb:
            log_cb(m)

    extracted_count = 0

    def tracked_add(s: str):
        nonlocal extracted_count
        extracted_count += 1
        add_fn(s)

    # 1) BepInEx + XUnity.AutoTranslator 已有词典
    tr_root = os.path.join(game_dir, "BepInEx", "Translation")
    if os.path.isdir(tr_root):
        for root, _, files in os.walk(tr_root):
            for fn in sorted(files):
                if not fn.lower().endswith(".txt") or fn.lower() == "_localgametranslator.txt":
                    continue
                scanned += 1
                full = os.path.join(root, fn)
                try:
                    with open(full, "r", encoding="utf-8-sig", errors="replace") as f:
                        for raw_line in f:
                            line = raw_line.rstrip("\r\n")
                            if not line or line.startswith(("//", "#", "r:", "sr:")):
                                continue
                            parts = re.split(r"(?<!\\)=", line, maxsplit=1)
                            orig = _unescape_xunity(parts[0])
                            if orig.strip() and is_unity_translatable_text(orig):
                                tracked_add(orig)
                except Exception as e:
                    warnings.append(f"读取 {fn} 失败: {e}")

    # 查找所有 *_Data 目录
    data_dirs = [
        os.path.join(game_dir, fn)
        for fn in sorted(os.listdir(game_dir))
        if fn.endswith("_Data") and os.path.isdir(os.path.join(game_dir, fn))
    ]

    for dd in data_dirs:
        emit(f"[提取:Unity] 扫描资源目录: {os.path.basename(dd)}")

        # 2) StreamingAssets（明文非系统配置表 + Addressables .bundle 二进制归档）
        sa = os.path.join(dd, "StreamingAssets")
        if os.path.isdir(sa):
            for root, _, files in os.walk(sa):
                for fn in sorted(files):
                    low = fn.lower()
                    full = os.path.join(root, fn)
                    if low in _UNITY_INTERNAL_JSON_NAMES:
                        continue
                    if low.endswith(".json"):
                        if os.path.getsize(full) > 20 * 1024 * 1024:
                            continue
                        scanned += 1
                        try:
                            with open(full, "r", encoding="utf-8-sig") as f:
                                obj = json.load(f)
                            _walk_unity_json(obj, tracked_add)
                        except Exception as e:
                            warnings.append(f"读取 {fn} 失败: {e}")
                    elif low.endswith((".csv", ".tsv", ".txt")):
                        if os.path.getsize(full) > 10 * 1024 * 1024:
                            continue
                        scanned += 1
                        try:
                            with open(full, "r", encoding="utf-8-sig", errors="replace") as f:
                                _extract_from_text_asset_script(fn, f.read(), tracked_add)
                        except Exception as e:
                            warnings.append(f"读取 {fn} 失败: {e}")
                    elif low.endswith((".bundle", ".unity3d", ".ab")):
                        scanned += 1
                        try:
                            for _npath, nbytes in iter_unityfs_nodes(full):
                                extract_from_serialized_bytes(nbytes, tracked_add)
                        except Exception as e:
                            warnings.append(f"解包 {fn} 失败: {e}")

        # 3) 顶层 UnityFS (data.unity3d) 与 SerializedFile (resources.assets / sharedassets*.assets / level*)
        for fn in sorted(os.listdir(dd)):
            low = fn.lower()
            full = os.path.join(dd, fn)
            if not os.path.isfile(full):
                continue
            if low == "data.unity3d" or low.endswith(".unity3d"):
                scanned += 1
                emit(f"  流式解析 {fn}（自动跳过音视频与贴图块）...")
                try:
                    for _npath, nbytes in iter_unityfs_nodes(full):
                        extract_from_serialized_bytes(nbytes, tracked_add)
                except Exception as e:
                    warnings.append(f"解析 {fn} 失败: {e}")
            elif (
                low.endswith(".assets")
                and low not in ("globalgamemanagers.assets",)
                and not low.endswith(".ress")
            ) or re.match(r"^level\d+$", low):
                if os.path.getsize(full) > 512 * 1024 * 1024:
                    continue
                scanned += 1
                try:
                    with open(full, "rb") as f:
                        extract_from_serialized_bytes(f.read(), tracked_add)
                except Exception as e:
                    warnings.append(f"解析 {fn} 失败: {e}")

        # 4) Mono Assembly-CSharp.dll (#US 字符串堆 + 自定义 System.Enum 成员名)
        for dll_name in ("Assembly-CSharp.dll", "Assembly-CSharp-firstpass.dll"):
            dll_path = os.path.join(dd, "Managed", dll_name)
            if not os.path.isfile(dll_path):
                continue
            scanned += 1
            try:
                extract_dotnet_us_strings(dll_path, tracked_add)
                extract_dotnet_enum_names(dll_path, tracked_add)
            except Exception as e:
                warnings.append(f"读取 {dll_name} 失败: {e}")

        # 5) IL2CPP global-metadata.dat (stringLiteral)
        # 注意：IL2CPP 会将 .NET BCL 与 UnityEngine 全部合并进 global-metadata.dat，
        # 因此仅当二进制资产/资源包提取不足（< 100 条，常见于纯代码硬编码小游戏）时作为兜底扫描，避免引擎异常文案污染词典。
        meta_path = os.path.join(dd, "il2cpp_data", "Metadata", "global-metadata.dat")
        if os.path.isfile(meta_path) and extracted_count < 100:
            scanned += 1
            emit("  二进制资产文本较少，启用 IL2CPP global-metadata.dat 兜底扫描...")
            try:
                extract_il2cpp_string_literals(meta_path, tracked_add)
            except Exception as e:
                warnings.append(f"读取 global-metadata.dat 失败: {e}")

    return scanned, warnings
