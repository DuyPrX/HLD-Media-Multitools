@echo off
chcp 65001 >nul
echo [1/3] Don dep thu muc build va dist\lite cu...
if exist "build" rd /s /q "build"
if exist "dist\lite" rd /s /q "dist\lite"

echo [2/3] Bat dau dong goi ban Lite (khong kem bin, ~30MB)...
pyinstaller --distpath dist\lite HLD-Media-Multitools-Lite.spec --noconfirm --clean

if %ERRORLEVEL% equ 0 (
    echo [3/3] Tao file SHA256SUMS.txt cho GitHub Releases...
    powershell -NoProfile -Command "$h = (Get-FileHash -Algorithm SHA256 'dist\lite\HLD-Media-Multitools.exe').Hash.ToLower(); Set-Content -Path 'dist\lite\SHA256SUMS.txt' -Value ($h + '  HLD-Media-Multitools.exe') -Encoding ascii"
    echo ========================================================
    echo DONG GOI BAN LITE THANH CONG!
    echo File chay: dist\lite\HLD-Media-Multitools.exe
    echo Checksum : dist\lite\SHA256SUMS.txt
    echo Hay upload ca 2 file nay len GitHub Releases de App tu update!
    echo ========================================================
) else (
    echo [LOI] Qua trinh build ban Lite that bai. Kiem tra log o tren.
)
pause
