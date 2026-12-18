"""Validate completed sheet batches and produce review-only order previews."""
import json
import re
from collections import defaultdict

from estimate_source import lines_sha256
from .planner import group_estimate, preview_prices


def ignored_original(day='', number='', key=''):
    return day == '2026-12-15' or any(
        re.search(r'(?:^|[|_])261215-[0-9]+(?:$|[|_])', value or '')
        for value in (number, key)
    )


def operational_batches(rows):
    quotes, rejected = read_batches([[] if row and ignored_original(key=str(row[0])) else row for row in rows])
    return [q for q in quotes if not ignored_original(q.get('estimate_date'), q.get('estimate_number'))], rejected


def read_batches(rows):
    batches = defaultdict(list)
    rejected = []
    for index, row in enumerate(rows, 1):
        if not row or all(not str(cell).strip() for cell in row):
            continue
        if len(row) < 4 or not row[0] or not row[1]:
            rejected.append({'row': index, 'reason': '접수 행 형식 오류'})
            continue
        batches[(str(row[0]), str(row[1]))].append(row)
    versions = defaultdict(set)
    for key, version in batches:
        versions[key].add(version)
    ready = []
    for (key, version), batch in batches.items():
        try:
            if len(versions[key]) != 1:
                raise ValueError('동일 파일의 여러 버전 확인필요')
            markers = [row for row in batch if row[2] == '완료']
            if len(markers) != 1 or batch[-1][2] != '완료':
                raise ValueError('완료행 누락 또는 중복')
            meta = json.loads(markers[0][3])
            if not isinstance(meta, dict) or meta.get('file_key') != key or meta.get('source_sha256') != version:
                raise ValueError('완료행 식별 정보 불일치')
            if 'header_note' in meta or 'header_sha256' in meta:
                header = meta.get('header_note')
                if not isinstance(header, str) or meta.get('header_sha256') != lines_sha256([header, version]):
                    raise ValueError('상단 비고 내용 검증 실패')
            lines = []
            for row in batch[:-1]:
                line = json.loads(row[3])
                if not isinstance(line, dict) or str(line.get('no', '')) != str(row[2]):
                    raise ValueError('품목 행 번호 불일치')
                lines.append(line)
            numbers = [str(line['no']) for line in lines]
            if not lines or any(not n for n in numbers) or len(set(numbers)) != len(numbers) or meta.get('row_count') != len(lines):
                raise ValueError('품목 행 수 또는 번호 불일치')
            if not meta.get('lines_sha256') or meta['lines_sha256'] != lines_sha256(lines):
                raise ValueError('품목 내용 검증 실패')
            ready.append(dict(meta, lines=lines))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            rejected.append({'file_key': key, 'version': version, 'reason': str(exc)})
    return ready, rejected


def preview_rows(rows, customers, aliases=None):
    quotes, rejected = read_batches(rows)
    return {'previews': [preview_prices(group_estimate(q, customers, aliases)) for q in quotes],
            'rejected': rejected}
