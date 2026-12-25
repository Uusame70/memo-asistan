@echo off
chcp 65001 >nul
set "PROJECT=C:\Users\osama_ismail\Desktop\MemoAsistan"
set "PYTHON=D:\osamaismail\Python312\python.exe"

if not exist "%PROJECT%\app.py" (
  echo app.py bulunamadi. Dosyalari MemoAsistan klasorune koy.
  pause
  exit /b 1
)

if not exist "%PYTHON%" (
  echo Python bulunamadi: %PYTHON%
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$w=New-Object -ComObject WScript.Shell; $startup=[Environment]::GetFolderPath('Startup'); $lnk=$w.CreateShortcut((Join-Path $startup 'Memo Asistan.lnk')); $lnk.TargetPath='%PYTHON%'; $lnk.Arguments='\"%PROJECT%\app.py\"'; $lnk.WorkingDirectory='%PROJECT%'; $lnk.WindowStyle=7; $lnk.Description='Memo Akilli Asistan'; $lnk.Save()"

if errorlevel 1 (
  echo Otomatik baslatma kisayolu olusturulamadi.
  pause
  exit /b 1
)

echo.
echo Memo Windows acilisina eklendi.
echo Bilgisayar her acildiginda Memo baslayacak ve tarayici otomatik acilacak.
echo Simdi Memo'yu bu pencereden baslatmak ister misin?
choice /c EY /n /m "Evet icin E, hayir icin Y: "
if errorlevel 2 exit /b 0
cd /d "%PROJECT%"
start "Memo Asistan" "%PYTHON%" "%PROJECT%\app.py"
