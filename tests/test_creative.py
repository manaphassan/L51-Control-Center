"""Creative scene integration without touching hardware or user preferences."""

from unittest.mock import patch

import pytest

from l51cc import control, dial, gpu, scenes


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(control, '_CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(control, '_CONFIG_FILE', str(tmp_path / 'config.json'))
    with patch.object(scenes, 'apply_parts', return_value=[]) as apply:
        yield apply


def test_creative_defaults_and_return_to_work(isolated):
    control.save_config(gpu_default='integrated', gpu_apps={'editor': 'system'},
                        pad_buttons={'0': 'keys:b', '1': 'none'}, dial_mode='volume')
    assert scenes.apply_scene('creative') == []
    scene = isolated.call_args.args[0]
    assert scene['power'] == {'profile': 'performance'}
    assert scene['fans'] == {'mode': 'auto'}
    assert scene['kbd']['effect'] == 'none'
    assert gpu.preference(control.load_config(), 'zed') == 'discrete'
    assert gpu.preference(control.load_config(), 'editor') == 'system'
    pad = dial.settings()
    assert pad['mode'] == 'volume'
    assert pad['buttons'][0] == 'keys:b' and pad['buttons'][1] == 'none'
    assert pad['buttons'][2] == 'keys:['
    for binding in pad['buttons'].values():
        dial.validate_binding(binding)
    scenes.apply_scene('work')
    assert gpu.preference(control.load_config(), 'zed') == 'integrated'
    assert 2 not in dial.settings()['buttons']


def test_automation_does_not_rewrite_manual_workspace():
    scenes.apply_scene('creative', persist=False)
    assert not control.load_config().get('creative_mode')
    scenes.apply_scene('creative')
    scenes.apply_scene('night', persist=False)
    assert control.load_config()['creative_mode']


def test_existing_custom_creative_scene_is_not_repurposed():
    scenes.save_scene('creative', {'title': 'Existing', 'fans': {'mode': 'auto'}})
    scenes.apply_scene('creative')
    assert not control.load_config().get('creative_mode')
    assert not scenes.load_scenes()['creative'].get('power')
