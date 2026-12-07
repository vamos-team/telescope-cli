"""손으로 짓는 최소 PDF. 내용은 지어낸 글이다. `tests/fixtures/pdf/`의 파일은 이 함수로 만들었다.

    .venv/bin/python -m tests.pdfmake    # 고정 자료를 다시 쓴다
"""

from __future__ import annotations

import io
from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "pdf"


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build(pages: list[list[str]], *, title: str | None = None, created: str | None = None,
          drawing_only: bool = False) -> bytes:
    """쪽마다 줄의 목록. `drawing_only`면 글자 없이 선만 그린 쪽을 만든다(글자 층 없음)."""
    objs: list[bytes] = []
    n_pages = len(pages)
    # 1 catalog, 2 pages, 3 font, 4.. page/content 짝, 마지막 info
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        if drawing_only:
            stream = b"0.5 w 72 700 m 300 700 l S 72 650 m 300 650 l S"
        else:
            parts = ["BT /F1 12 Tf 14 TL 72 720 Td"]
            for j, line in enumerate(lines):
                parts.append(f"({_esc(line)}) Tj" if j == 0 else f"T* ({_esc(line)}) Tj")
            parts.append("ET")
            stream = " ".join(parts).encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    info = []
    if title:
        info.append(f"/Title ({_esc(title)})")
    if created:
        info.append(f"/CreationDate (D:{created}000000Z)")
    objs.append(f"<< {' '.join(info)} >>".encode())
    info_no = len(objs)

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for k, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{k} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {info_no} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def encrypted(data: bytes, password: str = "fixture-pw") -> bytes:
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    w.encrypt(user_password=password, owner_password=password, algorithm="RC4-128")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


TEXT_PAGES = [
    ["Revenue for the period was 1,200 units. It rose from the prior period.",
     "The board approved the plan."],
    ["Segment B reported 340 units in the quarter. Margin held steady."],
]


def write_fixtures() -> None:
    FIX.mkdir(parents=True, exist_ok=True)
    text = build(TEXT_PAGES, title="Sample Quarterly Note", created="20260105")
    (FIX / "text_layer.pdf").write_bytes(text)
    # 스캔한 쪽처럼 글자가 거의 없다(쪽 번호 표기만). 쪽당 평균 글자 수가 기준보다 적다
    (FIX / "no_text_layer.pdf").write_bytes(build([["Page 1."], ["Page 2."]], title="Scanned Sample",
                                                  created="20260105"))
    (FIX / "encrypted.pdf").write_bytes(encrypted(text))


if __name__ == "__main__":
    write_fixtures()
