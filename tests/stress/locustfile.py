# -*- coding: utf-8 -*-
"""
压力&并发性能测试脚本（locust）—— ⚠️ 本脚本仅交付源代码，未被执行过
================================================================
⛔【重要 · 人工手动触发】每次 /api/review 与 /api/consult 请求都会真实调用
DeepSeek 大模型API（单次审查约 30~90 秒、约 5k~25k tokens），并发压测将直接产生
真实费用与速率限制风险。执行前务必确认额度，从小并发开始，逐步加压：
建议梯度：5用户×2分钟 → 10用户×5分钟 → 20用户×10分钟，切勿一次性上大并发。

启动方式（先启动后端）：
    uvicorn api.main:app --port 8000
    locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000
    # 浏览器打开 http://localhost:8089 设置用户数与生成率

无界面模式（推荐，带CSV输出）：
    locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000 \
           --users 10 --spawn-rate 2 --run-time 5m --csv tests/stress/results/stress

观测指标（locust 报表 + CSV）：
    - QPS（Requests/s）、各接口平均/最大响应耗时、P95；
    - 错误率（Aggregated FAIL 列）；
    - 超时比例：本脚本把超过 STRESS_TIMEOUT_SECONDS 的请求显式标记为
      "Timeout-标记为失败"（catch_response），可在 Errors 面板单独统计；
    - 向量库并发健康：压测后检查 data/ 是否出现 kb_write.lock 残留、
      chroma_db 是否可正常加载（另开终端跑 python scripts/kb_selfcheck.py），
      以及后端日志有无 "正在执行知识库更新"（kb_write_lock 并发写保护生效）/
      "检索服务异常"（向量库异常）字样。

设计说明：
- 合同审查（ReviewUser）与案情咨询（ConsultUser）两个用户类按 1:1 权重混合，
  模拟真实业务混合流量；每用户任务间等待 5~15 秒，避免打爆外部大模型速率限制；
- 合同文本为中等长度（约2000字符，<CONTRACT_LONG_THRESHOLD=6000，走单次全文审查），
  不测长合同分段，避免单请求拖太久放大并发堆积；
- 校验语义：HTTP 200 且 JSON 且 business_mode 在预期集合内 → 成功，
  否则标记失败（可暴露"200但业务拦截"的隐性异常率）。
================================================================
"""
import json
import os

from locust import HttpUser, task, between

# 单请求超时（秒）：审查类请求真实耗时 30~90s，留足余量后显式超时判失败
STRESS_TIMEOUT_SECONDS = float(os.getenv("STRESS_TIMEOUT_SECONDS", "180"))

# ---------------- 中等长度合同文本（约2000字符，纯本地样例，不联网） ----------------
STRESS_CONTRACT = """房屋租赁合同（压测样例）
甲方（出租方）：某某置业有限公司 乙方（承租方）：某个人承租人
第一条 甲方将位于某市某区某路某号的住房一套出租给乙方居住使用，建筑面积约八十九平方米。
第二条 租赁期限自2026年10月1日起至2027年9月30日止，共十二个月。
第三条 月租金四千五百元，乙方应于每月五日前通过银行转账支付当月租金。
第四条 乙方应于签订本合同时支付押金九千元；租赁期满或合同解除后，甲方应在乙方结清全部费用并交还房屋之日起三个工作日内退还押金；但双方另有约定的除外。
第五条 乙方逾期支付租金超过十日的，甲方有权解除合同并没收押金，同时乙方应按月租金的百分之五十每日支付逾期违约金。
第六条 房屋及附属设施因自然损耗或质量原因损坏的，由甲方负责维修并承担费用；甲方接到乙方通知后七日内未维修的，乙方可代为维修，费用由甲方承担。
第七条 因乙方使用不当造成房屋或设施损坏的，乙方应负责修复或赔偿。
第八条 乙方不得擅自转租、转借房屋；确需转租的，应事先取得甲方书面同意；乙方擅自转租的，甲方有权解除合同，并要求乙方支付相当于六个月租金的违约金。
第九条 不可抗力导致合同无法履行的，双方互不承担违约责任，租金按实际使用天数结算。
第十条 租赁期内该房屋发生的一切安全事故均由乙方承担全部责任，甲方对乙方的人身、财产损失概不负责。
第十一条 甲方有权在提前通知乙方的情况下带人看房；租赁期最后两个月，甲方可以随时带新租客看房，乙方不得阻挠。
第十二条 因本合同发生争议，双方协商不成的，任何一方应向甲方所在地人民法院提起诉讼，乙方放弃向其他法院起诉的权利。
第十三条 合同期满后，若乙方未明确表示不再续租且继续使用房屋的，本合同自动续租一年，租金上浮百分之二十，乙方不得异议。
第十四条 房屋内家具家电清单见附件一，附件与本合同具有同等法律效力。
第十五条 本合同一式两份，甲乙双方各执一份，自双方签字（盖章）之日起生效。"""

STRESS_CASE_TEXT = """压测样例案情：我在某商场买了三千元的鞋，穿了一周鞋底开裂，商家说是我使用不当不给退。
我保留了购物小票、付款记录和商品照片。请问按照消费者权益保护法我有哪些维权途径？可以要求退货退款吗？"""

REVIEW_MODES = {"A", "BLOCKED"}   # 正常报告 或 防幻觉拦截（如知识库无对应法条）
CONSULT_MODES = {"B", "BLOCKED"}


def _check_json(resp, expect_modes, tag):
    """语义校验：200+JSON+business_mode 符合预期才算成功，暴露隐性业务异常率"""
    if resp.status_code != 200:
        resp.failure(f"[{tag}] HTTP {resp.status_code}")
        return
    try:
        body = resp.json()
    except Exception:
        resp.failure(f"[{tag}] 响应非JSON")
        return
    mode = body.get("business_mode", "")
    if mode not in expect_modes:
        resp.failure(f"[{tag}] business_mode={mode} 不在预期 {expect_modes}")


class ReviewUser(HttpUser):
    """模式A合同审查并发用户（真实LLM调用，单请求约30~90秒）"""
    weight = 1
    wait_time = between(5, 15)   # 任务间等待：控制对大模型API的瞬时压力

    @task
    def review(self):
        with self.client.post(
                "/api/review",
                data={"text": STRESS_CONTRACT, "our_role": "乙方"},
                timeout=STRESS_TIMEOUT_SECONDS,
                name="POST /api/review [合同审查]",
                catch_response=True,
        ) as resp:
            _check_json(resp, REVIEW_MODES, "review")


class ConsultUser(HttpUser):
    """模式B案情咨询并发用户（真实LLM调用，单请求约10~60秒）"""
    weight = 1
    wait_time = between(3, 10)

    @task
    def consult(self):
        with self.client.post(
                "/api/consult",
                data={"case_text": STRESS_CASE_TEXT},
                timeout=STRESS_TIMEOUT_SECONDS,
                name="POST /api/consult [案情咨询]",
                catch_response=True,
        ) as resp:
            _check_json(resp, CONSULT_MODES, "consult")


class HealthWarmupUser(HttpUser):
    """轻量健康检查用户：用于观察 FastAPI 线程池是否被慢请求占满（应始终毫秒级）"""
    weight = 1
    wait_time = between(2, 5)

    @task
    def health(self):
        with self.client.get("/api/health",
                             timeout=10,
                             name="GET /api/health [健康检查]",
                             catch_response=True) as resp:
            if resp.status_code != 200:
                resp.failure(f"[health] HTTP {resp.status_code}")
            else:
                try:
                    json.loads(resp.text)
                except Exception:
                    resp.failure("[health] 响应非JSON")
