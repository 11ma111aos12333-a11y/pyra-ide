#!/usr/bin/env python3
"""Optional live provider probe for the embedded Android HTTP server.

This uses a deliberately invalid key.  It must never be given a real credential:
a successful authentication rejection proves that the provider was reached, while
 an TLS/connection error proves that the device/network path is still broken.
"""
import json
import os
import sys
import urllib.error
import urllib.request


DUMMY_KEY = "android-invalid-test-key"
AUTH_MARKERS = (
    "invalid api key",
    "user not found",
    "api key expired",
    "only management keys",
)
NETWORK_MARKERS = (
    "tls",
    "ssl",
    "urlopen error",
    "connection has been closed",
    "connection reset",
    "timed out",
    "timeout",
    "dns",
    "تعذّر الاتصال",
)


def _read_response(request):
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def _workflow_text(value):
    return (str(value or "").replace("%", "%25").replace("\r", "%0D")
            .replace("\n", "%0A")[:1200])


def _notice(message):
    print("::notice title=Android provider probe::" + _workflow_text(message))


def _error(message):
    print("::error title=Android provider probe::" + _workflow_text(message))


def main():
    base = (sys.argv[1] if len(sys.argv) > 1
            else os.environ.get("PYRA_TEST_BASE", "http://127.0.0.1:18000")).rstrip("/")
    try:
        with urllib.request.urlopen(base + "/api/pyra-token", timeout=20) as response:
            token = json.loads(response.read().decode("utf-8")).get("token", "")
        if not token:
            raise ValueError("empty embedded token")
    except Exception as exc:
        _error("Could not obtain the embedded server token: %s" % exc)
        return 1

    payload = json.dumps({
        "provider": "openrouter",
        "apiKey": DUMMY_KEY,
        "keyType": "auto",
    }).encode("utf-8")
    request = urllib.request.Request(
        base + "/api/ai/models", data=payload, method="POST",
        headers={"Content-Type": "application/json", "X-Pyra-Token": token})
    try:
        status, content_type, raw = _read_response(request)
    except Exception as exc:
        _error("Could not call embedded /api/ai/models: %s" % exc)
        return 1

    text = raw.decode("utf-8", errors="replace")
    safe_text = text.replace(DUMMY_KEY, "[redacted]").replace(token, "[redacted]")
    try:
        data = json.loads(text)
    except Exception:
        _error("Embedded response was not JSON (HTTP %s, %s): %s" %
               (status, content_type, safe_text[:500]))
        return 1

    error = str(data.get("error") or "")
    low = error.lower()
    provider_status = data.get("providerStatus")
    summary = "HTTP %s; content-type=%s; error=%s" % (
        status, content_type or "unknown", safe_text[:700])
    print("ANDROID_PROVIDER_PROBE " + summary)

    if data.get("ok") and isinstance(data.get("models"), list):
        _notice("OpenRouter returned a catalog through the embedded Android server (%d models)." %
                len(data["models"]))
        return 0

    # A dummy key is expected to be rejected.  That is still a successful
    # network probe: it proves TLS and the provider HTTP route both worked.
    if provider_status in (401, 403) or any(marker in low for marker in AUTH_MARKERS):
        _notice("OpenRouter was reached and rejected the dummy key as expected: %s" % error[:500])
        return 0

    if any(marker in low for marker in NETWORK_MARKERS):
        _error("The embedded device could not establish the provider connection: %s" % error[:500])
        return 1

    _error("Unexpected embedded/provider response: %s" % summary)
    return 1


if __name__ == "__main__":
    sys.exit(main())
