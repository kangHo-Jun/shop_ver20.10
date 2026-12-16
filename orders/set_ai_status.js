// Run with ego-browser nodejs on the order list after a successful API submission.
// ECOUNT_SPACE, ECOUNT_PAGE, ECOUNT_NEW_VOUCHER and ECOUNT_CUSTOMER identify the saved order.
const { ECOUNT_SPACE, ECOUNT_PAGE, ECOUNT_NEW_VOUCHER, ECOUNT_CUSTOMER } = process.env;
const match = /^(\d{4})(\d{2})(\d{2})-(\d+)$/.exec(ECOUNT_NEW_VOUCHER || "");
if (!match || !ECOUNT_CUSTOMER || !ECOUNT_PAGE || !/^\d+$/.test(ECOUNT_SPACE || "")) {
  throw Error("신규 주문번호·거래처명·에고라이트 작업공간과 페이지가 필요합니다.");
}
const voucher = match[1] + "/" + match[2] + "/" + match[3] + " -" + match[4];
const page = (await taskSpace(Number(ECOUNT_SPACE))).page(ECOUNT_PAGE);
if (!new URL(await page.url()).hostname.endsWith(".ecount.com")) throw Error("ERP 화면 확인 필요");

async function inspect(select = false) {
  return page.evaluate(({ voucher, customer, select }) => {
    const tables = Array.from(document.querySelectorAll("table")).filter(t => t.offsetWidth);
    const matches = [];
    for (const table of tables) {
      const rows = Array.from(table.rows);
      const headers = rows.find(r => Array.from(r.cells).some(c => c.innerText.trim() === "일자-No."));
      if (!headers) continue;
      const fields = Array.from(headers.cells, c => c.innerText.replace(/\s+/g, ""));
      for (const row of rows) {
        const value = name => row.cells[fields.indexOf(name)]?.innerText.trim();
        if (value("일자-No.") === voucher) matches.push({ row, value });
      }
    }
    if (matches.length !== 1) throw Error("조회 목록에서 전표 한 건을 확인해야 합니다.");
    const { row, value } = matches[0];
    if (value("거래처명") !== customer ||
        value("담당팀") !== "매장" || value("출하창고")?.replace(/\s/g, "") !== "본사창고(안양)") {
      throw Error("거래처·팀·창고 불일치");
    }
    if (select && value("진행상태") !== "Ai") {
      const box = row.querySelector('input[type="checkbox"]');
      const selected = tables.flatMap(t => Array.from(t.querySelectorAll('input[type="checkbox"]:checked')));
      if (!box || selected.some(other => other !== box)) throw Error("다른 전표 선택 여부 확인 필요");
      box.setAttribute("data-yr-voucher", voucher);
    }
    return value("진행상태");
  }, { voucher, customer: ECOUNT_CUSTOMER, select });
}
await page.waitForSelector('role:link[name="' + voucher + '"]');
await inspect();
await page.click('role:link[name="' + voucher + '"]');
try {
  await page.waitForSelector('input[data-cid="emp_cd"][readonly]');
  const employee = await page.evaluate(() => Array.from(document.querySelectorAll('input[data-cid="emp_cd"]'))
    .filter(e => e.offsetWidth).map(e => e.value.trim()));
  if (employee.join("|") !== "002|김은선") throw Error("전표 최초담당자 불일치");
} finally {
  await page.click('role:button[name="닫기"]');
}
if (await inspect(true) !== "Ai") {
  const selector = 'input[data-yr-voucher="' + voucher + '"]';
  if (!await page.evaluate(s => document.querySelector(s)?.checked, selector)) await page.click(selector);
  const exact = await page.evaluate(s => {
    const checked = Array.from(document.querySelectorAll('table input[type="checkbox"]:checked')).filter(e => e.offsetWidth);
    return checked.length === 1 && checked[0].matches(s);
  }, selector);
  if (!exact) throw Error("선택 전표 확인 필요");
  await page.click('role:button[name="진행상태변경 "]');
  await page.evaluate(() => {
    const actions = Array.from(document.querySelectorAll('.dropdown-menu a'))
      .filter(a => a.offsetWidth && a.innerText.trim() === 'Ai');
    if (actions.length !== 1) throw Error("진행상태 Ai 메뉴 확인 필요");
    actions[0].setAttribute('data-yr-status-action','ai');
  });
  await page.click('.dropdown-menu a[data-yr-status-action="ai"]');
  await page.waitForFunction(v => Array.from(document.querySelectorAll("tr")).some(row =>
    Array.from(row.cells).some(c => c.innerText.trim() === v) &&
    Array.from(row.cells).some(c => c.innerText.trim() === "Ai")), voucher);
}
if (await inspect() !== "Ai") throw Error("ERP 진행상태 재조회 필요");
