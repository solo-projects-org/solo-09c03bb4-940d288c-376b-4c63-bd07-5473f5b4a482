# 市图书馆借阅年报重编工作台

用 Flask 实现的网页工具：把“按不同分馆组合留下的旧小计”与“新年报各组的分馆名单”
放到同一套线性模型里，回答三件事——

1. 每个新年报组的小计，能否**只靠旧小计和已查回的各馆册次，用加减或有理数倍数**算出；
   算不齐的组明确标出“缺依据”。
2. 在用户勾选的“能查账分馆”中，求出使全部新组可算的**最少补查分馆名单**（≤14 馆）。
3. 录入查回册次时，校验旧小计与实查数能否同时来自**同一套非负整数分馆册次**；
   不能则**退回本次录入**，收下后自动收缩补查名单并显示新算出的组小计。

## 快速开始（Docker Compose，推荐）

```bash
docker compose up --build
# 浏览器打开 http://localhost:8000
```

容器启动后点击页面上的 **「载入补查样例」** 即可走完完整流程；
样例脚本与预期结果见 [`samples/补查样例操作说明.md`](samples/补查样例操作说明.md)。

- 端口：`8000`（可改 `docker-compose.yml` 的端口映射）。
- 状态保存在进程内存中；`docker compose restart` 不丢状态，`docker compose down` 后清空
  （点页面“清空重置”或 `POST /api/reset` 亦可）。
- 镜像基于 `python:3.12-slim`，依赖见 `requirements.txt`（Flask；PuLP+CBC 做整数可行性求解，
  缺失时自动回退到内置纯标准库精确求解器）。

## 本地开发运行（无 Docker）

```bash
python3 -m pip install -r requirements.txt   # 仅做网页/测试时至少需要 Flask
python3 run.py                               # http://localhost:8000
```

测试与冒烟：

```bash
scripts/run_tests.sh          # 30 个 unittest：数学引擎 + Flask API 全流程 + 随机性质
scripts/smoke_test.sh         # 对已运行的服务做 24 项关键操作断言
```

交付核对与实测记录见 [`docs/交付说明.md`](docs/交付说明.md)。

## 使用流程（网页五步）

1. **导入旧档 CSV**：上传或粘贴。长表三列 `记录编号,旧小计册次,所含分馆`，
   分馆用 `; ； 、 | , ， / + &` 或换行分隔；兼容 UTF-8/GBK 与分馆宽表（1/0、√/×）。
   可下载模板与样例。导入会替换旧档并清空旧录入。
2. **填写新年报各组名单**：新建组、勾选分馆、补充名单外馆名、改名、删除；
   全表分馆数硬上限 14。
3. **勾选能查账的分馆**：只有勾选馆可录入原账册次；支持全选/全不选。
4. **查看分析**：每组显示「可算出 + 册次 + 有理组合推导式」或「缺依据」；
   顶部给出最少补查名单（勾选范围内）与不限勾选的理想方案对照；
   勾选不足以覆盖时点名还需开放查账的馆。
5. **录入查回册次**：逐馆输入非负整数；服务端做有理数相容 + 非负整数可行性校验，
   失败返回 `409 entry_rejected` 且状态不变；成功后名单与结果即时刷新，可撤销录入。

## HTTP API 摘要

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/state` | 全量状态 + 分析结果 |
| POST | `/api/reset` | 清空 |
| POST | `/api/sample` | 载入补查样例（8 馆/6 旧小计/8 新组/4 勾选） |
| GET | `/api/template.csv` | 下载 CSV 模板 |
| GET | `/api/sample.csv` | 下载样例 CSV |
| POST | `/api/import` | multipart `csv` 文件，或 JSON `{"csv_text": "..."}` |
| POST | `/api/groups` | 新建组 `{name, branches[]}` |
| PUT | `/api/groups/<id>` | 修改组 |
| DELETE | `/api/groups/<id>` | 删除组 |
| POST | `/api/checkable` | 设置可查账勾选 `{branches[]}` |
| POST | `/api/entries` | 录入 `{branch, value}`；冲突 → 409 |
| DELETE | `/api/entries/<branch>` | 撤销录入 |

## 数学口径（实现见 `app/solver.py`）

设分馆册次向量 `x ∈ ℤ≥0ⁿ`（n≤14）。旧档第 j 条为 `r_j·x = b_j`（r_j 为 0/1 向量），
录入 k 馆册次等价于加单位等式 `e_k·x = v`；新组 g 小计为 `q_g·x`。

- **可算判定**：`q_g` 在等式系数行的有理张成空间中（精确 Fraction 高斯消元），
  并取回一组有理系数 `c`，页面展示 `Σ c_j·b_j` 的加减/有理数倍数式。
- **最少补查**：取基矩阵零空间的整数基 Z，把组向量与候选馆向量投影为签名；
  按子集基数从小到大枚举 ≤2¹⁴ 个候选子集，用整数秩判定覆盖，返回最小集合；
  同时计算不限勾选的理想方案。
- **录入一致性**：先判有理相容；再求 `x∈ℤ≥0ⁿ` 解。优先 PuLP/CBC 整数规划
  （结果再做精确整数终检），无 PuLP 时使用内置双引擎：RREF 参数化 + 自由变量
  区间/同余传播 DFS（自由维小）与原等式求和传播 MRV 完备 DFS（自由维大），
  另有贪心构造快速找见证。任何引擎都不接受未通过精确校验的录入。

## 目录结构

```
app/
  server.py          Flask 路由与应用工厂
  store.py           线程安全状态、业务动作、分析编排、见证缓存
  csvio.py           CSV 解析（长表/宽表、编码、表头别名）与模板
  solver.py          有理线性代数、整数可行性、最少补查子集
  templates/index.html   单页工作台
  static/app.css、app.js 原生前端（无构建步骤、无外部 CDN）
tests/               unittest：solver 数学测试 + Flask API 全流程（28 项）
scripts/             run_tests.sh、smoke_test.sh/.py（在线 24 项断言）
samples/             补查样例 CSV 与操作说明
docs/                交付说明
Dockerfile、docker-compose.yml、requirements.txt
run.py               容器/本地入口
```

## 说明与边界

- 工具面向单馆单机/内网演示与核对，状态为进程内存态、单进程运行；未做登录鉴权。
- 馆名以 CSV/名单中的文本为准，去重与排序按首次出现；总数超过 14 会被拒绝。
- 前端为原生 JS，无需 npm 构建；页面不依赖任何外部 CDN，离线可用。
