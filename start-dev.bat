@echo off
chcp 65001 >NUL
setlocal

echo ============================================
echo  Legal Agent System - Development Startup
echo ============================================
echo.

if not exist "%~dp0backend\.venv\Scripts\python.exe" (
    echo [ERROR] Backend virtualenv not found: backend\.venv
    exit /b 1
)
if not exist "%~dp0frontend-vue\node_modules" (
    echo [ERROR] Frontend dependencies not installed. Run: npm install  in frontend-vue
    exit /b 1
)

set "EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5"
set "EMBED_DIM=512"

echo [1/2] Backend  -^> http://127.0.0.1:8000/docs
start "LegalBackend" /D "%~dp0backend" cmd /K ""%~dp0backend\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000"

echo [2/2] Frontend -^> http://127.0.0.1:5173
start "LegalFrontend" /D "%~dp0frontend-vue" cmd /K "npm run dev -- --host 127.0.0.1 --port 5173"

echo.
echo Services are running in two separate windows.
echo Close each window to stop that service.
echo.
echo Prerequisites: MySQL on 127.0.0.1:3306 with database legal_review.
echo Celery is optional: without CELERY_BROKER_URL the API uses a thread pool.
endlocal
