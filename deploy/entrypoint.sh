#!/bin/sh
set -e

echo "[entrypoint] 等待数据库就绪..."
python - <<'PY'
import os, time
import pymysql
host = os.getenv("DB_HOST", "mysql")
port = int(os.getenv("DB_PORT", "3306"))
user = os.getenv("DB_USER", "root")
pwd  = os.getenv("DB_PASSWORD", "")
for i in range(60):
    try:
        conn = pymysql.connect(host=host, port=port, user=user, password=pwd, charset="utf8mb4")
        conn.close()
        print("[entrypoint] 数据库已就绪")
        break
    except Exception as e:
        if i == 59:
            raise
        time.sleep(2)
PY

echo "[entrypoint] 执行数据库迁移..."
python -m alembic upgrade head

echo "[entrypoint] 初始化种子数据（幂等）..."
python -m scripts.seed

echo "[entrypoint] 启动后端..."
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
