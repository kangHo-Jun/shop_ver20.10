// Dedicated Ego Lite space for read-only duplicate checks and post-save status.
const label = "영림 자동 주문 검증";
const entry = (await listTaskSpaces()).find(s => s.name === label);
const task = entry ? await taskSpace(entry.id) : await taskSpace(label);
const page = (await task.pages()).slice(-1)[0] || task.page("p1");
if (!(await page.url()).includes(".ecount.com/ec")) {
  await page.goto("https://login.ecount.com/Login/KR/");
}
if (await page.evaluate(() => !!document.querySelector("#passwd"))) {
  if (new URL(await page.url()).hostname !== "login.ecount.com") throw Error("로그인 주소 확인 필요");
  const {execFileSync} = await import("node:child_process");
  for (const [selector, key] of [["#com_code","erp.company"],["#id","erp.username"],["#passwd","erp.password"]]) {
    const value = execFileSync("/usr/bin/security",["find-generic-password","-s","daesan.receivables.v1","-a",key,"-w"],{encoding:"utf8"}).trim();
    await page.fill(selector,value);
  }
  await page.click("#save");
}
await page.waitForSelector("#link_depth1_MENUTREE_000004",{timeout:25000});
if (process.env.YR_MODE === "customers") {
  if (!new URL(await page.url()).hostname.endsWith(".ecount.com")) throw Error("ERP host");
  await page.evaluate(() => {
    const link = [...document.querySelectorAll("a[id^=bookmark-]")].find(
      a => a.innerText.trim() === "거래처등록" && a.offsetWidth);
    if (!link) throw Error("거래처등록 바로가기 확인 필요");
    link.click();
  });
  await page.waitForFunction(() => [...document.querySelectorAll("th")].some(
    th => th.offsetWidth && th.innerText.trim().startsWith("거래처코드") &&
      th.closest("table").querySelectorAll("tbody tr").length > 0) &&
    [...document.querySelectorAll(".wrapper-pagination")].some(nav=>nav.offsetWidth &&
      nav.querySelector("li.active a")?.innerText.trim()==="1"));
  console.log("YR_CUSTOMER_PAGE="+page.label);
} else {
await page.click("#link_depth1_MENUTREE_000004");
await page.waitForSelector("#link_depth2_MENUTREE_000030");
await page.click("#link_depth2_MENUTREE_000030");
const reporting = process.env.YR_MODE === "report";
const menu = "#link_depth4_MENUTREE_" + (reporting ? "000496" : "000489");
if (!await page.evaluate(sel => !!document.querySelector(sel)?.offsetWidth,menu)) {
  await page.click("#link_depth3_MENUTREE_000185");
}
await page.click(menu);
if (reporting) {
  const tpl = 'button[data-item-key^="template_list"]';
  await page.waitForSelector(tpl);
  if (!await page.evaluate(s => Array.from(document.querySelectorAll(s)).some(b => b.offsetWidth && b.innerText.trim()==="영림 매입매칭 추출"),tpl)) {
    await page.click(tpl);
    await page.click("text=영림 매입매칭 추출");
  }
  // Mark the two visible date inputs so later actions are scoped to this search.
  await page.waitForFunction(()=>Array.from(document.querySelectorAll("input#day")).filter(e=>e.offsetWidth).length>=2);
  for (const [i,raw] of [process.env.YR_START, process.env.YR_END].entries()) {
    const [year,month,day]=raw.split("-");
    for (const [field,value] of [["year",year],["month",month],["day",day]]) {
      const attr="data-yr-date";
      const current=await page.evaluate(({field,i,attr})=>{
        const sel=field==="day"?"input#day":"button[data-id="+field+"]";
        const el=Array.from(document.querySelectorAll(sel)).filter(e=>e.offsetWidth)[i];
        el.setAttribute(attr,field+i);
        return (el.value || el.innerText).trim();
      },{field,i,attr});
      const sel="["+attr+"="+field+i+"]";
      if(field==="day"){await page.fill(sel,value);await page.press(sel,"Tab");}
      else if(current!==value){await page.click(sel);await page.click("text="+value);}
    }
  }
  await page.click('role:button[name="검색(F8)"]');
  await page.waitForSelector('role:button[name="Excel(화면)"]',{timeout:90000});
  const event=page.waitForEvent("download",{timeout:90000});
  await page.click('role:button[name="Excel(화면)"]');
  await (await event).saveAs(process.env.YR_OUTPUT);
} else {
  console.log("YR_PAGE=" + JSON.stringify({space:task.spaceId,page:page.label}));
}
}
