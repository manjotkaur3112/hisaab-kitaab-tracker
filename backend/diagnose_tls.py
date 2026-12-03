"""Safe HTTPS/TLS diagnostics for the configured Gemini endpoint."""
import os
import ssl
import sys

def main():
    print("Python:", sys.version.split()[0])
    print("OpenSSL:", ssl.OPENSSL_VERSION)
    print("Default verify paths:", ssl.get_default_verify_paths())
    print("REQUESTS_CA_BUNDLE:", os.environ.get("REQUESTS_CA_BUNDLE") or "(not set)")
    try:
        import certifi
        print("certifi bundle:", certifi.where())
    except Exception as exc:
        print("certifi unavailable:", exc)
    try:
        import requests
        url = "https://generativelanguage.googleapis.com"
        response = requests.get(url, timeout=15)
        print("Gemini host HTTPS: connected (HTTP", response.status_code, ")")
        print("TLS verification: enabled")
    except Exception as exc:
        print("Gemini host HTTPS failed:", repr(exc))
        print("This test does not send or inspect your API key.")
        print("If a private network CA is involved, configure REQUESTS_CA_BUNDLE")
        print("with a trusted PEM bundle, or try USE_SYSTEM_CERT_STORE=1 on Windows.")
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
