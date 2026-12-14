-- ================================================================
-- AI Again v2 — Supabase sync schema
-- ================================================================
-- เป้าหมาย: ให้ AI Again (Python/Termux บนมือถือ) เก็บความรู้ที่พี่บอย
-- สอนไว้ ขึ้น Supabase ถาวร และให้ mascot/agent ฝั่งเว็บอ่านไปตอบลูกค้าได้
--
-- หลักการออกแบบ (สำคัญ):
-- 1) แยก namespace `ai_again_*` โดยสิ้นเชิง — ไม่แตะ study_sources /
--    study_knowledge ของ Study Library (คนละหน้าที่: อันนั้นอ่านเว็บ,
--    อันนี้ฟังเจ้าของ) จึงไม่ชนกับ worker/cron ของ Study Library
-- 2) RLS เปิดทุกตาราง + ไม่มี policy ใด ๆ → anon/authenticated อ่านตาราง
--    ตรง ๆ ไม่ได้เลย ต้องผ่าน RPC ที่ตรวจ device token เท่านั้น
-- 3) ไม่เก็บ token ดิบในฐานข้อมูล — เก็บแค่ sha256 (ฐานข้อมูลรั่วก็ยังไม่หลุด)
-- 4) ห้ามลบเงียบ: ลบต้องผ่าน RPC ที่ระบุ item ชัดเจน และเก็บเป็น tombstone
--    (deleted_at) ไม่ใช่ DELETE จริง → ย้อนดูได้เสมอ
-- 5) กันข้อมูลทับกัน: ใช้ revision + content_hash ตรวจ conflict
-- 6) anon key ฝังในแอปได้ (เป็น public key อยู่แล้ว) แต่ device token คือ
--    ความลับจริง — สุ่ม 32 ไบต์, จำกัดจำนวนครั้งต่อวัน
--
-- ใช้กับโปรเจกต์: motorboy-agent-runtime (whomuaclbjixxnttpdbs, Singapore)
-- ต่อจาก migration 0010 ของ MotorBoy-Studio
-- ================================================================

-- ---------------------------------------------------------------
-- 1) อุปกรณ์ที่ได้รับอนุญาต (มือถือของพี่บอย ฯลฯ)
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.ai_again_devices (
  device_id        TEXT PRIMARY KEY
                   CHECK (char_length(device_id) BETWEEN 3 AND 64
                          AND device_id ~ '^[a-z0-9][a-z0-9_-]*$'),
  label            TEXT NOT NULL DEFAULT ''
                   CHECK (char_length(label) <= 120),
  token_sha256     TEXT NOT NULL
                   CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  active           BOOLEAN NOT NULL DEFAULT TRUE,
  daily_push_limit INTEGER NOT NULL DEFAULT 50
                   CHECK (daily_push_limit BETWEEN 1 AND 500),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_seen_at     TIMESTAMPTZ,
  revoked_at       TIMESTAMPTZ
);

COMMENT ON TABLE public.ai_again_devices IS
  'อุปกรณ์ที่อนุญาตให้ซิงค์ความรู้ AI Again (เก็บเฉพาะ sha256 ของ token)';

-- ---------------------------------------------------------------
-- 2) คลังความรู้ที่ซิงค์ขึ้นมา
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.ai_again_knowledge (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_key     TEXT NOT NULL DEFAULT 'motorboy'
                CHECK (char_length(owner_key) BETWEEN 1 AND 64),
  item_id       TEXT NOT NULL
                CHECK (char_length(item_id) BETWEEN 1 AND 64),
  topic         TEXT NOT NULL
                CHECK (char_length(topic) BETWEEN 1 AND 300),
  question      TEXT NOT NULL DEFAULT ''
                CHECK (char_length(question) <= 500),
  answer        TEXT NOT NULL
                CHECK (char_length(answer) BETWEEN 1 AND 8000),
  source        TEXT NOT NULL DEFAULT 'manual'
                CHECK (char_length(source) BETWEEN 1 AND 40),
  taught_by     TEXT NOT NULL DEFAULT ''
                CHECK (char_length(taught_by) <= 120),
  confidence    INTEGER NOT NULL DEFAULT 70
                CHECK (confidence BETWEEN 0 AND 100),
  tags          TEXT[] NOT NULL DEFAULT '{}'::text[],
  taught_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by    TEXT NOT NULL DEFAULT ''
                CHECK (char_length(updated_by) <= 64),
  revision      INTEGER NOT NULL DEFAULT 1
                CHECK (revision BETWEEN 1 AND 1000000),
  content_hash  TEXT NOT NULL
                CHECK (content_hash ~ '^[0-9a-f]{64}$'),
  visibility    TEXT NOT NULL DEFAULT 'private'
                CHECK (visibility IN ('private', 'public')),
  deleted_at    TIMESTAMPTZ,
  deleted_reason TEXT
                CHECK (deleted_reason IS NULL OR char_length(deleted_reason) <= 200),
  CONSTRAINT ai_again_knowledge_owner_item_key UNIQUE (owner_key, item_id)
);

CREATE INDEX IF NOT EXISTS idx_ai_again_knowledge_updated
  ON public.ai_again_knowledge (owner_key, updated_at DESC)
  WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_ai_again_knowledge_public
  ON public.ai_again_knowledge (updated_at DESC)
  WHERE deleted_at IS NULL AND visibility = 'public';

COMMENT ON TABLE public.ai_again_knowledge IS
  'ความรู้ที่พี่บอยสอน AI Again (ต้นทาง: knowledge.json บนมือถือ)';

-- ---------------------------------------------------------------
-- 3) ประวัติการซิงค์ (ตรวจย้อนหลัง + นับโควตาต่อวัน)
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.ai_again_sync_runs (
  id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  device_id   TEXT,
  device_name TEXT NOT NULL DEFAULT ''
              CHECK (char_length(device_name) <= 120),
  action      TEXT NOT NULL
              CHECK (action IN ('push', 'pull', 'delete', 'auth_failed')),
  status      TEXT NOT NULL
              CHECK (status IN ('succeeded', 'partial', 'failed')),
  pushed_count   INTEGER NOT NULL DEFAULT 0,
  conflict_count INTEGER NOT NULL DEFAULT 0,
  note        TEXT CHECK (note IS NULL OR char_length(note) <= 300),
  app_version TEXT NOT NULL DEFAULT ''
              CHECK (char_length(app_version) <= 40),
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ai_again_sync_runs_device_day
  ON public.ai_again_sync_runs (device_id, action, created_at DESC);

-- ---------------------------------------------------------------
-- 4) เปิด RLS ทุกตาราง + ไม่มี policy (ปิดประตูตรง)
-- ---------------------------------------------------------------
ALTER TABLE public.ai_again_devices    ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_again_knowledge  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_again_sync_runs  ENABLE ROW LEVEL SECURITY;

-- ถอนสิทธิ์ตารางออกจาก anon/authenticated ทั้งหมด
REVOKE ALL ON public.ai_again_devices, public.ai_again_knowledge,
              public.ai_again_sync_runs
  FROM anon, authenticated;
REVOKE ALL ON SEQUENCE public.ai_again_sync_runs_id_seq FROM anon, authenticated;

-- service_role (ใช้จากฝั่งเซิร์ฟเวอร์/dashboard) ทำงานได้เต็ม
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.ai_again_devices, public.ai_again_knowledge, public.ai_again_sync_runs
  TO service_role;
GRANT USAGE, SELECT ON SEQUENCE public.ai_again_sync_runs_id_seq TO service_role;

-- ---------------------------------------------------------------
-- 5) ตัวช่วยภายใน: คำนวณ hash ของเนื้อหา
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_content_hash(p_topic TEXT, p_answer TEXT)
RETURNS TEXT
LANGUAGE sql
IMMUTABLE
SET search_path = ''
AS $function$
  SELECT encode(extensions.digest(p_topic || E'\n---\n' || p_answer, 'sha256'), 'hex');
$function$;

REVOKE ALL ON FUNCTION public.ai_again_content_hash(TEXT, TEXT) FROM PUBLIC;

-- ---------------------------------------------------------------
-- 6) ตรวจ device token (ใช้ร่วมกันทุก RPC)
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_authenticate(
  p_device_id TEXT,
  p_token     TEXT
)
RETURNS public.ai_again_devices
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
  v_device public.ai_again_devices;
  v_hash   TEXT;
BEGIN
  IF p_device_id IS NULL OR p_token IS NULL
     OR char_length(p_device_id) NOT BETWEEN 3 AND 64
     OR char_length(p_token) NOT BETWEEN 20 AND 200 THEN
    RAISE EXCEPTION 'ai_again_invalid_credentials';
  END IF;

  v_hash := encode(extensions.digest(p_token, 'sha256'), 'hex');

  SELECT * INTO v_device
  FROM public.ai_again_devices
  WHERE device_id = p_device_id
  FOR UPDATE;

  IF v_device.device_id IS NULL
     OR v_device.token_sha256 <> v_hash
     OR v_device.active IS NOT TRUE
     OR v_device.revoked_at IS NOT NULL THEN
    -- บันทึกความพยายามที่ล้มเหลว (ไม่เก็บ token ที่ส่งมา)
    INSERT INTO public.ai_again_sync_runs (device_id, action, status, note)
    VALUES (left(p_device_id, 64), 'auth_failed', 'failed', 'invalid_credentials');
    RAISE EXCEPTION 'ai_again_invalid_credentials';
  END IF;

  UPDATE public.ai_again_devices
  SET last_seen_at = now()
  WHERE device_id = v_device.device_id;

  RETURN v_device;
END;
$function$;

-- ---------------------------------------------------------------
-- 7) push — อัปความรู้ขึ้น (upsert ด้วย revision + ตรวจ conflict)
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_push_knowledge(
  p_device_id  TEXT,
  p_token      TEXT,
  p_items      JSONB,
  p_app_version TEXT DEFAULT ''
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
  v_device    public.ai_again_devices;
  v_item      JSONB;
  v_existing  public.ai_again_knowledge;
  v_hash      TEXT;
  v_rev       INTEGER;
  v_topic     TEXT;
  v_answer    TEXT;
  v_pushed    INTEGER := 0;
  v_conflicts INTEGER := 0;
  v_skipped   INTEGER := 0;
  v_conflict_list JSONB := '[]'::jsonb;
  v_today_count INTEGER;
BEGIN
  v_device := public.ai_again_authenticate(p_device_id, p_token);

  IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' THEN
    RAISE EXCEPTION 'ai_again_invalid_items';
  END IF;
  IF jsonb_array_length(p_items) > 500 THEN
    RAISE EXCEPTION 'ai_again_too_many_items';
  END IF;
  IF pg_column_size(p_items) > 4194304 THEN
    RAISE EXCEPTION 'ai_again_payload_too_large';
  END IF;

  -- โควตาต่อวัน กันการถูกใช้ผิดวัตถุ
  SELECT count(*) INTO v_today_count
  FROM public.ai_again_sync_runs
  WHERE device_id = v_device.device_id
    AND action = 'push'
    AND created_at > now() - interval '1 day';
  IF v_today_count >= v_device.daily_push_limit THEN
    RAISE EXCEPTION 'ai_again_daily_limit_reached';
  END IF;

  FOR v_item IN SELECT * FROM jsonb_array_elements(p_items)
  LOOP
    v_topic  := left(COALESCE(v_item->>'topic', ''), 300);
    v_answer := left(COALESCE(v_item->>'answer', ''), 8000);
    v_rev    := COALESCE((v_item->>'revision')::INTEGER, 1);

    IF char_length(v_topic) < 1 OR char_length(v_answer) < 1
       OR v_rev < 1 OR char_length(COALESCE(v_item->>'item_id', '')) < 1 THEN
      v_skipped := v_skipped + 1;
      CONTINUE;
    END IF;

    v_hash := public.ai_again_content_hash(v_topic, v_answer);

    SELECT * INTO v_existing
    FROM public.ai_again_knowledge
    WHERE owner_key = COALESCE(v_item->>'owner_key', 'motorboy')
      AND item_id = left(v_item->>'item_id', 64)
    FOR UPDATE;

    IF v_existing.id IS NULL THEN
      INSERT INTO public.ai_again_knowledge (
        owner_key, item_id, topic, question, answer, source, taught_by,
        confidence, tags, taught_at, updated_at, updated_by, revision,
        content_hash, visibility
      ) VALUES (
        COALESCE(v_item->>'owner_key', 'motorboy'),
        left(v_item->>'item_id', 64),
        v_topic,
        left(COALESCE(v_item->>'question', ''), 500),
        v_answer,
        left(COALESCE(v_item->>'source', 'manual'), 40),
        left(COALESCE(v_item->>'taught_by', ''), 120),
        LEAST(100, GREATEST(0, COALESCE((v_item->>'confidence')::INTEGER, 70))),
        COALESCE(
          ARRAY(SELECT jsonb_array_elements_text(v_item->'tags')),
          '{}'::text[]
        ),
        COALESCE((v_item->>'taught_at')::TIMESTAMPTZ, now()),
        now(),
        v_device.device_id,
        v_rev,
        v_hash,
        CASE WHEN v_item->>'visibility' = 'public' THEN 'public' ELSE 'private' END
      );
      v_pushed := v_pushed + 1;

    ELSIF v_rev > v_existing.revision THEN
      UPDATE public.ai_again_knowledge
      SET topic        = v_topic,
          question     = left(COALESCE(v_item->>'question', ''), 500),
          answer       = v_answer,
          source       = left(COALESCE(v_item->>'source', 'manual'), 40),
          taught_by    = left(COALESCE(v_item->>'taught_by', ''), 120),
          confidence   = LEAST(100, GREATEST(0, COALESCE((v_item->>'confidence')::INTEGER, 70))),
          tags         = COALESCE(ARRAY(SELECT jsonb_array_elements_text(v_item->'tags')), '{}'::text[]),
          revision     = v_rev,
          content_hash = v_hash,
          updated_at   = now(),
          updated_by   = v_device.device_id,
          visibility   = CASE WHEN v_item->>'visibility' = 'public' THEN 'public' ELSE 'private' END,
          deleted_at   = NULL,
          deleted_reason = NULL
      WHERE id = v_existing.id;
      v_pushed := v_pushed + 1;

    ELSIF v_rev = v_existing.revision AND v_existing.content_hash <> v_hash THEN
      -- แก้คนละทางในเลข revision เดียวกัน → ไม่ทับ ให้เจ้าของตัดสิน
      v_conflicts := v_conflicts + 1;
      v_conflict_list := v_conflict_list || jsonb_build_object(
        'item_id',     v_existing.item_id,
        'server_topic',  v_existing.topic,
        'server_answer', v_existing.answer,
        'server_revision', v_existing.revision,
        'server_updated_at', v_existing.updated_at,
        'client_topic',  v_topic,
        'client_answer', v_answer
      );

    ELSE
      -- ของเดิมใหม่กว่า หรือเนื้อหาเหมือนเดิม → ไม่ต้องทำอะไร
      v_skipped := v_skipped + 1;
    END IF;
  END LOOP;

  INSERT INTO public.ai_again_sync_runs (
    device_id, device_name, action, status, pushed_count, conflict_count, app_version, note
  ) VALUES (
    v_device.device_id, v_device.label, 'push',
    CASE WHEN v_conflicts > 0 THEN 'partial' ELSE 'succeeded' END,
    v_pushed, v_conflicts, left(COALESCE(p_app_version, ''), 40),
    format('skipped=%s', v_skipped)
  );

  RETURN jsonb_build_object(
    'ok', TRUE,
    'pushed', v_pushed,
    'conflicts', v_conflicts,
    'skipped', v_skipped,
    'conflict_details', v_conflict_list,
    'server_time', now()
  );
END;
$function$;

-- ---------------------------------------------------------------
-- 8) pull — ดึงความรู้ที่เปลี่ยนไปตั้งแต่เวลาหนึ่ง
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_pull_knowledge(
  p_device_id TEXT,
  p_token     TEXT,
  p_since     TIMESTAMPTZ DEFAULT NULL,
  p_limit     INTEGER DEFAULT 200
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
  v_device public.ai_again_devices;
  v_rows   JSONB;
BEGIN
  v_device := public.ai_again_authenticate(p_device_id, p_token);

  IF p_limit < 1 OR p_limit > 500 THEN
    RAISE EXCEPTION 'ai_again_invalid_limit';
  END IF;

  SELECT COALESCE(jsonb_agg(row_to_json(t)), '[]'::jsonb) INTO v_rows
  FROM (
    SELECT item_id, topic, question, answer, source, taught_by, confidence,
           tags, taught_at, updated_at, revision, visibility, deleted_at
    FROM public.ai_again_knowledge
    WHERE owner_key = 'motorboy'
      AND (p_since IS NULL OR updated_at > p_since)
    ORDER BY updated_at
    LIMIT p_limit
  ) t;

  INSERT INTO public.ai_again_sync_runs (
    device_id, device_name, action, status, note
  ) VALUES (
    v_device.device_id, v_device.label, 'pull', 'succeeded',
    format('since=%s', COALESCE(p_since::TEXT, 'all'))
  );

  RETURN jsonb_build_object(
    'ok', TRUE,
    'count', jsonb_array_length(v_rows),
    'items', v_rows,
    'server_time', now()
  );
END;
$function$;

-- ---------------------------------------------------------------
-- 9) ลบ — ต้องระบุชัดเจน เก็บเป็น tombstone (ห้ามลบเงียบ)
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_delete_knowledge(
  p_device_id TEXT,
  p_token     TEXT,
  p_item_id   TEXT,
  p_reason    TEXT DEFAULT 'owner_forget'
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
  v_device public.ai_again_devices;
  v_id     UUID;
BEGIN
  v_device := public.ai_again_authenticate(p_device_id, p_token);

  UPDATE public.ai_again_knowledge
  SET deleted_at = now(),
      deleted_reason = left(COALESCE(p_reason, 'owner_forget'), 200),
      revision = revision + 1,
      updated_at = now(),
      updated_by = v_device.device_id
  WHERE owner_key = 'motorboy'
    AND item_id = left(p_item_id, 64)
    AND deleted_at IS NULL
  RETURNING id INTO v_id;

  INSERT INTO public.ai_again_sync_runs (
    device_id, device_name, action, status, note
  ) VALUES (
    v_device.device_id, v_device.label, 'delete',
    CASE WHEN v_id IS NULL THEN 'failed' ELSE 'succeeded' END,
    left(p_item_id, 64)
  );

  RETURN jsonb_build_object('ok', v_id IS NOT NULL, 'item_id', p_item_id);
END;
$function$;

-- ---------------------------------------------------------------
-- 10) สถิติ (ให้ AI Again โชว์ว่าบนคลาวด์มีอะไร)
-- ---------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_again_stats(
  p_device_id TEXT,
  p_token     TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
  v_device public.ai_again_devices;
  v_total  INTEGER;
  v_public INTEGER;
  v_deleted INTEGER;
  v_last   TIMESTAMPTZ;
BEGIN
  v_device := public.ai_again_authenticate(p_device_id, p_token);

  SELECT count(*) FILTER (WHERE deleted_at IS NULL),
         count(*) FILTER (WHERE deleted_at IS NULL AND visibility = 'public'),
         count(*) FILTER (WHERE deleted_at IS NOT NULL),
         max(updated_at)
  INTO v_total, v_public, v_deleted, v_last
  FROM public.ai_again_knowledge
  WHERE owner_key = 'motorboy';

  RETURN jsonb_build_object(
    'ok', TRUE,
    'device_id', v_device.device_id,
    'device_label', v_device.label,
    'total', v_total,
    'public_count', v_public,
    'tombstones', v_deleted,
    'last_updated_at', v_last,
    'server_time', now()
  );
END;
$function$;

-- ---------------------------------------------------------------
-- 11) สิทธิ์การเรียก RPC
-- ---------------------------------------------------------------
-- anon คือ publishable key ที่ฝังในแอปได้ (ไม่ใช่ความลับ)
-- ความปลอดภัยจริงอยู่ที่ device token ที่ตรวจในทุกฟังก์ชัน
REVOKE ALL ON FUNCTION public.ai_again_authenticate(TEXT, TEXT) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.ai_again_push_knowledge(TEXT, TEXT, JSONB, TEXT) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.ai_again_pull_knowledge(TEXT, TEXT, TIMESTAMPTZ, INTEGER) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.ai_again_delete_knowledge(TEXT, TEXT, TEXT, TEXT) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.ai_again_stats(TEXT, TEXT) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.ai_again_push_knowledge(TEXT, TEXT, JSONB, TEXT) TO anon;
GRANT EXECUTE ON FUNCTION public.ai_again_pull_knowledge(TEXT, TEXT, TIMESTAMPTZ, INTEGER) TO anon;
GRANT EXECUTE ON FUNCTION public.ai_again_delete_knowledge(TEXT, TEXT, TEXT, TEXT) TO anon;
GRANT EXECUTE ON FUNCTION public.ai_again_stats(TEXT, TEXT) TO anon;

GRANT EXECUTE ON FUNCTION public.ai_again_authenticate(TEXT, TEXT) TO service_role;
GRANT EXECUTE ON FUNCTION public.ai_again_push_knowledge(TEXT, TEXT, JSONB, TEXT) TO service_role;
GRANT EXECUTE ON FUNCTION public.ai_again_pull_knowledge(TEXT, TEXT, TIMESTAMPTZ, INTEGER) TO service_role;
GRANT EXECUTE ON FUNCTION public.ai_again_delete_knowledge(TEXT, TEXT, TEXT, TEXT) TO service_role;
GRANT EXECUTE ON FUNCTION public.ai_again_stats(TEXT, TEXT) TO service_role;

-- ---------------------------------------------------------------
-- 12) มุมมองสำหรับ mascot/agent: เฉพาะที่เจ้าของตั้งเป็น public
--     (ไม่ส่งข้อมูลภายใน/private ออกไปตอบลูกค้า)
-- ---------------------------------------------------------------
CREATE OR REPLACE VIEW public.ai_again_public_knowledge AS
SELECT
  item_id,
  topic,
  question,
  answer,
  confidence,
  tags,
  taught_at,
  updated_at,
  revision
FROM public.ai_again_knowledge
WHERE deleted_at IS NULL
  AND visibility = 'public'
  AND owner_key = 'motorboy';

COMMENT ON VIEW public.ai_again_public_knowledge IS
  'ความรู้ AI Again ที่เปิดเผยได้ (visibility=public) — ให้ mascot ตอบลูกค้า';

REVOKE ALL ON public.ai_again_public_knowledge FROM anon, authenticated;
GRANT SELECT ON public.ai_again_public_knowledge TO service_role;
