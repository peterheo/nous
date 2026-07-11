"""Tests for Thermal Monitor - Phase 2."""

from src.thermal.monitor import GPUState, ThermalMonitor


class TestGPUState:
    def test_gpu_state_defaults(self):
        state = GPUState()
        assert state.temp_c == 0
        assert state.clock_mhz == 0
        assert state.power_w == 0.0

    def test_gpu_state_values(self):
        state = GPUState(temp_c=75, clock_mhz=2100, power_w=280.5)
        assert state.temp_c == 75
        assert state.clock_mhz == 2100
        assert state.power_w == 280.5


class TestThermalMonitor:
    def test_thermal_monitor_init(self):
        monitor = ThermalMonitor()
        assert monitor.get_state() is not None
        assert not monitor._running

    def test_should_downgrade_default(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=50)
        assert monitor.should_downgrade() is False

    def test_should_downgrade_at_threshold(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=88)
        assert monitor.should_downgrade() is True

    def test_should_downgrade_above_threshold(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=95)
        assert monitor.should_downgrade() is True

    def test_should_pause_default(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=50)
        assert monitor.should_pause() is False

    def test_should_pause_at_threshold(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=92)
        assert monitor.should_pause() is True

    def test_can_resume_default(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=50)
        assert monitor.can_resume() is True

    def test_can_resume_hot(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=85)
        assert monitor.can_resume() is False

    def test_is_warning_default(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=50)
        assert monitor.is_warning() is False

    def test_is_warning_at_threshold(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=83)
        assert monitor.is_warning() is True

    def test_get_token_reduction_no_warning(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=70)
        assert monitor.get_token_reduction() == 0

    def test_get_token_reduction_at_warning(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=85)
        reduction = monitor.get_token_reduction()
        assert reduction == 200

    def test_get_token_reduction_above_warning(self):
        monitor = ThermalMonitor()
        monitor._current_state = GPUState(temp_c=90)
        reduction = monitor.get_token_reduction()
        assert reduction == 200
