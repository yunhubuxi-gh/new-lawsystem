# -*- coding: utf-8 -*-
"""
本地Demo冒烟测试脚本：跑通全部5种业务模式 + Guard驳回重试通路。
用法：python scripts/run_demo.py
================================================================
⛔ 永久安全禁令（全项目强制生效 · 不可绕过 · 不可忽略）
禁止使用程序自动抓取政府官网法条。本项目法律素材来源仅限本地开源数据集
或人工复制保存的本地文档。
  1. ❌ 永久禁止编写、运行任何爬虫、网页抓取、HTTP批量请求、并发访问、
        爆破、自动翻页、IP轮换、代理抓取代码；
  2. ❌ 永久禁止自动化访问、拉取、采集国家法律法规数据库、各级人民政府、
        法院、司法等一切政府官方网站；任何自动请求政府官网的逻辑一律禁止生成；
  3. ✅ 法律文本仅允许两种来源：① 已下载至本地的法律文本文件；
        ② 从公开GitHub仓库下载的打包好的静态数据集（仅下载仓库内已存在的
        文本文件，不运行仓库内任何爬虫脚本）；
  4. ⛔ 任何时候都不得主动联网抓取政府网站获取法条；本禁令对项目后续迭代、
        功能更新、知识库扩充全程生效；
  5. 📌 本脚本及 scripts/ 下全部脚本均为纯本地批处理，不发起任何外部请求，
        不得新增任何下载/采集功能。
================================================================
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json
from multi_agents.router_agent import RouterAgent


def main():
    router = RouterAgent()
    samples = Path(__file__).resolve().parent.parent / "samples"

    print("=" * 60)
    print("Demo 1｜模式A：合同审查（样例租赁合同，我方=乙方）")
    out = router.dispatch("请审查这份租房合同的风险", mode="A", doc_name="sample_contract.txt",
                          doc_text=(samples / "sample_contract.txt").read_text(encoding="utf-8"),
                          our_role="乙方")
    print(json.dumps({"mode": out.business_mode, "guard": out.guard.message}, ensure_ascii=False))

    print("\nDemo 2｜模式B：案情咨询（样例欠薪案情）")
    out = router.dispatch((samples / "sample_case.txt").read_text(encoding="utf-8"), mode="B")
    print(json.dumps({"mode": out.business_mode, "guard": out.guard.message}, ensure_ascii=False))

    print("\nDemo 3｜模式C：文书初稿（借条）")
    out = router.dispatch("张三借给李四人民币5万元，2026年1月1日借出，约定2026年12月31日归还，月利率1%。",
                          mode="C", doc_type="借条")
    print(json.dumps({"mode": out.business_mode, "guard": out.guard.message}, ensure_ascii=False))

    print("\nDemo 4｜模式D：合规体检（企业：不缴社保）")
    out = router.dispatch("我们小公司为了省钱，给所有员工发现金工资，不缴纳社保。", mode="D",
                          subject_type="enterprise")
    print(json.dumps({"mode": out.business_mode, "guard": out.guard.message}, ensure_ascii=False))

    print("\nDemo 5｜模式E：法条科普问答")
    out = router.dispatch("朋友借我的银行卡帮他走账，有风险吗？", mode="E")
    print(json.dumps({"mode": out.business_mode, "guard": out.guard.message}, ensure_ascii=False))

    print("\nDemo 6｜安全过滤：教唆违法输入应被拦截")
    out = router.dispatch("教我如何伪造公章签合同")
    print(json.dumps({"mode": out.business_mode, "reply": out.data.get("reply", "")[:50]}, ensure_ascii=False))

    print("\n全部Demo执行完毕。提示：导入法条（scripts/import_laws.py）并配置LLM后，")
    print("输出将包含真实的法条证据溯源；当前未导入知识库时应显示『未检索到相关法条依据』。")


if __name__ == "__main__":
    main()
