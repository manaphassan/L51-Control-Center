import os

import pytest

from l51cc import monitor, telemetry


def test_core_deltas_ignore_guest_time_and_handle_hotplug(tmp_path):
    stats = tmp_path / 'stat'
    stats.write_text('cpu 10 0 0 30\ncpu0 10 0 0 20 10 0 0 0 5 0\ncpu1 1 0 0 0\nintr 0\n')
    reader = monitor.Activity(tmp_path)
    cores, _ = reader.read()
    assert cores == {0: None, 1: None}
    stats.write_text('cpu0 15 0 0 31 14 0 0 0 10 0\ncpu2 4 0 0 3\n')
    assert reader.read()[0] == {0: 25.0, 2: None}
    assert reader.read()[0] == {0: None, 2: None}


def test_process_cpu_rss_and_pid_reuse(tmp_path, monkeypatch):
    times = iter([10, 12, 14, 16])
    monkeypatch.setattr(monitor.time, 'monotonic', lambda: next(times))
    path = tmp_path / '43' / 'stat'
    path.parent.mkdir()
    (tmp_path / '15').mkdir()  # process gone before its stat file was opened
    (tmp_path / '15' / 'stat').write_text('truncated')
    def write(ticks, start):
        path.write_text('43 (test ) app) S ' + '0 ' * 10 + f'{ticks} 0 ' + '0 ' * 6 + f'{start} 0 400\n')
    reader = monitor.Activity(tmp_path)
    write(10, 7)
    assert reader.read()[1][0].cpu is None
    write(10 + 3 * os.sysconf('SC_CLK_TCK'), 7)
    proc = reader.read()[1][0]
    assert (proc.pid, proc.name, proc.cpu) == (43, 'test ) app', 150.0)
    assert proc.rss_mib == pytest.approx(400 * os.sysconf('SC_PAGE_SIZE') / 2**20)
    write(1000, 8)
    assert reader.read()[1][0].cpu is None
    path.unlink()
    assert reader.read()[1] == []


def test_memory_readings_include_swap_and_allow_no_swap(tmp_path):
    mem = tmp_path / 'meminfo'
    base = 'MemTotal: 4194304 kB\nMemAvailable: 1048576 kB\n'
    mem.write_text(base + 'SwapTotal: 2097152 kB\nSwapFree: 524288 kB\n')
    assert telemetry._read_ram(mem) == (3, 4, 1.5, 2)
    mem.write_text(base + 'SwapTotal: 0 kB\nSwapFree: 0 kB\n')
    assert telemetry._read_ram(mem) == (3, 4, 0, 0)
    mem.write_text(base)
    assert telemetry._read_ram(mem) == (3, 4, None, None)
