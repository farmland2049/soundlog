"""Rehearse release checks against an isolated CLI build and synthetic libraries."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent/name) for name in ('FOD四期', 'FOD三期')]
import native
import rollback
import verify_cli

ROOT = native.ROOT


def check_bundles(work):
    source = ROOT/'界面/应用'
    for name in ('build_app.py', 'Soundlog.swift', 'FarmOneDay-icon.jpeg'):
        shutil.copyfile(source/name, work/name)
    subprocess.run([sys.executable, '-B', work/'build_app.py'], check=True, timeout=120)
    apps = sorted(work.glob('*.app'))
    if {app.name for app in apps} != {'Farm One Day.app', 'Soundlog 调试后台.app'}:
        raise RuntimeError('启动器构建产物不齐全')
    for app in apps:
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app],
                       check=True, timeout=30)
    return [app.name for app in apps]


def main():
    if not __debug__:
        raise RuntimeError('Assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--receipt', action='store_true', help='写入本轮隔离验收回执')
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    production = (ROOT/'.build/release/SoundlogCLI').resolve()
    if binary == production or (production.exists() and binary.samefile(production)):
        parser.error('请提供独立构建目录的 CLI')
    digest = verify_cli.sha(binary)
    with tempfile.TemporaryDirectory(prefix='fod-release-check-') as tmp:
        work = Path(tmp).resolve()
        cli, packages, recovery = [work/name for name in ('cli', 'packages', 'rollback')]
        for folder in (cli, packages, recovery):
            folder.mkdir()
        verify_cli.check(binary, cli)
        apps = check_bundles(packages)
        cold_start = native.run(binary)
        results = {}
        for module in rollback.TOOLS:
            module_dir = recovery/module
            module_dir.mkdir()
            results[module] = rollback.check(module, module_dir)
        results['sqlite'] = rollback.database_drill(recovery)
    if verify_cli.sha(binary) != digest:
        raise RuntimeError('验证期间 CLI 产物已变化')
    result = dict(completedAt=datetime.now(timezone.utc).isoformat(), syntheticOnly=True,
                  cli=dict(gzipResume=True, repeatedRestore=True, symlinkRejected=True,
                           binarySHA256=digest, productionPath=False),
                  signatureVerifiedApps=apps, coldStart=cold_start, rollback=results)
    if args.receipt:
        native.write_json(HERE/'隔离上线验证.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
