import os
from dotenv import load_dotenv
from backend.auth import supabase
import hashlib

load_dotenv()

def create_dummy_pro():
    email = "admin@deskagent.com"
    password = "password123"
    pw_hash = hashlib.sha256(password.encode()).hexdigest()

    try:
        # Cek apakah sudah ada
        res = supabase.table("users").select("id").eq("email", email).execute()
        if len(res.data) > 0:
            print(f"Akun {email} sudah ada. Melakukan upgrade ke PRO...")
            user_id = res.data[0]["id"]
            supabase.table("users").update({"plan": "premium", "max_devices": 10}).eq("id", user_id).execute()
        else:
            print(f"Membuat akun {email} sebagai PRO...")
            new_user = {
                "email": email,
                "password_hash": pw_hash,
                "plan": "premium",
                "max_devices": 10,
                "devices": []
            }
            supabase.table("users").insert(new_user).execute()
        
        print("\n--- BERHASIL! ---")
        print(f"Email   : {email}")
        print(f"Password: {password}")
        print("Gunakan kredensial ini untuk login di aplikasi!")
    except Exception as e:
        print("ERROR Supabase:", e)

if __name__ == "__main__":
    create_dummy_pro()
