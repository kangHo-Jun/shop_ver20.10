// Read the active Ecount list without initiating repeated browser downloads.
const task = await useTaskSpace("영림 자동 주문 검증");
const page = task.page(process.env.YR_PAGE);
if (!new URL(await page.url()).hostname.endsWith(".ecount.com")) throw Error("ERP host");
const fs = await import("node:fs/promises");
const pages = [];
let total = 1;
for (let n=1; n<=total; n++) {
  console.log("YR_STAGE=list-"+n);
  const current = await page.evaluate(() => {
    const nav = [...document.querySelectorAll(".wrapper-pagination")].find(e=>e.offsetWidth);
    const table = [...document.querySelectorAll("th")].find(e=>e.offsetWidth &&
      e.innerText.trim().startsWith("거래처코드"))?.closest("table");
    if (!nav || !table) throw Error("list unavailable");
    const fields = ["CUST.BUSINESS_NO","CUST.CUST_NAME","CUST_A11.CODE_DES","CUST_PRICE.CLASS_DES","CUST.CANCEL"];
    const rows = [...table.tBodies[0].rows].map(row=>fields.map(id=>{
      const cell = row.querySelector('td[data-columnid="'+id+'"]');
      if (!cell) throw Error("unexpected column");
      return cell.innerText.trim();
    }));
    return {number:Number(nav.querySelector("li.active a")?.innerText),
            total:Number(nav.innerText.match(/\/\s*(\d+)\s*$/)?.[1]),rows};
  });
  if (current.number!==n || !(current.total>0) || (n>1 && current.total!==total) ||
      !current.rows.length) throw Error("inconsistent page");
  total=current.total;
  pages.push(current);
  if(n===total) break;
  const first=current.rows[0][0];
  await page.evaluate(next=>{
    const nav=[...document.querySelectorAll(".wrapper-pagination")].find(e=>e.offsetWidth);
    const link=[...nav.querySelectorAll("li a")].find(a=>a.innerText.trim()===String(next))
       || nav.querySelector("li.next-page a");
    if (!link) throw Error("missing next page");
    link.click();
  }, n+1);
  await page.waitForFunction(({next,first})=>{
    const nav=[...document.querySelectorAll(".wrapper-pagination")].find(e=>e.offsetWidth);
    const code=[...document.querySelectorAll('td[data-columnid="CUST.BUSINESS_NO"]')].find(e=>e.offsetWidth);
    return Number(nav?.querySelector("li.active a")?.innerText)===next &&
      !!code?.innerText.trim() && code.innerText.trim()!==first;
  },{next:n+1,first},{timeout:12000});
}
await fs.writeFile(process.env.YR_OUTPUT,JSON.stringify(pages),{mode:0o600,flag:"wx"});
