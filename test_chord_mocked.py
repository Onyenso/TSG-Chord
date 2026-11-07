#!/usr/bin/env python3
"""
Isolated mock tests for chord service error handling.
No network calls, no credentials, no live API.
"""
import sys
import time
from datetime import datetime, timezone
from unittest.mock import Mock, patch, MagicMock

# Mock Django settings before any imports
mock_settings = Mock()
mock_settings.CHORD_API_BASE_URL = "https://api.chordhq.xyz"
mock_settings.CHORD_API_KEY = "test_key_redacted"
mock_settings.CHORD_WORKSPACE_ID = "ws-test123"
mock_settings.CHORD_TEAMMATE_ID = "tm-test456"

sys.modules['django'] = MagicMock()
sys.modules['django.conf'] = MagicMock()
sys.modules['django.conf'].settings = mock_settings

# Now we can import our module
sys.path.insert(0, '/workspace')
from chord.services import ChordClient, ChordAPIError

print("=" * 70)
print("MOCK TEST SUITE - Chord Service Error Handling")
print("=" * 70)

# Test 1: Network timeout on POST
print("\n1. POST TIMEOUT - Outcome Unknown")
print("-" * 70)
with patch('requests.post') as mock_post:
    import requests
    mock_post.side_effect = requests.Timeout("Connection timeout after 30s")
    
    try:
        ChordClient.create_whatsapp_message_task("conv_123", "test message")
        print("❌ FAIL: Should have raised ChordAPIError")
    except ChordAPIError as e:
        if "Outcome unknown" in str(e):
            print(f"✓ PASS: Correct timeout handling")
            print(f"  Message: {str(e)[:120]}...")
        else:
            print(f"❌ FAIL: Wrong error message: {e}")

# Test 2: Network error on POST
print("\n2. POST NETWORK ERROR")
print("-" * 70)
with patch('requests.post') as mock_post:
    import requests
    mock_post.side_effect = requests.ConnectionError("Connection refused")
    
    try:
        ChordClient.create_whatsapp_message_task("conv_123", "test message")
        print("❌ FAIL: Should have raised ChordAPIError")
    except ChordAPIError as e:
        if "Network error" in str(e):
            print(f"✓ PASS: Network error caught")
            print(f"  Message: {e}")
        else:
            print(f"❌ FAIL: Wrong error message: {e}")

# Test 3: Non-2xx response with error detail truncation
print("\n3. API ERROR WITH TRUNCATION")
print("-" * 70)
with patch('requests.post') as mock_post:
    mock_response = Mock()
    mock_response.ok = False
    mock_response.status_code = 400
    mock_response.text = "A" * 600  # Long error message
    mock_post.return_value = mock_response
    
    try:
        ChordClient.create_whatsapp_message_task("conv_123", "test message")
        print("❌ FAIL: Should have raised ChordAPIError")
    except ChordAPIError as e:
        error_str = str(e)
        if "truncated" in error_str and len(error_str) < 700:
            print(f"✓ PASS: Error detail truncated")
            print(f"  Error length: {len(error_str)} chars")
        else:
            print(f"❌ FAIL: Truncation didn't work: {len(error_str)} chars")

# Test 4: Successful POST with valid JSON
print("\n4. SUCCESSFUL POST")
print("-" * 70)
with patch('requests.post') as mock_post:
    mock_response = Mock()
    mock_response.ok = True
    mock_response.json.return_value = {
        "id": "task_abc123",
        "status": "PENDING",
        "scheduled_at": "2026-11-07T20:30:00Z"
    }
    mock_post.return_value = mock_response
    
    try:
        result = ChordClient.create_whatsapp_message_task("conv_123", "test message")
        if result["id"] == "task_abc123":
            print(f"✓ PASS: Task created successfully")
            print(f"  Task ID: {result['id']}")
        else:
            print(f"❌ FAIL: Unexpected result: {result}")
    except Exception as e:
        print(f"❌ FAIL: Unexpected exception: {e}")

# Test 5: Invalid JSON in successful response
print("\n5. INVALID JSON IN SUCCESS RESPONSE")
print("-" * 70)
with patch('requests.post') as mock_post:
    mock_response = Mock()
    mock_response.ok = True
    mock_response.json.side_effect = ValueError("Invalid JSON")
    mock_post.return_value = mock_response
    
    try:
        ChordClient.create_whatsapp_message_task("conv_123", "test message")
        print("❌ FAIL: Should have raised ChordAPIError")
    except ChordAPIError as e:
        if "Invalid JSON" in str(e):
            print(f"✓ PASS: Invalid JSON caught")
            print(f"  Message: {e}")
        else:
            print(f"❌ FAIL: Wrong error: {e}")

# Test 6: GET timeout during polling
print("\n6. GET TIMEOUT DURING POLLING")
print("-" * 70)
with patch('requests.get') as mock_get:
    import requests
    mock_get.side_effect = requests.Timeout("Read timeout")
    
    try:
        status, task, error = ChordClient.poll_task_status("task_123", timeout_seconds=1, interval_seconds=1)
        if status == "undetermined" and error and "timed out" in error:
            print(f"✓ PASS: Poll timeout handled gracefully")
            print(f"  Status: {status}")
            print(f"  Error: {error[:100]}...")
        else:
            print(f"❌ FAIL: Wrong result: status={status}, error={error}")
    except Exception as e:
        print(f"❌ FAIL: Unexpected exception: {e}")

# Test 7: Polling reaches terminal status
print("\n7. POLLING SUCCESS - TERMINAL STATUS")
print("-" * 70)
with patch('requests.get') as mock_get:
    mock_response = Mock()
    mock_response.ok = True
    mock_response.json.return_value = {
        "id": "task_abc123",
        "status": "COMPLETED",
        "last_error": None
    }
    mock_get.return_value = mock_response
    
    try:
        status, task, error = ChordClient.poll_task_status("task_abc123", timeout_seconds=5, interval_seconds=1)
        if status == "COMPLETED" and error is None:
            print(f"✓ PASS: Terminal status detected")
            print(f"  Status: {status}")
            print(f"  Task ID: {task['id']}")
        else:
            print(f"❌ FAIL: Wrong result: status={status}, error={error}")
    except Exception as e:
        print(f"❌ FAIL: Unexpected exception: {e}")

# Test 8: Polling timeout with no terminal status
print("\n8. POLLING TIMEOUT - STATUS UNDETERMINED")
print("-" * 70)
with patch('requests.get') as mock_get:
    mock_response = Mock()
    mock_response.ok = True
    mock_response.json.return_value = {
        "id": "task_abc123",
        "status": "PROCESSING"
    }
    mock_get.return_value = mock_response
    
    start = time.time()
    status, task, error = ChordClient.poll_task_status("task_abc123", timeout_seconds=2, interval_seconds=1)
    elapsed = time.time() - start
    
    if status == "undetermined" and elapsed >= 2 and task["status"] == "PROCESSING":
        print(f"✓ PASS: Polling timed out correctly")
        print(f"  Status: {status}")
        print(f"  Elapsed: {elapsed:.1f}s")
        print(f"  Last known task status: {task['status']}")
    else:
        print(f"❌ FAIL: Wrong behavior: status={status}, elapsed={elapsed:.1f}s")

# Test 9: Invalid timeout value
print("\n9. INVALID TIMEOUT VALUE")
print("-" * 70)
try:
    ChordClient.poll_task_status("task_123", timeout_seconds=0)
    print("❌ FAIL: Should have raised ValueError")
except ValueError as e:
    if "positive" in str(e):
        print(f"✓ PASS: Invalid timeout rejected")
        print(f"  Message: {e}")
    else:
        print(f"❌ FAIL: Wrong error: {e}")

# Test 10: Increased POST timeout (30s not 10s)
print("\n10. POST TIMEOUT CONFIGURATION")
print("-" * 70)
with patch('requests.post') as mock_post:
    mock_response = Mock()
    mock_response.ok = True
    mock_response.json.return_value = {"id": "task_test"}
    mock_post.return_value = mock_response
    
    ChordClient.create_whatsapp_message_task("conv_123", "test")
    
    call_kwargs = mock_post.call_args[1]
    if call_kwargs.get('timeout') == 30:
        print(f"✓ PASS: POST timeout set to 30s")
    else:
        print(f"❌ FAIL: POST timeout is {call_kwargs.get('timeout')}s, expected 30s")

print("\n" + "=" * 70)
print("MOCK TEST SUITE COMPLETE")
print("=" * 70)
