"""로컬에서 만든 sdist로 설치해 볼 formula 사본을 만든다.

    python packaging/local_formula.py <sdist 경로> --out <폴더>

sdist의 sha256을 계산해 `url`을 `file://` 주소로, `sha256`을 그 값으로 바꾼 사본을
`<폴더>/telescope-cli.rb`에 쓴다. `packaging/telescope-cli.rb`는 고치지 않는다.
표준 라이브러리만 쓰고 네트워크를 쓰지 않는다.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

FORMULA = Path(__file__).resolve().parent / "telescope-cli.rb"
URL_RE = re.compile(r'^(\s*)url\s+"[^"]*"', re.MULTILINE)
SHA_RE = re.compile(r'^(\s*)sha256\s+"[^"]*"', re.MULTILINE)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def render(formula_text: str, sdist: Path) -> str:
    url = sdist.resolve().as_uri()
    digest = sha256_of(sdist)
    text, n_url = URL_RE.subn(lambda m: f'{m.group(1)}url "{url}"', formula_text, count=1)
    text, n_sha = SHA_RE.subn(lambda m: f'{m.group(1)}sha256 "{digest}"', text, count=1)
    if n_url != 1 or n_sha != 1:
        raise ValueError("formula에서 url 또는 sha256 줄을 찾지 못했다")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="로컬 sdist의 file:// 주소와 sha256을 채운 formula 사본을 만든다")
    ap.add_argument("sdist", type=Path, help="sdist 파일(.tar.gz)")
    ap.add_argument("--out", type=Path, required=True, help="사본을 쓸 폴더")
    ap.add_argument("--formula", type=Path, default=FORMULA, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if not args.sdist.is_file():
        print(f"오류: 배포 파일이 없다: {args.sdist}", file=sys.stderr)
        return 1
    out_dir: Path = args.out
    out_path = out_dir / args.formula.name
    if out_path.resolve() == args.formula.resolve():
        print("오류: 원래 formula 자리에 쓸 수 없다. 다른 폴더를 준다", file=sys.stderr)
        return 1
    text = render(args.formula.read_text(encoding="utf-8"), args.sdist)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    print(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
