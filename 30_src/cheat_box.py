# -*- coding: utf-8 -*-
"""轻量化可选 RPG 数据修改箱（M1/M2/M3，纯 MITNC-1.0 自研，默认关闭，无损卸载）。"""
from __future__ import annotations

import re

CHEAT_BOX_JS_FILENAME = "lgt_cheat_box.js"
CHEAT_BOX_TAG_START = "<!-- LGT_CHEAT_BOX_START -->"
CHEAT_BOX_TAG_END = "<!-- LGT_CHEAT_BOX_END -->"
RENPY_CHEAT_BOX_FILENAME = "zz_lgt_cheat_box.rpy"

LGT_CHEAT_BOX_JS = r"""/* LocalGameTranslator - Optional In-Game RPG Data Cheat Box (MITNC-1.0)
 * Supports: RPG Maker MV/MZ & Twine/SugarCube (PC + Android WebView)
 * Default collapsed pill at top-right; PC hotkey: F9.
 */
(function () {
  "use strict";
  if (window.__LGT_CHEAT_BOX_INIT__) return;
  window.__LGT_CHEAT_BOX_INIT__ = true;

  var state = {
    open: false,
    tab: "res",
    actorId: 0,
    itemCat: "items",
    itemQuery: "",
    svCat: "switches",
    svQuery: "",
    svPage: 0,
    twQuery: "",
    godMode: false,
    oneHitKill: false,
    noEncounter: false,
    gameSpeed: 1,
    hooksInstalled: false
  };

  function trText(s) {
    if (!s) return "";
    var str = String(s);
    try {
      if (typeof window.__ZH_PATCH_TR__ === "function") {
        var r = window.__ZH_PATCH_TR__(str);
        if (typeof r === "string" && r) return r;
      }
    } catch (_e) {}
    return str;
  }

  function hasRpgm() {
    return !!(window.$gameParty && window.$gameActors && typeof window.$gameParty.gold === "function");
  }

  function hasSugarCube() {
    return !!(window.SugarCube && window.SugarCube.State && window.SugarCube.State.variables && typeof window.SugarCube.State.variables === "object");
  }

  function installRpgmHooks() {
    if (state.hooksInstalled) return;
    if (!window.Game_Battler || !window.Game_Battler.prototype) return;
    state.hooksInstalled = true;
    try {
      var origGainHp = Game_Battler.prototype.gainHp;
      if (typeof origGainHp === "function" && !origGainHp.__lgtCheatWrapped) {
        var wrappedGainHp = function (value) {
          var v = value;
          try {
            if (typeof this.isActor === "function" && this.isActor()) {
              if (state.godMode && v < 0) v = 0;
            } else if (state.oneHitKill && v < 0) {
              v = -Math.max(999999, (this.mhp || 999999) * 2);
            }
          } catch (_e) {}
          return origGainHp.call(this, v);
        };
        wrappedGainHp.__lgtCheatWrapped = true;
        Game_Battler.prototype.gainHp = wrappedGainHp;
      }
    } catch (_e1) {}
    try {
      if (window.Game_Player && Game_Player.prototype && typeof Game_Player.prototype.makeEncounterCount === "function") {
        var origEnc = Game_Player.prototype.makeEncounterCount;
        if (!origEnc.__lgtCheatWrapped) {
          var wrappedEnc = function () {
            var res = origEnc.call(this);
            if (state.noEncounter) this._encounterCount = 999999;
            return res;
          };
          wrappedEnc.__lgtCheatWrapped = true;
          Game_Player.prototype.makeEncounterCount = wrappedEnc;
        }
      }
    } catch (_e2) {}
    try {
      if (window.SceneManager && typeof SceneManager.updateMain === "function") {
        var origUpdate = SceneManager.updateMain;
        if (!origUpdate.__lgtCheatWrapped) {
          var wrappedUpdate = function () {
            origUpdate.apply(this, arguments);
            var spd = state.gameSpeed || 1;
            if (spd > 1 && !this._lgtSpeedBusy) {
              this._lgtSpeedBusy = true;
              try {
                for (var s = 1; s < spd; s++) {
                  if (typeof this.updateScene === "function") this.updateScene();
                }
              } finally {
                this._lgtSpeedBusy = false;
              }
            }
          };
          wrappedUpdate.__lgtCheatWrapped = true;
          SceneManager.updateMain = wrappedUpdate;
        }
      }
    } catch (_e3) {}
  }

  function el(tag, attrs, parent) {
    var node = document.createElement(tag);
    if (attrs) {
      for (var k in attrs) {
        if (!Object.prototype.hasOwnProperty.call(attrs, k)) continue;
        if (k === "text") node.textContent = attrs[k];
        else if (k === "style") node.style.cssText = attrs[k];
        else if (k === "className") node.className = attrs[k];
        else node.setAttribute(k, attrs[k]);
      }
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  function btn(label, bg, onClick, parent, extraStyle) {
    var b = el("button", {
      type: "button",
      text: label,
      style:
        "background:" + (bg || "#32353B") +
        ";color:#F2F4F8;border:1px solid #4A4F58;border-radius:5px;padding:4px 9px;" +
        "font-size:12px;cursor:pointer;line-height:1.3;white-space:nowrap;" + (extraStyle || "")
    }, parent);
    b.addEventListener("click", function (ev) {
      ev.stopPropagation();
      onClick();
    });
    return b;
  }

  function stopEvents(target) {
    var evs = ["keydown", "keyup", "keypress", "mousedown", "mouseup", "touchstart", "touchend", "wheel"];
    for (var i = 0; i < evs.length; i++) {
      target.addEventListener(evs[i], function (ev) {
        ev.stopPropagation();
      }, false);
    }
  }

  var togglePill, overlay, bodyBox, statusBar;

  function ensureStyle() {
    var existing = document.getElementById("lgt-cb-style");
    if (existing) return existing;
    var parent = document.head || document.documentElement;
    if (!parent) return null;
    var st = document.createElement("style");
    st.id = "lgt-cb-style";
    st.type = "text/css";
    st.textContent =
      "#lgt-cb-pill{position:fixed !important;top:10px !important;right:10px !important;" +
      "z-index:2147483000 !important;-webkit-transform:translateZ(0);transform:translateZ(0);" +
      "pointer-events:auto !important;}" +
      "#lgt-cb-overlay{position:fixed !important;top:0 !important;left:0 !important;" +
      "right:0 !important;bottom:0 !important;width:100% !important;height:100% !important;" +
      "z-index:2147483001 !important;-webkit-transform:translateZ(0);transform:translateZ(0);" +
      "pointer-events:auto !important;}" +
      "#lgt-cb-overlay,#lgt-cb-overlay *{box-sizing:border-box;}" +
      "#lgt-cb-overlay button{margin:2px 3px;}" +
      "#lgt-cb-overlay input,#lgt-cb-overlay select{margin:2px 3px;-webkit-user-select:text;user-select:text;}" +
      "#lgt-cb-overlay span{margin-right:4px;}";
    parent.appendChild(st);
    return st;
  }

  function enforceLayer() {
    ensureStyle();
    try {
      if (togglePill && togglePill.style && typeof togglePill.style.setProperty === "function") {
        togglePill.style.setProperty("z-index", "2147483000", "important");
      }
      if (overlay && overlay.style && typeof overlay.style.setProperty === "function") {
        overlay.style.setProperty("z-index", "2147483001", "important");
      }
    } catch (_e) {}
  }

  function setStatus(msg) {
    if (statusBar) statusBar.textContent = msg;
  }

  function ensureUi() {
    ensureStyle();
    if (togglePill) {
      enforceLayer();
      return;
    }
    togglePill = el("div", {
      id: "lgt-cb-pill",
      text: "改",
      title: "RPG 数据修改箱 (PC: F9)",
      style:
        "position:fixed;top:10px;right:10px;z-index:2147483000;" +
        "width:32px;height:32px;line-height:32px;text-align:center;" +
        "border-radius:16px;background:rgba(32,34,38,0.82);color:#E8ECF2;" +
        "border:1px solid rgba(122,98,46,0.9);font-size:13px;font-weight:bold;" +
        "font-family:sans-serif;cursor:pointer;user-select:none;-webkit-user-select:none;" +
        "box-shadow:0 2px 8px rgba(0,0,0,0.45);-webkit-transform:translateZ(0);transform:translateZ(0);"
    }, document.body);
    stopEvents(togglePill);
    togglePill.addEventListener("click", function () {
      togglePanel();
    });

    overlay = el("div", {
      id: "lgt-cb-overlay",
      style:
        "display:none;position:fixed;top:0;left:0;right:0;bottom:0;width:100%;height:100%;z-index:2147483001;" +
        "background:rgba(10,12,16,0.62);font-family:sans-serif;color:#E6EAF0;" +
        "align-items:center;justify-content:center;padding:12px;box-sizing:border-box;" +
        "-webkit-transform:translateZ(0);transform:translateZ(0);"
    }, document.body);
    enforceLayer();
    stopEvents(overlay);
    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay) togglePanel(false);
    });

    var card = el("div", {
      style:
        "width:100%;max-width:680px;max-height:92vh;display:flex;flex-direction:column;" +
        "background:#202226;border:1px solid #3C414A;border-radius:10px;" +
        "box-shadow:0 12px 36px rgba(0,0,0,0.6);overflow:hidden;"
    }, overlay);

    var header = el("div", {
      style:
        "display:flex;align-items:center;justify-content:space-between;padding:8px 12px;" +
        "background:#181A1E;border-bottom:1px solid #31363E;"
    }, card);
    el("div", { text: "RPG 数据修改箱 · 轻量版 (F9)", style: "font-size:14px;font-weight:bold;color:#E8ECF2;" }, header);
    var hBtns = el("div", { style: "display:flex;" }, header);
    btn("刷新", "#385573", render, hBtns);
    btn("关闭", "#8A3333", function () { togglePanel(false); }, hBtns);

    bodyBox = el("div", {
      style: "padding:10px 12px;overflow-y:auto;flex:1;font-size:13px;"
    }, card);

    statusBar = el("div", {
      text: "就绪（修改前建议先另存新档）",
      style:
        "padding:5px 12px;font-size:11px;color:#AEB6C2;background:#181A1E;" +
        "border-top:1px solid #31363E;"
    }, card);
  }

  function togglePanel(force) {
    ensureUi();
    enforceLayer();
    state.open = (typeof force === "boolean") ? force : !state.open;
    overlay.style.display = state.open ? "flex" : "none";
    if (state.open) render();
  }

  function renderRpgmTabs(container) {
    var nav = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:10px;" }, container);
    var defs = [
      ["res", "资源 / 辅助"],
      ["actor", "角色属性"],
      ["item", "物品 / 装备"],
      ["sv", "开关 / 变量"]
    ];
    for (var i = 0; i < defs.length; i++) {
      (function (k, lbl) {
        var active = state.tab === k;
        btn(lbl, active ? "#385573" : "#2B2F36", function () {
          state.tab = k;
          render();
        }, nav);
      })(defs[i][0], defs[i][1]);
    }
  }

  function renderRpgmRes(container) {
    installRpgmHooks();
    var gRow = el("div", { style: "display:flex;flex-wrap:wrap;align-items:center;margin-bottom:10px;" }, container);
    el("span", { text: "金币：" }, gRow);
    var gInp = el("input", {
      type: "number",
      value: String($gameParty.gold()),
      style: "width:120px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:4px 6px;"
    }, gRow);
    btn("设定", "#385573", function () {
      var val = parseInt(gInp.value, 10);
      if (isNaN(val)) return;
      $gameParty.gainGold(val - $gameParty.gold());
      setStatus("金币已设为 " + $gameParty.gold());
      render();
    }, gRow);
    btn("+10000", "#7A622E", function () {
      $gameParty.gainGold(10000);
      setStatus("已增加 10000 金币");
      render();
    }, gRow);
    btn("+999999", "#7A622E", function () {
      $gameParty.gainGold(999999);
      setStatus("已增加 999999 金币");
      render();
    }, gRow);

    var aRow = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:10px;" }, container);
    btn("全员满 HP/MP/TP & 清异常", "#385573", function () {
      var mem = $gameParty.members();
      for (var i = 0; i < mem.length; i++) {
        mem[i].recoverAll();
        if (typeof mem[i].setTp === "function") mem[i].setTp(mem[i].maxTp ? mem[i].maxTp() : 100);
      }
      setStatus("已恢复全员状态");
    }, aRow);
    btn("强制允许随时存档", "#7A622E", function () {
      if (window.$gameSystem && typeof $gameSystem.enableSave === "function") {
        $gameSystem.enableSave();
        setStatus("已启用当前存档权限");
      }
    }, aRow);

    var tRow = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:10px;" }, container);
    btn("战斗无敌：" + (state.godMode ? "开" : "关"), state.godMode ? "#7A622E" : "#32353B", function () {
      state.godMode = !state.godMode;
      setStatus("战斗无敌已" + (state.godMode ? "开启" : "关闭"));
      render();
    }, tRow);
    btn("一击必杀：" + (state.oneHitKill ? "开" : "关"), state.oneHitKill ? "#8A3333" : "#32353B", function () {
      state.oneHitKill = !state.oneHitKill;
      setStatus("一击必杀已" + (state.oneHitKill ? "开启" : "关闭"));
      render();
    }, tRow);
    btn("禁遇敌：" + (state.noEncounter ? "开" : "关"), state.noEncounter ? "#7A622E" : "#32353B", function () {
      state.noEncounter = !state.noEncounter;
      if (state.noEncounter && window.$gamePlayer) $gamePlayer._encounterCount = 999999;
      else if (window.$gamePlayer && typeof $gamePlayer.makeEncounterCount === "function") $gamePlayer.makeEncounterCount();
      setStatus("禁遇敌已" + (state.noEncounter ? "开启" : "关闭"));
      render();
    }, tRow);
    var throughOn = !!(window.$gamePlayer && $gamePlayer.isThrough && $gamePlayer.isThrough());
    btn("穿墙模式：" + (throughOn ? "开" : "关"), throughOn ? "#7A622E" : "#32353B", function () {
      if (window.$gamePlayer && typeof $gamePlayer.setThrough === "function") {
        $gamePlayer.setThrough(!throughOn);
        setStatus("穿墙模式已" + (!throughOn ? "开启" : "关闭"));
        render();
      }
    }, tRow);

    if (window.$gamePlayer && typeof $gamePlayer.setMoveSpeed === "function") {
      var sRow = el("div", { style: "display:flex;flex-wrap:wrap;align-items:center;margin-bottom:8px;" }, container);
      el("span", { text: "移动速度：" }, sRow);
      var spds = [3, 4, 5, 6];
      for (var s = 0; s < spds.length; s++) {
        (function (v) {
          var cur = $gamePlayer.moveSpeed && $gamePlayer.moveSpeed() === v;
          btn("x" + v, cur ? "#385573" : "#2B2F36", function () {
            $gamePlayer.setMoveSpeed(v);
            setStatus("移速已设为 " + v);
            render();
          }, sRow);
        })(spds[s]);
      }
    }

    var gsRow = el("div", { style: "display:flex;flex-wrap:wrap;align-items:center;" }, container);
    el("span", { text: "游戏倍速：" }, gsRow);
    var gSpds = [1, 2, 3, 4];
    for (var g = 0; g < gSpds.length; g++) {
      (function (v) {
        var cur = (state.gameSpeed || 1) === v;
        btn(v + "x", cur ? "#7A622E" : "#2B2F36", function () {
          state.gameSpeed = v;
          setStatus("游戏倍速已设为 " + v + "x");
          render();
        }, gsRow);
      })(gSpds[g]);
    }
  }

  function renderRpgmActor(container) {
    var list = $gameParty.members();
    if (!list || !list.length) {
      el("div", { text: "当前队伍为空。", style: "color:#AEB6C2;" }, container);
      return;
    }
    var sel = el("select", {
      style: "width:100%;max-width:300px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:5px;margin-bottom:10px;"
    }, container);
    var active = list[0];
    for (var i = 0; i < list.length; i++) {
      var ac = list[i];
      var opt = el("option", { value: String(ac.actorId()), text: "#" + ac.actorId() + " " + trText(ac.name()) + " (Lv." + ac.level + ")" }, sel);
      if (ac.actorId() === state.actorId) {
        opt.selected = true;
        active = ac;
      }
    }
    state.actorId = active.actorId();
    sel.addEventListener("change", function () {
      state.actorId = parseInt(sel.value, 10) || 0;
      render();
    });

    function addStatRow(label, val, onSet) {
      var row = el("div", { style: "display:flex;align-items:center;margin-bottom:6px;flex-wrap:wrap;" }, container);
      el("span", { text: label + "：", style: "min-width:90px;display:inline-block;" }, row);
      var inp = el("input", {
        type: "number",
        value: String(val),
        style: "width:100px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:3px 6px;"
      }, row);
      btn("应用", "#385573", function () {
        var n = parseInt(inp.value, 10);
        if (!isNaN(n)) {
          onSet(n);
          render();
        }
      }, row);
    }

    addStatRow("等级 (Lv)", active.level, function (n) {
      if (typeof active.changeLevel === "function") active.changeLevel(Math.max(1, n), false);
      setStatus("已修改等级为 " + active.level);
    });
    addStatRow("经验 (EXP)", active.currentExp ? active.currentExp() : 0, function (n) {
      if (typeof active.changeExp === "function") active.changeExp(Math.max(0, n), false);
      setStatus("已修改经验");
    });
    addStatRow("当前 HP", active.hp, function (n) {
      if (typeof active.setHp === "function") active.setHp(Math.max(1, Math.min(active.mhp, n)));
      setStatus("已修改当前 HP");
    });
    addStatRow("当前 MP", active.mp, function (n) {
      if (typeof active.setMp === "function") active.setMp(Math.max(0, Math.min(active.mmp, n)));
      setStatus("已修改当前 MP");
    });

    var pNames = ["最大HP", "最大MP", "攻击ATK", "防御DEF", "魔攻MAT", "魔防MDF", "敏捷AGI", "幸运LUK"];
    for (var pid = 0; pid < pNames.length; pid++) {
      (function (pIdx, pLabel) {
        var cur = active.param ? active.param(pIdx) : 0;
        addStatRow(pLabel, cur, function (n) {
          if (typeof active.addParam === "function") {
            active.addParam(pIdx, n - active.param(pIdx));
            setStatus(pLabel + " 已调整为 " + active.param(pIdx));
          }
        });
      })(pid, pNames[pid]);
    }
  }

  function renderRpgmItems(container) {
    var top = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:8px;align-items:center;" }, container);
    var cats = [["items", "道具"], ["weapons", "武器"], ["armors", "防具"]];
    for (var c = 0; c < cats.length; c++) {
      (function (k, lbl) {
        btn(lbl, state.itemCat === k ? "#385573" : "#2B2F36", function () {
          state.itemCat = k;
          render();
        }, top);
      })(cats[c][0], cats[c][1]);
    }
    var qInp = el("input", {
      type: "text",
      value: state.itemQuery,
      placeholder: "搜索名称或 ID...",
      style: "flex:1;min-width:140px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:4px 6px;"
    }, top);
    btn("筛选", "#7A622E", function () {
      state.itemQuery = qInp.value.trim();
      render();
    }, top);
    btn("全类 +1", "#385573", function () {
      var list = state.itemCat === "weapons" ? window.$dataWeapons : (state.itemCat === "armors" ? window.$dataArmors : window.$dataItems);
      if (!list) return;
      var cnt = 0;
      for (var bi = 1; bi < list.length; bi++) {
        if (list[bi] && list[bi].name) {
          $gameParty.gainItem(list[bi], 1);
          cnt++;
        }
      }
      setStatus("已为当前分类 " + cnt + " 种物品各 +1");
      render();
    }, top);
    btn("全类 +10", "#7A622E", function () {
      var list = state.itemCat === "weapons" ? window.$dataWeapons : (state.itemCat === "armors" ? window.$dataArmors : window.$dataItems);
      if (!list) return;
      var cnt = 0;
      for (var bi = 1; bi < list.length; bi++) {
        if (list[bi] && list[bi].name) {
          $gameParty.gainItem(list[bi], 10);
          cnt++;
        }
      }
      setStatus("已为当前分类 " + cnt + " 种物品各 +10");
      render();
    }, top);

    var db = state.itemCat === "weapons" ? window.$dataWeapons : (state.itemCat === "armors" ? window.$dataArmors : window.$dataItems);
    if (!db || !db.length) {
      el("div", { text: "数据表尚未加载。", style: "color:#AEB6C2;" }, container);
      return;
    }
    var q = state.itemQuery.toLowerCase();
    var shown = 0;
    for (var i = 1; i < db.length; i++) {
      var it = db[i];
      if (!it || !it.name) continue;
      var disp = trText(it.name);
      if (q && String(it.id).indexOf(q) < 0 && it.name.toLowerCase().indexOf(q) < 0 && disp.toLowerCase().indexOf(q) < 0) {
        continue;
      }
      shown++;
      if (shown > 60) {
        el("div", { text: "（仅显示前 60 条匹配项，请输入关键词缩小范围）", style: "color:#AEB6C2;margin-top:6px;font-size:11px;" }, container);
        break;
      }
      (function (itemObj, nm) {
        var cnt = $gameParty.numItems(itemObj);
        var row = el("div", {
          style: "display:flex;align-items:center;justify-content:space-between;padding:4px 0;border-bottom:1px solid #2A2E35;"
        }, container);
        el("span", { text: "#" + itemObj.id + " " + nm + "  [持有: " + cnt + "]" }, row);
        var bBox = el("div", { style: "display:flex;" }, row);
        btn("+1", "#385573", function () { $gameParty.gainItem(itemObj, 1); setStatus(nm + " +1"); render(); }, bBox);
        btn("+10", "#7A622E", function () { $gameParty.gainItem(itemObj, 10); setStatus(nm + " +10"); render(); }, bBox);
        btn("+99", "#7A622E", function () { $gameParty.gainItem(itemObj, 99); setStatus(nm + " +99"); render(); }, bBox);
        btn("清零", "#8A3333", function () { $gameParty.gainItem(itemObj, -$gameParty.numItems(itemObj)); setStatus(nm + " 已清零"); render(); }, bBox);
      })(it, disp);
    }
    if (shown === 0) {
      el("div", { text: "未找到匹配条目。", style: "color:#AEB6C2;" }, container);
    }
  }

  function renderRpgmSv(container) {
    el("div", {
      text: "⚠ 提示：随意修改剧情开关/变量可能跳过事件触发条件，修改前请先另存新档。",
      style: "background:#3A2F1C;color:#F0D394;border:1px solid #7A622E;border-radius:5px;padding:6px 8px;margin-bottom:8px;font-size:12px;"
    }, container);

    var top = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:8px;align-items:center;" }, container);
    btn("开关 (Switches)", state.svCat === "switches" ? "#385573" : "#2B2F36", function () { state.svCat = "switches"; state.svPage = 0; render(); }, top);
    btn("变量 (Variables)", state.svCat === "variables" ? "#385573" : "#2B2F36", function () { state.svCat = "variables"; state.svPage = 0; render(); }, top);
    var qInp = el("input", {
      type: "text",
      value: state.svQuery,
      placeholder: "搜索 ID 或名称...",
      style: "flex:1;min-width:130px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:4px 6px;"
    }, top);
    btn("筛选", "#7A622E", function () { state.svQuery = qInp.value.trim(); state.svPage = 0; render(); }, top);
    var quickRow = el("div", { style: "display:flex;flex-wrap:wrap;margin-bottom:8px;align-items:center;" }, container);
    el("span", { text: "快捷筛选：", style: "color:#AEB6C2;font-size:12px;" }, quickRow);
    var qTags = [["全部", ""], ["CG", "cg"], ["回想", "回想"], ["Scene", "scene"], ["Unlock", "unlock"]];
    for (var qt = 0; qt < qTags.length; qt++) {
      (function (lbl, kw) {
        btn(lbl, state.svQuery.toLowerCase() === kw ? "#385573" : "#2B2F36", function () {
          state.svQuery = kw;
          state.svPage = 0;
          render();
        }, quickRow);
      })(qTags[qt][0], qTags[qt][1]);
    }

    var isSw = state.svCat === "switches";
    var namesArr = (window.$dataSystem && (isSw ? $dataSystem.switches : $dataSystem.variables)) || [];
    var total = Math.max(namesArr.length - 1, 100);
    var q = state.svQuery.toLowerCase();
    var matches = [];
    for (var i = 1; i <= total; i++) {
      var rawN = namesArr[i] || "";
      var dispN = trText(rawN);
      if (q && String(i).indexOf(q) < 0 && rawN.toLowerCase().indexOf(q) < 0 && dispN.toLowerCase().indexOf(q) < 0) {
        continue;
      }
      matches.push([i, dispN || (isSw ? "(未命名开关)" : "(未命名变量)")]);
    }
    var pageSize = 50;
    var maxPage = Math.max(0, Math.ceil(matches.length / pageSize) - 1);
    if (state.svPage > maxPage) state.svPage = maxPage;
    var start = state.svPage * pageSize;
    var end = Math.min(matches.length, start + pageSize);

    var pager = el("div", { style: "display:flex;align-items:center;margin-bottom:6px;font-size:12px;color:#AEB6C2;" }, container);
    btn("上一页", "#2B2F36", function () { if (state.svPage > 0) { state.svPage--; render(); } }, pager);
    el("span", { text: "第 " + (state.svPage + 1) + "/" + (maxPage + 1) + " 页（共 " + matches.length + " 项）" }, pager);
    btn("下一页", "#2B2F36", function () { if (state.svPage < maxPage) { state.svPage++; render(); } }, pager);

    for (var m = start; m < end; m++) {
      (function (id, nm) {
        var row = el("div", {
          style: "display:flex;align-items:center;justify-content:space-between;padding:4px 0;border-bottom:1px solid #2A2E35;"
        }, container);
        el("span", { text: "#" + id + " " + nm, style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:58%;" }, row);
        if (isSw) {
          var on = !!$gameSwitches.value(id);
          btn(on ? "ON" : "OFF", on ? "#7A622E" : "#32353B", function () {
            $gameSwitches.setValue(id, !on);
            setStatus("开关 #" + id + " -> " + (!on ? "ON" : "OFF"));
            render();
          }, row);
        } else {
          var curV = $gameVariables.value(id);
          var box = el("div", { style: "display:flex;align-items:center;" }, row);
          var vinp = el("input", {
            type: "text",
            value: curV === undefined || curV === null ? "0" : String(curV),
            style: "width:90px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:2px 5px;"
          }, box);
          btn("设置", "#385573", function () {
            var raw = vinp.value;
            var num = Number(raw);
            var parsed = (raw.trim() !== "" && !isNaN(num)) ? num : raw;
            $gameVariables.setValue(id, parsed);
            setStatus("变量 #" + id + " -> " + String(parsed));
            render();
          }, box);
        }
      })(matches[m][0], matches[m][1]);
    }
  }

  function renderSugarCube(container) {
    el("div", {
      text: "Twine / SugarCube 变量修改器（修改前请先另存新档）",
      style: "background:#3A2F1C;color:#F0D394;border:1px solid #7A622E;border-radius:5px;padding:6px 8px;margin-bottom:8px;font-size:12px;"
    }, container);
    var top = el("div", { style: "display:flex;margin-bottom:8px;flex-wrap:wrap;" }, container);
    var qInp = el("input", {
      type: "text",
      value: state.twQuery,
      placeholder: "搜索变量名...",
      style: "flex:1;min-width:140px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:4px 6px;"
    }, top);
    btn("筛选", "#7A622E", function () { state.twQuery = qInp.value.trim(); render(); }, top);
    btn("刷新当前段落", "#385573", function () {
      try {
        if (SugarCube.Engine && typeof SugarCube.Engine.show === "function") SugarCube.Engine.show();
        setStatus("已刷新当前段落显示");
      } catch (_e) {}
    }, top);

    var vars = SugarCube.State.variables;
    var q = state.twQuery.toLowerCase();
    var keys = Object.keys(vars).sort();
    var shown = 0;
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (q && k.toLowerCase().indexOf(q) < 0) continue;
      var val = vars[k];
      var tp = typeof val;
      if (tp !== "number" && tp !== "boolean" && tp !== "string") continue;
      shown++;
      if (shown > 120) {
        el("div", { text: "（仅显示前 120 个变量，请输入关键词缩小范围）", style: "color:#AEB6C2;margin-top:6px;font-size:11px;" }, container);
        break;
      }
      (function (name, cur, kind) {
        var row = el("div", {
          style: "display:flex;align-items:center;justify-content:space-between;padding:4px 0;border-bottom:1px solid #2A2E35;"
        }, container);
        el("span", { text: "$" + name + " (" + kind + ")" }, row);
        if (kind === "boolean") {
          btn(cur ? "true" : "false", cur ? "#7A622E" : "#32353B", function () {
            vars[name] = !cur;
            setStatus("$" + name + " -> " + String(!cur));
            render();
          }, row);
        } else {
          var box = el("div", { style: "display:flex;" }, row);
          var inp = el("input", {
            type: "text",
            value: String(cur),
            style: "width:110px;background:#15171A;color:#FFF;border:1px solid #4A4F58;border-radius:4px;padding:2px 5px;"
          }, box);
          btn("设置", "#385573", function () {
            if (kind === "number") {
              var n = Number(inp.value);
              if (isNaN(n)) return;
              vars[name] = n;
              setStatus("$" + name + " -> " + n);
            } else {
              vars[name] = inp.value;
              setStatus("$" + name + " 已更新");
            }
            render();
          }, box);
        }
      })(k, val, tp);
    }
    if (shown === 0) {
      el("div", { text: "当前未检测到可编辑的基础类型变量。", style: "color:#AEB6C2;" }, container);
    }
  }

  function render() {
    if (!bodyBox) return;
    bodyBox.innerHTML = "";
    if (hasRpgm()) {
      renderRpgmTabs(bodyBox);
      if (state.tab === "actor") renderRpgmActor(bodyBox);
      else if (state.tab === "item") renderRpgmItems(bodyBox);
      else if (state.tab === "sv") renderRpgmSv(bodyBox);
      else renderRpgmRes(bodyBox);
    } else if (hasSugarCube()) {
      renderSugarCube(bodyBox);
    } else {
      el("div", {
        text: "请先进入游戏存档后再点击右上角「刷新」读取数据。（当前支持 RPG Maker MV/MZ 与 Twine/SugarCube）",
        style: "padding:18px 8px;color:#AEB6C2;text-align:center;"
      }, bodyBox);
    }
  }

  var booted = false;

  function boot() {
    if (booted || !document.body) return;
    booted = true;
    ensureUi();
    if (window && typeof window.addEventListener === "function") {
      window.addEventListener("load", enforceLayer, false);
    }
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "F9" || ev.keyCode === 120) {
        ev.preventDefault();
        togglePanel();
      }
    }, true);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, false);
  } else {
    boot();
  }
})();
"""

RENPY_CHEAT_BOX_RPY = r'''# LocalGameTranslator - Optional Ren'Py Data Cheat Box (MITNC-1.0)
# Unlocks official developer console (Shift+O) and adds a compact top-right toggle button.
init 998 python:
    config.developer = True
    config.console = True

    _LGT_CB_SKIP_NAMES = set([
        "config", "preferences", "persistent", "store", "renpy", "gui", "style",
        "layout", "tooltip", "main_menu", "suppress_overlay", "adv", "nvl",
        "narrator", "centered", "extend", "vcentered", "define", "default",
        "save_name", "mouse_visible", "suppress_underlay", "suppress_transition",
        "quick_menu", "menu", "true", "false", "none", "True", "False", "None",
    ])

    def _lgt_cb_is_editable(name, val):
        if not name or name.startswith("_") or name in _LGT_CB_SKIP_NAMES:
            return False
        if isinstance(val, bool):
            return True
        if isinstance(val, (int, float)):
            return True
        return False

    def _lgt_cb_list_vars(query=""):
        q = (query or "").strip().lower()
        items = []
        d = renpy.store.__dict__
        for k, v in d.items():
            if not _lgt_cb_is_editable(k, v):
                continue
            if q and q not in k.lower():
                continue
            items.append((k, v))
        items.sort(key=lambda pair: pair[0].lower())
        return items[:80]

    def _lgt_cb_adjust(name, delta):
        try:
            cur = getattr(renpy.store, name)
            if isinstance(cur, bool):
                setattr(renpy.store, name, not cur)
            elif isinstance(cur, int):
                setattr(renpy.store, name, cur + int(delta))
            elif isinstance(cur, float):
                setattr(renpy.store, name, cur + float(delta))
            renpy.restart_interaction()
        except Exception:
            pass

    def _lgt_cb_set(name, raw_val):
        try:
            cur = getattr(renpy.store, name)
            s = str(raw_val).strip()
            if isinstance(cur, bool):
                setattr(renpy.store, name, s.lower() in ("1", "true", "yes", "on"))
            elif isinstance(cur, int):
                setattr(renpy.store, name, int(float(s)))
            elif isinstance(cur, float):
                setattr(renpy.store, name, float(s))
            renpy.restart_interaction()
        except Exception:
            pass

    def _lgt_cb_toggle(name):
        try:
            cur = getattr(renpy.store, name)
            setattr(renpy.store, name, not bool(cur))
            renpy.restart_interaction()
        except Exception:
            pass

    def _lgt_cb_enable_skip_rollback():
        try:
            config.allow_skipping = True
            config.rollback_enabled = True
            if hasattr(config, "hard_rollback_limit"):
                config.hard_rollback_limit = max(256, int(config.hard_rollback_limit or 0))
            if hasattr(renpy.store, "preferences"):
                renpy.store.preferences.skip_unseen = True
                renpy.store.preferences.skip_after_choices = True
            renpy.notify("已强制开启未读快进与回滚")
            renpy.restart_interaction()
        except Exception:
            pass

    def _lgt_cb_unlock_gallery():
        import re as _re
        cnt = 0
        pat = _re.compile(r"(?:cg|gallery|replay|scene|unlock|ending|route|seen)", _re.I)
        try:
            pobj = getattr(renpy.store, "persistent", None)
            if pobj is not None:
                for attr in dir(pobj):
                    if attr.startswith("_") or not pat.search(attr):
                        continue
                    try:
                        val = getattr(pobj, attr)
                        if isinstance(val, bool) and not val:
                            setattr(pobj, attr, True)
                            cnt += 1
                    except Exception:
                        continue
            renpy.notify("画廊辅助解锁完成，开启 %d 项开关" % cnt)
            renpy.restart_interaction()
        except Exception:
            pass

    if "lgt_cheat_toggle" not in config.overlay_screens:
        config.overlay_screens.append("lgt_cheat_toggle")

default _lgt_cb_query = ""
default _lgt_cb_input = ""
default _lgt_cb_selected = ""

screen lgt_cheat_toggle():
    zorder 250
    if not main_menu:
        textbutton "改":
            align (0.99, 0.015)
            padding (8, 4)
            background "#202226CC"
            hover_background "#385573EE"
            text_size 18
            text_color "#F2F4F8"
            action Show("lgt_cheat_box")

screen lgt_cheat_box():
    modal True
    zorder 260
    add "#00000088"
    frame:
        align (0.5, 0.5)
        xsize 760
        ysize 520
        padding (16, 14)
        background "#202226F5"
        vbox:
            spacing 8
            hbox:
                xfill True
                text "Ren'Py 数据修改箱 (控制台: Shift+O)" size 22 color "#F2F4F8"
                textbutton "关闭" action Hide("lgt_cheat_box") xalign 1.0 text_color "#F2F4F8" background "#8A3333" padding (10, 4)
            text "提示：修改变量前请先另存新档；已解锁官方开发者模式。" size 15 color "#F0D394"
            hbox:
                spacing 8
                textbutton "强制快进/回滚" action Function(_lgt_cb_enable_skip_rollback) text_size 14 text_color "#FFFFFF" background "#385573" padding (8, 3)
                textbutton "画廊辅助解锁" action Function(_lgt_cb_unlock_gallery) text_size 14 text_color "#FFFFFF" background "#7A622E" padding (8, 3)
            hbox:
                spacing 8
                text "搜索:" size 16 color "#D5DBE3" yalign 0.5
                input value VariableInputValue("_lgt_cb_query") length 32 size 16 color "#FFFFFF"
                textbutton "清空" action SetVariable("_lgt_cb_query", "") text_size 14 text_color "#F2F4F8" background "#32353B" padding (8, 3)
            viewport:
                ysize 340
                scrollbars "vertical"
                mousewheel True
                vbox:
                    spacing 4
                    for _k, _v in _lgt_cb_list_vars(_lgt_cb_query):
                        hbox:
                            xfill True
                            spacing 6
                            text "[_k] = [_v]" size 15 color "#E6EAF0" xsize 330 yalign 0.5
                            if isinstance(_v, bool):
                                textbutton ("切换" if _v else "开启") action Function(_lgt_cb_toggle, _k) text_size 14 text_color "#FFFFFF" background ("#7A622E" if _v else "#385573") padding (8, 2)
                            else:
                                textbutton "-10" action Function(_lgt_cb_adjust, _k, -10) text_size 14 text_color "#FFFFFF" background "#32353B" padding (6, 2)
                                textbutton "+10" action Function(_lgt_cb_adjust, _k, 10) text_size 14 text_color "#FFFFFF" background "#385573" padding (6, 2)
                                textbutton "+100" action Function(_lgt_cb_adjust, _k, 100) text_size 14 text_color "#FFFFFF" background "#7A622E" padding (6, 2)
                                textbutton "选定" action [SetVariable("_lgt_cb_selected", _k), SetVariable("_lgt_cb_input", str(_v))] text_size 14 text_color "#FFFFFF" background "#32353B" padding (6, 2)
            if _lgt_cb_selected:
                hbox:
                    spacing 8
                    text "精确设值 [_lgt_cb_selected]:" size 15 color "#D5DBE3" yalign 0.5
                    input value VariableInputValue("_lgt_cb_input") length 24 size 16 color "#FFFFFF"
                    textbutton "应用" action Function(_lgt_cb_set, _lgt_cb_selected, _lgt_cb_input) text_size 14 text_color "#FFFFFF" background "#385573" padding (10, 3)
'''


def strip_cheat_box_from_html(html_src: str) -> str:
    pat = re.compile(r"\n?" + re.escape(CHEAT_BOX_TAG_START) + r".*?" + re.escape(CHEAT_BOX_TAG_END) + r"\n?", re.S)
    return pat.sub("", html_src)


def inject_cheat_box_into_html(
    html_src: str,
    include_cheat_box: bool,
    inline_js: bool = False,
) -> str:
    cleaned = strip_cheat_box_from_html(html_src)
    if not include_cheat_box:
        return cleaned
    if inline_js:
        safe_js = LGT_CHEAT_BOX_JS.replace("</", "<\\/")
        tag = f"\n{CHEAT_BOX_TAG_START}<script>{safe_js}</script>{CHEAT_BOX_TAG_END}\n"
    else:
        tag = f'\n{CHEAT_BOX_TAG_START}<script src="{CHEAT_BOX_JS_FILENAME}"></script>{CHEAT_BOX_TAG_END}\n'
    if re.search(r"</body>", cleaned, re.I):
        return re.sub(r"</body>", lambda _m: tag + "</body>", cleaned, count=1, flags=re.I)
    if re.search(r"</html>", cleaned, re.I):
        return re.sub(r"</html>", lambda _m: tag + "</html>", cleaned, count=1, flags=re.I)
    return cleaned + tag
