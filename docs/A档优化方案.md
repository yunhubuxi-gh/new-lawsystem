# A 档优化方案（README / 登录锁定 / 向量缓存）

编制时间：2026-11-18
适用项目：`legal-agent-system/`（合同智能审查系统）
方案性质：**只做低风险、可回滚的补齐，不重构、不改业务主流程**

---

## 一、硬约束（贯穿全程）

1. **不影响现有功能**：审查、检索、报告导出、用户管理、五种辅助能力，一个字节业务逻辑都不动。
2. **改前备份**：每个被修改的文件先复制到 `docs/备份/A档优化前-20261118/`，保留原文件名。
3. **逐项实施、逐项验证**：一项做完跑一次验证，不通过就停下报告，不继续下一项。
4. **不动论文目录**，不新建用户个人性内容，不在项目外留文件。
5. **任何一步失败即回滚**：用备份覆盖原文件，恢复原状后报告，不带病推进。

---

## 二、现状核实结论（先纠正一处误判）

| 编号 | 上一轮的判断 | 实际核实结果 | 本方案动作 |
|---|---|---|---|
| A1 | README 与新架构脱节 | **属实**。README 仍写 Streamlit、五大业务模式、12 用例、`uvicorn api.main:app`；实际是 Vue 3、40 接口、102 用例、`app.main:app` | 重写 README |
| A2 | 登录没有任何暴力破解防护 | **判断错误，必须纠正**。`auth.py:124-141` 已调用 `is_login_locked` / `record_login_failure` / `clear_login_failure`；`security.py:129-143` 实现完整；`config.py:71-72` 有 5 次 / 15 分钟配置。真实缺口是**零测试覆盖** | 从"新增防护"降级为"补测试 + 验证"，不改业务代码 |
| A3 | 向量缓存与指纹两条写入路径，可能不同步 | **属实**。`retriever.py:247-269` 的 `save()` 写 `law_index_fingerprint.json`，`:160-208` 的 `_embed_index_texts_with_cache()` 写 `law_vector_cache.meta.json`；`:301-315` 的复用判定只校验前者。正是 11-18 装 bge 后仍复用旧 hash 向量的根因 | 增加交叉校验 |

> A2 的纠正说明：上一轮只 grep 了密码哈希相关函数就下结论，漏查了锁定函数。这里如实更正，避免为了"凑三条建议"而凭空加功能。

---

## 三、A1：重写 README

### 目标
让 README 与代码现状一致，任何人照着文档都能把项目跑起来。

### 改动范围
- 仅 `README.md` 一个文件（改前备份）。

### 必须保留的内容（不能删）
- 第 3 行免责声明「本原型不能替代执业律师法律意见」；
- 第 11–24 行「永久安全禁令」整节（项目硬性规则）；
- 「边界说明」中关于只导入现行有效法条的铁律。

### 具体改法
1. 标题与定位：去掉"多-Agent 原型"的过时表述，改为「基于 Python 的中小企业合同智能审查系统」+ 现有定位说明。
2. 核心功能表：按真实 40 接口重写为 5 个模块（auth 7 / review 8 / assist 11 / kb 7 / system 7），删掉已不存在的 `POST /api/review`、`POST /api/qa` 等旧路径。
3. 技术栈表：前端 `Streamlit` → `Vue 3 + Vite + Element Plus + Pinia`；写明 FastAPI、MySQL、SQLAlchemy 2.0、Alembic、JWT+RBAC、bge-small + BM25 + reranker、Celery（线程池回退）。
4. 架构图：换成当前三层分离结构（Vue → FastAPI → MySQL / RAG / 缓存），保留 Guard 防幻觉机制的文字说明。
5. 目录结构：改成实际目录（`frontend-vue/`、`backend/`、`legal_rag/`、`multi_agents/`、`document_parse/`、`data/`、`docs/`、`samples/`），删掉流流 frontend、evaluation 等过时项。
6. 快速开始：改为
   - `双击 start-dev.bat`（已内置 bge-small 环境变量，自动拉前后端）；
   - 或手动：建库 → `alembic upgrade head` → `python scripts/seed.py` → 起 uvicorn → `npm run dev`；
   - 账号 `admin` / 初始密码见 `backend/scripts/seed.py`。
7. 测试与验证：`12 用例` → `102 用例`；命令改为 `cd backend && .venv/Scripts/python.exe -m pytest -q`。
8. 详细文档：4 个链接经核实均存在，保留；新增 A 档方案文档链接。
9. 附真实评测结论（E1 命中率 40%→100%、E3 严格召回 56.8% 等），注明是自建合成语料、受控条件测量，不夸大。

### 验证
- 通读一遍，确认无 Streamlit / 旧接口 / 12 用例残留；
- 4 个文档链接逐个存在；
- 照 README 的命令实跑一条（如 pytest）确认可复现。

### 回滚
用备份覆盖 `README.md`。

---

## 四、A2：补登录锁定测试（不新增功能，不改业务逻辑）

### 目标
现有锁定实现没有一条测试，无法证明它能工作。补测试锁住行为，防止以后改登录时被无意破坏。**不修改任何业务代码。**

### 现状实现摘要（供写测试参照）
- `auth.py:124` 登录开头调 `is_login_locked(username)`，锁定则 403；
- `auth.py:133-136` 密码错/用户不存在 → `record_login_failure(username)` → 401「用户名或密码错误」；
- `auth.py:141` 登录成功 → `clear_login_failure(username)`；
- `security.py:129-143`：`incr_with_ttl("login_fail:"+username.lower(), 15*60)`，达到 `LOGIN_FAIL_LIMIT=5` 视为锁定；
- 缓存后端：无 `REDIS_URL` 时为 `MemoryCache`（进程内、重启清零），这是合理设计，不改。

### 改动范围
- 新增 `backend/tests/test_login_lockout.py`（只新增文件，不改现有文件）。
- 不动 `auth.py` / `security.py` / `config.py` 任何一行。

### 测试用例（4 条）
1. 连续 5 次错误密码后，第 6 次即使用**正确密码**也被拒绝（403）。
2. 锁定期间返回提示含「临时锁定」，且**不区分**用户名是否存在（防枚举）。
3. 未达阈值时成功登录，失败计数被清零（再失败 4 次仍可登录）。
4. 锁定按用户名小写归一（`Admin` 与 `admin` 共享计数）。

> 实现要点：测试直接调用 `security.py` 的三个函数 + FastAPI TestClient 走真实 `/auth/login`；每个用例开始前 `get_cache().clear()` 保证隔离，不影响其他 102 条用例。不引入新依赖。

### 验证
- 新增测试 4 条全绿；
- 全量 `pytest` 仍是全绿（原 102 + 新 4 = 106）；
- 手动确认：真实 `admin` 账号没有被测试锁定（测试用独立临时用户名/独立 cache 实例）。

### 回滚
删除新增的测试文件即可，业务代码零改动，无回滚风险。

---

## 五、A3：向量缓存签名交叉校验

### 目标
让持久化向量复用前，**同时**校验两个缓存文件的签名，杜绝"指纹说 ok、向量却是旧模型"的不一致。

### 现状路径
```
build() → _embed_index_texts_with_cache() → 写 law_vector_cache.npy + law_vector_cache.meta.json(sig)
        → save()                         → 写 law_vectors.npy + law_index_fingerprint.json(fingerprint)
load()  → _try_reuse_persisted_vectors() → 只读 law_index_fingerprint.json 判定
```
两个签名表达式相同：`f"{EMBEDDING_MODEL}|{EMBED_DIM}|{embedder.backend}"`（`retriever.py:167` 与 `:275`）。
中断时可能只写了其中一个，导致复用错配。

### 改动范围
- 仅 `legal_rag/retriever.py` 一个文件，改前备份。
- 只动 `_try_reuse_persisted_vectors()` 及其附近新增的一个小静态方法，**不改 build/embed/save/reindex 流程**。

### 具体改法
1. 新增静态方法 `_vector_cache_sig_ok()`：读取 `law_vector_cache.meta.json`，返回其 `sig` 是否与当前配置签名一致；文件不存在或解析失败返回 `False`。
2. 在 `_try_reuse_persisted_vectors()` 中，指纹校验通过之后、复用向量之前，增加：
   ```
   if not self._vector_cache_sig_ok():
       return None   # 缓存签名不一致 → 走原重建路径
   ```
3. 因签名字符串表达式与现有两处完全一致，不改变任何已有缓存的语义。当前数据（bge-small / 512 / bge-small-zh）两个文件签名一致，重启后仍会正常复用，**不会触发无谓重建**。

### 验证
1. 单测：在临时目录构造 meta（sig 一致 / 不一致 / 文件缺失 / 损坏 JSON）四种情况，断言 `_vector_cache_sig_ok()` 分别为 True / False / False / False。
2. 实跑：重启后端，健康检查 `vector_backend` 与 `embedder_backend` 正确，检索接口返回结果正常；观察日志仍是"已复用持久化向量"而非重建（证明没把现有缓存作废）。
3. 全量 pytest 通过。

### 回滚
用备份覆盖 `retriever.py`；缓存数据文件未改动，无需恢复。

---

## 六、执行顺序与验收

| 步骤 | 内容 | 验证通过标准 |
|---|---|---|
| 1 | 备份四个原文件到 `docs/备份/A档优化前-20261118/` | 备份文件逐一存在且大小非零 |
| 2 | A1 重写 README | 无过时残留、链接有效、命令可复现 |
| 3 | A3 向量缓存交叉校验 | 4 个边界单测通过 + 重启后仍复用现有缓存 |
| 4 | A2 补登录锁定测试 | 4 条新测试通过，总数 106 |
| 5 | 全量回归 | `pytest` 106 全绿；health / 登录 / 检索 / 任务列表冒烟通过 |
| 6 | 清理 | 临时验证文件删除，工作区只剩计划内改动 |

> 顺序理由：A1 纯文档零风险先做；A3 是真实数据隐患但改动小且可精确验证；A2 只新增测试文件，风险最低，放最后收尾。

---

## 七、明确不改的东西

- 审查、检索、报告、用户管理等所有业务逻辑；
- 数据库结构与迁移版本；
- 前端页面与交互；
- 论文目录任何文件；
- 缓存数据文件（`data/*.npy` / `*.json`）本身——只读校验，不重写；
- Celery / faiss 等受环境约束的部分（非代码缺陷，不在 A 档范围）。

---

## 八、风险与兜底

| 风险 | 概率 | 兜底 |
|---|---|---|
| README 写错命令 | 低 | 每条命令实跑一次 |
| 交叉校验误伤现有缓存导致重建 | 低 | 重启前后对比日志，若变成重建立即回滚 |
| 新增测试污染共享缓存影响其他用例 | 低 | 用例内独立 clear，且只跑自己的临时用户名 |
| 改坏任一文件 | 极低 | 有改前备份，随时覆盖恢复 |

**承诺：任何一项验证不通过，立即停止并回滚该项，不强行推进后续步骤。**
