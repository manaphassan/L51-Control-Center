# Pinned upstream driver source (bundled so the install works offline and is reproducible).
%global tuxedo_commit 07a681fc52c4ae0c90991247c1c1d8a62740eda4
# Hash the tar stream, independent of GitHub's gzip implementation.
%global tuxedo_tar_sha256 9ec3724541c441bcdf8e61614329b5da8ec56468f14faebe2e9f48fbd892e7a6
%global app_id io.github.manaphassan.L51ControlCenter

Name:           l51-control-center
Version:        0.5.0
Release:        1%{?dist}
Summary:        Level51 laptop controls, GPU selection and system monitor
License:        MIT AND GPL-2.0-only
URL:            https://github.com/manaphassan/L51-Control-Center
Source0:        %{name}-%{version}.tar.gz
Source1:        tuxedo-drivers-%{tuxedo_commit}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  systemd-rpm-macros
BuildRequires:  desktop-file-utils

Requires:       python3
Requires:       python3-gobject
Requires:       python3-cairo
# First stable GTK series for libadwaita 1.7 (WrapBox and ToggleGroup).
Requires:       gtk4 >= 4.18
Requires:       libadwaita >= 1.7
Requires:       libappindicator-gtk3
Requires:       polkit
Requires:       pulseaudio-utils
# needed to build the kernel modules on the user's machine (done automatically after kernel updates)
Requires:       gcc
Requires:       make
Requires:       kmod
Requires:       mokutil
Requires:       kernel-devel-matched
Requires(post): systemd
Requires(preun): systemd
Requires(postun): systemd
Recommends:     akmods
Recommends:     huion-switcher
Recommends:     wireplumber
Recommends:     libnotify
Recommends:     python3-markdown
Recommends:     webkitgtk6.0
Recommends:     git-core
Suggests:       switcheroo-control
Suggests:       mangohud
Suggests:       /usr/bin/nvidia-smi

%description
L51 Control Center is a tray app, window and command line for the Level51 NH50_70RH
(Clevo NH50/NH70) laptop: scenes, Boost and game auto-switch, keyboard lighting with
animations / key glow / music reactive effects, fan curves behind a thermal safety guard,
CPU power profiles and Fn hotkeys. Choose a GPU for individual apps, inspect running GPU
processes and track system resources in a full or compact monitor.
It also sets up a Huion Keydial mini K20: a window that
draws the device, per-key shortcuts / mouse buttons / actions, and a filtered dial with presets.

It uses the tuxedo-drivers kernel modules (bundled as source, GPL-2.0). They are built and
signed for the running kernel by l51cc-drivers.service, which re-runs after every kernel
update. With Secure Boot enabled the akmods signing key must be enrolled once
(kmodgenca -a && mokutil --import /etc/pki/akmods/certs/public_key.der).

%prep
%autosetup -n %{name}-%{version}
gzip -dc %{SOURCE1} > driver-source.tar
echo '%{tuxedo_tar_sha256}  driver-source.tar' | sha256sum -c -
mkdir tuxedo-drivers
tar -xf driver-source.tar -C tuxedo-drivers --strip-components=1
rm driver-source.tar
cp tuxedo-drivers/LICENSE LICENSE.tuxedo-drivers

%build
# nothing to build: pure Python, kernel modules are built on the user's machine

%install
install -d %{buildroot}%{python3_sitelib}
cp -a l51cc %{buildroot}%{python3_sitelib}/
find %{buildroot}%{python3_sitelib}/l51cc -name __pycache__ -prune -exec rm -rf {} +
%py_byte_compile %{python3} %{buildroot}%{python3_sitelib}/l51cc

install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/l51cc <<'LAUNCHER'
#!/usr/bin/python3 -s
import sys

from l51cc.cli import main

sys.exit(main())
LAUNCHER
chmod 755 %{buildroot}%{_bindir}/l51cc

install -Dm755 system/l51cc-build-drivers.sh %{buildroot}%{_libexecdir}/l51cc-build-drivers
install -Dm644 system/90-l51cc.rules          %{buildroot}%{_udevrulesdir}/90-l51cc.rules
install -Dm644 system/70-l51cc-input.rules    %{buildroot}%{_udevrulesdir}/70-l51cc-input.rules
install -Dm644 system/l51cc-modules.conf      %{buildroot}%{_modulesloaddir}/l51cc.conf
install -Dm644 system/l51cc-tmpfiles.conf     %{buildroot}%{_tmpfilesdir}/l51cc.conf
install -Dm644 packaging/90-l51cc.preset      %{buildroot}%{_presetdir}/90-l51cc.preset
install -d %{buildroot}%{_unitdir}
sed 's#/usr/local/libexec#%{_libexecdir}#g' system/l51cc-drivers.service > %{buildroot}%{_unitdir}/l51cc-drivers.service

install -d %{buildroot}%{_datadir}/l51cc
cp -a tuxedo-drivers %{buildroot}%{_datadir}/l51cc/tuxedo-drivers

install -Dm644 l51cc/ui/icons/l51cc.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/l51cc.svg

install -d %{buildroot}%{_datadir}/applications %{buildroot}%{_sysconfdir}/xdg/autostart
cat > %{buildroot}%{_datadir}/applications/%{app_id}.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=L51 Control Center
Comment=Control Level51 lighting, fans and CPU power, choose per-app GPUs and monitor system resources
Exec=l51cc window
Icon=l51cc
Terminal=false
Categories=Settings;HardwareSettings;
Keywords=keyboard;rgb;fan;power;level51;clevo;huion;keydial;tablet;gpu;nvidia;graphics;monitor;cpu;memory;processes;
StartupNotify=true
DESKTOP
cat > %{buildroot}%{_sysconfdir}/xdg/autostart/l51cc-tray.desktop <<'AUTOSTART'
[Desktop Entry]
Type=Application
Name=L51 Control Center (tray)
Exec=l51cc tray
Icon=l51cc
NoDisplay=true
X-KDE-autostart-after=panel
X-GNOME-Autostart-enabled=true
AUTOSTART

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{app_id}.desktop
for t in tests/test_hotkeys.py tests/test_effects.py tests/test_core.py; do
    python3 "$t"
done

%post
%systemd_post l51cc-drivers.service
/usr/bin/udevadm control --reload >/dev/null 2>&1 || :
/usr/bin/systemd-tmpfiles --create %{_tmpfilesdir}/l51cc.conf >/dev/null 2>&1 || :
# build the kernel modules for the running kernel in the background (takes a minute or two)
/usr/bin/systemctl start --no-block l51cc-drivers.service >/dev/null 2>&1 || :

%preun
%systemd_preun l51cc-drivers.service

%postun
%systemd_postun l51cc-drivers.service
if [ $1 -eq 0 ]; then
    rm -rf /lib/modules/*/extra/l51cc
    /usr/sbin/depmod -a >/dev/null 2>&1 || :
    /usr/bin/udevadm control --reload >/dev/null 2>&1 || :
fi

%files
%license LICENSE LICENSE.tuxedo-drivers
%doc README.md CHANGELOG.md
%{_bindir}/l51cc
%{python3_sitelib}/l51cc/
%{_libexecdir}/l51cc-build-drivers
%{_datadir}/l51cc/
%{_udevrulesdir}/90-l51cc.rules
%{_udevrulesdir}/70-l51cc-input.rules
%{_modulesloaddir}/l51cc.conf
%{_tmpfilesdir}/l51cc.conf
%{_unitdir}/l51cc-drivers.service
%{_presetdir}/90-l51cc.preset
%{_datadir}/applications/%{app_id}.desktop
%{_sysconfdir}/xdg/autostart/l51cc-tray.desktop
%{_datadir}/icons/hicolor/scalable/apps/l51cc.svg

%changelog
* Mon Dec 28 2026 manaphassan - 0.5.0-1
- Add per-app GPU selection, GPU activity and full and compact system monitors
- Add device health reporting, Creative mode, command palette and local settings recovery
- Require GTK 4.18 and libadwaita 1.7 and verify pinned driver sources

* Sun Dec 06 2026 manaphassan - 0.4.0-1
- Metro design language: flat tiles, accent borders, organised sidebar, desktop-wide layout
- Git workspace dashboard with Metro card grid, breadcrumb nav, markdown README viewer
- Obsidian-style knowledge graph with force simulation, gravity, glow and community filtering
- Interactive sparklines with gridlines and value labels
- Hotkey service: added udev uaccess rules for input devices

* Fri Dec 04 2026 manaphassan - 0.3.0-1
- Scenes, Boost, game auto-switch, fan curves, health page, key glow, music effects and Fn hotkeys
- Automatic driver rebuild after kernel updates (l51cc-drivers.service)
- Huion Keydial mini K20: Huion page with a drawn device, per-key bindings, filtered dial presets, Health checks
