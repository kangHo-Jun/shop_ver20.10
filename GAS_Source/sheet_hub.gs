const SHEET_HUB = {
  spreadsheetId: '1oEyPMkRxIOKZ8DTS7KnwwSpxftgYO4HSIR1S06Pl2Kk',
  sheet1Name: 'Sheet1',
  sheet2Name: 'Sheet2',
  sheet3Name: 'Sheet3',
  sheet4Name: 'Sheet4',
  sheet5Name: 'Sheet5',
  sheet10Name: 'Sheet10',
  sheet11Name: 'Sheet11',
  tempCopySheetName: 'TempCopy',
  metaHeaders: ['status', 'processor', 'started_at', 'doc_type', 'file_names', 'row_count', 'completed_at'],
  sheet1Headers: [[
    'seq', 'customer_code', 'customer_name', 'date', 'warehouse', 'display_manager',
    'customer_manager', 'customer_phone', 'trade_type', 'payment_term', 'estimate_valid_until',
    'execution_base', 'receiver_info', 'no', 'item_code', 'item_name', 'qty',
    'unit_price', 'supply_amount', 'vat', 'total', 'note',
  ]],
  sheet2Headers: [['item_name', 'item_code']],
  sheet3Headers: [['copied_at', 'doc_type', 'processor', 'file_names', 'row_json']],
  sheet4Headers: [['copied_at', 'file_names', 'item_name', 'item_code']],
  sheet5Headers: [['date', 'count', 'file_names']],
  sheet10Headers: [['saved_at', 'file_names', 'seq', 'customer_code', 'customer_name', 'date', 'warehouse', 'display_manager',
    'customer_manager', 'customer_phone', 'trade_type', 'payment_term', 'estimate_valid_until',
    'execution_base', 'receiver_info', 'no', 'item_code', 'item_name', 'qty',
    'unit_price', 'supply_amount', 'vat', 'total', 'note']],
  sheet11Headers: [['saved_at', 'file_names', 'item_name', 'item_code']],
  dataStartRowSheet1: 5,
  dataStartRowSheet2: 2,
  sheet1CopyColumnCount: 22,
  sheet2CopyColumnCount: 2,
  sheet1ItemCodeIndex: 14,
  lockTimeoutMs: 60 * 1000,
  maxRowsPerUpload: 20,
};

function onOpen() {
  try {
    SpreadsheetApp.getUi()
      .createMenu('Sheet Hub')
      .addItem('Refresh Lock State', 'sheetHubRefreshLockState')
      .addToUi();
  } catch (e) {
    // standalone 스크립트 컨텍스트에서는 getUi() 사용 불가 - 무시
  }
  sheetHubEnsureStructure_();
  sheetHubRefreshLockState();
}

function onEdit(e) {
  const range = e && e.range ? e.range : null;
  if (!range) return;
  const sheet = range.getSheet();
  if (sheet.getName() !== SHEET_HUB.sheet1Name || range.getRow() < SHEET_HUB.dataStartRowSheet1) return;
  sheetHubSyncExtractedItems();
}

// ─── 시트 내 복사/클리어 버튼 ──────────────────────────────────────
// 새 견적의 코드 누락·길이 초과 행은 Python에서 Sheet10/11로 보낸다.
// 복사버튼: 데이터 선택 + 안내 토스트
// 클리어버튼: 백업 + 로그 + 클리어

function sheetHubCheckCodeLength_(sheet, startRow, numRows, codeColumn) {
  const codes = sheet.getRange(startRow, codeColumn, numRows, 1).getDisplayValues();
  const index = codes.findIndex(row => Array.from(row[0].trim()).length > 20);
  if (index < 0) return true;
  SpreadsheetApp.getActiveSpreadsheet().toast(
    sheet.getName() + ' ' + (startRow + index) + '행의 품목코드를 20자 이내로 수정하세요.',
    '복사 중단', 10
  );
  return false;
}

function copySheet1() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(SHEET_HUB.sheet1Name);
  const lastRow = sheet.getLastRow();
  if (lastRow < SHEET_HUB.dataStartRowSheet1) {
    ss.toast('Sheet1 데이터 없음', '', 3);
    return;
  }
  const numRows = lastRow - SHEET_HUB.dataStartRowSheet1 + 1;
  if (!sheetHubCheckCodeLength_(sheet, SHEET_HUB.dataStartRowSheet1, numRows, SHEET_HUB.sheet1ItemCodeIndex + 1)) return;
  ss.setActiveSheet(sheet);
  sheet.setActiveRange(sheet.getRange(SHEET_HUB.dataStartRowSheet1, 1, numRows, SHEET_HUB.sheet1CopyColumnCount));
  ss.toast('Ctrl+C → 이카운트 붙여넣기 → 저장(F8) → [클리어] 버튼 클릭', '📋 복사 준비 완료', 60);
}


function clearSheet1() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const meta = sheetHubReadMeta_();
  const rows = sheetHubReadSheet1Rows_();
  const copiedAt = sheetHubNow_();
  if (rows.length) {
    sheetHubAppendSheet1Backup_(rows, copiedAt, meta.doc_type || 'manual', sheetHubActiveUser_(), meta.file_names || 'manual');
    sheetHubAppendLog_(copiedAt, rows.length, meta.file_names || 'manual');
  }
  sheetHubClearSheet1_();
  sheetHubWriteMeta_({
    status: 'idle', processor: '', started_at: '',
    doc_type: meta.doc_type, file_names: meta.file_names,
    row_count: '0', completed_at: copiedAt,
  });
  ss.toast('Sheet1 클리어 완료', '✅', 5);
}

function copySheet2() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(SHEET_HUB.sheet2Name);
  const lastRow = sheet.getLastRow();
  if (lastRow < SHEET_HUB.dataStartRowSheet2) {
    ss.toast('Sheet2 데이터 없음', '', 3);
    return;
  }
  const numRows = lastRow - SHEET_HUB.dataStartRowSheet2 + 1;
  if (!sheetHubCheckCodeLength_(sheet, SHEET_HUB.dataStartRowSheet2, numRows, 2)) return;
  ss.setActiveSheet(sheet);
  sheet.setActiveRange(sheet.getRange(SHEET_HUB.dataStartRowSheet2, 1, numRows, SHEET_HUB.sheet2CopyColumnCount));
  ss.toast('Ctrl+C → 이카운트 붙여넣기 → 저장(F8) → [클리어] 버튼 클릭', '📋 복사 준비 완료', 60);
}


// ─── 기존 유지 함수들 ──────────────────────────────────────────

function sheetHubRefreshLockState() {
  sheetHubEnsureStructure_();
  sheetHubReleaseExpiredLock_();
  const meta = sheetHubReadMeta_();
  const message = meta.status === 'processing'
    ? 'processing: ' + (meta.processor || 'unknown') : 'idle';
  const sheet = sheetHubSheet1_();
  sheet.getRange('H1').setValue('button_state');
  sheet.getRange('H2').setValue(message);
}

function sheetHubSyncExtractedItems() {
  sheetHubEnsureStructure_();
  sheetHubWriteSheet2Rows_(sheetHubExtractItems_(sheetHubReadSheet1Rows_()));
}

function sheetHubEnsureStructure_() {
  const spreadsheet = SpreadsheetApp.openById(SHEET_HUB.spreadsheetId);
  const sheet1 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet1Name);
  const sheet2 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet2Name);
  const sheet3 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet3Name);
  const sheet4 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet4Name);
  const sheet5 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet5Name);

  if (!sheet1.getRange('A1').getValue()) {
    sheet1.getRange(1, 1, 2, SHEET_HUB.metaHeaders.length).setValues([
      SHEET_HUB.metaHeaders, ['', '', '', '', '', '', ''],
    ]);
  }
  if (!sheet1.getRange('A4').getValue()) sheet1.getRange('A4:V4').setValues(SHEET_HUB.sheet1Headers);
  if (!sheet2.getRange('A1').getValue()) sheet2.getRange('A1:B1').setValues(SHEET_HUB.sheet2Headers);
  if (!sheet3.getRange('A1').getValue()) sheet3.getRange('A1:E1').setValues(SHEET_HUB.sheet3Headers);
  if (!sheet4.getRange('A1').getValue()) sheet4.getRange('A1:D1').setValues(SHEET_HUB.sheet4Headers);
  if (!sheet5.getRange('A1').getValue()) sheet5.getRange('A1:C1').setValues(SHEET_HUB.sheet5Headers);

  const sheet10 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet10Name);
  const sheet11 = sheetHubSheet_(spreadsheet, SHEET_HUB.sheet11Name);
  if (!sheet10.getRange('A1').getValue()) sheet10.getRange(1, 1, 1, SHEET_HUB.sheet10Headers[0].length).setValues(SHEET_HUB.sheet10Headers);
  if (!sheet11.getRange('A1').getValue()) sheet11.getRange('A1:D1').setValues(SHEET_HUB.sheet11Headers);
}

function sheetHubReadMeta_() {
  const row = sheetHubSheet1_().getRange('A2:G2').getDisplayValues()[0];
  return {
    status: row[0] || 'idle', processor: row[1] || '', started_at: row[2] || '',
    doc_type: row[3] || '', file_names: row[4] || '', row_count: row[5] || '0', completed_at: row[6] || '',
  };
}

function sheetHubWriteMeta_(meta) {
  sheetHubSheet1_().getRange('A2:G2').setValues([[
    meta.status || 'idle', meta.processor || '', meta.started_at || '',
    meta.doc_type || '', meta.file_names || '', meta.row_count || '0', meta.completed_at || '',
  ]]);
}

function sheetHubReadSheet1Rows_() {
  return sheetHubReadSheet1RowEntries_().map(function(e) { return e.values; });
}

function sheetHubReadSheet1RowEntries_() {
  const sheet = sheetHubSheet1_();
  const lastRow = sheet.getLastRow();
  if (lastRow < SHEET_HUB.dataStartRowSheet1) return [];
  const values = sheet.getRange(
    SHEET_HUB.dataStartRowSheet1, 1,
    lastRow - SHEET_HUB.dataStartRowSheet1 + 1,
    SHEET_HUB.sheet1CopyColumnCount
  ).getDisplayValues();
  const entries = [];
  for (let i = 0; i < values.length; i++) {
    if (values[i].join('').trim() !== '') {
      entries.push({ rowNumber: SHEET_HUB.dataStartRowSheet1 + i, values: values[i] });
    }
  }
  return entries;
}

function sheetHubReadSheet2Rows_() {
  const sheet = sheetHubSheet2_();
  const lastRow = sheet.getLastRow();
  if (lastRow < SHEET_HUB.dataStartRowSheet2) return [];
  return sheet.getRange(
    SHEET_HUB.dataStartRowSheet2, 1,
    lastRow - SHEET_HUB.dataStartRowSheet2 + 1,
    SHEET_HUB.sheet2CopyColumnCount
  ).getDisplayValues().filter(function(row) { return row.join('').trim() !== ''; });
}

function sheetHubBuildSheet1CopyRows_(entries) {
  return entries
    .filter(function(e) { return String(e.values[SHEET_HUB.sheet1ItemCodeIndex] || '').trim() !== ''; })
    .map(function(e) { return e.values; });
}

function sheetHubExtractItems_(rows) {
  return rows.map(function(row) { return [row[15] || '', row[14] || '']; })
    .filter(function(row) { return row[0] || row[1]; });
}

function sheetHubWriteSheet2Rows_(rows) {
  sheetHubClearSheet2_();
  if (!rows.length) return;
  sheetHubSheet2_().getRange(2, 1, rows.length, 2).setValues(rows);
}

function sheetHubAppendSheet1Backup_(rows, copiedAt, docType, processor, fileNames) {
  const backupRows = rows.map(function(row) {
    return [copiedAt, docType, processor, fileNames, JSON.stringify(row)];
  });
  const s = sheetHubSheet3_();
  s.getRange(s.getLastRow() + 1, 1, backupRows.length, 5).setValues(backupRows);
}

function sheetHubAppendSheet2Backup_(rows, copiedAt, fileNames) {
  const backupRows = rows.map(function(row) {
    return [copiedAt, fileNames, row[0] || '', row[1] || ''];
  });
  const s = sheetHubSheet4_();
  s.getRange(s.getLastRow() + 1, 1, backupRows.length, 4).setValues(backupRows);
}

function sheetHubAppendLog_(copiedAt, count, fileNames) {
  sheetHubSheet5_().appendRow([copiedAt, count, fileNames]);
}

function sheetHubAppendSheet1Unmapped_(rows, savedAt, fileNames) {
  const s = sheetHubSheet10_();
  const backupRows = rows.map(function(row) {
    return [savedAt, fileNames].concat(row);
  });
  s.getRange(s.getLastRow() + 1, 1, backupRows.length, backupRows[0].length).setValues(backupRows);
}

function sheetHubAppendSheet2Unmapped_(rows, savedAt, fileNames) {
  const s = sheetHubSheet11_();
  const backupRows = rows.map(function(row) {
    return [savedAt, fileNames, row[0] || '', row[1] || ''];
  });
  s.getRange(s.getLastRow() + 1, 1, backupRows.length, 4).setValues(backupRows);
}

function sheetHubClearSheet1_() {
  const sheet = sheetHubSheet1_();
  sheet.getRange(SHEET_HUB.dataStartRowSheet1, 1,
    Math.max(sheet.getMaxRows() - SHEET_HUB.dataStartRowSheet1 + 1, 1),
    SHEET_HUB.sheet1CopyColumnCount).clearContent();
}

function sheetHubClearSheet2_() {
  const sheet = sheetHubSheet2_();
  sheet.getRange(SHEET_HUB.dataStartRowSheet2, 1,
    Math.max(sheet.getMaxRows() - SHEET_HUB.dataStartRowSheet2 + 1, 1),
    SHEET_HUB.sheet2CopyColumnCount).clearContent();
}

function sheetHubGetStatus_() {
  sheetHubReleaseExpiredLock_();
  const meta = sheetHubReadMeta_();
  const me = sheetHubActiveUser_();
  return {
    locked: meta.status === 'processing',
    lockedByMe: meta.status === 'processing' && meta.processor === me,
    processor: meta.processor, meta: meta,
  };
}

function sheetHubReleaseExpiredLock_() {
  const meta = sheetHubReadMeta_();
  if (meta.status !== 'processing' || !meta.started_at) return false;
  const startedAt = new Date(meta.started_at);
  if (isNaN(startedAt.getTime())) return false;
  if ((Date.now() - startedAt.getTime()) < SHEET_HUB.lockTimeoutMs) return false;
  sheetHubWriteMeta_({ status: 'idle', processor: '', started_at: '', doc_type: '', file_names: '', row_count: '0', completed_at: '' });
  return true;
}

function sheetHubColLetter_(n) {
  let r = '';
  while (n > 0) { n--; r = String.fromCharCode(65 + (n % 26)) + r; n = Math.floor(n / 26); }
  return r;
}

function sheetHubToast_(message, seconds) {
  SpreadsheetApp.getActiveSpreadsheet().toast(message, '', seconds || 2);
}

function sheetHubNow_() {
  return Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd HH:mm:ss');
}

function sheetHubActiveUser_() {
  return Session.getActiveUser().getEmail() || Session.getEffectiveUser().getEmail() || 'unknown-user';
}

function sheetHubSpreadsheet_() {
  return SpreadsheetApp.openById(SHEET_HUB.spreadsheetId);
}

function sheetHubSheet1_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet1Name); }
function sheetHubSheet2_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet2Name); }
function sheetHubSheet3_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet3Name); }
function sheetHubSheet4_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet4Name); }
function sheetHubSheet5_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet5Name); }
function sheetHubSheet10_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet10Name); }
function sheetHubSheet11_() { return sheetHubSheet_(sheetHubSpreadsheet_(), SHEET_HUB.sheet11Name); }

function sheetHubTempCopySheet_() {
  const ss = sheetHubSpreadsheet_();
  let sheet = ss.getSheetByName(SHEET_HUB.tempCopySheetName);
  if (!sheet) sheet = ss.insertSheet(SHEET_HUB.tempCopySheetName);
  if (sheet.isSheetHidden()) sheet.showSheet();
  return sheet;
}

function sheetHubSheet_(spreadsheet, name) {
  let sheet = spreadsheet.getSheetByName(name);
  if (!sheet) sheet = spreadsheet.insertSheet(name);
  return sheet;
}

function clearSheet2() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName('Sheet2');
  const lastRow = sheet.getLastRow();
  if (lastRow >= 2) {
    sheet.getRange(2, 1, lastRow - 1, 2).clearContent();
  }
  ss.toast('Sheet2 완료', '', 2);
}
