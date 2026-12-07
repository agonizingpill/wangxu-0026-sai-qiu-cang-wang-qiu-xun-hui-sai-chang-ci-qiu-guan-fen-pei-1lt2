"""Install Bayline's practice tournament stock and synthetic drop-test records."""
import numpy as np
from psycopg.types.json import Jsonb

from domain.bounce_lab import lot_observations
from domain.identification_predictor import compare


def seed(conn):
    conn.execute(
        """
        INSERT INTO tournament_courts(code,venue,surface) VALUES
         ('BAY-01','湾线巡回赛一号场','hard'), ('BAY-02','湾线巡回赛二号场','hard'),
         ('BAY-03','湾线巡回赛沙地场','clay') ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO ball_lots(code,surface,source_ref) VALUES
          ('BL-ROUND','hard','WAREHOUSE-A51'), ('BL-SOFT','hard','WAREHOUSE-A32'),
          ('BL-CLAY','clay','WAREHOUSE-C01') ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO ball_cans(code,lot,factory_seal,category) VALUES
          ('CAN-101','BL-ROUND','F-101','match_stock'), ('CAN-102','BL-ROUND','F-102','match_stock'),
          ('CAN-103','BL-ROUND','F-103','match_stock'), ('CAN-104','BL-SOFT','F-104','match_stock'),
          ('CAN-105','BL-ROUND','F-105','match_stock')
        ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO unopened_certificates(can_code,witness_ref,witnessed_at,intact,inspected_by) VALUES
          ('CAN-101','SEAL-101','2026-11-20T10:00:00+08:00',true,'operator'),
          ('CAN-102','SEAL-102','2026-11-20T10:02:00+08:00',true,'operator'),
          ('CAN-104','SEAL-104','2026-11-20T10:04:00+08:00',true,'operator')
        ON CONFLICT(can_code) DO NOTHING
        """
    )
    with conn.cursor() as cursor:
        for suffix, baseline in (("ROUND", 145.3), ("SOFT", 133.5)):
            for sample in range(1, 4):
                code = f"LAB-{suffix}-{sample}"
                cursor.execute(
                    """
                    INSERT INTO ball_cans(code,lot,factory_seal,category) VALUES(%s,%s,%s,'lab_sample')
                    ON CONFLICT(code) DO NOTHING
                    """, (code, f"BL-{suffix}", f"F-{code}"),
                )
                cursor.executemany(
                    """
                    INSERT INTO bounce_observations(sample_can,open_minutes,humidity_pct,rebound_cm,test_ref)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(sample_can,open_minutes,humidity_pct) DO NOTHING
                    """,
                    [
                        (code, age, rh, round(baseline - .035 * age - .018 * (rh - 50) + (sample - 2) * .16, 2),
                         f"{code}-{age}-{rh}")
                        for age in (15, 60, 120) for rh in (35, 55, 75)
                    ],
                )
    _seed_identification(conn)


def _seed_identification(conn):
    """Two close hard-court lots and one unlabelled can identified from drop logs."""
    conn.execute(
        """
        INSERT INTO ball_lots(code,surface,source_ref) VALUES
          ('BL-JIA','hard','WAREHOUSE-J09'), ('BL-YI','hard','WAREHOUSE-Y17')
        ON CONFLICT(code) DO NOTHING
        """
    )
    rng = np.random.default_rng(11)
    for suffix, baseline in (("JIA", 141.0), ("YI", 140.2)):
        for sample in range(1, 4):
            code = f"LAB-{suffix}-{sample}"
            conn.execute(
                """
                INSERT INTO ball_cans(code,lot,factory_seal,category) VALUES(%s,%s,%s,'lab_sample')
                ON CONFLICT(code) DO NOTHING
                """, (code, f"BL-{suffix}", f"F-{code}"),
            )
            rows = []
            for age in (15, 60, 120):
                for rh in (35, 55, 75):
                    rebound = baseline - .035 * age - .018 * (rh - 50) + (sample - 2) * .16
                    rebound = round(rebound + float(rng.normal(0, 0.25)), 2)
                    rows.append((code, age, rh, rebound, f"{code}-{age}-{rh}"))
            conn.cursor().executemany(
                """
                INSERT INTO bounce_observations(sample_can,open_minutes,humidity_pct,rebound_cm,test_ref)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(sample_can,open_minutes,humidity_pct) DO NOTHING
                """, rows,
            )
    # 掉签的混放罐：批号未知（lot 留空），只登记为抽样罐，候选在甲、乙两批之间。
    conn.execute(
        """
        INSERT INTO ball_cans(code,lot,factory_seal,category)
        VALUES('CAN-X90',NULL,'F-X90','lab_sample')
        ON CONFLICT(code) DO NOTHING
        """
    )
    case = conn.execute(
        """
        INSERT INTO can_identifications(can_code,candidate_lot_a,candidate_lot_b,created_by)
        VALUES('CAN-X90','BL-JIA','BL-YI','operator')
        ON CONFLICT(can_code) DO UPDATE SET can_code=EXCLUDED.can_code
        RETURNING id
        """
    ).fetchone()
    # 三次实测都落在两批区间内，前两次更靠近甲批、第三次更靠近乙批。
    mystery_drops = [
        (90, 45, 137.47, "DROP-X1"),
        (105, 50, 136.91, "DROP-X2"),
        (75, 70, 137.10, "DROP-X3"),
    ]
    for age, rh, rebound, ref in mystery_drops:
        conn.execute(
            """
            INSERT INTO identification_drops(identification_id,open_minutes,humidity_pct,
                rebound_cm,drop_height_cm,test_ref,recorded_by)
            VALUES(%s,%s,%s,%s,254,%s,'operator')
            ON CONFLICT(identification_id,open_minutes,humidity_pct) DO NOTHING
            """, (case["id"], age, rh, rebound, ref),
        )
    # 用落球证据重算建议批号与逐次依据（演示数据预置为甲批建议，等待人工签认）。
    # 已人工签认的号案不重算，避免覆盖真实结论。
    if conn.execute("SELECT status FROM can_identifications WHERE id=%s", (case["id"],)).fetchone()["status"] != "open":
        return
    drops = conn.execute(
        "SELECT * FROM identification_drops WHERE identification_id=%s ORDER BY id", (case["id"],),
    ).fetchall()
    basis = compare(
        "BL-JIA", "BL-YI",
        lot_observations(conn, "BL-JIA"), lot_observations(conn, "BL-YI"), drops,
    )
    conn.execute(
        "UPDATE can_identifications SET recommendation=%s,basis=%s WHERE id=%s",
        (basis["recommendation"], Jsonb(basis), case["id"]),
    )
