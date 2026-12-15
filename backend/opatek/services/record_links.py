"""Resolve permanent label IDs to the current record view."""

from sqlalchemy import text


def physical_record_kind(database, identifier):
    with database.engine.connect() as connection:
        return connection.execute(text('''
            SELECT kind FROM record
            WHERE id = :identifier AND kind IN ('culture', 'container')
        '''), {'identifier': str(identifier)}).scalar_one_or_none()
