@echo off
REM VibeHub base 템플릿 진입점 (Windows).
REM 로컬 테스트 전용. Docker 컨테이너는 Linux이므로 entrypoint.sh를 사용합니다.
REM
REM 동작:
REM   - PORT 환경변수를 따르고 기본값은 3000입니다.
REM   - 현재 디렉터리에서 런타임을 감지해 표준 실행 명령을 호출합니다.
REM   - MINIAPP_RUN_CMD가 있으면 그 명령을 최우선으로 실행합니다.
REM
REM 사용 예:
REM   entrypoint.cmd
REM   set PORT=4000 && entrypoint.cmd
REM   set MINIAPP_RUN_CMD=my-server.exe --port %PORT% && entrypoint.cmd

setlocal

if "%PORT%"=="" set PORT=3000

if not "%MINIAPP_RUN_CMD%"=="" (
  echo [miniapp] using MINIAPP_RUN_CMD
  cmd /c "%MINIAPP_RUN_CMD%"
  exit /b %ERRORLEVEL%
)

if exist "bin\server.exe" (
  echo [miniapp] :%PORT% -- bin\server.exe
  bin\server.exe
  exit /b %ERRORLEVEL%
)

call :try_jar
if exist "app.py" call :run_python app.py
if exist "main.py" call :run_python main.py
if exist "package.json" call :run_node
if exist "go.mod" call :run_go
if exist "Cargo.toml" call :run_rust
if exist "dist\index.html" call :run_static

echo [miniapp] 실행할 진입점을 찾지 못했습니다. 1>&2
echo. 1>&2
echo 다음 중 하나를 준비하세요: 1>&2
echo   - app.py / main.py         (Python) 1>&2
echo   - package.json             (Node, npm start) 1>&2
echo   - go.mod                   (Go, go run .) 1>&2
echo   - Cargo.toml               (Rust, cargo run --release) 1>&2
echo   - *.jar                    (Java, java -jar) 1>&2
echo   - dist\index.html          (정적 SPA) 1>&2
echo   - bin\server.exe           (사전 빌드된 실행 파일) 1>&2
echo. 1>&2
echo 또는 MINIAPP_RUN_CMD 환경변수에 실행 명령을 지정하세요. 1>&2
exit /b 1

:try_jar
for %%f in (*.jar) do (
  where java >nul 2>nul && (
    echo [miniapp] :%PORT% -- java -jar %%f
    java -jar "%%f"
    exit /b %ERRORLEVEL%
  )
)
goto :eof

:run_python
where python >nul 2>nul && (
  echo [miniapp] :%PORT% -- python %1
  python %1
  exit /b %ERRORLEVEL%
)
where py >nul 2>nul && (
  echo [miniapp] :%PORT% -- py %1
  py %1
  exit /b %ERRORLEVEL%
)
goto :eof

:run_node
where npm >nul 2>nul && (
  echo [miniapp] :%PORT% -- npm start
  call npm start
  exit /b %ERRORLEVEL%
)
goto :eof

:run_go
where go >nul 2>nul && (
  echo [miniapp] :%PORT% -- go run .
  go run .
  exit /b %ERRORLEVEL%
)
goto :eof

:run_rust
where cargo >nul 2>nul && (
  echo [miniapp] :%PORT% -- cargo run --release
  cargo run --release
  exit /b %ERRORLEVEL%
)
goto :eof

:run_static
where python >nul 2>nul && (
  echo [miniapp] :%PORT% -- python -m http.server %PORT% --directory dist
  python -m http.server %PORT% --directory dist
  exit /b %ERRORLEVEL%
)
where npx >nul 2>nul && (
  echo [miniapp] :%PORT% -- npx serve -s dist -l %PORT%
  call npx --yes serve -s dist -l %PORT%
  exit /b %ERRORLEVEL%
)
goto :eof
