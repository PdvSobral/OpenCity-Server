# Originally generated with: python manage.py inspectdb --database=app_db > models.py
# Every model lives in the "app_db" (PostgreSQL) database, see project/db_routers.py.
import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class AccountType(models.Model):
    # Names used by the API (seeded in migration 0005)
    USER = 'USER'
    ADMIN = 'ADMIN'

    id = models.BigAutoField(primary_key=True)
    name = models.CharField(unique=True, max_length=100)
    description = models.TextField(blank=True, null=True)

    class Meta:
        managed = True
        db_table = 'account_type'


class ActionType(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(unique=True, max_length=100)
    description = models.TextField(blank=True, null=True)

    class Meta:
        managed = True
        db_table = 'action_type'


class AppUser(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    display_name = models.CharField(max_length=200)
    username = models.CharField(unique=True, max_length=100)
    # Django password hash string (make_password / check_password), never the plain password.
    password_hash = models.CharField(max_length=255)
    profile_picture_hash = models.CharField(max_length=64, blank=True, null=True)
    account_type = models.ForeignKey(AccountType, models.DO_NOTHING)

    class Meta:
        managed = True
        db_table = 'app_user'

    @property
    def is_admin(self) -> bool:
        return self.account_type.name == AccountType.ADMIN


class AuthSession(models.Model):
    """
    A client session, with two tokens:
      * primary token (long, e.g. 30 days): only used on POST /auth/refresh to get a new secondary token;
      * secondary token (short, e.g. 1 day): sent on every API call.
    Only the SHA-256 of each token is stored. user is NULL for anonymous sessions.
    client_public_key is the app's RSA key, used to encrypt responses (empty when RSA_LAYER is off).
    """
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(AppUser, models.CASCADE, related_name='sessions', blank=True, null=True)
    client_public_key = models.TextField(blank=True, default='')
    primary_token_hash = models.CharField(unique=True, max_length=64)
    primary_expires_at = models.DateTimeField()
    secondary_token_hash = models.CharField(unique=True, max_length=64)
    secondary_expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = True
        db_table = 'auth_session'

    @property
    def is_anonymous(self) -> bool:
        return self.user_id is None


class IconType(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(unique=True, max_length=100)
    description = models.TextField(blank=True, null=True)

    class Meta:
        managed = True
        db_table = 'icon_type'


class Report(models.Model):
    SEVERITY_LOW = 'LOW'
    SEVERITY_MEDIUM = 'MEDIUM'
    SEVERITY_HIGH = 'HIGH'
    SEVERITY_CRITICAL = 'CRITICAL'
    SEVERITY_CHOICES = [
        (SEVERITY_LOW, 'Low'),
        (SEVERITY_MEDIUM, 'Medium'),
        (SEVERITY_HIGH, 'High'),
        (SEVERITY_CRITICAL, 'Critical'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    creator = models.ForeignKey(AppUser, models.DO_NOTHING)
    category = models.ForeignKey('ReportCategory', models.DO_NOTHING)
    title = models.CharField(max_length=250)
    description = models.TextField(blank=True, null=True)
    latitude = models.FloatField(
        blank=True, null=True, validators=[MinValueValidator(-90.0), MaxValueValidator(90.0)]
    )
    longitude = models.FloatField(
        blank=True, null=True, validators=[MinValueValidator(-180.0), MaxValueValidator(180.0)]
    )
    address = models.CharField(max_length=255, blank=True, default='')
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default=SEVERITY_MEDIUM)
    # Current status; every change is also recorded in ReportStatusHistory.
    status = models.ForeignKey('ReportStatusType', models.PROTECT, blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = 'report'


class ReportAction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(AppUser, models.DO_NOTHING)
    action_type = models.ForeignKey(ActionType, models.DO_NOTHING)
    actioned_at = models.DateTimeField(default=timezone.now)
    report = models.ForeignKey(Report, models.DO_NOTHING)

    class Meta:
        managed = True
        db_table = 'report_action'


class ReportCategory(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(unique=True, max_length=100)
    description = models.TextField(blank=True, null=True)

    class Meta:
        managed = True
        db_table = 'report_category'


class ReportComment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    comment_user = models.ForeignKey(AppUser, models.DO_NOTHING)
    report = models.ForeignKey(Report, models.DO_NOTHING)
    changed_by = models.ForeignKey(AppUser, models.DO_NOTHING, db_column='changed_by', related_name='reportcomment_changed_by_set', blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    reply_to = models.ForeignKey('self', models.DO_NOTHING, blank=True, null=True)
    content = models.TextField()

    class Meta:
        managed = True
        db_table = 'report_comment'


def _report_photo_path(instance: 'ReportPhoto', filename: str) -> str:
    # Files are stored by content hash, so the original (client) file name is never used on disk.
    return f"reports/{instance.report_id}/{instance.file_hash}{instance.extension}"


class ReportPhoto(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(Report, models.CASCADE, related_name='photos')
    file = models.FileField(upload_to=_report_photo_path, max_length=255)
    file_hash = models.CharField(max_length=64)  # SHA-256 of the file contents
    content_type = models.CharField(max_length=50)
    created_at = models.DateTimeField(default=timezone.now)

    EXTENSIONS = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}

    @property
    def extension(self) -> str:
        return self.EXTENSIONS.get(self.content_type, '')

    class Meta:
        managed = True
        db_table = 'report_photo'
        constraints = [
            models.UniqueConstraint(fields=['report', 'file_hash'], name='unique_photo_per_report'),
        ]


class ReportStatusHistory(models.Model):
    id = models.BigAutoField(primary_key=True)
    new_status = models.ForeignKey('ReportStatusType', models.DO_NOTHING)
    report = models.ForeignKey(Report, models.DO_NOTHING)
    changed_by = models.ForeignKey(AppUser, models.DO_NOTHING, db_column='changed_by')
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = True
        db_table = 'report_status_history'


class ReportStatusType(models.Model):
    # Names used by the API (seeded in migration 0005)
    REPORTED = 'REPORTED'
    CONFIRMED = 'CONFIRMED'
    IN_RESOLUTION = 'IN_RESOLUTION'
    RESOLVED = 'RESOLVED'
    DENIED = 'DENIED'

    id = models.BigAutoField(primary_key=True)
    name = models.CharField(unique=True, max_length=100)
    description = models.TextField(blank=True, null=True)

    class Meta:
        managed = True
        db_table = 'report_status_type'


class ReportVote(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(Report, models.CASCADE, related_name='votes')
    user = models.ForeignKey(AppUser, models.CASCADE, related_name='votes')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = True
        db_table = 'report_vote'
        constraints = [
            models.UniqueConstraint(fields=['report', 'user'], name='unique_vote_per_user'),
        ]


class UserMarker(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gps = models.TextField()
    name = models.CharField(max_length=200)
    colour = models.CharField(max_length=50, blank=True, null=True)
    icon_type = models.ForeignKey(IconType, models.DO_NOTHING, blank=True, null=True)
    owned_by = models.ForeignKey(AppUser, models.DO_NOTHING, db_column='owned_by')

    class Meta:
        managed = True
        db_table = 'user_marker'
