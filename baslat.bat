@echo off
title KevokMail
cd /d "%~dp0"
rem Git klonuysa en son surumu cek (hata olursa mevcut surumle devam et)
if exist .git (
  where git >nul 2>nul && (
    echo Guncellemeler kontrol ediliyor...
    git pull --ff-only --quiet || echo Guncelleme alinamadi, mevcut surumle devam ediliyor.
  )
)
if not exist .venv (
  echo Ilk kurulum yapiliyor, birkac dakika surebilir...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
)
rem Eksik/yeni paketleri kur (kuruluysa birkac saniye surer)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
.venv\Scripts\python app.py
pause
