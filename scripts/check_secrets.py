"""Did a key, a token or a password get committed? Run by .github/workflows/security.yml.

Two readings; a find that is not recorded in .secrets.baseline fails the check. A recorded one is known by its file
and its hash, so lines above it may come and go.

- detect-secrets reads the tracked files outside the tests: anything that looks like a secret, a password in a
  setting included. The tests are skipped there: they log in with made-up passwords on every other line.
- SHAPES are looked for in every file, the tests and the other skipped folders too: a key of a service this project
  talks to has a shape of its own, and a real one must not be committed wherever it is pasted. This reading needs
  nothing installed, so tests/test_security_checks.py runs it with the ordinary tests as well.

    pip install detect-secrets==1.5.0
    python scripts/check_secrets.py            check
    python scripts/check_secrets.py --update   record what is there now (after reading each new line yourself)
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".secrets.baseline"
# Tests log in with made-up passwords, and the Flutter project files carry generated ids: neither is read.
SKIPPED = r"^(tests/|mobile/test/|mobile/ios/|mobile/\.metadata$|mobile/pubspec\.lock$|docs/screenshots/|\.secrets\.baseline$)"


# Keys of the services this project talks to, by their shape (the providers' own prefixes and lengths).
SHAPES = {
    "Anthropic API key": r"sk-ant-[A-Za-z0-9_-]{20,}",
    "OpenAI-style API key": r"(?<![A-Za-z0-9_-])sk-(?!ant-)(?:proj-)?[A-Za-z0-9_-]{32,}",
    "Google API key": r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}",
    # alone, or in a Bot API address: https://api.telegram.org/bot<token>/getMe
    "Telegram bot token": r"(?:(?<=bot)|(?<![0-9A-Za-z_-]))\d{8,10}:[A-Za-z0-9_-]{35}(?![0-9A-Za-z_-])",
    "Meta access token": r"(?<![A-Za-z0-9])EAA[A-Za-z0-9]{60,}",
    "Instagram access token": r"(?<![A-Za-z0-9])IG(?:AA|QV|QW)[A-Za-z0-9_-]{60,}",  # Instagram Login (joop/ig_login.py)
    "GitHub token": r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})",
    "Render API key": r"(?<![A-Za-z0-9_])rnd_[A-Za-z0-9]{28,}",
    "Private key": r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----",  # RSA, EC, OPENSSH, ENCRYPTED, PGP … BLOCK
}


def shapes_in(text: str) -> list[tuple[int, str, str]]:
    """(line, kind, the string) for every key shape in the text; a line with percent-escapes is read decoded too
    (…/bot<id>%3A<secret>/getMe in a logged or pasted address)."""
    found = {(text.count("\n", 0, m.start()) + 1, kind, m.group(0))
             for kind, pattern in SHAPES.items() for m in re.finditer(pattern, text)}
    if "%" in text:
        for number, line in enumerate(text.split("\n"), 1):
            plain = unquote(line) if "%" in line else line
            if plain != line:
                found |= {(number, kind, m.group(0)) for kind, pattern in SHAPES.items() for m in re.finditer(pattern, plain)}
    return sorted(found)


def text_of(data: bytes) -> str | None:
    """A file's text, or None for a binary file. A key is ASCII, so a text in another 8-bit encoding (a Windows-1251
    export from 1C or Excel) still shows it read as UTF-8; UTF-16 (Excel's «Юникод-текст», PowerShell's `>`) has a
    zero byte in every ASCII letter and is decoded as such, with its byte-order mark or without one."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    head = data[:8192]
    if b"\0" not in head:
        return data.decode("utf-8", errors="replace")
    even, odd = head[0::2], head[1::2]
    if len(head) >= 4 and _high_bytes(odd) and even.count(0) < 0.1 * len(even):
        return data.decode("utf-16-le", errors="replace")
    if len(head) >= 4 and _high_bytes(even) and odd.count(0) < 0.1 * len(odd):
        return data.decode("utf-16-be", errors="replace")
    return None  # a picture, an archive: no line to read


def _high_bytes(half: bytes) -> bool:
    """The high bytes of UTF-16 text: a letter's script is one or two values (0 for Latin, digits and spaces; 4 for
    Cyrillic), so a Russian text without a byte-order mark has few zeros here but almost nothing else. A picture or
    an archive spreads over every value."""
    counts = sorted((half.count(v) for v in set(half)), reverse=True)
    return 0 in half and sum(counts[:2]) > 0.9 * len(half)


def files() -> list[str]:
    """Every file of the repository: the tracked ones, and new ones not yet added (so a key is caught before a commit)."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return sorted(name for name in out.split("\0") if name and name != BASELINE.name)


def found_shapes(names: list[str] | None = None) -> dict[str, list[dict]]:
    """Key shapes in every file, in detect-secrets' own form. A file that is not text has no line to read."""
    results: dict[str, list[dict]] = {}
    for name in files() if names is None else names:
        try:
            text = text_of((ROOT / name).read_bytes())
        except OSError:
            continue
        if text is None:
            continue
        for line, kind, secret in shapes_in(text):
            # SHA-1 because detect-secrets records its finds that way: one baseline for both readings. Not a signature.
            fingerprint = hashlib.sha1(secret.encode(), usedforsecurity=False).hexdigest()
            results.setdefault(name, []).append({"type": kind, "line_number": line, "hashed_secret": fingerprint})
    return results


def found() -> dict[str, list[dict]]:
    out = subprocess.run([sys.executable, "-m", "detect_secrets", "scan", "--exclude-files", SKIPPED], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    results = json.loads(out)["results"]
    for name, items in found_shapes().items():  # the same string found by both readings is reported once
        seen = {s["hashed_secret"] for s in results.get(name, [])}
        results.setdefault(name, []).extend(s for s in items if s["hashed_secret"] not in seen)
    return results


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
