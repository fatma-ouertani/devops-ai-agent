@echo off
title AIDA — Startup
echo ====================================
echo  AIDA — Mission Control Startup
echo ====================================
echo.

:: ── SonarQube Docker ─────────────────────────────────────────────────────────
echo [0/4] Verification SonarQube Docker...
docker inspect sonarqube >nul 2>&1
if %errorlevel% == 0 (
    docker start sonarqube >nul 2>&1
    echo       SonarQube deja installe — redemarre ^(port 9000^)
) else (
    echo       Premiere installation SonarQube Community...
    docker run -d --name sonarqube -p 9000:9000 sonarqube:community >nul 2>&1
    if %errorlevel% == 0 (
        echo       SonarQube lance ^(premier demarrage ~60s^)
    ) else (
        echo       ATTENTION: Docker non disponible — SonarQube skipped
    )
)

:: Start backend in a new window
echo [1/4] Demarrage du backend FastAPI (port 8765)...
start "AIDA Backend" cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8765 --reload"

:: Wait for backend to start
timeout /t 4 /nobreak > nul

:: Start Direction C frontend (principal)
echo [2/4] Demarrage du frontend Direction C (port 5174)...
start "AIDA Frontend Direction-C" cmd /k "cd /d %~dp0\Front-R && npm run dev"

:: Start old React frontend (optionnel)
echo [3/4] Demarrage du frontend React (port 5173)...
start "AIDA Frontend React" cmd /k "cd /d %~dp0\frontend-react && npm run dev"

echo.
echo ====================================
echo  URLs disponibles:
echo  - INTERFACE PRINCIPALE  : http://localhost:5174      ^<-- Direction C (nouveau)
echo  - Interface Mission Ctrl: http://localhost:8765/ui
echo  - Interface React       : http://localhost:5173
echo  - API Docs              : http://localhost:8765/docs
echo  - Sante backend         : http://localhost:8765/health
echo  - SonarQube             : http://localhost:9000      ^<-- admin/admin
echo ====================================
echo.
echo Appuyez sur une touche pour ouvrir Direction C...
pause > nul
start http://localhost:5174
