"""剧本文件上传与目录加载 API 回归测试。"""

from __future__ import annotations

import io

import pytest
from docx import Document
from fastapi.testclient import TestClient

from penshot.adapters.rest.application import create_app


def _client() -> TestClient:
    return TestClient(create_app(task_factory=object()))


def _docx_bytes() -> bytes:
    document = Document()
    document.add_paragraph("第一场 教室")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "李明"
    table.cell(0, 1).text = "你来晚了。"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _pdf_bytes(text: str = "Scene 1: Hello") -> bytes:
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        (
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode()
    )
    return bytes(output)


@pytest.mark.parametrize(
    ("filename", "content", "expected_format"),
    [
        ("script.txt", "第一场 教室\n李明：你来晚了。".encode(), "txt"),
        (
            "script.md",
            "\ufeff# 第一场\r\n\r\n李明：你来晚了。".encode("utf-8"),
            "md",
        ),
    ],
)
def test_upload_text_and_markdown_script(filename, content, expected_format):
    response = _client().post(
        "/api/v1/scripts/upload",
        files={"file": (filename, content, "application/octet-stream")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == filename
    assert body["format"] == expected_format
    assert "李明：你来晚了。" in body["content"]
    assert "\ufeff" not in body["content"]
    assert "\r" not in body["content"]
    assert body["char_count"] == len(body["content"])
    assert body["size_bytes"] == len(content)


def test_upload_pdf_and_docx_scripts():
    client = _client()

    pdf_response = client.post(
        "/api/v1/scripts/upload",
        files={"file": ("script.pdf", _pdf_bytes(), "application/pdf")},
    )
    docx_response = client.post(
        "/api/v1/scripts/upload",
        files={
            "file": (
                "script.docx",
                _docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )

    assert pdf_response.status_code == 200
    assert pdf_response.json()["format"] == "pdf"
    assert "Scene 1: Hello" in pdf_response.json()["content"]

    assert docx_response.status_code == 200
    docx_body = docx_response.json()
    assert docx_body["format"] == "docx"
    assert "第一场 教室" in docx_body["content"]
    assert "李明 | 你来晚了。" in docx_body["content"]


def test_upload_rejects_unsupported_legacy_and_empty_files():
    client = _client()

    unsupported = client.post(
        "/api/v1/scripts/upload",
        files={"file": ("script.exe", b"MZ", "application/octet-stream")},
    )
    legacy = client.post(
        "/api/v1/scripts/upload",
        files={
            "file": (
                "script.doc",
                b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy",
                "application/msword",
            )
        },
    )
    empty = client.post(
        "/api/v1/scripts/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
    )

    assert unsupported.status_code == 400
    assert "不支持的文件类型" in unsupported.json()["error"]["message"]
    assert legacy.status_code == 400
    assert ".docx" in legacy.json()["error"]["message"]
    assert empty.status_code == 400
    assert "文件内容为空" in empty.json()["error"]["message"]


def test_load_directory_non_recursive_and_filtering(tmp_path):
    (tmp_path / "a.txt").write_text("第一场 门外", encoding="utf-8")
    (tmp_path / "b.md").write_text("# 第二场", encoding="utf-8")
    (tmp_path / "empty.txt").write_text("   ", encoding="utf-8")
    (tmp_path / "notes.png").write_bytes(b"png")
    (tmp_path / ".hidden.txt").write_text("隐藏文件", encoding="utf-8")
    (tmp_path / "legacy.doc").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("子目录剧本", encoding="utf-8")

    response = _client().post(
        "/api/v1/scripts/load-directory",
        json={"directory": str(tmp_path), "recursive": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["recursive"] is False
    assert body["loaded_count"] == 2
    assert [item["filename"] for item in body["scripts"]] == ["a.txt", "b.md"]
    assert body["skipped_count"] == 2
    skipped = {item["filename"]: item["reason"] for item in body["skipped"]}
    assert "文件内容为空" in skipped["empty.txt"]
    assert ".docx" in skipped["legacy.doc"]
    assert body["ignored_count"] == 2
    assert body["truncated"] is False


def test_load_directory_recursive_and_truncated(tmp_path):
    (tmp_path / "a.txt").write_text("第一场", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("子目录剧本", encoding="utf-8")

    response = _client().post(
        "/api/v1/scripts/load-directory",
        json={"directory": str(tmp_path), "recursive": True, "max_files": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["loaded_count"] == 1
    assert body["scripts"][0]["filename"] == "a.txt"
    assert body["truncated"] is True


def test_load_directory_missing_and_non_directory(tmp_path):
    client = _client()

    missing = client.post(
        "/api/v1/scripts/load-directory",
        json={"directory": str(tmp_path / "missing")},
    )
    file_path = tmp_path / "a.txt"
    file_path.write_text("文案", encoding="utf-8")
    not_dir = client.post(
        "/api/v1/scripts/load-directory",
        json={"directory": str(file_path)},
    )

    assert missing.status_code == 404
    assert "剧本目录不存在" in missing.json()["error"]["message"]
    assert not_dir.status_code == 400
    assert "路径不是目录" in not_dir.json()["error"]["message"]
