"""Preserve an estimate's original rows before uploading its converted rows."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup
from local_file_processor import parse_html_table


def header_note(document):
    for element in document.find_all(['table', 'td', 'th', 'div', 'p']):
        if element.name == 'table':
            if 'table-item' in element.get('class', []):
                break
            continue
        if element.name == 'div' and element.find(['table', 'div', 'p']):
            continue
        match = re.fullmatch(r'비\s*고\s*사\s*항\s*[:：]?\s*(.*)', element.get_text(' ', strip=True))
        if match:
            sibling = element.find_next_sibling(['td', 'th']) if element.name in ('td','th') else None
            return match[1].strip() or (sibling.get_text(' ', strip=True) if sibling else '')
    return ''


def parse_estimate(html: str, file_key: str) -> dict:
    document = BeautifulSoup(html, "html.parser")
    text = document.get_text(" ", strip=True)
    header = header_note(document)
    number = re.search(r"견\s*적\s*번\s*호\s*[:：]?\s*(\d{6}-\d+)", text)
    date = re.search(r"견\s*적\s*일\s*자\s*[:：]?\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})", text)
    rows = parse_html_table(html)
    lines = [
        dict(no=r[0], color=r[2], item=r[3], spec=r[4],
             quantity=r[5], unit_price=r[6], amount=r[7], note=r[8])
        for r in rows
    ]
    return {
        "file_key": file_key,
        **({"header_note": header} if header else {}),
        "estimate_number": number.group(1) if number else "",
        "estimate_date": date.group(1) if date else "",
        "lines": lines,
        "source_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
    }


def preserve_estimate(html: str, file_key: str, directory: Path, converted_rows=None) -> Path:
    quote = parse_estimate(html, file_key)
    if not quote["lines"]:
        raise ValueError("품목 행이 없어 원본을 보존할 수 없습니다")
    if converted_rows is not None:
        if len(converted_rows) != len(quote["lines"]):
            raise ValueError("원본과 변환 품목 행 수가 다릅니다")
        for line, row in zip(quote["lines"], converted_rows):
            if len(row) < 16:
                raise ValueError("변환된 견적 행의 품목 정보가 없습니다")
            line["generated_code"] = row[14]
            line["generated_name"] = row[15]
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # 키를 경로로 직접 사용하지 않고, 같은 원본의 재실행은 동일한 파일을 사용한다.
    key_hash = hashlib.sha256(file_key.encode("utf-8")).hexdigest()
    path = directory / (key_hash + "-" + quote["source_sha256"] + ".json")
    encoded = json.dumps(quote, ensure_ascii=False, sort_keys=True, indent=2)
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if "header_note" not in saved and saved == {k:v for k,v in quote.items() if k != "header_note"}:
            return path  # Preserve immutable pre-upgrade versions.
        if saved != quote:
            raise ValueError("보존된 원본 내용이 일치하지 않습니다")
        return path
    fd, temp_path = tempfile.mkstemp(prefix=".estimate-", dir=str(directory))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as target:
            target.write(encoded)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    return path


def lines_sha256(lines):
    encoded = json.dumps(lines, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def publish_estimate(worksheet, quote: dict) -> bool:
    """Append a complete version in one request. Repeating the same version is a no-op."""
    key = quote["file_key"]
    version = quote["source_sha256"]
    numbers = [line["no"] for line in quote["lines"]]
    if not numbers or any(not n for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("견적 품목 행 번호 누락 또는 중복")
    payload = [
        [key, version, line["no"], json.dumps(line, ensure_ascii=False, sort_keys=True)]
        for line in quote["lines"]
    ]
    metadata = {k: v for k, v in quote.items() if k != "lines"}
    if quote.get("header_note"):
        metadata["header_sha256"] = lines_sha256([quote["header_note"], version])
    metadata["row_count"] = len(quote["lines"])
    metadata["lines_sha256"] = lines_sha256(quote["lines"])
    payload.append([key, version, "완료", json.dumps(metadata, ensure_ascii=False, sort_keys=True)])
    existing = worksheet.get("A:D")
    matching = [row for row in existing if len(row) >= 3 and row[0] == key and row[1] == version]
    if matching:
        if matching == payload:
            return False
        raise ValueError("견적접수에 불완전하거나 불일치하는 동일 버전이 있습니다")
    worksheet.append_rows(payload, value_input_option="RAW")
    return True
