#!/usr/bin/env bash
# ---------------------------------------------------------------
# ai.sh — ตัวช่วยเปิด AI Again บน Termux (Android)
# ---------------------------------------------------------------
# วิธีติดตั้งครั้งเดียว:
#   chmod +x ai.sh
#
# วิธีใช้:
#   ./ai.sh              เปิดแชทปกติ
#   ./ai.sh --selftest   ทดสอบระบบ
#   ./ai.sh --status     ดูสถิติ
#
# เก็บข้อมูลไว้ที่ memory/ ในโฟลเดอร์เดียวกัน
# ถ้าอยากเก็บไว้นอกโฟลเดอร์โค้ด (แนะนำเมื่ออัปเดตโค้ดบ่อย):
#   export AI_AGAIN_MEMORY=$HOME/ai_again_data
# ---------------------------------------------------------------

set -e

# หาที่อยู่ของสคริปต์นี้ (ใช้ได้แม้เรียกจากที่อื่น)
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# ใช้ python ที่มีในเครื่อง
PYTHON="${PYTHON:-python3}"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "❌ ไม่พบ python3 ในเครื่องครับ"
    echo "   ติดตั้งก่อน: pkg install python"
    exit 1
fi

# ให้แน่ใจว่าโฟลเดอร์ข้อมูลมีอยู่
mkdir -p "${AI_AGAIN_MEMORY:-$DIR/memory}"

exec "$PYTHON" main.py "$@"
