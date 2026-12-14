# 后端镜像：Python 3.13 + 依赖 + 迁移 + 种子 + uvicorn
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 依赖清单放在 backend/ 下，先复制单独安装以利用构建缓存
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# 复制后端代码、数据库迁移、上层共享模块（legal_rag / multi_agents / document_parse / config.py）
COPY backend/ ./backend/
COPY config.py ./config.py
COPY legal_rag/ ./legal_rag/
COPY multi_agents/ ./multi_agents/
COPY document_parse/ ./document_parse/
COPY knowledge_base/ ./knowledge_base/
COPY llm_client.py ./llm_client.py
COPY log_utils.py ./log_utils.py

# uvicorn 从 backend 目录启动，保证 app.main 可导入
WORKDIR /app/backend

# 入口脚本：等 MySQL 就绪 → 迁移 → 种子 → 启动服务
COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/entrypoint.sh"]
