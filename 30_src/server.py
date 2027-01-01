# -*- coding: utf-8 -*-
"""本地 llama-server.exe 生命周期管理（动态测算可用显存跑满并发 + 无日志零开销 + OOM 自动降档）。"""
from __future__ import annotations

import atexit
import os
import socket
import subprocess
import time
from typing import Tuple

import httpx

from .config import AppConfig, LLAMA_DIR, LOGS_DIR


def _find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def query_gpu_vram_mb() -> Tuple[int, int] | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            timeout=5,
            text=True,
        )
        first = out.strip().splitlines()[0]
        parts = [int(x.strip()) for x in first.split(",")[:2]]
        return (parts[0], parts[1])
    except Exception:
        return None


class LlamaServer:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.host = cfg.server_host
        self.port = cfg.server_port or _find_free_port(self.host)
        self.base_url = f"http://{self.host}:{self.port}"
        self.proc: subprocess.Popen | None = None
        self.log_path = os.path.join(LOGS_DIR, "llama_server.log")
        self._log_file = None
        self.active_slots: int = max(1, int(cfg.parallel_slots))
        self.active_ctx: int = int(cfg.ctx_size)
        self.active_ubatch: int = int(cfg.ubatch_size)

    def _plan_vram(self) -> Tuple[int, int, int, str]:
        model_mb = os.path.getsize(self.cfg.model_abs_path) / (1024 * 1024)
        ctx_per_slot = max(384, int(self.cfg.ctx_per_slot))
        min_slots = max(1, int(self.cfg.min_parallel_slots))
        max_slots = max(min_slots, int(self.cfg.max_parallel_slots))
        ubatch = int(self.cfg.ubatch_size)

        if self.cfg.backend == "cpu" or int(self.cfg.gpu_layers) == 0:
            slots = max(1, min(8, int(self.cfg.parallel_slots)))
            ctx = max(1024, slots * 512)
            return slots, ctx, min(ubatch, 256), f"CPU 推理模式 slots={slots} ctx={ctx}"

        if not self.cfg.auto_vram or self.cfg.backend == "vulkan":
            slots = max(min_slots, min(max_slots, int(self.cfg.parallel_slots)))
            ctx = max(int(self.cfg.ctx_size), slots * ctx_per_slot)
            return slots, ctx, min(ubatch, 512 if self.cfg.backend == "vulkan" else ubatch), f"{self.cfg.backend.upper()} 模式 slots={slots} ctx={ctx}"

        vram = query_gpu_vram_mb()
        if not vram:
            slots = max(min_slots, min(16, int(self.cfg.parallel_slots)))
            ctx = max(int(self.cfg.ctx_size), slots * ctx_per_slot)
            return slots, ctx, min(ubatch, 512), f"未检测到 nvidia-smi（通用 GPU/Vulkan），slots={slots} ctx={ctx}"

        free_mb, total_mb = vram
        reserve_mb = max(512, int(self.cfg.vram_reserve_mb))
        kv_f16 = (
            str(self.cfg.cache_type_k).lower() == "f16"
            or str(self.cfg.cache_type_v).lower() == "f16"
        )
        base_mb_per_slot = 48.0 if model_mb >= 3500 else 17.5
        if kv_f16:
            base_mb_per_slot *= 1.7
        mb_per_slot = base_mb_per_slot * (ctx_per_slot / 512.0)

        if free_mb >= 5500 and model_mb < 3500 and max_slots >= 64:
            max_slots = max(max_slots, 96)

        compute_overhead_mb = 900 if model_mb >= 3500 else 680
        if free_mb >= 5500 and model_mb < 3500 and ubatch < 2048:
            ubatch = 2048
            compute_overhead_mb = 750

        kv_budget_mb = free_mb - reserve_mb - model_mb - compute_overhead_mb
        if kv_budget_mb < min_slots * mb_per_slot:
            ubatch = min(ubatch, 1024)
            compute_overhead_mb = 680 if model_mb < 3500 else compute_overhead_mb
            kv_budget_mb = free_mb - reserve_mb - model_mb - compute_overhead_mb
        if kv_budget_mb < min_slots * mb_per_slot:
            ubatch = min(ubatch, 512)
            compute_overhead_mb = max(480, compute_overhead_mb - 180)
            kv_budget_mb = free_mb - reserve_mb - model_mb - compute_overhead_mb

        raw_slots = int(kv_budget_mb // max(mb_per_slot, 1.0))
        slots = max(min_slots, min(max_slots, (raw_slots // 4) * 4 if raw_slots >= 4 else raw_slots))
        ctx = slots * ctx_per_slot

        est_use_mb = int(model_mb + compute_overhead_mb + slots * mb_per_slot)
        info = (
            f"当前空闲 {free_mb}/{total_mb} MiB | 保留安全余量 {reserve_mb} MiB | "
            f"自动分配 {slots} 并发槽 (ctx={ctx}, ub={ubatch}, 预计占用 ~{est_use_mb} MiB)"
        )
        return slots, ctx, ubatch, info

    def effective_parallel(self) -> int:
        return self.active_slots

    def _launch_once(self, slots: int, ctx_size: int, ubatch: int, timeout_s: float) -> bool:
        exe = self.cfg.llama_server_exe
        model = self.cfg.model_abs_path
        batch_min = ubatch * 4 if ubatch >= 1024 else ubatch * 2
        batch = min(16384, max(int(self.cfg.batch_size), batch_min))

        cmd = [
            exe,
            "-m", model,
            "--host", self.host,
            "--port", str(self.port),
            "-ngl", "0" if self.cfg.backend == "cpu" else str(self.cfg.gpu_layers),
            "-c", str(ctx_size),
            "-np", str(slots),
            "-b", str(batch),
            "-ub", str(ubatch),
            "-fa", "off" if self.cfg.backend == "cpu" else str(self.cfg.flash_attn),
            "-ctk", str(self.cfg.cache_type_k),
            "-ctv", str(self.cfg.cache_type_v),
            "--kv-unified",
            "--cont-batching",
            "--no-ui",
        ]
        if self.cfg.disable_server_log:
            cmd.append("--log-disable")
            stdout_target = subprocess.DEVNULL
            stderr_target = subprocess.DEVNULL
        else:
            os.makedirs(LOGS_DIR, exist_ok=True)
            self._log_file = open(self.log_path, "w", encoding="utf-8", errors="replace")
            stdout_target = self._log_file
            stderr_target = subprocess.STDOUT

        env = os.environ.copy()
        env["PATH"] = LLAMA_DIR + os.pathsep + env.get("PATH", "")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            cmd,
            cwd=LLAMA_DIR,
            env=env,
            stdout=stdout_target,
            stderr=stderr_target,
            creationflags=creationflags,
        )

        t0 = time.time()
        health_url = f"{self.base_url}/health"
        with httpx.Client(timeout=2.0) as client:
            while time.time() - t0 < timeout_s:
                if self.proc.poll() is not None:
                    self._close_log()
                    return False
                try:
                    r = client.get(health_url)
                    if r.status_code == 200:
                        return True
                except Exception:
                    pass
                time.sleep(0.25)

        self.stop()
        return False

    def start(self, timeout_s: float = 90.0) -> str:
        exe = self.cfg.llama_server_exe
        model = self.cfg.model_abs_path
        if not os.path.isfile(exe):
            raise FileNotFoundError(f"未找到 llama-server.exe: {exe}")
        if not os.path.isfile(model):
            raise FileNotFoundError(f"未找到模型文件: {model}")

        slots, ctx_size, ubatch, vram_info = self._plan_vram()
        print(f"[VRAM] {vram_info}", flush=True)
        atexit.register(self.stop)

        attempts = [(slots, ctx_size, ubatch)]
        if slots > 8:
            half = max(8, (slots // 2 // 4) * 4 or 8)
            attempts.append((half, half * max(384, int(self.cfg.ctx_per_slot)), min(ubatch, 512)))

        for idx, (s, c, ub) in enumerate(attempts):
            if idx > 0:
                print(f"[VRAM] 检测到启动显存紧张，自动安全降档重试: slots={s}, ctx={c}, ub={ub}", flush=True)
            if self._launch_once(s, c, ub, timeout_s):
                self.active_slots = s
                self.active_ctx = c
                self.active_ubatch = ub
                return self.base_url

        raise RuntimeError(f"llama-server 启动失败（已尝试降档 slots={[a[0] for a in attempts]}）。")

    def is_healthy(self, timeout_s: float = 3.0) -> bool:
        if self.proc is None or self.proc.poll() is not None:
            return False
        try:
            with httpx.Client(timeout=timeout_s) as client:
                r = client.get(f"{self.base_url}/health")
                return r.status_code == 200
        except Exception:
            return False

    def restart(self, step_down: bool = False, timeout_s: float = 90.0) -> str:
        prev_slots = max(1, int(self.active_slots))
        ctx_per_slot = max(384, int(self.cfg.ctx_per_slot))
        self.stop()
        time.sleep(0.6)

        if step_down:
            floor = max(2, min(4, int(self.cfg.min_parallel_slots)))
            half_raw = prev_slots // 2
            if half_raw >= 4:
                new_slots = (half_raw // 4) * 4
            else:
                new_slots = max(floor, half_raw)
            if prev_slots > 2 and new_slots >= prev_slots:
                new_slots = max(2, prev_slots - 1)
            new_slots = max(1, new_slots)
            new_ctx = max(1024, new_slots * ctx_per_slot)
            new_ub = min(int(self.active_ubatch or self.cfg.ubatch_size), 512)
            attempts = [(new_slots, new_ctx, new_ub)]
        else:
            slots, ctx_size, ubatch, vram_info = self._plan_vram()
            print(f"[VRAM] 重启重新规划: {vram_info}", flush=True)
            attempts = [(slots, ctx_size, ubatch)]

        first_s, _first_c, first_ub = attempts[0]
        if first_s > 4:
            fallback_s = max(2, (first_s // 2 // 4) * 4 or max(2, first_s // 2))
            if fallback_s < first_s:
                attempts.append((fallback_s, max(1024, fallback_s * ctx_per_slot), min(first_ub, 512)))

        for idx, (s, c, ub) in enumerate(attempts):
            if idx > 0:
                print(f"[VRAM] 重启仍显存紧张，二次降档: slots={s}, ctx={c}, ub={ub}", flush=True)
            if self._launch_once(s, c, ub, timeout_s):
                self.active_slots = s
                self.active_ctx = c
                self.active_ubatch = ub
                return self.base_url

        raise RuntimeError(f"llama-server 重启失败（已尝试 slots={[a[0] for a in attempts]}）。")

    def _close_log(self):
        if self._log_file:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

    def stop(self):
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._close_log()

    def __enter__(self) -> "LlamaServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()
