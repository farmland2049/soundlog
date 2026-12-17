"""Build both local workspace launchers with installed macOS tools."""
import argparse
import plistlib
from pathlib import Path
import subprocess


def build(home, name, executable, identifier, role):
    bundle = home / (name + '.app')
    contents = bundle / 'Contents'
    mac = contents / 'MacOS'
    resources = contents / 'Resources'
    icon_name = 'FarmOneDay' if identifier == 'local.farmoneday.desktop' else 'Soundlog'
    mac.mkdir(parents=True, exist_ok=True)
    resources.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        'xcrun', 'swiftc', str(home / 'Soundlog.swift'), '-o', str(mac / executable),
        '-framework', 'Cocoa', '-framework', 'WebKit',
    ], check=True)
    with (contents / 'Info.plist').open('wb') as file:
        plistlib.dump(dict(
            CFBundleExecutable=executable, CFBundleIdentifier=identifier,
            CFBundleName=name, CFBundleDisplayName=name, SoundlogWorkspaceRole=role,
            CFBundlePackageType='APPL', CFBundleShortVersionString='1.0', CFBundleVersion='1',
            CFBundleIconFile=icon_name, NSHighResolutionCapable=True,
            NSAppleEventsUsageDescription='用于预览和补写你明确选定的工作日历。',
        ), file)
    iconset = resources / (icon_name + '.iconset')
    iconset.mkdir(exist_ok=True)
    source = resources / 'icon.png'
    if identifier == 'local.farmoneday.desktop':
        subprocess.run([str(mac / executable), '--package-icon',
                        str(home / 'FarmOneDay-icon.jpeg'), str(source)], check=True)
    else:
        subprocess.run([str(mac / executable), '--icon', str(source)], check=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            label = f'icon_{size}x{size}' + ('@2x' if scale == 2 else '')
            subprocess.run([
                'sips', '-z', str(size * scale), str(size * scale), str(source),
                '--out', str(iconset / (label + '.png')),
            ], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o', str(resources / (icon_name + '.icns'))], check=True)
    subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(bundle)], check=True)
    print(bundle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--legacy', action='store_true', help='rebuild the original Soundlog compatibility launcher')
    mode.add_argument('--front', action='store_true', help='build only Farm One Day')
    mode.add_argument('--debug', action='store_true', help='build only the diagnostics launcher')
    args = parser.parse_args()
    home = Path(__file__).resolve().parent
    if args.legacy:
        build(home, 'Soundlog', 'Soundlog', 'local.soundlog.desktop', 'front')
        return
    if not args.debug:
        build(home, 'Farm One Day', 'FarmOneDay', 'local.farmoneday.desktop', 'front')
    if not args.front:
        build(home, 'Soundlog 调试后台', 'SoundlogDebug', 'local.soundlog.debug', 'debug')


if __name__ == '__main__':
    main()
