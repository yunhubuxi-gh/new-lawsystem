# 容器部署说明

本目录提供基于 Docker Compose 的一键部署方案。**与本机手动启动（`start-dev.bat`）互斥**，因为会占用相同服务；端口已错开（见下表），但数据库和缓存是两套独立环境。

## 端口

| 服务 | 容器内 | 宿主机 | 说明 |
|---|---|---|---|
| MySQL | 3306 | 3307 | 错开本机 MySQL |
| 后端 | 8000 | 8001 | 错开本机后端 |
| 前端 | 80 | 8080 | nginx 托管 + 反代 |
| Redis（可选） | 6379 | 6380 | 需 `--profile with-redis` |

## 启动步骤

在项目根目录执行：

```bash
# 1. 配置环境变量
copy deploy\.env.example deploy\.env
# 编辑 deploy/.env，至少修改 JWT_SECRET 与 MYSQL_ROOT_PASSWORD

# 2. 构建并启动
docker compose -f deploy/docker-compose.yml up -d --build

# 3. 查看日志（entrypoint 会自动执行迁移与种子）
docker compose -f deploy/docker-compose.yml logs -f backend
```

访问 http://localhost:8080 ，后端 API 文档 http://localhost:8001/docs 。

默认管理员：`admin`，初始密码见 `backend/scripts/seed.py` 的 `DEFAULT_ADMIN_PASSWORD`（首次登录后请立即修改）。

## 说明

- **数据库迁移与种子**：容器启动时 `entrypoint.sh` 自动执行 `alembic upgrade head` 与 `python -m scripts.seed`（幂等，可重复运行）。
- **嵌入模型**：镜像不预置 bge 权重（2.5G）；首次启动会按需下载到 `hf_cache` 卷。如需完全离线，可预先把本机 `~/.cache/huggingface/hub` 复制进该卷。
- **LLM**：`.env` 中 `LLM_API_KEY` 留空即离线演示模式，不调用任何大模型。
- **Redis**：默认不启用，缓存自动降级内存；启用用 `docker compose -f deploy/docker-compose.yml --profile with-redis up -d`，并把 `.env` 的 `REDIS_URL` 设为 `redis://redis:6379/0`。
- **数据持久化**：MySQL 数据在 `mysql_data` 卷、运行时数据在 `app_data` 卷，删除容器不会丢数据。

## 停止

```bash
docker compose -f deploy/docker-compose.yml down
# 如需连同数据卷一起删除（危险，不可逆）：
# docker compose -f deploy/docker-compose.yml down -v
```
