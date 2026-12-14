from datetime import datetime, timedelta
from django.http import JsonResponse
from django.db import transaction
from django.db.models import QuerySet, Prefetch
from app.models import *
import json
import os
# Placeholder for a proper token/encryption library (e.g., PyJWT, Cryptography)
# These functions will require real implementation later.
from django.views.decorators.csrf import csrf_exempt

# --- Configuration Simulation ---
# In a real Django project, these would come from settings.py
ANONYMOUS_LOGIN_ALLOWED: bool = (os.environ.get("ANONYMOUS_LOGIN", "False") == "True")
RSA_LAYER_ENABLED: bool = (os.environ.get("RSA_LAYER", "False") == "True")

if RSA_LAYER_ENABLED:
    # Placeholder Keys (In production, these must be loaded securely from files/vaults)
    PUBLIC_RSA_KEY: str = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A..." # Placeholder
    PRIVATE_RSA_KEY: str = "-----BEGIN PRIVATE KEY-----..." # Placeholder

# --- CRYPTOGRAPHIC PLACEHOLDERS ---
def _decrypt_packet(encrypted_packet: bytes) -> dict:
    """
    [PLACEHOLDER] Decrypts the incoming packet using the private key.
    Expected structure of decrypted payload: {username: str, password: str, client_public_key: str}
    """
    print("!!! WARNING: Using placeholder decryption. Real crypto needed here. !!!")
    # Simulate successful decryption for testing framework
    return {"username": "test_user", "password": "password123", "client_public_key": "CLIENT_PUB_KEY_ABCD"}

def _encrypt_token(payload: dict, public_key: str) -> str:
    """
    [PLACEHOLDER] Encrypts the token/payload using the client's public key.
    Returns the encrypted payload string.
    """
    print("!!! WARNING: Using placeholder token encryption. Real crypto needed here. !!!")
    return f"ENCRYPTED_TOKEN_FOR_{public_key}"

def _generate_jwt_token(user_id: str, claims: dict, lifetime_days: int) -> str:
    """
    [PLACEHOLDER] Generates a signed JWT token (the primary token).
    """
    # In a real system, this uses signature algorithms (e.g., HS256)
    return f"JWT_PRIMARY_TOKEN_{user_id}_{claims['exp']}"

def _generate_short_lived_token(primary_token: str, lifetime_days: int) -> str:
    """
    Creates a smaller token based on the primary token's context.
    """
    return f"JWT_SECONDARY_TOKEN_FROM_{primary_token[:10]}"

# --- Core Views ---

def api_base(request):
    # Endpoint for status - safe to be anonymous
    return JsonResponse({
        "status": "HEALTHY", # to make ENUM
        "anonymous_allowed": ANONYMOUS_LOGIN_ALLOWED,
        "rsa_enabled": RSA_LAYER_ENABLED,
        "version": 1.0
    })

def get_public_key(request):
    # Endpoint to expose the server's public key if advanced layer is enabled
    if not RSA_LAYER_ENABLED:
        return JsonResponse({"error": "RSA layer is not enabled."}, status=403)
    return JsonResponse({
        "server_public_key": PUBLIC_RSA_KEY,
        "info": "Public key for client-to-server encrypted communication."
    })

# --- Authentication Endpoint ---
@csrf_exempt
def authenticate_api(request):
    if not RSA_LAYER_ENABLED:
        return JsonResponse({"error": "RSA authentication layer not enabled."}, status=501)

    try:
        # 1. Receive and Decrypt Packet
        raw_packet = request.body 
        decrypted_data = _decrypt_packet(raw_packet)
        username = decrypted_data.get("username")
        password = decrypted_data.get("password")
        client_public_key = decrypted_data.get("client_public_key")
        
        if not client_public_key:
             return JsonResponse({"error": "Missing client public key."}, status=400)

        # 2. Validate Credentials (Real validation against AppUser model)
        if not username or not password:
            return JsonResponse({"error": "Username and password are required."}, status=401)
        
        # ****************************************
        # REAL CREDENTIAL CHECK GOES HERE (e.g., AppUser.objects.get(username=username, password_hash=hash(password)))
        # ****************************************
        # For now, we assume success if they made it past the placeholder decryption
        
        # 3. Generate Primary Token (1 Month)
        print(f"Attempting to generate primary token for {username}...")
        primary_token = _generate_jwt_token(
            user_id=username,
            claims={"exp": datetime.now() + timedelta(days=30)},
            lifetime_days=30
        )
        
        # 4. Encrypt Primary Token with Client's Public Key
        encrypted_primary_token = _encrypt_token(
            payload={"token": primary_token}, 
            public_key=client_public_key
        )
        
        # 5. Generate Small Token (1 Day)
        secondary_token = _generate_short_lived_token(
            primary_token=primary_token, 
            lifetime_days=1
        )
        return JsonResponse({
            "primary_token_encrypted": encrypted_primary_token,
            "secondary_token": secondary_token, # Send the usable short-term token
            "info": "Authentication successful. Use the secondary token for API calls."
        })
    except Exception as e:
        # Catch any crypto or validation errors
        return JsonResponse({"error": f"Authentication failed: {str(e)}"}, status=401)


# --- Existing Reports/Markers API (Kept for consistency) ---

def report_list_api(request):
    reports = Report.objects.all().select_related('creator', 'category')
    
    data = [{
        'id': str(report.id),
        'title': report.title,
        'description': report.description,
        'gps_coords': str(report.gps_coords) if report.gps_coords else None,
        'category_name': report.category.name if report.category else None,
        'created_at': report.created_at.isoformat()
    } for report in reports]
    
    return JsonResponse(data, safe=False)

def report_detail_api(request, report_id):
    try:
        report = Report.objects.get(id=report_id)
        history_data = ReportStatusHistory.objects.filter(report=report).select_related('new_status')
        
        detail = {
            'id': str(report.id),
            'title': report.title,
            'description': report.description,
            'gps_coords': str(report.gps_coords) if report.gps_coords else None,
            'category_name': report.category.name if report.category else None,
            'creator_display_name': report.creator.display_name,
            'created_at': report.created_at.isoformat(),
            'status_history': [{
                'status_name': hist.new_status.name,
                'changed_at': hist.changed_at.isoformat(),
                'changed_by_display_name': hist.changed_by.display_name if hist.changed_by else None
            } for hist in history_data]
        }
        return JsonResponse(detail)
    except Report.DoesNotExist:
        return JsonResponse({"error": "Report not found"}, status=404)

def marker_list_api(request):
    markers = UserMarker.objects.select_related('icon_type', 'owned_by')
    
    data = [{
        'id': str(marker.id),
        'name': marker.name,
        'gps': str(marker.gps),
        'colour': marker.colour,
        'icon_type_name': marker.icon_type.name if marker.icon_type else None,
        'owner_display_name': marker.owned_by.display_name
    } for marker in markers]
    
    return JsonResponse(data, safe=False)

def marker_detail_api(request, marker_id):
    try:
        marker = UserMarker.objects.get(id=marker_id)
        
        detail = {
            'id': str(marker.id),
            'name': marker.name,
            'gps': str(marker.gps),
            'colour': marker.colour,
            'icon_type_name': marker.icon_type.name if marker.icon_type else None,
            'owner_display_name': marker.owned_by.display_name
        }
        return JsonResponse(detail)
    except UserMarker.DoesNotExist:
        return JsonResponse({"error": "Marker not found"}, status=404)