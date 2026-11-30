from django.db import migrations


def add_index(apps, schema_editor):
    # Word search asks which sources contain each word (search_text LIKE '%word%'); a trigram index answers that without reading 25MB of text.
    # pg_trgm ships with PostgreSQL; SQLite scans, which is fine for tests.
    if schema_editor.connection.vendor != 'postgresql':
        return
    schema_editor.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
    schema_editor.execute('CREATE INDEX IF NOT EXISTS server_source_search_trgm ON server_source USING gin (search_text gin_trgm_ops)')


def remove_index(apps, schema_editor):
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP INDEX IF EXISTS server_source_search_trgm')


class Migration(migrations.Migration):

    dependencies = [
        ('server', '0019_chunk'),
    ]

    operations = [
        migrations.RunPython(add_index, remove_index),
    ]
