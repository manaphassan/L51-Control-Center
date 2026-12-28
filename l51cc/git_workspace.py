"""Workspace data shared by the GTK 3 tray and the GTK 4 window."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache, partial
from pathlib import Path

from . import control

LANG_MAP = {
    "py": "Python", "kt": "Kotlin", "java": "Java", "js": "JavaScript",
    "ts": "TypeScript", "go": "Go", "rs": "Rust", "cpp": "C++", "c": "C",
    "sh": "Bash", "css": "CSS", "html": "HTML", "md": "Markdown",
}

# Cache parsed graph.json stats keyed by (path, mtime) to avoid re-parsing
# multi-MB files every refresh cycle.
_graph_cache: dict[tuple[str, float], dict] = {}


def _discover_projects(root: str | None = None) -> list[str]:
    """Return project directories: either from config or by scanning root."""
    cfg = control.load_config()
    git_cfg = cfg.get("git", {})

    # Explicit project list overrides root scan
    saved = git_cfg.get("projects")
    if saved and isinstance(saved, list):
        return [p for p in saved if Path(p).is_dir()]

    # Use configured root or default ~/Projects
    scan_root = root or git_cfg.get("root_path") or str(Path.home() / "Projects")
    scan_root = os.path.expanduser(scan_root)
    if not Path(scan_root).is_dir():
        return []
    return sorted(
        str(d) for d in Path(scan_root).iterdir()
        if d.is_dir() and not d.name.startswith(".")
    )


def _run_git(path: str, *args: str, timeout=5):
    return subprocess.run(
        ["git", *args], cwd=path, capture_output=True, text=True, timeout=timeout,
    )


@lru_cache(maxsize=256)
def _activity_counts(path: str, today: date, head: str) -> tuple[int, ...]:
    history = _run_git(path, "log", "--format=%aI", "--since=30 days ago", head, "--")
    history.check_returncode()
    counts = Counter(line[:10] for line in history.stdout.splitlines())
    return tuple(counts[(today - timedelta(days=i)).isoformat()] for i in range(29, -1, -1))


def commit_activity(path: str, *, _head: str | None = None) -> list[int]:
    """Return 30 daily author-date counts through today, or [] if unavailable."""
    try:
        if _head is None:
            if not (Path(path) / ".git").exists():
                return []
            revision = _run_git(path, "rev-parse", "--verify", "HEAD")
            revision.check_returncode()
            _head = revision.stdout.strip()
        return list(_activity_counts(path, date.today(), _head)) if _head else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def _check_project(path: str) -> dict:
    """Gather git status, graph info, and README for a project."""
    info: dict = {
        "name": Path(path).name, "path": path,
        "status": "no-repo", "branch": "", "last_commit": "",
        "last_commit_time": "", "uncommitted": 0, "changed_files": [],
        "has_remote": False, "remote_url": "", "ahead": 0, "behind": 0,
        "has_graph": False, "nodes": 0, "edges": 0, "communities": 0,
        "languages": [], "graph_updated": "",
        "readme": "", "has_readme": False,
        "total_commits": 0,
        "commit_activity": [],
    }
    if not (Path(path) / ".git").is_dir():
        return info

    _git = partial(_run_git, path)

    try:
        # Branch
        p = _git("branch", "--show-current")
        info["branch"] = p.stdout.strip() or "detached"

        # Status
        p = _git("status", "--short")
        lines = [ln for ln in p.stdout.strip().splitlines() if ln.strip()]
        info["uncommitted"] = len(lines)
        info["changed_files"] = lines[:25]
        info["status"] = "clean" if not lines else "dirty"

        # Last commit
        p = _git("log", "-1", "--format=%H%x00%ar%x00%h %s")
        if p.returncode == 0:
            head, info["last_commit_time"], info["last_commit"] = p.stdout.strip().split("\0", 2)
            info["commit_activity"] = commit_activity(path, _head=head)

        # Total commits
        p = _git("rev-list", "--count", "HEAD")
        if p.returncode == 0:
            info["total_commits"] = int(p.stdout.strip())


        # Remote
        p = _git("remote", "-v")
        info["has_remote"] = bool(p.stdout.strip())
        for line in p.stdout.strip().splitlines():
            if "(fetch)" in line:
                parts = line.split()
                info["remote_url"] = parts[1] if len(parts) >= 2 else ""
                break

        # Ahead/behind
        p = _git("rev-list", "--left-right", "--count", "HEAD...@{upstream}")
        if p.returncode == 0:
            parts = p.stdout.strip().split()
            if len(parts) == 2:
                info["ahead"], info["behind"] = int(parts[0]), int(parts[1])

        # Graphify — use mtime-keyed cache to avoid re-parsing large files
        gj = Path(path) / "graphify-out" / "graph.json"
        if gj.is_file():
            info["has_graph"] = True
            mtime = gj.stat().st_mtime
            cache_key = (str(gj), mtime)
            if cache_key in _graph_cache:
                info.update(_graph_cache[cache_key])
            else:
                # Evict stale entries for this path (different mtime)
                for k in [k for k in _graph_cache if k[0] == str(gj)]:
                    del _graph_cache[k]
                info["graph_updated"] = time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(mtime)
                )
                d = json.loads(gj.read_text())
                info["nodes"] = len(d.get("nodes", []))
                info["edges"] = len(d.get("links", []))
                communities: set[int] = set()
                langs: set[str] = set()
                for n in d.get("nodes", []):
                    c = n.get("community")
                    if c is not None:
                        communities.add(c)
                    src = n.get("source_file", "")
                    if "." in src:
                        ext = src.rsplit(".", 1)[-1].lower()
                        if ext in LANG_MAP:
                            langs.add(LANG_MAP[ext])
                info["communities"] = len(communities)
                info["languages"] = sorted(langs)
                _graph_cache[cache_key] = {
                    "graph_updated": info["graph_updated"],
                    "nodes": info["nodes"],
                    "edges": info["edges"],
                    "communities": info["communities"],
                    "languages": info["languages"],
                }
        else:
            # Graph file removed — clear any stale cache entries for this path
            gj_str = str(gj)
            for k in [k for k in _graph_cache if k[0] == gj_str]:
                del _graph_cache[k]

        # README
        for name in ("README.md", "README.rst", "README.txt", "README"):
            readme_path = Path(path) / name
            if readme_path.is_file():
                try:
                    info["readme"] = readme_path.read_text(errors="replace")[:8000]
                    info["has_readme"] = True
                except OSError:
                    pass
                break

    except Exception:
        info["status"] = "error"
    return info
