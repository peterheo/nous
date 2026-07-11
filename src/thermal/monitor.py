"""Thermal / Power Management - GPU temperature monitoring and adaptive response."""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass

from src.config import get_config


@dataclass
class GPUState:
    temp_c: int = 0
    clock_mhz: int = 0
    power_w: float = 0.0


class ThermalMonitor:
    """Monitor GPU temperature and adapt pipeline behavior."""

    def __init__(self):
        config = get_config().section("thermal")
        self._poll_interval = config.get("poll_interval_sec", 10)
        self._thresholds = config.get("thresholds", {})
        self._current_state = GPUState()
        self._running = False
        self._thread: threading.Thread | None = None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def get_state(self) -> GPUState:
        return self._current_state

    def should_downgrade(self) -> bool:
        return self._current_state.temp_c >= self._thresholds.get("downgrade_temp", 88)

    def should_pause(self) -> bool:
        return self._current_state.temp_c >= self._thresholds.get("pause_temp", 92)

    def can_resume(self) -> bool:
        return self._current_state.temp_c <= self._thresholds.get("resume_temp", 80)

    def is_warning(self) -> bool:
        return self._current_state.temp_c >= self._thresholds.get("warning_temp", 83)

    def get_token_reduction(self) -> int:
        if self._current_state.temp_c >= self._thresholds.get("warning_temp", 83):
            return get_config().get("thermal.warning_token_reduction", 200)
        return 0

    def _poll_loop(self):
        while self._running:
            try:
                self._current_state = self._read_gpu_state()
            except Exception:
                pass
            time.sleep(self._poll_interval)

    def _read_gpu_state(self) -> GPUState:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu,clocks.current.graphics,power.draw",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return GPUState()
        parts = result.stdout.strip().split(", ")
        if len(parts) >= 3:
            return GPUState(
                temp_c=int(parts[0]),
                clock_mhz=int(parts[1]),
                power_w=float(parts[2]),
            )
        return GPUState()


thermal_monitor: ThermalMonitor | None = None


def get_thermal_monitor() -> ThermalMonitor:
    global thermal_monitor
    if thermal_monitor is None:
        thermal_monitor = ThermalMonitor()
    return thermal_monitor
