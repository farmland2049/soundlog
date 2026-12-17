"""Create a user-selected macOS reminder using the system application."""
from datetime import datetime
import hashlib
import subprocess
import threading

_lock = threading.Lock()
_SCRIPT = '''
on run argv
 set labelText to item 1 of argv
 set marker to item 2 of argv
 set stamp to current date
 set day of stamp to 1
 set year of stamp to (item 3 of argv as integer)
 set month of stamp to (item 4 of argv as integer)
 set day of stamp to (item 5 of argv as integer)
 set time of stamp to ((item 6 of argv as integer) * 3600 + (item 7 of argv as integer) * 60)
 tell application "Reminders"
  set targetList to default list
  if not (exists (first reminder of targetList whose body is marker)) then
   make new reminder at end of targetList with properties {name:labelText, body:marker, remind me date:stamp}
  end if
 end tell
end run
'''


def create(title, when):
    if not isinstance(title,str) or not 0 < len(title.strip()) <= 500:
        raise ValueError('提醒标题无效')
    stamp = datetime.strptime(when, '%Y-%m-%dT%H:%M')
    if stamp <= datetime.now():
        raise ValueError('请选择未来的提醒时间')
    token = hashlib.sha256((title+'\n'+when).encode()).hexdigest()[:16]
    args = [title, 'Soundlog '+token, *(str(n) for n in (stamp.year,stamp.month,stamp.day,stamp.hour,stamp.minute))]
    with _lock:
        try:
            subprocess.run(['/usr/bin/osascript','-',*args], input=_SCRIPT, text=True,
                           capture_output=True, check=True, timeout=45)
        except (OSError,subprocess.SubprocessError) as error:
            raise ValueError('系统提醒事项未返回成功，请检查 macOS 自动化权限后重试。') from error
    return {'created': True}
