import datetime
import json
import pickle
import re
import socket
import threading
from pathlib import Path

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.service_account import Credentials as ServiceAccountCredentials

from config import config
from logging_config import logger


def erp_code_length(code):
    """ERP 품목코드 길이. ASCII 1칸, 한글 등 비ASCII 2칸."""
    return sum(1 if c.isascii() else 2 for c in code)


def shorten_estimate_code(code):
    """초과분만 생략한다. 숫자와 사양을 보존할 수 없으면 검토 대상으로 남긴다."""
    if erp_code_length(code) <= 20:
        return code

    # 구분자를 먼저 빼고, 필요할 때만 영림 브랜드 접두사를 생략한다.
    short = re.sub(r"[-_\s]", "", code, count=erp_code_length(code) - 20)
    if erp_code_length(short) > 20:
        short = short.replace("바스토퍼", "STP", 1)
    if erp_code_length(short) > 20 and short.startswith("Y"):
        short = short[1:]
    if erp_code_length(short) > 20:
        # 연동 문틀의 A3C, N3C, F3C 등에서 재질과 연동 수를 남긴다.
        short = re.sub(r"([ANF]\d+)C(?=\d)", r"\1", short, count=1)

    # 긴 한글 품목 설명은 양 끝을 남기고 가운데만 줄인다.
    while erp_code_length(short) > 20:
        word = max(re.finditer(r"[가-힣]{3,}", short), key=lambda m: len(m[0]), default=None)
        if word is None:
            return ""
        remove = min((erp_code_length(short) - 20 + 1) // 2, len(word[0]) - 2)
        start = word.start() + (len(word[0]) - remove + 1) // 2
        short = short[:start] + short[start + remove:]
    return short


class GoogleSheetHub:
    SHEET1_NAME = "Sheet1"
    SHEET2_NAME = "Sheet2"
    SHEET3_NAME = "Sheet3"
    SHEET4_NAME = "Sheet4"
    SHEET5_NAME = "Sheet5"
    SHEET10_NAME = "Sheet10"
    SHEET11_NAME = "Sheet11"
    SHEET1_META_HEADERS = [
        "status",
        "processor",
        "started_at",
        "doc_type",
        "file_names",
        "row_count",
        "completed_at",
    ]
    SHEET1_HEADERS = [[
        "순번", "거래처코드", "거래처명", "일자", "출하창고", "표시담당자",
        "거래처담당자", "거래처연락처", "거래유형", "결제조건", "견적유효기간",
        "이행기반", "수령고객정보", "NO.", "품목코드", "품목명", "수량",
        "단가", "공급가액", "부가세", "합계", "비고",
    ]]
    SHEET2_HEADERS = [["품목명", "품목코드"]]
    SHEET3_HEADERS = [["completed_at", "doc_type", "processor", "file_names", "row_json"]]
    SHEET4_HEADERS = [["completed_at", "file_names", "item_name", "item_code"]]
    SHEET5_HEADERS = [["date", "count", "file_names"]]
    SHEET10_HEADERS = [[
        "saved_at", "file_names", "seq", "customer_code", "customer_name", "date", "warehouse",
        "display_manager", "customer_manager", "customer_phone", "trade_type", "payment_term",
        "estimate_valid_until", "execution_base", "receiver_info", "no", "item_code", "item_name",
        "qty", "unit_price", "supply_amount", "vat", "total", "note",
    ]]
    SHEET11_HEADERS = [["saved_at", "file_names", "item_name", "item_code"]]
    SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

    def __init__(self, spreadsheet_id=None):
        self.spreadsheet_id = spreadsheet_id or config.GS_SPREADSHEET_ID
        self.machine_id = self._build_machine_id()
        self.lock_timeout_sec = config.SHEET_HUB_LOCK_TIMEOUT_SEC
        self._client = None
        self._spreadsheet = None
        self._worksheets = {}
        self._lock = threading.RLock()
        self._backup_retention_date = None

    def _build_machine_id(self):
        try:
            return f"{socket.gethostname()}_{socket.gethostbyname(socket.gethostname())}"
        except Exception:
            return socket.gethostname() or "unknown-machine"

    def _column_letter(self, index):
        result = ""
        while index > 0:
            index, remainder = divmod(index - 1, 26)
            result = chr(65 + remainder) + result
        return result

    def _get_credentials(self):
        credentials_path = Path(config.GOOGLE_CREDENTIALS_PATH)
        token_path = Path(config.GOOGLE_TOKEN_PATH)

        if not credentials_path.exists():
            raise FileNotFoundError(f"Google credentials file not found: {credentials_path}")

        credentials_payload = json.loads(credentials_path.read_text(encoding="utf-8"))
        if credentials_payload.get("type") == "service_account":
            return ServiceAccountCredentials.from_service_account_file(
                str(credentials_path),
                scopes=self.SCOPES,
            )

        if "installed" not in credentials_payload and "web" not in credentials_payload:
            raise ValueError(
                "Google credentials JSON must be a service account or an installed/web OAuth client."
            )

        creds = None
        if token_path.exists():
            with open(token_path, "rb") as token_file:
                creds = pickle.load(token_file)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), self.SCOPES)
                creds = flow.run_local_server(port=0)

            with open(token_path, "wb") as token_file:
                pickle.dump(creds, token_file)

        return creds

    def connect(self):
        with self._lock:
            if self._spreadsheet:
                return self._spreadsheet

            import gspread

            creds = self._get_credentials()
            self._client = gspread.authorize(creds)
            self._spreadsheet = self._client.open_by_key(self.spreadsheet_id)
            self._ensure_structure()
            logger.info("[SheetHub] Connected to Google Sheet hub")
            return self._spreadsheet

    def _worksheet(self, name):
        self.connect()
        worksheet = self._worksheets.get(name)
        if worksheet:
            return worksheet

        try:
            worksheet = self._spreadsheet.worksheet(name)
        except Exception:
            worksheet = self._spreadsheet.add_worksheet(title=name, rows=2000, cols=60)
        self._worksheets[name] = worksheet
        return worksheet

    def _ensure_row_capacity(self, worksheet, needed_rows):
        current_rows = worksheet.row_count
        if needed_rows <= current_rows:
            return
        extra = needed_rows - current_rows + 100
        worksheet.add_rows(extra)
        logger.info(
            "[SheetHub] Expanded %s from %s to %s rows",
            worksheet.title,
            current_rows,
            worksheet.row_count,
        )

    def _ensure_structure(self):
        sheet1 = self._worksheet(self.SHEET1_NAME)
        sheet2 = self._worksheet(self.SHEET2_NAME)
        sheet3 = self._worksheet(self.SHEET3_NAME)
        sheet4 = self._worksheet(self.SHEET4_NAME)
        sheet5 = self._worksheet(self.SHEET5_NAME)
        sheet10 = self._worksheet(self.SHEET10_NAME)
        sheet11 = self._worksheet(self.SHEET11_NAME)

        if not sheet1.row_values(1):
            sheet1.update("A1:G2", [self.SHEET1_META_HEADERS, ["", "", "", "", "", "", ""]])
        if not sheet1.row_values(4):
            sheet1.update("A4:V4", self.SHEET1_HEADERS)

        if not sheet2.row_values(1):
            sheet2.update("A1:B1", self.SHEET2_HEADERS)

        if not sheet3.row_values(1):
            sheet3.update("A1:E1", self.SHEET3_HEADERS)

        if not sheet4.row_values(1):
            sheet4.update("A1:D1", self.SHEET4_HEADERS)

        if not sheet5.row_values(1):
            sheet5.update("A1:C1", self.SHEET5_HEADERS)

        if not sheet10.row_values(1):
            sheet10.update("A1:X1", self.SHEET10_HEADERS)

        if not sheet11.row_values(1):
            sheet11.update("A1:D1", self.SHEET11_HEADERS)

    def _sheet1_meta(self):
        values = self._worksheet(self.SHEET1_NAME).get("A2:G2")
        row = values[0] if values else []
        row = row + [""] * (7 - len(row))
        return {
            "status": row[0] or "대기중",
            "processor": row[1] or "",
            "started_at": row[2] or "",
            "doc_type": row[3] or "",
            "file_names": row[4] or "",
            "row_count": row[5] or "0",
            "completed_at": row[6] or "",
        }

    def _write_sheet1_meta(self, meta):
        ordered = [[
            meta.get("status", "대기중"),
            meta.get("processor", ""),
            meta.get("started_at", ""),
            meta.get("doc_type", ""),
            meta.get("file_names", ""),
            str(meta.get("row_count", "0")),
            meta.get("completed_at", ""),
        ]]
        self._worksheet(self.SHEET1_NAME).update("A2:G2", ordered)

    def _clear_sheet1_data_area(self):
        self._worksheet(self.SHEET1_NAME).batch_clear(["A5:AZ2000"])

    def _clear_sheet2_data_area(self):
        self._worksheet(self.SHEET2_NAME).batch_clear(["A2:AZ2000"])

    def _clear_sheet10_data_area(self):
        self._worksheet(self.SHEET10_NAME).batch_clear(["A2:AZ2000"])

    def _clear_sheet11_data_area(self):
        self._worksheet(self.SHEET11_NAME).batch_clear(["A2:AZ2000"])

    def clear_unmapped_sheets(self):
        self._clear_sheet10_data_area()
        self._clear_sheet11_data_area()
        logger.info("[SheetHub] Cleared Sheet10/Sheet11 data area")

    def _release_expired_lock(self, meta=None):
        meta = meta or self._sheet1_meta()
        if meta["status"] != "처리중" or not meta["started_at"]:
            return False

        try:
            started_at = datetime.datetime.fromisoformat(meta["started_at"])
        except ValueError:
            return False

        if (datetime.datetime.now() - started_at).total_seconds() < self.lock_timeout_sec:
            return False

        logger.warning("[SheetHub] Releasing expired processing lock")
        self._write_sheet1_meta({
            "status": "대기중",
            "processor": "",
            "started_at": "",
            "doc_type": "",
            "file_names": "",
            "row_count": "0",
            "completed_at": "",
        })
        return True

    def get_status(self):
        self.connect()
        meta = self._sheet1_meta()
        self._release_expired_lock(meta)
        meta = self._sheet1_meta()
        locked = meta["status"] == "처리중"
        return {
            "locked": locked,
            "locked_by_me": locked and meta["processor"] == self.machine_id,
            "machine_id": self.machine_id,
            "archived_at": meta["completed_at"],
            **meta,
        }

    def _extract_sheet2_rows(self, rows):
        extracted = []
        for row in rows:
            padded = list(row) + [""] * max(0, 16 - len(row))
            item_name = padded[15].strip() if len(padded) > 15 and padded[15] else ""
            item_code = padded[14].strip() if len(padded) > 14 and padded[14] else ""
            if item_name or item_code:
                extracted.append([item_name, item_code])
        return extracted

    def _next_sheet1_append_row(self):
        return 5 + len(self._sheet1_data_rows())

    def _write_sheet1_rows(self, rows):
        if not rows:
            return len(self._sheet1_data_rows())

        sheet1 = self._worksheet(self.SHEET1_NAME)
        start_row = self._next_sheet1_append_row()
        end_col = self._column_letter(max(len(row) for row in rows))
        normalized = [list(row) for row in rows]
        end_row = start_row + len(normalized) - 1
        self._ensure_row_capacity(sheet1, end_row)
        sheet1.update(f"A{start_row}:{end_col}{end_row}", normalized)
        return end_row - 4

    def _write_sheet2_rows(self, extracted_rows):
        self._clear_sheet2_data_area()
        if not extracted_rows:
            return

        deduped_rows = list(dict.fromkeys(tuple(row) for row in extracted_rows))
        sheet2 = self._worksheet(self.SHEET2_NAME)
        self._ensure_row_capacity(sheet2, 1 + len(deduped_rows))
        sheet2.update(f"A2:B{1 + len(deduped_rows)}", [list(row) for row in deduped_rows])

    def _append_sheet10_rows(self, rows, saved_at, file_names):
        if not rows:
            return
        sheet10 = self._worksheet(self.SHEET10_NAME)
        payload = [[saved_at, file_names] + list(row) for row in rows]
        sheet10.append_rows(payload, value_input_option="USER_ENTERED")

    def _append_sheet11_rows(self, rows, saved_at, file_names):
        if not rows:
            return
        sheet11 = self._worksheet(self.SHEET11_NAME)
        payload = [[saved_at, file_names, row[0], row[1]] for row in rows]
        sheet11.append_rows(payload, value_input_option="USER_ENTERED")

    def _sheet1_data_rows(self):
        values = self._worksheet(self.SHEET1_NAME).get("A5:AZ2000")
        return [row for row in values if any(str(cell).strip() for cell in row)]

    def _sheet2_data_rows(self):
        values = self._worksheet(self.SHEET2_NAME).get("A2:B2000")
        return [row for row in values if any(str(cell).strip() for cell in row)]

    def _alias_conflicts(self, rows, codes, aliases, joined_files):
        conflicts = set()
        # 기존 코드와 신규 축약 코드가 겹쳐도 기존 품목은 그대로 둔다.
        existing = self._worksheet(self.SHEET1_NAME).get("O5:P")
        existing = [[row[1] if len(row) > 1 else "", row[0]] for row in existing if row]
        existing.extend(self._worksheet(self.SHEET2_NAME).get("A2:B"))
        names = {}
        for item in existing:
            if len(item) >= 2:
                names.setdefault(item[1].strip().upper(), set()).add(item[0].strip())
        sources = {}
        for row, code in zip(rows, codes):
            key = aliases.get(code, code).upper()
            sources.setdefault(key, set()).add(code)
            if code in aliases:
                names.setdefault(key, set()).add(str(row[15] or "").strip() if len(row) > 15 else "")
        for code, alias in aliases.items():
            key = alias.upper()
            if len(sources[key]) > 1 or len(names[key]) > 1 or "" in names[key]:
                conflicts.add(code)
                logger.warning("[SheetHub] 축약 코드 충돌 또는 품목명 누락: %s → %s / %s", code, alias, joined_files)
            else:
                logger.info("[SheetHub] 견적 품목코드 축약: %s → %s / %s", code, alias, joined_files)
        return conflicts

    def _split_upload_rows(self, doc_type, rows, joined_files):
        codes = [str(row[14] or "").strip() if len(row) > 14 else "" for row in rows]
        aliases = {}
        if doc_type == "estimate":
            aliases = {code: shorten_estimate_code(code) for code in codes if erp_code_length(code) > 20}
        conflicts = {code for code, alias in aliases.items() if not alias}
        for code in conflicts:
            logger.warning("[SheetHub] 규격·모델 보존 축약 불가: %s / %s", code, joined_files)
            del aliases[code]
        if aliases:
            conflicts.update(self._alias_conflicts(rows, codes, aliases, joined_files))

        mapped_rows, unmapped_rows = [], []
        for row, code in zip(rows, codes):
            if not code or code in conflicts:
                unmapped_rows.append(row)
            else:
                normalized = list(row)
                normalized[14] = aliases.get(code, code)
                mapped_rows.append(normalized)
        return mapped_rows, unmapped_rows

    def stage_and_copy(self, doc_type, rows, file_names):
        self.connect()
        self.prune_old_backups()
        status = self.get_status()
        if status["locked"] and not status["locked_by_me"]:
            raise RuntimeError(f"다른 처리자가 사용 중입니다: {status['processor']}")

        now = datetime.datetime.now()
        now_iso = now.isoformat()
        saved_at = now.strftime("%Y-%m-%d %H:%M:%S")
        joined_files = ", ".join(file_names)
        current_meta = self._sheet1_meta()
        if joined_files and current_meta.get("file_names", "") == joined_files:
            existing_row_count = len(self._sheet1_data_rows())
            logger.info("[SheetHub] Duplicate batch detected for Sheet1 file_names=%s; append skipped", joined_files)
            return {
                "row_count": existing_row_count,
                "item_count": len(self._sheet2_data_rows()),
                "file_count": len(file_names),
                "processor": current_meta.get("processor", ""),
                "started_at": current_meta.get("started_at", ""),
                "skipped_duplicate": True,
            }
        mapped_rows, unmapped_rows = self._split_upload_rows(doc_type, rows, joined_files)
        mapped_extracted = self._extract_sheet2_rows(mapped_rows)
        unmapped_extracted = self._extract_sheet2_rows(unmapped_rows)

        total_sheet1_rows = self._write_sheet1_rows(mapped_rows)
        self._write_sheet2_rows(mapped_extracted)
        self._append_sheet10_rows(unmapped_rows, saved_at, joined_files)
        self._append_sheet11_rows(unmapped_extracted, saved_at, joined_files)

        if unmapped_rows:
            logger.info("[SheetHub] 품목코드 검토 필요: Sheet10 %s행, Sheet11 %s행", len(unmapped_rows), len(unmapped_extracted))
        self._write_sheet1_meta({
            "status": "처리중",
            "processor": self.machine_id,
            "started_at": now_iso,
            "doc_type": doc_type,
            "file_names": joined_files,
            "row_count": str(total_sheet1_rows),
            "completed_at": "",
        })

        logger.info(
            "[SheetHub] Staged %s rows to Sheet1/Sheet2 and extracted %s item rows",
            len(mapped_rows),
            len(mapped_extracted),
        )

        return {
            "row_count": total_sheet1_rows,
            "item_count": len(mapped_extracted),
            "file_count": len(file_names),
            "processor": self.machine_id,
            "started_at": now_iso,
            "skipped_duplicate": False,
        }

    def prune_old_backups(self):
        today = datetime.date.today()
        if self._backup_retention_date == today:
            return
        requests = []
        for name in (self.SHEET3_NAME, self.SHEET4_NAME):
            worksheet = self._worksheet(name)
            dates = worksheet.get("A:A", value_render_option="FORMATTED_VALUE")[1:]
            ranges = []
            start = None
            for index, row in enumerate(dates, start=1):
                value = str(row[0]).strip() if row else ""
                try:
                    expired = datetime.date.fromisoformat(value[:10]) < today
                except ValueError:
                    expired = False
                if expired and start is None:
                    start = index
                if not expired and start is not None:
                    ranges.append((start, index))
                    start = None
            if start is not None:
                ranges.append((start, len(dates) + 1))
            for start, end in reversed(ranges):
                requests.append({"repeatCell": {"range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": end - 1, "endRowIndex": end,
                }, "cell": {}, "fields": "userEnteredValue"}})
                if end - start > 1:
                    requests.append({"deleteDimension": {"range": {
                        "sheetId": worksheet.id, "dimension": "ROWS",
                        "startIndex": start, "endIndex": end - 1,
                    }}})
        if requests:
            self._spreadsheet.batch_update({"requests": requests})
            self._worksheets.pop(self.SHEET3_NAME, None)
            self._worksheets.pop(self.SHEET4_NAME, None)
            logger.info("[SheetHub] Removed previous-day backup rows from Sheet3/Sheet4")
        self._backup_retention_date = today

    def complete(self, force_clear=False):
        self.connect()
        self.prune_old_backups()
        meta = self._sheet1_meta()
        sheet1_rows = self._sheet1_data_rows()
        sheet2_rows = self._sheet2_data_rows()
        completed_at = datetime.datetime.now().isoformat()
        file_names = meta.get("file_names", "")
        doc_type = meta.get("doc_type", "")

        if sheet1_rows:
            backup_rows_1 = [
                [completed_at, doc_type, self.machine_id, file_names, json.dumps(row, ensure_ascii=False)]
                for row in sheet1_rows
            ]
            self._worksheet(self.SHEET3_NAME).append_rows(backup_rows_1, value_input_option="USER_ENTERED")

        if sheet2_rows:
            backup_rows_2 = [
                [completed_at, file_names, row[0] if len(row) > 0 else "", row[1] if len(row) > 1 else ""]
                for row in sheet2_rows
            ]
            self._worksheet(self.SHEET4_NAME).append_rows(backup_rows_2, value_input_option="USER_ENTERED")

        self._worksheet(self.SHEET5_NAME).append_row(
            [completed_at, len(sheet1_rows), file_names],
            value_input_option="USER_ENTERED",
        )

        if force_clear:
            self._clear_sheet1_data_area()
        self._write_sheet1_meta({
            "status": "완료",
            "processor": "",
            "started_at": "",
            "doc_type": "",
            "file_names": "",
            "row_count": str(len(sheet1_rows)) if not force_clear else "0",
            "completed_at": completed_at,
        })
        logger.info(
            "[SheetHub] Completed backup: Sheet1->Sheet3 %s rows, Sheet2->Sheet4 %s rows, logged Sheet5",
            len(sheet1_rows),
            len(sheet2_rows),
        )
        return {
            "status": "완료",
            "completed_at": completed_at,
            "sheet1_backup_count": len(sheet1_rows),
            "sheet2_backup_count": len(sheet2_rows),
        }
