# -*- coding: utf-8 -*-
"""
文档解析模块：解析 docx / pdf / txt / md；扫描件PDF集成 pytesseract OCR。

⛔ 永久安全禁令：本模块只解析【调用方传入的本地文件路径】，不下载、不抓取、
   不访问任何网站，也不存在任何联网取数逻辑。
"""
import re
from pathlib import Path


def sanitize_contract_text(text: str):
    """上传合同文本预处理（清理多余空行/大量空格/乱码字符/无效特殊符号）。
    返回 (干净文本, 索引映射)：干净文本仅用于RAG检索与大模型分析的内部处理；
    索引映射 imap[i] = 干净文本第i个字符在用户原文中的下标，用于把审查结果
    映射回用户原文（报告片段按原文回填，不改用户原始合同文字）。
    清理规则：
    - 统一换行（CRLF/CR → LF），去除BOM/零宽字符/软连字符；
    - 删除控制字符（保留换行）、U+FFFD替换符、私用区乱码字符；
    - 全角空格/制表符 → 单个空格；连续空格压缩为1个；
    - 连续空行压缩为最多1个空行（保留条款段落结构）。
    """
    if not text:
        return "", []
    out = []
    imap = []
    NL = "\n"
    SPACE_CHARS = ("\t", "　")  # 制表符/全角空格 → 半角空格
    for i, ch in enumerate(text):
        o = ord(ch)
        if ch == "\r" or o == 0xFEFF or 0x200B <= o <= 0x200F or o == 0x00AD \
                or 0xE000 <= o <= 0xF8FF or o == 0xFFFD:
            continue  # CR/零宽/BOM/软连字符/私用区乱码/替换符：直接删除
        if o < 32 and ch != NL:
            continue  # 其余控制字符删除
        if ch == NL:
            # 连续空行最多保留1个空行（最多两个连续换行）
            if len(out) >= 2 and out[-1] == NL and out[-2] == NL:
                continue
            if out and out[-1] == " ":
                out.pop(); imap.pop()  # 去掉换行前悬空空格
            out.append(NL); imap.append(i)
            continue
        if ch in SPACE_CHARS:
            ch = " "
        if ch == " " and out and out[-1] in (" ", NL):
            continue  # 行首空格/连续空格压缩
        out.append(ch); imap.append(i)
    joined = "".join(out)
    clean = joined.strip(NL)
    cut_head = len(joined) - len(joined.lstrip(NL))
    imap = imap[cut_head:cut_head + len(clean)]
    return clean, imap

# Markdown 排版装饰（仅去装饰，不改条文文字）
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s*")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def parse_document(file_path: str) -> str:
    """根据扩展名分发到对应解析器，返回纯文本。"""
    suffix = Path(file_path).suffix.lower()
    if suffix == ".docx":
        return _parse_docx(file_path)
    if suffix == ".pdf":
        return _parse_pdf(file_path)
    if suffix == ".txt":
        return Path(file_path).read_text(encoding="utf-8", errors="ignore")
    if suffix in (".md", ".markdown"):
        return _parse_markdown(file_path)
    raise ValueError(f"暂不支持的文件类型：{suffix}（支持 txt/md/docx/pdf）")


def _parse_docx(file_path: str) -> str:
    from docx import Document
    doc = Document(file_path)
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:  # 合同常用表格（付款计划等）
        for row in table.rows:
            parts.append("\t".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def _parse_markdown(file_path: str) -> str:
    """解析 Markdown 法条文本（.md / .markdown）。

    只剥离 Markdown 排版装饰，绝不改动条文文字：
      - YAML front matter 分隔行（---）、站点标记行（bookHidden:）
      - HTML 注释行（<!-- ... -->）
      - 标题符号（# / ## / ###）与粗体符号（**）
    保留：目录、编/章节标题、条号与全部条文正文，
    使切片模块能按「第X条」正常分块。
    """
    raw = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    lines = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").replace("　", " ").split("\n"):
        s = line.strip()
        if s == "---" or s.startswith("bookHidden"):
            continue
        if s.startswith("<!--") and s.endswith("-->"):
            continue
        lines.append(_MD_BOLD_RE.sub(r"\1", _MD_HEADING_RE.sub("", line)))
    return "\n".join(lines)


def _parse_pdf(file_path: str) -> str:
    import fitz  # PyMuPDF
    doc = fitz.open(file_path)
    texts = []
    for page in doc:
        text = page.get_text().strip()
        if text:
            texts.append(text)
        else:
            # 文本层为空 → 视为扫描件，走 OCR
            text = _ocr_page(page)
            if text:
                texts.append(text)
    return "\n".join(texts)


def _ocr_page(page) -> str:
    """扫描件OCR（需安装 pytesseract 与 Tesseract-OCR，含中文语言包 chi_sim）。"""
    try:
        import pytesseract
        from PIL import Image
        import io
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(img, lang="chi_sim")
    except Exception as e:
        print(f"[parser] OCR不可用或失败：{e}")
        return ""


def split_clauses(text: str):
    """将合同文本切分为条款列表：以"第X条"短标题行作为新条款起点，标题归入本条款。"""
    clauses, buf = [], []
    for line in text.split("\n"):
        s = line.strip()
        if not s or s.startswith("#"):  # 跳过元数据注释行
            continue
        is_heading = len(s) < 40 and s.startswith("第") and "条" in s[:8]
        if is_heading and buf:
            clauses.append("\n".join(buf))  # 先收尾上一条款
            buf = [s]
        else:
            buf.append(s)
    if buf:
        clauses.append("\n".join(buf))
    return clauses
