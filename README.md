# 基于 Python 的中小企业合同智能审查系统

> ⚠️ **本系统不能替代执业律师法律意见，不构成正式法律建议。**

面向中小企业与非法律专业人士的合同智能审查系统。上传合同后，系统按条款识别风险、附法条原文依据并给出大白话修改建议；同时提供法律咨询、文书生成、合规体检等辅助能力。

**核心原则：严禁 AI 凭空编造法律条文。** 所有法律结论必须来自 RAG 检索到的法条原文；没有检索到对应法条就如实说明「未检索到相关法条依据」，每条建议都附带法条出处原文片段。

---

## ⛔ 永久安全禁令（全项目强制生效 · 不可绕过 · 不可忽略）

> **禁止使用程序自动抓取政府官网法条。本项目法律素材来源仅限本地开源数据集或人工复制保存的本地文档。**

本禁令对项目后续**全部迭代、更新、新增功能全程生效**，任何开发者、任何 Agent、任何脚本都不得违反：

1. ❌ **永久禁止**编写、运行任何爬虫、网页抓取、HTTP 批量请求、并发访问、爆破、自动翻页、IP 轮换、代理抓取代码；
2. ❌ **永久禁止**自动化访问、拉取、采集**国家法律法规数据库、各级人民政府、法院、司法等一切政府官方网站**；
3. ✅ 法律文本**仅允许两种来源**：① 已经下载至本地的法律文本文件；② 从公开 GitHub 仓库下载的打包好的静态数据集（**仅下载仓库内已存在的文本文件，不运行仓库内任何爬虫脚本**）；
4. 📌 入库方式唯二，且均只读取本地文件：① 管理员在知识库管理页面**手动上传**；② 导入 `knowledge_base/` 下由人工放入的本地文件。

> 执行情况与全库安全审计结论详见 [`安全整改报告.md`](安全整改报告.md)。

---

## ✨ 系统能力

共 **40 个 REST 接口**，按模块划分：

| 模块 | 数量 | 能力 |
|---|---|---|
| **合同审查** `review` | 8 | 单份 / 批量提交、任务列表与进度、完整报告、单条款重审、报告导出 docx、任务删除。异步执行，支持分段审查 |
| **智能辅助** `assist` | 11 | 法律咨询（含记录）、文书生成与导出、合规体检（含报告）、工作台统计 |
| **知识库** `kb` | 7 | 法条/文章检索（BM25 + 向量 + reranker 混合）、法条导入、重建索引、检索调试 |
| **认证** `auth` | 7 | 注册（个人/企业）、登录、刷新、登出、改密、个人资料、当前用户 |
| **系统** `system` | 7 | 健康检查、系统信息、性能指标、用户管理（列表/启停/角色/重置密码） |

前端为 **Vue 3 单页应用**，12 个页面：工作台、合同审查提交、审查任务列表、审查结果、法律咨询、文书生成、合规体检、知识库、检索调试台、用户管理，以及登录、注册。

### 审查报告包含什么

- 按条款逐条标记风险等级（🟢 有利 / ⚪ 中性 / 🔴 需警惕）与风险类型；
- 每条结论附**法条原文证据**（法律名称 + 条号 + 原文片段），可溯源；
- 大白话解读与可直接复制的修改建议；
- 公平性评分、六段式结构化报告，支持导出 docx。

### 核心防幻觉机制（已写进代码）

1. **Guard 校验是必经环节**，任何输出不允许绕过（`multi_agents/guard_check_agent.py`，Router 强制调用）；
2. **没有 RAG 检索到法条证据，绝不输出确定性法律判断**；
3. **禁止编造法律编号、编造法条内容**——Guard 程序通道：法条编号不在检索证据池中直接驳回；证据原文与检索原文字符重叠率过低判定篡改；
4. Guard 驳回后强制重新检索 RAG 再生成，最多重试 2 次，仍不通过则降级为无结论安全答复；
5. 合同审查另设**独立后置 Guard**（`multi_agents/post_guard.py`）：纯程序化幻觉校验 + 逻辑冲突校验，不交给大模型自查；
6. 登录失败 5 次锁定 15 分钟，令牌刷新一次性轮换，密码 bcrypt 哈希，接口 RBAC 角色门禁。

---

## 🏗️ 架构

```
Vue 3 前端 (5173)  ──axios──►  FastAPI 后端 (8000)  ──►  MySQL 8（16 张表）
                                      │
                          ┌───────────┼───────────┐
                          ▼           ▼           ▼
                     RAG 混合检索   缓存/令牌     Celery 任务队列
                   (BM25+向量+rerank) (Redis/内存)  (可选，默认线程池回退)
                          │
                          ▼
                  法条库 3239 条（民法典 1260 条）
```

- **三层分离**：前端 Vue + Vite，后端 FastAPI + SQLAlchemy 2.0 + Alembic，数据层 MySQL。
- **RAG**：BM25（jieba）+ 向量混合检索加权融合；嵌入用本地 `bge-small-zh-v1.5`（512 维，离线权重），重排序用 bge-reranker；三级存储降级 Chroma → numpy 快照。口语化查询有 query_expand 映射（24 组）。
- **防幻觉**：多 Agent（Router / 民商事 / 劳动 / 刑事 / 合规 / Guard）统一复用一套 RAG；证据全程留存随结果返回。
- **模型无关**：LLM 走 OpenAI 兼容接口，支持 DeepSeek / Qwen，环境变量切换；未配置 key 时进入离线演示模式。
- **异步任务**：审查提交走 Celery（配置了 broker 时）或线程池（默认），失败自动回退，链路一致。

---

## 🧰 技术栈

| 层 | 技术 |
|---|---|
| **后端** | Python 3.13、FastAPI、Uvicorn、Pydantic v2、SQLAlchemy 2.0、Alembic、PyMySQL |
| **前端** | Vue 3、Vite、Element Plus、Pinia、Vue Router |
| **数据库 / 缓存** | MySQL 8、Redis（可选，缺失自动降级内存缓存）、JWT 双令牌 + bcrypt |
| **任务队列** | Celery 5.x（broker 缺失时线程池回退） |
| **大模型** | OpenAI 兼容接口（DeepSeek / Qwen 等），未配置 key 时离线演示模式 |
| **检索增强** | jieba + rank-bm25 + sentence-transformers（bge-small-zh-v1.5 / bge-reranker），numpy 向量快照 |
| **文档处理** | python-docx、PyMuPDF、pytesseract + Pillow（扫描件 OCR） |
| **测试** | pytest 102 项（后端全离线）、评测脚本 eval_rag / eval_review / eval_guard、压测脚本 loadtest |

> 依赖红线：全项目**不引入任何爬虫/网页采集依赖**（详见 `requirements.txt` 头部注释）。

---

## 📁 目录结构

```
legal-agent-system/
├── backend/                   # FastAPI 后端
│   ├── app/                   #   api/v1 路由、services、models、core、tasks、rag
│   ├── tests/                 #   pytest 回归测试（102 项）
│   ├── scripts/               #   seed / 迁移 / 评测 / 压测脚本
│   ├── alembic/               #   数据库迁移版本
│   └── requirements.txt       #   后端依赖
├── frontend-vue/              # Vue 3 前端（12 个页面）
├── legal_rag/                 # 统一 RAG（切片 / 嵌入 / 混合检索 / 索引缓存）
├── multi_agents/              # 多智能体（Router / 各领域 Agent / Guard）
├── document_parse/            # txt/md/docx/pdf 解析 + OCR + 条款切分
├── api/                       # 早期独立 API 层（保留兼容，主链路为 backend/app）
├── frontend/                  # 早期 Streamlit 页面（保留历史，不再维护）
├── knowledge_base/            # 【人工导入区】法律原文
├── samples/                   # 样例合同与测试样本
├── data/                      # 运行时数据（向量快照、BM25、上传件、报告），不入库
├── docs/                      # 方案、改造记录、备份
├── start-dev.bat              # 一键启动前后端（Windows）
└── requirements.txt           # 早期根依赖（新部署以 backend/requirements.txt 为准）
```

---

## 🚀 快速开始

### 前置条件

- Windows + Python 3.13；Node.js 18+；
- MySQL 8 运行在 `127.0.0.1:3306`，已创建数据库 `legal_review`（UTF-8mb4）；
- 后端虚拟环境 `backend/.venv`、前端依赖 `frontend-vue/node_modules` 已安装。

### 一键启动（推荐）

```bat
:: 双击或在项目根目录执行
start-dev.bat
```

脚本会自动拉起两个窗口：后端 http://127.0.0.1:8000/docs 、前端 http://127.0.0.1:5173 ，并内置 bge-small 嵌入模型所需的环境变量。关闭对应窗口即停止服务。

### 手动启动

```bash
# 1. 后端依赖
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 2. 建库迁移 + 灌种子数据（管理员账号）
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m scripts.seed

# 3. 启动后端（嵌入模型走本地权重，无需联网）
set EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
set EMBED_DIM=512
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4. 另开一个终端启动前端
cd frontend-vue
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

> **默认管理员账号**：用户名 `admin`，初始密码以 `backend/scripts/seed.py` 中的 `DEFAULT_ADMIN_PASSWORD` 常量为准（首次部署后可自行修改）。注册页支持个人 / 企业用户自助注册。

> 未配置 `LLM_API_KEY` 时系统进入**离线演示模式**，流程可跑通但不会调用大模型；配置后走 OpenAI 兼容接口。

---

## 📚 知识库入库

- `knowledge_base/` 下按类别放置法律原文（民商事核心 / 劳动用工 / 刑事风险 / 行政合规 / 国企专项合规等），分类标签映射主责 Agent，检索按域过滤；
- 每条法条绑定完整元数据：法律名称、法条编号、章节、修订版本、生效日期、status=现行有效、适用场景标签；
- 自检自动剔除重复条目、废止/被替代法律（内置旧法黑名单）、条号不完整条目，并输出缺失报告；
- 导入格式示例：

```
#法律名称=中华人民共和国劳动合同法 #修订=2012修正 #生效=2013-07-01
【中华人民共和国劳动合同法 第十条】建立劳动关系，应当订立书面劳动合同。…
```

**铁律**：只导入现行有效、未废止、最新修订版本的法律；脚本只做切片与入库，不生成、不改写任何法条内容。

---

## 🧪 测试与验证

```bash
cd backend
.venv\Scripts\python.exe -m pytest -q              # 102 项单元 / 接口回归测试
.venv\Scripts\python.exe -m scripts.eval_rag       # 检索消融（query_expand 开关）
.venv\Scripts\python.exe -m scripts.eval_review    # 审查效果评测
.venv\Scripts\python.exe -m scripts.eval_guard     # Guard 开关幻觉率对比
.venv\Scripts\python.exe -m scripts.loadtest       # 并发压测
```

评测说明：所用合同与标注为**自建合成语料**（12 份合同、111 个标注点），风险点人为植入且对应现行有效法条。因此评测测量的是「系统能否识别已植入的典型风险」这一受控条件下的召回能力，**不等同于真实合同分布下的泛化精度**。

---

## 📖 详细文档

- [`docs/A档优化方案.md`](docs/A档优化方案.md) —— README / 登录锁定 / 向量缓存三项优化方案
- [`docs/开发改造记录.md`](docs/开发改造记录.md) —— 完整开发与改造记录
- [`安全整改报告.md`](安全整改报告.md) —— 安全整改报告
- [`性能诊断与优化方案选择_改造说明.md`](性能诊断与优化方案选择_改造说明.md) —— 性能优化说明
- [`合同审查改造_交接说明.md`](合同审查改造_交接说明.md) —— 合同审查模块交接说明

---

## ⚖️ 边界说明

- 本系统只提供辅助参考，**不替代律师的专业判断**，所有输出顶部 / 响应内均带免责声明；
- 刑事相关只做风险提示，不做罪名认定；
- 知识库由人工导入现行法律条文后，检索与 Guard 校验才有实际内容；`samples/` 为合成测试样本，不构成真实合同；
- 数据文件（`data/`）为运行时生成，不纳入版本管理。
