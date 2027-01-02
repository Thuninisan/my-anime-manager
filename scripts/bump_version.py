"""指定下次发布的主次版本，或在 GitHub Actions 中发布当前提交。"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINE = ROOT / "VERSION_LINE"
NUMBER = r"(?:0|[1-9][0-9]*)"


def parse_line(value):
    if not re.fullmatch(fr"{NUMBER}\.{NUMBER}", value):
        raise SystemExit("请指定主次版本，例如 1.1 或 2.0")
    return tuple(map(int, value.split(".")))


def next_version(line, tags, sha):
    existing = [v for v, target in tags.items() if target == sha]
    if existing:
        return max(existing)
    latest = max(tags, default=None)
    if latest and line < latest[:2]:
        raise SystemExit(f"拒绝回退版本，远程最新版本为 {latest}")
    patch = latest[2] + 1 if latest and latest[:2] == line else 0
    return (*line, patch)


def remote_tags():
    output = subprocess.check_output(
        ["git", "ls-remote", "--tags", "origin", "v*"], cwd=ROOT, text=True
    )
    tags = {}
    for row in output.splitlines():
        sha, ref = row.split()
        # 附注标签优先使用解引用后的提交。
        name = ref.removeprefix("refs/tags/v").removesuffix("^{}")
        if re.fullmatch(fr"{NUMBER}\.{NUMBER}\.{NUMBER}", name):
            key = tuple(map(int, name.split(".")))
            if ref.endswith("^{}") or key not in tags:
                tags[key] = sha
    return tags


def publish(sha):
    line = parse_line(LINE.read_text().strip())
    for _ in range(10):
        tags = remote_tags()
        release = next_version(line, tags, sha)
        value = ".".join(map(str, release))
        if release not in tags:
            # 并发推送抢占同一编号时，重新读取远端后再计算，绝不覆盖标签。
            result = subprocess.run(
                ["git", "push", "origin", f"{sha}:refs/tags/v{value}"], cwd=ROOT
            )
            if result.returncode:
                if release not in remote_tags():
                    result.check_returncode()
                continue
        print(f"version={value}")
        return
    raise SystemExit("连续发生版本标签冲突，发布失败")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--publish":
        publish(sys.argv[2])
    elif len(sys.argv) == 2:
        if parse_line(sys.argv[1]) < parse_line(LINE.read_text().strip()):
            raise SystemExit("不能降低主次版本")
        LINE.write_text(sys.argv[1] + "\n")
    else:
        raise SystemExit("用法: python scripts/bump_version.py X.Y")
