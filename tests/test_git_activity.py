"""Activity scans must not run the full project inspection."""

from datetime import date
from subprocess import CompletedProcess, TimeoutExpired, run
import sys
from unittest.mock import Mock

import pytest

from l51cc import git_workspace as git


def test_workspace_scanner_does_not_load_a_gtk_version():
    run([sys.executable, '-c', f'import sys; import {git.__name__}; assert "gi.repository.Gtk" not in sys.modules'],
        check=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / '.git').mkdir()
    clock = Mock(wraps=date)
    clock.today.return_value = date(2026, 1, 31)
    run = Mock()
    monkeypatch.setattr(git, 'date', clock)
    monkeypatch.setattr(git.subprocess, 'run', run)
    return str(tmp_path), clock, run


def ok(output):
    return CompletedProcess([], 0, output)


def test_activity_only_reads_head_and_history_on_miss(repo):
    path, clock, run = repo
    head = ok('a' * 40)
    changed = ok('a' * 39 + 'b')
    history = ok('2026-01-31T10:00:00+01:00\n2026-01-31\n2026-01-02\n2026-01-01\n')
    run.side_effect = [head, history, head, changed, ok('2026-01-31'), changed, ok('2026-01-31')]
    counts = git.commit_activity(path)
    assert counts == [1] + [0] * 28 + [2]
    counts.clear()
    assert git.commit_activity(path)[-1] == 2
    assert git.commit_activity(path)[-1] == 1
    clock.today.return_value = date(2026, 2, 1)
    assert git.commit_activity(path)[-2:] == [1, 0]
    assert [call.args[0][1] for call in run.call_args_list] == [
        'rev-parse', 'log', 'rev-parse', 'rev-parse', 'log', 'rev-parse', 'log',
    ]


def test_project_reuses_dashboard_history_and_last_commit_sha(repo):
    path, _, run = repo
    head = 'a' * 40
    run.side_effect = [
        ok(head), ok('2026-01-31'),  # dashboard
        ok('main'), ok(''), ok(f'{head}\x002 hours ago\x00aaaaaaa subject'),
        ok('1'), ok(''), ok(''),
    ]
    counts = git.commit_activity(path)
    project = git._check_project(path)
    assert project['status'] == 'clean'
    assert project['commit_activity'] == counts == [0] * 29 + [1]
    assert project['last_commit'] == 'aaaaaaa subject'
    assert project['last_commit_time'] == '2 hours ago'
    assert run.call_count == 8


def test_non_repo_skips_git(tmp_path, monkeypatch):
    run = Mock()
    monkeypatch.setattr(git.subprocess, 'run', run)
    assert git.commit_activity(str(tmp_path)) == []
    run.assert_not_called()


def test_errors_are_not_cached_and_empty_history_is(repo):
    path, _, run = repo
    head = ok('a' * 40)
    failed = CompletedProcess([], 128, '')
    run.side_effect = [OSError(), failed, head, TimeoutExpired('git', 5), head, failed, head, ok(''), head]
    for _ in range(4):
        assert git.commit_activity(path) == []
    assert git.commit_activity(path) == [0] * 30
    assert git.commit_activity(path) == [0] * 30
