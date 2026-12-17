const task = await useTaskSpace("영림 자동 주문 검증");
const page = task.page((await task.tabs()).slice(-1)[0].label);
if (!new URL(await page.url()).hostname.endsWith(".ecount.com")) throw Error("ERP host");
await page.waitForSelector("#group10outputExcel");
const download = page.waitForEvent("download", { timeout: 10000 });
await page.evaluate(() => document.querySelector("#group10outputExcel").click());
await (await download).saveAs(process.env.YR_OUTPUT);
