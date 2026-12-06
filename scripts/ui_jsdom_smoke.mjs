// 可选的前端 jsdom 冒烟：对运行中的服务验证真实 app.js 渲染与交互。
//
// 用法（jsdom 不在 requirements 中，需临时安装；勿在项目目录里装也行）：
//   mkdir -p /tmp/ui-check && cd /tmp/ui-check && npm install jsdom@24
//   node /workspace/scripts/ui_jsdom_smoke.mjs http://127.0.0.1:8000
//
// 覆盖：原档/参算条数、状态徽标、依据表与逐项来源芯片、冲突面板/暂停卡、
// 粘贴导入冲突档与坏档拒绝保态、重新分析、前端无未捕获错误。
import { JSDOM, VirtualConsole } from "jsdom";

const BASE = process.argv[2] || "http://127.0.0.1:8000";
let pass = 0, fail = 0;
const errors = [];
function check(name, cond, detail = "") {
  if (cond) { pass++; console.log("  PASS", name); }
  else { fail++; console.log("  FAIL", name, detail); }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, label = "condition", timeout = 20000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { const v = fn(); if (v) return v; } catch (e) {}
    await sleep(120);
  }
  throw new Error("timeout waiting for " + label);
}

// 准备：重置并载入样例（服务端状态）
await fetch(BASE + "/api/reset", { method: "POST" });
const sr = await fetch(BASE + "/api/sample", { method: "POST" });
check("API 载入样例", sr.ok);

const vc = new VirtualConsole();
vc.on("jsdomError", (e) => errors.push("jsdomError: " + (e.stack || e.message)));
vc.on("error", (...a) => errors.push("console.error: " + a.join(" ")));

const dom = await JSDOM.fromURL(BASE + "/", {
  runScripts: "dangerously",
  resources: "usable",
  virtualConsole: vc,
  beforeParse(window) {
    window.fetch = (input, init) => {
      const url = typeof input === "string" ? input : input.url;
      return globalThis.fetch(new URL(url, BASE).href, init);
    };
  },
});
const doc = dom.window.document;

try {
  await waitFor(() => doc.querySelector(".count-strip"), "count strip");
  await waitFor(() => doc.querySelectorAll("#records-area table.records-full tbody tr").length === 6,
    "6 record rows");
  await sleep(300); // 等首轮渲染与结果卡

  check("顶部馆数徽章", doc.querySelector("#branch-badge").textContent.includes("分馆 8 / 14"),
    doc.querySelector("#branch-badge").textContent);

  const rawNum = doc.querySelector(".count-raw .count-num").textContent.trim();
  const basisNum = doc.querySelector(".count-basis .count-num").textContent.trim();
  check("页面显示原档条数=6", rawNum === "6", rawNum);
  check("页面显示参算条数=5（≤/8）", basisNum.startsWith("5"), basisNum);
  check("统计条含“原档条数”标签", doc.body.textContent.includes("原档条数（全部抄件可查）"));
  check("统计条含“参算条数”标签", doc.body.textContent.includes("参算条数（核算依据"));

  const badges = Array.from(doc.querySelectorAll(".rec-status")).map((e) => e.textContent.trim());
  check("5 条“采用为依据”徽标", badges.filter((b) => b.includes("采用为依据")).length === 5, badges);
  check("1 条“相关·核对一致”徽标", badges.filter((b) => b.includes("相关")).length === 1, badges);

  const basisRows = doc.querySelectorAll(".basis-details tbody tr");
  check("核算依据表 5 行且含 OLD-01/OLD-05", basisRows.length === 5
    && doc.querySelector(".basis-details").textContent.includes("OLD-01")
    && doc.querySelector(".basis-details").textContent.includes("OLD-05"), basisRows.length);

  const readyCards = doc.querySelectorAll("#group-results .result-card.ready");
  check("初始 4 张可算结果卡", readyCards.length === 4, readyCards.length);
  const chips = Array.from(doc.querySelectorAll(".formula-terms .fterm-old"));
  check("推导式逐项来源芯片存在", chips.length >= 4, chips.length);
  const basisIds = new Set(["OLD-S01", "OLD-S02", "OLD-S03", "OLD-S04", "OLD-S05"]);
  const badSrc = chips.map((c) => c.dataset.sourceId).filter((id) => !basisIds.has(id));
  check("旧档推导芯片全部指向采用依据记录", badSrc.length === 0, badSrc);
  check("推导式文本含等号", Array.from(doc.querySelectorAll(".formula")).every((f) => f.textContent.includes("＝")));

  // 通过页面粘贴框导入冲突 CSV（走真实前端事件与渲染）
  const conflictCsv = [
    "记录编号,旧小计册次,所含分馆",
    "X1,100,甲馆;乙馆",
    "X2,200,甲馆;乙馆",
    "X3,100,甲馆;乙馆",
  ].join("\n");
  doc.querySelector("#csv-paste").value = conflictCsv;
  doc.querySelector("#btn-import-paste").click();
  await waitFor(() => doc.querySelector("#conflict-panel"), "conflict panel");
  await sleep(300);
  check("冲突面板渲染", doc.querySelector("#conflict-panel").textContent.includes("同名单"),
    doc.querySelector("#conflict-panel")?.textContent.slice(0, 120));
  check("冲突暂停提示渲染", doc.querySelector("#analysis-notice .pause-box") !== null);
  const pausedCards = doc.querySelectorAll("#group-results .result-card.paused");
  check("8 个样例组全部转为冲突暂停卡", pausedCards.length === 8, pausedCards.length);
  check("冲突原档行加红标记", doc.querySelectorAll("tr.row-conflict").length >= 2,
    doc.querySelectorAll("tr.row-conflict").length);
  const warnToast = Array.from(doc.querySelectorAll(".toast")).some((t) =>
    t.className.includes("warn") && t.textContent.includes("冲突"));
  check("冲突导入弹出警告 toast", warnToast);

  // 再粘贴坏 CSV：导入被拒，红色 toast，冲突面板仍在（现态未被替换）
  doc.querySelector("#csv-paste").value = "记录编号,旧小计册次,所含分馆\nBAD,abc,甲馆\n";
  doc.querySelector("#btn-import-paste").click();
  await waitFor(() => Array.from(doc.querySelectorAll(".toast.err")).some((t) => t.textContent.includes("CSV 解析失败")),
    "error toast");
  await sleep(200);
  check("坏 CSV 报错且冲突面板仍在（拒绝不替换现态）",
    doc.querySelector("#conflict-panel") !== null
    && doc.querySelector(".count-raw .count-num").textContent.trim() === "3");

  // 点击“重新分析”按钮不产生 JS 错误且仍正常渲染
  doc.querySelector("#btn-refresh").click();
  await sleep(600);
  check("重新分析后冲突面板仍在", doc.querySelector("#conflict-panel") !== null);

  await sleep(300);
  check("前端无未捕获 JS 错误", errors.length === 0, errors.join("\n"));
} catch (e) {
  fail++;
  console.log("  FAIL  harness exception:", e.stack);
} finally {
  dom.window.close();
}

console.log(`\n[ui-jsdom] PASS=${pass} FAIL=${fail}`);
process.exit(fail ? 1 : 0);
