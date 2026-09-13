# 压力&并发性能测试说明（tests/stress/）

> ⛔ **本目录脚本仅交付源代码，从未被自动执行。**
> 每次业务请求都会**真实调用 DeepSeek 大模型 API**（审查类单请求约 30~90 秒、
> 约 5k~25k tokens），并发压测会直接产生真实费用并可能触发限流。
> **请人工按需手动触发，从小并发起步，严禁一次性大并发。**

## 一、执行前提

1. 启动后端服务：
   ```bash
   uvicorn api.main:app --port 8000
   ```
2. 安装压测工具（本项目 requirements.txt 有依赖红线，locust 仅作测试工具手动安装，勿写入 requirements）：
   ```bash
   pip install locust
   ```
3. 确认 `.env` 中 `LLM_API_KEY` 额度充足。

## 二、启动压测

```bash
# Web 控制台模式（浏览器打开 http://localhost:8089 设置并发参数）
locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000

# 无界面模式（推荐，建议梯度加压）
locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000 \
       --users 5  --spawn-rate 1 --run-time 2m --csv tests/stress/results/stress   # 第一档
locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000 \
       --users 10 --spawn-rate 2 --run-time 5m --csv tests/stress/results/stress   # 第二档
locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000 \
       --users 20 --spawn-rate 2 --run-time 10m --csv tests/stress/results/stress  # 第三档
```

可调环境变量：`STRESS_TIMEOUT_SECONDS`（单请求超时，默认 180 秒）。

## 三、测试场景与流量结构

| 用户类 | 权重 | 接口 | 说明 |
|---|---|---|---|
| ReviewUser | 1 | POST /api/review | 中等长度合同（约2000字符）审查，走真实 RAG+LLM+Guard 全链路 |
| ConsultUser | 1 | POST /api/consult | 消费维权案情咨询 |
| HealthWarmupUser | 1 | GET /api/health | 轻量探针：验证线程池未被慢请求占满（应始终毫秒级返回） |

每用户任务间随机等待 3~15 秒，避免瞬时打爆外部大模型速率限制。

## 四、可观测指标清单

| 指标 | 看哪里 | 说明 |
|---|---|---|
| QPS | locust 报表 Requests/s 或 CSV 的 RPS 列 | 注意：审查类请求耗时秒级，QPS 天然很低 |
| 平均响应耗时 / 最大耗时 / P95 | locust 报表 Average / Max / P95 列 | review 与 consult 已按 name 分开统计 |
| 错误率 | locust 报表 FAIL 列 / Errors 面板 | 含 HTTP 非200、非JSON、business_mode 不符三类 |
| 超时比例 | Errors 面板（客户端超时计入错误） | 单请求超时由 `STRESS_TIMEOUT_SECONDS` 控制 |
| 隐性业务异常率 | Errors 面板 "business_mode=... 不在预期" | 200 但业务降级/异常的比例（如全部被拦截图） |

### 向量库并发健康（压测后必查）

1. `data/` 目录下**不应残留 `kb_write.lock` 文件**（知识库写锁，并发写保护）；
2. 压测后执行 `python scripts/kb_selfcheck.py` 确认 ChromaDB 可正常加载、法条数一致（无损坏）；
3. 后端日志若出现 `正在执行知识库更新`，说明 `kb_write_lock` 并发写互斥生效（预期行为，
   写锁只挡写操作，不挡读检索）；若出现 `检索服务异常`，需排查向量库状态；
4. 本压测方案只读检索不触发入库/重建索引，正常情况下不会发生向量库写入竞争。

## 五、成本与安全提醒（再次强调）

- 10 用户 × 5 分钟 ≈ 数十次真实 LLM 调用，按 0.03~0.05 元/次估算，一档压测费用
  约在几元以内，但**请以实际服务商计费为准**；
- 请勿将压测指向任何生产/共享环境；压测产生的审查结果会写入 `data/review_cache/`，
  压测后可用 `python scripts/clear_review_cache.py --all` 清理；
- 压测结果 CSV 输出在 `tests/stress/results/`，请自行汇总到最终测试报告。
