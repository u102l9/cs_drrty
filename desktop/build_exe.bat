@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo   快对 AI 反代 · Windows exe 构建
echo ============================================
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto fail
python -m PyInstaller --clean --noconfirm desktop\KdProxy.spec
if errorlevel 1 goto fail
echo.
echo [OK] 产物: dist\KdProxy.exe
echo      把 config.json 放在 exe 同目录可覆盖内置配置（可选）
echo      直接双击运行，浏览器打开 http://127.0.0.1:8787
goto end
:fail
echo [FAIL] 构建失败，请检查 Python 版本（需 3.10+）
:end
pause
