# -*- coding: utf-8 -*-
"""
Streamlit 简易Web前端 Demo 页面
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
  5. 📌 业务前端不提供任何法条入库入口；入库只能由管理员在知识库管理页面
        手动上传本地文件完成。
================================================================
- 业务模式切换（A/B/C/D/E 五种）；
- 文件上传组件、表单输入组件；
- 展示结构化输出报告：三色高亮标记利益倾向（绿=对我方有利/灰=中性/红=对对方有利需警惕），
  展示引用法条片段（证据溯源）；
- 页面顶部固定强制提示：本原型不能替代执业律师法律意见，不构成正式法律建议。
启动：streamlit run frontend/app.py
"""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st
import config

st.set_page_config(page_title="法律AI辅助系统", page_icon="⚖️", layout="wide")

# ---------- 顶部固定强制免责提示 ----------
st.error(config.DISCLAIMER, icon="⚠️")

st.title("⚖️ 多Agent法律辅助系统（面向非专业人士）")
st.caption("民商事 · 劳动 · 刑事风险 · 行政合规 · 法条科普 | 全部结论强制附带法条证据溯源")

MODE_LABELS = {
    "A": "📄 模式A：合同/文书风险审查",
    "B": "🧭 模式B：案情咨询+维权路线",
    "C": "✍️ 模式C：法律文书初稿生成",
    "D": "🩺 模式D：个人/企业合规体检",
    "E": "💬 模式E：法条通俗科普问答",
    # 【新增】与上述 5 个业务入口并列的管理员后台入口（不进入 Router/Guard 业务链路）
    "F": "🗄️ 知识库管理（仅管理员）",
}

mode = st.sidebar.radio("选择业务模式", list(MODE_LABELS.keys()), format_func=lambda m: MODE_LABELS[m])
st.sidebar.info(config.DISCLAIMER)

# 单例 Router（Guard校验是必经关卡，任何输出不允许绕过）
@st.cache_resource
def get_router():
    from multi_agents.router_agent import RouterAgent
    return RouterAgent()


RISK_LEVEL_STYLE = {
    "高风险": ("🔴 高风险/无效条款", "background-color:#ffe0e0;padding:4px 8px;border-radius:4px;font-weight:bold;"),
    "中风险": ("🟠 中风险/不公平格式条款", "background-color:#fff0d9;padding:4px 8px;border-radius:4px;"),
    "低风险": ("🟡 低风险/需要留意", "background-color:#fffbe6;padding:4px 8px;border-radius:4px;"),
    "无风险": ("⚪ 无风险", "background-color:#f2f2f2;padding:4px 8px;border-radius:4px;"),
}

STANCE_STYLE = {  # 兼容旧字段（LLM离线降级/旧数据仍可能只有 stance）
    "favorable": ("🟢 对我方有利", "background-color:#e6ffe6;padding:4px 8px;border-radius:4px;"),
    "neutral": ("⚪ 中性", "background-color:#f2f2f2;padding:4px 8px;border-radius:4px;"),
    "adverse": ("🔴 对对方有利（我方需警惕）", "background-color:#ffe6e6;padding:4px 8px;border-radius:4px;"),
}


def _law_meta_badge(e: dict) -> str:
    """【P1-1】法条元数据徽标：（2023修订，现行有效）。与后端 contract_review._law_meta_badge 口径一致。"""
    parts = []
    if e.get("revision"):
        parts.append(str(e["revision"]))
    status = e.get("status") or "现行有效"
    if status != "现行有效":
        parts.append(status)
    elif parts:
        parts.append("现行有效")
    return f"（{'，'.join(parts)}）" if parts else ""


def show_evidences(evidences):
    """展示引用法条片段（证据溯源）"""
    if not evidences:
        st.warning("未检索到相关法条依据。")
        return
    with st.expander("📚 引用法条原文（证据溯源）", expanded=False):
        for e in evidences:
            st.markdown(f"**{e.get('law_name', '')} {e.get('article_no', '')}**"
                        + (f"（{e['chapter']}）" if e.get("chapter") else "")
                        + f"　{_law_meta_badge(e)}")
            st.markdown(f"> {e.get('text', '')}")


def render_final(out):
    """渲染 Router 汇总输出"""
    data = out.data
    g = out.guard
    if out.business_mode == "BLOCKED":
        st.error(data.get("reply", ""))
        return
    st.caption(f"业务模式：{out.business_mode}｜Guard校验：{'✅ 通过' if g.passed else '❌ 驳回后重试'}（{g.message}）")

    if out.business_mode == "A":
        # 合同审查被Guard/流水线拦截：直接返回提示，不渲染报告
        if data.get("review_error"):
            st.error("⛔ " + data["review_error"])
            with st.expander("🛡️ Guard 校验详情"):
                st.json(g.model_dump())
            return
        # 风险覆盖度警告（合同较长但识别风险过少时提示人工复核）
        for w in g.warnings or []:
            st.warning(w)
        st.subheader(f"审查报告：{data.get('doc_name', '')}（我方：{data.get('our_role', '')}）")
        if data.get("doc_type"):
            st.info(f"📑 文档类型识别：**{data['doc_type']}**（辅助信息，仅用于优化法条检索，不构成审查结论）")
        if focus.strip():
            st.caption(f"🔍 本次审查已融入您的关注点：{focus.strip()}（相关风险已优先排序）")
        f = data.get("fairness") or {}
        st.markdown(f"### 合同公平性综合评级：**{f.get('grade', '-')}**"
                    + ("（A基本公平 / B需留意 / C存在明显不公平 / D大量无效霸王条款）"
                       if f.get("grade") in {"A", "B", "C", "D"} else ""))
        st.caption(f.get("rationale", ""))
        rs = data.get("risk_summary") or {}
        if rs.get("total") is not None:
            st.markdown(f"**总体概述**：共 **{rs.get('total', 0)}** 条风险"
                        f"（🔴高 {rs.get('high', 0)} / 🟠中 {rs.get('medium', 0)} / 🟡低 {rs.get('low', 0)}）")
            if rs.get("no_evidence_notice"):
                st.warning(rs["no_evidence_notice"])
        for i, c in enumerate(data.get("clauses", [])):
            label, style = RISK_LEVEL_STYLE.get(c.get("risk_level") or "", None) or \
                STANCE_STYLE.get(c.get("stance", "neutral"), STANCE_STYLE["neutral"])
            interp = c.get("risk_interpretation") or c.get("plain_explanation", "")
            # 无法条支撑的条目（模型如实声明"缺少相关法条支撑"）：灰色徽标+明显提示，与正常风险区分
            no_law = (not c.get("evidences")) and ("缺少相关法条支撑" in interp)
            if no_law:
                label, style = ("🈚 无法条支撑 · 仅供参考",
                                "background-color:#e9e9e9;color:#777;padding:4px 8px;border-radius:4px;")
            with st.container(border=True):
                st.markdown(f"<span style='{style}'>{label}</span> ｜ {c.get('clause_id', '')}"
                            + (f"（{c['risk_type']}）" if c.get("risk_type") else ""),
                            unsafe_allow_html=True)
                # 固定六段式：原文片段 / 风险等级 / 原文位置 / 风险解读 / 修改建议 / 法律依据
                st.markdown(f"**【合同原文片段】**：{c.get('quoted_span', '') or c.get('clause_text', '')[:300]}")
                if c.get("position"):
                    st.caption(f"📍 原文位置：{c['position']}")
                if interp:
                    st.markdown(f"**【风险解读】**：{interp}")
                for r in c.get("risk_points", []):
                    st.markdown(f"- ⚠️ {r}")
                if c.get("suggestion"):
                    st.markdown("**【合同修改建议】**（可直接复制粘贴替换原文）：")
                    st.code(c["suggestion"], language=None)  # 代码块自带一键复制按钮
                if no_law:
                    st.warning("⚠️ 本条**没有法条支撑**，仅供参考，**不能当作法律依据**；"
                               "建议扩充知识库或咨询执业律师。")
                else:
                    st.markdown("**【法律依据】**（RAG检索法条原文）")
                    show_evidences(c.get("evidences", []))
                # 单条重审：对该片段单独执行一次完整RAG+审查+Guard，新结果原位替换本条
                if st.button("🔄 重新审查本条", key=f"re_{i}",
                             help="只针对该片段单独重新执行一次完整RAG检索+DeepSeek审查+Guard校验，新结果替换本条"):
                    frag = c.get("quoted_span") or c.get("clause_text", "")
                    frag_text = f"{data.get('doc_name', '')}\n{frag}"
                    with st.spinner("单条重审中：RAG检索 → DeepSeek分析 → Guard校验…"):
                        new_out = get_router().dispatch(
                            f"请单独重新审查以下合同片段：{frag}", mode="A",
                            doc_name=data.get("doc_name", ""), doc_text=frag_text,
                            our_role=data.get("our_role", "甲方"),
                            focus=st.session_state.get("review_focus", ""))
                    if new_out.data.get("review_error"):
                        st.error("⛔ " + new_out.data["review_error"])
                    elif new_out.data.get("clauses"):
                        old_id = c.get("clause_id", f"风险{i+1}")
                        new_clauses = new_out.data["clauses"]
                        for j, nc in enumerate(new_clauses):
                            nc["clause_id"] = f"{old_id}·重审" if len(new_clauses) == 1 else f"{old_id}·重审{j+1}"
                        data["clauses"][i:i + 1] = new_clauses  # 新结果原位替换该条目
                        _recompute_summary(data)
                        st.session_state["review_out"].data = data
                        st.success(f"本条已重新审查，替换为 {len(new_clauses)} 条新结果。")
                        st.rerun()
                    else:
                        st.warning("该片段本次未识别出新风险，原条目保留。")
        if data.get("criminal_risk_note"):
            st.info(data["criminal_risk_note"])
        st.markdown(f"**总体说明**：{data.get('overall_summary', '')}")
        # 导出与业务闭环（P1-4）：Markdown导出保留，新增修订版合同生成与docx导出
        st.markdown("---")
        try:
            md = build_review_md(data, guard_msg=g.message)
            safe_name = Path(data.get("doc_name", "") or "合同").stem or "合同"
            col_md, col_rev, col_docx = st.columns(3)
            with col_md:
                st.download_button(
                    "⬇️ 导出审查报告（Markdown）", data=md, mime="text/markdown",
                    file_name=f"审查报告_{safe_name}_{datetime.now():%Y%m%d_%H%M}.md",
                    help="导出的 .md 文件可用记事本/Typora/Word打开，包含原文片段、风险等级、解读、法条依据与修改建议")
            with col_rev:
                if st.button("📝 生成修订版合同", help="用每条风险的修改建议替换原文片段，一键生成可协商使用的修订版全文"):
                    revised, replaced, unresolved = build_revised_contract(
                        st.session_state.get("review_original_text", "") or data.get("doc_text", "") or "",
                        data.get("clauses", []))
                    st.session_state["revised_contract"] = {
                        "text": revised, "replaced": replaced, "unresolved": unresolved,
                        "name": safe_name}
            with col_docx:
                st.download_button(
                    "⬇️ 导出审查报告（docx）", data=_make_docx_bytes(
                        {"title": f"合同风险审查报告：{data.get('doc_name', '')}", "body": md}),
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    file_name=f"审查报告_{safe_name}_{datetime.now():%Y%m%d_%H%M}.docx",
                    help="完整审查报告导出为 Word 文档")
        except Exception:
            st.error("报告导出失败，请重试；多次失败请联系管理员。")

        # 修订版合同展示（生成后保留，可下载）
        rev = st.session_state.get("revised_contract")
        if rev and rev.get("name") == safe_name:
            st.markdown("#### 📝 修订版合同（预览）")
            if rev.get("replaced"):
                st.success(f"已按审查建议自动替换 {rev['replaced']} 处条款原文。")
            if rev.get("unresolved"):
                with st.expander(f"⚠️ 有 {len(rev['unresolved'])} 条建议未能在原文中自动定位（已附于文末）"):
                    for u in rev["unresolved"]:
                        st.markdown(f"- {u['clause_id']}｜原文片段：{u['span_head']}…\n"
                                    f"  - 建议改为：{u['suggestion']}")
            st.text_area("修订版全文（可直接复制使用）", rev["text"], height=380,
                         key="revised_contract_text")
            _rev_name = f"修订版_{rev['name']}_{datetime.now():%Y%m%d_%H%M}"
            st.download_button("⬇️ 下载修订版合同（docx）",
                               data=_make_docx_bytes({"title": f"修订版：{rev['name']}", "body": rev["text"]}),
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               file_name=f"{_rev_name}.docx")
            st.download_button("⬇️ 下载修订版合同（txt）", data=rev["text"], mime="text/plain",
                               file_name=f"{_rev_name}.txt")

    elif out.business_mode == "B":
        st.subheader("案情定性（大白话）")
        st.markdown(data.get("case_summary_plain", ""))
        st.subheader("✅ 证据收集清单")
        for e in data.get("evidence_checklist", []):
            with st.container(border=True):
                st.markdown(f"**{e['item']}** — {e['why']}（{e['how_to_get']}）")
        st.subheader("🧭 分步维权路线")
        for s in data.get("action_route", []):
            with st.container(border=True):
                st.markdown(f"**第{s['step']}步：{s['name']}** ｜ 办理渠道：{s.get('channel', '')}")
                st.markdown("所需材料：" + "、".join(s.get("materials", [])) if s.get("materials") else "")
                st.markdown(s.get("plain_guide", ""))
                show_evidences(s.get("evidences", []))
        if data.get("public_resources"):
            st.success("公共法律服务资源：" + "；".join(data["public_resources"]))
        if data.get("criminal_risk_note"):
            st.info(data["criminal_risk_note"])
        if data.get("precedent_hint"):
            st.caption(data["precedent_hint"])

    elif out.business_mode == "C":
        st.subheader(f"文书初稿：{data.get('title', '')}")
        st.text_area("文书正文（可直接复制/导出docx）", data.get("body", ""), height=420)
        for n in data.get("clause_notes", []):
            st.markdown(f"**条款**：{n.get('clause_text', '')[:120]}")
            st.markdown(f"　↳ 法条说明：{n.get('note', '')}")
            show_evidences(n.get("evidences", []))
        if data.get("fill_hints"):
            st.info("请补充要素：" + "；".join(data["fill_hints"]))
        st.download_button("⬇️ 导出 docx", _make_docx_bytes(data), file_name=f"{data.get('title', '文书')}.docx")

    elif out.business_mode == "D":
        st.subheader("合规体检报告")
        for r in data.get("risk_items", []):
            sev = {"高": "🔴", "中": "🟡", "低": "🟢"}.get(r.get("severity", "低"), "⚪")
            with st.container(border=True):
                st.markdown(f"**{sev} {r.get('risk_name', '')}（风险等级：{r.get('severity', '')}）**")
                st.markdown(r.get("plain_explanation", ""))
                if r.get("suggestion"):
                    st.markdown(f"**整改建议**：{r['suggestion']}")
                show_evidences(r.get("evidences", []))
        st.markdown(f"**总结**：{data.get('summary', '')}")

    elif out.business_mode == "E":
        st.subheader("解答")
        st.markdown(data.get("plain_answer", ""))
        for t in data.get("risk_tips", []):
            st.markdown(f"- ⚠️ {t}")
        for t in data.get("practical_tips", []):
            st.markdown(f"- 💡 {t}")
        show_evidences(data.get("evidences", []))

    with st.expander("🛡️ Guard 校验详情"):
        st.json(g.model_dump())


def render_perf_panel():
    """【性能诊断与优化方案选择】面板：
    1. 展示最近一次审查的全链路耗时诊断（每步耗时/占比/瓶颈环节/外部服务标注）；
    2. 展示后端根据瓶颈自动生成的优化方案（做什么/提升多少/缺点取舍）；
    3. 提供选择控件：手动启用某套方案，或随时切回原始完整默认模式；
       选择对后续审查请求生效，原始完整逻辑代码保留不被覆盖。"""
    from multi_agents import performance as perf_mod
    from multi_agents import perf_tuning

    with st.expander("⚡ 性能诊断与优化方案（全链路耗时 / 瓶颈识别 / 方案选择）", expanded=False):
        analysis = perf_mod.last_analysis()
        if not analysis:
            st.caption("暂无诊断数据：完成一次审查后，这里会展示该次请求的全链路耗时诊断。")
            return

        # ---- 1) 耗时诊断 ----
        st.markdown(f"**最近一次审查耗时诊断**（{analysis.get('time', '')}）　"
                    f"总耗时：**{analysis.get('total_sec', 0):.2f}s**")
        rows = []
        for s in analysis.get("steps", []):
            rows.append({
                "环节": s["name"], "类别": s.get("kind_label", s["kind"]),
                "耗时(s)": round(s["dur"], 3), "占比": f"{s.get('pct', 0):.1f}%",
            })
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        agg = analysis.get("aggregates", {})
        if agg:
            agg_rows = [{"类别": v["label"], "累计耗时(s)": round(v["total"], 3),
                         "占比": f"{v.get('pct', 0):.1f}%", "次数": v["count"]}
                        for v in sorted(agg.values(), key=lambda x: -x["total"])]
            st.markdown("**按类别汇总**")
            st.dataframe(agg_rows, use_container_width=True, hide_index=True)

        # ---- 2) 瓶颈识别 ----
        b = analysis.get("bottleneck")
        if b:
            st.warning(f"🔴 **瓶颈环节**：{b['name']}（{b['dur']:.2f}s，占整体 {b.get('pct', 0)}%）")
        if analysis.get("external_bottleneck"):
            # 要求4：瓶颈来自外部大模型API网络响应时，明确标注为外部服务问题
            st.error(analysis.get("external_notice", "瓶颈来自外部大模型API服务，本地代码无法优化提速。"))

        # ---- 2b) Token用量与费用（P1-2）----
        u = analysis.get("llm_usage") or {}
        if u.get("calls"):
            st.info(f"💰 **Token用量**：输入 {u.get('prompt_tokens', 0)} + 输出 {u.get('completion_tokens', 0)}"
                    f" = **{u.get('total_tokens', 0)} tokens**（大模型调用 {u['calls']} 次）｜"
                    f"估算费用 **{u.get('est_cost_yuan', 0)} 元**　\n\n"
                    f"<small>{u.get('price_note', '')}（可在 .env 配置 LLM_PRICE_PROMPT_PER_1K / "
                    f"LLM_PRICE_COMPLETION_PER_1K 调整）</small>", icon="💰")

        # ---- 3) 优化方案选择（后端根据本次瓶颈动态生成） ----
        st.markdown("---")
        st.markdown("**🟢 自动生成的优化方案**（由诊断引擎根据上面这次实测数据动态组装，非固定方案表）")
        plans = analysis.get("plans") or []
        active = perf_tuning.active_plan()

        if not plans:
            st.caption("本次链路未发现可自动优化的明显环节（或整体耗时过短），未生成优化方案。")
        else:
            options = ["✅ 原始完整默认模式（不启用任何优化）"] + [p["title"] for p in plans]
            default_idx = 0
            if active.get("plan_id") != "default":
                for i, p in enumerate(plans):
                    if p["id"] == active.get("plan_id"):
                        default_idx = i + 1
                        break
            choice = st.radio("选择要启用的优化方案", options, index=default_idx,
                              help="选择对【后续】审查请求生效；原始完整逻辑代码全部保留，可随时切回默认模式")
            if choice != options[0]:
                p = plans[choice - 1]
                st.markdown(f"**方案说明**：{p['what']}")
                st.success(f"**预计提升**：{p['gain_estimate']}（依据：{p['gain_basis']}）")
                st.info(f"**缺点与取舍**：{p['tradeoffs']}")
            if st.button("应用所选方案", type="primary"):
                if choice == options[0]:
                    saved = perf_tuning.set_plan("default")
                    st.success(f"已切回：{saved['title']}。后续审查请求走原始完整逻辑。")
                else:
                    p = plans[choice - 1]
                    saved = perf_tuning.set_plan(p["id"], p["title"], p.get("keys") or [])
                    st.success(f"已启用「{saved['title']}」，对后续审查请求生效。")
        st.caption(f"当前生效方案：**{active.get('title', '原始完整默认模式')}**"
                   f"（保存于 data/perf_tuning.json，可随时切回默认模式）")


def build_revised_contract(original_text: str, clauses: list) -> tuple:
    """【P1-4 业务闭环】用模型给出的逐条修改建议替换原文片段，一键生成修订版合同。
    匹配策略两级：①原文精确包含片段 → 替换；②忽略空白差异的逐字正则匹配 → 替换；
    均未命中的建议进入 unresolved 清单（原文中无法定位，附录列出，不强行改动）。
    返回 (修订版全文, 替换成功数, 未自动替换清单)。"""
    import re
    revised = original_text or ""
    replaced, unresolved = 0, []
    for c in clauses or []:
        sugg = (c.get("suggestion") or "").strip()
        span = (c.get("quoted_span") or c.get("clause_text") or "").strip()
        if not sugg or not span or span == sugg:
            continue
        if span in revised:
            revised = revised.replace(span, sugg, 1)
            replaced += 1
            continue
        # 归一化匹配：忽略片段与原文之间的空白差异（模型摘抄常见空格/换行差异）
        pat = re.compile(r"\s*".join(re.escape(ch) for ch in span if not ch.isspace()))
        m = pat.search(revised)
        if m:
            revised = revised[:m.start()] + sugg + revised[m.end():]
            replaced += 1
        else:
            unresolved.append({"clause_id": c.get("clause_id", ""),
                               "span_head": span[:60], "suggestion": sugg})
    return revised, replaced, unresolved


def _recompute_summary(data: dict) -> None:
    """单条重审替换条目后，重算风险统计（高中低计数）"""
    cs = data.get("clauses", [])
    data["risk_summary"] = {
        "total": len(cs),
        "high": sum(1 for c in cs if c.get("risk_level") == "高风险"),
        "medium": sum(1 for c in cs if c.get("risk_level") == "中风险"),
        "low": sum(1 for c in cs if c.get("risk_level") == "低风险"),
        "no_evidence_notice": (data.get("risk_summary") or {}).get("no_evidence_notice", ""),
    }


def build_review_md(data: dict, guard_msg: str = "") -> str:
    """把审查报告转成 Markdown 文本（便于保存/复制/转发）。
    内容六项齐全：原文片段/风险等级/风险描述/引用法条/修改建议/原文位置。"""
    rs = data.get("risk_summary") or {}
    f = data.get("fairness") or {}
    lines = [f"# 合同风险审查报告：{data.get('doc_name', '')}", ""]
    lines.append(f"- **我方身份**：{data.get('our_role', '')}")
    if data.get("doc_type"):
        lines.append(f"- **文档类型识别**：{data['doc_type']}（辅助信息）")
    lines.append(f"- **合同公平性总评级**：{f.get('grade', '-')}")
    lines.append(f"- **风险统计**：共 {rs.get('total', 0)} 处"
                 f"（🔴高 {rs.get('high', 0)} / 🟡中 {rs.get('medium', 0)} / 🟢低 {rs.get('low', 0)}）")
    if guard_msg:
        lines.append(f"- **校验状态**：{guard_msg}")
    lines.append(f"- **生成时间**：{datetime.now():%Y-%m-%d %H:%M}")
    lines.append("")
    lines.append(f"> {config.DISCLAIMER}")
    lines.append("")
    for i, c in enumerate(data.get("clauses", []), 1):
        lines.append(f"## 风险{i}｜{c.get('risk_level', '')}（{c.get('risk_type', '')}）｜{c.get('clause_id', '')}")
        lines.append("")
        lines.append(f"**【合同原文片段】** {c.get('quoted_span') or c.get('clause_text', '')}")
        lines.append("")
        if c.get("position"):
            lines.append(f"**【原文位置】** {c['position']}")
            lines.append("")
        lines.append(f"**【风险解读】** {c.get('risk_interpretation') or c.get('plain_explanation', '')}")
        lines.append("")
        lines.append(f"**【检索得到法律依据】**（RAG检索法条原文）")
        lines.append("")
        evs = c.get("evidences", [])
        for e in evs:
            lines.append(f"> 《{e.get('law_name', '')}》{e.get('article_no', '')}：{e.get('text', '')}"
                         f"{_law_meta_badge(e)}")
            lines.append("")
        if not evs:
            lines.append("> （缺少相关法条支撑，本条仅供参考，不能当作法律依据）")
            lines.append("")
        lines.append(f"**【合同修改建议】**（可直接复制粘贴替换原文）")
        lines.append("")
        lines.append(f"> {c.get('suggestion', '')}")
        lines.append("")
    if data.get("overall_summary"):
        lines.append("---")
        lines.append(f"**总体说明**：{data['overall_summary']}")
        lines.append("")
    lines.append("---")
    lines.append("*本报告由AI辅助生成，不能替代执业律师法律意见，不构成正式法律建议。*")
    return "\n".join(lines)


def _make_docx_bytes(data):
    import io
    from docx import Document
    doc = Document()
    doc.add_heading(data.get("title", "法律文书"), level=1)
    for p in data.get("body", "").split("\n"):
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------- 各模式输入表单 ----------
if mode == "A":
    st.header(MODE_LABELS["A"])

    # ---------- 【方案第1步】历史审查记录回看 ----------
    from multi_agents import review_history
    from multi_agents.schemas import FinalOutput, GuardCheckResult
    _hist_entries = review_history.list_reviews()
    _hist_default = "（不回看，开始新的审查）"
    _hist_options = [_hist_default] + [
        f"{e['time']}｜{e['doc_name']}｜我方:{e['our_role']}｜风险{e['risks_total']}处"
        f"｜评级{e['grade'] or '-'}" for e in _hist_entries]
    # 审查成功后需把"回看历史"下拉重置回默认项：不能在 selectbox 实例化后再写
    # st.session_state["hist_sel"]（会抛 StreamlitAPIException），改用标志位在 widget
    # 创建前先清掉旧值，让它以 options[0] 作为初始值重新初始化。
    if st.session_state.pop("_reset_hist_to_default", False):
        st.session_state.pop("hist_sel", None)
    _hist_sel = st.selectbox("🕘 回看历史审查记录", _hist_options, key="hist_sel",
                             help="选择一条历史记录即可回看当时的完整审查报告（证据/诊断/导出功能均可用）")
    if _hist_sel != _hist_default and _hist_sel != st.session_state.get("_hist_applied"):
        _idx = _hist_options.index(_hist_sel) - 1
        _entry = review_history.load_review(_hist_entries[_idx]["file"])
        if _entry:
            try:
                st.session_state["review_out"] = FinalOutput(
                    business_mode="A", data=_entry["data"],
                    guard=GuardCheckResult(**_entry["guard"]),
                    disclaimer=config.DISCLAIMER,
                    perf=_entry.get("perf"))
                st.session_state["review_original_text"] = _entry.get("original_text", "")
                st.session_state["review_focus"] = _entry.get("meta", {}).get("focus", "")
                st.session_state["hist_entry"] = _entry
                st.session_state["_hist_applied"] = _hist_sel
                st.info(f"已载入历史审查记录：{_entry['meta']['time']}《{_entry['meta']['doc_name']}》"
                        f"（可在下方直接使用导出/修订版等功能）")
            except Exception as e:
                st.error(f"历史记录载入失败：{e}")
        else:
            st.error("历史记录文件读取失败（可能已损坏）")

    # ---------- 【方案第2步】复检对比：上传对方修改后的版本，与所选历史报告三色对比 ----------
    _hist_entry = st.session_state.get("hist_entry")
    if _hist_entry and _hist_sel != _hist_default and st.session_state.get("_hist_applied") == _hist_sel:
        with st.expander("📤 复检对比：对方修改后的合同", expanded=True):
            st.caption(f"上传对方修改后的版本，将沿用历史记录的我方角色（{_hist_entry['meta'].get('our_role', '甲方')}）"
                       f"与关注点重新完整审查，并逐条对比：✅已修复 / ⚠️仍未解决 / 🔴新增风险")
            recheck_file = st.file_uploader("上传修改后的合同（pdf/docx/txt）",
                                            type=["pdf", "docx", "txt"], key="recheck_file")
            if recheck_file is not None and st.button("开始复检对比", type="primary", key="recheck_btn"):
                from multi_agents.recheck_compare import compare_reports, summary_advice
                _tmp = Path("data/_upload") / recheck_file.name
                _tmp.parent.mkdir(exist_ok=True)
                _tmp.write_bytes(recheck_file.getvalue())
                try:
                    from document_parse.parser import parse_document
                    recheck_text = parse_document(str(_tmp))
                finally:
                    Path(_tmp).unlink(missing_ok=True)
                if not (recheck_text or "").strip():
                    st.error("解析不到合同内容，请检查文件")
                else:
                    _hm = _hist_entry.get("meta", {})
                    with st.spinner("复检中：完整RAG审查 → 与历史报告逐条对比…"):
                        new_out = get_router().dispatch(
                            f"请审查该修改后的合同版本（复检对比）", mode="A",
                            doc_name=recheck_file.name, doc_text=recheck_text,
                            our_role=_hm.get("our_role", "甲方") or "甲方",
                            focus=_hm.get("focus", ""))
                    if new_out.data.get("review_error"):
                        st.error("⛔ 复检审查被拦截：" + new_out.data["review_error"])
                    else:
                        # 复检本身也是一次审查 → 存入历史（命名带"复检版"）
                        review_history.save_review(
                            doc_name=f"{recheck_file.name}（复检版）",
                            our_role=_hm.get("our_role", "甲方"), focus=_hm.get("focus", ""),
                            data=new_out.data, guard=new_out.guard.model_dump(),
                            original_text=recheck_text, perf=new_out.perf)
                        _cmp = compare_reports(_hist_entry["data"].get("clauses", []),
                                               new_out.data.get("clauses", []), recheck_text)
                        st.markdown("#### 📋 复检对比结果")
                        _s = _cmp["stats"]
                        k1, k2, k3 = st.columns(3)
                        k1.success(f"✅ 已修复 **{_s['fixed']}** 处")
                        k2.warning(f"⚠️ 仍未解决 **{_s['unresolved']}** 处")
                        k3.error(f"🔴 新增风险 **{_s['new_risks']}** 处")
                        st.info(summary_advice(_cmp))
                        if _cmp["fixed"]:
                            with st.expander(f"✅ 已修复（{_s['fixed']}处）—— 修改已被采纳", expanded=False):
                                for it in _cmp["fixed"]:
                                    st.markdown(f"- {it['clause_id']}（{it['risk_level']}）｜"
                                                f"原文：{it['quoted_span'][:60]}…｜{it['note']}")
                        if _cmp["unresolved"]:
                            with st.expander(f"⚠️ 仍未解决（{_s['unresolved']}处）—— 下一轮协商重点", expanded=True):
                                for it in _cmp["unresolved"]:
                                    nc = it.get("new_clause")
                                    st.markdown(f"- **{it['clause_id']}**（{it['risk_level']}）｜{it['quoted_span'][:80]}…")
                                    st.markdown(f"  - 历史修改建议：{it['suggestion'][:120] or '（无）'}")
                                    st.markdown(f"  - 法条依据：{'、'.join(it['laws']) or '（无）'}｜{it['note']}")
                                    if nc:
                                        st.markdown(f"  - ↳ 本版对应标出：{nc['quoted_span'][:80]}…")
                        if _cmp["new_risks"]:
                            with st.expander(f"🔴 新增风险（{_s['new_risks']}处）—— 谨防夹带", expanded=True):
                                for it in _cmp["new_risks"]:
                                    st.markdown(f"- **{it['clause_id']}**（{it['risk_level']}）｜{it['quoted_span'][:80]}…"
                                                f"｜{it['risk_interpretation'][:80]}")
                        st.caption("本次复检的完整报告已存入历史记录（命名含“复检版”），可随时回看。")

    uploaded = st.file_uploader("上传合同/文书（pdf/docx/txt）", type=["pdf", "docx", "txt"])
    pasted = st.text_area("或粘贴文书文本", height=160)
    our_role = st.radio("我方身份", ["甲方", "乙方"], horizontal=True)
    hint = st.text_input("补充说明（可选）", placeholder="例：我是租房的租客，这是一份租房合同")
    focus = st.text_input("重点关注（可选，多个用逗号分隔）",
                          placeholder="例：违约金, 押金, 违约责任, 竞业限制, 管辖法院",
                          help="填写后：检索优先召回相关法条，报告把涉及关注点的风险排在前面；不填则走默认审查")
    if st.button("开始审查", type="primary"):
        # 【P0-续-5 流式预览友好化】不再展示原始JSON文本，改为实时解析的进度提示
        # （"已识别 N 条风险点…"），后端JSON生成逻辑不变，仅改变预览渲染方式
        from frontend.stream_preview import stream_progress_text
        stream_box = st.empty()
        stream_acc = {"text": ""}

        def _stream_cb(delta: str):
            stream_acc["text"] += delta
            stream_box.markdown(stream_progress_text(stream_acc["text"]))

        with st.spinner("RAG检索法条 → 多Agent分析 → Guard校验中…"):
            if uploaded is not None:
                suffix = Path(uploaded.name).suffix
                tmp = Path("data/_upload") / uploaded.name
                tmp.parent.mkdir(exist_ok=True)
                tmp.write_bytes(uploaded.getvalue())
                from document_parse.parser import parse_document
                from multi_agents import performance as perf_mod
                _t = time.perf_counter()
                doc_text = parse_document(str(tmp))
                # 【性能埋点】文档解析发生在请求链路计时开始前，记为前置环节并入本次诊断
                perf_mod.record_pre_stage(f"文档解析（{suffix or 'txt'}）",
                                          time.perf_counter() - _t, "parse",
                                          {"file": uploaded.name, "chars": len(doc_text)})
                out = get_router().dispatch(hint or "请审查该文书", mode="A", doc_name=uploaded.name,
                                            doc_text=doc_text, our_role=our_role, focus=focus,
                                            stream_callback=_stream_cb)
            else:
                out = get_router().dispatch(hint or "请审查以下文书", mode="A",
                                            doc_text=pasted, our_role=our_role, focus=focus,
                                            stream_callback=_stream_cb)
        stream_box.empty()  # 生成完毕，清除实时预览，渲染最终完整报告
        # 报告持久化：支持单条"重新审查本条"后原地替换
        st.session_state["review_out"] = out
        st.session_state["review_focus"] = focus
        st.session_state["review_original_text"] = doc_text if uploaded is not None else pasted
        # 【方案第1步】审查成功自动存入历史（含原始合同文本，供复检对比与回看；失败不阻断）
        if out.business_mode == "A" and not out.data.get("review_error"):
            _saved = review_history.save_review(
                doc_name=uploaded.name if uploaded is not None else "粘贴文本审查",
                our_role=our_role, focus=focus,
                data=out.data, guard=out.guard.model_dump(),
                original_text=st.session_state["review_original_text"],
                perf=out.perf)
            if _saved:
                st.session_state["_hist_applied"] = _hist_default
                st.session_state["_reset_hist_to_default"] = True
                st.toast("已存入历史审查记录 🕘", icon="🕘")

    if st.session_state.get("review_out") is not None:
        render_final(st.session_state["review_out"])
        render_perf_panel()  # 【性能诊断】最近一次审查的全链路耗时 + 优化方案选择

elif mode == "B":
    st.header(MODE_LABELS["B"])
    case = st.text_area("描述您遇到的纠纷案情（欠薪/借钱不还/押金/交通事故等）", height=150,
                        placeholder="例：公司拖欠我三个月工资共2万元，一直说下月发，微信记录都在…")
    if st.button("开始咨询", type="primary") and case.strip():
        with st.spinner("分析案情 → 检索法条 → 规划维权路线 → Guard校验中…"):
            out = get_router().dispatch(case, mode="B")
        render_final(out)

elif mode == "C":
    st.header(MODE_LABELS["C"])
    doc_type = st.selectbox("文书类型", ["起诉状", "答辩状", "借条", "离职申请书", "调解申请书"])
    facts = st.text_area("填写案件事实要素（当事人、时间、金额、经过、诉求）", height=150)
    if st.button("生成初稿", type="primary") and facts.strip():
        with st.spinner("检索法条 → 起草文书 → Guard校验中…"):
            out = get_router().dispatch(facts, mode="C", doc_type=doc_type)
        render_final(out)

elif mode == "D":
    st.header(MODE_LABELS["D"])
    subject = st.radio("体检对象", ["个人", "企业"], horizontal=True)
    scene = st.text_area("描述业务/生活场景", height=130,
                         placeholder="例（个人）：朋友借我银行卡走账；例（企业）：我们小公司给员工发现金工资不交社保…")
    if st.button("开始体检", type="primary") and scene.strip():
        with st.spinner("检索法条 → 风险评估 → Guard校验中…"):
            out = get_router().dispatch(scene, mode="D",
                                        subject_type="personal" if subject == "个人" else "enterprise")
        render_final(out)

elif mode == "E":
    st.header(MODE_LABELS["E"])
    q = st.text_input("输入法律名词或生活场景问题",
                      placeholder="例：借钱给别人利息最高能约定多少？什么是竞业限制？")
    if st.button("提问", type="primary") and q.strip():
        with st.spinner("检索法条 → 大白话解释 → Guard校验中…"):
            out = get_router().dispatch(q, mode="E")
        render_final(out)

# ---------- 【新增】知识库管理后台（与上述 5 个业务模式并列的管理员入口） ----------
# 纯增量分支：不改动上方任何业务分支的逻辑。
# 本入口不调用 RouterAgent，不经过 Guard 校验链路，与业务问答完全隔离。
elif mode == "F":
    try:
        from frontend.kb_admin import render_kb_admin_page
    except ImportError:  # 兼容以 frontend/ 为工作目录启动的场景
        from kb_admin import render_kb_admin_page
    render_kb_admin_page()
