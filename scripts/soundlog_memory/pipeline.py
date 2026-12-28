"""Local recording ingestion, analysis and date-indexed archive."""
import fcntl
import json
import os
import re
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from .store import write_json
from . import audio_archive, basic_memory_daily

AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.flac'}


class AudioPipeline:
    def __init__(self, root, notes=None, *, read_only=False):
        from fod_storage import sound_root
        self.code = Path(root).resolve()
        self.root = sound_root(self.code)
        self.home = self.root / '记忆库/运行/自动管线'
        self.products = self.root / '产出/功能提炼'
        self.scenes = self.root / '产出/大模型分析素材/每日场景-v2'
        self.delivery = self.root / '产出/自动交付'
        self.explicit_notes = notes or os.environ.get('SOUNDLOG_BASIC_MEMORY_NOTES')
        self.default_memory = basic_memory_daily.memory_root(self.code)
        self.notes = basic_memory_daily.notes_root(self.code, notes)
        self.audio_archive = self.root / '产出/每日录音归档'
        if not read_only:
            self.home.mkdir(parents=True, exist_ok=True)

    def check_location(self, *, require_memory=True):
        from fod_storage import sound_root, MEMORY, selected
        if sound_root(self.code) != self.root:
            raise ValueError('数据位置已切换，请重启工作台')
        if not require_memory or self.notes is None:
            return
        if not self.notes.is_dir():
            raise ValueError('记忆目录已断开，请检查储存位置')
        if self.code == Path(__file__).resolve().parents[2] and not self.explicit_notes:
            if selected(MEMORY, self.default_memory) != self.notes.parent:
                raise ValueError('记忆目录已变化，请重启工作台')

    @contextmanager
    def lock(self, *, require_memory=True):
        self.check_location(require_memory=require_memory)
        with (self.home / 'pipeline.lock').open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('另一个管线操作正在进行')
            yield

    def state(self):
        path = self.home / 'state.json'
        return json.loads(path.read_text()) if path.exists() else {'schemaVersion': 1, 'state': 'idle', 'dayHashes': {}}

    def save(self, state):
        write_json(self.home / 'state.json', state)
        return state

    def inventory(self):
        inbox = self.root / '录音/待处理'
        return sorted(p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in AUDIO) if inbox.exists() else []

    def audio_state(self):
        path = self.home / 'audio-state.json'
        return json.loads(path.read_text()) if path.exists() else {'state': 'idle'}

    def archive_audio(self):
        from . import cleanup
        before = cleanup.reconcile_pruned_window_records(self.audio_archive)
        archive = audio_archive.publish(self.root / '产出/运行历史', self.root / '录音/已归档',
                                        self.audio_archive)
        archive['recordedWindowHashes'] = before['recordedCount']
        if self.notes is None:
            from fod_storage import settings, MEMORY
            if self.default_memory is None or settings(MEMORY).exists():
                archive['memoryUnavailable'] = True
        else:
            try:
                self.check_location()
            except (OSError, ValueError, KeyError):
                self.check_location(require_memory=False)
                archive['memoryUnavailable'] = True
            else:
                archive['basicMemoryUpdatedDates'] = basic_memory_daily.sync_sources(
                    self.notes, self.audio_archive, archive['days'])
        archive['prunedSoundWindows'] = cleanup.prune_sound_event_windows(self.root / '产出/运行历史')
        archive['prunedSnapshots'] = cleanup.prune_unreferenced_snapshots(
            self.scenes, [self.delivery, self.home]
        )
        return archive

    def start(self):
        """Process audio and verify its date index independently of semantic jobs."""
        with self.lock(require_memory=False):
            files = self.inventory()
            if any(p.is_symlink() or not re.fullmatch(r'\d{14}', p.stem) for p in files):
                raise ValueError('待处理文件含符号链接或非14位时间戳名称，请检查')
            names = [path.name for path in files]
            if any(time.time() - path.stat().st_mtime < 60 for path in files):
                return {'state': 'waiting_for_stable_files', 'complete': False, 'remainingAudioFiles': names}
            state_path = self.home / 'audio-state.json'
            write_json(state_path, {'state': 'processing_audio'})
            try:
                audio_failed = False
                if files:
                    if not any(os.access(self.code / path, os.X_OK) for path in
                               ('.build/release/SoundlogCLI', '.build/debug/SoundlogCLI')):
                        raise ValueError('现有音频执行程序不可用')
                    with (self.home / 'audio.log').open('a') as log:
                        result = subprocess.run(['bash', 'scripts/process-inbox.sh', '--defer-day-archive'],
                                                cwd=self.code, stdout=log, stderr=log)
                    audio_failed = result.returncode != 0
                write_json(state_path, {'state': 'archiving_audio'})
                archive = self.archive_audio()
                if audio_failed:
                    raise ValueError('部分录音处理失败，详见 audio.log；已成功的录音已按天归档')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                write_json(state_path, {'state': 'audio_failed', 'error': str(exc)})
                raise
            remaining = [path.name for path in self.inventory()]
            result = {'state': 'idle', 'complete': not remaining, 'checkedAudioFiles': names,
                      'remainingAudioFiles': remaining, 'updatedDates': archive['updatedDates'],
                      'basicMemoryUpdatedDates': archive.get('basicMemoryUpdatedDates', []),
                      'basicMemorySources': str(self.notes / 'soundlog/sources') if self.notes else None,
                      'archiveIndex': str(self.audio_archive / 'latest.json') if archive['days'] else None}
            if archive.get('memoryUnavailable'):
                result['memoryUnavailable'] = True
                result['basicMemorySources'] = None
            write_json(state_path, result)
            return result


def __getattr__(name):
    # Older clients import the integrated pipeline here. Audio ingestion never needs it.
    if name == 'Pipeline':
        from importlib.util import find_spec
        if find_spec('soundlog_memory.published_pipeline') is None:
            return AudioPipeline
        from .published_pipeline import Pipeline
        return Pipeline
    raise AttributeError(name)
