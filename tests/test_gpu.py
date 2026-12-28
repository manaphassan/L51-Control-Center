from l51cc import gpu


def test_scan_distinguishes_declared_and_likely_gpu_apps():
    assert gpu.gpu_hint('steam.desktop', 'Game;', True) == 'Requests a dedicated GPU'
    assert gpu.gpu_hint('dev.zed.Zed.desktop', 'IDE;', False) == 'Zed uses Vulkan'
    assert gpu.gpu_hint('browser.desktop', 'Network;WebBrowser;', False)
    assert gpu.gpu_hint('renderer.desktop', 'Graphics;3DGraphics;', False)
    assert not gpu.gpu_hint('notes.desktop', 'TextEditor;IDE;', False)
    assert not gpu.gpu_hint('unknown.desktop', None, False)


def test_override_survives_default_changes():
    cfg = {'gpu_default': 'integrated', 'gpu_apps': {'zed.desktop': 'discrete'}}
    assert gpu.preference(cfg, 'zed.desktop') == 'discrete'
    assert gpu.preference(cfg, 'browser.desktop') == 'integrated'
    cfg['gpu_apps'].clear()
    assert gpu.preference(cfg, 'zed.desktop') == 'integrated'
    assert gpu.preference({}, 'zed.desktop') == 'system'


def test_environment_by_role_not_index():
    devices = [{'Discrete': True, 'Environment': ['VENDOR', 'nvidia', 'FILTER', '*nvidia*']},
               {'Discrete': False, 'Environment': ['DRI_PRIME', 'pci-intel']}]
    assert gpu.environment(devices, 'integrated') == {'DRI_PRIME': 'pci-intel'}
    assert gpu.environment(devices, 'discrete') == {'VENDOR': 'nvidia', 'FILTER': '*nvidia*'}
    assert gpu.environment(devices[:1], 'integrated') is None
    assert gpu.environment([], 'system') == {}


def test_only_active_processes():
    output = ('# gpu pid type fb ccpm command\n0 42 C+G 6 0 zed\n0 - - - - -\n'
              '0 51 G - - display server\n')
    assert gpu.processes(output) == [(42, 'zed', 6), (51, 'display server', None)]
    assert gpu.processes('# gpu pid type fb command\n0 42 G 0 zed   ') == [(42, 'zed', 0)]
    assert not gpu.processes('Unsupported')


def test_device_roles_match_launch_environment():
    assert gpu.role({'Default': True, 'Discrete': True}) == 'discrete'
    assert gpu.role({'Default': True}) == 'integrated'
    assert gpu.role({'Default': False}) == 'discrete'


def test_intel_clock_is_optional(tmp_path):
    assert gpu.intel_clock(tmp_path) is None
    clock = tmp_path / 'card2/gt/gt0/rps_act_freq_mhz'
    clock.parent.mkdir(parents=True)
    clock.write_text('383\n')
    clock.with_name('rps_max_freq_mhz').write_text('1150\n')
    assert gpu.intel_clock(tmp_path) == (383, 1150)
    clock.write_text('unavailable')
    assert gpu.intel_clock(tmp_path) is None
