"""安全创建视频硬链接。"""

import os
from pathlib import Path

from .versions import PENDING, check_siblings


def install_hardlink(source: Path, dest: Path) -> None:
    """允许恢复同一硬链接，禁止覆盖下载期间出现的其他版本。"""
    if dest.exists() and dest.samefile(source):
        return
    if not dest.name.endswith(PENDING):
        check_siblings(dest, set())
    os.link(source, dest)
