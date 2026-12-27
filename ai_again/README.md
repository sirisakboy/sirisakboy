# 🤖 RCMB v2.0.0 — ULTRATHINK Learning Assistant

> ผู้ช่วยส่วนตัวของ **พี่บอย (ศิริศักดิ์ ขะชะ)** — ช่างบอย · **Motorboy Studio** · ประเทศไทย
> เรียนรู้จากเจ้าของ เก็บข้อมูลในเครื่อง และตอบไทยกันเองลงท้าย "ครับพี่"

RCMB เก็บบทสนทนาส่วนตัวไว้ในเครื่องเป็นบริบท (จำกัด 20 ข้อความ) — **ไม่รับหรือเก็บข้อความลูกค้า**
เมื่อไม่มีคำตอบในเครื่อง ระบบเลือก Motozmo สำหรับคำถามซ่อม/บำรุงมอเตอร์ไซค์ (ต้อง opt-in และติดตั้ง Node.js). สำหรับคำถามทั่วไปที่ยังไม่รู้ เมื่อเปิด AI Horde ระบบค้น DuckDuckGo ก่อนและ Bing RSS เป็นทางเลือก แล้วส่ง snippets ที่จำกัดให้ AI วิเคราะห์พร้อมอ้างอิง; ถ้าไม่มีผลและเปิด Google ไว้จึงลอง Google. หาก AI Horde ปิด/ใช้ไม่ได้ จะใช้เส้นทาง Wikipedia/Google เดิม (ค่าเริ่มต้น AI Horde ปิด)
Motozmo ทำงานเป็น MCP process ในเครื่องและค้นจากบทความสาธารณะที่ดึงไว้; คำถามไม่ถูกส่งไปเว็บ Motozmo. excerpt ที่ตอบมีลิงก์อ้างอิง ไม่ถูกบันทึกเป็นความรู้/คำสอนของเจ้าของ และแสดงชัดว่าเป็นแหล่งภายนอก
เมื่อเปิด AI Horde คำถามปัจจุบันและ snippets จะถูกส่งไปบริการ/worker ภายนอก. เฉพาะ follow-up ที่ตรวจพบ RCMB จะอ่านประวัติในเครื่องและอาจส่งไม่เกิน 4 ข้อความสั้นที่ผ่านตัวกรองไป AI Horde; DuckDuckGo, Bing, Google และ Wikipedia ได้รับเฉพาะข้อความที่พิมพ์มาในรอบปัจจุบันเท่านั้น — RCMB ไม่เติมคำจากประวัติลงคำค้นและไม่ส่งประวัติให้ search engine. snippets แสดงแยกพร้อมเลขอ้างอิง แต่ AI อาจตีความผิด. ห้ามส่งข้อมูลลับ. คำตอบ AI ไม่ถูกบันทึกเป็นความรู้ถาวร และความรู้ที่เจ้าของสอนมาก่อนมีสิทธิ์เหนือแหล่งสาธารณะ
RCMB จะไม่ถามให้สอนอัตโนมัติ — หากต้องการเพิ่มความรู้เอง ใช้คำสั่ง `/สอน` ได้ทุกเมื่อ

> 🚧 **สถานะ: อยู่ระหว่างพัฒนา — ยังไม่มีส่วนไหนให้ลูกค้าใช้งาน**
> ความรู้ที่สอนใช้งานออฟไลน์ได้; ตอนเริ่ม session ใช้ OSIRIS world brief ที่ cache แยกและอายุไม่เกิน 48 ชม. (stale จะ retry จนแทนสำเร็จ), Motozmo local MCP สำหรับคำถามซ่อมมอเตอร์ไซค์ (opt-in/ต้องติดตั้ง Node.js), Wikipedia public API และ Google Programmable Search JSON API; AI Horde public chat วิเคราะห์ snippets หลังค้น DuckDuckGo/Bing ก่อนสำหรับคำถามที่ยังไม่รู้เมื่อเจ้าของ opt-in (ค่าเริ่มต้นปิด), และซิงค์ Supabase เป็นทางเลือกที่ต้องตั้งค่าโดยเจ้าของก่อน

---

## Thai ↔ English Translation Tools - แปล ไทย ↔ อังกฤษ

ชุดเครื่องมือแปลที่เลือก provider ได้ โดยไม่เปลี่ยนโมเดลหรือเส้นทางสนทนาของ RCMB:

- `tools.aws_translator.th_to_en(text, topic="...")` แปลไทย (`th`) → อังกฤษ (`en`) โดยระบุ topic ได้
- `tools.aws_translator.en_to_th(text, topic="...")` แปลอังกฤษ (`en`) → ไทย (`th`) โดยระบุ topic ได้
- `tools.aws_translator.auto_translate(text, target_lang, topic="...")` ตรวจภาษาไทย/อังกฤษจากตัวอักษรในเครื่อง, ค้นคู่ `(ข้อความไทย, topic, dir)` ในชุดทิศทางที่ตรงกันก่อน และเมื่อ cache miss จึงส่งเฉพาะข้อความที่ขอแปลไปยัง provider ที่เลือก
- รองรับ AWS Translate, Google Cloud Translation API ทางการ, LibreTranslate instance ที่ผู้ใช้กำหนด และ offline passthrough; API คืน `text`, `translated`, `source_language`, `target_language`, `warning` และ `reason`

เลือก provider ในเมนู `/ตั้งค่า`:

```text
/ตั้งค่า แปล aws
/ตั้งค่า แปล google
/ตั้งค่า แปล libretranslate
/ตั้งค่า แปล offline
```

ตัวเลือกถูกบันทึกใน `memory/settings.local` ของเครื่องและแสดงสถานะโดยไม่แสดง API key. เลือกใช้ทีละ provider; ระบบตรวจ approved JSONL cache ก่อนเสมอ. **หาก provider ที่เลือกไม่มี credentials/ใช้ไม่ได้และไม่มี cache จะคืนข้อความเดิมแบบ offline และไม่ส่งต่อไป provider ออนไลน์รายอื่น**. การแสดงเมนูหรือเปลี่ยน provider ไม่ส่งข้อความออกไป

เรียก CLI จากโฟลเดอร์ `ai_again/`; ถ้าไม่ระบุ `--translator` จะใช้ provider ที่เลือกใน `/ตั้งค่า` (หรือค่าเริ่มต้น AWS) และระบุ option เพื่อ override ได้:

```bash
python -m tools.aws_translator --th "สวัสดี" --to en
python -m tools.aws_translator --th "กล่อง" --to en --topic tech_pcx160
python -m tools.aws_translator --en "Hello" --to th --translator google
python -m tools.aws_translator --text "สวัสดี" --to en --translator libretranslate
python -m tools.aws_translator --th "สวัสดี" --to en --translator offline
```

### JSONL cache, ตัวกรอง และคำสั่งแปล

```mermaid
flowchart LR
    U[ผู้ใช้: ข้อความไทย] --> A[user_to_model]
    A --> C{JSONL cache<br/>ค้นไทย/อังกฤษ}
    C -- hit --> M[Models AI API]
    C -- miss --> T[AWS Translate<br/>TH → EN]
    T --> F[Filter + ตรวจคุณภาพ]
    F -- pass --> S[บันทึกคู่ที่อนุมัติ<br/>topic JSONL]
    F -- pass/fail --> L[raw LOG รายวัน]
    S --> M
    F -- fail --> M
    M --> B[model_to_user]
    B --> R{reverse JSONL cache}
    R -- hit --> U
    R -- miss --> T2[AWS Translate<br/>EN → TH]
    T2 --> F2[Filter + ตรวจภาษาไทย]
    F2 -- pass --> S
    F2 -- pass/fail --> L
    F2 --> U
```

`tools.agent_translator.user_to_model(th_text, topic=...)` และ `model_to_user(en_text, topic=...)` เป็นสะพานระหว่าง input/output ของ agent กับ translator: เช็ก cache ของ topic และทิศทางที่ขอก่อน, เมื่อไม่มี exact topic จึงเลือกความหมายจาก topic อื่นในทิศทางเดิมและแจ้ง `ใช้ความหมายจาก topic อื่นแทน`, จากนั้นจึงเรียก provider เมื่อ cache miss. **ชื่อ topic เป็น label ที่ผู้ใช้กำหนดเอง**: ไม่มี allowlist, ไม่ต้องลงทะเบียนหรือขออนุมัติล่วงหน้า; ชื่อ Unicode/ช่องว่าง/เครื่องหมายต่าง ๆ ใช้ได้และระบบสร้างชื่อไฟล์ที่ปลอดภัยให้เอง. `translate-fix --topic "ชื่อใหม่"` หรือการส่ง `topic` ใหม่ให้ translator จะสร้าง topic เมื่อบันทึกรายการแรก. ไม่มี fixed vocabulary list; term ใหม่ที่ผ่าน quality filter ถูกเก็บได้ทันที.

JSON index ผูก `th -> topic-key -> path`; key ปกติใช้กับ `th2en` และ `en2th::<topic>` แยกทิศทาง. `get(th_text, topic, dir)` อ่านคู่ตาม topic/direction; `get_exact()` ไม่ fallback ข้าม topic. `get_all_topics()` แบบไม่ส่ง argument คืนชื่อทุก topic ที่พบในฐานข้อมูล (รวมชื่อใหม่โดยอัตโนมัติ); รูปแบบเดิม `get_all_topics(th_text)` ยังใช้ตรวจแถวของ term เดียวได้. topic ไม่มี allowlist และไม่ต้องลงทะเบียน.

Cache ใหม่เขียนเฉพาะ `data/translation/{topic}.v2.jsonl` (ชื่อไม่ปลอดภัยจะถูกทำเป็น slug พร้อม hash) ด้วย schema 14 field ตามลำดับ: `th`, `pivot`, `en`, `topic`, `dir`, `src`, `score`, `use`, `ok`, `fail`, `teach_th`, `teach_en`, `read_easy`, `alias`. `teach_th`, `teach_en` และ `read_easy` ต้องไม่ว่าง. Cache v1 อ่านได้เพื่อค้นหา/เปรียบเทียบแต่เป็น read-only; การบันทึกใหม่จะไป v2 เท่านั้น. การ upsert เก็บคำแปลเดิมไว้ใน `alias` เมื่อมีคำแปลใหม่ และไม่ลบประวัติ raw LOG. ทุก incoming translation ถูก filter ซ้ำที่ขอบเขต `save()` ก่อนเขียน.

`pivot` สร้างแบบ dynamic เป็น `UPPER_SNAKE_CASE` จากความหมายที่ได้รับ; term เดิมภายใน topic เดิมใช้ pivot เดียวและอัปเดตแถวเดิม, ส่วน collision ของคนละ term ภายใน topic เดียวกันได้ suffix ที่ deterministic. ไม่มี pivot catalogue หรือกฎคำศัพท์ส่วนกลาง; topic เดียวกัน/ต่างกันเลือกคำแปลและ pivot ตาม context. ผล AWS ที่ผ่าน filter เริ่มที่ `score=80`, คู่ที่สอนด้วยมือเริ่มที่ `score=100`, และ `score` คำนวณจาก `ok / use * 100`. `tools.translation_store.pivot_for_term(term, topic, english=None)` สร้าง pivot ได้โดยไม่ต้องลงทะเบียน term/topic. ใช้จากโค้ดได้โดยตรง:

```python
from tools.agent_translator import model_to_user, user_to_model

en_text = user_to_model("สวัสดีครับ")  # ส่งให้ model API
tech_meaning = user_to_model("กล่อง", topic="tech_pcx160")  # คำศัพท์ PCX160
th_text = model_to_user("Hello there")  # ส่งคำตอบกลับผู้ใช้
```

ตัวกรองตรวจข้อความว่าง, placeholder, ภาษาเป้าหมาย, direction และ topic ที่ปลอดภัย แต่ไม่เทียบ topic กับ allowlist หรือจำกัด vocabulary. คำสั้น, ตัวเลข, รหัส และคำที่แปลเหมือนเดิมอาจผ่านได้. `ตัดรอบ`, `555`, `ต้มยำ` และ `บอส` เป็นเพียงตัวอย่างที่ขึ้นกับบริบท ไม่ใช่กฎแปลส่วนกลาง. หากไม่มี AWS key/เครือข่าย ระบบค้นหาเฉพาะ cache ของ topic/direction ที่ขอ; เมื่อ cache miss จะคืนข้อความต้นฉบับ, บันทึก LOG ว่า offline และแจ้ง “ออฟไลน์”.

`tools.live_translator.translate_live(th_text, topic="general", dir="th2en", requester="user")` ตรวจ cache exact ก่อน, เรียก AWS Translate เฉพาะเมื่อไม่มีแถวและ `.env` มี AWS credentials, filter/dedupe/generate pivot แล้ว upsert v2 พร้อม append LOG. คืนค่า `(en_final, log_id)`; เมื่อ `dir="en2th"` argument เป็น English source และผลลัพธ์เป็น Thai. `provider` กับ `requester` เป็นคนละ field ใน LOG.

คำสั่งใช้ได้ทั้ง `python main.py` และ interactive CLI (`/` นำหน้า):

```bash
python main.py translate "ตัดรอบเครื่องยนต์"
python main.py translate --topic tech_pcx160 "กล่อง"
python main.py translate "Hello there"
python main.py translate-fix --topic tech_pcx160 "กล่อง" "ECU"
python main.py translate-fix --topic general "กล่อง" "box"
python main.py translate-fix --topic "EV / vintage & custom" "อะไหล่รุ่นใหม่" "new model part"
python main.py translate-logs --date 2026-12-21
python main.py translate-filter --date 2026-12-21
python main.py translate-stats
python -m tools.agent_translator translate "สวัสดีครับ"
```

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `translate [--topic หัวข้อ] [ข้อความ]` | ตรวจภาษา ค้นคู่ topic ที่ระบุก่อน แล้วแจ้งเมื่อ fallback ไป topic อื่น; cache miss จึงเรียก provider ที่เลือก |
| `translate-fix [--topic หัวข้อ] ไทย อังกฤษ` | สอน/แก้คู่ `(th, topic)` ด้วยมือและอนุมัติทันที (`score=100`; topic ใหม่สร้างได้ทันทีโดยไม่ต้องลงทะเบียน; ค่าเริ่มต้น `general`, รองรับ `--th`/`--en`) |
| `translate-logs --date YYYY-MM-DD` | แสดง raw JSONL ของวันนั้นโดยไม่แก้ไฟล์; ไม่ใส่ `--date` จะแสดง 20 ผล SQLite ล่าสุด |
| `translate-filter --date YYYY-MM-DD` | คัดกรอง LOG ของวันนั้นลงไฟล์เรื่อง; LOG ดิบคงเดิม (ไม่ระบุวันใช้วันปัจจุบัน UTC) |
| `translate-stats` | แสดงจำนวนแถวและพื้นที่คงเหลือทุก shard/LOG, เตือนเมื่อเหลือไม่เกิน 100 แถว และนับ AWS calls ที่ cache ช่วยประหยัด |
| `session-start` | ตรวจ LOG เก่าด้วยมือ (ทำอัตโนมัติก่อนเริ่ม session อยู่แล้ว) |

ทุก attempt จะ append เป็น JSONL รายวันใน `data/translation/logs/logs_YYYY-MM-DD.jsonl`; LOG v2 มี 15 field ตาม schema ตายตัว: `th`, `en_raw_from_aws`, `en_final`, `topic`, `dir`, `pivot`, `provider`, `requester`, `status`, `reason`, `fail_stage`, `score`, `log_date_utc`, `display_time`, `log_id`. เก็บทั้ง pass/fail/cache hit; หนึ่งไฟล์จำกัด 1,000 แถว. เมื่อเต็ม รายการถัดไปจะไปไฟล์วันที่ถัดไป และตัวเขียนจะไม่แก้ไฟล์วันก่อนหน้า. `translate-filter --date ...` อ่านทีละบรรทัด, บันทึกเฉพาะผลผ่านลงไฟล์ topic v2 และคง raw LOG ไว้เสมอ.

ขอบเขตวันของ raw translation LOG และการกรองใช้ UTC จาก `tools.time_utils` เท่านั้น; ไม่เปลี่ยนเวลาระบบหรือเวลาที่ใช้กับส่วนอื่นของแอป. คำสั่ง `translate-logs`, `translate-stats` และ `session-start` แสดงวัน LOG แบบ UTC พร้อมเวลาเครื่องตามปกติและเวลา Bangkok สำหรับการแสดงผลเท่านั้น.

เมื่อเริ่ม RCMB ระบบ rebuild index จาก v2 และ v1 ที่มีอยู่ โดยไม่แก้หรือย้าย cache v1. topic ที่อยู่ในแถวเป็นค่าหลัก; แถวเก่าที่ไม่มี topic ใช้ shard เดิมเป็นค่า fallback. สำหรับ raw LOG, หากมี `topic` จะใช้ label นั้นตรง ๆ; หากไม่มีจะใช้ค่าเริ่มต้น `general` โดยเนื้อหา term ไม่บังคับให้เข้า topic ใด. topic ใหม่เขียนเป็น `{safe-topic}.v2.jsonl`; ทุกไฟล์จำกัด 1,000 บรรทัดและต่อ suffix เมื่อเต็ม. ผลไม่ผ่านไม่ถูกบันทึกลง cache และ raw LOG วันนั้นคงเดิม. **LOG วันเก่าจะไม่ถูกย้ายหรือลบเด็ดขาด**; การลบ archive อัตโนมัติถูกปิดแล้ว. ไฟล์ LOG/archive มีข้อความของผู้ใช้จึง ignore ไว้ใน Git. สั่งตรวจเองได้ด้วย `python main.py session-start` หรือ `/session-start`.

ยิ่งใช้ยิ่งเก่ง ยิ่งประหยัด เพราะคำแปลดีๆ จะถูกเก็บเป็นออฟไลน์

### สำรอง translation cache ไป Dropbox อัตโนมัติ

เมื่อเริ่ม AI Again แต่ละ process ระบบจะ migrate/filter local cache ให้เสร็จก่อน แล้วถ้ามี Dropbox OAuth config จะอัปโหลด snapshot ZIP หนึ่งชุดไปที่ `/AI-Again/translation-backups/` (แก้ path ได้ด้วย `AI_AGAIN_DROPBOX_PATH`). สร้างชื่อไฟล์ใหม่ทุกครั้ง ไม่เขียนทับหรือลบ snapshot เก่า; โฟลเดอร์ปลายทางจะถูกสร้างให้อัตโนมัติ. ถ้าไม่มี credentials หรือ cache ยังว่าง ระบบข้ามการสำรอง; ถ้าเครือข่ายใช้ไม่ได้จะแจ้งผลและใช้ cache ในเครื่องต่อ (แต่ startup อาจรอ network timeout สูงสุด 6 วินาทีต่อคำขอ). นี่คือ **สำรองทางเดียว local → Dropbox ไม่ใช่ฐานข้อมูล live หรือการซิงค์สองทาง**.

ใน ZIP มีเฉพาะ `index.json` และแถว JSONL ที่ approved; ไม่รวม alias ที่ไม่อนุมัติ, raw `data/translation/logs/`, SQLite translation DB/logs, memory หรือไฟล์ RCMB อื่น. ZIP ไม่ได้เข้ารหัสเพิ่มโดยแอปและมีข้อความคำแปลที่อนุมัติ จึงควรใช้ Dropbox app/folder ที่ผู้ใช้ควบคุม. ตั้งค่าใน `.env` จาก `.env.example`: สร้าง Dropbox API app แบบ **App Folder** เพื่อลดสิทธิ์, เปิด scope `files.content.write` และ `files.metadata.write`, ทำ OAuth Authorization Code flow แบบ `token_access_type=offline`, แล้วใส่ `AI_AGAIN_DROPBOX_APP_KEY`, `AI_AGAIN_DROPBOX_APP_SECRET` และ `AI_AGAIN_DROPBOX_REFRESH_TOKEN`. ระบบขอ access token อายุสั้นจาก refresh token ตอนเริ่ม sync ทุกครั้ง. รองรับ `AI_AGAIN_DROPBOX_ACCESS_TOKEN` อย่างเดียวด้วย แต่ token แบบนี้อาจหมดอายุและต้องเปลี่ยนเอง. ห้ามส่งหรือ commit token/secret; `.env` ถูก ignore ใน Git. โฟลเดอร์ `/AI-Again/translation-backups` เป็น path ภายใน Dropbox app namespace เมื่อใช้ App Folder.

**AWS Translate:** ใช้ AWS Account ของผู้ใช้เอง; ติดตั้ง `boto3` เฉพาะเมื่อต้องการเรียก AWS (`python -m pip install boto3`). ตั้ง `AWS_REGION` (ค่าเริ่มต้น `ap-southeast-1`), `AWS_ACCESS_KEY_ID` และ `AWS_SECRET_ACCESS_KEY` **ในไฟล์ local `ai_again/.env` เท่านั้น**, โดยสร้างจาก `.env.example` (ค่าใน template ว่าง). สร้าง IAM access key ที่ [IAM Users console](https://console.aws.amazon.com/iam/home#/users) ตาม [คู่มือ AWS](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html); **อย่าใช้ root key**. ให้สิทธิ์เท่าที่จำเป็นคือ `translate:TranslateText` ([IAM actions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazontranslate.html)); ห้ามฝังคีย์ใน source code/แชท และไม่แสดง credentials ผ่าน log/URL.

**Google Cloud Translation:** ใช้ API ทางการ ไม่ scrape หน้า Google Translate. ใน [Cloud Console](https://console.cloud.google.com/apis/library/translate.googleapis.com) เลือก project และเปิด API; ดู [คู่มือตั้งค่า](https://cloud.google.com/translate/docs/setup). สร้าง API key ที่ [Credentials](https://console.cloud.google.com/apis/credentials) ตาม [คู่มือ API keys](https://cloud.google.com/docs/authentication/api-keys), จำกัด key ให้ใช้ Cloud Translation API และตรวจ billing/ค่าใช้จ่ายของบัญชีเอง. ตั้ง `GOOGLE_TRANSLATE_API_KEY` แบบซ่อนด้วย `/ตั้งค่า ตั้ง google-translate-key` หรือผ่าน environment/`.env`; ค่านี้แยกจาก Google Search `GOOGLE_API_KEY` และ Gemini key ใช้แทนไม่ได้

**LibreTranslate:** ไม่ hardcode public server; เลือก instance ที่เชื่อถือได้และตั้ง HTTPS root URL ด้วย `/ตั้งค่า ตั้ง libretranslate-url` หรือ `AI_AGAIN_LIBRETRANSLATE_URL`. อ่าน [API docs](https://docs.libretranslate.com/) และ [โครงการ LibreTranslate](https://github.com/LibreTranslate/LibreTranslate). หาก instance ต้องใช้ key ให้ขอจาก operator ของ instance นั้นแล้วตั้งแบบซ่อนด้วย `/ตั้งค่า ตั้ง libretranslate-key` หรือ `AI_AGAIN_LIBRETRANSLATE_API_KEY` — ไม่มี key กลาง. ข้อความที่แปลถูกส่งไปยัง operator ของ endpoint นั้น; ตรวจ privacy/เงื่อนไขก่อนใช้

ค่าทั้งหมดใน `.env.example` เว้น secret ว่าง; `.env` ถูก ignore และห้าม commit. AWS access/secret key อ่านจาก `.env` เท่านั้น; ค่า Google/LibreTranslate ที่ตั้งผ่าน `/ตั้งค่า` อยู่ใน `memory/settings.local` ซึ่งจำกัด permission เท่าที่ระบบรองรับแต่ไม่ได้เข้ารหัส — ปกป้องเครื่องและ backup เอง. หาก AWS credentials/เครือข่ายขาด ระบบยังใช้ approved cache แบบออฟไลน์; เมื่อ cache miss จะคืนข้อความเดิมพร้อม `translated=false` และเตือน “ออฟไลน์”. **ไม่มี auto-failover ไป provider ออนไลน์รายอื่น**

รันทดสอบได้จาก `ai_again/` โดยไม่เรียก provider จริง:

```bash
python -m unittest discover -s tests -v
python main.py --selftest
python -m compileall tools tests
```

## ⚡ เริ่มใช้งานใน 10 วินาที (Termux บนมือถือ)

```bash
# 1) เข้าโฟลเดอร์
cd ai_again

# 2) เปิดใช้ (ทำแค่ครั้งแรก)
chmod +x ai.sh

# 3) เริ่มคุย
./ai.sh
```

ถ้าเปิดด้วย `python` ตรง ๆ ก็ได้:

```bash
python main.py
```

**หน้าจอแรกจะเป็นแบบนี้:**

```
=== RCMB v2.0.0 — ULTRATHINK Learning Assistant ===
────────────────────────────────────────────────────────
  👤 เจ้าของ : พี่บอย — Motorboy Studio
  🧠 ความรู้ : 0 เรื่อง   🛠️ สกิล: 0 อย่าง   💬 ความจำแชท: 0/20
  📅 วันนี้   : 12 ธ.ค. 2569 14:50 น.
────────────────────────────────────────────────────────

พี่บอย ▸
```

> 📦 ตัวแอปหลักใช้ Python มาตรฐานล้วน — **ไม่ต้อง pip install อะไรเลย**; Motozmo เป็นส่วนเสริมที่ต้องติดตั้ง Node.js 20+ และ opt-in แยก

### 🌟 npm terminal UI — หน้าจอแชตสไตล์ modern CLI

มี terminal UI ที่เขียนด้วย Node.js ได้แรงบันดาลใจจาก Gemini CLI พร้อม welcome panel, สี, spinner, การตัดบรรทัดภาษาไทย และ history ย้อนคำถาม โดยใช้ Python เป็น engine เดิมผ่าน JSONL ภายในเครื่อง (ไม่มี npm dependency เพิ่มสำหรับหน้าจอนี้):

```bash
cd ai_again
npm run ui                         # เปิดหน้าจอแบบปกติ
npm run ui -- --offline            # local-only
npm run ui -- --python /path/to/python3
npm run ui -- --memory ~/rcmb-data # แยกโฟลเดอร์ข้อมูล
```

ต้องมี Node.js 20+ และ Python ที่ใช้รัน RCMB ได้; ใช้ `AI_AGAIN_PYTHON` ตั้ง path ของ Python ค่าเริ่มต้นคือ `python3` (บน Windows คือ `python`). ระหว่างคำตอบ กด **q ตัวเล็ก** เพื่อยกเลิกงานปัจจุบันและบันทึก session; ข้อความอื่นระหว่างรอจะไม่ถูกส่ง. ที่ prompt ใช้ลูกศรขึ้น/ลงเรียกคำถามก่อนหน้า, `Ctrl+C` หรือ `/ออก` เพื่อบันทึกแล้วปิด. ตัว UI ทำงาน local-first และไม่ได้เปิดใช้ public provider เพิ่มจากการตั้งค่าเดิมของ RCMB

พิมพ์ **`/`** เพื่อเปิด slash-command picker แล้วพิมพ์ต่อเพื่อกรอง; ใช้ลูกศรขึ้น/ลงเลือก, `Tab` เติมคำสั่ง, `Enter` เรียกใช้ และ `Esc` ปิดรายการ. ใช้ **`/setup`** ระหว่าง session หรือ `npm run ui -- --setup` ก่อนเริ่ม เพื่อเปิด wizard ตั้ง Python executable, offline mode และ memory directory; บันทึกเฉพาะค่าตั้งค่า (ไม่มี API keys) ลง user config ในเครื่อง แล้ว restart core อย่างปลอดภัยเมื่อเปลี่ยนค่าระหว่าง session. โฟลเดอร์ memory ใหม่จะไม่ย้ายหรือคัดลอกข้อมูลเดิม. ค่า `AI_AGAIN_PYTHON`, `AI_AGAIN_OFFLINE` และ `AI_AGAIN_MEMORY` จาก environment มีสิทธิ์เหนือค่าที่บันทึกไว้เมื่อเริ่มครั้งถัดไป. `--help` แสดงตัวเลือกทั้งหมด

จากโฟลเดอร์เดียวกันสามารถใช้ `npm link` เพื่อเพิ่มคำสั่ง `rcmb` ใน npm global bin แล้วเรียก `rcmb`; ถอนด้วย `npm unlink -g ai-again-motozmo-mcp-runtime`. Manifest เดิมยังคงเป็น private package สำหรับ Motozmo runtime; UI นี้เชื่อมกับ Python source ใน checkout และยังไม่ได้แยกเผยแพร่เป็นแพ็กเกจ standalone บน npm registry. คำสั่ง Python/Termux เดิมยังใช้งานได้ตามเดิม

---

## 🧠 หลักคิดของ RCMB

```
พี่บอยพิมพ์คำถาม
      │
      ▼
1. ตรวจวัน/เวลา และ context สดที่มี
      │
      ▼
2. ค้นความรู้ที่เจ้าของสอน (knowledge.json / skills.json)
      ├─ เจอ ───────────────────→ ตอบก่อน snippets อัตโนมัติ
      └─ ไม่เจอ
          │
          ▼
3. ตรวจฐานพื้นฐานในโปรแกรม
      ├─ เจอ ───────────────────→ ตอบจาก rule ที่กำหนดไว้
      └─ ไม่เจอ + เปิดค้นออนไลน์
          │
          ▼
4. Motozmo local MCP → เฉพาะคำถามซ่อม/บำรุงมอเตอร์ไซค์ (opt-in)
      ├─ พบคู่มือ ──────────────→ excerpt สั้น + URL; ไม่ auto-learn
      └─ ไม่เกี่ยวข้อง/ไม่พบ/ปิด/ไม่พร้อม
          │
          ▼
5. AI Horde public chat (opt-in; ค่าเริ่มต้นปิด)
      ├─ เปิด + ได้คำตอบ ───────→ แสดงคำตอบ AI (ไม่บันทึก) แล้วค้น Google แยกประกอบ
      └─ ปิด/ไม่พร้อม/ไม่ตอบ
          │
          ▼
6. Wikipedia API → คัดกรองและเก็บ evergreen ตามกติกาเดิม
      ├─ ผ่านเกณฑ์ ─────────────→ เก็บ public_knowledge.json (TTL 365 วัน)
      └─ ยังไม่พบ
          │
          ▼
7. Google Programmable Search API → อ่าน title/snippet/link และข้อความจากผลค้นไม่เกิน 2 หน้า
      ├─ พบ ────────────────────→ ตอบ extractive + citations; เก็บถาวรความมั่นใจต่ำ
      └─ ไม่พบ/ปิด/ไม่ได้ตั้งค่า → ไม่เดา; เจ้าของใช้ /สอน เองได้
```

คำสั่ง `/คิด [คำถาม]` และ alias `/think [question]` แสดง trace เดียวกับที่ระบบใช้: **จำแนกเจตนา → ตรวจข้อมูลวัน/เวลาและ context → ค้นความรู้เจ้าของ → ฐานพื้นฐาน → Motozmo เฉพาะคำถามซ่อมมอเตอร์ไซค์ (opt-in/local) → ถ้า Public AI เปิด ใช้ประวัติในเครื่องช่วยให้ AI เข้าใจ follow-up → DuckDuckGo/Bing → วิเคราะห์ snippets ด้วย AI Horde → Google fallback เฉพาะเมื่อเปิด → Wikipedia/Google ตามเงื่อนไข → ไม่เดาเมื่อยังไม่มีคำตอบ**. ทุก search engine ได้รับเฉพาะข้อความที่พิมพ์มาในรอบนั้น; ไม่มีการต่อวลีจากประวัติลงคำค้น. เฉพาะ AI Horde อาจได้รับสูงสุด 4 ข้อความจากประวัติที่กรองแล้ว และไม่รับ transcript เต็ม. AI แสดง snippets แยกพร้อม citation ไม่ใช่การตรวจสอบแหล่งโดยอิสระ; คำตอบ/snippets ไม่ auto-learn ลง knowledge. Motozmo แสดง excerpt กับ URL และไม่เขียนเป็นความรู้เจ้าของ; ผลค้นไม่ทำให้ระบบถามให้สอนอัตโนมัติ. การจัดลำดับ/กฎในเครื่องยังเป็น logic แบบ rule-based ไม่ใช่ local LLM; คำตอบ AI เกิดจาก AI Horde เฉพาะเมื่อ opt-in และไม่ได้รับประกันการคิดลึกหรือความถูกต้อง. คำว่า “ULTRATHINK” ไม่ใช่การรับประกันความฉลาดเพิ่ม 100 เท่า.

### 🧱 ฐานความรู้พื้นฐานที่ติดมากับโปรแกรม

`fundamentals.py` เป็นชั้นแยกจาก `knowledge.json` และไม่เขียนคำตอบตั้งต้นลงคลังที่พี่สอน:

- คำนวณ **วันนี้ / พรุ่งนี้ / เมื่อวาน** พร้อมวันในสัปดาห์และวันที่ พ.ศ. จากนาฬิกาเครื่องทุกครั้ง; คำตอบนี้มาก่อนการค้นคำตอบคงที่ที่เคยสอน
- คำนวณเลขพื้นฐานอย่าง `12 + 3 * 2` ด้วยตัวประเมินที่อนุญาตเฉพาะเครื่องหมายเลข ไม่ใช้ `eval`
- ตอบข้อเท็จจริงพื้นฐานที่ระบุไว้ชัด เช่น หน่วยเวลา/เมตริก สูตรน้ำ H₂O และจุดเดือดของน้ำบริสุทธิ์ที่ความดัน 1 บรรยากาศ
- ความรู้ที่พี่สอนเองยังค้นและตอบได้ตามเดิม และมีลำดับก่อนข้อเท็จจริงพื้นฐานแบบคงที่; เรื่องเฉพาะทางจึงให้พี่เป็นคนสอน

นี่เป็นจุดเริ่มต้นแบบคัดเฉพาะเรื่องที่ตอบได้แน่นอน **ไม่ใช่สารานุกรมหรือความรู้มนุษย์ทั้งหมด**. ถ้าอยู่นอกขอบเขตนี้ RCMB จะลองค้นแหล่งสาธารณะตามกติกาด้านล่าง; ถ้ายังไม่ได้คำตอบที่เชื่อถือได้จะไม่เดา และพี่สอนเองได้ด้วย `/สอน`

### 🏍️ คู่มือซ่อมมอเตอร์ไซค์จาก Motozmo — local MCP (opt-in)

เมื่อไม่พบความรู้ที่เจ้าของสอนหรือฐานพื้นฐาน และคำถามมีลักษณะเป็นงานซ่อม/บำรุงมอเตอร์ไซค์ ระบบใช้ [`motozmo-mcp@1.0.5`](https://npm.im/motozmo-mcp) ผ่าน MCP `stdio` ในเครื่องเท่านั้น; ไม่ต้องมี public/hosted MCP URL. Node.js 20+ เป็นส่วนเสริม ไม่จำเป็นกับการใช้ RCMB ส่วนอื่น

ติดตั้งจาก lockfile ที่ pin เวอร์ชันแล้ว (ไม่รัน npm lifecycle scripts) และเปิดใช้โดยสมัครใจด้วย environment หรือ `/ตั้งค่า เปิด motozmo`:

```bash
cd ai_again
npm ci --ignore-scripts --no-audit --no-fund
export AI_AGAIN_MOTOZMO=1
python main.py
```

ปิดได้ทันทีด้วย `AI_AGAIN_MOTOZMO=0` หรือ `unset AI_AGAIN_MOTOZMO`; ค่าเริ่มต้นคือ **ปิด**. ตรวจความพร้อมและสถานะได้ที่ `/channels`. หากติดตั้งแพ็กเกจไว้ที่อื่น ตั้ง `AI_AGAIN_MOTOZMO_SERVER` เป็น path ของ `server.js` ในแพ็กเกจ `motozmo-mcp@1.0.5`; เปลี่ยน Node executable ได้ด้วย `AI_AGAIN_MOTOZMO_NODE`.

- ใช้เฉพาะคำถามซ่อม/บำรุงและอาการ เช่น `วิธีเปลี่ยนน้ำมันเครื่องมอเตอร์ไซค์`, `มอเตอร์ไซค์สตาร์ทไม่ติด`, `How do I adjust a motorcycle chain?`; ไม่ใช้กับข่าว/ราคา/รีวิวอุปกรณ์หรือบทสนทนาทั่วไป. ความรู้/สกิลที่พี่สอนไว้มาก่อนยังชนะทุกแหล่งสาธารณะ
- Python เรียก `search_guides`, แล้วอ่าน `get_guide` ของผลอันดับแรก. คำถามไทยถูกย่อเป็นชุด keyword อังกฤษทั่วไปก่อนส่งผ่าน pipe ในเครื่องไปยัง Node process; ข้อความเต็ม, ประวัติแชต, profile และความรู้เจ้าของ **ไม่ถูกส่งไปเว็บ Motozmo**. คำค้นไม่ถูกต่อท้าย URL
- แพ็กเกจดึงบทความสาธารณะจาก WordPress REST API ของ `motozmo.com` และเก็บในหน่วยความจำของ MCP process 6 ชั่วโมง. การโหลดครั้งแรกเกิดตอนมีคำถามซ่อมที่เข้าเงื่อนไขและอาจใช้เวลามากกว่าเดิมเพราะอุ่น cache ของบทความ; หลังปิด RCMB process/cache นี้จบ และอาจดึงใหม่ใน session ถัดไป. การดึงเป็น read-only; Node มี JavaScript heap cap 256 MiB (ไม่ใช่ hard cap ของ RSS ทั้ง process)
- แสดง excerpt ที่ sanitize และจำกัดไม่เกิน 1,200 อักขระ พร้อมชื่อบทความ/วันที่/ลิงก์ HTTPS ต้นฉบับ. ข้อความถือเป็น **เนื้อหาภายนอกที่ไม่ผ่านการตรวจข้อเท็จจริงอิสระ**; ระบบระบุชัดว่าไม่ใช่คำสอนจากพี่บอย และไม่บันทึกลง `knowledge.json`, `skills.json` หรือ Wikipedia cache. คำตอบยังอาจอยู่ใน rolling chat memory ตามการทำงานปกติของ RCMB
- อ่านบทความเต็มที่ลิงก์ก่อนทำตาม. ตรวจคู่มือผู้ผลิตให้ตรงรุ่น/ปี/ตลาด; งานเบรก เชื้อเพลิง ระบบไฟ หรือจุดเสี่ยงควรให้ช่างที่มีคุณสมบัติตรวจ. หากไม่พบคู่มือ/แพ็กเกจไม่พร้อม ระบบจะไป Wikipedia/Google fallback ตามการตั้งค่าเดิม
- การรัน local `server.js` คือการรันโค้ด npm package ภายใต้สิทธิ์ของบัญชีผู้ใช้เดียวกัน; `--ignore-scripts` ปิดเฉพาะ install hooks ไม่ได้ sandbox ตัวโปรแกรม. ติดตั้งและเปิดใช้เฉพาะเมื่อเชื่อถือแพ็กเกจ; child process ได้รับ environment แบบจำกัดโดยไม่ส่งต่อ API keys ของ RCMB

### 🌐 ค้นความรู้สาธารณะจาก Wikipedia (ไม่ใช้ API key)

เมื่อไม่พบคำตอบในความรู้ที่พี่สอนหรือฐานพื้นฐาน/Motozmo ที่เข้าเงื่อนไข RCMB ใช้ MediaWiki API แบบอ่านอย่างเดียวของ `th.wikipedia.org` (คำถามภาษาไทย) หรือ `en.wikipedia.org` ได้ โดยไม่ต้องมี API key. Wikipedia ยังคงเป็น fallback และเก็บเฉพาะสำเนา evergreen ตามตัวกรอง ส่วน Google Search อธิบายแยกด้านล่าง

- แชตจะค้นเมื่อเปิด `AI_AGAIN_WIKIPEDIA` (ค่าเริ่มต้นเปิด); ตั้ง `AI_AGAIN_WIKIPEDIA=0` เพื่อปิดการค้นออนไลน์ แต่ยังอ่านสำเนา offline ที่ไม่หมดอายุได้
- คำสั่ง `/วิกิ [คำถาม]` ค้น/ใช้สำเนาที่มี, `/วิกิ รีเฟรช [คำถาม]` บังคับตรวจ Wikipedia ใหม่, `/วิกิ สถานะ` แสดงจำนวนสำเนาที่ยังใช้ได้และหมดอายุ; `/wiki` เป็น alias ภาษาอังกฤษ
- ใช้เฉพาะคำถามปัจจุบันที่ผ่านตัวกรอง; ไม่ส่งประวัติแชตหรือไฟล์ไปกับ API. คำค้นที่มีรูปแบบเป็นข้อมูลส่วนตัว, URL หรือยาวเกินกำหนดจะไม่ถูกส่ง
- เก็บข้อความนำและ metadata (หัวข้อ, URL, เวลาเรียก, วันแก้ไขจาก API, revision และวันหมดอายุ) ใน `memory/public_knowledge.json` แยกจาก `memory/knowledge.json` ที่พี่สอน. สำเนาความรู้คงที่หมดอายุใน 365 วัน; หลังหมดอายุระบบจะไม่ใช้ตอบและต้องค้นใหม่เมื่อ online
- คำถามข้อมูลเปลี่ยนเร็ว เช่น ราคาทอง/หุ้น/น้ำมัน/อัตราแลกเปลี่ยน/อากาศ หรือผู้ดำรงตำแหน่งปัจจุบัน จะไม่ดึงมาใช้จาก cache และไม่บันทึกเป็นความรู้ถาวร เพราะ Wikipedia ไม่ใช่แหล่งข้อมูลสดที่ยืนยันราคาได้. ต้องตรวจผู้ให้บริการปัจจุบันที่เชื่อถือได้เอง
- ผลเป็นข้อความนำจากบทความ ไม่ใช่บทสรุปที่ AI สร้างหรือการตรวจข้อเท็จจริงอิสระ. จะแสดงลิงก์และเวลาที่ดึง; เปิดต้นฉบับตรวจอีกครั้ง. ถ้าเป็นขั้นตอนซ่อมให้ดูคู่มือผู้ผลิต/รุ่นและข้อควรระวังด้วย—Wikipedia ไม่รับประกันคู่มือปฏิบัติงาน
- Cache อาจมีคำค้นที่ส่งไปค้น จึงถูก ignore ใน Git และควรเก็บไว้เฉพาะเครื่อง; ไม่ใช่ฐานข้อมูลที่พี่สอน และไม่ถูก merge ทับ `knowledge.json`

หาก AI Horde ปิดหรือใช้ไม่ได้และ Wikipedia ไม่พบผลที่ผ่านเกณฑ์/ไม่มีสำเนา offline/หมดอายุ RCMB จะลอง Google Search ต่อเมื่อเปิดใช้งาน; ถ้า Wikipedia พบหลายบทความกำกวมจะยังแสดงตัวเลือกตามพฤติกรรมเดิม. ใน workflow Public AI จะค้น DuckDuckGo ก่อนและ Bing RSS เมื่อ DuckDuckGo ใช้ไม่ได้/ไม่มีผล; ถ้าทั้งคู่ไม่มีผลจึงลอง Google ที่เปิดและตั้งค่าไว้. ผลที่ใช้ได้จะถูกส่งเป็น title/snippets ที่คัดกรองและจำกัดให้ AI วิเคราะห์; URL ไม่ส่งให้โมเดล แต่แสดงแยกพร้อมเลขอ้างอิง. คำตอบและ snippets ไม่ถูกบันทึกเป็นความรู้ถาวรครับ

### 🔎 Google Search — อ่านเนื้อหาหน้าเว็บผลค้นแบบจำกัด

เมื่อไม่พบคำตอบเดิม RCMB ใช้ **Google Programmable Search Engine / Custom Search JSON API ทางการ** เพื่อค้น title/snippet/link แล้วสามารถเปิดอ่านหน้า HTTPS จากผลค้นได้ไม่เกิน 2 หน้า:

- ดึงเฉพาะข้อความที่มองเห็นได้จาก HTML/plain text; ไม่รัน JavaScript, ไม่โหลด browser, ไม่เปิดไฟล์/ชนิดเนื้อหาอื่น และไม่ตามลิงก์ที่พบภายในหน้า
- การอ่านหน้าจำกัดขนาด response 512 KiB ต่อหน้าและ timeout 5 วินาที, ตาม redirect ที่ยังเป็น HTTPS ได้ไม่เกิน 3 ครั้ง; ตรวจ DNS ปลายทางว่าเป็น public IP และ pin การเชื่อมต่อพร้อมตรวจ TLS hostname เพื่อลดความเสี่ยง SSRF/rebinding
- คัดข้อความสั้นที่เกี่ยวกับคำค้นจากหน้าเว็บมาแสดง; ถ้าอ่านหน้าไม่ได้จะใช้ Google snippet แทน. เป็นการคัดข้อความแบบ extractive ไม่ใช่การสรุปด้วย LLM หรือการตรวจข้อเท็จจริงอิสระ และข้อความเว็บถือเป็นข้อมูลภายนอกที่ควรตรวจต้นทาง
- การค้น Google โดยตรงใช้ข้อความจากรอบปัจจุบันที่ผ่านตัวกรอง; ปฏิเสธคำค้นที่เป็นข้อมูลส่วนตัว/URL/ยาวเกินกำหนด. ใน Public AI fallback หลัง no-key search ล้มเหลว Google ยังคงได้รับเฉพาะข้อความรอบปัจจุบัน ไม่รับคำค้นที่ขยายจากประวัติ; bounded history ถ้ามีจะส่งให้ AI Horde เท่านั้น
- ในเส้นทาง Google ปกติ (ไม่ได้อยู่ใน Public AI search-first flow) ถ้าพบผลที่ใช้ได้ ระบบบันทึกเฉพาะคำค้นที่ไม่เปลี่ยนเร็วลง `memory/knowledge.json` พร้อม `sources` (title, snippet, URL ที่อ้างอิง, excerpt จากหน้าเว็บเมื่ออ่านได้, เวลาอ่าน), query และเวลา search; confidence เริ่มต้น 35/100. การค้นซ้ำอัปเดตเฉพาะ record ของ Google. ใน Public AI flow ผล Google ใช้เป็น fallback เพื่อวิเคราะห์/แสดง citation และไม่ auto-learn
- ความรู้ที่มีอยู่จากเจ้าของ/ไฟล์/แชตจะมีสิทธิ์ก่อน Google. การใช้ `/สอน` กับหัวข้อเดียวกันเปลี่ยนให้เป็นความรู้ที่เจ้าของสอน; ผลค้นอัตโนมัติจะไม่เขียนทับรายการนั้น
- คำถามข้อมูลสด/เปลี่ยนเร็ว (เช่น ราคา อากาศ หรือข่าวล่าสุด) อาจค้นเพื่ออ้างแหล่งได้ แต่จะไม่ถูกเก็บเป็นความรู้ถาวร; หน้าเว็บหรือ snippets อาจเก่า ต้องตรวจผู้ให้บริการปัจจุบันก่อนตัดสินใจ
- ถ้าเปิด `AI_AGAIN_PUBLIC_AI=1` RCMB จะค้น DuckDuckGo/Bing ก่อน; เมื่อมีผลจะส่ง title/snippets ที่จำกัดให้ AI Horde วิเคราะห์และแสดงรายการอ้างอิงแยก. ถ้า no-key search ไม่มีผล จะลอง Google เมื่อเปิด/ตั้งค่าไว้ แล้วจึง fallback ตามลำดับเดิม. คำตอบจาก search-first path จะไม่ auto-learn ลง knowledge. ถ้ายังไม่มีคำตอบจะไม่เดาและ **ไม่ถามให้สอนอัตโนมัติ**; หากต้องการเติมความรู้ใช้ `/สอน` ได้เอง

Google Search ต้องมี **ทั้งสองค่า**: `GOOGLE_API_KEY` คือ API key จาก Google Cloud project ที่เปิดใช้ **Custom Search JSON API** (ไม่ใช่ Gemini API key จาก AI Studio) และ `GOOGLE_CSE_ID` คือ Search Engine ID จาก Programmable Search Engine. ทางลัด: [เปิด API ใน Cloud Console](https://console.cloud.google.com/apis/library/customsearch.googleapis.com), [สร้าง/จำกัด API key](https://cloud.google.com/docs/authentication/api-keys) หรือ [เปิดหน้า Credentials](https://console.cloud.google.com/apis/credentials), [สร้าง Search Engine ID](https://programmablesearchengine.google.com/controlpanel/all), [เอกสาร API](https://developers.google.com/custom-search/v1/overview). ตั้งได้ด้วย `/ตั้งค่า ตั้ง google-key` และ `/ตั้งค่า ตั้ง google-cse-id`; โปรแกรมถามผ่าน prompt ที่ซ่อนการพิมพ์และแจ้งว่าขาดค่าใดอยู่ ห้ามส่ง key ในแชตหรือใส่ต่อท้ายคำสั่ง. จากนั้นเปิดการค้นด้วย `/ตั้งค่า เปิด google` และตรวจด้วย `/channels`. สถานะ “ตั้งค่าแล้ว” ยืนยันเพียงว่ามีค่า ไม่ได้ทดสอบว่า Google ยอมรับ key หรือเชื่อมต่อ API ได้; เมื่อค้นจริงระบบจะแจ้งสาเหตุที่ตรวจจับได้ เช่น key ผิด, API ยังไม่เปิด, quota หรือเครือข่าย โดยไม่แสดง key/response ดิบ. `/ตั้งค่า เปิด public-ai` เป็นการ opt-in **AI Horde** อีกบริการหนึ่ง ไม่ได้เปิด Google Search และไม่แทน API key/CSE ID ของ Google. `/ตั้งค่า` แสดงเพียงสถานะตั้งแล้ว/ยังไม่ตั้ง ไม่แสดงค่าจริง; ค่าที่บันทึกใน `memory/settings.local` เป็น local-only, ไม่ได้เข้ารหัส และตั้ง permission owner-only เมื่อระบบรองรับ; ปกป้องอุปกรณ์และ backup ด้วย. environment ของ shell ยังใช้ได้ และมีสิทธิ์เหนือค่าที่บันทึกเมื่อเริ่มโปรแกรมใหม่.

หรือกำหนดค่าใน environment ของเครื่องโดยตรง:

```bash
# ต้องเป็น Google Cloud API key ที่เปิด Custom Search JSON API (ไม่ใช่ Gemini API key)
export GOOGLE_API_KEY="คีย์จาก Google Cloud"
export GOOGLE_CSE_ID="Search Engine ID จาก Programmable Search Engine"
# เปิด/ปิด Google Search แยกจาก AI Horde public-ai
export AI_AGAIN_GOOGLE_SEARCH=1
# อ่านหน้าเว็บผลค้นได้ไม่เกิน 2 หน้าโดยค่าเริ่มต้น; ตั้ง 0 เพื่อใช้ snippets อย่างเดียว
export AI_AGAIN_GOOGLE_DEEP_SEARCH=1
```

ถ้าใช้ environment ให้โหลดค่าจาก shell profile/ตัวจัดการ secret ของเครื่องเมื่อเริ่มใหม่; ค่าที่บันทึกด้วย `/ตั้งค่า` จะถูกโหลดจากไฟล์ local อัตโนมัติ. ถ้ายังไม่มี API key หรือ Search Engine ID Google fallback จะรายงานว่ายังไม่ได้ตั้งค่าและไม่ส่งคำค้นออกไป

### 🤖 AI สาธารณะไม่ใช้ API key — DuckDuckGo/Bing + AI Horde

เมื่อ opt-in, Public AI workflow ค้น **DuckDuckGo HTML** ก่อน แล้วลอง **Bing RSS** หาก DuckDuckGo ใช้ไม่ได้หรือไม่มีผล; ไม่ต้องใช้ search API key และไม่ดึงหน้าเว็บผลลัพธ์. ถ้า no-key search ไม่มี snippets ที่ใช้ได้ จะใช้ Google Search เป็น fallback เฉพาะเมื่อ Google เปิดและตั้งค่าไว้. เมื่อมี snippets RCMB ส่ง title/snippets ที่จำกัดและผ่าน sanitization ให้ AI Horde วิเคราะห์; URLs/links ไม่ส่งให้โมเดล และแสดงผลค้นแยกพร้อมเลขอ้างอิง. หากไม่พบผลเลย คำถามทั่วไปยังอาจไปถึง generic Public AI หลังลองค้นแล้ว; คำถาม volatile ต้องมีแหล่งและจะไม่ใช้คำตอบ AI แบบไม่มีผลค้น. AI Horde ปิดไว้โดยค่าเริ่มต้นจนกว่าเจ้าของจะ opt-in. บริการใช้ OpenAI-compatible chat endpoint; เอกสารทางการระบุว่า request ที่ไม่มี `Authorization` ใช้ anonymous access (ไม่ต้องสมัคร/สร้าง key) และได้คิวต่ำกว่าผู้ใช้ที่มี kudos ([คู่มือ API ทางการ](https://github.com/Haidra-Org/AI-Horde/blob/main/docs/how-to/send_chat_completions.md)).

- เมื่อ opt-in ระบบดึงรายการโมเดลที่มี worker อยู่จาก `/v1/models` แล้วเลือกได้สูงสุด 5 รุ่นที่คิวต่อ worker ต่ำ; จำนวน worker/คิวและความพร้อมเปลี่ยนได้, anonymous access อาจถูกจำกัดเมื่อโหลดสูง และการขอคำตอบอาจช้าหรือล้มเหลว
- AI Horde รับคำถามรอบปัจจุบันที่ผ่านตัวกรอง; เมื่อพบผลค้นจะรับเฉพาะ title/snippets/provider ที่จำกัดไม่เกิน 5 รายการ (ไม่ส่ง URL ของผลค้น, profile, knowledge.json หรือสิ่งที่พี่สอนไว้). DuckDuckGo, Bing, Google และ Wikipedia ได้รับเฉพาะข้อความปัจจุบันตามที่พิมพ์มา; RCMB ไม่เติมวลีจากประวัติลงคำค้นและไม่ส่งประวัติให้ search engine. ถ้า RCMB ตรวจพบว่าเป็น follow-up AI Horde อาจได้รับ excerpt สูงสุด 4 ข้อความจาก 8 ข้อความล่าสุด โดยแต่ละข้อความไม่เกิน 160 ตัวอักษร รวมไม่เกิน 640 ตัวอักษร หลังกรอง contact/link/IP/เลขยาว/คำที่ดูเป็น credential; ไม่ส่งประวัติสำหรับคำถามที่ไม่พบว่าเป็น follow-up. ตัวกรองลดความเสี่ยงแต่รับประกันตรวจจับข้อมูลลับไม่ได้ — อย่าส่งข้อมูลลับ แม้เปิด opt-in แล้วก็ตาม. ข้อยกเว้นอีกทางที่ต้องสั่งเองคือ bare `/osiris`: เมื่อเปิด opt-in จะส่งเฉพาะ records ที่ RCMB คัดและ normalize ว่าเกี่ยวกับไทย/งานช่าง (ไม่ส่ง raw payload หรือ chat memory) ไปวิเคราะห์. ทั้งสองกรณีมี metadata การเชื่อมต่อ/ระบุแอป เช่น IP ต้นทางและชื่อแอป; prompt ถูกส่งต่อให้ worker อาสาสมัคร ([เอกสาร chat-request ทางการ](https://github.com/Haidra-Org/AI-Horde/blob/main/docs/explanation/chat_requests.md))
- **ข้อจำกัดด้าน privacy:** [นโยบาย privacy ของ AI Horde](https://aihorde.net/privacy) (อัปเดต 18 มี.ค. 2024) ระบุว่า Usage Data อาจรวม IP address และ prompt สำหรับสร้างภาพ; ยังระบุการเก็บ prompt ในบางกรณีที่ถูกปฏิเสธ/ถูกรายงานเพื่อ moderation. นโยบายนี้นิยาม prompt ในบริบทสร้างภาพ และไม่ได้ระบุกำหนดเก็บรักษาที่ชัดเจนสำหรับ prompt สำเร็จจาก text/chat endpoint ปัจจุบัน. จึงยืนยันไม่ได้ว่า prompt แชตจะไม่ถูกเก็บ — **นี่คือเหตุผลที่ provider ปิดไว้เป็นค่าเริ่มต้น**. อ่านนโยบายล่าสุดก่อน opt-in และอย่าส่งข้อมูลที่ต้องเป็นความลับ
- คำตอบเป็นข้อความที่โมเดลสร้าง ไม่ใช่การตรวจข้อเท็จจริงอิสระ; เมื่อใช้ snippets AI ต้องอ้าง `[1]`, `[2]` ให้ตรงกับรายการผลค้นที่แสดงแยก และควรเปิดต้นทางตรวจ. RCMB **ไม่ auto-learn คำตอบ/snippets ลง knowledge.json**; บทสนทนาทั่วไปยังถูกเก็บใน chat memory local ตามการตั้งค่าปกติ. ความรู้/สกิลที่พี่สอนมาก่อนยังชนะ fallback นี้
- เปิดได้ด้วย `AI_AGAIN_PUBLIC_AI=1`; ปิดด้วย `AI_AGAIN_PUBLIC_AI=0` หรือ `unset AI_AGAIN_PUBLIC_AI`. คำถามราคา/อากาศ/ข่าวหรือข้อมูลเปลี่ยนเร็วจะไม่ถาม AI ทั่วไปที่ยืนยันข้อมูลสดไม่ได้

```bash
# เปิดใช้โดยสมัครใจ หลังอ่าน disclosure ด้านบน
export AI_AGAIN_PUBLIC_AI=1
# ปิด (ค่าเริ่มต้นเมื่อไม่ได้ตั้งค่า)
export AI_AGAIN_PUBLIC_AI=0
```

การเปิด AI Horde ทำให้ค้นเว็บก่อนแล้วให้โมเดลภายนอกวิเคราะห์ snippets แบบมี citations; ไม่ได้รับประกันความถูกต้องหรือความเป็นอิสระของแหล่ง. ผลค้นยังแสดงแยกและต้องเปิดต้นทางตรวจ; AI ไม่ได้ตรวจสอบแหล่งโดยอิสระ. หากไม่มีผลค้น คำถามทั่วไปอาจใช้คำตอบ generative ที่ระบุว่าไม่มี citation; คำถาม volatile จะไม่ใช้ fallback แบบไม่มีแหล่ง. ไม่มีโหมด x100 ที่รับประกันความฉลาดเพิ่ม.

### 🧭 Gemini T2T — โหมดแยก, AI Horde เป็นผู้ตอบ

โหมดนี้ **ไม่เปลี่ยนแชตปกติ** และไม่ใช่ตัวตรวจจับเจตนาแฝง: ต้องพิมพ์ `/t2t [คำสั่ง]` เอง. ลำดับคือคำสั่งปัจจุบัน → Gemini เตรียม prompt → AI Horde ทำคำตอบที่ส่งกลับผู้ใช้. Gemini ไม่ถูกใช้ตอบผู้ใช้ และจะไม่ถูกเรียกตามหลังคำตอบ Horde; คำตอบที่ส่งแล้วจะไม่ถูกแก้. ถ้าบริการใดล้มเหลว จะหยุดโดยไม่ fallback เข้าแชตธรรมดาหรือส่งคำขอ Horde ซ้ำ

Gemini ใช้ stable **Interactions API v1** (`/v1/interactions`) ตาม [API reference](https://aistudio.google.com/api-reference/interactions-api/create-interaction?api-version=v1), [text-generation guide](https://aistudio.google.com/docs/text-generation) และ [structured-output guide](https://aistudio.google.com/docs/structured-output), ค่าเริ่มต้น `gemini-3.1-flash-lite`, `thinking_level=low`, JSON schema response และ `store=false`; ไม่มี high-thinking mode เปิดไว้. API key ต้องเป็น `GEMINI_API_KEY` และตั้งแบบซ่อนด้วย `/ตั้งค่า ตั้ง gemini-key` (หรือ environment ที่จัดการเอง); ตรวจโควตาและราคาของบัญชี Google ปัจจุบันก่อนใช้งาน. การตั้ง key อย่างเดียวไม่เปิดโหมด; AI Horde ต้อง opt-in แยกด้วย `/ตั้งค่า เปิด public-ai`. คำสั่งออนไลน์ที่ใช้มีดังนี้:

```text
/t2t [คำสั่ง]                 Gemini เตรียม prompt; AI Horde ตอบหนึ่งครั้ง
/t2t simulate [คำสั่ง]        เรียก Gemini เพื่อเตรียม/ตรวจ prompt แต่ยังไม่เรียก Horde และไม่บันทึก turn
/t2t feedback [ผลจริง]        เก็บผลที่ผู้ใช้รายงานไว้ให้ Gemini ทบทวนใน T2T รอบถัดไป (ไม่เรียก Horde)
/t2t replay                   ตรวจ ledger/prompt รอบล่าสุดในเครื่องเท่านั้น (ไม่เรียก provider)
```

Gemini และ Horde ได้ `shared_context` ชุดเดียวกัน: เฉพาะ knowledge/skills ที่ตรงคำสั่ง, เจ้าของหรือไฟล์เป็นแหล่ง, confidence อย่างน้อย 80, จำกัดจำนวน/ขนาด; ไม่ส่ง profile, chat memory, logs, raw files หรือ cache Dropbox. Horde อ่านไฟล์/ฐานข้อมูลเองไม่ได้. ในรอบใหม่ Gemini ยังได้รับ prompt/คำตอบ Horde รอบ T2T ก่อนหน้าและ feedback ที่ผู้ใช้พิมพ์ เพื่อทบทวนเฉพาะ prompt รอบถัดไป; ข้อมูลย้อนหลังนี้ไม่ใช่ context ปัจจุบันที่แนบให้ Horde. T2T ledger เก็บ request, prompt, model, context, คำตอบ Horde และ feedback ล่าสุดไม่เกิน 100 รอบใน `memory/t2t/history.jsonl` (หรือใต้โฟลเดอร์ที่เลือกด้วย `--memory`) ซึ่งถูก ignore จาก Git และตั้ง permission จำกัดบนระบบที่รองรับ; ไฟล์เป็น plaintext local-only ไม่ได้เข้ารหัส และควรปกป้อง backup/เครื่องเอง. Gemini request ใช้ `store=false` ตาม API แต่ยังถูกส่งออกไปประมวลผลโดย Google; AI Horde ก็เป็นบริการ/worker ภายนอกที่มีข้อจำกัด privacy ตามหัวข้อด้านบน — อย่าส่งข้อมูลลับ. คำตอบ Horde อาจผิด; ไม่มีการรับประกันว่าลด tokens หรือเพิ่มคุณภาพจนกว่าจะวัดจริง

ใน `--offline` โหมดปกติ `/t2t [คำสั่ง]` จะไม่เรียกผู้ให้บริการ. `/t2t simulate [คำสั่ง]` ตรวจขนาด locally จากข้อความเดิมโดยไม่เรียก Gemini/Horde; `/t2t replay` และ `feedback` เป็นงาน local เท่านั้น. การทดสอบใช้ mock/replay fixtures โดยไม่เรียก API จริง

### 🧰 AI Tools CLI — รายชื่อโมเดล PublicAI

โหมดนี้เริ่มจากงานเดียวตามตัวอย่าง API: ดึงรายชื่อโมเดลจาก `https://api.publicai.co/v1/models` แล้วแสดงเฉพาะ model IDs ที่ผ่านการตรวจรูปแบบ ไม่ส่ง prompt และยังไม่เรียกโมเดลเพื่อสร้างคำตอบ:

```bash
python main.py --ai-tools models
```

ใน interactive CLI ใช้ `/ai-tools models`. การเรียกคำสั่งนี้เป็นการยินยอมส่ง HTTP GET ไป PublicAI ในครั้งนั้นโดยตรง; ไม่ต้องเปิด `/ตั้งค่า เปิด public-ai` ซึ่งเป็นสวิตช์ AI Horde สำหรับวิเคราะห์คำถามคนละฟีเจอร์. ส่งเฉพาะ `Accept: application/json` และ `User-Agent` ของ RCMB ไปยัง endpoint คงที่; PublicAI ยังเห็น IP ต้นทางและ metadata การเชื่อมต่อตามปกติ แต่ RCMB ไม่ส่งประวัติแชต, ความจำเจ้าของ, prompt หรือ API key และไม่อ่าน/เขียน RCMB memory. Request มี timeout และขนาด response จำกัด, ปฏิเสธ redirect, และไม่เก็บผลลัพธ์ถาวร. ถ้า API คืนรูปแบบที่ไม่รู้จักหรือเข้าถึงไม่ได้ CLI จะแสดงข้อความผิดพลาดแบบปลอดภัยแทน raw response.

### 🗂️ Model assets — แยกภาพประกอบออกจาก weights

ผลค้นที่บันทึกไว้ใน [`research/motorboy_ai_asset_findings.md`](research/motorboy_ai_asset_findings.md) ระบุขอบเขตชัดเจน: พบภาพ pose 18 ไฟล์ใน Drive รวม 5.332 MiB และภาพประกอบ 25 ไฟล์ใน GitHub tree ที่ตรวจ; **ภาพเหล่านี้ไม่ใช่หลักฐานว่าเป็น training set หรือ model weights**. ใน scope เดิมยังไม่พบ weights/LoRA หรือ trigger word ที่ยืนยันได้ แต่ยังไม่ได้ตรวจทุก archive, branch, release หรือบริการ จึงสรุปไม่ได้ว่าไม่มี weights อยู่ที่อื่น.

```text
/model-assets findings
/model-assets scan "/path/to/extracted/model folder"
```

`findings` แสดงบันทึกผลค้นเดิม. คำถามปกติที่ระบุ MotorBoy/RCMB และถามเรื่อง assets/model จะใช้บันทึก local นี้หลังตรวจความรู้เจ้าของ/ฐานพื้นฐาน แต่ก่อนเรียกบริการภายนอก; คำตอบอ้าง path และวันที่ของบันทึก. `scan` ตรวจโฟลเดอร์ local แบบ read-only; หรือกำหนด `AI_AGAIN_MODEL_ASSET_ROOT` ใน environment แล้วใช้ `/model-assets`. สแกนเฉพาะนามสกุล weights/images ที่รองรับ, อ่าน metadata และ header ขนาดจำกัด, ไม่โหลด checkpoint ด้วย PyTorch/pickle, ไม่รัน/คัดลอก/อัปโหลดไฟล์ และไม่บันทึกผลลง memory. `.safetensors` ตรวจโครง header เบื้องต้นเท่านั้น; ไฟล์ `.ckpt/.pt/.pth/.bin` รายงานเพียงว่าพบไฟล์ ไม่ยืนยันว่าเปิดใช้ได้. การสแกนไม่ใช่การตรวจความปลอดภัยหรือความครบถ้วนของ dataset.

---

## 📖 สอน AI ยังไง (สำคัญที่สุด!)

### 1) สอนความรู้เฉพาะทางของพี่ — `/สอน`

```
/สอน วิธีเปลี่ยนน้ำมันเครื่อง = 1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง 3.เติมใหม่ 1ลิตร
```

AI จะตอบ:

```
รับทราบครับพี่ จำแล้ว! หัวข้อ "วิธีเปลี่ยนน้ำมันเครื่อง"
ผมจะใช้ตอบครั้งหน้าครับ 🧠
   (ความมั่นใจ 100% | ความรู้ทั้งหมด 1 เรื่อง)
```

### 2) สอนสกิล (เป็นขั้นตอน) — `/สอน สกิล`

```
/สอน สกิล ตั้งศูนย์ล้อ : 1.ยกขาตั้ง 2.วัดแนวล้อ 3.ปรับสกรู
```

### 3) จำเร็ว ๆ — `/จำไว้ว่า`

```
/จำไว้ว่า ราคาเปลี่ยนยาง = 350 บาท
/จำไว้ว่า พี่บอยชอบตอบลูกค้าแบบกันเอง
```

ถ้าไม่มี `=` — AI จะเก็บเป็นทั้งความรู้และโปรไฟล์รสนิยมของพี่บอยให้ด้วย

### 4) สอน AI เองได้ทุกเมื่อ — `/สอน`

RCMB จะไม่ถามให้สอนอัตโนมัติ: ถ้า Wikipedia/Google Search ไม่พบคำตอบ ก็จะแจ้งตรง ๆ และไม่เดา. หากต้องการเพิ่มความรู้ด้วยตัวเอง ใช้:

```
/สอน [หัวข้อ] = [คำตอบ]
```

คำสั่งนี้ยังอัปเดตหัวข้อเดิมได้ และความรู้ที่เจ้าของสอนจะมีสิทธิ์เหนือ Google Search เสมอ

### 5) เรียนภาษาอีสานจากเจ้าของ — `/อีสาน`

ยังไม่มีพจนานุกรมตั้งต้น: สอนเฉพาะคำ/วลีและความหมายที่เจ้าของยืนยันเอง
ค้นหาแบบตรงตัว ไม่เดาคำใกล้เคียง และไม่ข้ามวรรณยุกต์/ตัวสะกดที่ต่างกัน

```
/อีสาน สอน [คำหรือวลีที่พี่รู้] = [ความหมายภาษาไทยที่พี่ยืนยัน]
/อีสาน สอน [คำหรือวลี] = [ความหมาย] | พื้นที่=[ถิ่น/จังหวัด] | บริบท=[บริบท]
/อีสาน แปล [คำหรือวลี]
/อีสาน ค้น [คำหรือความหมาย]
/อีสาน รายการ
/ลืม อีสาน [รหัส IS-0001 หรือวลีตรงตัว]
```

ถ้ามีหลายความหมายจะถามให้ระบุพื้นที่/บริบท ไม่เลือกเอง
คลังนี้เก็บใน `memory/isan.json` แยกจาก `knowledge.json`; คำสั่งซิงค์ไม่ส่งไฟล์นี้ขึ้น Supabase อัตโนมัติ

---

## 💬 ใช้งานจริง — ตัวอย่างบทสนทนา

```
พี่บอย ▸ สวัสดีครับ
AI     ▸ สวัสดีครับพี่ มาซ่อม มาสอน หรือมาเช็คงานดีครับ?
         (ความรู้ในสมอง 0 เรื่อง | สกิล 0 อย่าง)

พี่บอย ▸ วิธีเปลี่ยนน้ำมันเครื่องทำยังไง
RCMB   ▸ [ถ้าตั้งค่า Google API] คัดข้อความที่เกี่ยวข้องจากหน้าเว็บผลค้น (อ่านได้ไม่เกิน 2 หน้า)
         แหล่งอ้างอิง: https://example.org/manual
         บันทึก excerpt พร้อม citations ลง knowledge.json แล้ว (ความมั่นใจต่ำ)

พี่บอย ▸ /สอน วิธีเปลี่ยนน้ำมันเครื่อง = 1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง 3.เติมใหม่ 1ลิตร
RCMB   ▸ รับทราบครับพี่ จำแล้ว! หัวข้อ "วิธีเปลี่ยนน้ำมันเครื่อง"
         ความรู้ที่พี่สอนถูกเก็บเป็น manual และไม่ถูก Google Search เขียนทับ

พี่บอย ▸ วิธีเปลี่ยนน้ำมันเครื่องทำยังไง
RCMB   ▸ 1. ถ่ายน้ำมันเก่า
         2. เปลี่ยนกรอง
         3. เติมใหม่ 1ลิตร
         (จากที่พี่สอนผมเมื่อสักครู่ | พี่บอยสอนเอง | ความมั่นใจ 100%)
```

**จะเห็นว่า AI ตอบพร้อมบอกว่า "เรียนมาจากไหน เมื่อไหร่ มั่นใจแค่ไหน" — ตรวจสอบได้เสมอ**

---

## 🎯 คำสั่งทั้งหมด

### 🧠 การเรียนรู้

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/สอน [หัวข้อ] = [ความรู้]` | สอนความรู้ใหม่ (หัวข้อซ้ำ = อัปเดตของเดิม) |
| `/สอน สกิล [ชื่อ] : [ขั้นตอน]` | สอนสกิลเป็นขั้น ๆ เช่น `1. 2. 3.` |
| `/จำไว้ว่า [ข้อความ]` | จำเร็ว ๆ (มี `=` จะแยกหัวข้อ/คำตอบ) |
| `/เรียนรู้จากไฟล์ [path]` | อ่าน `.txt` / `.md` แล้วเรียนรู้ทั้งไฟล์ |
| `/เรียนรู้จากโฟลเดอร์ [path]` | อ่านทุกไฟล์ในโฟลเดอร์ |
| `/วิกิ [คำถาม]` หรือ `/wiki [question]` | ค้น Wikipedia โดยไม่ใช้ API key; เก็บข้อความนำคงที่แยกจากความรู้ที่พี่สอน |
| `/วิกิ รีเฟรช [คำถาม]` | บังคับค้นและตรวจแหล่งใหม่ |
| `/วิกิ สถานะ` | ดูจำนวน cache ที่ยังใช้ได้/หมดอายุ |

### 🔎 การค้นความจำ

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/ถาม [คำถาม]` | บังคับค้นคลังความรู้ (ไม่เดา) |
| `/จำอะไรได้บ้าง` | ดูรายการหัวข้อทั้งหมด |
| `/โปรไฟล์` | ดูสิ่งที่ AI จำเกี่ยวกับพี่บอย |
| `/รอสอน` | ดูคำถามที่ยังไม่มีคำตอบ (ไม่ถามให้สอนอัตโนมัติ) |

### 📰 ข่าวเศรษฐกิจ/การเงิน

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/ข่าว` | ดึงข่าวล่าสุดจาก RSS ที่กำหนดไว้: ไทย + โลก; ไม่รวมข่าวคริปโต |
| `/ข่าว [คำค้น]` | กรองพาดหัว/คำโปรยในเครื่อง เช่น `/ข่าว เงินเฟ้อ` หรือ `/ข่าว interest rate` |
| `/news [คำค้น]` | alias ภาษาอังกฤษ |

คำค้นไม่ถูกส่งไปกับ URL, ไม่มีการดึง URL ที่ผู้ใช้ป้อน, ข่าวถูกเก็บชั่วคราวในหน่วยความจำไม่เกิน 5 นาที และไม่บันทึกลง `knowledge.json` หรือ chat memory. ผลแสดงพาดหัว/คำโปรยจาก RSS ในภาษาต้นทาง (เป็นสิ่งที่แหล่งข่าวรายงาน ไม่ได้ยืนยันข้อเท็จจริงอย่างอิสระ) แยกจากการวิเคราะห์ที่จัดหมวดด้วย keyword เท่านั้น; ไม่มีการแปลอัตโนมัติ ไม่ทำนายราคา และไม่ใช่คำแนะนำลงทุน. ตรวจลิงก์ต้นฉบับก่อนนำไปใช้อ้างอิง.

แหล่งตั้งต้นที่กำหนดไว้ในโปรแกรม:

| แหล่ง | RSS |
| :--- | :--- |
| Bangkok Post · Business | <https://www.bangkokpost.com/rss/data/business.xml> |
| ธนาคารแห่งประเทศไทย · ข่าว | <https://www.bot.or.th/App/RSSFeed/News.aspx?lang=th> |
| Federal Reserve · Monetary Policy | <https://www.federalreserve.gov/feeds/press_monetary.xml> |
| European Central Bank · ข่าว/ประกาศ | <https://www.ecb.europa.eu/rss/pub.html> |
| Bank of Japan · ข่าวและข้อมูลเศรษฐกิจ | <https://www.boj.or.jp/en/rss/whatsnew.xml> |

หากฟีดใดใช้ไม่ได้ ระบบจะแสดงปัญหาและยังแสดงข่าวจากแหล่งอื่นที่อ่านได้. RSS ของแต่ละแห่งอาจเปลี่ยนแปลงหรือหยุดให้บริการได้; วัน/เวลาแสดงตาม RSS และใช้ UTC.

### 🌐 สถานการณ์โลก/ไทยจาก OSIRIS

เมื่อเริ่ม session ของ RCMB ระบบอ่าน brief โลกและไทยจาก cache แยกกัน หากไม่มี cache หรือ cache ใดเกิน 48 ชั่วโมง จะเชื่อมต่อ MCP แบบ read-only ที่ `https://osirisai.live/api/mcp` แล้วเรียก `osiris_world_brief` เฉพาะ scope ที่ต้องอัปเดต. ขั้นตอนนี้ใช้ JSON-RPC `initialize`/`tools/call` ตาม API จริงของ OSIRIS — **ไม่ได้เรียก URL หน้าแผนที่หรือเดา endpoint จาก `layers`**. แต่ละ feed จำกัดไม่เกิน 20 รายการและมี timeout; scope ที่สดแล้วไม่ต้องดึงซ้ำ.

ข้อมูลถูกคัดเหลือเฉพาะชนิดข่าว/โพสต์สาธารณะ/แผ่นดินไหว/ตลาด พร้อมพาดหัว แหล่ง เวลา พื้นที่ คำโปรย และลิงก์ HTTPS ที่ผ่านการตรวจ; ลบ control/bidi characters และจำกัดความยาวก่อนใช้. Cache โลกกับไทยมีเวลาแยกกันและอายุไม่เกิน 48 ชั่วโมง. ถ้า brief เก่าหรือคำตอบไม่ถูกต้อง ระบบ retry แบบหน่วงเพิ่มจนได้ brief ที่ผ่านการตรวจ; เขียนทับ cache แบบ atomic หลังมี replacement ที่ใช้ได้เท่านั้น จึงเก็บไฟล์เดิมไว้ระหว่าง refresh. Brief เก่าที่เกินกำหนดจะไม่ถูกส่งเป็น context ปัจจุบัน. Cache อยู่ที่ `ai_again/.cache/osiris_briefs.json` (เปลี่ยนได้ด้วย `AI_AGAIN_OSIRIS_CACHE`) แยกจาก `knowledge.json` และ chat memory. คำถามสถานการณ์ทั่วไปยังใช้ snapshot briefs ที่โหลดตอนเริ่ม session. คำสั่งเปล่า `/osiris` รีเฟรช map-layer feeds ทั้งชุดแยกต่างหาก; `/osiris global`, `/osiris thailand` และ `/osiris layers` ใช้ดู snapshot ใน session ส่วน `/osiris memory` ดู digest ล่าสุด. คำถามหรือข้อมูลส่วนตัวของผู้ใช้ไม่ถูกส่งไป OSIRIS.

#### Snapshot ของ public map layers

ตอนเริ่มแอป ระบบอ่านชั้นข้อมูลจาก `https://osirisai.live/` หนึ่งครั้งต่อ session. ถ้า URL ไม่มี `layers`, จะเลือก registry ที่รองรับทั้งหมด **39 keys** (36 keys จาก LayerPanel + `cables`, `sdk_air`, `sdk_naval` ที่ใช้ใน share link); ถ้ามี `?layers=...` จะเลือกเฉพาะ keys ที่ระบุและคงลำดับไว้. เปลี่ยน URL ได้ด้วย `AI_AGAIN_OSIRIS_URL` แต่รับเฉพาะ HTTPS host `osirisai.live`; unknown keys แสดงเป็น unsupported และไม่ถูกนำไปต่อเป็น network path. URL ที่ใช้ยืนยันเป็นกรณี explicit selection คือ:

```text
https://osirisai.live/?layers=transit,cctv_previews,earthquakes,fires,weather,cables,sdk_air,sdk_naval,live_clouds,wind,rain,wind_controls,rain_controls,wind_particles
```

reader ใช้เฉพาะ route แบบ read-only ที่กำหนดตายตัวบน OSIRIS และรวม keys ที่แชร์ route ให้โหลด payload เดียวต่อ snapshot. `/api/wind` อ่าน index แล้วเลือก frame ใกล้เวลาเริ่ม fetch; Cloudflare ทำ probe ก่อนและอ่านข้อมูลจริงเฉพาะเมื่อ server เปิด capability. ตอน startup ผลสรุป map layers อยู่ใน RAM เท่านั้น; feed failure ถูกแยกเป็นรายแหล่งและไม่เผย exception ดิบ. Bare `/osiris` สั่งรีเฟรช **ครบ 39 layer keys** โดยตรง แม้ `AI_AGAIN_OSIRIS_URL` จะระบุ selection ย่อย (39 keys ไม่ใช่ 39 API endpoints: keys บางชุดแชร์ route และ visual/derived keys ไม่มี feed แยก). JSON responses ที่สำเร็จจะบันทึกแบบ atomic และ owner-only ในไฟล์ซ่อน `ai_again/.cache/osiris/raw_snapshot.json` (เพดาน 128 MiB; ไม่เข้ารหัส); ไม่พิมพ์ payload ดิบและไม่ใส่ Git. ถ้าเขียนไฟล์ไม่ได้/เกินเพดาน ระบบจะไม่ส่งข้อมูลให้ AI. ตัวกรองส่งต่อได้เฉพาะ record ที่ระบุประเทศไทยได้และเกี่ยวข้องกับเหตุ/สภาพแวดล้อมท้องถิ่นหรือการทำงานช่างยานยนต์ พร้อมฟิลด์สรุปที่ allowlist; ไม่ส่ง raw routes, ลิงก์, chat history, knowledge หรือข้อมูลติดต่อ. ถ้าเปิด `AI_AGAIN_PUBLIC_AI=1` เท่านั้น ระบบจึงส่งชุดที่กรองแล้วทั้งหมดไป AI Horde (แบ่งเป็น batch หากจำเป็น; ถ้าเกินขนาดจะไม่ส่งบางส่วน). เนื้อหาถูกส่งให้บริการ/worker ภายนอกและอาจถูกเก็บตามนโยบายผู้ให้บริการ—ดู privacy disclosure ของ AI Horde ก่อน opt-in. คำตอบ 3 สีหมายถึง 🟢 ปกติ/ไม่มีหลักฐานปัญหา, 🟡 เฝ้าระวัง, 🔴 เร่งด่วน; เป็นคำแนะนำจาก AI ไม่ใช่การยืนยันเหตุ. บทวิเคราะห์ล่าสุดบันทึก local-only ใน `latest_analysis.json` เพื่อใช้ `/osiris memory` ได้ 24 ชั่วโมง; ไม่เข้าคลัง `knowledge.json`, chat memory หรือ learner. `/osiris layers` ใช้ดูผลและ caveat ของ snapshot ล่าสุดใน session; state แยก `loaded`, `partial`, `visual_only`, `derived_only`, `gated` และ `error`.

| กลุ่ม / keys | แหล่งที่อ่านและขอบเขต |
| :--- | :--- |
| อากาศ: `live_clouds`, `wind`, `rain`, `*_controls`, `wind_particles` | WMS ของ NOAA/NESDIS เป็นภาพอย่างเดียว; ลม NOAA GFS/NOMADS; ฝนอ่าน manifest ของ RainViewer (ไม่ดาวน์โหลด/ถอดรหัส raster tiles); controls เป็น modifier ไม่ใช่ feed แยก |
| อากาศยาน: `flights`, `private`, `jets`, `military`, `sdk_air` | ใช้ `/api/flights` ร่วมกัน; provider/category เป็นข้อมูลที่ route รายงาน ไม่ยืนยันตัวตนอิสระ |
| เรือ/ขนส่ง: `maritime`, `sdk_naval`, `sdk_sea`, `transit` | `/api/maritime` ใช้ AIS เมื่อ server มี `AIS_API_KEY` และมีข้อมูลท่าเรือ/ช่องแคบแบบ static; `sdk_sea` เป็นข้อมูล client-derived; transit ขอเฉพาะ coverage เพราะ share URL ไม่มี viewport `bbox` จึงไม่มี snapshot ตำแหน่งรถทั่วโลก |
| อวกาศ: `satellites`, `sat_comms`, `sat_military`, `sat_navigation`, `sat_earth`, `sat_science` | ใช้ `/api/satellites` ร่วมกัน; ตำแหน่งคำนวณจาก TLE/SGP4 และหมวดภารกิจเป็นการจัดกลุ่มของ OSIRIS |
| กล้อง/ถ่ายทอดสด: `cctv`, `cctv_previews`, `live_news` | CCTV อ่านเฉพาะ worldwide camera catalogue; ไม่เปิด URL รูป/วิดีโอ. `cctv_previews` เป็น child display setting. `/api/live-news` เป็น directory ของช่อง ไม่ดึง stream |
| ภัย/เหตุการณ์: `earthquakes`, `fires`, `weather`, `infrastructure`, `global_incidents`, `alert_pins`, `gdelt_events` | แผ่นดินไหวรวม USGS กับ Mexico SSN (UNAM) และตัดรายการซ้ำตามเวลา/ตำแหน่ง; fires ใช้ NASA FIRMS/EONET; weather ใช้ NASA EONET/NOAA-NWS/GDACS; infrastructure เป็น catalogue สถานที่; `/api/gdelt` คือ GDACS RSS (ชื่อ route เก่า) ส่วน `/api/gdelt-events` คือ GDELT 2.0. `alert_pins` สรุปเฉพาะ `/api/news` reports ที่ resolve สถานที่ได้—พิกัด keyword/place เป็น map anchor ไม่ใช่การยืนยันเหตุ |
| เครือข่าย: `malware`, `cyber_attacks`, `cf_outages`, `cf_attacks` | malware ใช้ shared-store snapshot (ไม่เปิด SSE); cyber attacks เป็นอีก feed; Cloudflare Radar ถูก gate ด้วย server capability/token |
| แสดงผล/แผนที่: `day_night`, `terrain_3d`, `terrain_elevation`, `cables` | แสง/อาคาร/ภูมิประเทศเป็น visual layer ที่ไม่แปลง tile เป็นข้อความ; `cables` อ่าน static GeoJSON ไม่ใช่ telemetry |

brief โลก/ไทยยังใช้ cache แยก 48 ชั่วโมงตามย่อหน้าข้างต้น; policy นี้ไม่เปลี่ยนตามการโหลด map layers.

### ✏️ แก้ไข / ลบ

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/แก้ [หัวข้อ] = [คำตอบใหม่]` | ขอแก้ความรู้ — **ต้อง `/ยืนยัน` ก่อนทับ** |
| `/ลืม [หัวข้อ]` | ลบความรู้นั้นออกจากสมอง |
| `/ยืนยัน` | ยืนยันงานที่ค้างอยู่ |
| `/ยกเลิก` | ยกเลิกงานที่ค้าง ไม่บันทึกอะไร |

### 📊 สรุป / สำรอง

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/สรุปวันนี้` | สรุปสิ่งที่เรียนรู้วันนี้ |
| `/status` | สถิติทั้งหมด + ที่อยู่ไฟล์ข้อมูล |
| `/export` | สำรองความรู้ออกเป็น `knowledge_backup.txt` |

### 🛡️ อื่น ๆ

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/คิด [คำถาม]` หรือ `/think [question]` | โชว์บันทึกการตัดสินใจ 4 ขั้น |
| `/cleanup` | preview ไฟล์ชั่วคราวเก่าที่ RCMB รู้จัก |
| `/cleanup ยืนยัน` | ลบเฉพาะไฟล์ที่ preview ระบุและผ่านกฎอายุ/ชนิดไฟล์ |
| `/offline check` | ตรวจ OS, Python, package managers, disk space และการมีอยู่ของ cache ในเครื่อง |
| `/offline manual <ระบบ>` | เปิดคู่มือ Termux, Debian, Ubuntu, Linux, Windows CMD/PowerShell หรือ package manager แบบ bundled |
| `/offline diagnose <error>` / `/offline repair <error>` | วิเคราะห์ปัญหาและแสดง repair plan ที่รู้จัก; preview เท่านั้น |
| `/offline install <manager> <package>` | สร้างคำสั่งติดตั้งจาก local cache/feed; ไม่ execute และไม่มี winget online command |
| `/offline review [folder]` | ตรวจ source/config, syntax และ bug/security heuristics; แนะนำ fix/roadmap โดยไม่แก้ไฟล์ |
| `/offline think ...` | Sequential Thinking ใน process memory: estimate, step, hypothesis, verification, revision, branch และ final answer ได้หนึ่งครั้ง |
| `python main.py --offline` | เปิด RCMB แบบ local-only; ข้าม startup sync/filter และปิด OSIRIS/web/public providers เพื่อใช้ `/offline think` แบบไม่พึ่ง network |
| Local MCP stdio | `python sequential_thinking.py` เปิด tool `sequentialthinking` ให้ MCP-capable offline agent โดยไม่ใช้ network/dependency |
| `/shell [คำสั่ง]` | รันคำสั่งใน whitelist; ภาษาคนที่รองรับจะเข้า Auto Shell read-only |
| `/shell auto [เป้าหมาย]` หรือ `/run [เป้าหมาย]` | วางแผนและรันงานที่มั่นใจโดยอัตโนมัติ พร้อมผลและ metrics |
| `/shell metrics` | ดูอัตราสำเร็จ เวลา CPU/RAM และสถิติงานอัตโนมัติย้อนหลัง |
| `/นโยบาย` | ดูนโยบาย Safe Shell |
| `/ตั้งค่า` | ดูสถานะ และเปิด/ปิดแหล่งข้อมูลหรือจัดการ API keys ผ่าน prompt ซ่อนการพิมพ์; ใช้ `/ตั้งค่า ตั้ง google-key` หรือ `/ตั้งค่า ล้าง google-key` |
| `/ai-tools models` | ดึงเฉพาะรายชื่อ model IDs จาก PublicAI ตามคำสั่ง |
| `/model-assets findings` | อ่านบันทึกผลค้น MotorBoy/RCMB พร้อมขอบเขตและสิ่งที่ยังไม่ยืนยัน |
| `/model-assets scan <path>` | ตรวจ local weights กับภาพแยกหมวดแบบ read-only; ไม่โหลด/คัดลอก/อัปโหลดไฟล์ |
| `/ช่องทาง` | ดูสถานะจริงของช่องทาง (รวมการตั้งค่า public AI และ local STT) |
| `/วาดรูป [คำอธิบาย]` | สร้างภาพ SFW ผ่าน AI Horde แบบ anonymous เมื่อ opt-in (ค่าเริ่มต้นปิด) |
| `/แต่งเพลง [เรื่อง]` | สร้างเนื้อเพลงเต็มแบบ offline; หากเปิด public AI จะใช้ Horde ช่วยร่าง (ไม่สร้างไฟล์เสียง) |
| `/เสียง <ไฟล์>` | ถอดเสียงในเครื่องด้วย whisper.cpp (ไม่บันทึกเข้าคลัง) |
| `/เสียง สอน <ไฟล์>` | ถอดเสียงและบันทึกเป็นความรู้ confidence 60; สั่งเฉพาะเมื่อตรวจแล้วต้องการสอน |
| `/help` หรือ `/ช่วยเหลือ` | โชว์รายการทั้งหมด |
| `/ออก` | บันทึกแล้วออกจากโปรแกรม |

### แยกสถานะก่อนเริ่มงาน คำตอบ และคำเตือน

ใน terminal แบบ interactive RCMB แสดงสถานะ/ตัวหมุนสีเทาระหว่างประมวลผล โดยไม่เปิดรายละเอียดการคิดระหว่างงาน; แยกบล็อก **คำตอบ/ผลลัพธ์สีเขียว** ออกจากขั้นตอนหรือแหล่งข้อมูลประกอบสีเหลือง และทำคำเตือน/ข้อผิดพลาด/การลบเป็น **แดง**. คำตอบจาก AI Horde และ Google Search จะอยู่คนละส่วน โดยส่วนแหล่งข้อมูลไม่ได้หมายความว่าโมเดลตรวจยืนยันคำตอบแล้ว. จำกัดข้อความที่ส่งและคำตอบที่แสดงไว้ไม่เกิน **1,100 ตัวอักษรต่อครั้ง**; ระหว่างทำงานปิดรับข้อความปกติและกด `q` ตัวเล็กเพื่อหยุดฉุกเฉินได้ เมื่อหยุด/จบงานแล้วจึงกลับมารับข้อความตามปกติ. ตั้ง `NO_COLOR=1` หากต้องการปิดสี; ป้ายหัวข้อและเส้นคั่นยังช่วยแยกส่วนใน terminal ที่ไม่รองรับสี

---

## 🗂️ ข้อมูลเก็บไว้ที่ไหน (4 ชั้นความจำ)

ทั้งหมดอยู่ในโฟลเดอร์ `memory/` เป็น **JSON อ่านง่าย** — เปิดดู/แก้ด้วยมือได้ แบ็กอัปขึ้น GitHub ได้เลย

| ไฟล์ | ชั้น | เก็บอะไร | อายุ |
| :--- | :--- | :--- | :--- |
| `memory.json` | 1 | แชทล่าสุด 20 ข้อความ + คำถามรอสอน | หมุนเวียน |
| `knowledge.json` | 2 | คลังความรู้ถาวร | **ถาวร** |
| `skills.json` | 3 | สกิล / ขั้นตอนการทำงาน | ถาวร |
| `user.json` | 4 | โปรไฟล์ รสนิยม สไตล์ของพี่บอย | ถาวร |

`public_knowledge.json` เป็น **cache แยก ไม่ใช่ชั้นความจำเจ้าของ**: เก็บข้อความนำ Wikipedia พร้อม citation/เวลาที่ดึง/วันหมดอายุ 365 วัน; หมดอายุแล้วจะไม่ใช้ตอบจนกว่าจะค้นออนไลน์ใหม่. Motozmo ไม่เขียนบทความลงไฟล์ cache หรือคลังสอน; excerpt ที่ตอบอาจอยู่ใน rolling chat memory 20 ข้อความเท่านั้น. ไฟล์ Wikipedia cache อาจมีคำค้นของผู้ใช้ จึงถูก ignore ใน Git และไม่ควรแชร์/ซิงค์เป็นคลังสอน

### หน้าตาของความรู้ 1 รายการ (`knowledge.json`)

```json
{
  "id": "K-0001",
  "topic": "วิธีเปลี่ยนน้ำมันเครื่อง",
  "question": "",
  "answer": "1.ถ่ายน้ำมันเก่า 2.เปลี่ยนกรอง 3.เติมใหม่ 1ลิตร",
  "source": "manual",
  "taught_by": "พี่บอย",
  "time": "2026-12-12T14:50:59+00:00",
  "updated": "2026-12-12T14:50:59+00:00",
  "confidence": 100,
  "tags": [],
  "hits": 0,
  "last_used": null
}
```

### ค่าความมั่นใจ (confidence 0–100)

| ที่มา | คะแนน | หมายความว่า |
| :--- | :---: | :--- |
| `manual` (พิมพ์ `/สอน` เอง) | 100 | เชื่อถือได้เต็มที่ |
| `file` (อ่านจากไฟล์) | 80 | ข้อมูลจากโน้ต |
| `chat` (`จำไว้ว่า`) | 70 | เพิ่งคุยกัน |
| `facebook_page` | — | ปิดใช้งานตามนโยบาย — ไม่รับ/เก็บข้อความลูกค้า |
| `voice_note` | 60 | ถอดเสียงอาจผิด |

> 💡 ถ้าพี่บอกว่า **"อันนี้ถูก"** หลัง AI ตอบ — AI จะเพิ่มความมั่นใจให้ความรู้นั้น +10 อัตโนมัติ

---

## 🏍️ จูน ECU — ผู้ช่วยตอนนั่งหน้าจอ

**ปัญหาที่แก้:** ตอนจูน ตอนนั่งหน้าจอ พี่เสียเวลาไปกับ 4 อย่างนี้
1. เปิดไฟล์ `.bin` แล้วไม่รู้ว่าเป็น ECU รุ่นไหน (ชื่อไฟล์เชื่อไม่ได้)
2. หาไม่เจอว่าแผนที่น้ำมัน/ไฟจุดอยู่ offset ไหน (ไล่ hex ทั้งคืน)
3. แก้ไปแล้วหลายรอบ จำไม่ได้ว่าไฟล์ล่าสุดแก้อะไรไปบ้าง
4. ไม่มีอะไรกันไว้ก่อนแฟลช — ผิดรุ่นทีเดียว ECU ตาย

`ecutune.py` ตอบทั้ง 4 ข้อ และ **ไม่เขียนทับไฟล์ ECU ของพี่เลย**

งานอ่านแหล่งข้อมูล HondaECU-1 แยกเก็บที่ [`research/honda_ecu_source_notes.md`](research/honda_ecu_source_notes.md). เป็นเพียงข้ออ้างจาก README ของ repository สาธารณะ ไม่ใช่การยืนยันกับ ECU จริง; ไม่มี installer, firmware หรือไฟล์ ECU ถูกดาวน์โหลด/รัน และไม่มีการทำ ECU operation.

### 1. ไฟล์นี้ ECU อะไร

```
พี่บอย ▸ /อีซียู a0303.bin
AI     ▸ 🔧 a0303.bin (bin)
            ขนาด: 393,216 ไบต์ — 384 KB (393,216) — ตระกูล edacg
            md5 : 2cad1885beb00c7fae1bee40abe373b7
            ECU-ID:
               PARFW @ 0x19dd
               xAzF  @ 0x1dfb
```

**ไม่เชื่อชื่อไฟล์** — ดูขนาด + alignment + hash + ECU-ID ในไฟล์แทน

### 2. แผนที่น้ำมัน/ไฟจุดอยู่ตรงไหน

```
พี่บอย ▸ /อีซียู หา a0303.bin
AI     ▸ 🗺️ เจอ 1 ตารางที่น่าจะเป็นแผนที่
            0x20000    16×16  คะแนน 98.5   ค่า 128-195
```

### 3. อ่านตารางเป็นตัวเลขจริง

```
พี่บอย ▸ /อีซียู ตาราง a0303.bin 0x20000 16x16
AI     ▸ 📊 ตาราง 16×16 @ 0x20000
            ต่ำสุด 128 · สูงสุด 195 · เฉลี่ย 161.5
            128.0  128.0  129.0  129.0  130.0 …
```

ส่งออก CSV เปิดใน Excel ได้:
```bash
python3 ecutune.py table a0303.bin --offset 0x20000 --csv fuel.csv
# มีตัวคูณก็ใส่ได้ เช่นไฟจุด: --factor 0.3515625 --offset-value -22.5
```

### 4. เปลี่ยนอะไรไปบ้าง (ใช้บ่อยที่สุด)

```
พี่บอย ▸ /อีซียู เทียบ stock.bin tuned.bin
AI     ▸ 🔍 ต่างกัน 64 ไบต์ / 1 ช่วง
            0x20060    64 ไบต์  989899999a9a9b → 9e9e9f9fa0a0a1  (ขึ้น)
            ทิศทาง: ขึ้น 1 ช่วง · ลง 0 ช่วง
```

ใช้เทียบไฟล์สองชุดได้ โดยไม่บันทึกชื่อไฟล์หรือข้อมูลเจ้าของไฟล์ลงประวัติ

### 5. ตรวจก่อนแฟลช (กัน ECU ตาย)

```
พี่บอย ▸ /อีซียู ตรวจ stock.bin tuned.bin
AI     ▸ 🛑 ห้ามแฟลชตอนนี้ครับพี่:
            - ขนาดไฟล์ไม่เท่ากัน (393,216 vs 300,000 ไบต์) — ไฟล์อาจเป็นคนละรุ่น
```

ดัก 4 อย่าง: ขนาดไม่เท่า · ECU-ID ไม่ตรง · ไฟล์ว่างเปล่า · ข้อมูลหายเกินครึ่ง

### 6. บันทึกผลต่างทางเทคนิค (ไม่เก็บชื่องาน/ลูกค้า/หมายเหตุ/path)

```
พี่บอย ▸ /อีซียู จด stock.bin tuned.bin
พี่บอย ▸ /อีซียู ประวัติ
```

ประวัติเก็บเฉพาะจำนวนไบต์/ช่วงและทิศทางใน `ecu_sessions.json` ที่เครื่องเท่านั้น
ไม่เก็บ firmware, ECU ID, hash, ชื่อไฟล์/path หรือข้อมูลลูกค้า และไม่ส่งขึ้น Supabase

---

### 🔑 .xdf — เลิกเดา ใช้คำจำกัดความจริง

`.xdf` คือไฟล์ที่บอกตรง ๆ ว่าตารางอยู่ offset ไหน ขนาดเท่าไร ตัวคูณเท่าไร
มีแล้วไม่ต้องเดาอะไรเลย

```
พี่บอย ▸ /อีซียู xdf ~/ecu/38770-K26-B02.xdf
AI     ▸ 📘 38770-K26-B02.xdf  (XDF v1.60)
            14 ตาราง · หมวด: Fuel, Ignition, TPS, Rev Limiter
            TPS Breakpoints        @0x4a     25×1
            RPM Breakpoints        @0x10     29×1
            TPS vs RPM             @0x626    29×25
            Ignition 1-6           @0xbd0    29×25
            Ignition N             @0xea5    29×25
            Rev Limiter, RPM Thre… @0xad74    1×2
```

อ่านค่าจริงจาก `.bin` ด้วยคำจำกัดความนั้น:

```
พี่บอย ▸ /อีซียู xdf ~/ecu/38770-K26-B02.xdf + ~/ecu/stock.bin
AI     ▸ RPM Breakpoints    @0x10  29×1     839.92..9800.02
         TPS Breakpoints    @0x4a  25×1       0.00..72.52
         Ignition 1-6       @0xbd0 29×25      4.64..68.94
```

**และตัวที่คุ้มที่สุด — `เทียบ` + `xdf`:**

```
พี่บอย ▸ /อีซียู เทียบ stock.bin tuned.bin --xdf 38770-K26-B02.xdf
AI     ▸ 🔍 ต่างกัน 150 ไบต์ / 1 ช่วง
            กระทบตาราง:
               Ignition 1-6  @0xbd0 29×25 (ขึ้น)     ← รู้เลยว่าแก้อะไร
            0xd92  150 ไบต์  e0e5e5e4d9d5d3 → e6ebebeadfdbd9  (ขึ้น)
```

เดิมพี่ต้องเดาว่าไบต์ที่เปลี่ยนอยู่ตารางไหน — ตอนนี้บอกตรง ๆ

#### ⚠️ .xdf 2 แบบ — ต่างกันมาก

| แบบ | ขึ้นต้นด้วย | อ่านได้? |
| :--- | :--- | :--- |
| XML (TunerPro 20) | `<!-- Written …` หรือ `<?xml` | ✅ ได้ครบ |
| ไบนารี (TunerPro RT ใหม่) | `05 22 97 00` | ❌ ไม่ได้ — บอกวิธีแก้ให้ |

**ถ้าเจอไบนารี:** เปิดใน TunerPro RT → `File → Save As` → เลือก XML แล้วเอาไฟล์ใหม่มาใส่

#### คลัง `sirisakboy/file` — ผลทดสอบจริง

| เรื่อง | ผล |
| :--- | :--- |
| ไฟล์ทั้งหมด | 405 ไฟล์ · 58 MB |
| `.bin` | 233 ไฟล์ (65 KB × 145, 48 KB × 69) |
| `.xdf` | 116 ไฟล์ → **XML 22 · ไบนารี 94** |
| XML ที่อ่านได้ | 22/22 (1,180 ตาราง) |
| อ่านค่าจริงจาก `.bin` | 18/22 ไฟล์ครบทุกตาราง |
| 4 ไฟล์ที่เหลือ | CBR1000RR/CBR500R — ไม่มี `.bin` ขนาดตรงในคลัง (ไม่ใช่บั๊ก) |

#### บั๊กที่เจอใน XDF ของจริง (และแก้แล้ว)

ทดสอบกับ `38770-K26-B02.xdf` + `38770-K26-B02_64kb-10500 RPM.bin`:

| เรื่อง | อ่านผิด (ก่อนแก้) | อ่านถูก (หลังแก้) |
| :--- | :--- | :--- |
| ลำดับไบต์ | big-endian | **little-endian** (`mmedlsbfirst`) |
| RPM breakpoints | 17019, 11606, 1200, 8794… | **840, 1100, 1200, …, 9800** |

RPM จริงของ MSX125i คือ 840→9800 ที่เรียงขึ้น — ยืนยันได้ว่าค่าที่อ่านถูก
ถ้าปล่อย big-endian ไว้ พี่จะเห็นตัวเลขที่ดูเหมือนใช้ได้แต่ผิดทั้งหมด

**ขนาดตาราง** ก็เคยอ่านผิด: ใช้ `indexcount` ของแกน x (ซึ่ง TunerPro ไม่ใส่ให้
ตาราง 2 มิติ) ทำให้ 29×25 กลายเป็น 1×29 → ตอนนี้ใช้ `mmedrowcount` เป็นหลัก

### 🧠 CPU อะไร — รู้ก่อนลงลึก

`.bin` ไม่มี header บอกว่าใช้ชิปอะไร แต่ถ้าจะแก้ checksum หรือหา routine
ที่คุม limiter ต้องรู้ก่อน เพราะเครื่องมือแต่ละตัวต้องใช้ CPU ให้ถูก

```
พี่บอย ▸ /อีซียู cpu ~/ecu/38770-K1M-T01.bin
AI     ▸ 🧠 CPU: Renesas M16C/60, M16C/Tiny, R8C
            ตระกูล: M16C/R8C · little-endian
            ความมั่นใจ: 94.0%
            เปิดใน Ghidra ด้วยภาษา: M16C/60:LE:16:default
            IDA processor: m16c60 / r8c
            พบใน: Keihin/Shindengen ECU (Honda, Yamaha, Kawasaki)

            ตัวเลือกอื่นที่ใกล้เคียง:
               hc12      4.2
               superh-be 1.7

            หลักฐานสำคัญ: call ตกที่จุดเริ่มฟังก์ชัน 316 ครั้ง
                          (ถ้าเป็น CPU อื่นคาดว่าแค่ 4.8)
```

**รู้จัก 34 ตระกูล** — M16C, R8C, V850, RH850, SuperH, H8, RL78, PowerPC,
TriCore, HCS12, C166, ARM, MIPS, m68k, AVR, MSP430, x86 และอื่น ๆ

#### หลักฐานที่ใช้ (ไม่ใช่การเดาจากชื่อไฟล์)

1. **Instruction pattern** — รูปแบบไบต์ของคำสั่งเครื่อง เช่น `7CF2` = `enter`
   ของ M16C (เจอ 40 ครั้งในไฟล์ตัวอย่าง)
2. **Call landing** — `jsr.w rel16` ต้องกระโดดไปตกที่จุดเริ่มฟังก์ชัน
   (หลักฐานนี้แข็งแรงที่สุด: 316 ครั้ง เทียบกับ 4.8 ที่คาดว่าสุ่มได้)
3. **Poisson surprise** — เจอบ่อยกว่าที่ควรแค่ไหน (ไม่ใช่แค่นับว่ามีหรือไม่มี
   เพราะ pattern สั้น ๆ ไปเจอในไฟล์ CPU อื่นได้ด้วยความบังเอิญ)

#### บั๊ก 4 ตัวที่เจอตอนพอร์ตมา Python

ทดสอบกับ 233 `.bin` จริงในคลัง `sirisakboy/file` เทียบกับ ground truth
ใน `docs/real-files.md` ของ ECU-ArchID:

| # | บั๊ก | อาการ | แก้เป็น |
| :-- | :--- | :--- | :--- |
| 1 | ไม่ตัด flash ว่าง | lambda สูงเกิน → Honda ทุกตัวได้ 5 คะแนน = "ไม่ทราบ" ทั้งที่ถูก | แบ่งบล็อก 256 B, บล็อกที่ไบต์เดียว ≥97% = flash ว่าง |
| 2 | นับ fill 0xFF ในบล็อก active | pattern ที่มี FF ขึ้นสูงเกิน กลบ pattern จริง | สร้าง active mask ตัดไบต์ fill ออกจากการนับ |
| 3 | กรอง `points > 0` ตอนนับ sources | `rts` มี weight 0 แต่เป็นหลักฐานสำคัญ → เหลือแหล่งเดียว → ถูกกดคะแนน | นับทุก pattern ที่ surprise ≥ 3 (ไม่สน points) |
| 4 | ตีความ foreign rate ผิดหน่วย | คูณ KB อีกชั้น → lambda พุ่ง 418 ทั้งที่เจอแค่ 216 | ใช้ Rate เป็นค่าคาดหวังทั้งไฟล์ตรง ๆ |

**ผลหลังแก้:** M16C 93–95% · H8 99% — ตรงกับต้นฉบับที่รายงาน 94–100%

#### ผลทดสอบกับคลังจริง 233 ไฟล์

| CPU | ไฟล์ | ความมั่นใจ |
| :--- | ---: | :--- |
| M16C / R8C | 219 | 93–95% |
| H8 | 12 | 99% |
| M32R | 2 | — |

ใช้เวลา ~1 วินาทีต่อไฟล์บนมือถือ (มี cache — ไม่คำนวณซ้ำ 34 รอบ)

#### เครดิต

ฐานข้อมูล `data/cpu_signatures.json` + `data/cpu_calibration.json`
มาจาก [ECU-ArchID](https://github.com/AlexDev-TH/ECU-ArchID) ของ **AlexDev-TH**
(MIT License, © 2026) — 237 pattern ที่ผ่านการถอดด้วย Ghidra/IDA มาแล้ว
ดู `data/NOTICE.md`

### ⚠️ ข้อจำกัดที่ต้องรู้ (อ่านก่อนใช้)

| ทำได้ | ทำไม่ได้ |
| :--- | :--- |
| อ่าน/หา/เทียบ/อ่านตาราง | ❌ **ไม่แฟลช ECU** — ต้องใช้เครื่องมือเดิมของพี่ |
| บอกขนาด+ECU-ID+hash | ❌ **ไม่คำนวณ checksum** — แต่ละรุ่นคนละอัลกอริทึม |
| เตือนก่อนแฟลช | ❌ ไม่แทน ECM Titanium/WinOLS |
| ทำงานออฟไลน์ | ❌ ไม่มี .xdf ก็เดาขนาดตาราง (บอกความมั่นใจให้) |

**เรื่อง checksum:** เครื่องมือนี้จะ **ไม่เดา** อัลกอริทึมให้ เพราะเดาผิด =
ECU ตาย ตอนนี้บอกได้แค่ว่า "ต้องยืนยันด้วยเครื่องมือรุ่นนั้น"

### ที่ต่างจากสกิล ECU เดิม (love-u/skills/MotorBoy-ECU)

ผมทดสอบสกิลเดิมกับไฟล์จริงก่อน แล้วเจอบั๊กที่จะทำให้ **จูนผิดที่**:

| เรื่อง | สกิลเดิม | ecutune |
| :--- | :--- | :--- |
| flash ว่าง 0xFF | นับเป็น fuel map (score 256 เต็ม) | ตัดทิ้ง เพราะ fill > 20% |
| ตารางจริงกลาง flash ว่าง | พลาด (หน้าต่าง 1 KB กลืน 0xFF) | เจอ (หาช่วงข้อมูลจริงก่อน) |
| ตารางขนาดเท่าไร | เดาสุ่มจากหน้าต่าง | ให้คะแนนทุกขนาด เลือกที่เนียนทั้ง 2 ทาง |
| ตรวจก่อนแฟลช | ไม่มี | มี 4 ข้อ |
| ไล่ hex หา diff | ไม่มี | มี + บอกทิศทางขึ้น/ลง |

> ทดสอบแล้ว: ตาราง 16×16 ที่ซ่อนใน flash 393 KB → เจอตรง offset เป๊ะ
> ส่วนสกิลเดิมรายงาน 5 แผนที่ที่ offset 0x0–0x40 (ซึ่งเป็น 0xFF ล้วน)

---

## 🔧 ซ่อมเว็บ/แอพ — งานอีกอย่างของพี่

RCMB ใช้เป็น **สมองส่วนตัว** ตอนพี่แก้เว็บ/แอพที่เครื่อง (ออฟไลน์ก็ได้)

### ดูภาพรวมโปรเจกต์

```
พี่บอย ▸ /โค้ด ~/projects/mshop
```

```
🗂️ โปรเจกต์: ~/projects/mshop
   ไฟล์ที่อ่านได้ : 280 ไฟล์ (5200 KB)
   ไฟล์ที่ข้าม     : 40 ไฟล์
   ชนิดไฟล์       : .ts 142, .tsx 61, .md 24, .json 18, .sql 13
   จุดเริ่มทำงาน   : server.ts
   ไฟล์ตั้งค่า      : package.json, wrangler.toml, tsconfig.json
```

### ค้นในโค้ด — "ฟังก์ชันนี้อยู่ไฟล์ไหน"

```
พี่บอย ▸ /โค้ด หา shopPriceList ใน ~/projects/mshop
```

```
🔍 เจอ "shopPriceList" 8 จุด (ค้น 287 ไฟล์)
   src/services/autoBillService.ts:24
      import { matchShopEntries, detectShopVehicle } from './shopPriceList';
   src/hooks/useInventory.ts:4
      import { shopPartsForSeed } from '../services/shopPriceList';
```

### หาปัญหาที่เจอบ่อย — `/โค้ด ตรวจ`

```
🔎 ตรวจโปรเจกต์
   🧹 log ที่อาจลืมลบ 33 จุด
      server.ts:1116
   📝 งานค้าง (TODO/FIXME) 5 จุด
   🔴 อาจมีคีย์ฝังในโค้ด 2 จุด (ควรดู!)
```

> ไม่ต้องติดตั้งอะไร — อ่านด้วย stdlib ล้วน และ **ไม่แก้ไฟล์ของพี่เลย** (อ่านอย่างเดียว)

### อ่านโค้ดเข้าเป็นความรู้ — `/คลัง อ่าน`

AI แตกโค้ดตาม **ฟังก์ชัน/คลาส** ไม่ใช่ทีละบรรทัด (ไฟล์ `.ts` 36 KB → 40 ชิ้น ไม่ใช่ 401 ชิ้น)

```
พี่บอย ▸ /คลัง อ่าน ~/projects/mshop/src/services
AI     ▸ ไฟล์ที่อ่าน : 25 ไฟล์ | ความรู้ที่ได้: 905 เรื่อง

พี่บอย ▸ /ถาม ฟังก์ชัน buildOfflineContext ทำอะไร
AI     ▸ 📌 ฟังก์ชัน buildOfflineContext — aiService.ts
         function buildOfflineContext(localContext, storeContext, ...)
```

| ชนิดไฟล์ | อ่านได้ |
| :--- | :--- |
| `.ts` `.tsx` `.js` `.jsx` `.py` | ✅ |
| `.json` `.toml` `.yaml` `.sql` | ✅ |
| `.html` `.css` `.md` | ✅ |
| `.kts` `.gradle` `.java` `.kt` `.xml` | ✅ |
| `node_modules` `dist` `.git` lockfile | ⏭️ ข้าม (ไม่เป็นประโยชน์) |

### จดเคสที่ซ่อมแล้ว — `/จด`

**นี่คือสิ่งที่ประหยัดเวลาที่สุด** เพราะไม่ต้องนึกย้อนหลังว่าครั้งก่อนแก้อะไร

```
พี่บอย ▸ /จด shop build fail -> ลืม commit lock file
AI     ▸ 📓 จดแล้วครับพี่ (1 เคส)
         อาการ: shop build fail
         ที่แก้: ลืม commit lock file
```

อีก 3 เดือนเจอปัญหาเดิม:

```
พี่บอย ▸ /จด เคย build fail
AI     ▸ 🔧 เคสที่เคยซ่อมใกล้เคียง "build fail" (1 รายการ)
         [shop] build fail
            → ลืม commit lock file
            (3 เดือนที่แล้ว)
```

รูปแบบการจด (ยืดหยุ่น):

```
/จด [โปรเจกต์] [อาการ] -> [สาเหตุ/ที่แก้]
/จด shop build fail -> ลืม commit lock file
/จด เว็บร้าน กดบันทึกบิลแล้วค้าง -> localStorage เต็ม ล้างแล้วหาย
```

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/จด [อาการ] -> [ที่แก้]` | จดเคสใหม่ 1 บรรทัด |
| `/จด เคย [คำ]` | ค้นเคสที่เคยซ่อม |
| `/จด ทั้งหมด` | ดูเคสทั้งหมด |

---

## 🏛️ สร้างฐานข้อมูล — อ่านไฟล์ที่มีอยู่ทั้งหมด

ช่วงนี้ยังอยู่ระหว่างพัฒนา ยังไม่มีส่วนไหนให้ลูกค้าใช้ — งานหลักคือ **สะสมข้อมูล** ให้มากและถูกต้อง

```bash
พี่บอย ▸ /คลัง สำรวจ ~/notes
พี่บอย ▸ /คลัง อ่าน ~/notes
```

**`/คลัง สำรวจ`** — ดูว่ามีไฟล์อะไร อะไรอ่านได้ทันที อะไรต้องแปลงก่อน (ยังไม่อ่าน)

```
🔍 สำรวจโฟลเดอร์: /home/pboy/notes
   ✅ อ่านได้ทันที : 12 ไฟล์ (340 KB)
      • งานซ่อม.md (12 KB)
      • ราคาอะไหล่.csv (3 KB)
   🔄 ต้องแปลงก่อน : 2 ไฟล์
      • คู่มือ.pdf → PDF — แปลงเป็น .txt ก่อน (pkg install poppler)
      • อะไหล่.jpg → รูปภาพ — ยังอ่านข้อความในรูปไม่ได้ (ต้องต่อ OCR ก่อน)
   อ่านทั้งหมด:  /คลัง อ่าน /home/pboy/notes
```

**`/คลัง อ่าน`** — อ่านทุกไฟล์ในโฟลเดอร์ รวมโฟลเดอร์ย่อย

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/คลัง` | สรุปว่าฐานข้อมูลโตแค่ไหน |
| `/คลัง สำรวจ [โฟลเดอร์]` | ดูว่ามีไฟล์อะไรบ้าง (ยังไม่อ่าน) |
| `/คลัง อ่าน [โฟลเดอร์]` | อ่านทั้งโฟลเดอร์เข้าเป็นความรู้ |
| `/คลัง อ่าน [โฟลเดอร์] ทับ` | อ่านซ้ำทั้งหมด (แม้ไฟล์ไม่เปลี่ยน) |
| `/คลัง ไฟล์` | รายชื่อไฟล์ที่อ่านแล้ว |
| `/คลัง ตรวจ` | รายการที่ควรตรวจ (ความมั่นใจต่ำ) |

### ไฟล์ที่อ่านได้

| ชนิด | สถานะ |
| :--- | :--- |
| `.txt` `.md` `.text` `.log` | ✅ อ่านได้ |
| `.csv` `.tsv` | ✅ อ่านได้ (แตกเป็นทีละแถว เช่น ไฟล์ราคา) |
| `.pdf` | 🔄 แปลงเป็น `.txt` ก่อน |
| `.docx` `.xlsx` | 🔄 Save As เป็น `.txt` / `.csv` |
| รูป `.jpg` `.png` | 🔄 ต้องต่อ OCR ก่อน (ยังไม่ได้ทำ) |
| เสียง `.wav` `.mp3` `.m4a` `.aac` `.flac` `.ogg` `.opus` `.webm` | ✅ ถอดในเครื่องด้วย `/เสียง` เมื่อมี whisper.cpp + model |

### อ่านซ้ำไม่ทำซ้ำ — ด้วยทะเบียนไฟล์

`/คลัง อ่าน` เก็บ **sha256** ของทุกไฟล์ที่อ่านแล้วไว้ใน `memory/corpus_manifest.json`

```
พี่บอย ▸ /คลัง อ่าน ~/notes          ← ครั้งแรก
AI     ▸ ไฟล์ที่อ่าน : 12 ไฟล์ | ความรู้ที่ได้: 48 เรื่อง

พี่บอย ▸ /คลัง อ่าน ~/notes          ← รันอีกครั้ง
AI     ▸ ไฟล์ที่อ่าน : 0 ไฟล์ | ข้าม (ไม่เปลี่ยน): 12 ไฟล์
```

แก้ไฟล์ไหน → อ่านใหม่แค่ไฟล์นั้น ไม่ต้องรอทั้งหมด (สำคัญมากตอนมีไฟล์เป็นร้อย)

### ไฟล์ราคา/ตาราง (CSV)

อ่านได้ทั้งแบบมีหัวตารางและไม่มี:

```csv
รายการ,ราคา          →  เปลี่ยนยาง  = ราคา: 350
เปลี่ยนยาง,350          ปะยาง      = ราคา: 80
ปะยาง,80
```

```csv
อะไหล่,ราคา,สต็อก    →  หัวเทียน NGK = ราคา: 120 | สต็อก: 15
หัวเทียน NGK,120,15
```

---

## 📚 สอน AI จากไฟล์ (วิธีที่เร็วที่สุด)

เขียนโน้ตงานซ่อมเป็นไฟล์ `.md` หรือ `.txt` แล้วให้ AI อ่านทีเดียวทั้งไฟล์:

```bash
./ai.sh
พี่บอย ▸ /เรียนรู้จากไฟล์ examples/ความรู้ช่างเบื้องต้น.md
AI     ▸ เรียนรู้จากไฟล์ "ความรู้ช่างเบื้องต้น.md" เรียบร้อยครับพี่ 📚
         ได้ความรู้ใหม่ 5 เรื่อง
         • วิธีเปลี่ยนน้ำมันเครื่องมอเตอร์ไซค์
         • วิธีตั้งศูนย์ล้อ
         • วิธีตั้งความตึงโซ่
         ...
```

AI อ่านได้ 4 รูปแบบอัตโนมัติ:

```markdown
# 1) หัวข้อ Markdown
เนื้อหาอยู่ใต้นี้

ถาม: 2) คำถาม-คำตอบ
ตอบ: คำตอบ

3) หัวข้อ = คำอธิบาย       ← บรรทัดเดียวจบ

4) ย่อหน้าธรรมดา
บรรทัดแรกเป็นหัวข้อ ที่เหลือเป็นเนื้อหา
```

ไฟล์ตัวอย่างพร้อมใช้: **`examples/ความรู้ช่างเบื้องต้น.md`** (ลองอ่านได้เลย)

---

## 🧰 Offline System Support — ตรวจ/วิเคราะห์/ซ่อมแบบมี preview

เครื่องมืออยู่ใน `offline_support.py` และทำงานจาก Python/runtime metadata, ไฟล์ OS ที่อ่านได้ และ cache directory ในเครื่องเท่านั้น — **RCMB ไม่เรียก network, shell, package manager หรือ installer และไม่เปลี่ยนระบบให้เอง**. คู่มือฝังในโปรแกรมจึงเปิดได้แม้ offline:

```text
/offline check
/offline manual termux       # หรือ debian, ubuntu, linux, windows, cmd, powershell
/offline manual python       # หรือ pip, apt, pkg, npm, choco, winget
/offline diagnose ENOTCACHED
/offline repair "dpkg was interrupted"
/offline install pip requests
/offline install npm lodash
/offline review ./my-project
/offline think
/offline think start 4 "ตรวจสมมติฐานเรื่อง cache"
/offline think hypothesis มี cache local ที่ทำให้ผลต่างกัน
/offline think verify ทดสอบซ้ำด้วย fixture แบบไม่แตะข้อมูลจริง
/offline think final ผลเกิดจาก cache local ตามการตรวจข้างต้น
```

### Sequential Thinking และ MCP สำหรับ offline agent

หากต้องการให้ **AI Again ทั้ง session ออฟไลน์จริง** ให้เริ่มจาก `ai_again/` ด้วย `python main.py --offline`. โหมดนี้ข้าม session-startup hook (รวม Dropbox snapshot sync และงานจัดการ translation logs/cache), ไม่โหลด OSIRIS จากภายนอก, ปิด web/public providers และบล็อกคำสั่ง network เช่น `/news`, `/wiki`, `/translate`, `/cloud`, `/ai-tools`, `/draw`, `/music`, `/พูด`, `/tts`, `/webscan`, `/shell` และ `/session-start`; local commands เช่น `/offline check`, `/offline think` และ `/offline review` ยังใช้ได้. คำสั่งนี้ไม่เปลี่ยนค่าเริ่มต้นของ session ปกติ.

`/offline think` เปิดลำดับคิดในหน่วยความจำของ `App` ปัจจุบันเท่านั้น; เริ่มใหม่ด้วย `start`/`reset`, ปรับประมาณการด้วย `estimate`, เพิ่ม `step`, `hypothesis`, `verify`, แก้ thought เดิมด้วย `revise <หมายเลข> <ข้อความ>`, หรือแตกแขนงด้วย `branch <จากหมายเลข> <branch-id> <ข้อความ>`. `more`/`pause` บันทึกสัญญาณ `needsMoreThoughts` และ `nextThoughtNeeded`. การส่ง `final` ถูกปิดกั้นจนมี hypothesis ที่ยัง active และ verification ที่ตามหลัง hypothesis ล่าสุด; final answer รับได้ครั้งเดียวต่อ sequence. `status` แสดง notes ใน session ปัจจุบัน และ `start`/`reset` ล้างลำดับเดิม. เนื้อหา thought เป็นข้อมูลที่ผู้ใช้หรือ offline agent ป้อน — เครื่องมือนี้เป็น state manager ไม่ได้เรียก LLM หรือสร้างเหตุผลแทน agent.

MCP-capable offline agent เรียก local server ผ่าน stdio ได้โดยตรงจากโฟลเดอร์ `ai_again/`:

```bash
python sequential_thinking.py
```

ตัวอย่างรูปแบบการตั้งค่า MCP client (ปรับ `python` และ path ให้ตรงเครื่อง):

```json
{
  "mcpServers": {
    "ai-again-sequential-thinking": {
      "command": "python",
      "args": ["/absolute/path/to/sirisakboy/ai_again/sequential_thinking.py"]
    }
  }
}
```

Server มี tool `sequentialthinking` ที่รับ `thought`, `thoughtNumber`, `totalThoughts`, `nextThoughtNeeded` และ optional `isRevision`, `revisesThought`, `branchFromThought`, `branchId`, `needsMoreThoughts`, `thoughtType` (`thought|hypothesis|verification|final`) และ `verifiesThought`. จำนวน `totalThoughts` เป็นค่าประมาณและปรับได้ในแต่ละ call; ถ้าทำเกินค่าที่ประมาณ ระบบขยายให้ไม่น้อยกว่าหมายเลขปัจจุบัน. แต่ละ MCP process เก็บได้หนึ่ง sequence; restart process เพื่อเริ่ม sequence ใหม่. ไม่มี third-party dependency, network listener, network request, file persistence หรือการเขียน thought ลง RCMB memory.

`review` เดิน source/config ที่รองรับในโฟลเดอร์ที่ระบุ (ไม่ระบุ = current directory), ตัด dependencies/build/cache/private `memory/` ออก และมีเพดานไฟล์/ขนาดเพื่อไม่ให้ค้าง. ตรวจ Python/JSON syntax ด้วย parser ในเครื่อง และให้ตำแหน่งพร้อมแนวทางสำหรับ pattern ที่พบบ่อย เช่น `shell=True`, dynamic `eval`, mutable defaults, error ที่ถูกกลืน และ `innerHTML`; report ไม่แสดงค่า credential ที่อาจพบ. มีคำแนะนำต่อเรื่อง tests, CI, lint/type-check, lockfile และ docs. ผลเป็น heuristic ไม่ใช่ semantic review/bug-free guarantee; ไม่รัน build/tests, shell, network หรือแก้ source. ใช้ report เป็น patch plan แล้วตรวจ diff และทดสอบเองก่อนรับ fix.

- `check` แสดง OS/shell/Python, executable ของ package managers ที่พบ, พื้นที่ว่าง และจำนวน cache entries ระดับบนแบบมีขีดจำกัด; **ไม่ได้อ่าน/ตรวจลายเซ็นไฟล์แพ็กเกจ**.
- `diagnose` จับคู่ error ที่พบบ่อยกับแนวทาง offline; `repair` สร้าง preview เฉพาะเคสที่รู้จัก เช่น dpkg ค้างหรือ Python PEP 668. คำสั่งซ่อมบางอย่างเปลี่ยนระบบ/รัน package maintainer scripts จึงให้ตรวจผลกระทบและยืนยันเอง; ถ้าต้อง offline อย่างเคร่งครัด ผู้ใช้ต้องตัด network เองก่อนรัน.
- `install` รองรับ `apt`, Termux `pkg`, `pip`, `npm`, Chocolatey `choco` และ `winget`. apt/pkg ใช้ `--no-download` และยังแสดง prompt; pip ใช้ `--isolated --no-index` กับ wheelhouse `memory/offline_support/wheels`; npm ใช้ cache-only `--offline --ignore-scripts` ใน path แยก; choco จำกัด `--source` เป็น local feed `memory/offline_support/choco` และไม่ใส่ `--yes`.
- winget ไม่ได้สร้าง `winget install` เพราะ source อาจออนไลน์; คู่มือบอกวิธีใช้ local MSIX/MSI หลังตรวจผู้ผลิต/ลายเซ็น. ต้องมี package/dependencies ครบใน cache/feed; ถ้าขาด เครื่องมือจะไม่แก้ด้วยการดาวน์โหลด.
- คำสั่งที่แสดงเป็นข้อความให้ตรวจ/คัดลอกและยืนยันเองเท่านั้น. `--ignore-scripts` ลดการรัน hook ตอนติดตั้ง npm แต่ไม่ได้ sandbox package; Chocolatey scripts, dpkg maintainer scripts และ metadata ของแพ็กเกจอาจมี side effects. หากต้อง offline แบบเคร่งครัด ให้ตัด network ด้วย OS ก่อนรันคำสั่งใด ๆ; RCMB ไม่รับประกันพฤติกรรมของ package ที่ผู้ใช้เลือกเอง. อย่ารัน package ที่ไม่เชื่อถือ, ลบ lock, ปิด checksum/signature หรือยกสิทธิ์ admin แบบเดาสุ่ม.
- การวิเคราะห์เป็น rule-based ไม่ใช่การสแกน/ซ่อมครบทุก OS; ก่อนแชร์ error ให้ลบ token, key, URL ภายใน, username และ path ส่วนตัว.

## 🛡️ Safe Shell — ปลอดภัยแค่ไหน

AI รันคำสั่ง shell ได้ แต่ **อนุญาตเฉพาะที่อยู่ในรายการ** (whitelist):

```
✅ อนุญาต: ls, pwd, whoami, date, cat, echo, head, tail, wc, ping,
           uname, df, free, ps -eo pid,comm, git/gh เฉพาะคำสั่งอ่าน

❌ บล็อก: curl และคำสั่ง/รูปแบบเขียนหรือทำลายระบบ เช่น rm, sudo, dd, git push/commit,
          gh pr merge/repo delete, การเขียนทับ /dev/…, fork bomb, ; | &&,
          path executable ที่เลียนแบบคำสั่ง, .git/config, memory/settings.local และไฟล์คีย์
```

`rm -rf /` ยังถูกบล็อกเสมอ — `/` ไม่ใช่ไฟล์ชั่วคราวของ RCMB. ถ้าต้องการเก็บกวาดไฟล์ที่โปรแกรมสร้างเอง ใช้ `/cleanup` ดูรายการก่อน แล้ว `/cleanup ยืนยัน`:

- ลบได้เฉพาะชื่อไฟล์ `.tmp` ที่โมดูล RCMB ใช้จริง, `.osiris-*.tmp` ในโฟลเดอร์ cache ที่กำหนด และ `.pyc` ใน `ai_again/__pycache__/`.
- ต้องเป็นไฟล์ปกติ ไม่ตาม symlink, ไม่ลบโฟลเดอร์, และต้องเก่ากว่า 1 ชั่วโมง; ตอนเริ่มโปรแกรมล้างเฉพาะไฟล์ที่เก่ากว่า 24 ชั่วโมง.
- ไม่แตะความรู้, skills, chat memory, OSIRIS cache, `.bak` หรือ `.broken-*` (ไฟล์หลักฐานกู้คืน).

### 🤖 Auto Shell — รับเป้าหมาย วางแผน ลงมือ และรายงาน

ใช้ `/shell auto [เป้าหมาย]` หรือ `/run [เป้าหมาย]`; คำขอภาษาคนที่เข้าแผน read-only ที่รู้จักก็ส่งตรงผ่าน `/shell [เป้าหมาย]` ได้ ระบบจะเริ่มทำทันทีเมื่อ rule-based planner ให้ความมั่นใจอย่างน้อย 85% — ไม่ถามยืนยันซ้ำ. ตัวอย่าง:

```text
/shell auto ตรวจสถานะ repo
/shell auto สำรวจโปรเจกต์
/shell auto ทดสอบระบบ
/shell auto วัดทรัพยากรเครื่อง
/shell auto ทดสอบเสถียรภาพและทรัพยากร
/shell metrics
```

- Planner สร้างได้เฉพาะแผนตายตัว เช่น `git status`, ภาพรวม repo, self-test ของ AI Again และการทดสอบซ้ำ `pwd`/`git --version`; **ไม่เอาข้อความเป้าหมายไปต่อเป็น shell command, path หรือ URL**. self-test รันใน process แยกด้วย entry point ที่กำหนด, ไม่ใช้เครือข่าย และมีเวลาสูงสุด 45 วินาที
- แต่ละงานมีงบสูงสุด 45 วินาที, ไม่เกิน 8 ขั้น, shell step ไม่เกิน 8 วินาที (และยังใช้ output/resource limits เดิม). ถ้าขั้นใดล้มเหลวหรือหมดเวลา จะหยุดตรงนั้น รายงานเหตุผลและไม่ลองซ้ำเองแบบวนไม่จบ
- งานที่ไม่รู้จักจะไม่รันและขอเป้าหมายที่ชัดเจนเพียงครั้งเดียว; งานแก้ไข/ลบ/ติดตั้ง/ส่งข้อมูลถูกบล็อกใน Auto Shell. ใช้ workflow เฉพาะ เช่น `/cleanup` ที่ยังมี preview/การยืนยัน แทนการขยายสิทธิ์ shell ทั่วไป
- ทุกงานรายงาน confidence, แผน/จำนวนขั้น, เวลา, CPU โดยประมาณ, จำนวน output bytes ที่อ่านได้ก่อนถึงขีดจำกัด/หยุด process และ resource ที่ระบบเปิดเผยได้ (RSS, RAM ว่าง, load, disk ว่าง). stability benchmark คำนวณความคงที่ของผลซ้ำ; `/shell metrics` แสดงอัตราสำเร็จและค่าเฉลี่ยย้อนหลัง
- CPU/OS metrics เป็น best-effort; RSS ที่รายงานเป็น high-water mark ของ process/child ไม่ใช่ RAM เพิ่มเฉพาะงานแบบละเอียด. ประวัติ `memory/shell_task_history.json` เก็บเฉพาะรหัสงาน/สถานะ/metrics, ไม่เก็บเป้าหมาย arguments หรือ output, ตั้ง owner-only เมื่อรองรับ และถูก ignore ใน Git

**7 ชั้นป้องกัน:**

1. Whitelist ชื่อคำสั่ง; resolve executable จาก trusted system PATH ที่กำหนดไว้ ไม่เชื่อ PATH ของผู้เรียก; Git/GitHub จำกัด subcommand เป็น read-only
2. ห้ามอักขระเชื่อมคำสั่ง `; | & \` $ ( ) { } < > * ? [ ] ! ~`
3. แบนรูปแบบอันตรายและ path ลับ; ตรวจ target ของ symlink ในไฟล์ที่อ่านได้
4. ใช้ subprocess โดยไม่เปิด shell; Git ล้าง env overrides, ปิด fsmonitor/optional locks, neutralize clean/smudge/process filters ก่อน status/diff, ปิด external diff/textconv, ปิด GPG signature display, บังคับ pretty format เริ่มต้นที่ปลอดภัยและบล็อก custom signature formats, รวมถึงบล็อก `git blame --contents`, `git grep --file` และ Git help/man viewer ที่อาจอ่านไฟล์หรือเรียกคำสั่งภายนอก
5. จำกัด CPU / ขนาดไฟล์ / จำนวนโปรเซส ผ่าน `resource` เมื่อระบบรองรับ
6. จำกัดเวลา อ่าน output แบบ stream และ sanitize ANSI/bidi ก่อนแสดง
7. ประวัติ shell เก็บชื่อคำสั่ง แต่ไม่เก็บ arguments หรือ URL; เขียน atomic/owner-only และ ignore ใน Git; ไม่มี `curl` ใน whitelist

ลองได้เลย:

```
/shell ls -la
/shell rm -rf /
```
```
$ ls -la
total 240
drwxr-xr-x ...
```
```
🚫 บล็อกครับพี่: ตรวจพบรูปแบบอันตราย: rm -rf /
   ถ้าต้องการล้าง temp ที่ RCMB สร้าง ใช้ /cleanup ดูรายการ แล้ว /cleanup ยืนยันครับ
```

---

## 🧪 ทดสอบระบบ

```bash
npm test                              # Node terminal UI + JSONL bridge integration
python main.py --selftest
python -m unittest discover -s tests -q # รวม unit tests ของ JSONL bridge และ website scanner
```

Website scanner tests ใช้ resolver/tool fixtures และ loopback socketpair เท่านั้น; ไม่มี live scan หรือ request ไปเว็บไซต์จริง.

`--selftest` ตรวจ **558 ข้อ** ครอบคลุมทุกเส้นทาง (ใช้โฟลเดอร์ชั่วคราวและ mock สำหรับ RSS/OSIRIS/Wikipedia/Google Search/AI Horde/image/TTS/whisper/Motozmo/settings/Auto Shell/offline system/code review; model inventory ใช้ไฟล์ fixture ที่สร้างขึ้นชั่วคราว; ไม่เรียก provider, Node, ffmpeg, whisper, shell, package manager, build หรือ test runner จริง และไม่แตะข้อมูลจริง):

```
[1] ระบบไฟล์ JSON          [7] เรียนรู้จากไฟล์ (Ingest)
[2] การสอนความรู้           [7ข] ภาษาอีสาน (คลังสอนเอง)
[3] สกิล (Skills)           [8] Safe Shell (whitelist)
[8ข] Auto Shell: fixed plans, refusals, stability/resource metrics, CLI and self-test
[8ค] Offline support: local checks, manuals, diagnosis/repair/install previews and Sequential Thinking CLI
[4] Google Search / ไม่ถามสอนอัตโนมัติ      [9] ความจำแชท
[5] ค้นความจำ               [5ข] ฐานพื้นฐาน/วันเวลา/คำนวณ
[10] Export / โปรไฟล์ / สรุป
[11] การแสดงผล + ช่องทาง opt-in/local [11ข] ซิงค์คลาวด์ Supabase
[11ค] คลังข้อมูล + CSV      [11ง] อ่านโค้ด + เคสซ่อม   [11จ] จูน ECU   [11ฉ] อ่าน .xdf   [11ช] ตรวจ CPU
[6] แก้ไข/ลบความรู้         [12] บันทึกแล้วโหลดใหม่   [12ข] กู้ไฟล์เสีย
[13] ข่าว RSS: parse/filter/จัดหมวด/แคช/allowlist/คำสั่ง (mock, ไม่ออกเน็ต)
[14] OSIRIS MCP + map layers: brief cache/retry, public registry, route mocks/source isolation (mock)
[15] Wikipedia API: cache/TTL/privacy/offline/manual precedence (mock)
[16] Google JSON API: bounded page reads, SSRF/redirect/size guards, citations and persistence/manual precedence (mock)
[17] AI Horde public chat: no-key transport, opt-in/default-off, data disclosure, privacy/volatile guards, queue failure handling and no persistence (mock)
[18] Image/lyrics/TTS/voice: opt-in async image and text-to-speech, bounded MP3 storage, offline lyrics, local whisper.cpp/ffmpeg mocks, command/help/status wiring
[19] Motozmo MCP: local stdio, explicit opt-in, source citations, privacy and owner-precedence (mock; no Node/network)
[20] /ตั้งค่า: allowlisted local settings, hidden API-key prompts, validation, toggles, shell precedence and secret-free status
[21] Offline system support/code review: local checks, manuals, diagnosis/repair/install previews, static syntax/security hints, suggested fixes/roadmap and no-execution wiring
[22] AI Tools CLI: PublicAI model catalog parsing/transport guards; all network mocked
[23] Model inventory: fixture weights/images, bounded header checks, trigger metadata, Brain research routing/owner precedence and no persistence/network
```

Unittest suite ปัจจุบันมี **104 tests**; รวม MCP stdio handshake/tools/call, revision/branch/final gate, `--offline` startup guards, `/offline think` และ open-topic/pivot behavior โดยใช้ fixture ในเครื่องและไม่มี network:

```bash
cd ai_again
python -m unittest discover -s tests -q
```

---

## ☁️ ซิงค์ขึ้น Supabase (คลาวด์) — ทางเลือก ไม่บังคับ

มือถือคือต้นทางเสมอ — **เน็ตหลุด AI ก็ยังเรียนรู้ได้ปกติ** ซิงค์เป็นแค่การสำรอง+กระจายความรู้

### ตั้งค่าครั้งเดียว

สร้าง/เลือก project ที่ [Supabase Dashboard](https://supabase.com/dashboard/projects); ดูวิธีหา key ที่ [Supabase API keys guide](https://supabase.com/docs/guides/api/api-keys). ใช้ **publishable key** เท่านั้น ไม่ใช้ `service_role`/secret key; ตรวจ RLS และ SQL policy ก่อนซิงค์. Project URL และ publishable key ตั้งผ่าน `/ตั้งค่า ตั้ง supabase-url` และ `/ตั้งค่า ตั้ง supabase-key`; `/คลาวด์ ตั้งค่า` สร้าง device token แบบสุ่มและแสดง SQL สำหรับลงทะเบียนเครื่อง — เก็บ token เป็นความลับและห้ามส่งในแชต. ค่าที่ตั้งผ่าน Settings เก็บ local-only, permission จำกัดตามระบบ แต่ไม่ได้เข้ารหัส.

```bash
export AI_AGAIN_SUPABASE_URL="https://whomuaclbjixxnttpdbs.supabase.co"
export AI_AGAIN_SUPABASE_KEY="<publishable key>"
export AI_AGAIN_DEVICE_ID="pboy-termux"
export AI_AGAIN_DEVICE_TOKEN="<token ที่สุ่มให้>"
```

สร้าง token + ดูคำสั่ง SQL สำหรับเพิ่มเครื่อง (พิมพ์ใน RCMB):

```
/คลาวด์ ตั้งค่า
```

### ใช้งาน

| คำสั่ง | ทำอะไร |
| :--- | :--- |
| `/คลาวด์` | สถานะการตั้งค่า + คิวค้าง |
| `/คลาวด์ ส่ง` | อัปความรู้ขึ้นคลาวด์ |
| `/คลาวด์ รับ` | ดึงความรู้จากคลาวด์ลงเครื่อง |
| `/คลาวด์ ตรวจ` | ทดสอบเชื่อมต่อ + สถิติบนคลาวด์ |
| `/คลาวด์ คิว` | ดูรายการที่ยังซิงค์ไม่สำเร็จ |
| `/คลาวด์ รีไทร์` | ลองซิงค์คิวที่ค้างอีกครั้ง |

### ข้อมูลอยู่ที่ไหนใน Supabase

| ตาราง / view | เก็บอะไร |
| :--- | :--- |
| `ai_again_devices` | เครื่องที่อนุญาต (เก็บแค่ **sha256** ของ token ไม่เก็บตัว token) |
| `ai_again_knowledge` | ความรู้ที่พี่บอยสอน (ความมั่นใจ, revision, content_hash) |
| `ai_again_sync_runs` | ประวัติซิงค์ทุกครั้ง + ความพยายามที่ token ผิด |
| `ai_again_public_knowledge` | view สำหรับอนาคต — **ตอนนี้ล็อกอยู่** (`public_export_enabled = false`) |
| `ai_again_settings` | สวิตช์กลาง: `public_export_enabled` (ค่าเริ่มต้น = ปิด) |

> ⚠️ **แยกจาก Study Library โดยสิ้นเชิง** — ตาราง `study_*` ของ MotorBoy-Studio
> เป็นระบบ "อ่านเว็บ" คนละหน้าที่กับ RCMB ที่ "ฟังเจ้าของ"
> จึงไม่มีทางชนกันกับ worker/cron ของ Study Library

### หลักความปลอดภัย 8 ข้อ

1. **RLS เปิดทุกตาราง + ไม่มี policy** → anon/authenticated อ่านตารางตรง ๆ ไม่ได้เลย
2. เข้าถึงได้ทาง RPC ที่ตรวจ **device token** เท่านั้น
3. เก็บแค่ **sha256 ของ token** — ฐานข้อมูลรั่วก็ไม่หลุด token
4. **ไม่ทับกันเงียบ ๆ** — ถ้าแก้ทั้งสองทางที่ revision เดียวกัน จะรายงาน conflict กลับมาให้พี่ตัดสิน
5. **ห้ามลบจริง** — ลบ = tombstone (`deleted_at`) ย้อนดูได้เสมอ
6. **โควตาต่อวัน** กันการใช้งานผิดปกติ + `visibility` คุมว่าอะไรให้ลูกค้าเห็น
7. **ล็อกไว้ระหว่างพัฒนา** — `anon`/`authenticated` ไม่มีสิทธิ์อ่าน view หรือตารางเลย
   (`has_table_privilege` = false ทั้งหมด) ต้องสั่งเปิดอย่างตั้งใจจึงจะมีข้อมูลออกไป
8. RPC รับเฉพาะ HTTPS root URL และปฏิเสธ redirects เพื่อไม่ส่ง API key/device credentials ต่อไปยัง host อื่น

> 🔑 ใช้แค่ **publishable key** เท่านั้น — อย่าเอา `service_role` / `sb_secret_…`
> ไปวางในมือถือหรือในโค้ดเด็ดขาด

### เน็ตหลุดจะเกิดอะไรขึ้น

AI ไม่พังครับ — ความรู้ที่ยังซิงค์ไม่สำเร็จจะถูกเก็บใน `memory/sync_queue.json`
แล้วลองใหม่ให้อัตโนมัติเมื่อพี่สั่ง `/คลาวด์ รีไทร์`

```
พี่บอย ▸ /คลาวด์ ส่ง
AI     ▸ ⚠️ ซิงค์ไม่สำเร็จครับพี่: ต่อเน็ตไม่ได้ครับ
         ผมเก็บ 12 รายการไว้ในคิวแล้ว — ข้อมูลในเครื่องยังครบ
         ลองใหม่ทีหลังด้วย /คลาวด์ รีไทร์
```

---

## 💾 แบ็กอัปขึ้น GitHub

ข้อมูลเป็น JSON ธรรมดา push ได้เลย:

```bash
cd ai_again
git add memory/knowledge.json memory/skills.json memory/user.json
git commit -m "อัปเดตความรู้ RCMB"
git push
```

หรือสร้างไฟล์อ่านง่ายก่อนก็ได้:

```
/export
```
→ ได้ `memory/knowledge_backup.txt` เป็นข้อความล้วน เปิดอ่านในมือถือได้สบาย

> 🔒 ถ้าไม่อยากให้ข้อมูลส่วนตัวขึ้น GitHub — ใส่ `memory/` ใน `.gitignore`
> หรือเก็บข้อมูลนอกโฟลเดอร์โค้ด: `export AI_AGAIN_MEMORY=$HOME/ai_again_data`

---

## 🔧 โหมดใช้งานอื่น (สำหรับสคริปต์/เทส)

```bash
python main.py                          # เปิดแชทปกติ
python main.py --once "วิธีตั้งโซ่"      # ถามครั้งเดียวแล้วจบ
python main.py --teach "ราคาปะยาง=80 บาท"  # สอนแล้วจบ
python main.py --status                 # ดูสถิติแล้วจบ
python main.py --export                 # สำรองข้อมูลแล้วจบ
python main.py --selftest               # ทดสอบทั้งระบบ
python main.py --memory ~/ai_data       # ใช้โฟลเดอร์ข้อมูลอื่น
python main.py --help                   # ดูตัวเลือกทั้งหมด
```

---

## 🎨 สื่อและเสียงที่ใช้งานได้จริง

| ช่องทาง | สถานะ/ขอบเขต |
| :--- | :--- |
| แชทเทอร์มินัล + ไฟล์ `.txt` / `.md` | ✅ ใช้งานได้ |
| วาดรูป | ✅ AI Horde image API แบบ anonymous; ต้อง opt-in แยก และอาจรอคิวนาน |
| แต่งเพลง | ✅ สร้างเนื้อเพลงเต็ม offline; เปิด public AI แล้วจะให้ Horde ช่วยร่างได้ แต่ไม่สร้างทำนอง/เสียงร้อง |
| Text-to-Audio / พูด | ✅ อ่านข้อความเป็น MP3 ผ่าน Google Cloud TTS; opt-in แยกและใช้ API key เฉพาะ |
| เสียง | ✅ ถอดในเครื่องด้วย whisper.cpp + model; WAV ไม่ต้อง ffmpeg, รูปแบบบีบอัดต้องมี ffmpeg; ไม่ส่งไฟล์เสียงออกเน็ต |
| Facebook | ⛔ ปิดโดยตั้งใจ — ไม่รับข้อความลูกค้าเข้าคลังของเจ้าของ |

### วาดรูปผ่าน AI Horde (ไม่ใช้ user API key)

ก่อน opt-in อ่าน [AI Horde privacy policy](https://aihorde.net/privacy) และ [API docs](https://github.com/Haidra-Org/AI-Horde/blob/main/README_integration.md). Anonymous image requests ใช้ค่า public `0000000000` (โปรแกรมใส่ให้เอง ไม่ต้องส่ง key ของพี่); ภาพอาจอยู่ในคิวชุมชนและลิงก์ผลลัพธ์เป็นของบริการภายนอก. API ระบุว่า anonymous generations จะถูกแชร์กับ LAION เพื่อปรับปรุงชุดข้อมูล จึง **ห้ามใช้ prompt ส่วนตัว/ลูกค้า/ข้อมูลลับ**. AI Horde privacy policy ยังไม่ยืนยัน retention สำหรับทุกกรณีของ text/chat/image prompt จึงปิดภาพเป็นค่าเริ่มต้น

```bash
# เปิดภาพสาธารณะโดยสมัครใจ; ค่าเริ่มต้นปิด
export AI_AGAIN_PUBLIC_IMAGE=1
# ปิด
export AI_AGAIN_PUBLIC_IMAGE=0
```

คำสั่ง `/วาดรูป [คำอธิบาย]` ส่ง prompt ปัจจุบันอย่างเดียว; สร้าง SFW 512×512 หนึ่งภาพ, เปิด NSFW filtering และจำกัดช่วง polling ที่ 3 นาที (บวกเวลาส่งคำขอ/ยกเลิกสั้น ๆ). เมื่อได้ผล จะแสดง URL ภาพหรือ path ในเครื่องถ้า API ส่งข้อมูลภาพ inline. ไม่เก็บ prompt/ภาพลง `knowledge.json`. คำขอสร้างภาพออกจากเครื่องเฉพาะเมื่อ opt-in

### แต่งเพลงจริงในขอบเขตข้อความ

`/แต่งเพลง [หัวข้อ]` สร้างเนื้อเพลงเต็มพร้อมท่อน Verse/Chorus/Bridge/Outro ได้แม้ offline ด้วย template ในโปรแกรม. ถ้า `AI_AGAIN_PUBLIC_AI=1` ระบบอาจส่งเฉพาะ prompt เพลงสั้น ๆ ไป AI Horde เพื่อให้ช่วยร่าง; ไม่ส่งประวัติ/owner memory และไม่บันทึกเนื้อเพลงเข้าคลัง. ผลลัพธ์คือ **เนื้อร้อง ไม่ใช่ไฟล์เพลงหรือเสียงร้อง**

### Text-to-Audio: ให้เสียงคนอ่านข้อความเป็น MP3

`/พูด [ข้อความ]` หรือ `/tts [ข้อความ]` ส่งข้อความที่ระบุครั้งนั้นไป Google Cloud Text-to-Speech และบันทึก MP3 ไว้ใน `<memory directory>/generated_audio/` (ค่าเริ่มต้น `memory/generated_audio/`). ภาษาเลือกอัตโนมัติแบบเริ่มต้น: มีอักษรไทยใช้ `th-TH`; นอกนั้นใช้ `en-US`. คำสั่งนี้สร้างเสียงพูด ไม่ใช่เพลง/เสียงร้องตามทำนอง และแยกจาก `/เสียง <ไฟล์>` ซึ่งใช้ถอดเสียง local ด้วย whisper.cpp

ค่าเริ่มต้นปิด; ต้องเปิดเองด้วย `/ตั้งค่า เปิด google-tts` และตั้ง API key แยกแบบซ่อนด้วย `/ตั้งค่า ตั้ง google-tts-key`. ใช้ Google Cloud project ที่เปิด Text-to-Speech API และจำกัด API key ให้ใช้ TTS เท่านั้น; key นี้ไม่ใช่ Google Search, Translate หรือ Gemini key. ข้อความออกจากเครื่องไป Google เฉพาะเมื่อสั่ง `/พูด` หลัง opt-in; อย่าส่งข้อมูลลับและตรวจ billing/quota ก่อน เพราะบริการอาจคิดค่าใช้จ่าย. RCMB ไม่เก็บข้อความต้นฉบับแยก; MP3 เก็บ local ด้วย permission จำกัดบนระบบที่รองรับ และโฟลเดอร์ถูก ignore จาก Git. โหมด `--offline` ปิดคำสั่งนี้

ลิงก์ตั้งค่า: [เปิด Text-to-Speech API](https://console.cloud.google.com/apis/library/texttospeech.googleapis.com), [สร้าง/จำกัด API key](https://console.cloud.google.com/apis/credentials), [คู่มือ Cloud Text-to-Speech](https://cloud.google.com/text-to-speech/docs). คำสั่ง: `/พูด สวัสดีครับ` หรือ `/tts Hello there`.

### ถอดเสียงในเครื่องด้วย whisper.cpp

ดาวน์โหลด/คอมไพล์ [whisper.cpp](https://github.com/ggml-org/whisper.cpp) และไฟล์โมเดล GGML ด้วยตัวเอง (ไม่รวม binary/model ขนาดใหญ่ไว้ใน Git), แล้วตั้ง path:

```bash
export AI_AGAIN_WHISPER_BIN="$HOME/whisper.cpp/build/bin/whisper-cli"  # ละได้ถ้าอยู่ใน PATH
export AI_AGAIN_WHISPER_MODEL="$HOME/whisper.cpp/models/ggml-base.bin"
```

- `/เสียง "~/notes/งาน.m4a"` ถอดเสียง local แล้วแสดง transcript; ไม่บันทึกโดยอัตโนมัติ
- `/เสียง สอน "~/notes/งาน.wav"` ถอดแล้วบันทึก transcript เป็น `voice_note` ความมั่นใจ 60; ใช้เมื่ออ่านตรวจแล้วต้องการสอนจริง
- รองรับ WAV, MP3, M4A, AAC, FLAC, OGG, OPUS, WEBM ขนาดไม่เกิน 50 MiB; ไฟล์บีบอัดต้องมี `ffmpeg`. การถอดเสียงเกิดบนเครื่อง ไม่ส่งไฟล์เสียงไป AI Horde

Facebook ingestion ยังคงปิดอย่างชัดเจนเพราะเป็นข้อความลูกค้า ไม่ใช่ส่วนที่ควรเปิดให้เรียนรู้โดยไม่มี consent/workflow แยกต่างหาก

---

## 🌐 Website scan แบบจำกัด (ต้องมีสิทธิ์ในเว็บไซต์)

`/webscan <hostname>` ใช้ตรวจเฉพาะเว็บไซต์ที่เจ้าของแอปเป็นเจ้าของหรือได้รับอนุญาตจากเจ้าของเท่านั้น; ความรับผิดชอบในการขออนุญาตยังอยู่กับผู้ใช้. สแกนได้เฉพาะ HTTPS root ของ DNS hostname ที่ตรงกับ allowlist แบบ exact match (ไม่มี wildcard, IP literal, path/query หรือ port ที่กำหนดเอง). ค่าเริ่มต้นปิดและ `/offline` ปิดการเรียก scanner.

เปิดทีละขั้น:

```text
/ตั้งค่า เปิด webscan
/ตั้งค่า ตั้ง webscan-allowlist
# ใส่ hostname ที่ได้รับอนุญาตใน prompt ที่ซ่อนการพิมพ์ เช่น example.com,shop.example.com
/webscan example.com
```

หรือ export ค่าใน shell เอง (ตัวอย่างชื่อ/รูปแบบอยู่ใน `.env.example`; โปรแกรมไม่อ่าน `.env` ทั่วไปโดยตรง):

```bash
export AI_AGAIN_WEBSITE_SCAN=1
export AI_AGAIN_WEBSCAN_ALLOWLIST=example.com,shop.example.com
```

ต้องติดตั้ง `nmap`, `curl` และ `wget` ไว้ใน trusted system `PATH`. ขอบเขตตายตัว: Nmap ใช้ TCP connect (`-sT -T2 --max-rate 25`) กับ 100 common ports; ไม่มี UDP, scripts, OS detection หรือ vulnerability scan. HTTP checks ใช้ `curl` แบบ HEAD และ `wget --spider`; ไม่รับ arguments/flags อิสระ, ไม่ follow redirects และไม่ดาวน์โหลดหน้าเว็บตามปกติ. ก่อนเริ่ม โปรแกรมตรวจว่า DNS ทุกคำตอบเป็น public IP; Nmap ใช้ IP ที่ตรวจแล้ว, curl pin ด้วย `--resolve`, และ Wget ผ่าน loopback CONNECT proxy ที่เชื่อมต่อไปยัง IP เดียวกันพร้อมรักษา TLS hostname/certificate validation เพื่อป้องกัน DNS rebind. Timeout และ output มีเพดาน; scanner ไม่บันทึกประวัติหรือไฟล์ผลสแกน. การเปิดบริการ/พอร์ตไม่ได้ยืนยันว่ามีช่องโหว่.

---

## 📁 โครงสร้างโปรเจกต์

```
ai_again/
├── main.py          จุดเริ่มต้น + CLI + command router + hidden JSONL bridge
├── npm-cli/         Node terminal UI, Python subprocess bridge, tests
├── package.json     npm scripts/bin + optional Motozmo runtime
├── finance_news.py  อ่าน RSS ไทย/โลก, กรองคริปโต/คำค้นในเครื่อง, จัดหมวดข่าว
├── osiris.py        MCP briefs + 39-key public map layer registry; brief cache แยก 48 ชม.
├── brain.py         สมองกลาง — ความรู้ในเครื่องก่อน; AI Horde ก่อนเว็บเมื่อ opt-in; Wikipedia/Google ตามเงื่อนไข
├── wikipedia_research.py ค้น MediaWiki API แบบ no-key, filter + cache TTL แยก
├── google_search.py ค้น Google JSON API + อ่าน excerpt จากหน้า HTTPS แบบจำกัด + เก็บ citations
├── public_ai.py     anonymous AI Horde opt-in สำหรับวิเคราะห์ snippets หลังค้น; ส่ง follow-up context แบบจำกัดเมื่อเหมาะสม
├── public_search.py DuckDuckGo HTML → Bing RSS แบบไม่ใช้ API key; fallback เท่านั้นและไม่ดึงหน้าเว็บ
├── fundamentals.py  วันเวลาแบบ dynamic + คณิตศาสตร์และข้อเท็จจริงพื้นฐานที่คัดไว้
├── learner.py       เครื่องยนต์การเรียนรู้ (สอน/ค้น/แก้/ลบ/สถิติ)
├── isan.py          คลังภาษาอีสานแบบตรงตัว (เจ้าของสอนเอง, ไม่เดา)
├── ingester.py      เรียนรู้จากเจ้าของ/ไฟล์/transcript ที่สั่งสอน; ปิดข้อความลูกค้า
├── commands.py      Safe Shell (whitelist 7 ชั้น)
├── maintenance.py   ล้างเฉพาะ temp ที่ RCMB สร้าง (allowlist + อายุไฟล์)
├── storage.py       อ่าน/เขียน JSON ปลอดภัย (atomic + .bak + lock)
├── schema.py        โครงสร้างข้อมูล 4 ชั้น + normalize
├── config.py        ค่าตั้งต้น ตัวตนเจ้าของ ตัวช่วยเวลาไทย
├── future.py        AI lyrics, local whisper.cpp transcription, channel readiness; Facebook ปิด
├── text_to_audio.py Google Cloud TTS client; explicit opt-in, bounded MP3 decode/storage
├── website_scan.py  exact-host allowlist website scan; pinned IP, bounded TCP/HTTPS checks
├── public_image.py  optional AI Horde image client (anonymous, explicit opt-in)
├── model_inventory.py ตรวจ assets ในเครื่องแบบ read-only; ไม่โหลด model/checkpoint
├── research/        บันทึกผลค้น MotorBoy/RCMB และข้อจำกัดของหลักฐาน
├── supabase_sync.py ซิงค์ขึ้นคลาวด์ (stdlib, offline-first, มีคิวกันหาย)
├── corpus.py        สร้างฐานข้อมูล: สแกน/อ่านทั้งโฟลเดอร์/ทะเบียนไฟล์
├── codescan.py      อ่านโค้ด/ค้นในโค้ด/หาปัญหา/จดเคสซ่อม
├── ecutune.py       จูน ECU: หาแผนที่/อ่านตาราง/เทียบไฟล์/ตรวจก่อนแฟลช
├── xdf.py           อ่าน .xdf (คำจำกัดความตาราง TunerPro)
├── cpuid.py         ตรวจ CPU ของ firmware (34 ตระกูล)
├── data/            ฐานข้อมูล CPU (จาก ECU-ArchID, MIT)
├── selftest.py      ชุดทดสอบ 558 ข้อ (รวม RSS/OSIRIS/Wikipedia/Google/Horde/image/TTS/voice/offline review/model inventory ไม่ออกเน็ต)
├── ai.sh            ตัวเปิดใช้บน Termux
├── memory/          ข้อมูลจริง (JSON หลัก 4 ไฟล์ + คลังภาษาอีสานแยก)
│   ├── memory.json
│   ├── knowledge.json
│   ├── skills.json
│   ├── user.json
│   ├── public_knowledge.json (สร้างเมื่อใช้ Wikipedia; แยกและ ignore ใน Git)
│   ├── isan.json           (คำ/วลีอีสานที่เจ้าของสอน; ไม่ซิงค์อัตโนมัติ)
│   ├── sync_queue.json     (เกิดเมื่อซิงค์ไม่สำเร็จ)
│   ├── corpus_manifest.json (ทะเบียนไฟล์ที่อ่านแล้ว)
│   ├── fix_cases.json      (เคสที่ซ่อมแล้ว)
│   └── ecu_sessions.json   (ผลต่างเทคนิคในเครื่อง; ไม่เก็บชื่อ/path)
├── migrations/
│   └── 0011_ai_again_sync.sql   ตาราง+RPC บน Supabase
└── examples/
    └── ความรู้ช่างเบื้องต้น.md   ไฟล์ตัวอย่างสำหรับ /เรียนรู้จากไฟล์
```

---

## 🔐 กฎที่ RCMB ยึดถือ

1. **ไม่เดา** — ถ้าไม่พบคำตอบจากความรู้เดิม/แหล่งค้น จะบอกตรง ๆ โดยไม่ถามให้สอนอัตโนมัติ; เจ้าของยังใช้ `/สอน` เองได้
2. **ทุกคำตอบอ้างอิงได้** — บอกว่าสอนเมื่อไหร่ ใครสอน มั่นใจแค่ไหน
3. **ไม่ลบความรู้เอง** — ลบได้เฉพาะเมื่อพี่บอยสั่ง `/ลืม`
4. **ไม่ทับของเดิมเงียบ ๆ** — การแก้ต้องผ่าน `/ยืนยัน` ก่อน
5. **บันทึกอัตโนมัติ** — ออกจากโปรแกรมทีไร ข้อมูลลงดิสก์ทุกครั้ง
6. **ไฟล์เสียกู้ได้** — เขียนแบบ atomic + เก็บ `.bak` ไว้เสมอ

---

## ❓ ปัญหาที่เจอบ่อย

**Q: เปิดแล้วขึ้น `command not found: python3`**
```bash
pkg install python
```

**Q: ข้อมูลหาย / อยากเริ่มใหม่**
```bash
rm -rf memory/          # ล้างสมอง (สำรองก่อนนะ!)
./ai.sh                 # เปิดใหม่จะสร้างไฟล์ให้เอง
```

**Q: AI ตอบว่า "ไม่รู้" ทั้งที่เคยสอนแล้ว**
ลองค้นด้วยคำที่ใกล้เคียง: `/ถาม [คำสำคัญ]` หรือดูรายการหัวข้อ `/จำอะไรได้บ้าง`
ถ้าหัวข้อเขียนต่างกันมาก ให้ `/สอน` หัวข้อใหม่ให้ตรงกับคำถามของเจ้าของ

**Q: อยากย้ายข้อมูลไปเครื่องใหม่**
คัดลอกโฟลเดอร์ `memory/` ทั้งโฟลเดอร์ไปวางในเครื่องใหม่ — จบ

**Q: เปิดสองหน้าต่างพร้อมกันได้ไหม**
ได้ แต่จะมี lock กันเขียนชนกัน — แนะนำใช้หน้าต่างเดียวตอนแก้ข้อมูล

---

## 💬 คำคมของเจ้าของ

> "ไม่ได้เก่งกว่าใคร แต่ลงมือทำจริงทุกวัน"
> — พี่บอย, Motorboy Studio

---

**RCMB v2.0.0** · Python stdlib only · รันใน Termux Android · ข้อมูลเป็น JSON อ่านง่าย

⭐ ถ้าชอบโปรเจกต์นี้ ฝากกด Star ที่ [sirisakboy](https://github.com/sirisakboy) ด้วยครับ
