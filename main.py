"""Sandbox entrypoint: copy PREDICTED.json to /output, mode 0644.

The output directory is grader-owned: never chmod it, only the file.
"""
import os
import shutil
from pathlib import Path


def main() -> int:
    src = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot")) / "PREDICTED.json"
    out = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out.mkdir(parents=True, exist_ok=True)
    dst = out / "PREDICTED.json"
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
