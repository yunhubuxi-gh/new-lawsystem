# -*- coding: utf-8 -*-
"""P0-续-1：分批导入核心法律（每部：下载仓库内已有文本文件→清洗→入库→检索自测）
用法：python fetch_import_law.py <序号 1-8>"""
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, r"C:\Users\33312\Desktop\新项目3\legal-agent-system")

MIRROR = "https://gh-proxy.com/https://raw.githubusercontent.com/LawRefBook/Laws/master/"
ROOT = Path(r"C:\Users\33312\Desktop\新项目3\legal-agent-system")

# (仓库路径, 类别目录, 法律名称, 修订, 生效日期, 自测query, 自测agent域)
TASKS = [
    ("社会法/劳动法(2018-12-29).md", "劳动用工", "中华人民共和国劳动法",
     "2018修正", "2018-12-29", "工作时间 休息休假 加班工资", "labor_agent"),
    ("社会法/社会保险法(2018-12-29).md", "劳动用工", "中华人民共和国社会保险法",
     "2018修正", "2018-12-29", "用人单位缴纳社会保险费 社保", "labor_agent"),
    ("行政法规/工伤保险条例(2010-12-20).md", "劳动用工", "工伤保险条例",
     "2010修订", "2011-01-01", "工伤认定 职工受伤 赔偿待遇", "labor_agent"),
    ("刑法/刑法.md", "刑事风险", "中华人民共和国刑法",
     "现行有效（含历次修正案）", "", "帮助信息网络犯罪活动 明知", "criminal_agent"),
    ("行政法/行政处罚法(2021-01-22).md", "行政合规", "中华人民共和国行政处罚法",
     "2021修订", "2021-07-15", "行政处罚的种类和设定", "admin_compliance_agent"),
    ("行政法/食品安全法(2025-09-12).md", "民生维权", "中华人民共和国食品安全法",
     "2025修正", "2025-09-12", "生产经营不符合食品安全标准的食品 惩罚性赔偿", "civil_agent"),
    ("行政法/道路交通安全法(2021-04-29).md", "民生维权", "中华人民共和国道路交通安全法",
     "2021修正", "2021-04-29", "机动车交通事故责任 赔偿", "civil_agent"),
    ("司法解释/最高人民法院关于审理民间借贷案件适用法律若干问题的规定(2020-12-29).md", "金融借贷",
     "最高人民法院关于审理民间借贷案件适用法律若干问题的规定",
     "2020第二次修正", "2021-01-01", "民间借贷 利率保护上限 一年期贷款市场报价利率", "civil_agent"),
]


def clean_md(text: str) -> str:
    lines = []
    for ln in text.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        if ln.startswith("#"):
            ln = ln.lstrip("#").strip()
        ln = re.sub(r"\*\*([^*]*)\*\*", r"\1", ln)
        ln = re.sub(r"\*([^*]*)\*", r"\1", ln)
        ln = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", ln)
        ln = re.sub(r"<[^>]+>", "", ln)
        lines.append(ln)
    return "\n".join(lines)


def main(idx: int):
    repo_path, category, law_name, revision, effective, test_query, domain = TASKS[idx]
    out_path = ROOT / "knowledge_base" / category / f"{law_name}.txt"

    # ① 下载（公开GitHub静态数据集仓库内已有文件，符合项目安全禁令）
    print(f"[{idx+1}/8] ▶ 开始处理《{law_name}》")
    if not out_path.exists():
        url = MIRROR + urllib.request.quote(repo_path)
        raw = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=120) as resp:
                    raw = resp.read().decode("utf-8", errors="ignore")
                break
            except Exception as e:
                print(f"   下载第{attempt+1}次失败：{e}")
                time.sleep(3)
        if raw is None:
            print("   ❌ 下载失败，终止")
            return 1
        body = clean_md(raw)
        header = f"#法律名称={law_name} #修订={revision} #生效={effective}"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(header + "\n" + body + "\n", encoding="utf-8")
        print(f"   已下载清洗保存：{out_path.name}（{len(body)}字符）")
    else:
        print(f"   源文件已存在，跳过下载：{out_path.name}")

    # ② 入库（复用现有 kb_manager 链路，打印分块/入库日志）
    from legal_rag.kb_manager import get_kb_manager
    kb = get_kb_manager()
    res = kb.ingest_file(str(out_path), law_name=law_name, category=category,
                         revision=revision, effective_date=effective)
    if not res.get("ok"):
        print(f"   ❌ 入库失败：{res.get('error')}")
        return 1
    d = res["document"]
    print(f"   ✅ 入库成功：{d['law_name']}｜分块{d['chunk_count']}条｜类别{category}"
          f"｜剔除 废止{res.get('removed_repealed',0)}/重复{res.get('removed_duplicated',0)}"
          f"/不完整{res.get('removed_invalid',0)}｜索引总量{res['index']['total_chunks']}条"
          f"｜向量后端{res['index']['vector_backend']}")

    # ③ 检索自测：对应场景能召回本部法律
    from legal_rag.kb_manager import get_kb_manager as _g
    info = _g().retrieval_test(test_query, top_k=8, agent_domain=domain)
    hits = {e["law_name"] for e in info.get("evidences", [])}
    mine = [h for h in hits if law_name in h or (law_name == "工伤保险条例" and "工伤保险" in h)
            or ("民间借贷" in law_name and "民间借贷" in h)]
    print(f"   自测检索「{test_query}」({domain})：命中法律={sorted(hits)}")
    if mine:
        print(f"   ✅ 自测通过：已召回《{law_name}》")
        return 0
    print(f"   ⚠️ 自测未召回本部法律（可能为相关性排序问题，需人工关注）")
    return 2


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
