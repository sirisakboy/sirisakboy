# MotorBoy / RCMB model-asset findings

**ตรวจทบทวนเมื่อ:** 2026-12-12 (เวลาประเทศไทย)  
**สถานะ:** บันทึกผลค้นแบบมีขอบเขต ไม่ใช่การรับรองว่าได้ตรวจทุกแหล่งหรือครบทั้งชุดฝึก

## ข้อสรุปที่ยืนยันได้จากการค้นครั้งนี้

- ใน Google Drive พบโฟลเดอร์ `motorboy-model-final` มี 28 รายการ และ README `README_motorboy-model-final` อธิบายแพ็กเกจ mascot, prompt/spec, brand/config และตัวอย่าง UI integration. ไม่ฝัง Drive file IDs/ลิงก์ส่วนตัวไว้ใน repository
- README กล่าวถึง `MotorBoy_AI_TH_Mascot_FullPackage` ซึ่งมีหมวดภาพ 2D, prompt สำหรับ 3D, animation/rigging specs, brand/system config, UI integration, manual และ PDF; ZIP `motorboy-central-v4.4-final.zip` มีขนาด 721,089 bytes. README ระบุว่าไม่รวม ECU prototype, UI review และโฟลเดอร์ Dart `models`; ยังไม่พบหลักฐานว่าแพ็กเกจนี้มีชุด RCMB รุ่นล่าสุด (ธันวาคม 2026)
- ภาพ pose 18 ไฟล์ใน Drive รวม 5,591,525 bytes (5.332 MiB) ได้แก่ `Pose_00_Engine_Scanning_Inspect.png`, `Pose_01_Safety_Check_Shy.jpeg`, `Pose_02_Risk_Guard_Reject_Pout.jpeg`, `Pose_03_Onboarding_Chibi_Junior.png`, `Pose_04_Kill_Switch_Market_Crash.jpeg`, `Pose_05_Setup_Ready_Drill_Execute.jpeg`, `Pose_06_Sideways_Market_Yawn.jpeg`, `Pose_07_TP_Hit_Success_ThumbsUp.jpeg`, `Pose_08_SL_Triggered_LossCut_Cry.jpeg`, `pose_cold.png`, `pose_complain.png`, `pose_confused.png`, `pose_happy.png`, `pose_hot.png`, `pose_ok.png`, `pose_powerdrill.png`, `pose_repair.png` และ `pose_waving_new.png`.
- Drive แสดง MIME `image/jpeg` ให้ชื่อไฟล์ `.png` เจ็ดไฟล์ ได้แก่ `pose_cold.png`, `pose_complain.png`, `pose_confused.png`, `pose_hot.png`, `pose_ok.png`, `pose_powerdrill.png` และ `pose_repair.png`. การค้นเดิมตรวจเฉพาะ metadata; **ยังไม่ได้เปิดหรือตรวจ signature ของภาพจริง**
- GitHub [`sirisakboy/MotorBoy-Studio`](https://github.com/sirisakboy/MotorBoy-Studio/tree/main), branch `main` (อัปเดตที่ตรวจพบ 2026-12-10), มี visual assets 25 ไฟล์ รวม `assets/mascot/rcmb-avatar.jpg`, `assets/mascot/rcmb-poses/01_idle.webp`–`12_tired_happy.webp`, `assets/mascot/rcmb_idle.webp` และ `assets/mascot/rcmb_think.webp`. การตรวจ Git tree ของ `main` ตาม scope นั้นไม่พบ model weights; สิ่งที่พบเป็น **ภาพประกอบใน Git tree** ไม่ใช่หลักฐานว่าเป็นภาพฝึกหรือ weights. ไม่ครอบคลุม branch/release/attachment อื่น
- ค้นนามสกุล `.safetensors`, `.ckpt` และคำว่า `lora` ใน Drive ตามขอบเขตที่ตรวจไม่พบผล; ค้น `.bin` ภายใน `motorboy-model-final` ได้ 0 รายการ; ผล `.pt` ที่พบเป็นโฟลเดอร์ `pt-br`. นี่เป็นผลค้นตาม scope ข้างต้น ไม่ใช่การยืนยันว่าไม่มีไฟล์ชนิดเหล่านี้ทั้งบัญชีหรือใน archive ทุกไฟล์
- ZIP ECU prototype ที่พบอยู่นอกโฟลเดอร์รวม (817,198 bytes) **ยังไม่ได้ดาวน์โหลดหรือตรวจเนื้อหา**. ZIP รวมและไฟล์อื่น ๆ ใน Drive ก็ยังไม่ได้แตกตรวจทุกไฟล์
- โฟลเดอร์ Drive ชื่อ `models` ที่ตรวจพบมี Dart source 5 ไฟล์ (`dtc_code.dart`, `ecu_live_data.dart`, `log_entry.dart`, `sensor_control.dart`, `sensor_test.dart`) จึงไม่ใช่ model weights ตามข้อมูลที่ตรวจ

## สิ่งที่ยังไม่ยืนยัน

- ยังไม่พบ LoRA/model weights ที่ยืนยันได้จากแหล่งและขอบเขตการค้นข้างต้น; **ห้ามตีความเป็นข้อสรุปว่าไม่มี weights อยู่ที่อื่น** เช่น archive ที่ยังไม่แตก, Drive/Dropbox paths อื่น, GitHub branches/releases/attachments หรือบริการอื่น
- ยังไม่มี trigger word ที่ยืนยันจาก metadata/ไฟล์ประกอบ
- ยังยืนยันไม่ได้ว่าภาพ pose เหล่านี้ถูกใช้ฝึกโมเดล, เป็นชุดฝึกที่ครบถ้วน หรือเป็นไฟล์ต้นฉบับคุณภาพเหมาะกับการฝึก
- ยังไม่ได้คัดลอกหรือรวมภาพเข้า dataset, สร้างชุดฝึก, ดาวน์โหลด/รัน weights, สร้าง archive ใหม่ หรือทำลิงก์ดาวน์โหลดใหม่

## แนวทางใช้งานใน RCMB

ภาพ mascot/pose และ model weights เป็นคนละชนิด asset: ให้นับและรายงานแยกกัน; การพบภาพอย่างเดียวไม่ใช่การพบชุดฝึกหรือ LoRA. หากมีไฟล์ที่ดาวน์โหลด/แตก archive อย่างเชื่อถือได้แล้ว ใช้ `/model-assets scan "<โฟลเดอร์ในเครื่อง>"` เพื่อตรวจรายการ local แบบ read-only. คำสั่งนี้ไม่เปิดไฟล์ checkpoint ด้วย PyTorch/pickle, ไม่อัปโหลด, ไม่คัดลอก และไม่บันทึกผล; `.safetensors` ตรวจเฉพาะ header/metadata และภาพตรวจเฉพาะ header บางส่วน จึงไม่ใช่การรับรองความสมบูรณ์หรือความปลอดภัยของไฟล์ทั้งก้อน.
