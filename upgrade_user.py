import os
from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv()

url = os.getenv("SUPABASE_URL")
key = os.getenv("SUPABASE_KEY")

if not url or not key:
    print("Error: Missing Supabase credentials")
    exit(1)

supabase: Client = create_client(url, key)

# Get all users
response = supabase.table("users").select("*").execute()
users = response.data

if not users:
    print("Tidak ada user di database!")
else:
    for u in users:
        print(f"Mengupgrade {u['email']}...")
        supabase.table("users").update({
            "plan": "premium",
            "max_devices": 10
        }).eq("id", u["id"]).execute()
    print("Semua user berhasil diupgrade ke PREMIUM!")
