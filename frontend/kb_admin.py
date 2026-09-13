# -*- coding: utf-8 -*-
"""
【新增】法律知识库管理后台（仅管理员使用）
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
  5. 📌 本页面是本项目【唯一】的法条入库入口，只读取管理员手动上传的本地文件，
        后台不存在任何自动联网拉取法条的隐藏逻辑，也不会自动批量扫描本地文件夹入库。
================================================================
⚠️ 本页面仅用于知识库维护，普通用户不应使用。

功能：
1. 📤 文档上传入库：txt/md/docx/pdf + 元数据（法律名称/分类标签/生效修订时间）
   → 切片 / 向量化 / 写入 ChromaDB 向量库
2. 📚 已入库文档列表：文档名称/分类标签/生效时间/入库时间，支持单条与批量删除
3. 🔍 检索调试面板：输入关键词直接调底层 RAG 检索接口（不经过 Agent 大模型），
   展示原始召回 chunk 片段 + 元数据 + 检索得分
4. 📊 入库自检：入库统计、向量后端状态、最近检索日志

两种使用方式（同一份代码，两种入口）：
  ① 内嵌为主前端的第 6 个入口（推荐）：
     streamlit run frontend/app.py   → 左侧「选择业务模式」选「🗄️ 知识库管理」
  ② 独立启动为管理员专用后台：
     streamlit run frontend/kb_admin.py --server.port 8502
================================================================
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from legal_rag.kb_manager import CATEGORIES, get_kb_manager
from legal_rag.retriever import get_rag
import config


@st.cache_resource
def kb():
    """全局单例：管理页与管理接口复用同一份入库登记与索引"""
    return get_kb_manager()


@st.cache_resource
def rag():
    return get_rag()


def _check_admin_password() -> bool:
    """【P0-续-3 安全加固】知识库管理页管理员口令校验。
    口令从配置读取（.env 的 KB_ADMIN_PASSWORD，绝不硬编码在代码里）：
    - 未配置口令 → 直接拒绝并提示配置方法（防止裸奔）；
    - 校验通过后记入 session_state，本次会话内免重复输入。"""
    expected = (config.KB_ADMIN_PASSWORD or "").strip()
    if not expected:
        st.error("⛔ 知识库管理已锁定：未配置管理员口令。"
                 "请在项目根目录 .env 中设置 KB_ADMIN_PASSWORD=你的管理口令 后重启服务。", icon="🔒")
        return False
    if st.session_state.get("kb_admin_auth_ok"):
        return True
    pwd = st.text_input("管理员口令", type="password",
                        help="知识库管理为管理员专用功能，请输入 .env 中 KB_ADMIN_PASSWORD 配置的口令")
    if not pwd:
        st.warning("🔒 请输入管理员口令后使用知识库管理功能。", icon="🔒")
        return False
    if pwd != expected:
        st.error("❌ 管理员口令错误，无法访问知识库管理功能。", icon="🔒")
        return False
    st.session_state["kb_admin_auth_ok"] = True
    st.success("✅ 口令校验通过，已解锁知识库管理功能（本次会话内有效）。")
    return True


def render_kb_admin_page():
    """把知识库管理后台渲染到当前 Streamlit 容器中。

    既可被 frontend/app.py 内嵌调用（作为并列的第 6 个入口），
    也可由本文件 __main__ 独立启动。本函数不含 st.set_page_config。
    """
    # ---------- P0-续-3 安全加固：口令校验不通过时，不渲染任何管理操作 ----------
    if not _check_admin_password():
        return

    M = kb()
    R = rag()

    # ---------- 管理员后台隔离提示 ----------
    st.error("🔒 **知识库管理仅管理员使用** —— 本页面用于法律条文入库与检索调试，"
             "普通用户请勿使用。业务功能请切换到其他业务入口"
             "（合同审查/维权咨询/文书生成/合规体检/普法问答）。", icon="🔒")
    st.title("🗄️ 法律知识库管理后台")
    st.caption("法条入库 · 清单维护 · 检索调试｜入库法条由全部Agent共用的统一RAG知识库检索")

    # ---------- ⛔ 永久安全禁令（页面显眼位置固定展示） ----------
    st.warning(
        "⛔ **永久安全禁令（全项目强制生效）**\n\n"
        "> **禁止使用程序自动抓取政府官网法条。本项目法律素材来源仅限本地开源数据集"
        "或人工复制保存的本地文档。**\n\n"
        "1. ❌ 永久禁止编写、运行任何爬虫、网页抓取、HTTP批量请求、并发访问、爆破、"
        "自动翻页、IP轮换、代理抓取代码；\n"
        "2. ❌ 永久禁止自动化访问、拉取、采集国家法律法规数据库、各级人民政府、法院、"
        "司法等一切政府官方网站；\n"
        "3. ✅ 法律文本仅允许两种来源：① 已下载至本地的法律文本文件；② 从公开GitHub"
        "仓库下载的打包好的静态数据集（仅下载仓库内已存在的文本文件，不运行仓库内任何爬虫脚本）；\n"
        "4. ⛔ 任何时候都不得主动联网抓取政府网站获取法条；本禁令对项目后续迭代、"
        "功能更新、知识库扩充全程生效；\n"
        "5. 📌 **本页面是本项目唯一的法条入库入口**，只读取您手动上传的本地文件 —— "
        "后台**不存在**任何自动联网拉取法条的隐藏逻辑，"
        "也**不会**自动批量扫描本地文件夹入库。",
        icon="⛔")

    # ============================================================ 顶部状态条
    status = R.chroma.status()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("入库法律数", f"{len(M.registry.get('docs', []))}")
    c2.metric("入库法条总数", f"{len(M.chunks)}")
    c3.metric("向量后端", R.vector_backend())
    c4.metric("向量库条数", f"{status.get('count', 0)}")
    if not status.get("available"):
        st.warning(f"⚠️ ChromaDB 不可用，已自动降级为原 FAISS/numpy 向量路径（业务不受影响）。"
                   f"原因：{status.get('error', '')[:200]}")

    tabs = st.tabs(["📤 文档上传入库", "📚 入库清单管理", "🔍 检索测试面板", "📊 入库自检"])

    # ============================================================ 1. 上传入库
    with tabs[0]:
        st.subheader("📤 上传法律条文文件并入库")
        st.caption("支持 txt / md / docx / pdf。系统会严格按【单法条粒度】切片（一条法条=一个知识块），"
                   "并为每条法条绑定完整元数据（法律名称/法条编号/分类标签/生效时间/主责Agent）。")

        up = st.file_uploader("选择法律条文文件", type=["txt", "md", "markdown", "docx", "pdf"],
                              key="kb_upload")
        col1, col2, col3 = st.columns(3)
        with col1:
            law_name = st.text_input("法律/文档名称", placeholder="例：中华人民共和国劳动合同法",
                                     help="留空则取文件名")
        with col2:
            category = st.selectbox("分类标签", CATEGORIES, key="kb_category",
                                    index=CATEGORIES.index("民商事") if "民商事" in CATEGORIES else 0)
        with col3:
            revision = st.text_input("生效修订时间", placeholder="例：2012修正 / 2013-07-01")

        effective_date = st.text_input("生效日期（可选）", placeholder="例：2013-07-01")
        st.info("⚠️ 入库前请确认：① 文件为**现行有效**法律条文原文；② 已剔除废止/被替代法律"
                "（系统内置废止黑名单会二次过滤）；③ 法条格式形如「第一条 ……」，一条一段最佳。")

        if st.button("🚀 执行入库（切片 → 向量化 → 写入向量库）", type="primary"):
            if up is None:
                st.warning("请先选择要上传的法律条文文件。")
            else:
                with st.spinner("正在切片、绑定元数据、向量化并写入向量库…"):
                    res = M.ingest_bytes(up.getvalue(), filename=up.name, law_name=law_name,
                                         category=category, revision=revision,
                                         effective_date=effective_date)
                if not res.get("ok"):
                    st.error(f"❌ 入库失败：{res.get('error')}")
                else:
                    d = res["document"]
                    st.success(f"✅ 入库成功：**{d['law_name']}** 共 {d['chunk_count']} 条法条"
                               f"（分类标签：{d['category']}｜主责Agent：{d['agent'] or '-'}）")
                    s = res.get("chunk_stats", {})
                    m1, m2, m3, m4 = st.columns(4)
                    m1.metric("入库法条数", s.get("article_count", 0))
                    m2.metric("章数", s.get("chapters", 0))
                    m3.metric("首条", s.get("first_article", "-") or "-")
                    m4.metric("末条", s.get("last_article", "-") or "-")
                    if s.get("gap_articles"):
                        st.warning(f"条号断档（可能原文缺失）：{s['gap_articles']}")
                    if s.get("oversize_articles"):
                        st.warning(f"超长法条（>{config.MAX_ARTICLE_CHARS}字）：{s['oversize_articles']}")
                    removed = {k: res.get(k, 0) for k in
                               ("removed_repealed", "removed_duplicated", "removed_invalid")}
                    if any(removed.values()):
                        st.info(f"自检剔除：废止 {removed['removed_repealed']} 条、"
                                f"重复 {removed['removed_duplicated']} 条、"
                                f"不完整 {removed['removed_invalid']} 条")
                    st.caption(f"当前向量后端：{res['index']['vector_backend']}｜"
                               f"索引法条总数：{res['index']['total_chunks']}")
                    st.button("🔄 刷新清单", on_click=st.rerun)

        with st.expander("📄 入库格式说明与示例"):
            st.markdown("""
**推荐格式**（一条法条一段，段首为条号）：
```
中华人民共和国劳动合同法
（2012年12月28日修正）

第一章 总则

第一条 为了完善劳动合同制度，明确劳动合同双方当事人的权利和义务……

第二条 中华人民共和国境内的企业、个体经济组织……
```
- 支持上传 **txt / md / docx / pdf**；md 文件会自动剥离 Markdown 排版符号（#、**、front matter），
  只保留条文正文与编章节标题；
- 系统会**自动跳过目录行、页码、页眉页脚**；
- 条号支持中文（第一条/第五百零九条）与阿拉伯数字（第10条，自动归一化为第十条）；
- 同一部法律+同分类标签重复上传 → **覆盖更新**，不会产生重复法条；
- 未解析出合法条号的内容不会入库（宁可少收，不可错收）；
- 若一份文件未解析出任何条号，会明确提示失败原因，**不会静默写入空内容**。
            """)

    # ============================================================ 2. 入库清单管理
    with tabs[1]:
        st.subheader("📚 已入库文档列表")
        docs = M.list_documents()
        if not docs:
            st.info("知识库为空。请先在【📤 文档上传入库】页上传法律条文文件。")
        else:
            try:
                import pandas as pd
                df = pd.DataFrame([{
                    "文档名称": d.get("law_name", ""),
                    "分类标签": d.get("category", ""),
                    "生效时间": d.get("effective_date", "") or d.get("revision", "") or "-",
                    "入库时间": d.get("ingested_at", ""),
                    "法条条数": d.get("chunk_count_now", d.get("chunk_count", 0)),
                    "主责Agent": d.get("agent", "") or "-",
                    "doc_id": d.get("doc_id", ""),
                } for d in docs])
                st.dataframe(df, use_container_width=True, hide_index=True)
            except Exception:
                for d in docs:
                    st.markdown(f"- **{d.get('law_name')}**｜{d.get('category')}｜"
                                f"生效 {d.get('effective_date') or '-'}｜"
                                f"{d.get('chunk_count_now', d.get('chunk_count'))} 条｜"
                                f"入库时间 {d.get('ingested_at')}｜`{d.get('doc_id')}`")

            st.divider()
            st.markdown("#### 🗑️ 删除入库文档（同步删除向量库内对应法条）")
            label_map = {d["doc_id"]: f"{d.get('law_name')}（{d.get('chunk_count_now', 0)}条）"
                         for d in docs}

            colA, colB = st.columns(2)
            with colA:
                st.markdown("**单条删除**")
                one = st.selectbox("选择要删除的文档", list(label_map.keys()),
                                   format_func=lambda k: label_map.get(k, k), key="del_one")
                if st.button("删除该文档", key="btn_del_one"):
                    res = M.delete_document(one)
                    st.success(f"已删除：{res.get('deleted')}（移除 {res.get('removed_chunks')} 条法条）")
                    st.rerun()
            with colB:
                st.markdown("**批量删除**")
                many = st.multiselect("选择多个文档", list(label_map.keys()),
                                      format_func=lambda k: label_map.get(k, k), key="del_many")
                if st.button(f"批量删除（已选 {len(many)} 个）", key="btn_del_many"):
                    if not many:
                        st.warning("请先选择要删除的文档。")
                    else:
                        res = M.delete_documents(many)
                        st.success(f"批量删除完成：成功 {res.get('deleted_count')} 个")
                        st.rerun()

    # ============================================================ 3. 检索测试面板
    with tabs[2]:
        st.subheader("🔍 知识库检索调试面板")
        st.caption("直接调用底层 RAG 检索接口（**不经过任何 Agent 大模型、不经过 Guard**），"
                   "返回原始召回结果，用于验证『法条能不能搜出来』、排查检索失败问题。")

        q = st.text_input("输入检索关键词",
                          placeholder="例：民法典 租赁合同 / 劳动合同法 试用期 / 刑法 帮信罪",
                          key="rt_query")
        c1, c2, c3 = st.columns([1, 1, 2])
        with c1:
            top_k = st.number_input("召回条数", 1, 30, config.HYBRID_TOP_K)
        with c2:
            domain = st.selectbox("按主责Agent过滤（可选）",
                                  ["", "civil_agent", "labor_agent",
                                   "criminal_agent", "admin_compliance_agent"],
                                  format_func=lambda x: x or "不过滤")
        with c3:
            st.caption(f"当前知识库：{len(M.chunks)} 条法条｜向量后端：{R.vector_backend()}")

        if st.button("🔍 开始检索", type="primary") and q.strip():
            res = M.retrieval_test(q, top_k=int(top_k), agent_domain=domain)
            if not res.get("ok"):
                st.error(res.get("error", "检索失败"))
            elif res["hit_count"] == 0:
                st.warning(res["message"])
            else:
                st.success(res["message"])
                for i, e in enumerate(res["evidences"], 1):
                    with st.expander(f"**{i}. {e['law_name']} {e['article_no']}**　"
                                     f"得分 {e['score']}　（{e['search_type']}）", expanded=(i <= 3)):
                        st.markdown(f"**法条原文**：{e['text']}")
                        st.markdown(f"**章节**：{e.get('chapter') or '-'}")
                        st.markdown(f"**分类标签**：{'、'.join(e.get('scenario_tags') or []) or '-'}｜"
                                    f"**主责Agent**：{e.get('agent_domain') or '-'}")
                        st.markdown(f"**修订版本**：{e.get('revision') or '-'}｜"
                                    f"**生效日期**：{e.get('effective_date') or '-'}")
                        st.caption(f"doc_id={e.get('doc_id') or '-'}｜检索得分={e['score']}")

        st.divider()
        with st.expander("🧾 最近检索日志（排查检索失败）"):
            st.text(R.log_text(limit=10))
            if config.RETRIEVAL_LOG_PATH.exists():
                st.caption(f"完整日志已落盘：{config.RETRIEVAL_LOG_PATH}")

    # ============================================================ 4. 入库自检
    with tabs[3]:
        st.subheader("📊 入库自检")
        sm = M.summary()
        a, b, c = st.columns(3)
        a.metric("入库法律数", sm["total_documents"])
        b.metric("入库法条数", sm["total_chunks"])
        c.metric("向量后端", sm["vector_backend"])
        if sm["by_law"]:
            st.markdown("#### 按法律统计")
            st.table({"法律名称": list(sm["by_law"].keys()),
                      "法条条数": list(sm["by_law"].values())})
            st.markdown("#### 按分类标签统计")
            st.table({"分类标签": list(sm["by_category"].keys()),
                      "法条条数": list(sm["by_category"].values())})
        else:
            st.info("知识库为空：尚无任何法律条文入库。入库后此处将显示按法律/按分类的条数统计。")

        st.divider()
        if st.button("🔧 重建检索索引（BM25 + 向量库）"):
            info = M.rebuild_index()
            st.success(f"索引已重建：法条 {info['total_chunks']} 条｜向量后端 {info['vector_backend']}")
        st.caption("提示：如果检索效果异常，可先尝试重建索引；仍无效时用【🔍 检索测试面板】查看日志定位。")


# 独立启动入口：streamlit run frontend/kb_admin.py --server.port 8502
# （被 frontend/app.py 内嵌 import 时不会执行，避免重复调用 set_page_config）
if __name__ == "__main__":
    st.set_page_config(page_title="法律知识库管理后台", page_icon="🗄️", layout="wide")
    render_kb_admin_page()
