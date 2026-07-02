import os
import subprocess
import shutil

print("=====================================")
print("MEMBANGUN EXECUTABLE JARVIS")
print("=====================================")

# Pastikan folder dist bersih
if os.path.exists("dist"):
    shutil.rmtree("dist")
if os.path.exists("build"):
    shutil.rmtree("build")

# Perintah PyInstaller
cmd = [
    "pyinstaller",
    "--noconfirm",
    "--onedir",          # Gunakan onedir agar loading lebih cepat dibanding onefile
    "--windowed",        # Sembunyikan terminal console saat running
    "--name=JarvisAgent",
    "--icon=NONE",       # Tambahkan icon.ico di sini jika ada nanti
    "--hidden-import=pandas",
    "--hidden-import=openpyxl",
    "--hidden-import=docx",
    "--hidden-import=pptx",
    "--hidden-import=win32com",
    "--hidden-import=pyautogui",
    "--hidden-import=pyperclip",
    "--hidden-import=psutil",
    "--hidden-import=customtkinter",
    "--hidden-import=PIL",
    "main.py"
]

print("Menjalankan PyInstaller...")
try:
    subprocess.run(cmd, check=True)
    print("\n✅ BERHASIL! File .exe Anda berada di dalam folder 'dist/JarvisAgent/'")
except Exception as e:
    print(f"\n❌ GAGAL: {e}")
    print("Pastikan Anda sudah menginstall pyinstaller (pip install pyinstaller)")
