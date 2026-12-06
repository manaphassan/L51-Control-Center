"""AI page — manage API keys, LLM backends, and AI tool status."""
from __future__ import annotations

import json, os, shutil, subprocess, threading, urllib.error, urllib.request
from pathlib import Path
from typing import Callable

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402
from .. import control  # noqa: E402

PROVIDERS = [
    ("anthropic_api_key",     "ANTHROPIC_API_KEY",     "Anthropic",        "Claude models"),
    ("openai_api_key",        "OPENAI_API_KEY",        "OpenAI",           "GPT-4o, o1, o3 models"),
    ("google_api_key",        "GOOGLE_API_KEY",        "Google AI",        "Gemini models"),
    ("groq_api_key",          "GROQ_API_KEY",          "Groq",             "Fast open-weight inference"),
    ("deepseek_api_key",      "DEEPSEEK_API_KEY",      "DeepSeek",         "DeepSeek-R1 / V3"),
    ("moonshot_api_key",      "MOONSHOT_API_KEY",      "Moonshot (Kimi)",  "Kimi models (China)"),
    ("ollama_base_url",       "OLLAMA_BASE_URL",       "Ollama URL",       "Local inference, e.g. http://localhost:11434"),
]
AWS_FIELDS = [
    ("aws_bearer_token",      "AWS_BEARER_TOKEN_BEDROCK", "Bedrock API Key", "Single bearer token from AWS Console"),
    ("aws_default_region",    "AWS_DEFAULT_REGION",       "Region",          "e.g. us-east-1, us-west-2"),
    ("aws_profile",           "AWS_PROFILE",              "AWS Profile",     "CLI profile (alternative)"),
    ("aws_access_key_id",     "AWS_ACCESS_KEY_ID",        "Access Key ID",   "IAM keys (alternative)"),
    ("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY",    "Secret Access Key","IAM secret (alternative)"),
]
GRAPHIFY_BACKENDS = ["none", "bedrock", "gemini", "openai", "claude", "ollama", "deepseek", "kimi"]
OMNIROUTE_STRATEGIES = [
    "priority", "round-robin", "cost-optimized", "weighted",
    "quality-first", "speed-first", "fusion", "cache-optimized",
]
AWS_REGIONS = [
    "us-east-1", "us-west-2", "eu-west-1", "eu-west-3", "eu-central-1",
    "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ap-south-1",
    "ca-central-1", "sa-east-1",
]
_TEST_DISPATCH = {
    "anthropic_api_key": "anthropic", "openai_api_key": "openai",
    "google_api_key": "google", "groq_api_key": "groq",
    "deepseek_api_key": "deepseek", "moonshot_api_key": "moonshot",
    "ollama_base_url": "ollama",
}
_OPENAI_COMPAT = {
    "groq": ("https://api.groq.com/openai", "Groq"),
    "deepseek": ("https://api.deepseek.com", "DeepSeek"),
    "moonshot": ("https://api.moonshot.cn", "Moonshot"),
}
_HUB_CONFIG = Path.home() / ".config" / "l51-dev-hub" / "config.json"
_BEDROCK_STEPS = [
    "Go to console.aws.amazon.com → sign in (free account works)",
    "Open Amazon Bedrock from the top search bar",
    "Click 'Get started' or the API keys section",
    "Generate an API key → copy the single key string",
    "Paste it in the 'Bedrock API Key' field above → Test → Save",
]

def _label(text: str, css: list[str] | None = None, wrap: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=0.0, wrap=wrap)
    for c in css or []:
        lbl.add_css_class(c)
    return lbl

def _combo(title: str, tip: str, items: list[str], current: str) -> Adw.ComboRow:
    row = Adw.ComboRow(title=title)
    row.set_tooltip_text(tip)
    row.set_model(Gtk.StringList.new(items))
    for i, item in enumerate(items):
        if item == current:
            row.set_selected(i)
            break
    return row

def _discover_aws_profiles() -> list[str]:
    """Read profile names from ~/.aws/credentials and ~/.aws/config."""
    profiles: set[str] = set()
    for path in (Path.home() / ".aws" / "credentials", Path.home() / ".aws" / "config"):
        if path.is_file():
            try:
                for line in path.read_text().splitlines():
                    line = line.strip()
                    if line.startswith("[") and line.endswith("]"):
                        name = line[1:-1].strip()
                        if name.startswith("profile "):
                            name = name[8:].strip()
                        if name:
                            profiles.add(name)
            except OSError:
                pass
    return sorted(profiles)

def _test_bedrock_bearer(token: str, region: str) -> tuple[bool, str]:
    """Test Bedrock using the new single API key (bearer token)."""
    region = region or "us-east-1"
    # Try via boto3 with AWS_BEARER_TOKEN_BEDROCK env var
    env = {**os.environ, "AWS_BEARER_TOKEN_BEDROCK": token, "AWS_DEFAULT_REGION": region}
    try:
        r = subprocess.run(
            ["python3", "-c",
             "import boto3,json;"
             "c=boto3.client('bedrock',region_name='" + region + "');"
             "r=c.list_foundation_models();"
             "print(json.dumps({'count':len(r.get('modelSummaries',[]))}))"],
            capture_output=True, text=True, timeout=15, env=env)
        if r.returncode == 0:
            cnt = json.loads(r.stdout.strip()).get("count", 0)
            return True, f"\u2713 Bedrock connected \u2014 {cnt} models in {region}"
        err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "unknown"
        if "NoCredential" in r.stderr:
            return False, "\u2717 Invalid key \u2014 get a new one from AWS Console \u2192 Bedrock"
        if "InvalidClientTokenId" in r.stderr or "security token" in r.stderr.lower():
            return False, "\u2717 Invalid or expired API key"
        if "AccessDeniedException" in r.stderr:
            return False, "\u2717 Key works but needs model access \u2014 enable models in Bedrock console"
        if "UnrecognizedClientException" in r.stderr:
            return False, "\u2717 Invalid key format"
        return False, f"\u2717 {err}"
    except subprocess.TimeoutExpired:
        return False, "\u2717 Timed out connecting to Bedrock"
    except Exception as exc:
        return False, f"\u2717 {exc}"


def _test_bedrock(profile: str, access_key: str, secret_key: str, region: str) -> tuple[bool, str]:
    """Test AWS Bedrock via boto3 credential chain."""
    region = region or "us-east-1"
    env = {**os.environ, "AWS_DEFAULT_REGION": region}
    if profile: env["AWS_PROFILE"] = profile
    if access_key: env["AWS_ACCESS_KEY_ID"] = access_key
    if secret_key: env["AWS_SECRET_ACCESS_KEY"] = secret_key
    try:
        r = subprocess.run(
            ["python3", "-c",
             "import boto3,json;c=boto3.client('bedrock',region_name='" + region + "');"
             "r=c.list_foundation_models();"
             "print(json.dumps({'count':len(r.get('modelSummaries',[]))}))"],
            capture_output=True, text=True, timeout=15, env=env)
        if r.returncode == 0:
            cnt = json.loads(r.stdout.strip()).get("count", 0)
            src = f"profile '{profile}'" if profile else "credential chain"
            return True, f"✓ Bedrock via {src} — {cnt} models in {region}"
        err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "unknown"
        for pat, msg in [
            ("NoCredential", "✗ No AWS credentials"), ("InvalidClientTokenId", "✗ Invalid key ID"),
            ("SignatureDoesNotMatch", "✗ Wrong secret key"),
            ("AccessDeniedException", "✗ Access denied — attach AmazonBedrockFullAccess"),
            ("EndpointConnectionError", f"✗ Bedrock unavailable in {region}"),
            ("ProfileNotFound", f"✗ Profile '{profile}' not found"),
            ("UnrecognizedClientException", f"✗ Rejected in {region}"),
        ]:
            if pat in r.stderr: return False, msg
        return False, f"✗ {err}"
    except FileNotFoundError: return False, "✗ python3 not found"
    except json.JSONDecodeError: return False, "✗ Unexpected boto3 response"
    except subprocess.TimeoutExpired: return False, "✗ Timed out"
    except Exception as exc: return False, f"✗ {exc}"

def _test_openai_compat(api_key: str, base_url: str, name: str) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(f"{base_url}/v1/models")
        req.add_header("Authorization", f"Bearer {api_key}")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return True, f"✓ {name} — {len(json.loads(resp.read()).get('data', []))} models"
    except urllib.error.HTTPError as e:
        return False, f"✗ Invalid key" if e.code == 401 else f"✗ {name} HTTP {e.code}"
    except Exception as e: return False, f"✗ {name}: {e}"

def _test_anthropic(api_key: str) -> tuple[bool, str]:
    try:
        req = urllib.request.Request("https://api.anthropic.com/v1/models")
        req.add_header("x-api-key", api_key)
        req.add_header("anthropic-version", "2023-06-01")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return True, f"✓ Connected — {len(json.loads(resp.read()).get('data', []))} models"
    except urllib.error.HTTPError as e:
        return False, "✗ Invalid API key" if e.code == 401 else f"✗ HTTP {e.code}"
    except Exception as e: return False, f"✗ {e}"

def _test_google(api_key: str) -> tuple[bool, str]:
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
            return True, f"✓ Connected — {len(json.loads(resp.read()).get('models', []))} models"
    except urllib.error.HTTPError as e:
        return False, "✗ Invalid API key" if e.code == 400 else f"✗ HTTP {e.code}"
    except Exception as e: return False, f"✗ {e}"

def _test_ollama(base_url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"{base_url.rstrip('/')}/api/tags"), timeout=5) as resp:
            return True, f"✓ {len(json.loads(resp.read()).get('models', []))} local models"
    except Exception as e: return False, f"✗ {e}"

def _sync_to_hub(ai_cfg: dict) -> None:
    """Push API keys and backend settings to l51-dev-hub config."""
    if not _HUB_CONFIG.parent.is_dir(): return
    try:
        hub = json.loads(_HUB_CONFIG.read_text()) if _HUB_CONFIG.is_file() else {}
    except (json.JSONDecodeError, OSError): hub = {}
    hk = hub.setdefault("api_keys", {})
    for ck, _e, _n, _d in PROVIDERS:
        if ai_cfg.get(ck, ""): hk[ck] = ai_cfg[ck]
    hub.setdefault("graphify", {})["backend"] = ai_cfg.get("graphify_backend", "none")
    o = hub.setdefault("omniroute", {})
    o["endpoint"] = ai_cfg.get("omniroute_endpoint", "http://localhost:20128")
    o["routing_strategy"] = ai_cfg.get("omniroute_strategy", "priority")
    _HUB_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    _HUB_CONFIG.write_text(json.dumps(hub, indent=2))

def _sync_omniroute_env(ai_cfg: dict) -> None:
    """Write keys to ~/.omniroute/.env for OmniRoute."""
    env_path = Path.home() / ".omniroute" / ".env"
    if not env_path.parent.is_dir(): return
    existing: dict[str, str] = {}
    if env_path.is_file():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
    for ck, ev, _n, _d in PROVIDERS + AWS_FIELDS:
        if ai_cfg.get(ck, ""): existing[ev] = ai_cfg[ck]
    env_path.write_text("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n")

def _inject_env(ai_cfg: dict) -> None:
    """Set keys into current process environment."""
    for ck, ev, _n, _d in PROVIDERS + AWS_FIELDS:
        if ai_cfg.get(ck, ""): os.environ[ev] = ai_cfg[ck]
    # Bearer token: also set OpenAI-compatible env for tools like OmniRoute
    bt = ai_cfg.get("aws_bearer_token", "")
    region = ai_cfg.get("aws_default_region", "us-east-1")
    if bt and ":" not in bt:
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = bt
        if not ai_cfg.get("openai_api_key"):
            os.environ.setdefault("OPENAI_API_KEY", bt)
            os.environ.setdefault(
                "OPENAI_BASE_URL",
                f"https://bedrock-runtime.{region}.amazonaws.com/openai/v1")

def _check_git_project(project_path: str) -> dict:
    """Check git health of a single project."""
    result: dict = {"name": Path(project_path).name, "path": project_path}
    if not (Path(project_path) / ".git").is_dir():
        result["status"] = "no-repo"
        return result
    try:
        r = subprocess.run(["git", "branch", "--show-current"],
                           cwd=project_path, capture_output=True, text=True, timeout=5)
        result["branch"] = r.stdout.strip() or "detached"
        r = subprocess.run(["git", "status", "--short"],
                           cwd=project_path, capture_output=True, text=True, timeout=5)
        result["uncommitted"] = len([l for l in r.stdout.strip().splitlines() if l.strip()])
        r = subprocess.run(["git", "log", "--oneline", "-1"],
                           cwd=project_path, capture_output=True, text=True, timeout=5)
        result["last_commit"] = r.stdout.strip()
        result["has_graph"] = (Path(project_path) / "graphify-out" / "graph.json").is_file()
        result["status"] = "clean" if result["uncommitted"] == 0 else "dirty"
    except Exception:
        result["status"] = "error"
    return result


class AiPage(Gtk.Box):
    """AI configuration: keys, backends, tool status."""

    def __init__(self, toast: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._toast, self._timer = toast, 0
        self._entries: dict[str, Adw.PasswordEntryRow | Adw.EntryRow] = {}
        self._test_btns: dict[str, Gtk.Button] = {}
        self._chips: dict[str, Gtk.Button] = {}
        self._git_rows: list[Gtk.Widget] = []
        self._ai = control.load_config().get("ai", {})
        for b in (self._build_status_bar, self._build_guide, self._build_keys,
                  self._build_backend, self._build_theme, self._build_git_health,
                  self._build_tool_status, self._build_save):
            w = b()
            if w is not None:
                self.append(w)
        targets = {"bedrock": self._bedrock_single, "graphify": self._gfx_backend,
                   "omni": self._omni_endpoint, "skills": self._skills_row}
        for k, chip in self._chips.items():
            t = targets.get(k)
            if t: chip.connect("clicked", lambda _b, w=t: w.grab_focus())
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)
        self._apply_scheme({"system": 0, "light": 1, "dark": 2}.get(
            self._ai.get("color_scheme", "system"), 0))

    def _build_status_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=6, margin_top=4, margin_bottom=4)
        bar.add_css_class("fade-in")
        for key, lbl, tip in [("bedrock", "○ Bedrock", "AWS Bedrock status"),
                               ("graphify", "○ Graphify", "Graphify indexer"),
                               ("omni", "○ OmniRoute", "OmniRoute gateway"),
                               ("skills", "0 skills", "Agent skills")]:
            chip = Gtk.Button(label=lbl)
            chip.add_css_class("flat")
            chip.add_css_class("provider-badge")
            chip.set_tooltip_text(tip)
            self._chips[key] = chip
            bar.append(chip)
        return bar

    def _build_guide(self) -> Gtk.Widget | None:
        if self._ai.get("ai_guide_dismissed"):
            return None
        g = Adw.PreferencesGroup(title="Get started with AI")
        g.add_css_class("ai-guide-card")
        w = Adw.ActionRow(
            title="AI tools help your coding agent write better code",
            subtitle="Set up a provider below to unlock graph labeling, "
                     "smart routing, and 33 engineering skills.")
        w.set_subtitle_lines(3)
        w.set_tooltip_text("Overview of AI tool capabilities")
        g.add(w)
        for title, sub in [
            ("1. Add an API key",
             "Paste your provider key below — Bedrock, Anthropic, or Google recommended"),
            ("2. Set Graphify backend",
             "Pick a backend to enable smart community labeling on your knowledge graphs"),
            ("3. Test & save",
             "Hit the test button to verify, then save — keys sync to all tools automatically"),
        ]:
            r = Adw.ActionRow(title=title, subtitle=sub)
            r.set_subtitle_lines(2)
            g.add(r)
        dismiss = Gtk.Button(label="Dismiss guide", halign=Gtk.Align.END, margin_top=4)
        dismiss.add_css_class("flat")
        dismiss.set_tooltip_text("Hide this guide permanently")
        dismiss.connect("clicked", self._on_dismiss_guide)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(g)
        box.append(dismiss)
        self._guide_wrapper = box
        return box

    def _build_keys(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        ai = self._ai
        bg = Adw.PreferencesGroup(
            title="AWS Bedrock",
            description="Generate a single API key from AWS Console \u2192 Amazon Bedrock. "
                        "No IAM setup needed \u2014 just paste the key.",
        )
        self._bedrock_single = Adw.PasswordEntryRow(title="Bedrock API Key")
        token = ai.get("aws_bearer_token", "") or ai.get("aws_bedrock_key", "")
        self._bedrock_single.set_text(token)
        self._bedrock_single.set_tooltip_text(
            "Single API key from AWS Console \u2192 Bedrock. "
            "Or legacy format: AccessKeyID:SecretAccessKey")
        self._entries["aws_bearer_token"] = self._bedrock_single
        bg.add(self._bedrock_single)
        self._aws_region_row = _combo("Region", "AWS region for Bedrock",
                                      AWS_REGIONS, ai.get("aws_default_region", "us-east-1"))
        bg.add(self._aws_region_row)
        sep = Adw.ExpanderRow(title="Alternative: IAM keys or CLI profile")
        sep.set_tooltip_text("Use IAM Access Key + Secret instead of a bearer token")
        for key, title, tip in [
            ("aws_access_key_id", "Access Key ID", "IAM Access Key (starts with AKIA\u2026)"),
            ("aws_secret_access_key", "Secret Access Key", "IAM Secret Access Key"),
        ]:
            r = Adw.PasswordEntryRow(title=title)
            r.set_text(ai.get(key, ""))
            r.set_tooltip_text(tip)
            self._entries[key] = r
            sep.add_row(r)
        bg.add(sep)
        guide = Adw.ExpanderRow(title="How to get a Bedrock API key (1 min)")
        guide.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        guide.set_tooltip_text("Step-by-step guide")
        for i, t in enumerate(_BEDROCK_STEPS, 1):
            r = Adw.ActionRow(title=f"Step {i}", subtitle=t)
            r.set_subtitle_lines(2)
            guide.add_row(r)
        cb = Gtk.Button(label="Open AWS Console", valign=Gtk.Align.CENTER)
        cb.add_css_class("pill")
        cb.set_tooltip_text("Opens AWS Bedrock in browser")
        cb.connect("clicked", lambda *_: subprocess.Popen(
            ["xdg-open", "https://console.aws.amazon.com/bedrock/home"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True))
        guide.add_suffix(cb)
        bg.add(guide)
        profiles = _discover_aws_profiles()
        if profiles:
            self._aws_profile_choices = ["(none \u2014 use key above)"] + profiles
            pr = Adw.ComboRow(title="AWS CLI Profile (optional)")
            pr.set_tooltip_text("AWS CLI profile from ~/.aws/credentials")
            pr.set_model(Gtk.StringList.new(self._aws_profile_choices))
            sp = ai.get("aws_profile", "")
            if sp in profiles: pr.set_selected(self._aws_profile_choices.index(sp))
            self._aws_profile_row = pr
            bg.add(pr)
        else:
            self._aws_profile_row, self._aws_profile_choices = None, []
        tb = Gtk.Box(spacing=8, margin_top=4)
        self._bedrock_test_btn = Gtk.Button(label="Test Bedrock Connection")
        self._bedrock_test_btn.add_css_class("pill")
        self._bedrock_test_btn.set_tooltip_text("Verify credentials by listing models")
        self._bedrock_test_btn.connect("clicked", self._on_test_bedrock)
        tb.append(self._bedrock_test_btn)
        self._bedrock_result = _label("", ["sub"], wrap=True)
        self._bedrock_result.set_hexpand(True)
        tb.append(self._bedrock_result)
        bg.add(tb)
        box.append(bg)
        og = Adw.PreferencesGroup(title="Other Providers")
        for ck, _e, name, desc in PROVIDERS:
            og.add(self._make_key_row(ck, name, desc, ck == "ollama_base_url"))
        box.append(og)
        return box

    def _make_key_row(self, cfg_key: str, name: str, desc: str,
                      is_url: bool = False) -> Adw.EntryRow:
        row: Adw.EntryRow = Adw.EntryRow(title=name) if is_url else Adw.PasswordEntryRow(title=name)
        row.set_text(self._ai.get(cfg_key, ""))
        row.set_tooltip_text(desc)
        has = bool(self._ai.get(cfg_key, ""))
        icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if has else "dialog-warning-symbolic")
        icon.set_opacity(0.5)
        row.add_prefix(icon)
        btn = Gtk.Button(icon_name="media-playback-start-symbolic",
                         tooltip_text=f"Test {name}", valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.connect("clicked", self._on_test_key, cfg_key)
        row.add_suffix(btn)
        self._test_btns[cfg_key] = btn
        self._entries[cfg_key] = row
        return row

    def _build_backend(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        gfx = Adw.PreferencesGroup(title="Graphify LLM Backend")
        self._gfx_backend = _combo("Backend", "LLM backend for semantic extraction",
                                   GRAPHIFY_BACKENDS, self._ai.get("graphify_backend", "none"))
        gfx.add(self._gfx_backend)
        box.append(gfx)
        omni = Adw.PreferencesGroup(title="OmniRoute Gateway")
        self._omni_endpoint = Adw.EntryRow(title="Endpoint")
        self._omni_endpoint.set_text(self._ai.get("omniroute_endpoint", "http://localhost:20128"))
        self._omni_endpoint.set_tooltip_text("OmniRoute server URL")
        omni.add(self._omni_endpoint)
        self._omni_strategy = _combo("Routing strategy", "How OmniRoute selects providers",
                                     OMNIROUTE_STRATEGIES,
                                     self._ai.get("omniroute_strategy", "priority"))
        omni.add(self._omni_strategy)
        self._omni_status = Adw.ActionRow(title="Status", subtitle="Checking…")
        self._omni_status.add_prefix(Gtk.Image.new_from_icon_name("network-server-symbolic"))
        omni.add(self._omni_status)
        bb = Gtk.Box(spacing=8, halign=Gtk.Align.START, margin_top=4)
        for lbl, h, tip in [("Start", self._on_omni_start, "Launch OmniRoute"),
                             ("Stop", self._on_omni_stop, "Stop OmniRoute"),
                             ("Dashboard", self._on_omni_dashboard, "Open web dashboard")]:
            b = Gtk.Button(label=lbl)
            b.add_css_class("pill")
            b.set_tooltip_text(tip)
            b.connect("clicked", h)
            bb.append(b)
        omni.add(bb)
        box.append(omni)
        return box

    def _build_theme(self) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title="Appearance")
        schemes = ["Follow system", "Force light", "Force dark"]
        idx = {"system": 0, "light": 1, "dark": 2}.get(self._ai.get("color_scheme", "system"), 0)
        self._theme_row = _combo("Color scheme", "Application color scheme", schemes, schemes[idx])
        self._theme_row.connect("notify::selected", self._on_scheme_changed)
        g.add(self._theme_row)
        return g

    def _build_git_health(self) -> Gtk.Widget:
        self._git_group = Adw.PreferencesGroup(title="Project Health")
        ph = Adw.ActionRow(title="Scanning ~/Projects/…")
        ph.add_prefix(Gtk.Spinner(spinning=True))
        self._git_group.add(ph)
        self._git_rows = [ph]
        return self._git_group

    def _build_tool_status(self) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title="Tool Status")
        for attr, title, icon, tip in [
            ("_graphify_row", "Graphify", "network-workgroup-symbolic", "Knowledge-graph indexer"),
            ("_ponytail_row", "Ponytail", "accessories-text-editor-symbolic", "Lazy-dev skill"),
            ("_skills_row", "Agent Skills", "application-x-addon-symbolic", "~/.agents/skills/"),
        ]:
            r = Adw.ActionRow(title=title, subtitle="Checking…")
            r.set_tooltip_text(tip)
            r.add_prefix(Gtk.Image.new_from_icon_name(icon))
            g.add(r)
            setattr(self, attr, r)
        return g

    def _build_save(self) -> Gtk.Widget:
        btn = Gtk.Button(label="Save All Keys & Settings")
        btn.add_css_class("suggested-action")
        btn.add_css_class("pill")
        btn.set_halign(Gtk.Align.CENTER)
        btn.set_margin_top(12)
        btn.set_margin_bottom(12)
        btn.set_tooltip_text("Save all settings — syncs to hub and OmniRoute")
        btn.connect("clicked", self._on_save)
        return btn

    def _on_scheme_changed(self, row, _pspec) -> None:
        idx = row.get_selected()
        self._apply_scheme(idx)
        ai = self._collect()
        ai["color_scheme"] = {0: "system", 1: "light", 2: "dark"}.get(idx, "system")
        control.save_config(ai=ai)

    def _apply_scheme(self, idx: int) -> None:
        Adw.StyleManager.get_default().set_color_scheme({
            0: Adw.ColorScheme.DEFAULT, 1: Adw.ColorScheme.FORCE_LIGHT,
            2: Adw.ColorScheme.FORCE_DARK}.get(idx, Adw.ColorScheme.DEFAULT))

    def _on_dismiss_guide(self, _btn) -> None:
        self._guide_wrapper.set_visible(False)
        self._ai["ai_guide_dismissed"] = True
        ai = self._collect()
        ai["ai_guide_dismissed"] = True
        control.save_config(ai=ai)
        self._toast("Guide dismissed — configure everything below")

    def _on_test_bedrock(self, _btn) -> None:
        token = self._bedrock_single.get_text().strip()
        region = AWS_REGIONS[self._aws_region_row.get_selected()]
        if not token:
            # Fall back to separate IAM fields
            ak = self._entries.get("aws_access_key_id")
            sk = self._entries.get("aws_secret_access_key")
            ak_val = ak.get_text().strip() if ak else ""
            sk_val = sk.get_text().strip() if sk else ""
            profile = ""
            if self._aws_profile_row is not None:
                idx = self._aws_profile_row.get_selected()
                profile = self._aws_profile_choices[idx] if idx > 0 else ""
            if not profile and not ak_val:
                self._bedrock_result.set_label(
                    "\u2717 Paste your Bedrock API key above "
                    "(get one from AWS Console \u2192 Bedrock)")
                return
            self._bedrock_test_btn.set_sensitive(False)
            self._bedrock_result.set_label("Testing IAM keys\u2026")
            def _do():
                ok, msg = _test_bedrock(profile, ak_val, sk_val, region)
                GLib.idle_add(self._show_bedrock_result, ok, msg)
            threading.Thread(target=_do, daemon=True).start()
            return
        # Primary: single API key
        self._bedrock_test_btn.set_sensitive(False)
        self._bedrock_result.set_label("Testing\u2026")
        def _do():
            if ":" in token:
                # Legacy: AccessKeyID:SecretKey
                ak, sk = token.split(":", 1)
                ok, msg = _test_bedrock("", ak, sk, region)
            else:
                # New: single bearer token
                ok, msg = _test_bedrock_bearer(token, region)
            GLib.idle_add(self._show_bedrock_result, ok, msg)
        threading.Thread(target=_do, daemon=True).start()

    def _show_bedrock_result(self, ok: bool, msg: str) -> bool:
        self._bedrock_result.set_label(msg)
        for c in ("test-pass", "test-fail"):
            self._bedrock_result.remove_css_class(c)
        self._bedrock_result.add_css_class("test-pass" if ok else "test-fail")
        self._bedrock_test_btn.set_sensitive(True)
        if ok: self._toast("AWS Bedrock connection successful")
        return False

    def _on_test_key(self, _btn, cfg_key: str) -> None:
        val = self._entries[cfg_key].get_text().strip()
        if not val:
            self._toast("Enter a value first")
            return
        btn = self._test_btns.get(cfg_key)
        if btn: btn.set_sensitive(False)
        prov = _TEST_DISPATCH.get(cfg_key, "")
        def _do():
            if prov == "anthropic": ok, msg = _test_anthropic(val)
            elif prov == "openai": ok, msg = _test_openai_compat(val, "https://api.openai.com", "OpenAI")
            elif prov == "google": ok, msg = _test_google(val)
            elif prov == "ollama": ok, msg = _test_ollama(val)
            elif prov in _OPENAI_COMPAT:
                base, name = _OPENAI_COMPAT[prov]
                ok, msg = _test_openai_compat(val, base, name)
            else: ok, msg = False, "No test available"
            GLib.idle_add(self._show_key_result, cfg_key, ok, msg)
        threading.Thread(target=_do, daemon=True).start()

    def _show_key_result(self, cfg_key: str, ok: bool, msg: str) -> bool:
        btn = self._test_btns.get(cfg_key)
        if btn:
            btn.set_sensitive(True)
            btn.set_icon_name("emblem-ok-symbolic" if ok else "dialog-error-symbolic")
            GLib.timeout_add_seconds(
                5, lambda: btn.set_icon_name("media-playback-start-symbolic") or False)
        self._toast(msg)
        return False

    def _collect(self) -> dict:
        ai: dict = {ck: e.get_text().strip() for ck, e in self._entries.items()}
        token = self._bedrock_single.get_text().strip()
        ai["aws_bearer_token"] = token
        ai["aws_bedrock_key"] = token  # backward compat
        if token and ":" in token and not ai.get("aws_access_key_id"):
            ai["aws_access_key_id"], ai["aws_secret_access_key"] = token.split(":", 1)
        if self._aws_profile_row is not None:
            idx = self._aws_profile_row.get_selected()
            ai["aws_profile"] = self._aws_profile_choices[idx] if idx > 0 else ""
        else:
            ai["aws_profile"] = ""
        ai["aws_default_region"] = AWS_REGIONS[self._aws_region_row.get_selected()]
        ai["graphify_backend"] = GRAPHIFY_BACKENDS[self._gfx_backend.get_selected()]
        ai["omniroute_endpoint"] = self._omni_endpoint.get_text().strip()
        ai["omniroute_strategy"] = OMNIROUTE_STRATEGIES[self._omni_strategy.get_selected()]
        return ai

    def _on_save(self, *_a) -> None:
        ai = self._collect()
        ai["color_scheme"] = {0: "system", 1: "light", 2: "dark"}.get(
            self._theme_row.get_selected(), "system")
        if self._ai.get("ai_guide_dismissed"): ai["ai_guide_dismissed"] = True
        control.save_config(ai=ai)
        _inject_env(ai)
        _sync_to_hub(ai)
        _sync_omniroute_env(ai)
        for _k, entry in self._entries.items():
            child = entry.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.Image):
                    child.set_from_icon_name(
                        "emblem-ok-symbolic" if entry.get_text().strip() else "dialog-warning-symbolic")
                    break
                child = child.get_next_sibling()
        self._toast("AI keys and settings saved")
        self._refresh_status()

    def _find_omniroute(self) -> str | None:
        p = shutil.which("omniroute")
        if p: return p
        fnm = Path.home() / ".local" / "share" / "fnm"
        if fnm.is_dir():
            for p in fnm.rglob("omniroute"):
                if os.access(p, os.X_OK): return str(p)
        return None

    def _on_omni_start(self, *_a) -> None:
        p = self._find_omniroute()
        if p:
            subprocess.Popen([p], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            self._toast("Starting OmniRoute…")
        else: self._toast("OmniRoute not found — npm install -g omniroute")

    def _on_omni_stop(self, *_a) -> None:
        subprocess.run(["pkill", "-f", "omniroute"], check=False)
        self._toast("Stopping OmniRoute…")

    def _on_omni_dashboard(self, *_a) -> None:
        ep = self._omni_endpoint.get_text().strip() or "http://localhost:20128"
        subprocess.Popen(["xdg-open", ep], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)

    def _on_map(self, *_a) -> None:
        self._refresh_status()
        self._refresh_git()
        self._timer = GLib.timeout_add_seconds(10, self._tick)

    def _on_unmap(self, *_a) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self) -> bool:
        self._refresh_status()
        return True

    def _refresh_status(self) -> None:
        def _check():
            res: dict = {}
            ep = self._omni_endpoint.get_text().strip() or "http://localhost:20128"
            try:
                req = urllib.request.Request(f"{ep}/v1/models")
                with urllib.request.urlopen(req, timeout=2) as resp:
                    n = len(json.loads(resp.read()).get("data", []))
                    res["omni"] = (True, f"Running — {n} models")
            except urllib.error.HTTPError as e:
                res["omni"] = (True, "Running (needs setup)") if e.code in (401, 403) \
                    else (False, "Not running")
            except Exception: res["omni"] = (False, "Not running")
            gb = shutil.which("graphify") or str(Path.home() / ".local" / "bin" / "graphify")
            if os.path.isfile(gb):
                try:
                    r = subprocess.run([gb, "--version"], capture_output=True, text=True, timeout=5)
                    ver = r.stdout.strip()
                    pd = Path.home() / "Projects"
                    graphs = total = 0
                    if pd.is_dir():
                        for d in pd.iterdir():
                            if d.is_dir() and not d.name.startswith("."):
                                total += 1
                                if (d / "graphify-out" / "graph.json").is_file(): graphs += 1
                    res["graphify"] = (True, f"{ver} — {graphs}/{total} indexed")
                except Exception: res["graphify"] = (True, "Installed (version unknown)")
            else: res["graphify"] = (False, "Not installed")
            sd = Path.home() / ".agents" / "skills"
            pt = sd / "ponytail" / "SKILL.md"
            res["ponytail"] = (pt.is_file(), "Installed" if pt.is_file() else "Not installed")
            if sd.is_dir():
                cnt = sum(1 for d in sd.iterdir() if d.is_dir() and (d / "SKILL.md").is_file())
                res["skills"] = (True, f"{cnt} skills installed")
            else: res["skills"] = (False, "No skills directory")
            ai = control.load_config().get("ai", {})
            cfgd = [nm for ck, _e, nm, _d in PROVIDERS if ai.get(ck, "")]
            if ai.get("aws_profile") or ai.get("aws_access_key_id"): cfgd.insert(0, "AWS Bedrock")
            GLib.idle_add(self._apply_status, res, cfgd)
        threading.Thread(target=_check, daemon=True).start()

    def _apply_status(self, res: dict, configured: list[str]) -> bool:
        for k, row in [("omni", self._omni_status), ("graphify", self._graphify_row),
                       ("ponytail", self._ponytail_row), ("skills", self._skills_row)]:
            row.set_subtitle(res.get(k, (False, "Unknown"))[1])
        gok, gd = res.get("graphify", (False, ""))
        gv = gd.split(" — ")[0] if gok else ""
        labels = {
            "bedrock":  "🟢 Bedrock" if "AWS Bedrock" in configured else "○ Bedrock",
            "graphify": f"🟢 Graphify {gv}".strip() if gok else "○ Graphify",
            "omni":     "🟢 OmniRoute" if res.get("omni", (False,))[0] else "○ OmniRoute",
            "skills":   res.get("skills", (False, "0 skills"))[1],
        }
        for k, txt in labels.items():
            c = self._chips.get(k)
            if c: c.set_label(txt)
        return False

    def _refresh_git(self) -> None:
        def _scan():
            pd = Path.home() / "Projects"
            if not pd.is_dir():
                GLib.idle_add(self._apply_git, [])
                return
            out = [_check_git_project(str(d))
                   for d in sorted(pd.iterdir()) if d.is_dir() and not d.name.startswith(".")]
            GLib.idle_add(self._apply_git, out)
        threading.Thread(target=_scan, daemon=True).start()

    def _apply_git(self, projects: list[dict]) -> bool:
        for r in self._git_rows:
            self._git_group.remove(r)
        self._git_rows.clear()
        if not projects:
            r = Adw.ActionRow(title="No projects found", subtitle="~/Projects/ is empty")
            self._git_group.add(r)
            self._git_rows.append(r)
            return False
        for p in projects:
            nm, st = p["name"], p.get("status", "error")
            if st == "no-repo":
                row = Adw.ActionRow(title=nm, subtitle="No git repository")
                badge = _label("no repo", ["git-status-error"])
            elif st == "error":
                row = Adw.ActionRow(title=nm, subtitle="Error checking status")
                badge = _label("error", ["git-status-error"])
            else:
                br, uc = p.get("branch", "?"), p.get("uncommitted", 0)
                parts = [br, f"{uc} uncommitted" if uc else "clean"]
                if p.get("has_graph"): parts.append("📊 graph")
                row = Adw.ActionRow(title=nm, subtitle=" · ".join(parts))
                badge = _label(f"△ {uc}", ["git-status-warn"]) if uc \
                    else _label("✓", ["git-status-ok"])
            row.set_tooltip_text(p.get("path", ""))
            row.add_suffix(badge)
            row.add_css_class("fade-in")
            self._git_group.add(row)
            self._git_rows.append(row)
        return False
