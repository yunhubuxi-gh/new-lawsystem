# 后端服务（毕业设计改造版 · 阶段一）

面向《基于Python的中小企业合同智能审查系统的设计与实现》的后端工程。
本阶段交付 **可运行的系统骨架 + 完整审查链路**，算法内核零改动。

---

## 一、已实现范围

| 模块 | 内容 | 状态 |
|---|---|---|
| 数据层 | MySQL 8.0，16 张表，SQLAlchemy 2.0 声明式模型，Alembic 版本化迁移 | ✅ |
| 存量迁移 | 3,239 条法条 / 15 部法律从 JSON 迁入 MySQL，幂等、可校验 | ✅ |
| 认证 | JWT 双令牌（access 30min / refresh 7d，刷新即轮换）、bcrypt(rounds=12)、登录失败锁定 | ✅ |
| 权限 | RBAC 三角色（ADMIN / ENTERPRISE / INDIVIDUAL），接口级依赖注入，越权 403 | ✅ |
| 合同审查 | 提交→异步执行→轮询进度→落库→取报告→导出 docx，真实链路已跑通 | ✅ |
| 可观测性 | trace_id 全链路贯穿、轮转日志、慢请求告警、`/system/perf` 环节耗时诊断 | ✅ |
| 统一响应 | `{code, message, data, trace_id}` + 10 个业务错误码 | ✅ |
| 测试 | 77 个用例（认证 / RBAC / 审查链路 / 落库映射 / 导出 / 咨询文书合规 / 统计 / 查询扩展 / 知识库 / 法条解析），默认不消耗模型额度 | ✅ |

已完成：咨询（B/E）、文书生成（C）、合规体检（D）、工作台统计 4 组共 11 个接口；
知识库管理 7 个接口（`/kb/laws` 列表、`/kb/laws/{id}` 详情、`/kb/articles` 列表、
`/kb/articles/{id}` 详情、`/kb/search` 混合检索、`/kb/laws/import` 导入、`/kb/reindex` 重建索引）。
查询类对登录用户开放，导入与重建仅 ADMIN。合计 36 个接口（认证 7 / 审查 8 / 辅助 11 / 知识库 7 / 系统 3）。

前端 `frontend-vue/`（Vue + Vite + Element Plus）11 页全部完成：登录、注册、主布局、工作台、
合同审查提交、审查任务列表、审查结果（双栏 + 法条依据 + 导出）、法律咨询、文书生成、
合规体检、知识库（法律库 / 混合检索 / 导入与重建索引），`npm run build` 通过。
尚未实现（下一阶段）：Celery 独立 worker；用户管理页；检索调试台。

接口前缀统一为 `/api/v1/<模块>`：`auth` / `review` / `assist` / `kb` / `system`，分页接口一律返回
`{code, message, data:{total, page, page_size, items}}`。

---

## 二、快速启动

前置：Python 3.11+（本机 3.13 已验证）、MySQL 8.0。

```bash
cd backend

# 1. 建虚拟环境并装依赖（首次约 2 分钟）
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt

# 2. 配置环境变量（已有 .env，按需改数据库口令与大模型密钥）
#    DB_HOST / DB_PASSWORD / LLM_API_KEY 三项是必须确认的

# 3. 建库
mysql -uroot -p -e "CREATE DATABASE IF NOT EXISTS legal_review \
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"

# 4. 建表（16 张表 + 版本记录）
.venv/Scripts/alembic upgrade head

# 5. 初始化角色与管理员（admin / admin123456，登录后立即改）
.venv/Scripts/python -m scripts.seed

# 6. 迁移存量法条（129 部 / 10691 条，可重复执行）
.venv/Scripts/python -m scripts.migrate_json_to_mysql
.venv/Scripts/python -m scripts.migrate_json_to_mysql --verify

# 7. 起服务
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
```

打开 http://127.0.0.1:8000/docs 看接口文档。

### 可选：把审查任务交给独立 worker

默认不需要任何中间件——审查任务在接口进程的线程池里跑，一条命令就能演示。
需要把长任务从接口进程剥离时，配上 broker 即可切换，**业务代码一行都不用改**：
两种模式共用同一个任务体 `review_service.run_task_entry`。

```bash
# .env 里加两行；不配就退回线程池
CELERY_BROKER_URL=redis://127.0.0.1:6379/9
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/10

# 另开终端起 worker（Windows 必须 --pool=solo）
.venv/Scripts/celery -A app.tasks.celery_app.celery_app worker --pool=solo -l info

# 自检：确认消息真的被另一个进程消费了
.venv/Scripts/python scripts/celery_smoke.py
```

实测踩到的三个坑，写在这里省得重复排查：

- **Redis 要 5.0 以上。** 本机那套 3.0.504 能连上但跑不动：kombu 建队列绑定时先在脚本里取
  `TIME`，随后写 `ZADD`，Redis 3.0 会报 `Write commands not allowed after non deterministic commands`。
- **redis-py 用 6.x。** 8.x 默认 RESP3，握手先发 `HELLO`，老 Redis 回 `unknown command 'HELLO'`；
  而 5.x 会被 kombu 5.7 拒绝（硬性要求 >= 6.1）。`requirements.txt` 已锁 `>=6.1,<7`。
- **broker 投递失败会自动回退线程池**，任务不会卡在 PENDING。

没有 Redis 也能验证整条链路：把 broker 换成 `sqla+sqlite:///./celery_smoke.db` 即可。
实测（2026-11-16）：接口进程只打印「任务 24 已投递到 Celery」，worker 进程独立完成
检索 → 审查 → Guard 校验，17.3 秒返回 `ok`，任务状态落库为 SUCCESS。

---

## 三、常用命令

```bash
# 测试（默认跳过需要真实模型的用例）
.venv/Scripts/python -m pytest
.venv/Scripts/python -m pytest -m integration   # 真模型端到端，会消耗额度

# 覆盖率
.venv/Scripts/python -m pytest --cov=app --cov-report=term-missing

# 改表结构后生成迁移
.venv/Scripts/alembic revision --autogenerate -m "描述"
.venv/Scripts/alembic upgrade head
```

---

## 四、目录结构

```
backend/
├── app/
│   ├── main.py            应用入口（中间件、异常、路由装配）
│   ├── core/              配置、日志、安全、缓存、异常、统一响应、依赖注入
│   ├── db/                引擎、会话、基类
│   ├── models/            16 张表的 ORM 模型（sys / kb / biz）
│   ├── schemas/           Pydantic 请求与响应模型
│   ├── api/v1/            auth / review / system
│   ├── services/          业务编排：审查、上传、审计、法条解析、进度钩子
│   ├── agents/            多智能体兼容层（转出项目根 multi_agents）
│   ├── rag/               检索兼容层（转出项目根 legal_rag）
│   └── parsers/           解析兼容层（转出项目根 document_parse）
├── alembic/               迁移脚本
├── scripts/               seed / 存量迁移
└── tests/                 52 个用例
```

> 毕业设计文档（开题审查意见、方案评估、建表脚本、改前备份）不在 backend 内，
> 统一放在 **项目根目录 `docs/`**，见 `../../README.md` 的目录导航。

### 关于 `agents` / `rag` / `parsers` 三个兼容层

原有 `multi_agents/`、`legal_rag/`、`document_parse/`、`config.py` 全部保留在项目根目录，**一个文件都没有移动或修改**。`backend/app` 下的三个包只是按新架构路径重新导出（`from app.agents import RouterAgent`）。

这样做的原因：
- 存量算法（检索融合、Guard 双通道、智能体编排）是项目最值钱的资产，改造期间必须保持可运行；
- 旧 Streamlit 前端、旧测试、旧脚本继续能用，不会「整好一处崩一片」；
- 新架构的 import 路径立刻成立，论文可以按 `app/agents`、`app/rag` 描述结构。

物理搬迁留到功能全部迁移完成、旧前端正式下线时再做。这在工程上叫渐进式重构（Strangler Pattern），答辩时可以作为一个设计决策讲。

---

## 五、与《改造实施方案》的四处偏差

实施中发现四处需要修正，已在代码中处理，论文里请按实际写：

| 项 | 方案原文 | 实际实现 | 原因 |
|---|---|---|---|
| 相关性得分字段 | `DECIMAL(5,4)` | `DECIMAL(8,4)` | (5,4) 最大 9.9999，重排 logit 常超过 10，会写入失败 |
| 密码库 | passlib + bcrypt<4.1 | 直接用 bcrypt | passlib 1.7.4 与 bcrypt 4.1+ 不兼容且已停维护 |
| 任务表外键 | 仅索引 | 补 `fk_task_user` | 主表缺外键则 E-R 图关系不成立 |
| 知识库缺口 | 「缺民法典」 | 民法典已在库（1260 条） | 原判断基于过时扫描，见项目根 `docs/02-改造方案评估与优化.md` |

**论文附录的建表语句请用项目根 `docs/schema.generated.sql`**（从真实库导出，16 张表），不要用桌面那份 `schema.sql`。

---

## 六、已验证的事实（可直接写进论文）

2026-11-16 实测：

- 16 张表在 MySQL 8.0 建成，`alembic upgrade head` 一次通过；
- 3,239 条法条迁移完成，随机抽 20 条比对条号与正文，**不一致 0 条**；
- 同一批数据重复迁移，新增 0 条（幂等成立）；
- 真实合同（房屋租赁，1,842 字）审查：11 条条款、高 3 / 中 6 / 低 2、公平性 D、Guard PASSED、耗时 44.6 秒；
- 9 条法条引用成功解析到 `kb_article` 主键（民法典第 497、712、585 条等），DB 与向量库的 m:n 关系闭合；
- 52 个测试用例全绿，默认不触发真实模型调用。

---

## 检索优化（修复"答不到点子上"）

### 问题
实测提问「干了两年没签劳动合同被辞退，能要什么赔偿」，Top 结果落在《公司法》第二百三十四条（清算组职权），
模型只能回答"无法得出结论"。**原因不是权重参数，而是三个语义组件全部降级**：

| 组件 | 期望 | 实际 |
|---|---|---|
| 嵌入模型 | BAAI/bge-large-zh-v1.5 | `hash` 伪向量（后端 venv 缺 torch / sentence-transformers） |
| 向量库 | ChromaDB | `numpy(降级)` |
| 重排模型 | bge-reranker-base | 未加载 |

即系统实际只跑 jieba 分词 + BM25，纯字面匹配。而用户说的是"没签劳动合同被辞退"，
法条写的是"未订立书面劳动合同""违法解除"，**没有一个共同长词**。

### 方案（`legal_rag/query_expand.py`，可 `QUERY_EXPAND=0` 完全回退）
1. **停用词剔除**：用 jieba 分词后过滤语气词与提问词（中文无空格，`str.split()` 无效，这是踩过的坑）；
2. **口语→法言法语映射**：24 组场景词典，如「辞退→解除劳动合同 违法解除 经济补偿 赔偿金」；
3. **领域偏置**：同领域法条乘 1.35 加分（`DOMAIN_BONUS`）；民法典按**编**精确匹配
   （`民法典|合同编`），避免 1260 条整体加权而互相淹没；用加分而非硬过滤，跨领域提问不漏召回。

### 效果（`scripts/eval_rag.py`，纯 BM25 环境下的实测）

| 评测集 | 条数 | Hit@6（关 / 开） | Recall@12（关 / 开） | MRR（关 / 开） |
|---|---|---|---|---|
| 调参集 | 10 | 40% / 100% | 25% / 61% | 0.325 / 0.742 |
| 短查询集 | 5 | 0% / 80% | 0% / 50% | 0.000 / 0.417 |
| 盲测集 | 5 | 40% / 100% | 40% / 100% | 0.107 / 0.840 |
| 全集 | 25 | 24% / 96% | 18% / 70% | 0.151 / 0.718 |

> 口径与论文表 5-4 一致：「关」为 `QUERY_EXPAND=0` 的纯 BM25 检索，「开」为启用查询扩展。
> 增益主要来自排序改善（全集 Hit@6 24% → 96%），Recall@12 仅 18% → 70%；
> 盲测集 5 条在结果出来前未查看，开启后同样达到 100%，说明增益不是调参调出来的。
> **边界**：这是纯 BM25 环境下的效果，未覆盖场景仍需向量检索，而当前环境向量已降级。启用方式见下。

### 启用真正的向量检索（网络条件好的时候做，一次即可）
```bash
cd backend
.venv/Scripts/python.exe -m pip install torch sentence-transformers   # 约 250MB
.venv/Scripts/python.exe -m scripts.eval_rag                          # 看向量后端是否变为 bge-large-zh
```
模型权重已在 `~/.cache/huggingface/hub`（bge-large-zh-v1.5、bge-reranker-base），**无需再下载模型**。
装完首次启动会重建 10691 条向量（CPU 约 20–50 分钟），之后走缓存。
本次尝试安装时清华源对大文件返回 403、官方源与阿里云均超时，故仍是降级状态。

---

## 合同审查端到端评测（方案表 9-2 的 E3）

```bash
.venv/Scripts/python.exe scripts/check_eval_data.py        # 标注集自检（anchor 是否能定位）
.venv/Scripts/python.exe scripts/eval_review.py            # 跑全量 12 份，已有结果自动跳过
.venv/Scripts/python.exe scripts/eval_review.py --realign  # 不调用模型，按新对齐规则重算
```

### 标注集性质（写论文时必须原样披露）

`scripts/eval_data/contracts.py`，12 份**自建合成**合同，买卖 / 租赁 / 劳动 / 借款各 3 份，
合计 **111 个标注点**（高 43 / 中 52 / 低 16）。合同正文按中小企业常见模板句式撰写，
风险点为人为植入，每个风险点都能对应到现行法条。

因此本集测的是「系统能否识别已植入的典型风险」，属于受控条件下的召回能力，
**不等于真实合同分布下的泛化精度**。与方案要求的「每份 20 点、合计 240 点」有差距，
差距原因是单份合同 10–14 条的规模限制，未为凑数虚标。

### 指标口径

| 指标 | 定义 |
|---|---|
| 严格召回 | 风险等级与人工标注完全一致 |
| 相邻召回 | 等级一致，或仅相差一级（部分正确） |
| 宽松召回 | 只要被判为任一风险等级即算命中 |
| 误报率 | 判为高/中风险、但未对应任何标注点的条款 / 全部判为高/中风险的条款 |
| 法条可溯源率 | 证据中能解析到 `kb_article` 主键的条数 / 全部证据条数 |

分三档而不是只报一个数，是为了区分「等级判偏」和「完全没识别」——
前者是阈值问题，后者才是能力问题。

### 实测结果（`scripts/eval_out/e3_aggregate_20261116_1527.csv`）

| 范围 | 合同 | 标注点 | 严格召回 | 相邻召回 | 宽松召回 | 误报率 | 可溯源 | 均时延 |
|---|---|---|---|---|---|---|---|---|
| 全部 | 12 | 111 | 56.8% | **90.1%** | 91.0% | **4.7%** | **100%** | 16.4s |
| 买卖 | 3 | 30 | 53.3% | 86.7% | 86.7% | 5.0% | 100% | 13.1s |
| 租赁 | 3 | 27 | 51.8% | 92.6% | 92.6% | 4.5% | 100% | 12.6s |
| 劳动 | 3 | 29 | 65.5% | 89.7% | 93.1% | 4.0% | 100% | 27.5s |
| 借款 | 3 | 25 | 56.0% | 92.0% | 92.0% | 5.6% | 100% | 12.2s |

对照方案表 9-1 的目标值：误报率 ≤25%（实测 4.7%）、平均时延 ≤60s（实测 16.4s）、
法条可溯源率 100%（实测 100%），三项全部达标。

> 时延口径说明：C11 因命中报告缓存耗时 0.5s，会拉低均值；剔除该样本后首次运行均值为 17.8s，
> 论文里采用 17.8s 更严谨。

### 误差分析（10 个漏检的去向）

| 性质 | 数量 | 说明 |
|---|---|---|
| 低风险条款未列入 | 5 | C03 第三条/第十一条、C06 第五条、C10 第一条/第六条——系统不为建议性条款单列风险，属合理取舍 |
| 中风险漏检 | 4 | C01 第六条（违约金封顶 5%）、C01 第七条（日万分之零点五）、C04 第三条（年递增 8%）、C09 第一条（保密范围单方认定） |
| **高风险漏检** | **1** | **C08 第一条：劳务派遣用于生产线等主营岗位，违反「三性」要求**——这是最需要修补的一类 |

### 过程中修掉的两个真实缺陷

1. **法条证据整条丢失**：`_persist_result` 只按「法律名 + 条号」解析，模型只回传条文原文时
   解析全落空，`biz_review_evidence` 一行不写，法条可溯源率实测为 0%。
   修法：`ArticleResolver.resolve_by_text()` 按法条原文反查 `kb_article`（去空白后 LIKE，由长到短重试，
   命中多条即判无解，宁缺勿错）。修复后可溯源率 0% → 100%。
2. **评测对齐低估系统**：模型会改写条款原文，纯锚点匹配会把「识别正确」误记为漏检。
   修法：锚点匹配失败时按 `position` 里的条号兜底（仅 2/111 走该路径，已逐条人工核对）。
   修正后相邻召回 82.9% → 90.1%。

`tests/test_article_resolver.py` 7 项用例覆盖上述解析逻辑（含跨换行、剥离条号前缀、短文本拒绝、缓存）。

---

## 防幻觉消融实验（方案表 9-2 的 E2）

```bash
.venv/Scripts/python.exe scripts/eval_guard.py --audit-only                        # ON 组，零成本
.venv/Scripts/python.exe scripts/eval_guard.py --guard-off --only C01 C04 C07 C10  # OFF 组
```

### 指标为什么不是「正文引用错误率」

实测发现报告正文**根本不写条号**：`risk_interpretation` 和 `suggestion` 只讲道理，
法条依据以结构化字段 `evidences` 挂在条款下，由检索结果填充。也就是说模型没有
「自由书写法条」的通道，这是系统在结构层面的第一道防幻觉。

因此审计对象改为 `evidences`：

| 指标 | 定义 |
|---|---|
| 证据覆盖率 | 至少挂了一条证据的高/中风险条款 / 全部高/中风险条款 |
| 证据可溯源率 | 能在 `kb_article` 找到对应记录的证据 / 全部证据 |
| 查无条号 | 法律名与条号在知识库中均查不到的编造证据 |

### 对照组做法（不改源码）

在评测进程内把 `GuardCheckAgent.check`、`programmatic_check`、`PostGuardAgent.check`
替换为恒通过，并禁用报告缓存。`multi_agents/` 源码一行未动。

> 踩坑记录：第一次跑对照组时数字与 ON 组完全一致，原因是沿用了 E3 的报告缓存
> （缓存键是合同正文 hash，与任务幂等键无关），第二次又撞上 `submit_task` 的
> 24 小时幂等。两次都以为是「Guard 无差异」，实际是模型压根没跑。第三次
> 用 `time_ns()` 加盐 + patch `review_cache.load` 才拿到真实对照数据。
> 这个教训写在这里，避免以后重复踩。

### 实测结果（`scripts/eval_out/e2_summary_20261116_1531.csv`）

| 组 | 合同 | 风险条款 | 有证据 | 覆盖率 | 证据数 | 可溯源 | 查无条号 |
|---|---|---|---|---|---|---|---|
| ON（Guard 开） | 4 | 36 | 36 | 100% | 41 | 100% | **0** |
| OFF（Guard 关） | 4 | 37 | 37 | 100% | 42 | 100% | **0** |

ON 组全量 12 份的基线：风险条款 85、有证据 83（98%）、证据 99 条全部可溯源、查无条号 0 条。

### 结论（如实写，不粉饰）

**关闭 Guard 后，证据覆盖率与可溯源率没有下降，也没有出现编造法条。**

原因不是 Guard 无用，而是本系统把幻觉的源头在结构上消掉了：模型只负责判断风险与给建议，
法条由检索结果挂载并经 `ArticleResolver` 回填主键。Guard 在这里是**冗余的第二道防线**，
在 4 份对照样本上未观测到额外收益。

论文里应当这样表述，而不是硬说 Guard 提升了多少个百分点——后者经不起复现。

**本实验的局限**（必须同时披露）：
1. 对照样本仅 4 份，且每组只跑一次，未做多次重复取均值；两组条款数差异（7 vs 9、9 vs 8）
   属于模型输出的随机波动，不是 Guard 的影响；
2. 只在「合同审查」模式下验证，咨询/文书模式的 Guard 收益未测；
3. 原项目自带的 `evaluation/hallucination_eval.py` 属于**假消融**（两遍都照常走 `dispatch`，
   `guard_enabled` 只影响是否给裁判打分），其输出不可用于论文，已被本脚本取代。

---

## 并发压测（方案表 9-2 的 E4）

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010   # 起服务
.venv/Scripts/python.exe scripts/loadtest.py --base http://127.0.0.1:8010 --concurrency 10 --total 100
```

只打只读接口，不触发模型调用，所以不消耗额度，测的是 Web 层 + 数据库 + 检索的并发能力。

### 实测结果（`scripts/eval_out/e4_loadtest_20261116_1533.csv`）

| 场景 | 并发 | 请求数 | 成功率 | 吞吐 | 均值 | P50 | **P95** | P99 |
|---|---|---|---|---|---|---|---|---|
| 任务列表 | 10 | 100 | 100% | 97.5 req/s | 101.2ms | 78.5ms | **284.7ms** | 287.0ms |
| 知识库检索 | 10 | 100 | 100% | 122.3 req/s | 79.3ms | 80.4ms | **99.5ms** | 103.0ms |

> 任务列表的 P95（284.7ms）高于检索，是因为它要按任务聚合风险计数与文书数量，
> 属于 N+1 式的统计查询；检索走 BM25 内存索引反而更快。

**局限**：单机、单进程、10 并发一档，未做 50/100 并发与长时间稳定性测试；
时延不含大模型推理（审查接口的端到端时延见 E3 的 17.8s）。论文里按「单档并发」表述，
不要写成「高并发」。



