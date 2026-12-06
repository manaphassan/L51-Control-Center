"""AI page: manage API keys, LLM backends, and AI tool status."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .. import control  # noqa: E402

# ── Providers ────────────────────────────────────────────────────────────── #

# (config_key, env_var, display_name, description)
PROVIDERS = [
    ("anthropic_api_key",     "ANTHROPIC_API_KEY",     "Anthropic",              "Claude models"),
    ("openai_api_key",        "OPENAI_API_KEY",        "OpenAI",                 "GPT-4o, o1, o3 models"),
    ("google_api_key",        "GOOGLE_API_KEY",        "Google AI",              "Gemini models"),
    ("groq_api_key",          "GROQ_API_KEY",          "Groq",                   "Fast open-weight inference"),
    ("deepseek_api_key",      "DEEPSEEK_API_KEY",      "DeepSeek",               "DeepSeek-R1 / V3"),
    ("moonshot_api_key",      "MOONSHOT_API_KEY",      "Moonshot (Kimi)",        "Kimi models (China)"),
    ("ollama_base_url",       "OLLAMA_BASE_URL",       "Ollama URL",             "Local inference, e.g. http://localhost:11434"),
]

# AWS Bedrock fields (separate — uses credential chain, not a single API key)
AWS_FIELDS = [
    ("aws_profile",           "AWS_PROFILE",           "AWS Profile",            "Profile name from ~/.aws/credentials (leave blank for default)"),
    ("aws_access_key_id",     "AWS_ACCESS_KEY_ID",     "Access Key ID",          "Optional — only if not using aws configure / SSO"),
    ("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY", "Secret Access Key",      "Optional — only if not using aws configure / SSO"),
    ("aws_default_region",    "AWS_DEFAULT_REGION",    "Region",                 "e.g. us-east-1, us-west-2, ap-southeast-1"),
]

GRAPHIFY_BACKENDS = ["none", "bedrock", "gemini", "openai", "claude", "ollama", "deepseek", "kimi"]

OMNIROUTE_STRATEGIES = [
    "priority", "round-robin", "cost-optimized", "weighted",
    "quality-first", "speed-first", "fusion", "cache-optimized",
]


def _label(text: str, css: list[str] | None = None, wrap: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=0.0, wrap=wrap)
    for c in css or []:
        lbl.add_css_class(c)
    return lbl


# ── Key test helpers (run in background threads) ─────────────────────────── #

def _discover_aws_profiles() -> list[str]:
    """Read profile names from ~/.aws/credentials and ~/.aws/config."""
    profiles: set[str] = set()
    creds = Path.home() / ".aws" / "credentials"
    config = Path.home() / ".aws" / "config"
    for path in (creds, config):
        if path.is_file():
            try:
                for line in path.read_text().splitlines():
                    line = line.strip()
                    if line.startswith("[") and line.endswith("]"):
                        name = line[1:-1].strip()
                        # config uses "profile foo", credentials just uses "foo"
                        if name.startswith("profile "):
                            name = name[8:].strip()
                        if name:
                            profiles.add(name)
            except OSError:
                pass
    return sorted(profiles)


def _test_bedrock(profile: str, access_key: str, secret_key: str, region: str) -> tuple[bool, str]:
    """Test AWS Bedrock by calling ListFoundationModels via the AWS CLI or boto3 credential chain."""
    region = region or "us-east-1"
    # Build env for the subprocess
    env = dict(os.environ)
    if profile:
        env["AWS_PROFILE"] = profile
    if access_key:
        env["AWS_ACCESS_KEY_ID"] = access_key
    if secret_key:
        env["AWS_SECRET_ACCESS_KEY"] = secret_key
    env["AWS_DEFAULT_REGION"] = region

    # Try boto3 first (Graphify uses it)
    try:
        r = subprocess.run(
            ["python3", "-c",
             "import boto3, json; "
             "c = boto3.client('bedrock', region_name='" + region + "'); "
             "r = c.list_foundation_models(); "
             "print(json.dumps({'count': len(r.get('modelSummaries', []))}))"],
            capture_output=True, text=True, timeout=15, env=env,
        )
        if r.returncode == 0:
            data = json.loads(r.stdout.strip())
            count = data.get("count", 0)
            source = f"profile '{profile}'" if profile else "credential chain"
            return True, f"✓ Bedrock connected via {source} — {count} models in {region}"
        err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "unknown error"
        # Common errors
        if "NoCredentialsError" in r.stderr or "NoCredential" in r.stderr:
            return False, "✗ No AWS credentials found — run 'aws configure' or enter keys below"
        if "InvalidClientTokenId" in r.stderr:
            return False, "✗ Invalid access key ID"
        if "SignatureDoesNotMatch" in r.stderr:
            return False, "✗ Secret access key is wrong"
        if "AccessDeniedException" in r.stderr:
            return False, f"✗ Access denied — attach the AmazonBedrockFullAccess policy to your IAM user"
        if "UnrecognizedClientException" in r.stderr:
            if "security token" in r.stderr.lower() or "invalid" in r.stderr.lower():
                return False, "✗ Invalid access key or secret key"
            return False, f"✗ Bedrock rejected the request in {region} — check credentials"
        if "EndpointConnectionError" in r.stderr or "Could not connect" in r.stderr:
            return False, f"✗ Bedrock is not available in region {region} — try us-east-1 or us-west-2"
        if "ProfileNotFound" in r.stderr or "profile" in r.stderr.lower():
            return False, f"✗ AWS profile '{profile}' not found in ~/.aws/credentials"
        return False, f"✗ {err}"
    except FileNotFoundError:
        return False, "✗ python3 not found"
    except json.JSONDecodeError:
        return False, f"✗ Unexpected response from boto3"
    except subprocess.TimeoutExpired:
        return False, "✗ Timed out connecting to Bedrock"
    except Exception as exc:
        return False, f"✗ {exc}"


def _test_openai_compat(api_key: str, base_url: str, name: str) -> tuple[bool, str]:
    """Test an OpenAI-compatible API by listing models."""
    try:
        req = urllib.request.Request(f"{base_url}/v1/models")
        req.add_header("Authorization", f"Bearer {api_key}")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            count = len(data.get("data", []))
            return True, f"✓ Connected to {name} — {count} models"
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return False, f"✗ Invalid API key for {name}"
        return False, f"✗ {name} HTTP {exc.code}"
    except Exception as exc:
        return False, f"✗ {name}: {exc}"


def _test_anthropic(api_key: str) -> tuple[bool, str]:
    """Test Anthropic key by calling /v1/models."""
    try:
        req = urllib.request.Request("https://api.anthropic.com/v1/models")
        req.add_header("x-api-key", api_key)
        req.add_header("anthropic-version", "2023-06-01")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            models = data.get("data", [])
            return True, f"✓ Connected — {len(models)} models"
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return False, "✗ Invalid API key"
        return False, f"✗ HTTP {exc.code}"
    except Exception as exc:
        return False, f"✗ {exc}"


def _test_google(api_key: str) -> tuple[bool, str]:
    """Test Google AI key by listing models."""
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            count = len(data.get("models", []))
            return True, f"✓ Connected — {count} models"
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            return False, "✗ Invalid API key"
        return False, f"✗ HTTP {exc.code}"
    except Exception as exc:
        return False, f"✗ {exc}"


def _test_ollama(base_url: str) -> tuple[bool, str]:
    """Test Ollama by listing local models."""
    try:
        url = f"{base_url.rstrip('/')}/api/tags"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
            count = len(data.get("models", []))
            return True, f"✓ Connected — {count} local models"
    except Exception as exc:
        return False, f"✗ {exc}"


# Provider test dispatch: config_key → (test_function, needs_keys)
_TEST_DISPATCH: dict[str, str] = {
    "anthropic_api_key": "anthropic",
    "openai_api_key": "openai",
    "google_api_key": "google",
    "groq_api_key": "groq",
    "deepseek_api_key": "deepseek",
    "moonshot_api_key": "moonshot",
    "ollama_base_url": "ollama",
}

_OPENAI_COMPAT = {
    "groq": ("https://api.groq.com/openai", "Groq"),
    "deepseek": ("https://api.deepseek.com", "DeepSeek"),
    "moonshot": ("https://api.moonshot.cn", "Moonshot"),
}


# ── Hub / OmniRoute sync helpers ─────────────────────────────────────────── #

_HUB_CONFIG = Path.home() / ".config" / "l51-dev-hub" / "config.json"


def _sync_to_hub(ai_cfg: dict) -> None:
    """Push API keys and backend settings to l51-dev-hub config (if installed)."""
    if not _HUB_CONFIG.parent.is_dir():
        return
    try:
        hub = json.loads(_HUB_CONFIG.read_text()) if _HUB_CONFIG.is_file() else {}
    except (json.JSONDecodeError, OSError):
        hub = {}
    hub_keys = hub.setdefault("api_keys", {})
    for cfg_key, _env, _name, _desc in PROVIDERS:
        val = ai_cfg.get(cfg_key, "")
        if val:
            hub_keys[cfg_key] = val
    hub_gfx = hub.setdefault("graphify", {})
    hub_gfx["backend"] = ai_cfg.get("graphify_backend", "none")
    hub_omni = hub.setdefault("omniroute", {})
    hub_omni["endpoint"] = ai_cfg.get("omniroute_endpoint", "http://localhost:20128")
    hub_omni["routing_strategy"] = ai_cfg.get("omniroute_strategy", "priority")
    _HUB_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    _HUB_CONFIG.write_text(json.dumps(hub, indent=2))


def _sync_omniroute_env(ai_cfg: dict) -> None:
    """Write keys to ~/.omniroute/.env so OmniRoute can read them."""
    env_path = Path.home() / ".omniroute" / ".env"
    if not env_path.parent.is_dir():
        return
    existing = {}
    if env_path.is_file():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
    for cfg_key, env_var, _n, _d in PROVIDERS:
        val = ai_cfg.get(cfg_key, "")
        if val:
            existing[env_var] = val
    for cfg_key, env_var, _n, _d in AWS_FIELDS:
        val = ai_cfg.get(cfg_key, "")
        if val:
            existing[env_var] = val
    env_path.write_text("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n")


def _inject_env(ai_cfg: dict) -> None:
    """Set keys into current process environment."""
    for cfg_key, env_var, _n, _d in PROVIDERS:
        val = ai_cfg.get(cfg_key, "")
        if val:
            os.environ[env_var] = val
    # AWS fields
    for cfg_key, env_var, _n, _d in AWS_FIELDS:
        val = ai_cfg.get(cfg_key, "")
        if val:
            os.environ[env_var] = val


# ── Page ─────────────────────────────────────────────────────────────────── #

class AiPage(Gtk.Box):
    """AI configuration: keys, backends, tool status."""

    def __init__(self, toast: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._toast = toast
        self._timer = 0
        self._entries: dict[str, Adw.PasswordEntryRow | Adw.EntryRow] = {}
        self._test_btns: dict[str, Gtk.Button] = {}
        self._test_labels: dict[str, Gtk.Label] = {}

        cfg = control.load_config()
        ai = cfg.get("ai", {})

        # ── Status banner ────────────────────────────────────────────────
        banner = Gtk.Box(spacing=12)
        self._banner_dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self._banner_dot.add_css_class("status-dot")
        self._banner_dot.set_size_request(18, 18)
        banner.append(self._banner_dot)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                        valign=Gtk.Align.CENTER, hexpand=True)
        self._banner_title = _label("AI Tools", ["hero-title"])
        self._banner_sub = _label("", ["sub"])
        texts.append(self._banner_title)
        texts.append(self._banner_sub)
        banner.append(texts)
        self.append(banner)

        # ── Theme section ────────────────────────────────────────────────
        theme_group = Adw.PreferencesGroup(title="Appearance")

        self._theme_row = Adw.ComboRow(title="Color scheme")
        schemes = Gtk.StringList.new(["Follow system", "Force light", "Force dark"])
        self._theme_row.set_model(schemes)
        saved_scheme = ai.get("color_scheme", "system")
        scheme_idx = {"system": 0, "light": 1, "dark": 2}.get(saved_scheme, 0)
        self._theme_row.set_selected(scheme_idx)
        self._theme_row.connect("notify::selected", self._on_scheme_changed)
        theme_group.add(self._theme_row)

        self.append(theme_group)

        # ── AWS Bedrock ───────────────────────────────────────────────
        self.append(_label("AWS Bedrock", ["section-title"]))

        bedrock_group = Adw.PreferencesGroup(
            description="Paste a single combined key (AccessKeyID:SecretKey) or fill in the two fields below.",
        )

        # Single combined API key field
        self._bedrock_single = Adw.PasswordEntryRow(title="Bedrock API Key")
        combined = ai.get("aws_bedrock_key", "")
        if not combined and ai.get("aws_access_key_id") and ai.get("aws_secret_access_key"):
            combined = ai["aws_access_key_id"] + ":" + ai["aws_secret_access_key"]
        self._bedrock_single.set_text(combined)
        self._bedrock_single.set_tooltip_text("Format: AKIA…:YourSecretKey  (Access Key ID, colon, Secret Access Key)")
        self._bedrock_single.connect("changed", self._on_bedrock_single_changed)
        bedrock_group.add(self._bedrock_single)

        # Region
        region_row = Adw.ComboRow(title="Region")
        regions = [
            "us-east-1", "us-west-2", "eu-west-1", "eu-west-3", "eu-central-1",
            "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ap-south-1",
            "ca-central-1", "sa-east-1",
        ]
        region_row.set_model(Gtk.StringList.new(regions))
        saved_region = ai.get("aws_default_region", "us-east-1")
        for i, r in enumerate(regions):
            if r == saved_region:
                region_row.set_selected(i)
                break
        self._aws_region_row = region_row
        self._aws_regions = regions
        bedrock_group.add(region_row)

        # Separate fields (auto-filled from single key, or editable directly)
        sep_expander = Adw.ExpanderRow(title="Or enter separately",
                                        subtitle="Access Key ID and Secret Access Key as two fields")

        access_row = Adw.PasswordEntryRow(title="Access Key ID")
        access_row.set_text(ai.get("aws_access_key_id", ""))
        self._entries["aws_access_key_id"] = access_row
        sep_expander.add_row(access_row)

        secret_row = Adw.PasswordEntryRow(title="Secret Access Key")
        secret_row.set_text(ai.get("aws_secret_access_key", ""))
        self._entries["aws_secret_access_key"] = secret_row
        sep_expander.add_row(secret_row)

        bedrock_group.add(sep_expander)

        # How-to guide (expandable)
        guide = Adw.ExpanderRow(title="How to get these keys (2 minutes)")
        guide.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        for step_num, step_text in [
            ("1", "Go to console.aws.amazon.com → sign in (or create a free account)"),
            ("2", "Search 'IAM' in the top bar → open IAM"),
            ("3", "Left sidebar → Users → Create user → name it e.g. 'bedrock-dev'"),
            ("4", "Attach policy: search 'AmazonBedrockFullAccess' → check it → Create user"),
            ("5", "Click the user → Security credentials tab → Create access key"),
            ("6", "Choose 'Application running outside AWS' → Create"),
            ("7", "Copy the Access Key ID and Secret Access Key → paste above"),
        ]:
            step_row = Adw.ActionRow(title=f"Step {step_num}", subtitle=step_text)
            step_row.set_subtitle_lines(2)
            guide.add_row(step_row)

        open_console_btn = Gtk.Button(label="Open AWS Console", valign=Gtk.Align.CENTER)
        open_console_btn.add_css_class("pill")
        open_console_btn.connect("clicked", lambda *_: subprocess.Popen(
            ["xdg-open", "https://console.aws.amazon.com/iam/home#/users"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True))
        guide.add_suffix(open_console_btn)
        bedrock_group.add(guide)

        # Optional: AWS CLI profile override
        profiles = _discover_aws_profiles()
        if profiles:
            profile_row = Adw.ComboRow(title="AWS CLI Profile (optional)")
            profile_choices = ["(none — use keys above)"] + profiles
            profile_row.set_model(Gtk.StringList.new(profile_choices))
            saved_profile = ai.get("aws_profile", "")
            if saved_profile in profiles:
                profile_row.set_selected(profile_choices.index(saved_profile))
            else:
                profile_row.set_selected(0)
            self._aws_profile_row = profile_row
            self._aws_profile_choices = profile_choices
            bedrock_group.add(profile_row)
        else:
            self._aws_profile_row = None
            self._aws_profile_choices = []

        # Test button
        test_box = Gtk.Box(spacing=8, margin_top=4)
        self._bedrock_test_btn = Gtk.Button(label="Test Bedrock Connection")
        self._bedrock_test_btn.add_css_class("pill")
        self._bedrock_test_btn.connect("clicked", self._on_test_bedrock)
        test_box.append(self._bedrock_test_btn)
        self._bedrock_result = _label("", ["sub"], wrap=True)
        self._bedrock_result.set_hexpand(True)
        test_box.append(self._bedrock_result)
        bedrock_group.add(test_box)

        self.append(bedrock_group)

        # ── Other Providers ──────────────────────────────────────────────
        self.append(_label("API Keys", ["section-title"]))

        other_group = Adw.PreferencesGroup(
            description="API keys for direct provider access and OmniRoute routing.",
        )
        for cfg_key, _env, name, desc in PROVIDERS:
            is_url = cfg_key == "ollama_base_url"
            row = self._make_key_row(cfg_key, name, desc, ai, is_url=is_url)
            other_group.add(row)
        self.append(other_group)

        # ── Graphify Backend ─────────────────────────────────────────────
        self.append(_label("Graphify LLM Backend", ["section-title"]))
        gfx_group = Adw.PreferencesGroup(
            description="Backend for community labeling and semantic extraction. "
                        "'none' keeps code-only graphs (no LLM, fully local).",
        )
        self._gfx_backend = Adw.ComboRow(title="Backend")
        model = Gtk.StringList.new(GRAPHIFY_BACKENDS)
        self._gfx_backend.set_model(model)
        current_be = ai.get("graphify_backend", "none")
        for i, be in enumerate(GRAPHIFY_BACKENDS):
            if be == current_be:
                self._gfx_backend.set_selected(i)
                break
        gfx_group.add(self._gfx_backend)
        self.append(gfx_group)

        # ── OmniRoute Settings ───────────────────────────────────────────
        self.append(_label("OmniRoute Gateway", ["section-title"]))
        omni_group = Adw.PreferencesGroup(
            description="AI gateway that routes requests across all your providers.",
        )
        self._omni_endpoint = Adw.EntryRow(title="Endpoint")
        self._omni_endpoint.set_text(ai.get("omniroute_endpoint", "http://localhost:20128"))
        omni_group.add(self._omni_endpoint)

        self._omni_model = Adw.EntryRow(title="Default model")
        self._omni_model.set_text(ai.get("omniroute_model", "auto"))
        omni_group.add(self._omni_model)

        self._omni_strategy = Adw.ComboRow(title="Routing strategy")
        strat_model = Gtk.StringList.new(OMNIROUTE_STRATEGIES)
        self._omni_strategy.set_model(strat_model)
        current_strat = ai.get("omniroute_strategy", "priority")
        for i, s in enumerate(OMNIROUTE_STRATEGIES):
            if s == current_strat:
                self._omni_strategy.set_selected(i)
                break
        omni_group.add(self._omni_strategy)

        self._omni_status = Adw.ActionRow(title="Status", subtitle="Checking…")
        self._omni_status.add_prefix(Gtk.Image.new_from_icon_name("network-server-symbolic"))
        omni_group.add(self._omni_status)

        btn_box = Gtk.Box(spacing=8, halign=Gtk.Align.START, margin_top=4)
        for label, handler in [("Start", self._on_omni_start), ("Stop", self._on_omni_stop),
                                ("Open Dashboard", self._on_omni_dashboard)]:
            b = Gtk.Button(label=label)
            b.add_css_class("pill")
            b.connect("clicked", handler)
            btn_box.append(b)
        omni_group.add(btn_box)
        self.append(omni_group)

        # ── Tool Status ──────────────────────────────────────────────────
        self.append(_label("Tool Status", ["section-title"]))
        self._status_group = Adw.PreferencesGroup()
        self._graphify_row = Adw.ActionRow(title="Graphify", subtitle="Checking…")
        self._graphify_row.add_prefix(Gtk.Image.new_from_icon_name("network-workgroup-symbolic"))
        self._status_group.add(self._graphify_row)
        self._ponytail_row = Adw.ActionRow(title="Ponytail", subtitle="Checking…")
        self._ponytail_row.add_prefix(Gtk.Image.new_from_icon_name("accessories-text-editor-symbolic"))
        self._status_group.add(self._ponytail_row)
        self._skills_row = Adw.ActionRow(title="Agent Skills", subtitle="Checking…")
        self._skills_row.add_prefix(Gtk.Image.new_from_icon_name("application-x-addon-symbolic"))
        self._status_group.add(self._skills_row)
        self.append(self._status_group)

        # ── Save button ──────────────────────────────────────────────────
        save_btn = Gtk.Button(label="Save All Keys & Settings")
        save_btn.add_css_class("suggested-action")
        save_btn.add_css_class("pill")
        save_btn.set_halign(Gtk.Align.CENTER)
        save_btn.set_margin_top(12)
        save_btn.set_margin_bottom(12)
        save_btn.connect("clicked", self._on_save)
        self.append(save_btn)

        # ── Lifecycle ────────────────────────────────────────────────────
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

        # Apply saved color scheme immediately
        self._apply_scheme(scheme_idx)

    # ── Row builder ──────────────────────────────────────────────────────── #

    def _make_key_row(self, cfg_key: str, name: str, desc: str, ai: dict,
                      is_url: bool = False) -> Adw.EntryRow:
        """Build a key/entry row with status icon and inline test button."""
        if is_url:
            row = Adw.EntryRow(title=name)
            row.set_text(ai.get(cfg_key, ""))
        else:
            row = Adw.PasswordEntryRow(title=name)
            row.set_text(ai.get(cfg_key, ""))
        row.set_tooltip_text(desc)

        has_val = bool(ai.get(cfg_key, ""))
        icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if has_val else "dialog-warning-symbolic")
        icon.set_opacity(0.5)
        row.add_prefix(icon)

        # Test button
        test_btn = Gtk.Button(icon_name="media-playback-start-symbolic",
                              tooltip_text=f"Test {name}", valign=Gtk.Align.CENTER)
        test_btn.add_css_class("flat")
        test_btn.connect("clicked", self._on_test_key, cfg_key)
        row.add_suffix(test_btn)
        self._test_btns[cfg_key] = test_btn

        self._entries[cfg_key] = row
        return row

    def _on_bedrock_single_changed(self, row) -> None:
        """When the single key field changes, split into access + secret."""
        text = row.get_text().strip()
        if ":" in text:
            access, secret = text.split(":", 1)
            self._entries["aws_access_key_id"].set_text(access)
            self._entries["aws_secret_access_key"].set_text(secret)

    # ── Theme ────────────────────────────────────────────────────────────── #

    def _on_scheme_changed(self, row, _pspec) -> None:
        idx = row.get_selected()
        self._apply_scheme(idx)
        # Save preference
        schemes = {0: "system", 1: "light", 2: "dark"}
        ai = self._collect()
        ai["color_scheme"] = schemes.get(idx, "system")
        control.save_config(ai=ai)

    def _apply_scheme(self, idx: int) -> None:
        manager = Adw.StyleManager.get_default()
        scheme_map = {
            0: Adw.ColorScheme.DEFAULT,       # Follow system
            1: Adw.ColorScheme.FORCE_LIGHT,
            2: Adw.ColorScheme.FORCE_DARK,
        }
        manager.set_color_scheme(scheme_map.get(idx, Adw.ColorScheme.DEFAULT))

    # ── Key testing ──────────────────────────────────────────────────────── #

    def _on_test_bedrock(self, _btn) -> None:
        # Prefer single key field, fall back to separate fields
        single = self._bedrock_single.get_text().strip()
        if single and ":" in single:
            access_val, secret_val = single.split(":", 1)
        else:
            access_val = self._entries["aws_access_key_id"].get_text().strip()
            secret_val = self._entries["aws_secret_access_key"].get_text().strip()

        profile = ""
        if self._aws_profile_row is not None:
            idx = self._aws_profile_row.get_selected()
            profile = self._aws_profile_choices[idx] if idx > 0 else ""

        region = self._aws_regions[self._aws_region_row.get_selected()]

        if not profile and not access_val:
            self._bedrock_result.set_label("✗ Paste your key above  (format: AccessKeyID:SecretKey)")
            return
        if access_val and not secret_val:
            self._bedrock_result.set_label("✗ Key format: AKIA…:YourSecretAccessKey  (colon-separated)")
            return

        self._bedrock_test_btn.set_sensitive(False)
        self._bedrock_result.set_label("Testing…")

        def _do():
            ok, msg = _test_bedrock(profile, access_val, secret_val, region)
            GLib.idle_add(self._show_bedrock_result, ok, msg)

        threading.Thread(target=_do, daemon=True).start()

    def _show_bedrock_result(self, ok: bool, msg: str) -> bool:
        self._bedrock_result.set_label(msg)
        self._bedrock_test_btn.set_sensitive(True)
        if ok:
            self._toast("AWS Bedrock connection successful")
        return False

    def _on_test_key(self, _btn, cfg_key: str) -> None:
        """Test an individual provider key."""
        entry = self._entries[cfg_key]
        val = entry.get_text().strip()
        if not val:
            self._toast(f"Enter a value first")
            return

        btn = self._test_btns.get(cfg_key)
        if btn:
            btn.set_sensitive(False)

        provider = _TEST_DISPATCH.get(cfg_key, "")

        def _do():
            if provider == "anthropic":
                ok, msg = _test_anthropic(val)
            elif provider == "openai":
                ok, msg = _test_openai_compat(val, "https://api.openai.com", "OpenAI")
            elif provider == "google":
                ok, msg = _test_google(val)
            elif provider == "ollama":
                ok, msg = _test_ollama(val)
            elif provider in _OPENAI_COMPAT:
                base, name = _OPENAI_COMPAT[provider]
                ok, msg = _test_openai_compat(val, base, name)
            else:
                ok, msg = False, "No test available for this provider"
            GLib.idle_add(self._show_key_result, cfg_key, ok, msg)

        threading.Thread(target=_do, daemon=True).start()

    def _show_key_result(self, cfg_key: str, ok: bool, msg: str) -> bool:
        btn = self._test_btns.get(cfg_key)
        if btn:
            btn.set_sensitive(True)
            btn.set_icon_name("emblem-ok-symbolic" if ok else "dialog-error-symbolic")
            # Reset icon after 5 seconds
            GLib.timeout_add_seconds(5, lambda: btn.set_icon_name("media-playback-start-symbolic") or False)
        self._toast(msg)
        return False

    # ── Persistence ──────────────────────────────────────────────────────── #

    def _collect(self) -> dict:
        """Read all entry values into a flat dict."""
        ai: dict[str, str] = {}
        for cfg_key, entry in self._entries.items():
            ai[cfg_key] = entry.get_text().strip()
        # Save single bedrock key
        ai["aws_bedrock_key"] = self._bedrock_single.get_text().strip()
        # Also ensure access+secret are populated from single key
        single = ai["aws_bedrock_key"]
        if single and ":" in single and not ai.get("aws_access_key_id"):
            access, secret = single.split(":", 1)
            ai["aws_access_key_id"] = access
            ai["aws_secret_access_key"] = secret
        # AWS profile from combo (if available)
        if self._aws_profile_row is not None:
            idx = self._aws_profile_row.get_selected()
            profile = self._aws_profile_choices[idx] if idx > 0 else ""
            ai["aws_profile"] = profile
        else:
            ai["aws_profile"] = ""
        # AWS region from combo
        ai["aws_default_region"] = self._aws_regions[self._aws_region_row.get_selected()]
        ai["graphify_backend"] = GRAPHIFY_BACKENDS[self._gfx_backend.get_selected()]
        ai["omniroute_endpoint"] = self._omni_endpoint.get_text().strip()
        ai["omniroute_model"] = self._omni_model.get_text().strip()
        ai["omniroute_strategy"] = OMNIROUTE_STRATEGIES[self._omni_strategy.get_selected()]
        return ai

    def _on_save(self, *_a) -> None:
        ai = self._collect()
        # Preserve color scheme
        schemes = {0: "system", 1: "light", 2: "dark"}
        ai["color_scheme"] = schemes.get(self._theme_row.get_selected(), "system")
        control.save_config(ai=ai)
        _inject_env(ai)
        _sync_to_hub(ai)
        _sync_omniroute_env(ai)
        # Update prefix icons
        for cfg_key, entry in self._entries.items():
            child = entry.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.Image):
                    has_val = bool(entry.get_text().strip())
                    child.set_from_icon_name("emblem-ok-symbolic" if has_val else "dialog-warning-symbolic")
                    break
                child = child.get_next_sibling()
        self._toast("AI keys and settings saved")
        self._refresh_status()

    # ── OmniRoute actions ────────────────────────────────────────────────── #

    def _find_omniroute(self) -> str | None:
        if shutil.which("omniroute"):
            return shutil.which("omniroute")
        fnm_path = Path.home() / ".local" / "share" / "fnm"
        if fnm_path.is_dir():
            for p in fnm_path.rglob("omniroute"):
                if os.access(p, os.X_OK):
                    return str(p)
        return None

    def _on_omni_start(self, *_a) -> None:
        bin_path = self._find_omniroute()
        if bin_path:
            subprocess.Popen([bin_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            self._toast("Starting OmniRoute…")
        else:
            self._toast("OmniRoute not found — install with: npm install -g omniroute")

    def _on_omni_stop(self, *_a) -> None:
        subprocess.run(["pkill", "-f", "omniroute"], check=False)
        self._toast("Stopping OmniRoute…")

    def _on_omni_dashboard(self, *_a) -> None:
        endpoint = self._omni_endpoint.get_text().strip() or "http://localhost:20128"
        subprocess.Popen(["xdg-open", endpoint], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)

    # ── Status refresh ───────────────────────────────────────────────────── #

    def _on_map(self, *_a) -> None:
        self._refresh_status()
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
            results = {}
            endpoint = self._omni_endpoint.get_text().strip() or "http://localhost:20128"
            try:
                req = urllib.request.Request(f"{endpoint}/v1/models")
                with urllib.request.urlopen(req, timeout=2) as resp:
                    data = json.loads(resp.read())
                    models = len(data.get("data", []))
                    results["omni"] = (True, f"Running — {models} models available")
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    results["omni"] = (True, "Running (needs provider setup in dashboard)")
                else:
                    results["omni"] = (False, "Not running")
            except Exception:
                results["omni"] = (False, "Not running")

            graphify_bin = shutil.which("graphify") or str(Path.home() / ".local" / "bin" / "graphify")
            if os.path.isfile(graphify_bin):
                try:
                    r = subprocess.run([graphify_bin, "--version"], capture_output=True, text=True, timeout=5)
                    ver = r.stdout.strip()
                    projects_dir = Path.home() / "Projects"
                    graphs = total = 0
                    if projects_dir.is_dir():
                        for d in projects_dir.iterdir():
                            if d.is_dir() and not d.name.startswith("."):
                                total += 1
                                if (d / "graphify-out" / "graph.json").is_file():
                                    graphs += 1
                    results["graphify"] = (True, f"{ver} — {graphs}/{total} projects indexed")
                except Exception:
                    results["graphify"] = (True, "Installed (version check failed)")
            else:
                results["graphify"] = (False, "Not installed")

            ponytail_skill = Path.home() / ".agents" / "skills" / "ponytail" / "SKILL.md"
            results["ponytail"] = (ponytail_skill.is_file(), "Installed" if ponytail_skill.is_file() else "Not installed")

            skills_dir = Path.home() / ".agents" / "skills"
            if skills_dir.is_dir():
                count = sum(1 for d in skills_dir.iterdir() if d.is_dir() and (d / "SKILL.md").is_file())
                results["skills"] = (True, f"{count} skills installed")
            else:
                results["skills"] = (False, "No skills directory")

            ai = control.load_config().get("ai", {})
            configured = [name for cfg_key, _env, name, _d in PROVIDERS if ai.get(cfg_key, "")]
            if ai.get("aws_profile") or ai.get("aws_access_key_id"):
                configured.insert(0, "AWS Bedrock")
            GLib.idle_add(self._apply_status, results, configured)

        threading.Thread(target=_check, daemon=True).start()

    def _apply_status(self, results: dict, configured: list[str]) -> bool:
        for key, row in [("omni", self._omni_status), ("graphify", self._graphify_row),
                          ("ponytail", self._ponytail_row), ("skills", self._skills_row)]:
            _ok, detail = results.get(key, (False, "Unknown"))
            row.set_subtitle(detail)

        if configured:
            self._banner_sub.set_label(f"Keys: {', '.join(configured)}")
            self._banner_dot.remove_css_class("warn")
        else:
            self._banner_sub.set_label("No API keys configured — set keys and save")
            self._banner_dot.add_css_class("warn")
        return False
