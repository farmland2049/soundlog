"""Exercise the built Swift CLI on a synthetic WAV. No live project paths are used."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

SCRIPTS = Path(__file__).resolve().parents[2]/'scripts'
sys.path.insert(0, str(SCRIPTS))
from fod_storage import sha
from soundlog_memory.store import write_json
from soundlog_memory.windows import compress, NAME


def check(binary, root):
    wav = root/'20261201235950.wav'
    with wave.open(str(wav),'wb') as f:
        f.setparams((1,2,16000,0,'NONE','NONE'))
        f.writeframes(bytes(2*16000*20))
    run = root/'runs/one'
    def process():
        subprocess.run([binary,'process','--input',wav,'--output-dir',run.parent,
                        '--run-dir',run,'--param','engines=mock'],env=dict(HOME=str(root),
                        PATH='/usr/bin:/bin'),cwd=root,check=True,timeout=90)
        path, = run.rglob('run-manifest.json')
        return path.parent, json.loads(path.read_text())
    folder, before = process()
    raw = folder/NAME
    compress(raw)
    raw.rename(root/'held')
    inspect = [sys.executable, '-B', SCRIPTS/'soundlog_windows.py', '--runs', run.parent]
    quick = json.loads(subprocess.check_output(inspect, cwd=root, timeout=30))
    assert quick['gzipOnlyFiles'] == 1 and quick['originalBytes'] is None and quick['verified'] == 0
    full = json.loads(subprocess.check_output(inspect + ['--verify'], cwd=root, timeout=30))
    assert full['verified'] == 1 and full['originalBytes'] == (root/'held').stat().st_size
    _, after = process()
    assert not raw.exists()
    assert after['modules']['soundEvents']['execution']=='reuse'
    assert after['modules']['runManifest']['state']=='completed'
    assert before['artifacts']['sound-event-windows'] == after['artifacts']['sound-event-windows']
    key = 'sound-event-window-samples'
    assert before['samples'][key] == after['samples'][key]
    assert after['modules']['soundEvents']['state']=='completed'
    print('Swift CLI resumed with gzip only. Original hash and window samples matched.')
    command = [sys.executable, '-B', SCRIPTS/'soundlog_windows.py', '--runs', run.parent,
               '--date', '2026-12-01', '--restore']
    for expected in (1, 0):
        stats = json.loads(subprocess.check_output(command, cwd=root, timeout=30))
        assert stats['restored'] == expected and stats['verified'] == 1 - expected
        assert raw.read_bytes() == (root/'held').read_bytes()
        assert raw.with_name(NAME+'.gz').is_file()
    _, paired = process()
    assert paired['modules']['soundEvents']['execution'] == 'reuse'
    assert before['artifacts']['sound-event-windows'] == paired['artifacts']['sound-event-windows']
    print('Restoration, duplicate check and reuse with both formats passed.')
    raw.rename(root/'paired')
    raw.symlink_to(root/'paired')
    try:
        process()
    except subprocess.CalledProcessError:
        assert raw.is_symlink() and (root/'paired').read_bytes() == (root/'held').read_bytes()
    else:
        raise AssertionError('CLI accepted a symlink')
    print('CLI stopped before replacing or following a raw link.')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    parser = argparse.ArgumentParser()
    parser.add_argument('binary', type=Path)
    parser.add_argument('--receipt', action='store_true', help='保存本次命令行验证回执')
    args = parser.parse_args()
    binary = args.binary.resolve()
    digest = sha(binary)
    with tempfile.TemporaryDirectory() as tmp:
        check(binary, Path(tmp).resolve())
    assert sha(binary) == digest
    if args.receipt:
        write_json(Path(__file__).with_name('命令行验证.json'), dict(
            completedAt=datetime.now(timezone.utc).isoformat(), binarySHA256=digest,
            productionPath=binary == (SCRIPTS.parent/'.build/release/SoundlogCLI').resolve(),
            engines='mock', gzipResume=True, samplesIdentical=True, originalHashMatched=True,
            repeatedRestore=True, pairedResume=True, symlinkRejected=True))
