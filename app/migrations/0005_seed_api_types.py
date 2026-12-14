# Base lookup data needed by the API v1: account types, report statuses and initial categories.
# Uses get_or_create, so it is safe on databases that already hold some of these rows.

from django.db import migrations

ACCOUNT_TYPES = [
    ('USER', 'Regular user account'),
    ('ADMIN', 'Administrator account: can change the status of reports'),
]

STATUS_TYPES = [
    ('REPORTED', 'Report created, waiting for review'),
    ('CONFIRMED', 'Problem confirmed by the administration'),
    ('IN_RESOLUTION', 'Problem is being solved'),
    ('RESOLVED', 'Problem solved'),
    ('DENIED', 'Report rejected'),
]

CATEGORIES = [
    ('Iluminação pública', 'Candeeiros avariados ou apagados'),
    ('Estradas e passeios', 'Buracos, pavimento danificado, passeios partidos'),
    ('Lixo e limpeza', 'Contentores cheios, lixo na via pública'),
    ('Espaços verdes', 'Jardins, árvores e parques'),
    ('Sinalização', 'Sinais de trânsito e semáforos'),
    ('Água e saneamento', 'Fugas de água, esgotos, sarjetas entupidas'),
    ('Outros', 'Problemas que não se enquadram nas outras categorias'),
]


def seed(apps, schema_editor):
    db = schema_editor.connection.alias
    AccountType = apps.get_model('app', 'AccountType')
    ReportStatusType = apps.get_model('app', 'ReportStatusType')
    ReportCategory = apps.get_model('app', 'ReportCategory')
    Report = apps.get_model('app', 'Report')

    for name, description in ACCOUNT_TYPES:
        AccountType.objects.using(db).get_or_create(name=name, defaults={'description': description})
    for name, description in STATUS_TYPES:
        ReportStatusType.objects.using(db).get_or_create(name=name, defaults={'description': description})
    for name, description in CATEGORIES:
        ReportCategory.objects.using(db).get_or_create(name=name, defaults={'description': description})

    # Reports created before 0004 have no current status: they start as REPORTED.
    reported = ReportStatusType.objects.using(db).get(name='REPORTED')
    Report.objects.using(db).filter(status__isnull=True).update(status=reported)


class Migration(migrations.Migration):

    dependencies = [
        ('app', '0004_api_v1_schema'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
