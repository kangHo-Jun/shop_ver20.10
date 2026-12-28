// Use only the active-product list and the new product upload form.
const {space, page: label, codes, products} = process.env;
const p = (await taskSpace(space)).page(label);
if (!new URL(await p.url()).hostname.endsWith(".ecount.com")) throw Error("ERP host");
const search = 'input[placeholder="입력 후 [Enter]"]';
await p.waitForSelector(search);
if (products) {
  const data = Object.entries(products).map(([code,name]) => [name,code]);
  if (!data.length || data.flat().some(v => !v || /[\t\r\n]/.test(v))) throw Error("invalid product");
  if (await p.evaluate(()=>!!document.querySelector('#webUploader') && !document.querySelector('#webUploader').offsetWidth)) {
    await p.click('.footer .btn-toolbar-more');
  }
  // The expanded footer overlay intercepts pointer clicks on the uploader.
  await p.evaluate(()=>{
    const upload=document.querySelector('button#webUploader');
    if(!upload || upload.disabled || !upload.offsetWidth) throw Error("ERP product uploader unavailable");
    upload.click();
  });
  const first = 'td[data-key="0"][data-columnid="PROD_DES"]';
  await p.waitForSelector(first);
  await p.click(first);
  await p.keyboard.paste(data.map(row=>row.join("\t")).join("\n"));
  await p.waitForFunction(expected=>{
    const rows = [...document.querySelectorAll('td[data-columnid="PROD_DES"]')]
      .filter(c=>c.offsetWidth && c.innerText.trim())
      .map(c=>[c.innerText.trim(),c.nextElementSibling.innerText.trim()]);
    return JSON.stringify(rows)===JSON.stringify(expected);
  }, data, {timeout:8000});
  console.log("YR_STAGE=save");
  await p.click('role:button[name="저장(F8)"]');
  await p.waitForFunction(n=>document.body.innerText.replace(/\s/g,'').includes('성공:'+n+'건실패:0건'), data.length);
  await p.evaluate(()=>{
    const close=[...document.querySelectorAll("button")].filter(b=>b.offsetWidth && b.innerText.trim()==="닫기");
    if(close.length)close.at(-1).click();
  });
  await p.waitForTimeout(450);
  if(await p.evaluate(()=>document.body.innerText.includes('다시 작성')))await p.click('role:button[name="닫기"]');
} else {
  const found={};
  for (const code of codes) {
    await p.waitForTimeout(950);
    if (!code || /[\t\r\n]/.test(code)) throw Error("invalid product");
    // Wait for a fresh result grid, never interpret a slow search as absence.
    await p.fill(search,code);
    await p.evaluate(()=>{
      const table=[...document.querySelectorAll("table")].find(t=>t.offsetWidth && t.innerText.includes("품목코드") && t.innerText.includes("품목명"));
      if(!table)throw Error("no product list");
      const old=table.tBodies[0]?.rows[0];
      if(old)old.dataset.yrPrevious="1";
      if(document.body.innerText.includes("등록된 데이터가 없습니다."))throw Error("refresh product list");
    });
    await p.press(search,"Enter");
    await p.waitForFunction(code=>{
      const cells=[...document.querySelectorAll('td[data-columnid="sale003.prod_cd"]')].filter(c=>c.offsetWidth);
      return cells.some(c=>c.innerText.trim().toUpperCase()===code.toUpperCase()) ||
        (!cells.length && !document.querySelector("[data-yr-previous]") && document.body.innerText.includes("등록된 데이터가 없습니다."));
    },code,{timeout:6500});
    const row=await p.evaluate(code=>{
      const cells=[...document.querySelectorAll('td[data-columnid="sale003.prod_cd"]')].filter(c=>c.offsetWidth);
      const exact=cells.filter(c=>c.innerText.trim().toUpperCase()===code.toUpperCase());
      if(exact.length===1)return exact[0].nextElementSibling.innerText.trim();
      if(!cells.length && !document.querySelector("[data-yr-previous]") && document.body.innerText.includes("등록된 데이터가 없습니다."))return null;
      throw Error("product result");
    },code);
    if(row)found[code]={name:row,status:"active"};
    else if(code!==codes.at(-1)){
      await p.waitForTimeout(850);
      await p.evaluate(()=>[...document.querySelectorAll('a[id^=bookmark-]')].find(a=>a.offsetWidth&&a.innerText.trim()==="품목등록").click());
      await p.waitForSelector('td[data-columnid="sale003.prod_cd"]');
    }
  }
  console.log("YR_ITEMS="+JSON.stringify(found));
}
