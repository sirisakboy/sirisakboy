# ที่มาของข้อมูลในโฟลเดอร์นี้

## cpu_signatures.json

- **ต้นฉบับ:** https://github.com/AlexDev-TH/ECU-ArchID
- **ไฟล์ต้นทาง:** `src/EcuArchId.Core/Signatures/signatures.json`
- **ผู้สร้าง:** AlexDev-TH (2026)
- **สัญญาอนุญาต:** MIT License, Copyright (c) 2026 AlexDev-TH
- **การแก้ไข:** คัดลอกมาทั้งไฟล์ ไม่ได้แก้ไขเนื้อหา

ฐานข้อมูลนี้เก็บ 34 ตระกูล CPU และ 237 รูปแบบคำสั่งเครื่อง (instruction
pattern) ที่ผ่านการถอดด้วย Ghidra หรือ IDA มาแล้ว ใช้ตรวจว่าไฟล์
firmware ECU ใช้ CPU อะไร โดยไม่ต้องมี header ในไฟล์

รูปแบบการเขียนไบต์:
- `XX` = ไบต์ตรงตัว
- `??` = อะไรก็ได้
- `X?` / `?X` = ครึ่งไบต์ (nibble wildcard)
- `[VV/MM]` = `(byte & MM) == VV`

โค้ดที่อ่านฐานข้อมูลนี้คือ `../cpuid.py` (เขียนใหม่ใน Python ล้วน)
