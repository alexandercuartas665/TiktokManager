const { chromium } = require("playwright");

function logStep(name, value) {
  console.log(`[STEP] ${name}: ${value}`);
}

async function waitForTraceChange(locator, timeoutMs = 30000) {
  const start = Date.now();
  const initial = (await locator.textContent()) || "";
  while (Date.now() - start < timeoutMs) {
    const current = (await locator.textContent()) || "";
    if (current.trim() && current !== initial) {
      return current;
    }
    await locator.page().waitForTimeout(500);
  }
  return (await locator.textContent()) || "";
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const jsErrors = [];
  page.on("pageerror", (err) => jsErrors.push(String(err)));

  try {
    await page.goto("http://127.0.0.1:8010/", { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(1500);
    logStep("title", await page.title());

    await page.click("a.sidebar-link[onclick=\"showSection('settings')\"]");
    await page.waitForSelector("#tiktok-business-client-key", { timeout: 20000 });
    await page.waitForTimeout(1500);

    const bizAppId = (await page.inputValue("#tiktok-business-client-key")).trim();
    const bizBusinessId = (await page.inputValue("#tiktok-business-business-id")).trim();
    logStep("prefilled_app_id", bizAppId || "(empty)");
    logStep("prefilled_business_id", bizBusinessId || "(empty)");

    await page.click("button[onclick=\"saveAllSettings()\"]");
    await page.waitForTimeout(1200);
    logStep("settings_save", "clicked");

    await page.click("button[onclick=\"testConnection('tiktok-business')\"]");
    await page.waitForTimeout(2500);
    const statusText = ((await page.textContent("#status-tiktok-business")) || "").trim();
    logStep("tiktok_business_status", statusText || "(empty)");

    await page.click("a.sidebar-link[onclick=\"showSection('videos')\"]");
    await page.waitForSelector("#videos-trace-output", { timeout: 15000 });
    await page.click("button[onclick=\"syncTikTokVideos()\"]");
    const videosTrace = await waitForTraceChange(page.locator("#videos-trace-output"), 45000);
    logStep("videos_trace_first_lines", videosTrace.split("\n").slice(0, 8).join(" | "));

    await page.click("a.sidebar-link[onclick=\"showSection('inbox')\"]");
    await page.waitForSelector("#sync-trace-output", { timeout: 15000 });
    await page.click("button[onclick=\"syncTikTokBusinessInboxComments()\"]");
    const inboxTrace = await waitForTraceChange(page.locator("#sync-trace-output"), 45000);
    logStep("inbox_trace_first_lines", inboxTrace.split("\n").slice(0, 10).join(" | "));

    await page.screenshot({ path: "data/ui-e2e-playwright.png", fullPage: true });
    logStep("screenshot", "data/ui-e2e-playwright.png");

    if (jsErrors.length > 0) {
      logStep("js_errors", jsErrors.join(" || "));
    } else {
      logStep("js_errors", "none");
    }
  } finally {
    await context.close();
    await browser.close();
  }
}

run().catch((err) => {
  console.error("[E2E_ERROR]", err);
  process.exit(1);
});
