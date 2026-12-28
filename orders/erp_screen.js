// Dedicated Ego Lite space for read-only duplicate checks and post-save status.
const label = "영림 자동 주문 검증";
const entry = (await listTaskSpaces()).find(s => s.name === label);
const task = entry ? await taskSpace(entry.id) : await taskSpace(label);
// Never probe the DOM of a timed-out renderer before switching tabs.
// The worker sets YR_RECOVER only once per read, never on a write.
const replaceReport = process.env.YR_RECOVER && process.env.YR_MODE === "report";
const pages = await task.pages();
const previous = pages.at(-1);
if (replaceReport && pages.length >= 5) throw Error("YR_REPORT_TAB_LIMIT");
const page = replaceReport ? await task.newPage() : previous || task.page("p1");
if (process.env.YR_RECOVER && process.env.YR_MODE!=="report" && (await page.url()).includes(".ecount.com/ec")) {
  await page.reload({timeout:20000});
}
if (!(await page.url()).includes(".ecount.com/ec")) {
  await page.goto("https://login.ecount.com/Login/KR/");
}
if (await page.evaluate(() => /인증번호|추가 인증|보안코드/.test(document.body.innerText) && !document.querySelector("#link_depth1_MENUTREE_000004"))) throw Error("YR_AUTH_REQUIRED");
if (await page.evaluate(() => !!document.querySelector("#passwd"))) {
  if (new URL(await page.url()).hostname !== "login.ecount.com") throw Error("로그인 주소 확인 필요");
  const {execFileSync} = await import("node:child_process");
  for (const [selector, key] of [["#com_code","erp.company"],["#id","erp.username"],["#passwd","erp.password"]]) {
    const value = execFileSync("/usr/bin/security",["find-generic-password","-s","daesan.receivables.v1","-a",key,"-w"],{encoding:"utf8"}).trim();
    await page.fill(selector,value);
  }
  await page.click("#save");
}
try {
  await page.waitForSelector("#link_depth1_MENUTREE_000004",{timeout:40000});
} catch (err) {
  if(await page.evaluate(()=>/인증번호|추가 인증|보안코드/.test(document.body.innerText)))throw Error("YR_AUTH_REQUIRED");
  throw err;
}
if (process.env.YR_MODE === "items") {
  await page.evaluate(()=>{
    const link=[...document.querySelectorAll("a[id^=bookmark-]")].find(a=>a.offsetWidth && a.innerText.trim()==="품목등록");
    if(!link)throw Error("no product bookmark");
    link.click();
  });
  await page.waitForFunction(()=>document.title.includes("품목등록") && document.body.innerText.includes("품목코드") && [...document.querySelectorAll('td[data-columnid="sale003.prod_cd"]')].some(e=>e.offsetWidth));
  console.log("YR_PAGE="+JSON.stringify({space:task.spaceId,page:page.label}));
} else if (process.env.YR_MODE === "customers") {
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
const menu = "#link_depth4_MENUTREE_" + (reporting ? "000496" : process.env.YR_MODE==="new" ? "000488" : "000489");
if (!await page.evaluate(sel => !!document.querySelector(sel)?.offsetWidth,menu)) {
  await page.click("#link_depth3_MENUTREE_000185");
}
// On first login or a stalled report, mounting the order list first
// initializes the sales module. Reloading the empty report alone can hang.
if (reporting) {
  await page.click("#link_depth4_MENUTREE_000489");
  await page.waitForFunction(()=>document.title.includes("주문서조회") &&
    document.body.innerText.includes("진행상태변경"), null, {timeout:20000});
}
await page.click(menu);
if (reporting) {
  const tpl = 'button[data-item-key^="template_list"]';
  await page.waitForSelector(tpl,{timeout:16000});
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
      else if(current!==value){
        await page.click(sel);
        // The other date may already display the same month or year.
        const option = await page.evaluate(value=>{
          const items = [...document.querySelectorAll('li[data-item-key="layer_item"] a')]
            .filter(el=>el.offsetWidth && el.innerText.trim()===value);
          if(items.length!==1)return false;
          items[0].setAttribute("data-yr-option","current");
          return true;
        },value);
        if(!option)throw Error("ERP date option unavailable");
        await page.click('[data-yr-option="current"]');
        await page.evaluate(()=>document.querySelectorAll('[data-yr-option]').forEach(el=>el.removeAttribute("data-yr-option")));
      }
    }
  }
  const dates=await page.evaluate(()=>[0,1].map(i=>['year','month','day'].map(field=>{
    const el=Array.from(document.querySelectorAll('[data-yr-date="'+field+i+'"]')).find(e=>e.offsetWidth);
    return (el?.value || el?.innerText || '').trim().padStart(2,'0');
  }).join('-')));
  if(dates[0]!==process.env.YR_START || dates[1]!==process.env.YR_END)throw Error("ERP date verification failed");
  await page.click('role:button[name="검색(F8)"]');
  await page.waitForSelector('role:button[name="Excel(화면)"]',{timeout:90000});
  const event=page.waitForEvent("download",{timeout:90000});
  await page.click('role:button[name="Excel(화면)"]');
  await (await event).saveAs(process.env.YR_OUTPUT);
  // The third attempt reuses the replacement tab if its first export was slow.
  const stale = replaceReport ? previous : process.env.YR_REPORT_RETRY ? pages.at(-2) : null;
  if (stale && stale.label !== page.label) {
    // Clean up only our read-only report. Never close a draft or a user tab.
    try {
      const old = (await task.tabs()).find(t => t.label === stale.label);
      if (old?.openedBy === "agent" && old.title === "주문서현황" &&
          new URL(old.url).hostname.endsWith(".ecount.com")) await stale.close();
    } catch (_) {
      console.log("YR_REPORT_CLEANUP_PENDING");
    }
  }
} else {
  console.log("YR_PAGE=" + JSON.stringify({space:task.spaceId,page:page.label}));
}
}
