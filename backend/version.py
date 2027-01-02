"""从源码提交对应的发布标签读取版本。"""

import logging
import os
import re
import subprocess
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT = "0.0.0.dev0"


def tagged_version(source_dir, revision="HEAD"):
    try:
        tags = subprocess.run(
            ["git", "for-each-ref", "--points-at", revision, "--sort=-version:refname",
             "--format=%(refname)", "refs/mam/tags", "refs/tags"],
            cwd=source_dir, capture_output=True, text=True, timeout=5, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        logging.getLogger(__name__).warning(
            "读取提交 %s 的版本标签失败: %s %s", revision, exc, getattr(exc, "stderr", "")
        )
        return None
    # 优先采用更新检查同步的远程标签，普通克隆可直接使用本地标签。
    for prefix in ("refs/mam/tags/v", "refs/tags/v"):
        for ref in tags.splitlines():
            if ref.startswith(prefix) and re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", ref[len(prefix):]):
                return ref[len(prefix):]
    return None


@lru_cache(maxsize=1)
def current_version():
    source = Path(os.environ.get("MAM_SOURCE_DIR") or ROOT)
    if (source / ".git").exists():
        return tagged_version(source) or DEVELOPMENT
    if (ROOT / "pyproject.toml").exists():
        return DEVELOPMENT
    try:
        return version("my-anime-manager")
    except PackageNotFoundError:
        return DEVELOPMENT


__version__ = current_version()
