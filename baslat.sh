#!/usr/bin/env bash
cd "$(dirname "$0")"
# Git klonuysa en son sürümü çek (hata olursa mevcut sürümle devam et)
if [ -d .git ] && command -v git >/dev/null; then
  echo "Güncellemeler kontrol ediliyor..."
  git pull --ff-only --quiet || echo "Güncelleme alınamadı, mevcut sürümle devam ediliyor."
fi
if [ ! -d .venv ]; then
  echo "İlk kurulum yapılıyor, birkaç dakika sürebilir..."
  python3 -m venv .venv && .venv/bin/pip install --upgrade pip || exit 1
fi
# Eksik/yeni paketleri kur (kuruluysa birkaç saniye sürer)
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt || exit 1
exec .venv/bin/python app.py
