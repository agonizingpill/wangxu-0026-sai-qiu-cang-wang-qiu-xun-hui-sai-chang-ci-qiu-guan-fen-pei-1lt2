-- 掉签罐认批：在两个候选批号之间，凭落球登记的实测回弹判断归属。
-- 签认前的读数只用于认批比对，绝不进入批号回弹训练；签认后整罐并入该批样本。

-- 掉签的抽样罐在签认前没有批号：放开 lot 非空，但仅 lab_sample 允许空批号，
-- 比赛用球仍必须归属明确批号。
ALTER TABLE ball_cans ALTER COLUMN lot DROP NOT NULL;
ALTER TABLE ball_cans
    ADD CONSTRAINT ball_cans_lot_required_for_match_stock
    CHECK (category = 'lab_sample' OR lot IS NOT NULL);

CREATE TABLE can_identifications (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    can_code text NOT NULL UNIQUE REFERENCES ball_cans(code),
    candidate_lot_a text NOT NULL REFERENCES ball_lots(code),
    candidate_lot_b text NOT NULL REFERENCES ball_lots(code),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'confirmed')),
    recommendation text CHECK (
        recommendation IS NULL OR recommendation IN ('lot_a', 'lot_b', 'pending')
    ),
    basis jsonb NOT NULL DEFAULT '{}'::jsonb,
    confirmed_lot text REFERENCES ball_lots(code),
    confirmed_by text REFERENCES users(username),
    confirmed_at timestamptz,
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT distinct_candidate_lots CHECK (candidate_lot_a <> candidate_lot_b),
    CONSTRAINT confirmation_complete CHECK (
        (status = 'open' AND confirmed_lot IS NULL AND confirmed_by IS NULL AND confirmed_at IS NULL)
        OR (status = 'confirmed' AND confirmed_lot IS NOT NULL AND confirmed_by IS NOT NULL
            AND confirmed_at IS NOT NULL)
    )
);
-- 认批落球读数：与 bounce_observations 物理隔离，避免签认前污染批次训练。
CREATE TABLE identification_drops (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    identification_id bigint NOT NULL REFERENCES can_identifications(id),
    open_minutes integer NOT NULL CHECK (open_minutes BETWEEN 0 AND 240),
    humidity_pct integer NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    drop_height_cm integer NOT NULL DEFAULT 254 CHECK (drop_height_cm = 254),
    rebound_cm numeric(5,2) NOT NULL CHECK (rebound_cm BETWEEN 50 AND 250),
    test_ref text NOT NULL UNIQUE,
    recorded_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (identification_id, open_minutes, humidity_pct)
);
CREATE INDEX identification_drops_case ON identification_drops(identification_id);
