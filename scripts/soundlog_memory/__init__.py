"""Local, auditable soundlog memory. Standard library only."""

# Retain existing import names for clients of the combined installation.
# A standalone recorder has no dependency on the workbench package.
from pathlib import Path as _Path
import sys as _sys
_host = getattr(_sys.modules.get('fod_runtime'), 'FOD', _Path(__file__).resolve().parents[3] / 'FOD')
_extension = _host / 'scripts/fod_core'
if _extension.is_dir():
    __path__.append(str(_extension))
