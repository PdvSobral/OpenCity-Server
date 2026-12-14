"""
API v1 endpoints, following docs/Draft_Arquitetura_API.pdf.

Access is set with decorators (app/authentication.py):
    @api([...])            every endpoint: methods, JSON errors, RSA layer (request.data is already decrypted)
    @anonymous_allowed     anonymous sessions or accounts (read-only endpoints)
    @login_required        account only
    @admin_required        administrator account only
When one URL serves several methods, each method goes to its own function with its own decorator.
"""
import hashlib
import uuid
from typing import Optional

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Count, Exists, OuterRef, QuerySet, Value
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from app import crypto
from app.authentication import (PRIMARY, admin_required, anonymous_allowed, api, create_session,
                                hash_password, login_required, refresh_secondary_token, verify_password)
from app.models import (AccountType, AppUser, Report, ReportCategory, ReportComment, ReportPhoto,
                        ReportStatusHistory, ReportStatusType, ReportVote)
from app.responses import (ApiError, Forbidden, NotAuthenticated, NotFound, ValidationError,
                           format_datetime, no_content, ok, paginate)
from app.serializers import (category_to_dict, comment_to_dict, history_to_dict, photo_to_dict,
                             report_to_dict, session_to_dict, user_to_dict)
from app.validators import Validator, validate_photo

DB = 'app_db'  # every model of this app lives here (project/db_routers.py)

# apenas minúsculas. underscore, tracinho e números. tem de ter entre 6 a 30 caracteres
USERNAME_PATTERN = r'[a-z0-9_\-]{6,30}'
USERNAME_MESSAGE = 'Use 6 to 30 characters: lowercase letters, digits, "_" or "-".'


# --- Helpers ----------------------------------------------------------------------------------------

def _client_public_key(request: HttpRequest) -> str:
    """Client RSA key to store in the session (already validated by @api(key_in_body=True))."""
    return request.data['client_public_key'].strip() if request.encrypted else ''


def _report_queryset(request: HttpRequest) -> QuerySet:
    queryset = (
        Report.objects
        .select_related('status')
        .annotate(vote_count=Count('votes', distinct=True))
        .order_by('-created_at', '-id')
    )
    if request.app_user is not None:
        has_voted = Exists(ReportVote.objects.filter(report=OuterRef('pk'), user=request.app_user))
    else:
        has_voted = Value(False, output_field=BooleanField())
    return queryset.annotate(has_voted=has_voted)


def _get_report(request: HttpRequest, report_id: uuid.UUID) -> Report:
    report = _report_queryset(request).filter(pk=report_id).first()
    if report is None:
        raise NotFound('Report not found.')
    return report


# --- Server (never encrypted: the app needs them before it has a session) ---------------------------

@api(['GET'], encrypted=False)
def server_info(request: HttpRequest) -> HttpResponse:
    return ok({
        'name': 'OpenCity API',
        'api_version': settings.API_VERSION,
        'server_time': format_datetime(timezone.now()),
        'rsa_enabled': settings.RSA_LAYER,
        'anonymous_allowed': settings.ANONYMOUS_LOGIN,
    })


@api(['GET'], encrypted=False)
def public_key(request: HttpRequest) -> HttpResponse:
    if not settings.RSA_LAYER:
        raise NotFound('The RSA layer is not enabled on this server.')
    return ok({
        'public_key': crypto.server_public_key_pem(),
        'format': 'PEM (SubjectPublicKeyInfo)',
        'encryption': 'RSA-OAEP-SHA256 (AES key) + AES-256-GCM (content)',
    })


# --- Authentication ---------------------------------------------------------------------------------
# register / login / anonymous: the client sends its RSA public key in the body ("client_public_key"),
# so the server can encrypt the answer (and every later answer of this session).

@api(['POST'], key_in_body=True)
def register(request: HttpRequest) -> HttpResponse:
    v = Validator(request.data)
    username = v.string('username', max_length=30, pattern=USERNAME_PATTERN, pattern_message=USERNAME_MESSAGE)
    password = v.string('password', min_length=8, max_length=128, strip=False)
    display_name = v.string('display_name', required=False, max_length=200)
    v.raise_if_errors()

    if AppUser.objects.filter(username=username).exists():
        raise ValidationError({'username': 'This username is already taken.'})

    try:
        with transaction.atomic(using=DB):
            user = AppUser.objects.create(
                username=username,
                display_name=display_name or username,
                password_hash=hash_password(password),
                account_type=AccountType.objects.get(name=AccountType.USER),
            )
            session, primary, secondary = create_session(user, _client_public_key(request))
    except IntegrityError:
        # Two registrations with the same username at the same time
        raise ValidationError({'username': 'This username is already taken.'})
    return ok(session_to_dict(session, primary, secondary), status=201)


@api(['POST'], key_in_body=True)
def login(request: HttpRequest) -> HttpResponse:
    v = Validator(request.data)
    username = v.string('username', max_length=30)
    password = v.string('password', max_length=128, strip=False)
    v.raise_if_errors()

    user = AppUser.objects.select_related('account_type').filter(username=username.lower()).first()
    if not verify_password(user, password):
        raise ApiError(401, 'invalid_credentials', 'Wrong username or password.')
    session, primary, secondary = create_session(user, _client_public_key(request))
    return ok(session_to_dict(session, primary, secondary))


@api(['POST'], key_in_body=True)
def anonymous(request: HttpRequest) -> HttpResponse:
    """Session without an account: read-only access (only when ANONYMOUS_LOGIN=1)."""
    if not settings.ANONYMOUS_LOGIN:
        raise Forbidden('This server does not allow anonymous access.')
    session, primary, secondary = create_session(None, _client_public_key(request))
    return ok(session_to_dict(session, primary, secondary), status=201)


@api(['POST'], token=PRIMARY)
def refresh(request: HttpRequest) -> HttpResponse:
    """Authorization: Bearer <PRIMARY token>  ->  new secondary token (the old one stops working)."""
    if request.auth_session is None:
        raise NotAuthenticated(message='Send the primary token to refresh the session.')
    secondary = refresh_secondary_token(request.auth_session)
    return ok(session_to_dict(request.auth_session, None, secondary))


@api(['POST'])
def logout(request: HttpRequest) -> HttpResponse:
    """Ends the session: both tokens stop working."""
    if request.auth_session is None:
        raise NotAuthenticated()
    request.auth_session.delete()
    return no_content()


@api(['GET'])
@login_required
def me(request: HttpRequest) -> HttpResponse:
    return ok(user_to_dict(request.app_user))


# --- Categories -------------------------------------------------------------------------------------

@api(['GET'])
@anonymous_allowed
def categories(request: HttpRequest) -> HttpResponse:
    return ok([category_to_dict(c) for c in ReportCategory.objects.order_by('name')])


# --- Reports ----------------------------------------------------------------------------------------

@api(['GET', 'POST'])
def reports(request: HttpRequest) -> HttpResponse:
    if request.method == 'POST':
        return _create_report(request)
    return _list_reports(request)


@anonymous_allowed
def _list_reports(request: HttpRequest) -> HttpResponse:
    """Filters: ?category_id= ?status= ?severity= ?author_id=  Pagination: ?page= ?page_size="""
    queryset = _report_queryset(request)
    errors = {}

    category_id = request.GET.get('category_id')
    if category_id:
        if category_id.isdigit():
            queryset = queryset.filter(category_id=int(category_id))
        else:
            errors['category_id'] = 'Must be an integer.'

    status_name = request.GET.get('status')
    if status_name:
        queryset = queryset.filter(status__name=status_name.upper())

    severity = request.GET.get('severity')
    if severity:
        severity = severity.upper()
        if severity in dict(Report.SEVERITY_CHOICES):
            queryset = queryset.filter(severity=severity)
        else:
            errors['severity'] = f'Must be one of: {", ".join(dict(Report.SEVERITY_CHOICES))}.'

    author_id = request.GET.get('author_id')
    if author_id:
        try:
            queryset = queryset.filter(creator_id=uuid.UUID(author_id))
        except ValueError:
            errors['author_id'] = 'Must be a UUID.'

    if errors:
        raise ValidationError(errors, 'Invalid filters.')

    page, info = paginate(request, queryset)
    return ok({**info, 'results': [report_to_dict(r) for r in page]})


@login_required
def _create_report(request: HttpRequest) -> HttpResponse:
    v = Validator(request.data)
    title = v.string('title', max_length=250)
    description = v.string('description', required=False, max_length=5000)
    category_id = v.integer('category_id', min_value=1)
    latitude = v.number('latitude', min_value=-90, max_value=90)
    longitude = v.number('longitude', min_value=-180, max_value=180)
    address = v.string('address', required=False, max_length=255, default='')
    severity = v.choice('severity', dict(Report.SEVERITY_CHOICES), required=False,
                        default=Report.SEVERITY_MEDIUM)
    if category_id is not None and 'category_id' not in v.errors \
            and not ReportCategory.objects.filter(pk=category_id).exists():
        v.add_error('category_id', 'This category does not exist.')
    v.raise_if_errors()

    reported = ReportStatusType.objects.get(name=ReportStatusType.REPORTED)
    with transaction.atomic(using=DB):
        report = Report.objects.create(
            creator=request.app_user,
            category_id=category_id,
            title=title,
            description=description,
            latitude=latitude,
            longitude=longitude,
            address=address,
            severity=severity,
            status=reported,
        )
        # The first history entry is the creation of the report
        ReportStatusHistory.objects.create(report=report, new_status=reported, changed_by=request.app_user)

    return ok(report_to_dict(_get_report(request, report.id)), status=201)


@api(['GET'])
@anonymous_allowed
def report_detail(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    report = _get_report(request, report_id)
    data = report_to_dict(report)
    data['photos'] = [photo_to_dict(p, request) for p in report.photos.order_by('created_at')]
    return ok(data)


# --- Comments ---------------------------------------------------------------------------------------

@api(['GET', 'POST'])
def report_comments(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    if request.method == 'POST':
        return _create_comment(request, report_id)
    return _list_comments(request, report_id)


@anonymous_allowed
def _list_comments(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    report = _get_report(request, report_id)
    queryset = (
        ReportComment.objects
        .filter(report=report)
        .select_related('comment_user')
        .order_by('created_at', 'id')
    )
    page, info = paginate(request, queryset)
    hide_author = request.app_user is None  # anonymous clients do not see names
    return ok({**info, 'results': [comment_to_dict(c, hide_author) for c in page]})


@login_required
def _create_comment(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    report = _get_report(request, report_id)
    v = Validator(request.data)
    content = v.string('content', max_length=2000)
    reply_to_raw = v.string('reply_to_id', required=False)
    reply_to: Optional[ReportComment] = None
    if reply_to_raw and 'reply_to_id' not in v.errors:
        try:
            reply_to = ReportComment.objects.filter(pk=uuid.UUID(reply_to_raw), report=report).first()
        except ValueError:
            pass
        if reply_to is None:
            v.add_error('reply_to_id', 'There is no comment with this id on this report.')
    v.raise_if_errors()

    comment = ReportComment.objects.create(
        comment_user=request.app_user,
        report=report,
        reply_to=reply_to,
        content=content,
    )
    return ok(comment_to_dict(comment), status=201)


# --- History ----------------------------------------------------------------------------------------

@api(['GET'])
@anonymous_allowed
def report_history(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    report = _get_report(request, report_id)
    entries = (
        ReportStatusHistory.objects
        .filter(report=report)
        .select_related('new_status')
        .order_by('changed_at', 'id')
    )
    return ok([history_to_dict(e) for e in entries])


# --- Votes ------------------------------------------------------------------------------------------

@api(['PUT', 'DELETE'])
@login_required
def report_vote(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    """PUT adds the vote of the user, DELETE removes it. Both are idempotent."""
    report = _get_report(request, report_id)
    if request.method == 'PUT':
        try:
            with transaction.atomic(using=DB):
                ReportVote.objects.get_or_create(report=report, user=request.app_user)
        except IntegrityError:
            pass  # the same user voted twice at the same time: the vote exists, which is what PUT wants
    else:
        ReportVote.objects.filter(report=report, user=request.app_user).delete()

    report = _get_report(request, report_id)
    return ok({
        'report_id': str(report.id),
        'has_voted': report.has_voted,
        'vote_count': report.vote_count,
    })


# --- Photos -----------------------------------------------------------------------------------------

@api(['POST'])
@login_required
def report_photos(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    """JSON {"photo": "<base64 of a JPEG/PNG/WebP>"}. Only the author of the report."""
    report = _get_report(request, report_id)
    if report.creator_id != request.app_user.id:
        raise Forbidden('Only the author of the report can add photos.')

    content, content_type = validate_photo(request.data.get('photo'))
    file_hash = hashlib.sha256(content).hexdigest()
    if ReportPhoto.objects.filter(report=report, file_hash=file_hash).exists():
        raise ApiError(409, 'duplicate_photo', 'This photo was already added to the report.')

    photo = ReportPhoto(report=report, file_hash=file_hash, content_type=content_type)
    photo.file.save(f'{file_hash}{photo.extension}', ContentFile(content), save=False)
    try:
        with transaction.atomic(using=DB):
            photo.save()
            Report.objects.filter(pk=report.pk).update(updated_at=timezone.now())
    except IntegrityError:
        photo.file.delete(save=False)
        raise ApiError(409, 'duplicate_photo', 'This photo was already added to the report.')
    return ok(photo_to_dict(photo, request), status=201)


# --- Status (administrators) ------------------------------------------------------------------------

@api(['PATCH'])
@admin_required
def report_status(request: HttpRequest, report_id: uuid.UUID) -> HttpResponse:
    v = Validator(request.data)
    status_names = list(ReportStatusType.objects.order_by('id').values_list('name', flat=True))
    new_status_name = v.choice('status', status_names)
    v.raise_if_errors()

    with transaction.atomic(using=DB):
        # Lock the row so two administrators cannot change the status at the same time
        report = Report.objects.select_for_update().filter(pk=report_id).first()
        if report is None:
            raise NotFound('Report not found.')
        new_status = ReportStatusType.objects.get(name=new_status_name)
        if report.status_id == new_status.id:
            raise ValidationError({'status': f'The report is already {new_status_name}.'})
        report.status = new_status
        report.save(update_fields=['status', 'updated_at'])
        ReportStatusHistory.objects.create(report=report, new_status=new_status, changed_by=request.app_user)

    return ok(report_to_dict(_get_report(request, report_id)))
