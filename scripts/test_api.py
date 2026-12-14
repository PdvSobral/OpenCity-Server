import requests
import json
import os

# --- Configuration ---
# Assume the Django server runs on localhost:8000
BASE_URL = "http://localhost:8000/api"

# --- Dummy Credentials (Replace with actual test user if available) ---
# For testing, use values that might pass the placeholder validation
TEST_USERNAME = "test_user"
TEST_PASSWORD = "password123"

# --- Cryptographic Placeholders (Must match server-side placeholders) ---
# Since the server uses placeholders, these must mirror the expected input structure.
DUMMY_CLIENT_PUBLIC_KEY = "CLIENT_PUB_KEY_ABCD"
# The packet format expected by _decrypt_packet in app/views.py
# This is a placeholder and should match what the server placeholder expects
DUMMY_ENCRYPTED_PACKET = b'dummy_encrypted_bytes' 


def run_test(title: str, func):
    print("=" * 50)
    print(f"TEST CASE: {title}")
    try:
        func()
    except Exception as e:
        print(f"!!! CRITICAL TEST FAILURE !!! Error: {e}")
    print("=" * 50 + "\n")


def test_base_status():
    """Tests /api/ - server status, anonymous flag, RSA flag."""
    try:
        response = requests.get(f"{BASE_URL}/")
        response.raise_for_status()
        data = response.json()
        print(f"SUCCESS: Server status is {data.get('status')}.")
        print(f"INFO: Anonymous login allowed: {data.get('anonymous_allowed')}")
        print(f"INFO: RSA layer enabled: {data.get('rsa_enabled')}")
    except requests.exceptions.RequestException as e:
        print(f"FAILURE: Could not connect to server at {BASE_URL}. Is the Django server running? Error: {e}")


def test_public_key_endpoint():
    """Tests /api/public-key/ - retrieves the server's RSA public key."""
    try:
        response = requests.get(f"{BASE_URL}/public-key/")
        response.raise_for_status()
        data = response.json()
        if "server_public_key" in data:
            print("SUCCESS: Retrieved server public key successfully.")
            print(f"KEY_SNIPPET: {data['server_public_key'][:30]}...")
        else:
            print(f"FAILURE: 'server_public_key' not found in response: {data}")
    except requests.exceptions.RequestException as e:
        print(f"FAILURE: Could not connect to public key endpoint. Error: {e}")


def test_anonymous_access():
    """Tests a protected endpoint (like reports list) when anonymous access is allowed."""
    # This assumes report_list_api is designed to accept requests without a token
    def anonymous_call():
        print("Attempting anonymous access to reports list...")
        response = requests.get(f"{BASE_URL}/reports/")
        response.raise_for_status()
        data = response.json()
        print("SUCCESS: Anonymous access to reports list successful.")
        # Optionally, check content type or structure
        # print(f"Received {len(data)} reports.")
    run_test("Anonymous Endpoint Access (e.g., Reports List)", anonymous_call)


def test_successful_login():
    """Tests /api/auth/ with valid credentials (simulating successful crypto path)."""
    def login_call():
        print("Attempting login with VALID credentials...")
        # The payload must match the expected input for the placeholder _decrypt_packet
        payload = {
            "username": TEST_USERNAME,
            "password": TEST_PASSWORD,
            "client_public_key": DUMMY_CLIENT_PUBLIC_KEY
        }
        
        # For the placeholder, we send the data as bytes
        response = requests.post(f"{BASE_URL}/auth/", data=json.dumps(payload).encode('utf-8'))
        response.raise_for_status()
        data = response.json()
        
        if "secondary_token" in data and "primary_token_encrypted" in data:
            print("SUCCESS: Authentication successful. Received secondary token.")
            print(f"Secondary Token Preview: {data['secondary_token'][:20]}...")
        else:
            print(f"FAILURE: Authentication succeeded but response structure was incorrect: {data}")
            
    run_test("Authentication - VALID Credentials", login_call)


def test_failed_login_bad_creds():
    """Tests /api/auth/ with invalid credentials (simulating validation failure)."""
    def login_call():
        print("Attempting login with INVALID credentials...")
        payload = {
            "username": "wrong_user",
            "password": "wrong_password",
            "client_public_key": DUMMY_CLIENT_PUBLIC_KEY
        }
        
        response = requests.post(f"{BASE_URL}/auth/", data=json.dumps(payload).encode('utf-8'))
        
        # Expecting a 401 Unauthorized response
        if response.status_code == 401:
            data = response.json()
            print(f"SUCCESS: Authentication failed correctly (Status 401). Reason: {data.get('error')}")
        else:
            print(f"FAILURE: Expected status 401, got {response.status_code} -> {response.text}")
            
    run_test("Authentication - INVALID Credentials", login_call)


def test_endpoint_detail():
    """Tests a protected-like endpoint (Reports Detail) to ensure routing works."""
    # Note: This endpoint might still require a valid token in production
    def detail_call():
        print("Attempting to hit a detailed endpoint (Reports Detail)...")
        # Assuming report ID 1 exists in your DB
        try:
            response = requests.get(f"{BASE_URL}/reports/1/")
            response.raise_for_status()
            data = response.json()
            print("SUCCESS: Report detail fetch successful.")
            # print(f"Data keys received: {list(data.keys())}")
        except requests.exceptions.RequestException as e:
            print(f"FAILURE: Could not hit report detail endpoint. Error: {e}")
            
    run_test("API Endpoint - Report Detail (/reports/<id>/)", detail_call)


if __name__ == "__main__":
    print("Starting API Test Suite...")
    test_base_status()
    test_public_key_endpoint()
    test_anonymous_access()
    test_successful_login()
    test_failed_login_bad_creds()
    test_endpoint_detail()
    print("Test Suite Finished.")
