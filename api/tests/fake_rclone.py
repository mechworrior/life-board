"""Stands in for the rclone binary in test_backup.py: the same commands, on a folder.

The folder FAKE_S3 is the store, one subfolder per bucket. Exit codes and wording follow rclone:
3 for a missing bucket or folder. It records each call, so a test can look for leaked secrets.
FAKE_TRUNCATE cuts every upload short, FAKE_TRUNCATE_PHOTOS only those into photos/; --immutable
refuses to replace an object.
"""

import json
import os
import shutil
import sys
from pathlib import Path

STORE = Path(os.environ["FAKE_S3"])
SECRET = "right-secret-key"


def fail(code: int, message: str) -> None:
    print(f"2026/12/20 18:00:00 ERROR : {message}", file=sys.stderr)
    sys.exit(code)


def stored(remote: str) -> Path:
    name, _, path = remote.partition(":")
    assert name == "backup", remote
    bucket = path.split("/")[0]
    if not (STORE / bucket).is_dir():
        fail(3, f"S3 bucket {bucket}: error listing: directory not found")
    return STORE / path


def main() -> None:
    argv = sys.argv[1:]
    env = {k: v for k, v in os.environ.items() if k.startswith("RCLONE_")}
    with (STORE / "calls.jsonl").open("a", encoding="utf-8") as calls:
        calls.write(json.dumps({"argv": argv, "env": env}) + "\n")
    secret = env.get("RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY")
    if secret != SECRET and env.get("RCLONE_CONFIG_BACKUP_ENV_AUTH") != "true":
        fail(1, f"SignatureDoesNotMatch: 403 for secret {secret}")  # a leaky tool, on purpose
    if argv[0] in os.environ.get("FAKE_FAIL", "").split(","):
        fail(1, f"{argv[0]} refused: AccessDenied")
    match argv[0]:
        case "lsf":
            folder = stored(argv[1])
            if folder.is_dir():
                print("\n".join(p.name for p in folder.iterdir() if p.is_file()))
        case "copyto":
            source, target = argv[1:3]
            if source.startswith("backup:"):
                if not stored(source).is_file():
                    fail(3, "directory not found")
                shutil.copyfile(stored(source), target)
            else:
                if "--immutable" in argv and stored(target).exists():
                    fail(1, f"{target}: source and destination modification times differ")
                stored(target).parent.mkdir(parents=True, exist_ok=True)
                data = Path(source).read_bytes()
                if os.environ.get("FAKE_TRUNCATE") or (
                    os.environ.get("FAKE_TRUNCATE_PHOTOS") and "/photos/" in target
                ):
                    data = data[:-4096]
                stored(target).write_bytes(data)
        case "deletefile":
            stored(argv[1]).unlink()
        case other:
            fail(2, f"unknown command {other}")


main()
