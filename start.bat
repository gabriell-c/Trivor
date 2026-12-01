REM Start usando o venv da raiz — backend e frontend em janelas separadas

REM Backend (nova janela)
REM Usa o Python do venv da raiz — o python global não tem uvicorn em PC novo.
REM Se venv/ não existir: crie na raiz com `python -m venv venv` e
REM `venv\Scripts\pip install -r backend\requirements.txt`.
REM Para expor na rede: set TRIVOR_ALLOW_LAN=1
start "Trivor Backend" cmd /c cd /d backend && ..\venv\Scripts\python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload

REM Frontend (nova janela)
start "Trivor Frontend" cmd /c cd /d frontend && npm run dev
