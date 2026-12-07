"""Lot identification for an unlabelled can, kept separate from bounce training."""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import bounce_lab, warehouse
from domain.bounce_predictor import evidence_sha
from domain.identification_predictor import compare


def _candidate_lot(conn, code, label):
    try:
        return warehouse.lot(conn, code)
    except DomainError:
        raise DomainError(404, f"Candidate {label} lot not found") from None


def open_case(conn, body, actor):
    can = warehouse.can(conn, body.can_code, lock=True)
    if can["category"] != "lab_sample":
        raise DomainError(409, "Only an opened sacrificial sample can be identified from drop tests")
    lot_a = _candidate_lot(conn, body.candidate_lot_a, "A")
    lot_b = _candidate_lot(conn, body.candidate_lot_b, "B")
    if lot_a["surface"] != lot_b["surface"]:
        raise DomainError(409, "Candidate lots must target the same court surface")
    existing = conn.execute(
        "SELECT id FROM can_identifications WHERE can_code=%s", (body.can_code,),
    ).fetchone()
    if existing:
        raise DomainError(409, "This can already has an identification case")
    return conn.execute(
        """
        INSERT INTO can_identifications(can_code,candidate_lot_a,candidate_lot_b,created_by)
        VALUES (%s,%s,%s,%s) RETURNING *
        """, (body.can_code, body.candidate_lot_a, body.candidate_lot_b, actor),
    ).fetchone()


def get_case(conn, identification_id, *, lock=False):
    query = "SELECT * FROM can_identifications WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    case = conn.execute(query, (identification_id,)).fetchone()
    if case is None:
        raise DomainError(404, "Identification case not found")
    return case


def get_case_by_can(conn, can_code, *, lock=False):
    query = "SELECT * FROM can_identifications WHERE can_code=%s"
    if lock:
        query += " FOR UPDATE"
    case = conn.execute(query, (can_code,)).fetchone()
    if case is None:
        raise DomainError(404, "No identification case exists for this can")
    return case


def drops(conn, identification_id):
    return conn.execute(
        "SELECT * FROM identification_drops WHERE identification_id=%s "
        "ORDER BY open_minutes,humidity_pct,id",
        (identification_id,),
    ).fetchall()


def _recompute(conn, case):
    """Score the current drops against both lots and persist the verdict basis."""
    case_drops = drops(conn, case["id"])
    if not case_drops:
        basis = {"drops_evaluated": 0, "recommendation": "pending",
                 "reason": "No identification drop recorded yet"}
        conn.execute(
            "UPDATE can_identifications SET recommendation=NULL,basis=%s WHERE id=%s",
            (Jsonb(basis), case["id"]),
        )
        return basis
    reading_a = bounce_lab.lot_observations(conn, case["candidate_lot_a"])
    reading_b = bounce_lab.lot_observations(conn, case["candidate_lot_b"])
    basis = compare(
        case["candidate_lot_a"], case["candidate_lot_b"],
        reading_a, reading_b, case_drops,
    )
    conn.execute(
        "UPDATE can_identifications SET recommendation=%s,basis=%s WHERE id=%s",
        (basis["recommendation"], Jsonb(basis), case["id"]),
    )
    return basis


def register_drop(conn, identification_id, body, actor):
    case = get_case(conn, identification_id, lock=True)
    # 已签认后晚到的落球：跟随已签批号，直接进入该批训练，不改认批结论。
    if case["status"] == "confirmed":
        row = conn.execute(
            """
            INSERT INTO identification_drops(identification_id,open_minutes,humidity_pct,
                rebound_cm,drop_height_cm,test_ref,recorded_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
            """, (identification_id, body.open_minutes, body.humidity_pct, body.rebound_cm,
                  body.drop_height_cm, body.test_ref, actor),
        ).fetchone()
        return {"case_status": "confirmed", "followed_lot": case["confirmed_lot"], "drop": row}

    row = conn.execute(
        """
        INSERT INTO identification_drops(identification_id,open_minutes,humidity_pct,
            rebound_cm,drop_height_cm,test_ref,recorded_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """, (identification_id, body.open_minutes, body.humidity_pct, body.rebound_cm,
              body.drop_height_cm, body.test_ref, actor),
    ).fetchone()
    basis = _recompute(conn, case)
    return {"case_status": "open", "recommendation": basis["recommendation"], "drop": row, "basis": basis}


def confirm(conn, identification_id, body, actor):
    # 行锁串行化两人同时提交：只认一批，先到先得，后到者收到冲突。
    case = get_case(conn, identification_id, lock=True)
    if case["status"] == "confirmed":
        raise DomainError(409, f"Lot already confirmed as {case['confirmed_lot']}; only one lot is accepted")
    if body.lot not in (case["candidate_lot_a"], case["candidate_lot_b"]):
        raise DomainError(409, "Confirmed lot must be one of the two candidate lots")
    recommendation = case["recommendation"]
    if recommendation in ("lot_a", "lot_b"):
        recommended = (case["candidate_lot_a"] if recommendation == "lot_a"
                       else case["candidate_lot_b"])
        if body.lot != recommended:
            raise DomainError(
                409, f"Drop evidence recommends {recommended}; override is not allowed while a verdict exists",
            )
    # 无明确多数票（pending）时允许人工签认候选批号之一，但必须显式承担判断。
    updated = conn.execute(
        """
        UPDATE can_identifications
        SET status='confirmed', confirmed_lot=%s, confirmed_by=%s, confirmed_at=now()
        WHERE id=%s AND status='open' RETURNING *
        """, (body.lot, actor, identification_id),
    ).fetchone()
    if updated is None:
        raise DomainError(409, "Lot already confirmed by a concurrent submission; only one lot is accepted")
    # 整罐归入签认批号：回填球罐批号，随后其全部落球经 lot_observations 并入该批样本。
    conn.execute("UPDATE ball_cans SET lot=%s WHERE code=%s", (body.lot, case["can_code"]))
    return updated


def detail(conn, identification_id):
    case = get_case(conn, identification_id)
    case_drops = drops(conn, identification_id)
    training = None
    if case["status"] == "confirmed":
        training = evidence_sha(bounce_lab.lot_observations(conn, case["confirmed_lot"]))
    return {"case": case, "drops": case_drops,
            "confirmed_lot_training_sha256": training}


def trace_by_can(conn, can_code):
    """按原罐查签认批号与这笔（全部）落球记录。"""
    case = get_case_by_can(conn, can_code)
    case_drops = drops(conn, case["id"])
    return {"can_code": can_code, "case": case, "drops": case_drops}
