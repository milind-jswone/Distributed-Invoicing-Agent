import os
import requests
from dotenv import load_dotenv

load_dotenv()

grant_token = os.getenv("ZOHO_GRANT_TOKEN")
client_id = os.getenv("ZOHO_CLIENT_ID")
client_secret = os.getenv("ZOHO_CLIENT_SECRET")

if not all([grant_token, client_id, client_secret]):
    raise SystemExit("Set ZOHO_GRANT_TOKEN, ZOHO_CLIENT_ID, and ZOHO_CLIENT_SECRET first.")

url = "https://accounts.zoho.in/oauth/v2/token"
data = {
    "grant_type": "authorization_code",
    "client_id": client_id,
    "client_secret": client_secret,
    "code": grant_token,
}

response = requests.post(url, data=data, timeout=30)
print("\n[*] Zoho Response:")
print(response.json())
