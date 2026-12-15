"""Lineage-based contamination review for material records."""
from sqlalchemy import text


DIRECT_DISCARD = """(
    (c.culture_type='agar' AND c.lifecycle IN ('growing', 'ready'))
    OR (c.culture_type='liquid' AND lower(c.form)='syringe' AND c.lifecycle='ready'
        AND (v.remaining_ul IS NULL OR v.remaining_ul > 0))
)"""


def direct_candidates(connection, identifier):
    return [dict(row) for row in connection.execute(text(f'''
        SELECT r.id, r.code, r.title AS name, r.revision, c.lifecycle, c.form, l.certainty
        FROM culture_lineage l JOIN culture c ON c.record_id=l.child_id
        JOIN record r ON r.id=c.record_id LEFT JOIN liquid_volume v ON v.culture_id=c.record_id
        WHERE l.source_id=:id AND {DIRECT_DISCARD} ORDER BY r.code
    '''), {'id': identifier}).mappings()]


def flag_descendants(connection, identifier, now):
    descendants = connection.execute(text('''
        WITH RECURSIVE descendants(id) AS (
            SELECT :id
            UNION
            SELECT l.child_id FROM culture_lineage l JOIN descendants d ON d.id=l.source_id
            UNION
            SELECT l.child_id FROM container_lineage l JOIN descendants d ON d.id=l.source_id
            UNION
            SELECT p.culture_id FROM descendants d JOIN flush f ON f.container_id=d.id
            JOIN spore_print_source p ON p.flush_id=f.id
        )
        SELECT d.id, 'culture' AS kind FROM descendants d JOIN culture c ON c.record_id=d.id
        LEFT JOIN liquid_volume v ON v.culture_id=c.record_id
        WHERE d.id != :id AND c.lifecycle NOT IN ('consumed', 'completed', 'discarded')
          AND NOT (c.culture_type='liquid' AND lower(c.form)='syringe' AND COALESCE(v.remaining_ul, -1)=0)
        UNION ALL
        SELECT d.id, 'container' FROM descendants d JOIN container c ON c.record_id=d.id
        WHERE d.id != :id AND c.lifecycle != 'discarded'
    '''), {'id': identifier}).all()
    for child, kind in descendants:
        table, column = ('culture_review', 'culture_id') if kind == 'culture' else ('container_review', 'container_id')
        connection.exec_driver_sql(f'''
            INSERT INTO {table} VALUES (?, ?) ON CONFLICT({column})
            DO UPDATE SET flagged_at=excluded.flagged_at
        ''', (child, now))
        connection.exec_driver_sql('UPDATE record SET revision=revision+1, updated_at=? WHERE id=?', (now, child))


def review_items(connection):
    return [dict(row) for row in connection.exec_driver_sql('''
        SELECT id, code, name, revision, kind, can_discard FROM (
            SELECT r.id, r.code, r.title AS name, r.revision, r.kind, q.flagged_at,
                   c.culture_type != 'spores' AS can_discard
            FROM culture_review q JOIN record r ON r.id=q.culture_id JOIN culture c ON c.record_id=r.id
            UNION ALL
            SELECT r.id, COALESCE(c.container_code, r.code), r.title, r.revision, r.kind, q.flagged_at,
                   r.archived_at IS NULL AND c.lifecycle NOT IN ('completed', 'discarded')
            FROM container_review q JOIN record r ON r.id=q.container_id JOIN container c ON c.record_id=r.id
        ) ORDER BY flagged_at DESC, code
    ''').mappings()]
