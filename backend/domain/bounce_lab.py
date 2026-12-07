"""Record standardized bounce trials from sacrificial cans only."""
from core.errors import DomainError
from domain.contracts import Category
from domain.warehouse import can, lot


def register(conn, sample):
    item = can(conn, sample.sample_can)
    if item["category"] != Category.LAB:
        raise DomainError(409, "Bounce lab trials require an opened sacrificial sample, not match stock")
    lot(conn, item["lot"], lock=True)
    return conn.execute(
        """
        INSERT INTO bounce_observations(sample_can,open_minutes,humidity_pct,rebound_cm,test_ref,drop_height_cm)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING *
        """, (sample.sample_can, sample.open_minutes, sample.humidity_pct, sample.rebound_cm, sample.test_ref, sample.drop_height_cm),
    ).fetchone()


def lot_observations(conn, lot_code):
    # 签认后的掉签罐整罐归入该批样本：认批读数在 confirmed 后并入训练视图。
    return conn.execute(
        """
        SELECT t.sample_can, t.open_minutes, t.humidity_pct, t.rebound_cm,
               t.test_ref, t.drop_height_cm FROM bounce_observations t
        JOIN ball_cans b ON b.code = t.sample_can
        WHERE b.lot = %s
        UNION
        SELECT c.can_code AS sample_can, d.open_minutes, d.humidity_pct, d.rebound_cm,
               d.test_ref, d.drop_height_cm
        FROM identification_drops d
        JOIN can_identifications c ON c.id = d.identification_id
        WHERE c.status = 'confirmed' AND c.confirmed_lot = %s
        ORDER BY sample_can, open_minutes, humidity_pct LIMIT 500
        """, (lot_code, lot_code),
    ).fetchall()
