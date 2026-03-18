import os
import sys
import zipfile
import rarfile
import shutil
import json
import re
import time
import winreg
import requests
import win32clipboard
import win32con
import psutil
import ctypes
import subprocess
import threading
from winotify import Notification, audio

# ─── Paths ────────────────────────────────────────────────────────────────────

SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "steampp_config.json")
ICON_PATH   = os.path.join(SCRIPT_DIR, "icon.ico")
PS1_SCRIPT  = os.path.join(SCRIPT_DIR, "SteamDowngrader.ps1")

ARCHIVE_EXTENSIONS = {".zip", ".rar"}

# ─── Config ───────────────────────────────────────────────────────────────────

def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_config(config):
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=4)


# ─── Message box ──────────────────────────────────────────────────────────────

def msgbox(text, title="Steam++", flags=0x40):
    return ctypes.windll.user32.MessageBoxW(0, text, title, flags)


# ─── SteamDowngrader (first launch only) ──────────────────────────────────────

def run_steam_downgrader():
    config = load_config()

    if config.get("downgrader_ran"):
        print("[*] SteamDowngrader already ran, skipping.")
        return

    if not os.path.exists(PS1_SCRIPT):
        print(f"[!] SteamDowngrader.ps1 not found at: {PS1_SCRIPT}")
        return

    print("[*] Running SteamDowngrader.ps1 for the first time...")

    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-ExecutionPolicy", "Bypass",
                "-File", PS1_SCRIPT,
            ],
            cwd=SCRIPT_DIR,
            check=False,
        )
        print(f"[*] SteamDowngrader.ps1 finished (exit code {result.returncode}).")
        config["downgrader_ran"] = True
        save_config(config)
    except Exception as e:
        print(f"[!] Failed to run SteamDowngrader.ps1: {e}")


# ─── Native folder browser ────────────────────────────────────────────────────

BIF_RETURNONLYFSDIRS = 0x0001
BIF_EDITBOX          = 0x0010
BIF_VALIDATE         = 0x0020
BIF_NEWDIALOGSTYLE   = 0x0040


def browse_for_folder(title="Select your Steam folder"):
    result = [None]

    def _show():
        try:
            import pythoncom
            from win32com.shell import shell

            pythoncom.CoInitialize()

            flags = (
                BIF_RETURNONLYFSDIRS
                | BIF_NEWDIALOGSTYLE
                | BIF_EDITBOX
                | BIF_VALIDATE
            )

            pidl, _, _ = shell.SHBrowseForFolder(
                None, None, title, flags, None, None,
            )

            if pidl:
                path = shell.SHGetPathFromIDList(pidl)
                result[0] = path.decode("utf-8") if isinstance(path, bytes) else path

            pythoncom.CoUninitialize()
        except Exception as e:
            print(f"[!] browse_for_folder error: {e}")

    t = threading.Thread(target=_show)
    t.start()
    t.join()
    return result[0]


# ─── Steam Detection ──────────────────────────────────────────────────────────

def find_steam_locations():
    steam_paths = []

    def add(path):
        if (
            path
            and os.path.exists(os.path.join(path, "steam.exe"))
            and path not in steam_paths
        ):
            steam_paths.append(path)

    for path in [
        r"C:\Program Files (x86)\Steam",
        r"C:\Program Files\Steam",
        r"D:\Steam", r"E:\Steam", r"F:\Steam",
        r"D:\Program Files (x86)\Steam", r"D:\Program Files\Steam",
        r"E:\Program Files (x86)\Steam", r"E:\Program Files\Steam",
    ]:
        add(path)

    for hive, key_path in [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
        (winreg.HKEY_CURRENT_USER,  r"SOFTWARE\Valve\Steam"),
    ]:
        try:
            key = winreg.OpenKey(hive, key_path)
            install_path, _ = winreg.QueryValueEx(key, "InstallPath")
            winreg.CloseKey(key)
            add(install_path)
        except Exception:
            pass

    drives = [
        f"{d}:\\" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        if os.path.exists(f"{d}:\\")
    ]
    for drive in drives:
        for pattern in [
            "Steam\\steam.exe",
            "Program Files\\Steam\\steam.exe",
            "Program Files (x86)\\Steam\\steam.exe",
            "Games\\Steam\\steam.exe",
        ]:
            full = os.path.join(drive, pattern)
            if os.path.exists(full):
                add(os.path.dirname(full))

    return steam_paths


def ask_steam_folder():
    while True:
        chosen = browse_for_folder(
            "Select your Steam folder — the folder that contains steam.exe"
        )

        if chosen is None:
            retry = msgbox(
                "You didn't select a folder.\n\n"
                "Steam++ needs your Steam folder to work.\n\n"
                "Would you like to try again?",
                "Steam++ — No Folder Selected",
                0x34 | 0x30,
            )
            if retry == 6:
                continue
            return None

        if os.path.exists(os.path.join(chosen, "steam.exe")):
            return chosen

        retry = msgbox(
            f"The folder you selected:\n\n"
            f"    {chosen}\n\n"
            f"does not contain steam.exe.\n\n"
            f"Please navigate to the correct Steam folder.\n"
            f"It is usually at:\n"
            f"    C:\\Program Files (x86)\\Steam\n\n"
            f"Would you like to try again?",
            "Steam++ — Wrong Folder",
            0x34 | 0x30,
        )
        if retry == 6:
            continue
        return None


def get_steam_path():
    config = load_config()

    if "steam_path" in config:
        saved = config["steam_path"]
        if os.path.exists(os.path.join(saved, "steam.exe")):
            return saved
        print(f"[!] Saved path no longer valid: {saved}")
        del config["steam_path"]
        save_config(config)

    steam_paths = find_steam_locations()
    print(f"[*] Detected: {steam_paths}")

    if len(steam_paths) == 1:
        config["steam_path"] = steam_paths[0]
        save_config(config)
        print(f"[*] Using: {steam_paths[0]}")
        return steam_paths[0]

    if len(steam_paths) > 1:
        locations_text = "\n".join(f"    {i+1}. {p}" for i, p in enumerate(steam_paths))
        msgbox(
            f"Steam++ found {len(steam_paths)} Steam installations:\n\n"
            f"{locations_text}\n\n"
            f"Click OK then select the correct Steam folder.",
            "Steam++ — Multiple Installs Found",
            0x40,
        )
        chosen = ask_steam_folder()
        if chosen:
            config["steam_path"] = chosen
            save_config(config)
        return chosen

    msgbox(
        "Steam++ couldn't find Steam automatically.\n\n"
        "Click OK then navigate to your Steam folder.\n"
        "It is usually at:\n"
        "    C:\\Program Files (x86)\\Steam",
        "Steam++ — Steam Not Found",
        0x30,
    )
    chosen = ask_steam_folder()
    if chosen:
        config["steam_path"] = chosen
        save_config(config)
    return chosen


# ─── App ID ───────────────────────────────────────────────────────────────────

def extract_app_id(filename):
    """
    Extract a Steam App ID from a filename.
    Looks for sequences of 4-10 digits.
    Returns the first match or None.
    """
    numbers = re.findall(r"\d{4,10}", filename)
    return numbers[0] if numbers else None


# ─── App Name ─────────────────────────────────────────────────────────────────

def get_app_name_from_steam(app_id):
    try:
        url  = f"https://store.steampowered.com/api/appdetails?appids={app_id}"
        resp = requests.get(url, timeout=10)
        data = resp.json()
        if data and str(app_id) in data and data[str(app_id)].get("success"):
            return data[str(app_id)]["data"].get("name")
    except Exception:
        pass
    return None


def has_numbers_in_name(filename):
    base = os.path.splitext(os.path.basename(filename))[0]
    return bool(re.search(r"\d", base))


def get_app_name(archive_path):
    base   = os.path.splitext(os.path.basename(archive_path))[0]
    app_id = extract_app_id(base)
    if app_id:
        name = get_app_name_from_steam(app_id)
        if name:
            return name
    clean = re.sub(r"[_\-]+", " ", base)
    clean = re.sub(r"\s*\d+\s*", " ", clean).strip()
    return clean if clean else base


# ─── Notification ─────────────────────────────────────────────────────────────

def send_notification(app_name):
    try:
        toast = Notification(
            app_id="Steam++",
            title="Steam++",
            msg=f"{app_name} has been imported to Steam.",
            duration="short",
            icon=ICON_PATH if os.path.exists(ICON_PATH) else None,
        )
        toast.set_audio(audio.Default, loop=False)
        toast.show()
    except Exception as e:
        print(f"[!] Notification error: {e}")


# ─── Steam Process Control ────────────────────────────────────────────────────

def kill_steam():
    killed = False
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if proc.info["name"] and proc.info["name"].lower() == "steam.exe":
                print(f"[*] Killing Steam PID {proc.info['pid']} ...")
                proc.terminate()
                killed = True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    if killed:
        time.sleep(3)
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if proc.info["name"] and proc.info["name"].lower() == "steam.exe":
                    proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        time.sleep(1)
        print("[*] Steam terminated.")


def launch_steam(steam_path):
    steam_exe = os.path.join(steam_path, "steam.exe")
    print(f"[*] Launching: {steam_exe}")
    subprocess.Popen([steam_exe], cwd=steam_path)

    for _ in range(30):
        time.sleep(1)
        for proc in psutil.process_iter(["name"]):
            try:
                if proc.info["name"] and proc.info["name"].lower() == "steam.exe":
                    print("[*] Steam is running.")
                    return
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    print("[!] Steam did not appear within 30 seconds.")


# ─── Archive helpers ──────────────────────────────────────────────────────────

def find_files_in_archive(archive, extension):
    """
    Find all entries ending with extension at any depth.
    Skips directory entries.
    """
    return [
        entry for entry in archive.namelist()
        if entry.lower().endswith(extension)
        and not entry.endswith("/")
    ]


def extract_file_flat(archive, entry, dest_dir, dest_filename=None):
    """
    Extract a single entry into dest_dir.
    Uses dest_filename if provided, otherwise the bare basename of the entry.
    """
    filename = dest_filename if dest_filename else os.path.basename(entry)
    if not filename:
        return False

    dest = os.path.join(dest_dir, filename)
    with archive.open(entry) as src, open(dest, "wb") as dst:
        shutil.copyfileobj(src, dst)

    print(f"[+] {os.path.basename(entry)}  →  {dest}")
    return True


# ─── Archive Processing ───────────────────────────────────────────────────────

def process_archive(archive_path):
    print(f"[*] Processing: {archive_path}")

    ext = os.path.splitext(archive_path)[1].lower()
    try:
        if ext == ".zip":
            archive = zipfile.ZipFile(archive_path, "r")
        elif ext == ".rar":
            archive = rarfile.RarFile(archive_path, "r")
        else:
            print("[!] Unsupported format.")
            return
    except Exception as e:
        print(f"[!] Could not open archive: {e}")
        return

    # ── Find files anywhere inside the archive ────────────────────────────────
    lua_files      = find_files_in_archive(archive, ".lua")
    manifest_files = find_files_in_archive(archive, ".manifest")

    print(f"[*] Found {len(lua_files)} .lua file(s):      {lua_files}")
    print(f"[*] Found {len(manifest_files)} .manifest file(s): {manifest_files}")

    if not lua_files and not manifest_files:
        print("[!] No .lua or .manifest files found anywhere in the archive.")
        archive.close()
        return

    steam_path = get_steam_path()
    if not steam_path:
        archive.close()
        return

    # ── Destination directories ───────────────────────────────────────────────
    stplug_dir     = os.path.join(steam_path, "config", "stplug-in")
    depotcache_dir = os.path.join(steam_path, "depotcache")          # steam dir\depotcache
    os.makedirs(stplug_dir,     exist_ok=True)
    os.makedirs(depotcache_dir, exist_ok=True)

    # ── Get app ID from the zip filename ─────────────────────────────────────
    zip_basename = os.path.splitext(os.path.basename(archive_path))[0]
    app_id       = extract_app_id(zip_basename)

    if app_id:
        print(f"[*] App ID detected from zip name: {app_id}")
    else:
        print("[!] No app ID found in zip filename — manifest files won't be prefixed.")

    copied_any = False

    # ── .lua → config\stplug-in  (original name, no prefix) ─────────────────
    for entry in lua_files:
        try:
            if extract_file_flat(archive, entry, stplug_dir):
                copied_any = True
        except Exception as e:
            print(f"[!] Failed to extract {entry}: {e}")

    # ── .manifest → depotcache  (prefixed with appid_) ───────────────────────
    for entry in manifest_files:
        try:
            original_name = os.path.basename(entry)   # e.g. "depot_1234.manifest"

            if app_id:
                # Build  730_depot_1234.manifest
                dest_name = f"{app_id}_{original_name}"
            else:
                dest_name = original_name

            if extract_file_flat(archive, entry, depotcache_dir, dest_filename=dest_name):
                copied_any = True
        except Exception as e:
            print(f"[!] Failed to extract {entry}: {e}")

    archive.close()

    if copied_any:
        app_name = get_app_name(archive_path)
        kill_steam()
        launch_steam(steam_path)
        send_notification(app_name)
        print(f"[*] Done — {app_name} imported. Exiting.")
        time.sleep(2)
        sys.exit(0)


# ─── Clipboard ────────────────────────────────────────────────────────────────

def get_clipboard_files():
    all_found      = []
    numbered_found = []

    try:
        win32clipboard.OpenClipboard()

        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
            files = win32clipboard.GetClipboardData(win32con.CF_HDROP)
            for f in files:
                if (
                    os.path.splitext(f)[1].lower() in ARCHIVE_EXTENSIONS
                    and os.path.isfile(f)
                ):
                    all_found.append(f)
                    if has_numbers_in_name(f):
                        numbered_found.append(f)

        if not all_found and win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            text = (
                win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                .strip()
                .strip('"')
            )
            if (
                os.path.splitext(text)[1].lower() in ARCHIVE_EXTENSIONS
                and os.path.isfile(text)
            ):
                all_found.append(text)
                if has_numbers_in_name(text):
                    numbered_found.append(text)

        win32clipboard.CloseClipboard()
    except Exception:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass

    if numbered_found:
        print(f"[*] Numbered archive(s) detected: {numbered_found}")
        return numbered_found + [f for f in all_found if f not in numbered_found]

    return all_found


# ─── Clipboard Monitor ────────────────────────────────────────────────────────

def monitor_clipboard():
    print("[*] Steam++ running — copy a .zip or .rar to import it.")
    print("[*] Ctrl+C to exit.\n")

    processed = set()

    while True:
        try:
            for f in get_clipboard_files():
                if f not in processed:
                    processed.add(f)
                    process_archive(f)
            time.sleep(1)
        except KeyboardInterrupt:
            print("\n[*] Stopped.")
            break
        except Exception as e:
            print(f"[!] {e}")
            time.sleep(1)


# ─── Entry Point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    run_steam_downgrader()

    if len(sys.argv) > 1:
        file_path = sys.argv[1].strip().strip('"')
        if (
            os.path.isfile(file_path)
            and os.path.splitext(file_path)[1].lower() in ARCHIVE_EXTENSIONS
        ):
            process_archive(file_path)
        else:
            print(f"[!] Not a valid ZIP/RAR: {file_path}")
    else:
        monitor_clipboard()