"""Git page: workspace dashboard — Metro tile cards with drill-in status and README."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

from .helpers import _label  # noqa: E402

try:
    gi.require_version("WebKit", "6.0")
    from gi.repository import WebKit  # noqa: E402
    HAS_WEBKIT = True
except (ValueError, ImportError):
    HAS_WEBKIT = False

try:
    import markdown as _md
    HAS_MARKDOWN = True
except ImportError:
    HAS_MARKDOWN = False

from .. import control  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GRAPHIFY_BIN = os.path.expanduser("~/.local/bin/graphify")
GRAPH_VIEWER_HTML = os.path.join(HERE, "graph_viewer.html")
LANG_MAP = {
    "py": "Python", "kt": "Kotlin", "java": "Java", "js": "JavaScript",
    "ts": "TypeScript", "go": "Go", "rs": "Rust", "cpp": "C++", "c": "C",
    "sh": "Bash", "css": "CSS", "html": "HTML", "md": "Markdown",
}
REFRESH_SECONDS = 15

# Cache parsed graph.json stats keyed by (path, mtime) to avoid re-parsing
# multi-MB files every refresh cycle.
_graph_cache: dict[tuple[str, float], dict] = {}

# Cache commit-activity histograms keyed by (path, head_sha) so unchanged
# repos skip the git-log scan on every refresh cycle.
_activity_cache: dict[tuple[str, str], list[int]] = {}

# Dark-themed HTML wrapper for rendered markdown
_MD_HTML_TEMPLATE = """
<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
:root { color-scheme: dark; }
body {
  font-family: system-ui, -apple-system, sans-serif;
  font-size: 14px; line-height: 1.6; color: #ccc;
  background: transparent; margin: 16px 20px;
}
h1 { font-size: 22px; font-weight: 300; border-bottom: 1px solid #333; padding-bottom: 8px; color: #eee; }
h2 { font-size: 18px; font-weight: 400; color: #ddd; margin-top: 24px; }
h3 { font-size: 15px; font-weight: 600; color: #ccc; }
a { color: #9d7fff; text-decoration: none; }
a:hover { text-decoration: underline; }
code { background: #1e2030; padding: 2px 6px; border-radius: 3px; font-size: 13px; }
pre { background: #1e2030; padding: 12px 16px; border-radius: 3px; overflow-x: auto; border-left: 3px solid #6c3fff; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%%; margin: 12px 0; }
th, td { border: 1px solid #333; padding: 6px 12px; text-align: left; }
th { background: #1e2030; font-weight: 600; }
blockquote { border-left: 3px solid #6c3fff; margin: 12px 0; padding: 4px 16px; opacity: 0.8; }
img { max-width: 100%%; border-radius: 4px; }
ul, ol { padding-left: 24px; }
li { margin: 4px 0; }
hr { border: none; border-top: 1px solid #333; margin: 20px 0; }
</style></head><body>
%s
</body></html>
"""


# --------------------------------------------------------------------------- #
# Data helpers
# --------------------------------------------------------------------------- #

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

    def _git(*args, timeout=5):
        return subprocess.run(
            ["git", *args], cwd=path,
            capture_output=True, text=True, timeout=timeout,
        )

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
        p = _git("log", "--oneline", "-1", "--format=%h %s")
        info["last_commit"] = p.stdout.strip()
        p = _git("log", "-1", "--format=%ar")
        info["last_commit_time"] = p.stdout.strip()

        # Total commits
        p = _git("rev-list", "--count", "HEAD")
        if p.returncode == 0:
            info["total_commits"] = int(p.stdout.strip())

        # Commit activity (last 30 days, one count per day)
        head_sha = info.get("last_commit", "")[:7]
        cache_key = (path, head_sha)
        if cache_key in _activity_cache:
            info["commit_activity"] = _activity_cache[cache_key]
        else:
            p = _git("log", "--format=%aI", "--since=30 days ago")
            if p.returncode == 0:
                from collections import Counter
                from datetime import date, timedelta
                day_counts = Counter(
                    line[:10] for line in p.stdout.strip().splitlines() if line
                )
                today = date.today()
                info["commit_activity"] = [
                    day_counts.get(
                        (today - timedelta(days=29 - i)).isoformat(), 0
                    )
                    for i in range(30)
                ]
            _activity_cache[cache_key] = info["commit_activity"]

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


# --------------------------------------------------------------------------- #
# Small widget helpers
# --------------------------------------------------------------------------- #



def _dot(state: str, size: int = 10) -> Gtk.Box:
    dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    dot.add_css_class("status-dot")
    dot.set_size_request(size, size)
    if state == "warn":
        dot.add_css_class("warn")
    elif state == "bad":
        dot.add_css_class("bad")
    return dot


def _status_css(status: str) -> str:
    return {"clean": "ok", "dirty": "warn", "no-repo": "bad", "error": "bad"}.get(status, "bad")


def _create_graph_webview(graph_json_path: str, height: int = 500) -> "WebKit.WebView | None":
    """Create a WebView with the Obsidian-style graph viewer, injecting graph data."""
    if not HAS_WEBKIT or not os.path.isfile(GRAPH_VIEWER_HTML):
        return None
    try:
        graph_data = Path(graph_json_path).read_text()
    except OSError:
        return None

    viewer_html = Path(GRAPH_VIEWER_HTML).read_text()
    # Escape </  as <\/  to prevent the browser from closing the <script>
    # tag early when the JSON happens to contain a "</script>" sequence.
    safe_data = graph_data.replace("</", "<\\/")
    inject = f"\nwindow.__GRAPH_DATA__ = {safe_data};\n"
    viewer_html = viewer_html.replace(
        "loadGraph();",
        inject + "loadGraph();",
    )
    webview = WebKit.WebView()
    webview.set_size_request(-1, height)
    webview.set_vexpand(True)
    webview.set_background_color(Gdk.RGBA(red=0.05, green=0.05, blue=0.08, alpha=1.0))
    webview.load_html(viewer_html, f"file://{os.path.dirname(graph_json_path)}/")
    return webview


def _icon_btn(icon: str, tooltip: str, callback) -> Gtk.Button:
    btn = Gtk.Button.new_from_icon_name(icon)
    btn.add_css_class("flat")
    btn.set_valign(Gtk.Align.CENTER)
    btn.set_tooltip_text(tooltip)
    btn.connect("clicked", callback)
    return btn


# --------------------------------------------------------------------------- #
# Fullscreen graph viewer window
# --------------------------------------------------------------------------- #

class _GraphWindow(Adw.Window):
    """A dedicated window for the Obsidian-style interactive graph."""

    def __init__(self, parent: Gtk.Window, project_path: str, project_name: str) -> None:
        super().__init__(
            transient_for=parent,
            title=f"{project_name} \u2014 Knowledge Graph",
            default_width=1200,
            default_height=800,
        )
        if not HAS_WEBKIT:
            return

        toolbar = Adw.ToolbarView()

        # Header bar
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(
            title=project_name,
            subtitle="Scroll to zoom \u00b7 drag nodes \u00b7 double-click to fit",
        ))

        # Fit to frame button
        fit_btn = Gtk.Button.new_from_icon_name("zoom-fit-best-symbolic")
        fit_btn.add_css_class("flat")
        fit_btn.set_tooltip_text("Fit graph to window")
        header.pack_end(fit_btn)

        # Open in browser fallback
        graph_html = Path(project_path) / "graphify-out" / "graph.html"
        if graph_html.is_file():
            browser_btn = Gtk.Button.new_from_icon_name("emblem-web-symbolic")
            browser_btn.add_css_class("flat")
            browser_btn.set_tooltip_text("Open original in browser")
            browser_btn.connect(
                "clicked",
                lambda *_: subprocess.Popen(
                    ["xdg-open", str(graph_html)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                ),
            )
            header.pack_end(browser_btn)

        toolbar.add_top_bar(header)

        # Obsidian-style graph viewer
        graph_json = str(Path(project_path) / "graphify-out" / "graph.json")
        webview = _create_graph_webview(graph_json, height=700)
        if webview:
            webview.set_vexpand(True)
            webview.set_hexpand(True)
            # Fit button triggers JS fitToFrame()
            fit_btn.connect(
                "clicked",
                lambda *_, wv=webview: wv.evaluate_javascript("fitToFrame(); requestDraw();", -1),
            )
            toolbar.set_content(webview)

        self.set_content(toolbar)

    @classmethod
    def present_for(cls, parent: Gtk.Window, html_path: str, project_name: str) -> None:
        """Create and show the graph window."""
        win = cls(parent, html_path, project_name)
        win.present()


# --------------------------------------------------------------------------- #
# Project detail subpage
# --------------------------------------------------------------------------- #

class _ProjectDetail(Gtk.Box):
    """Drill-in view: full git status, changed files, and README."""

    def __init__(self, project: dict, toast: Callable[[str], None], go_back: Callable) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._toast = toast
        self._project = project
        pa = project["path"]

        # Breadcrumb bar: ◀ Git  ›  project-name  ›  path
        # Breadcrumb bar: ◀ Git  ›  project-name  ›  path
        breadcrumb = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        breadcrumb.set_margin_bottom(4)

        back_btn = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        back_btn.add_css_class("flat")
        back_btn.set_tooltip_text("Back to workspace")
        back_btn.connect("clicked", lambda *_: go_back())
        breadcrumb.append(back_btn)

        git_link = Gtk.Button(label="Git")
        git_link.add_css_class("flat")
        git_link.connect("clicked", lambda *_: go_back())
        breadcrumb.append(git_link)

        sep1 = _label("\u203a", ["sub"])
        sep1.set_opacity(0.4)
        breadcrumb.append(sep1)

        name_lbl = _label(project["name"], ["section-title"])
        name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        breadcrumb.append(name_lbl)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        breadcrumb.append(spacer)

        path_lbl = _label(pa, ["sub"])
        path_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        path_lbl.set_max_width_chars(35)
        path_lbl.set_tooltip_text(pa)
        breadcrumb.append(path_lbl)
        self.append(breadcrumb)

        # Status banner — vertical layout so actions wrap below on narrow windows
        banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        banner.add_css_class("card")
        banner.add_css_class("stat-card")
        banner.add_css_class("metro-kbd" if project["status"] == "clean" else "metro-temp")

        status_row = Gtk.Box(spacing=12)
        dot = _dot(_status_css(project["status"]), 16)
        status_row.append(dot)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        status_text = {
            "clean": "Clean \u2014 nothing to commit",
            "dirty": f"{project['uncommitted']} uncommitted change{'s' if project['uncommitted'] != 1 else ''}",
            "no-repo": "Not a git repository",
            "error": "Error reading repository",
        }.get(project["status"], project["status"])
        status_title = _label(status_text, ["section-title"])
        status_title.set_wrap(True)
        info_col.append(status_title)

        detail_parts = []
        if project["branch"]:
            detail_parts.append(project["branch"])
        if project["last_commit_time"]:
            detail_parts.append(f"last commit {project['last_commit_time']}")
        if project["total_commits"]:
            detail_parts.append(f"{project['total_commits']:,} commits")
        if detail_parts:
            info_col.append(_label(" \u00b7 ".join(detail_parts), ["sub"]))
        status_row.append(info_col)
        banner.append(status_row)

        actions = Gtk.Box(spacing=6)
        actions.set_halign(Gtk.Align.END)
        if project["has_remote"]:
            pull_btn = Gtk.Button(label="Pull")
            pull_btn.add_css_class("pill")
            pull_btn.connect("clicked", lambda *_: self._run_git(pa, "pull"))
            actions.append(pull_btn)
            push_btn = Gtk.Button(label="Push")
            push_btn.add_css_class("pill")
            push_btn.connect("clicked", lambda *_: self._run_git(pa, "push"))
            actions.append(push_btn)
        if project["uncommitted"]:
            commit_btn = Gtk.Button(label="Commit")
            commit_btn.add_css_class("suggested-action")
            commit_btn.add_css_class("pill")
            commit_btn.connect("clicked", lambda *_: self._show_commit(pa))
            actions.append(commit_btn)
        open_btn = Gtk.Button(label="Open in Editor")
        open_btn.add_css_class("pill")
        open_btn.connect("clicked", lambda *_: self._xdg_open(pa))
        actions.append(open_btn)
        banner.append(actions)
        self.append(banner)

        if project["status"] in ("no-repo", "error"):
            return

        # Metrics — FlowBox wraps to next row on narrow windows
        metrics = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            min_children_per_line=2,
            max_children_per_line=4,
            row_spacing=10,
            column_spacing=10,
        )
        for title, value, accent in [
            ("BRANCH", project["branch"], "metro-load"),
            ("COMMITS", f"{project['total_commits']:,}", "metro-fan"),
            ("UNCOMMITTED", str(project["uncommitted"]), "metro-temp" if project["uncommitted"] else "metro-kbd"),
            ("SYNC", self._sync_text(project), "metro-power"),
        ]:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("card")
            card.add_css_class("stat-card")
            card.add_css_class(accent)
            card.append(_label(title, ["card-title"]))
            val_lbl = _label(value, ["big-number"])
            val_lbl.set_wrap(True)
            val_lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            card.append(val_lbl)
            metrics.append(card)
        self.append(metrics)

        # Remote info
        if project["remote_url"]:
            remote_grp = Adw.PreferencesGroup(title="Remote")
            remote_row = Adw.ActionRow(title="Origin", subtitle=project["remote_url"])
            remote_row.set_subtitle_selectable(True)
            remote_grp.add(remote_row)
            if project["last_commit"]:
                commit_row = Adw.ActionRow(title="Last commit", subtitle=project["last_commit"])
                remote_grp.add(commit_row)
            self.append(remote_grp)

        # Changed files
        if project["changed_files"]:
            changes_grp = Adw.PreferencesGroup(
                title="Changed files",
                description=f"{project['uncommitted']} file{'s' if project['uncommitted'] != 1 else ''} with uncommitted changes",
            )
            for line in project["changed_files"]:
                status_char = line[:2].strip()
                filename = line[3:].strip() if len(line) > 3 else line
                row = Adw.ActionRow(title=filename, subtitle=self._status_label(status_char))
                changes_grp.add(row)
            self.append(changes_grp)

        # Graph info + embedded viewer
        if project["has_graph"]:
            graph_grp = Adw.PreferencesGroup(title="Knowledge graph")
            graph_row = Adw.ActionRow(
                title=f"{project['nodes']:,} nodes · {project['edges']:,} edges · {project['communities']} communities",
                subtitle=f"Updated {project['graph_updated']}" if project["graph_updated"] else "",
            )
            if project["languages"]:
                lang_box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
                for lang in project["languages"][:6]:
                    lang_box.append(_label(lang, ["provider-badge"]))
                graph_row.add_suffix(lang_box)

            graph_json_path = str(Path(pa) / "graphify-out" / "graph.json")
            graph_html = Path(pa) / "graphify-out" / "graph.html"
            btn_box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
            if graph_html.is_file():
                browser_btn = Gtk.Button(label="Open in Browser")
                browser_btn.add_css_class("pill")
                browser_btn.connect("clicked", lambda *_, f=str(graph_html): self._xdg_open(f))
                btn_box.append(browser_btn)
                if HAS_WEBKIT:
                    fullscreen_btn = Gtk.Button(label="Fullscreen")
                    fullscreen_btn.add_css_class("pill")
                    fullscreen_btn.connect(
                        "clicked",
                        lambda *_, pp=pa: _GraphWindow.present_for(self.get_root(), pp, project["name"]),
                    )
                    btn_box.append(fullscreen_btn)
            graph_row.add_suffix(btn_box)
            graph_grp.add(graph_row)

            # Embedded Obsidian-style graph viewer
            webview = _create_graph_webview(graph_json_path, height=460)
            if webview:
                web_row = Adw.PreferencesRow()
                web_row.set_activatable(False)
                web_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                web_frame.add_css_class("card")
                web_frame.append(webview)
                web_row.set_child(web_frame)
                graph_grp.add(web_row)

            self.append(graph_grp)

        # README — rendered markdown if possible, plain text fallback
        if project["has_readme"]:
            readme_grp = Adw.PreferencesGroup(title="README")

            if HAS_WEBKIT and HAS_MARKDOWN and project["readme"]:
                # Render markdown to styled HTML in WebKit
                html_body = _md.markdown(
                    project["readme"],
                    extensions=["tables", "fenced_code", "toc"],
                )
                full_html = _MD_HTML_TEMPLATE % html_body
                webview = WebKit.WebView()
                webview.set_size_request(-1, 480)
                webview.set_vexpand(True)
                webview.set_background_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=0))
                webview.load_html(full_html, f"file://{pa}/")
                frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                frame.add_css_class("card")
                frame.append(webview)
                readme_row = Adw.PreferencesRow()
                readme_row.set_child(frame)
                readme_row.set_activatable(False)
                readme_grp.add(readme_row)
            else:
                # Plain text fallback
                readme_text = Gtk.TextView()
                readme_text.set_editable(False)
                readme_text.set_cursor_visible(False)
                readme_text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                readme_text.set_top_margin(12)
                readme_text.set_bottom_margin(12)
                readme_text.set_left_margin(14)
                readme_text.set_right_margin(14)
                readme_text.get_buffer().set_text(project["readme"])
                readme_text.add_css_class("card")
                readme_scroll = Gtk.ScrolledWindow()
                readme_scroll.set_child(readme_text)
                readme_scroll.set_min_content_height(200)
                readme_scroll.set_max_content_height(400)
                readme_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                readme_row = Adw.PreferencesRow()
                readme_row.set_child(readme_scroll)
                readme_row.set_activatable(False)
                readme_grp.add(readme_row)

            self.append(readme_grp)

    @staticmethod
    def _sync_text(p: dict) -> str:
        if not p["has_remote"]:
            return "local"
        parts = []
        if p["ahead"]:
            parts.append(f"↑{p['ahead']}")
        if p["behind"]:
            parts.append(f"↓{p['behind']}")
        return " ".join(parts) if parts else "in sync"

    @staticmethod
    def _status_label(char: str) -> str:
        return {"M": "Modified", "A": "Added", "D": "Deleted", "R": "Renamed",
                "C": "Copied", "U": "Unmerged", "?": "Untracked"}.get(char, char)

    def _run_git(self, path: str, op: str) -> None:
        cmd = {"pull": ["git", "pull", "--ff-only"], "push": ["git", "push"]}.get(op, [])
        if not cmd:
            return

        def work():
            try:
                r = subprocess.run(cmd, cwd=path, capture_output=True, text=True, timeout=30)
                msg = f"{Path(path).name}: {op.title()}{'ed' if r.returncode == 0 else ' failed'}"
            except Exception as exc:
                msg = f"{op} failed: {exc}"
            GLib.idle_add(self._toast, msg)

        threading.Thread(target=work, daemon=True).start()

    def _show_commit(self, path: str) -> None:
        dlg = Adw.AlertDialog(heading=f"Commit {Path(path).name}", body="Commit message:")
        entry = Gtk.Entry()
        entry.set_placeholder_text("What changed?")
        entry.set_activates_default(True)
        entry.set_margin_start(16)
        entry.set_margin_end(16)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("commit", "Commit")
        dlg.set_response_appearance("commit", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("commit")
        dlg.connect("response", self._do_commit, path, entry)
        dlg.present(self.get_root())

    def _do_commit(self, _dlg, resp: str, path: str, entry: Gtk.Entry) -> None:
        if resp != "commit":
            return
        msg = entry.get_text().strip()
        if not msg:
            self._toast("Empty commit message")
            return

        def work():
            try:
                subprocess.run(["git", "add", "-A"], cwd=path, capture_output=True, timeout=15)
                r = subprocess.run(["git", "commit", "-m", msg], cwd=path, capture_output=True, text=True, timeout=15)
                out = r.stdout.strip().splitlines()
                GLib.idle_add(self._toast, f"{Path(path).name}: {out[0] if out else 'Committed'}")
            except Exception as exc:
                GLib.idle_add(self._toast, f"Failed: {exc}")

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _xdg_open(target: str) -> None:
        subprocess.Popen(
            ["xdg-open", target],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )


# --------------------------------------------------------------------------- #
# Project card for the grid
# --------------------------------------------------------------------------- #

class _ProjectCard(Gtk.Button):
    """A Metro tile card for one git project."""

    def __init__(self, project: dict, on_click: Callable[[dict], None]) -> None:
        super().__init__()
        self._project = project
        self.add_css_class("card")
        self.add_css_class("stat-card")
        self.add_css_class("flat")

        # Accent color by status
        accent = {
            "clean": "metro-kbd", "dirty": "metro-temp",
            "no-repo": "metro-load", "error": "metro-load",
        }.get(project["status"], "metro-load")
        self.add_css_class(accent)

        self.connect("clicked", lambda *_: on_click(project))

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        col.set_halign(Gtk.Align.FILL)

        # Header: name + status dot
        header = Gtk.Box(spacing=8)
        header.append(_label(project["name"], ["section-title"]))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        header.append(spacer)
        header.append(_dot(_status_css(project["status"]), 8))
        col.append(header)

        # Branch
        if project["branch"]:
            col.append(_label(project["branch"], ["sub"]))

        # Metrics row
        metrics = Gtk.Box(spacing=16)
        metrics.set_margin_top(6)
        if project["uncommitted"]:
            metrics.append(self._metric(str(project["uncommitted"]), "uncommitted"))
        if project["total_commits"]:
            metrics.append(self._metric(f"{project['total_commits']:,}", "commits"))
        if project["ahead"] or project["behind"]:
            sync_parts = []
            if project["ahead"]:
                sync_parts.append(f"↑{project['ahead']}")
            if project["behind"]:
                sync_parts.append(f"↓{project['behind']}")
            metrics.append(self._metric(" ".join(sync_parts), "sync"))
        elif project["has_remote"] and project["status"] != "no-repo":
            metrics.append(self._metric("✓", "in sync"))
        col.append(metrics)

        # Languages
        if project["languages"]:
            lang_box = Gtk.Box(spacing=4)
            lang_box.set_margin_top(4)
            for lang in project["languages"][:4]:
                lang_box.append(_label(lang, ["provider-badge"]))
            col.append(lang_box)

        # Last commit time
        if project["last_commit_time"]:
            col.append(_label(f"last commit {project['last_commit_time']}", ["sub"]))

        self.set_child(col)

    @staticmethod
    def _metric(value: str, label: str) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        val_lbl = _label(value, ["numeric"])
        val_lbl.add_css_class("section-title")
        box.append(val_lbl)
        box.append(_label(label, ["sub"]))
        return box


# --------------------------------------------------------------------------- #
# Main Git page
# --------------------------------------------------------------------------- #

class GitPage(Gtk.Box):
    def __init__(self, toast: Callable[[str], None], set_subtitle: Callable[[str], None] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._toast = toast
        self._set_subtitle = set_subtitle or (lambda _s: None)
        self._timer = 0
        self._busy = False
        self._again = False
        self._data: dict[str, dict] = {}

        # View stack: grid vs detail
        self._view_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._grid_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._view_stack.add_named(self._grid_view, "grid")
        self._view_stack.add_named(self._detail_box, "detail")
        self.append(self._view_stack)

        # --- Summary banner ---
        banner = Gtk.Box(spacing=16)
        banner.add_css_class("card")
        banner.add_css_class("stat-card")
        banner.add_css_class("metro-session")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        self._banner_title = _label("Scanning…", ["hero-title"])
        self._banner_sub = _label("", ["sub"], wrap=True)
        texts.append(self._banner_title)
        texts.append(self._banner_sub)
        banner.append(texts)
        self._grid_view.append(banner)

        # --- Root path config ---
        cfg = control.load_config()
        git_cfg = cfg.get("git", {})
        config_grp = Adw.PreferencesGroup(title="Workspace")
        self._root_entry = Adw.EntryRow(title="Root path")
        self._root_entry.set_text(git_cfg.get("root_path", str(Path.home() / "Projects")))
        self._root_entry.set_tooltip_text(
            "All subdirectories in this path are treated as git workspace projects"
        )
        apply_btn = Gtk.Button.new_from_icon_name("emblem-ok-symbolic")
        apply_btn.add_css_class("flat")
        apply_btn.set_valign(Gtk.Align.CENTER)
        apply_btn.set_tooltip_text("Apply root path")
        apply_btn.connect("clicked", self._on_apply_root)
        self._root_entry.add_suffix(apply_btn)
        config_grp.add(self._root_entry)

        # Add single project
        self._add_entry = Adw.EntryRow(title="Add project path")
        self._add_entry.set_tooltip_text("Absolute path to a single project to add")
        add_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        add_btn.add_css_class("flat")
        add_btn.set_valign(Gtk.Align.CENTER)
        add_btn.connect("clicked", self._on_add_project)
        self._add_entry.add_suffix(add_btn)
        config_grp.add(self._add_entry)
        self._grid_view.append(config_grp)

        # --- Project card grid ---
        self._card_flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
        )
        self._card_flow.set_min_children_per_line(2)
        self._card_flow.set_max_children_per_line(4)
        self._card_flow.set_row_spacing(12)
        self._card_flow.set_column_spacing(12)
        self._grid_view.append(self._card_flow)

        # --- Bulk actions ---
        actions_box = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=12)
        for label, tooltip, handler in [
            ("Commit All Dirty", "Commit all dirty repos", self._on_commit_all),
            ("Pull All", "Git pull all remotes", self._on_pull_all),
        ]:
            btn = Gtk.Button(label=label)
            btn.add_css_class("pill")
            btn.set_tooltip_text(tooltip)
            btn.connect("clicked", handler)
            actions_box.append(btn)
        if os.path.isfile(GRAPHIFY_BIN):
            rebuild_btn = Gtk.Button(label="Rebuild All Graphs")
            rebuild_btn.add_css_class("pill")
            rebuild_btn.connect("clicked", self._on_rebuild_all)
            actions_box.append(rebuild_btn)
        self._grid_view.append(actions_box)

        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    # -- lifecycle ---------------------------------------------------------- #

    def _on_map(self, *_a) -> None:
        self.refresh()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    def _on_unmap(self, *_a) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self) -> bool:
        if self._view_stack.get_visible_child_name() == "grid":
            self.refresh()
        return True

    # -- refresh ------------------------------------------------------------ #

    def refresh(self) -> None:
        if self._busy:
            self._again = True
            return
        self._busy = True

        def work():
            projects = [_check_project(p) for p in _discover_projects()]
            GLib.idle_add(self._apply, projects)

        threading.Thread(target=work, daemon=True).start()

    def _apply(self, projects: list[dict]) -> bool:
        self._busy = False
        self._data = {p["path"]: p for p in projects}

        total = len(projects)
        clean = sum(1 for p in projects if p["status"] == "clean")
        dirty = sum(1 for p in projects if p["status"] == "dirty")
        total_commits = sum(p.get("total_commits", 0) for p in projects)
        graph_nodes = sum(p.get("nodes", 0) for p in projects)

        self._banner_title.set_label(
            f"{total} projects · {clean} clean · {dirty} dirty"
        )
        sub_parts = []
        if total_commits:
            sub_parts.append(f"{total_commits:,} total commits")
        if graph_nodes:
            sub_parts.append(f"{graph_nodes:,} graph nodes")
        dirty_names = [p["name"] for p in projects if p["status"] == "dirty"]
        if dirty_names:
            sub_parts.append(f"Uncommitted: {', '.join(dirty_names)}")
        elif total:
            sub_parts.append("All repositories clean")
        self._banner_sub.set_label(" · ".join(sub_parts))

        # Rebuild card grid
        while True:
            child = self._card_flow.get_first_child()
            if child is None:
                break
            self._card_flow.remove(child)

        for project in projects:
            card = _ProjectCard(project, self._open_detail)
            self._card_flow.append(card)

        if self._again:
            self._again = False
            self.refresh()
        return GLib.SOURCE_REMOVE

    # -- navigation --------------------------------------------------------- #

    def _open_detail(self, project: dict) -> None:
        # Clear old detail
        while True:
            child = self._detail_box.get_first_child()
            if child is None:
                break
            self._detail_box.remove(child)

        detail = _ProjectDetail(project, self._toast, self._go_back)
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(detail)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        self._detail_box.append(scroll)
        self._view_stack.set_visible_child_name("detail")
        self._set_subtitle(f"\u203a {project['name']}")

    def _go_back(self) -> None:
        self._view_stack.set_visible_child_name("grid")
        self._set_subtitle("")
        self.refresh()

    # -- config ------------------------------------------------------------- #

    def _on_apply_root(self, *_a) -> None:
        raw = self._root_entry.get_text().strip()
        expanded = os.path.expanduser(raw)
        if not expanded or not Path(expanded).is_dir():
            self._toast("Not a valid directory")
            return
        cfg = control.load_config()
        git_cfg = cfg.get("git", {})
        git_cfg["root_path"] = expanded
        # Clear explicit project list when setting root
        git_cfg.pop("projects", None)
        control.save_config(git=git_cfg)
        self._toast(f"Workspace root set to {expanded}")
        self.refresh()

    def _on_add_project(self, *_a) -> None:
        raw = self._add_entry.get_text().strip()
        expanded = os.path.expanduser(raw)
        if not expanded or not Path(expanded).is_dir():
            self._toast("Not a valid directory")
            return
        current = _discover_projects()
        if expanded in current:
            self._toast("Already tracked")
            return
        cfg = control.load_config()
        git_cfg = cfg.get("git", {})
        projects = git_cfg.get("projects", current)
        projects.append(expanded)
        git_cfg["projects"] = projects
        control.save_config(git=git_cfg)
        self._add_entry.set_text("")
        self._toast(f"Added {Path(expanded).name}")
        self.refresh()

    # -- bulk actions ------------------------------------------------------- #

    def _on_commit_all(self, *_a) -> None:
        dirty = [p for p in self._data.values() if p["status"] == "dirty"]
        if not dirty:
            self._toast("All clean — nothing to commit")
            return
        dlg = Adw.AlertDialog(
            heading=f"Commit {len(dirty)} project{'s' if len(dirty) != 1 else ''}",
            body=", ".join(p["name"] for p in dirty),
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("Bulk commit message")
        entry.set_activates_default(True)
        entry.set_margin_start(16)
        entry.set_margin_end(16)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("commit", "Commit All")
        dlg.set_response_appearance("commit", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("commit")
        dlg.connect("response", self._do_commit_all, dirty, entry)
        dlg.present(self.get_root())

    def _do_commit_all(self, _dlg, resp: str, dirty: list[dict], entry: Gtk.Entry) -> None:
        if resp != "commit":
            return
        msg = entry.get_text().strip()
        if not msg:
            self._toast("Empty commit message")
            return

        def work():
            ok = 0
            for p in dirty:
                try:
                    subprocess.run(["git", "add", "-A"], cwd=p["path"], capture_output=True, timeout=15)
                    r = subprocess.run(["git", "commit", "-m", msg], cwd=p["path"], capture_output=True, timeout=15)
                    if r.returncode == 0:
                        ok += 1
                except Exception:
                    pass
            GLib.idle_add(self._toast, f"Committed {ok}/{len(dirty)}")
            GLib.idle_add(self.refresh)

        threading.Thread(target=work, daemon=True).start()

    def _on_pull_all(self, *_a) -> None:
        remotes = [p["path"] for p in self._data.values() if p.get("has_remote")]
        if not remotes:
            self._toast("No remotes configured")
            return
        self._toast(f"Pulling {len(remotes)} repos…")

        def work():
            ok = 0
            for path in remotes:
                try:
                    r = subprocess.run(
                        ["git", "pull", "--ff-only"], cwd=path,
                        capture_output=True, timeout=30,
                    )
                    if r.returncode == 0:
                        ok += 1
                except Exception:
                    pass
            GLib.idle_add(self._toast, f"Pulled {ok}/{len(remotes)}")
            GLib.idle_add(self.refresh)

        threading.Thread(target=work, daemon=True).start()

    def _on_rebuild_all(self, *_a) -> None:
        if not os.path.isfile(GRAPHIFY_BIN):
            self._toast("Graphify not installed")
            return
        paths = list(self._data.keys())
        self._toast(f"Rebuilding {len(paths)} graphs…")

        def work():
            ok = 0
            for path in paths:
                try:
                    r = subprocess.run(
                        [GRAPHIFY_BIN, "update", path],
                        capture_output=True, timeout=120,
                    )
                    if r.returncode == 0:
                        ok += 1
                except Exception:
                    pass
            GLib.idle_add(self._toast, f"Rebuilt {ok}/{len(paths)}")
            GLib.idle_add(self.refresh)

        threading.Thread(target=work, daemon=True).start()
