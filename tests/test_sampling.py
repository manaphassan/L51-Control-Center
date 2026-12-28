"""One EC read supplies the dashboard and both fan gauges."""

from unittest.mock import Mock

from l51cc import telemetry
from l51cc.hw import FanInfo, HardwareError


def test_single_fan_read_and_fresh_error_state(monkeypatch):
    fans = Mock()
    readings = [FanInfo(0, 40, 53, 0), FanInfo(1, 55, 51, 0)]
    fans.read.side_effect = [readings, HardwareError('disconnected'), []]
    monkeypatch.setattr(telemetry, 'Fans', lambda: fans)
    monkeypatch.setattr(telemetry, '_read_gpu', lambda: None)
    monkeypatch.setattr(telemetry, 'cpu_package_temp', lambda: None)
    monkeypatch.setattr(telemetry.Power, 'available', lambda self: False)
    sampler = telemetry.Sampler()
    sample = sampler.read()
    assert sample.fan_infos == readings
    assert (sample.fan_duty, sample.ec_temp) == (55, 53)
    fans.read.assert_called_once()
    failed = sampler.read()
    assert failed.fan_infos is None and failed.fan_duty is None
    assert sampler.read().fan_infos == []
