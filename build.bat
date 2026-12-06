@echo off
chcp 65001 >nul
echo [1/4] Kiem tra binary va icon...
if not exist "bin\ffmpeg.exe" (
    echo [LOI] Khong tim thay bin\ffmpeg.exe! Vui long dat ffmpeg.exe vao thu muc bin.
    pause
    exit /b 1
)
if not exist "bin\ffprobe.exe" (
    echo [LOI] Khong tim thay bin\ffprobe.exe! Vui long dat ffprobe.exe vao thu muc bin.
    pause
    exit /b 1
)
if not exist "assets\app_icon.ico" (
    echo [LOI] Khong tim thay assets\app_icon.ico!
    pause
    exit /b 1
)
if not exist "bin\yt-dlp.exe" (
    echo [CANH BAO] Khong tim thay bin\yt-dlp.exe. App se tu dong tai tu GitHub khi khoi dong lan dau.
) else (
    echo [OK] Da tim thay bin\yt-dlp.exe lam ban khoi tao offline.
)

echo [2/4] Don dep thu muc build va dist cu...
if exist "build" rd /s /q "build"
if exist "dist" rd /s /q "dist"

echo [3/4] Bat dau dong goi ban Full bang PyInstaller...
pyinstaller HLD-Media-Multitools.spec --noconfirm --clean

if %ERRORLEVEL% equ 0 (
    echo [4/4] Tao file SHA256SUMS.txt...
    powershell -NoProfile -Command "$h = (Get-FileHash -Algorithm SHA256 'dist\HLD-Media-Multitools-Full.exe').Hash.ToLower(); Set-Content -Path 'dist\SHA256SUMS.txt' -Value ($h + '  HLD-Media-Multitools-Full.exe') -Encoding ascii"
    echo ========================================================
    echo DONG GOI BAN FULL THANH CONG!
    echo File chay : dist\HLD-Media-Multitools-Full.exe
    echo Checksum  : dist\SHA256SUMS.txt
    echo ========================================================
) else (
    echo [LOI] Qua trinh build that bai. Kiem tra log o tren.
)
pause
