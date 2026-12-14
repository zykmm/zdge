"""Qué proceso es un juego. Sin inyectar ni leer memoria de nadie: nombres, rutas y lo que Windows ya sabe.

Un juego se reconoce (de más a menos seguro) por:
  1. su nombre exacto (KNOWN + 'targets' de config.json),
  2. la lista de juegos que el propio Windows reconoce (la de la Xbox Game Bar: GameConfigStore),
  3. vivir en una biblioteca de juegos (Steam, Epic, Riot, HoYo, Xbox, GOG, EA, Ubisoft...) con la ventana delante,
  4. cualquier otro programa a pantalla completa que dibuja con la GPU en 3D varios segundos seguidos (Automático).
El primer plano es imprescindible en 3 y 4: Wallpaper Engine también vive en steamapps y dibuja en 3D."""
import contextlib
import json
import ntpath
import os
import re
import winreg
from pathlib import Path

# Nombres exactos: se reconocen vivan donde vivan (fuera de las carpetas de juegos también), siempre con la ventana en
# primer plano (un juego abierto de fondo no activa nada) y sin tener que esperar a que la GPU se ponga a dibujar.
KNOWN = {
    # shooters / competitivos
    "fortniteclient-win64-shipping.exe", "valorant-win64-shipping.exe", "cs2.exe", "csgo.exe", "r5apex.exe",
    "r5apex_dx12.exe", "overwatch.exe", "tslgame.exe", "rainbowsix.exe", "rainbowsix_vulkan.exe", "cod.exe",
    "modernwarfare.exe", "blackops6.exe", "blackopscoldwar.exe", "destiny2.exe", "escapefromtarkov.exe",
    "rustclient.exe", "huntgame.exe", "marvel-win64-shipping.exe", "discovery.exe", "deadlock.exe", "project8.exe",
    "bf2042.exe", "bf6.exe", "haloinfinite.exe", "splitgate-win64-shipping.exe", "xdefiant.exe",
    "paladins.exe", "warframe.x64.exe", "helldivers2.exe", "battlebit.exe",
    # MOBA / estrategia / MMO
    "league of legends.exe", "dota2.exe", "pathofexile.exe", "pathofexile_x64.exe", "pathofexilesteam.exe",
    "pathofexile_x64steam.exe", "wow.exe", "lostark.exe", "ffxiv_dx11.exe", "gw2-64.exe", "sc2_x64.exe",
    "diablo iv.exe", "aoe2de_s.exe", "civilizationvi.exe", "eldenring.exe", "nightreign.exe",
    # HoYo / gacha
    "genshinimpact.exe", "yuanshen.exe", "starrail.exe", "zenlesszonezero.exe", "bh3.exe",
    # sandbox / casual / otros
    "minecraft.windows.exe", "robloxplayerbeta.exe", "left4dead2.exe", "terraria.exe", "stardew valley.exe",
    "palworld-win64-shipping.exe", "osu!.exe", "rocketleague.exe", "fallguys_client_game.exe", "among us.exe",
    "phasmophobia.exe", "lethal company.exe", "brawlhalla.exe", "sotgame.exe", "gta5.exe", "gta5_enhanced.exe",
    "rdr2.exe", "cyberpunk2077.exe", "witcher3.exe", "bg3.exe", "bg3_dx11.exe", "fc25.exe", "fc26.exe",
    "nba2k25.exe", "nba2k26.exe", "forzahorizon5.exe", "eurotrucks2.exe", "geometrydash.exe", "hollow_knight.exe",
}
ROOTS = ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\hoyoplay\\games\\", "\\genshin impact game\\",
         "\\xboxgames\\", "\\gog games\\", "\\gog galaxy\\games\\", "\\ea games\\", "\\origin games\\",
         "\\ubisoft game launcher\\games\\", "\\battle.net\\games\\", "\\rockstar games\\", "\\amazon games\\library\\",
         "\\itch\\apps\\", "\\wargaming.net\\games\\", "\\roblox\\versions\\")
NOT_GAME_DIRS = ("\\wallpaper_engine\\", "\\epic games\\launcher\\", "\\epic games\\epic online services\\",
                 "\\epic games\\eosoverlay\\",
                 "\\riot games\\riot client\\", "\\steamvr\\", "\\steamworks shared\\", "\\soundpad\\",
                 "\\blender\\", "\\lossless scaling\\", "\\epic games\\ue_")
# Trozos del nombre de .exe que viven junto al juego sin serlo: launchers propios del juego (dowser = Paradox,
# PlayGTAV, ffxivboot, start_protected_game = antitrampas de Elden Ring/Armored Core), informes de errores,
# antitrampas, instaladores y navegadores embebidos.
NOT_GAME_NAMES = ("launcher", "crash", "easyanticheat", "_eac", "_be.exe", "battleye", "beservice", "unins", "redist",
                  "webhelper", "cefprocess", "riotclient", "installer", "setup", "bootstrap", "dowser", "playgtav",
                  "boot.exe", "start_protected_game", "errorreport", "bugsplat", "bssndrpt", "crashpad", "eosoverlay",
                  "overlay", "prereq", "dxsetup", "vcredist", "updater", "patcher", "configtool", "settings.exe",
                  "uploader", "anticheat", "vanguard", "dedicated", "server.exe", "editor", "modtool", "benchmark")
# Nunca se aíslan: los launchers (el juego que abren HEREDA su afinidad y prioridad), voz, captura, audio, periféricos,
# antitrampas y PresentMon. Subcadenas del nombre del .exe.
PROTECT = ["steam.exe", "epicgameslauncher", "riotclient", "eadesktop", "ealauncher", "battle.net", "upc.exe",
           "ubisoftconnect", "galaxyclient", "hyp.exe", "launcher", "lunarclient", "lunar client",
           "discord", "obs64", "obs32", "nvcontainer", "nvidia", "lghub", "steelseries", "sonar", "voicemeeter",
           "audio", "presentmon", "easyanticheat", "_eac", "battleye", "beservice", "_be.exe", "vgc", "vgtray",
           "faceit", "mhyprot", "hoyokprotect", "ace-", "eaanticheat"]
# En la ruta del java.exe o en su línea de comandos. Lunar Client lanza el juego con su propio JRE en
# %USERPROFILE%\.lunarclient\jre\...\javaw.exe; el launcher oficial, con %APPDATA%\.minecraft\runtime\...
MINECRAFT_HINTS = ("net.minecraft", "launchwrapper", "cpw.mods", "net.fabricmc", "net.minecraftforge", "org.quiltmc",
                   "com.moonsworth", "lunarclient", "badlion", ".minecraft", "--assetsdir", "--gamedir",
                   "--accesstoken", "org.prismlauncher", "org.multimc", "org.polymc", "featherclient", "\\.feather\\",
                   "minecraft launcher", "\\curseforge\\minecraft\\", "tlauncher", "sklauncher")
MINECRAFT_SERVER = ("nogui", "minecraft_server", "net.minecraft.server.main", "net.minecraft.bundler", "paperclip",
                    "spigot", "bungeecord")
TIPS = {
    "fortniteclient-win64-shipping.exe": "modo Rendimiento, mallas en Bajo, NVIDIA Reflex On + Boost, sin VSync.",
    "valorant-win64-shipping.exe": "Renderizado multihilo On, Reflex On, calidad baja. ZDGE no toca el juego (Vanguard).",
    "genshinimpact.exe": "si la GPU está al máximo, baja resolución de render y sombras. ZDGE no desbloquea FPS: los "
                         "desbloqueadores violan los términos y arriesgan la cuenta.",
    "left4dead2.exe": "si parpadea a pantalla completa: -windowed -noborder en Steam; renderizado multinúcleo activado.",
    "javaw.exe": "Minecraft: OptiFine, VSync off, 2-3 GB de RAM asignada, y comprueba (F3) que usa la GPU NVIDIA.",
}


def epic_dirs() -> list[str]:
    out = []
    base = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for f in base.glob("*.item"):
        try:
            loc = json.loads(f.read_text(encoding="utf-8", errors="replace")).get("InstallLocation")
        except (OSError, ValueError, AttributeError):
            continue
        if loc:
            out.append(loc.replace("/", "\\").rstrip("\\").lower() + "\\")
    return out


# Programas que se ponen a pantalla completa y tiran de GPU sin ser juegos (detección genérica, punto 4).
NOT_GAME_APPS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
                 "arc.exe", "iexplore.exe", "msedgewebview2.exe", "vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe",
                 "mpv.exe", "potplayermini64.exe", "potplayer64.exe", "wmplayer.exe", "video.ui.exe", "microsoft.media.player.exe",
                 "spotify.exe", "netflix.exe", "obs64.exe", "obs32.exe", "streamlabs obs.exe", "discord.exe", "explorer.exe",
                 "applicationframehost.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
                 "lockapp.exe", "logonui.exe", "dwm.exe", "mstsc.exe", "teamviewer.exe", "anydesk.exe", "parsecd.exe",
                 "moonlight.exe", "zdge.exe", "claude.exe", "code.exe", "devenv.exe", "blender.exe", "resolve.exe",
                 "photoshop.exe", "afterfx.exe", "adobe premiere pro.exe", "steamwebhelper.exe", "nvidia app.exe",
                 "nvcontainer.exe", "powerpnt.exe", "winword.exe", "excel.exe", "acrobat.exe", "acrord32.exe",
                 "wallpaper64.exe", "wallpaper32.exe", "lively.exe", "livelywpf.exe", "screenclippinghost.exe",
                 "snippingtool.exe", "magnify.exe", "taskmgr.exe", "systemsettings.exe", "windowsterminal.exe",
                 # más reproductores, centros multimedia, streaming y editores 3D que se ponen a pantalla completa
                 "kodi.exe", "plex.exe", "plex htpc.exe", "stremio.exe", "jellyfin media player.exe", "smplayer.exe",
                 "kmplayer.exe", "gom.exe", "aimp.exe", "foobar2000.exe", "itunes.exe", "zoom.exe", "ms-teams.exe",
                 "teams.exe", "slack.exe", "whatsapp.exe", "telegram.exe", "msedge_proxy.exe", "unity.exe",
                 "unityhub.exe", "unrealeditor.exe", "ue4editor.exe", "godot.exe", "maya.exe", "3dsmax.exe",
                 "cinema 4d.exe", "houdini.exe", "substancepainter.exe", "davinci resolve.exe", "capcut.exe",
                 "medal.exe", "outplayed.exe", "overwolf.exe", "geforcenow.exe", "xboxpcapp.exe", "gamebar.exe",
                 "steam.exe", "epicgameslauncher.exe", "riotclientservices.exe", "riotclientux.exe", "eadesktop.exe",
                 "battle.net.exe", "upc.exe", "galaxyclient.exe", "hyp.exe", "lossless scaling.exe", "rtss.exe",
                 "msiafterburner.exe", "hwinfo64.exe", "cpuz.exe", "gpu-z.exe", "nvidia share.exe", "radeonsoftware.exe",
                 "lunar client.exe", "badlion client.exe", "feather launcher.exe", "minecraftlauncher.exe")
GPU_MIN = 8.0  # % del motor 3D: un juego, aunque esté en un menú, pasa de aquí; un vídeo o una web, no
BAD_DIRS = ("\\redist", "\\_commonredist", "\\directx", "\\vcredist", "\\easyanticheat", "\\battleye",
            "\\engine\\extras", "\\crashreport", "\\prereq", "\\support\\", "\\installer", "\\launcher\\",
            "\\tools\\", "\\binaries\\thirdparty", "\\dotnet")


def windows_games() -> dict[str, str]:
    """{nombre.exe: ruta} de los juegos que Windows ya reconoce (Game Bar/GameConfigStore): Windows los marca con su
    propia base de datos de juegos al abrirlos. Incluye juegos fuera de cualquier biblioteca (p. ej. Epic en la
    carpeta del usuario, Minecraft de Lunar)."""
    out: dict[str, str] = {}
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                                      r"System\GameConfigStore\Children") as root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            with contextlib.suppress(OSError), winreg.OpenKey(root, sub) as k:
                path = str(winreg.QueryValueEx(k, "MatchedExeFullPath")[0])
                name = ntpath.basename(path).lower()
                if name and name not in NOT_GAME_APPS and name not in ("java.exe", "javaw.exe"):
                    out[name] = path
    return out


def _main_exe(folder: Path, depth: int = 5) -> str:
    """El .exe del juego dentro de su carpeta: el que no es launcher/antitrampas/instalador; con -Shipping (Unreal)
    o el más grande. Vale para Steam, Epic, Riot, Xbox y GOG sin conocer cada juego."""
    best, score = "", -1.0
    top = len(folder.parts)
    with contextlib.suppress(OSError):
        for cur, subdirs, files in os.walk(folder):
            low = cur.lower() + "\\"
            if any(b in low for b in BAD_DIRS) or len(Path(cur).parts) - top >= depth:
                subdirs.clear()
                if any(b in low for b in BAD_DIRS):
                    continue
            for f in files:
                n = f.lower()
                if not n.endswith(".exe") or any(s in n for s in NOT_GAME_NAMES) or n in NOT_GAME_APPS:
                    continue
                with contextlib.suppress(OSError):
                    sc = os.path.getsize(os.path.join(cur, f)) / 2**20
                    sc += 10_000 if "-shipping" in n or n in KNOWN else 0
                    sc += 500 if folder.name.lower().replace(" ", "")[:5] in n.replace(" ", "") else 0
                    if "-shipping_" in n:  # FortniteClient-Win64-Shipping_EAC_EOS.exe: el lanzador del antitrampas
                        sc -= 20_000
                    if sc > score:
                        best, score = os.path.join(cur, f), sc
    return best


def _steam_libraries() -> list[Path]:
    roots = []
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
        roots.append(Path(str(winreg.QueryValueEx(k, "SteamPath")[0])))
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        roots.append(Path(pf or "") / "Steam")
    libs = []
    for r in roots:
        with contextlib.suppress(OSError):
            vdf = (r / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="ignore")
            libs += [Path(m.replace("\\\\", "\\")) / "steamapps" for m in re.findall(r'"path"\s+"([^"]+)"', vdf)]
        libs.append(r / "steamapps")
    return [d for d in dict.fromkeys(p.resolve() for p in libs) if d.is_dir()]


def _steam_icon(lib: Path, appid: str) -> str:
    """El icono que enseña Steam en su biblioteca (appcache/librarycache/<appid>/<hash>.jpg), por si el .exe no trae."""
    for cache in (lib.parent / "appcache" / "librarycache" / appid, lib.parent / "appcache" / "librarycache"):
        with contextlib.suppress(OSError):
            for f in cache.iterdir():
                n = f.name.lower()
                if re.fullmatch(r"[0-9a-f]{40}\.jpg", n) or n == f"{appid}_icon.jpg":
                    return str(f)
    return ""


# Tiendas que instalan juegos y se registran en "Aplicaciones instaladas" de Windows: carpeta -> tienda
STORE_DIRS = {"\\battle.net\\": "Battle.net", "\\blizzard": "Battle.net", "\\ea games\\": "EA", "\\origin games\\": "EA",
              "\\electronic arts\\": "EA", "\\ubisoft game launcher\\games\\": "Ubisoft", "\\ubisoft\\": "Ubisoft",
              "\\rockstar games\\": "Rockstar", "\\amazon games\\library\\": "Amazon", "\\wargaming.net\\games\\": "Wargaming",
              "\\hoyoplay\\games\\": "HoYoverse", "\\gog games\\": "GOG", "\\gog galaxy\\games\\": "GOG",
              "\\itch\\apps\\": "itch.io", "\\steamapps\\common\\": "Steam", "\\epic games\\": "Epic Games",
              "\\riot games\\": "Riot Games", "\\xboxgames\\": "Xbox"}
# Palabras enteras del nombre en «Aplicaciones instaladas»: «app» descartaba Apparition y «galaxy», Galaxy on Fire.
NOT_GAME_TITLES = ("launcher", "client", "redistributable", "runtime", "app", "desktop", "connect", "anti-cheat",
                   "anticheat", "battleye", "vanguard", "toolkit", "sdk", "editor", "galaxy client", "overlay",
                   "dedicated server", "tools")
_NOT_GAME_TITLE = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in NOT_GAME_TITLES) + r")\b", re.I)


def _registered_games() -> list[tuple[str, str, str, str]]:
    """(carpeta, nombre, tienda, icono) de los juegos que su instalador registró en Windows (Battle.net, EA, Ubisoft,
    Rockstar...): Aplicaciones instaladas sabe su carpeta, su nombre bonito y su icono (DisplayIcon)."""
    out = []
    keys = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")]
    for hive, path in keys:
        with contextlib.suppress(OSError), winreg.OpenKey(hive, path) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with contextlib.suppress(OSError):
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        def val(n):
                            with contextlib.suppress(OSError):
                                return str(winreg.QueryValueEx(k, n)[0])
                            return ""
                        loc, title = val("InstallLocation").strip('" '), val("DisplayName")
                        low = loc.lower().rstrip("\\") + "\\"
                        store = next((v for d, v in STORE_DIRS.items() if d in low), None)
                        if not (loc and title and store) or _NOT_GAME_TITLE.search(title):
                            continue
                        if any(d in low for d in NOT_GAME_DIRS) or not os.path.isdir(loc):
                            continue
                        icon = val("DisplayIcon").split(",")[0].strip('" ')
                        out.append((loc, title, store, icon if icon.lower().endswith((".ico", ".exe")) else ""))
    return out


RIOT_TITLES = {"valorant": "VALORANT", "league_of_legends": "League of Legends", "bacon": "Legends of Runeterra",
               "lion": "2XKO"}
# Battle.net: el código con el que su launcher abre cada juego directamente (Battle.net.exe --exec="launch <código>")
BNET_CODES = {"overwatch.exe": "Pro", "wow.exe": "WoW", "diablo iv.exe": "Fen", "sc2_x64.exe": "S2", "sc2.exe": "S2",
              "hearthstone.exe": "WTCG", "diablo iii64.exe": "D3", "heroesofthestorm_x64.exe": "Hero", "cod.exe": "AUKS"}


def _epic_app(folder: Path) -> str:
    """El AppName de Epic de un juego instalado: .egstore/*.mancpn si está (el launcher clásico), si no el nombre de la
    carpeta, que es el que Epic usa en la mayoría (Fortnite)."""
    with contextlib.suppress(OSError):
        for f in (folder / ".egstore").glob("*.mancpn"):
            with contextlib.suppress(ValueError):
                d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
                parts = [d.get(k, "") for k in ("CatalogNamespace", "CatalogItemId", "AppName")]
                if all(parts):
                    return ":".join(parts)
                if d.get("AppName"):
                    return d["AppName"]
    return folder.name


def _xbox_aumid(content: Path) -> str:
    """shell:AppsFolder\\<familia>!<app> de un juego de Xbox/Microsoft Store: su .exe no se puede abrir directamente.
    La familia es el nombre del paquete (appxmanifest.xml) y el id del editor (registro de paquetes de Windows)."""
    with contextlib.suppress(OSError):
        xml = (content / "appxmanifest.xml").read_text(encoding="utf-8", errors="ignore")
        name = re.search(r'<Identity[^>]*\sName="([^"]+)"', xml)
        app = re.search(r'<Application[^>]*\sId="([^"]+)"', xml)
        if not (name and app):
            return ""
        repo = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repo) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                full = winreg.EnumKey(root, i)
                if full.lower().startswith(name.group(1).lower() + "_"):
                    return f"{name.group(1)}_{full.rsplit('_', 1)[-1]}!{app.group(1)}"
    return ""


def _protocol(scheme: str) -> bool:
    """¿Hay un programa que abra los enlaces scheme:// (Steam, Epic, Ubisoft)?"""
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme + r"\shell\open\command"):
        return True
    return False


def _riot_client() -> str:
    path = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Riot Games" / "RiotClientInstalls.json"
    with contextlib.suppress(OSError, ValueError, AttributeError):
        d = json.loads(path.read_text(encoding="utf-8"))
        for k in ("rc_default", "rc_live", "rc_beta"):
            if d.get(k) and os.path.isfile(d[k]):
                return os.path.normpath(d[k])
    return ""


def _battlenet() -> str:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        exe = Path(base or "") / "Battle.net" / "Battle.net.exe"
        if base and exe.is_file():
            return str(exe)
    return ""


def _ubisoft_id(path: str) -> str:
    """El id de Ubisoft Connect de un juego instalado (uplay://launch/<id>/0), por su carpeta."""
    low = path.lower().replace("/", "\\")
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                                      r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs") as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            gid = winreg.EnumKey(root, i)
            with contextlib.suppress(OSError), winreg.OpenKey(root, gid) as k:
                d = str(winreg.QueryValueEx(k, "InstallDir")[0]).lower().replace("/", "\\").rstrip("\\") + "\\"
                if d != "\\" and low.startswith(d):
                    return gid
    return ""


def launch_plan(g: dict) -> dict:
    """Cómo abrir un juego instalado directamente, sin pasar por la biblioteca de su tienda:
    {kind: uri|exe|none, target, args, cwd, via, why}. La tienda sigue haciendo lo suyo (sesión, actualizaciones,
    antitrampas): ZDGE solo le pide que lo inicie, igual que un acceso directo del escritorio. Nunca guarda ni
    escribe contraseñas: si la tienda no tiene la sesión iniciada, la pedirá ella."""
    L, path = g.get("launch") or {}, g.get("path") or ""
    name = ntpath.basename(path).lower()
    direct = {"kind": "exe", "target": path, "args": "", "cwd": ntpath.dirname(path), "via": "", "why": ""}
    if L.get("steam"):
        if _protocol("steam"):
            return {"kind": "uri", "target": f"steam://rungameid/{L['steam']}", "args": "", "cwd": "", "via": "Steam", "why": ""}
        return direct  # el juego arranca Steam él solo si lo necesita
    if L.get("epic") is not None and g.get("store") == "Epic Games":
        if not _protocol("com.epicgames.launcher"):
            return {"kind": "none", "target": "", "args": "", "cwd": "", "via": "Epic Games", "why": "epic_missing"}
        from urllib.parse import quote
        app = L["epic"] or ntpath.basename(ntpath.dirname(path))
        return {"kind": "uri", "target": f"com.epicgames.launcher://apps/{quote(app, safe='')}?action=launch&silent=true",
                "args": "", "cwd": "", "via": "Epic Games", "why": ""}
    if L.get("riot"):
        rc = _riot_client()
        if not rc:
            return {"kind": "none", "target": "", "args": "", "cwd": "", "via": "Riot Client", "why": "riot_missing"}
        return {"kind": "exe", "target": rc, "args": f"--launch-product={L['riot']} --launch-patchline={L.get('patchline') or 'live'}",
                "cwd": ntpath.dirname(rc), "via": "Riot Client", "why": ""}
    if L.get("xbox"):
        return {"kind": "uri", "target": "shell:AppsFolder\\" + L["xbox"], "args": "", "cwd": "", "via": "Xbox", "why": ""}
    if name in BNET_CODES and (bnet := _battlenet()):
        return {"kind": "exe", "target": bnet, "args": f'--exec="launch {BNET_CODES[name]}"', "cwd": ntpath.dirname(bnet),
                "via": "Battle.net", "why": ""}
    if g.get("store") == "Ubisoft" and (gid := _ubisoft_id(path)) and _protocol("uplay"):
        return {"kind": "uri", "target": f"uplay://launch/{gid}/0", "args": "", "cwd": "", "via": "Ubisoft Connect", "why": ""}
    if g.get("store") == "Minecraft":
        return dict(direct, via=ntpath.basename(path).removesuffix(".exe"))  # su launcher: ahí se elige versión y cuenta
    return direct


STEAM_NOT_GAMES = ("steamworks common redistributables", "steamvr", "proton", "steam linux runtime",
                   "wallpaper engine", "soundpad", "lossless scaling", "blender", "steam audio", "dedicated server",
                   " sdk", "authoring tools", "mod tools", "workshop tool", "source filmmaker", "rpg maker",
                   "gamemaker", "godot engine", "unity hub", "fpsvr", "ovr toolkit", "virtual desktop", "obs studio")


def installed() -> list[dict]:
    """Juegos instalados: [{exe, path, title, store}]. Steam, Epic (también en la carpeta del usuario), Riot, Xbox,
    GOG y lo que Windows ya reconoce como juego. Solo lee carpetas y registro; tarda ~1 s la primera vez."""
    found: dict[str, dict] = {}

    def add(path: str, title: str, store: str, icon: str = "", alt: str = "", launch: dict | None = None) -> None:
        """icon: mejor que el del .exe (Riot guarda uno de 256 px aparte). alt: solo si el .exe no trae icono.
        launch: cómo pedirle a su tienda que lo abra (launch_plan)."""
        if path and os.path.isfile(path):
            found.setdefault(ntpath.basename(path).lower(), {"exe": ntpath.basename(path), "path": path,
                                                             "title": title, "store": store,
                                                             "icon": icon if icon and os.path.isfile(icon) else "",
                                                             "icon_alt": alt if alt and os.path.isfile(alt) else "",
                                                             "launch": launch or {}})

    for lib in _steam_libraries():
        for acf in lib.glob("appmanifest_*.acf"):
            with contextlib.suppress(OSError):
                txt = acf.read_text(encoding="utf-8", errors="ignore")
                name = re.search(r'"name"\s+"([^"]+)"', txt)
                inst = re.search(r'"installdir"\s+"([^"]+)"', txt)
                appid = re.search(r'"appid"\s+"(\d+)"', txt)
                if name and inst and not any(n in name.group(1).lower() for n in STEAM_NOT_GAMES):
                    add(_main_exe(lib / "common" / inst.group(1)), name.group(1), "Steam",
                        alt=_steam_icon(lib, appid.group(1)) if appid else "",
                        launch={"steam": appid.group(1)} if appid else None)
    epic = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for f in epic.glob("*.item"):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
            if d.get("bIsApplication", True) and d.get("InstallLocation"):
                exe = d.get("LaunchExecutable") or ""
                full = os.path.join(d["InstallLocation"], exe)
                app = ":".join(d.get(k, "") for k in ("CatalogNamespace", "CatalogItemId", "AppName"))
                add(full if exe and not any(s in exe.lower() for s in NOT_GAME_NAMES)
                    else _main_exe(Path(d["InstallLocation"])), d.get("DisplayName") or "", "Epic Games",
                    launch={"epic": app if app.count(":") == 2 and all(app.split(":")) else d.get("AppName") or ""})
    for base in (Path.home() / "Epic Games", Path(os.environ.get("ProgramFiles", "")) / "Epic Games",
                 Path(os.environ.get("ProgramFiles(x86)", "")) / "Epic Games"):  # el launcher nuevo no deja .item
        with contextlib.suppress(OSError):
            for g in base.iterdir():
                if g.is_dir() and g.name.lower() not in ("launcher", "directxredist", "epic online services"):
                    add(_main_exe(g), g.name, "Epic Games", launch={"epic": _epic_app(g)})
    riot = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Riot Games" / "Metadata"
    for y in riot.glob("*/*.product_settings.yaml"):
        with contextlib.suppress(OSError):
            m = re.search(r'product_install_full_path:\s*"?([^"\r\n]+)', y.read_text(encoding="utf-8", errors="ignore"))
            if m and "riot client" not in m.group(1).lower():  # su .ico de 256 px: el del .exe es de 32
                product, _, line = y.parent.name.partition(".")  # valorant.live, league_of_legends.live
                add(_main_exe(Path(m.group(1))), RIOT_TITLES.get(product, ""), "Riot Games",
                    str(y.with_name(y.parent.name + ".ico")), launch={"riot": product, "patchline": line or "live"})
    for drive in ("C:", "D:", "E:", "F:"):
        with contextlib.suppress(OSError):
            for g in Path(drive + "\\XboxGames").iterdir():
                add(_main_exe(g / "Content"), g.name, "Xbox", launch={"xbox": _xbox_aumid(g / "Content")})
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                                      r"SOFTWARE\WOW6432Node\GOG.com\Games") as gog:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(gog, i)
            except OSError:
                break
            i += 1
            with contextlib.suppress(OSError), winreg.OpenKey(gog, sub) as k:
                exe = str(winreg.QueryValueEx(k, "exe")[0])
                ico = next(iter(sorted(Path(exe).parent.glob("goggame-*.ico"))), None)
                add(exe, str(winreg.QueryValueEx(k, "gameName")[0]), "GOG", alt=str(ico or ""))
    for loc, title, store, icon in _registered_games():
        add(_main_exe(Path(loc)), title, store, icon=icon)
    for name, path in windows_games().items():
        add(path, "", "Windows")
    # Minecraft (Java): el juego es javaw.exe, que ZDGE reconoce por su línea de comandos; aquí, su launcher (icono)
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for launcher, title in ((local / "Programs" / "Lunar Client" / "Lunar Client.exe", "Minecraft · Lunar Client"),
                            (local / "Programs" / "Badlion Client" / "Badlion Client.exe", "Minecraft · Badlion"),
                            (local / "Programs" / "Feather Launcher" / "Feather Launcher.exe", "Minecraft · Feather"),
                            (Path(os.environ.get("ProgramFiles(x86)", "")) / "Minecraft Launcher" / "MinecraftLauncher.exe",
                             "Minecraft")):
        if launcher.is_file() and "javaw.exe" not in found:
            found["javaw.exe"] = {"exe": "javaw.exe", "path": str(launcher), "title": title, "store": "Minecraft", "icon_alt": "",
                                  "icon": ""}
    return sorted(found.values(), key=lambda g: (g["title"] or g["exe"]).lower())


def is_minecraft(name: str, cmdline: list[str], exe: str = "") -> bool:
    """Solo el nombre no basta (javaw.exe es cualquier Java). La línea trae el token de sesión: no se guarda ni imprime.
    Un servidor de Minecraft no es un juego que haya que priorizar."""
    if name.lower() not in ("java.exe", "javaw.exe"):
        return False
    line = (exe + " " + " ".join(cmdline)).lower()
    return any(h in line for h in MINECRAFT_HINTS) and not any(s in line for s in MINECRAFT_SERVER)


class Library:
    """Qué es un juego para este PC. cfg["trigger"]: "any_fullscreen" (Automático: todo lo de arriba) o "library"
    (solo los juegos que el usuario eligió en 'targets')."""

    def __init__(self, cfg: dict, learned: Path | None = None):
        self.mode = cfg.get("trigger", "any_fullscreen")
        self.targets = {t.lower() for t in cfg.get("targets", [])}
        self.names = KNOWN | self.targets
        self.epic = epic_dirs()
        self.java: dict[tuple[int, float], bool] = {}  # (pid, create_time) -> ¿es Minecraft? (la línea se lee 1 vez)
        self.learned_path = learned
        self.learned: dict[str, str] = {}
        if learned:
            with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):
                self.learned = {k.lower(): v for k, v in json.loads(learned.read_text(encoding="utf-8")).items()}
        self.windows: set[str] = set()
        self.pending: str | None = None  # desconocido que parece juego: se aprende si la partida es de verdad
        self._seen = 0.0
        self.refresh()

    def refresh(self, every_s: float = 300) -> None:
        """La lista de Windows cambia al abrir un juego nuevo: se relee cada 5 min."""
        import time
        if time.monotonic() - self._seen >= every_s or not self._seen:
            self._seen = time.monotonic()
            self.windows = set(windows_games())

    def set_cfg(self, cfg: dict) -> None:
        self.mode = cfg.get("trigger", "any_fullscreen")
        self.targets = {t.lower() for t in cfg.get("targets", [])}
        self.names = KNOWN | self.targets

    def by_name(self) -> set[str]:
        """Nombres que bastan para abrir una sesión aunque la ventana no esté delante."""
        if self.mode == "library":
            return self.targets
        return self.names | self.windows | set(self.learned)

    def needs_gpu(self, name: str) -> bool:
        """Solo está en la lista de la Game Bar (que también marca apps que no son juegos): para contar como juego
        además tiene que estar dibujando con la GPU."""
        return name in self.windows and name not in self.names and name not in self.learned

    def learn(self, exe: str) -> None:
        """Un juego detectado por su comportamiento (pantalla completa + GPU): la próxima vez, por su nombre."""
        name = ntpath.basename(exe).lower()
        if not name or name in self.learned or not self.learned_path:
            return
        self.learned[name] = exe
        with contextlib.suppress(OSError):
            self.learned_path.parent.mkdir(parents=True, exist_ok=True)
            self.learned_path.write_text(json.dumps(self.learned, indent=1), encoding="utf-8")

    def in_game_dir(self, exe: str) -> bool:
        e = exe.lower()
        return not any(d in e for d in NOT_GAME_DIRS) and (
            any(r in e for r in ROOTS) or any(e.startswith(d) for d in self.epic))

    def owns(self, exe: str) -> bool:
        """Pertenece a un juego (o a su antitrampas): ZDGE nunca lo trata como programa de fondo."""
        name = ntpath.basename(exe).lower()
        return name in self.names or name in self.windows or name in self.learned or self.in_game_dir(exe)

    def is_game(self, exe: str) -> bool:
        name = ntpath.basename(exe).lower()
        if self.mode == "library":
            return name in self.targets
        return name in self.by_name() or (self.in_game_dir(exe) and not any(s in name for s in NOT_GAME_NAMES))

    @staticmethod
    def looks_like_game(name: str) -> bool:
        """Para la detección genérica: no es un navegador, reproductor, launcher, antitrampas..."""
        n = name.lower()
        return bool(n) and n not in NOT_GAME_APPS and not any(s in n for s in NOT_GAME_NAMES + tuple(PROTECT))


class Stable:
    """El mismo juego `need` sondeos seguidos: un splash o un alt-tab fugaz no abre una sesión."""

    def __init__(self, need: int = 3):
        self.need, self.last, self.n = need, None, 0

    def see(self, key) -> bool:
        self.n = self.n + 1 if key is not None and key == self.last else int(key is not None)
        self.last = key
        return self.n >= self.need
