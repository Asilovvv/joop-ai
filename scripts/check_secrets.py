"""Did a key, a token or a password get committed? Run by .github/workflows/security.yml.

detect-secrets reads every tracked file; a string that looks like a secret and is not recorded in .secrets.baseline
fails the check. A recorded one is known by its file and its hash, so lines above it may come and go.

    pip install detect-secrets==1.5.0
    python scripts/check_secrets.py            check
    python scripts/check_secrets.py --update   record what is there now (after reading each new line yourself)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".secrets.baseline"
# Tests log in with made-up passwords, and the Flutter project files carry generated ids: neither is read.
SKIPPED = r"^(tests/|mobile/test/|mobile/ios/|mobile/\.metadata$|mobile/pubspec\.lock$|docs/screenshots/|\.secrets\.baseline$)"


def found() -> dict[str, list[dict]]:
    out = subprocess.run([sys.executable, "-m", "detect_secrets", "scan", "--exclude-files", SKIPPED], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)["results"]


def known() -> set[tuple[str, str]]:
    if not BASELINE.exists():
        return set()
    return {(name, s["hashed_secret"]) for name, items in json.loads(BASELINE.read_text())["results"].items() for s in items}


def main(argv: list[str]) -> int:
    results = found()
    if "--update" in argv:
        BASELINE.write_text(json.dumps({"results": {name: [{"type": s["type"], "hashed_secret": s["hashed_secret"]}
                                                           for s in items] for name, items in sorted(results.items())}},
                                       indent=2, ensure_ascii=False) + "\n")
        print(f"{BASELINE.name}: {sum(len(v) for v in results.values())} recorded")
        return 0
    new = [(name, s["line_number"], s["type"]) for name, items in sorted(results.items()) for s in items
           if (name, s["hashed_secret"]) not in known()]
    for name, line, kind in new:
        print(f"{name}:{line}: looks like a secret ({kind})")
    if new:
        print("Take the secret out of the file (and revoke it if it was real). If it only looks like one, record it: "
              "python scripts/check_secrets.py --update")
    return 1 if new else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
