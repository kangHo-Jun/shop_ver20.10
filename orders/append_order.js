// Only edit the voucher selected by the worker's daily customer lookup.
const {space, page: label, slip, customer, lines} = process.env;
const match = /^(\d{4})(\d{2})(\d{2})-(\d+)$/.exec(slip);
if (!match || !lines.length) throw Error("추가 전표 정보 확인 필요");
const date = match.slice(1,4).join("/");
const voucher = date + " -" + match[4];
const page = (await taskSpace(Number(space))).page(label);
if (!new URL(await page.url()).hostname.endsWith(".ecount.com")) throw Error("ERP 주소 확인 필요");
const link = 'role:link[name="' + voucher + '"]';
const grid = 'table[data-yr-append-grid="1"]';

async function openVoucher() {
  await page.waitForSelector(link);
  await page.evaluate(({voucher,customer})=>{
    const rows = [...document.querySelectorAll("tr")].filter(r=>r.offsetWidth &&
      [...r.cells].some(c=>c.innerText.trim()===voucher));
    if (rows.length!==1) throw Error("주문번호 재확인 필요");
    const cells=[...rows[0].cells].map(c=>c.innerText.trim().replace(/\s+/g,""));
    if (!cells.includes(customer.replace(/\s+/g,"")) || !cells.includes("매장") ||
        !cells.includes("본사창고(안양)")) throw Error("전표 거래처·팀·창고 불일치");
  },{voucher,customer});
  await page.click(link);
  await page.waitForSelector('input[data-cid="emp_cd"][readonly]');
  await page.evaluate(({code, customer}) => {
    function values(cid) {
      return [...document.querySelectorAll('input[data-cid="'+cid+'"]')].filter(e=>e.offsetWidth).map(e=>e.value.trim());
    }
    if (values("cust").join("|") !== [code,customer].join("|") || values("emp_cd").join("|") !== "002|김은선") {
      throw Error("거래처 코드·전표 최초담당자 확인 필요");
    }
    const tables = [...document.querySelectorAll("table")].filter(t=>t.offsetWidth &&
      [...t.rows].some(r=>r.querySelector('td[data-columnid="prod_cd"]')?.innerText.trim()));
    if (tables.length !== 1) throw Error("품목 그리드 확인 필요");
    tables[0].setAttribute("data-yr-append-grid","1");
  }, {code: lines[0].CUST, customer});
}

async function contents() {
  return page.evaluate(selector => {
    const table=document.querySelector(selector);
    return [...table.tBodies[0].rows].map(row=>Object.fromEntries([...row.cells].map(c=>[c.dataset.columnid,c.innerText.trim()])))
      .filter(r=>r.prod_cd).map(r=>[r.prod_cd,r.prod_des,r.qty,r.price,r.supply_amt,r.vat_amt,r.remarks]);
  }, grid);
}

async function fillCell(key, field, value) {
  const cell = grid+' tbody tr[data-key="'+key+'"] td[data-columnid="'+field+'"]';
  // Tab may already have opened the editor. A second click can focus its lookup button.
  const input = cell + ' input[data-cid="'+field+'"]';
  if (!await page.evaluate(sel => !!document.querySelector(sel)?.offsetWidth, input)) {
    await page.click(cell);
  }
  await page.waitForSelector(input);
  await page.fill(input,String(value));
  await page.press(input,field==="prod_cd" ? "Enter" : "Tab");
}

function verifyRows(rows, original) {
  if (JSON.stringify(rows.slice(0,original.length))!==JSON.stringify(original) ||
      rows.length!==original.length+lines.length) throw Error("기존 품목 또는 추가 행 수 확인 필요");
  for (const [i,b] of lines.entries()) {
    const [code,name,...rest] = rows[original.length+i];
    const numeric = rest.slice(0,4).map(v=>Number(v.replace(/,/g,"")));
    if (code!==b.PROD_CD || name.replace(/\s/g,"")!==b.PROD_DES.replace(/\s/g,"") ||
        JSON.stringify(numeric)!==JSON.stringify([b.QTY,b.PRICE,b.SUPPLY_AMT,b.VAT_AMT].map(Number)) ||
        rest[4]!=="") throw Error("추가 품목·수량·단가·금액·적요 확인 필요");
  }
}

await openVoucher();
const original = await contents();
for (const b of lines) {
  if (b.CUST!==lines[0].CUST || b.IO_DATE!==date.replace(/\//g,"")) throw Error("일자·거래처 불일치");
  const key = await page.evaluate(selector=>{
    const empty=[...document.querySelector(selector).tBodies[0].rows].find(r=>{
      const cell=r.querySelector('td[data-columnid="prod_cd"]');
      return cell?.offsetWidth && !cell.innerText.trim();
    });
    if (!empty || !/^\d+$/.test(empty.dataset.key)) throw Error("추가할 빈 행 확인 필요");
    return empty.dataset.key;
  },grid);
  await fillCell(key,"prod_cd",b.PROD_CD);
  // Ecount replaces the edited row after the product lookup finishes.
  await page.waitForFunction(({grid,key,code}) =>
    [...document.querySelector(grid).rows].some(row =>
      row.dataset.key === key &&
      row.querySelector('td[data-columnid="prod_cd"]')?.innerText.trim() === code &&
      row.querySelector('td[data-columnid="prod_des"]')?.innerText.trim()
    ), {grid,key,code:b.PROD_CD}, {timeout:10000});
  await fillCell(key,"qty",b.QTY);
  await fillCell(key,"price",b.PRICE);
}
verifyRows(await contents(), original);
await page.click('role:button[name="저장(F8)"]');
await page.waitForFunction(()=>![...document.querySelectorAll('input[data-cid="emp_cd"][readonly]')].some(e=>e.offsetWidth));
await openVoucher();
try {
  verifyRows(await contents(), original);
} finally {
  await page.click('role:button[name="닫기"]');
}
