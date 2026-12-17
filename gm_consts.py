"""Constantes del modo juego: listas de servicios y procesos, umbrales. GPL-3.0-only."""
import psutil


NORMAL, BELOW, ABOVE = psutil.NORMAL_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.ABOVE_NORMAL_PRIORITY_CLASS


HOSTILE_CPU, HOSTILE_CTX = 0.01, 500  # >1 % de un núcleo o >500 cambios de contexto/s durante la partida


PERF_LIMIT = r"\Processor Information(_Total)\% Performance Limit"


# Voz/overlay: no se congelan ni se les baja prioridad (cortaría el audio), pero sí se sacan de los núcleos del juego.
# Discord gastaba 11-23 % de un núcleo P en cada partida sin que ZDGE lo tocara (estaba en games.PROTECT).
CONFINE = ["discord"]


# Mantenimiento de Windows: viven en System32 (no son "de terceros") pero no deben competir con el juego. En una
# partida de Fortnite wuaucltcore.exe (Windows Update) usaba un núcleo entero y TiWorker instalaba a la vez.
WINDOWS_BACKGROUND = ["wuaucltcore.exe", "tiworker.exe", "mousocoreworker.exe", "compattelrunner.exe",
                      "searchindexer.exe", "searchprotocolhost.exe", "searchfilterhost.exe", "dismhost.exe",
                      "sihclient.exe", "musnotificationux.exe", "usoclient.exe"]


REHIBERNATE_S = 30  # Windows Update (UsoSvc, wuauserv) se vuelve a arrancar solo a mitad de partida


MAX_RESTOP = 3  # si Windows lo rearranca más veces, algo lo necesita: se deja en paz (pelear solo genera E/S y eventos)


ANTICHEAT_GRACE_S = 45  # los servicios se paran cuando el antitrampas ya arrancó (FACEIT/Vanguard miran Update y seguridad)


# Por defecto: servicios que despiertan con trabajo pesado y se restauran sin efectos visibles (reports/Servicios de
# Windows al jugar.md). InventorySvc: traza ETW con un núcleo saturado varios minutos cada 6 h.
HIBERNATE_SAFE = ["WSearch", "DoSvc", "wuauserv", "UsoSvc", "BITS", "WerSvc", "DiagTrack", "MapsBroker", "InventorySvc"]


# Opt-in ("aggressive_services": true): sin beneficio medido o cuestan alguna función (Phone Link, impresora...).
# SysMain ya no: con Windows en un SSD pararlo no da nada medible y con disco duro empeora la carga del juego.
HIBERNATE_AGGRESSIVE = ["CDPSvc", "PcaSvc", "edgeupdate", "edgeupdatem", "gupdate", "gupdatem", "Spooler"]


# Servicios de otras empresas que el modo ligero puede pausar: SOLO estos, por su nombre. Antes era al revés (todos
# los de terceros en inicio automático menos los de LIGHT_KEEP) y cualquier servicio que no estuviera en esa lista
# (el de una tableta Wacom, el monitor de un SAI, una licencia por USB) se paraba en plena partida. Son
# actualizadores: esperan sin hacer nada y despiertan a descargar.
LIGHT_THIRD_PARTY = ["MozillaMaintenance", "AdobeARMservice", "brave", "bravem"]


# Solo si consumen: StorSvc gastó un 8 % de un núcleo en una partida y nada en las demás.
# GhostTuneSensors (el servicio de sensores de Ghost Tune, la app anterior del mismo autor): en reposo no gasta nada, pero al detectar un juego
# lee los sensores con un driver de kernel (PawnIO) y llegó al 68 % de un núcleo; con él instalado, Fortnite pasó de
# 3,5 a 6,8 ms de CPU por fotograma (de ~250 a ~142 FPS). Pausarlo no rompe nada: Ghost Tune solo deja de ver sensores hasta que acaba la partida.
REACTIVE = ["StorSvc", "CDPSvc", "GhostTuneSensors"]


REACTIVE_CPU, REACTIVE_HOT_S = 0.03, 20  # >3 % de un núcleo durante 20 s seguidos


# Modo ligero: por defecto solo en los PCs modestos (≤ 8 GB de RAM, ≤ 4 núcleos o Windows en disco duro); en los
# demás, solo si se enciende «Más a fondo». Siempre solo durante la partida y restaurando al salir: el nivel agresivo
# de servicios, más servicios de Windows (LIGHT_WINDOWS), los actualizadores de LIGHT_THIRD_PARTY y la pausa de los
# actualizadores en marcha (LIGHT_SUSPEND).
# LIGHT_KEEP: los procesos que la pausa automática nunca congela aunque su nombre lo parezca (el actualizador de
# Steam, de los drivers, del audio, de los periféricos...).
LIGHT_KEEP = ["nvidia", "amd", "radeon", "intel", "realtek", "audio", "sound", "nahimic", "dolby", "waves", "sonic",
              "logitech", "lghub", "logioptions", "razer", "corsair", "steelseries", "hyperx", "roccat", "wooting",
              "asus", "armoury", "msi", "lenovo", "vantage", "legion", "dell", "alienware", "hpsvc", "omen", "acer",
              "predator", "nitro", "gigabyte", "aorus", "synaptics", "elan", "touchpad", "fan", "thermal", "battery",
              "power", "killer", "vpn", "wireguard", "openvpn", "tailscale", "zerotier", "hamachi", "nord", "proton",
              "steam", "epic", "battle.net", "blizzard", "ubisoft", "uplay", "eabackground", "origin", "rockstar",
              "riot", "vgc", "vgk", "anticheat", "battleye", "faceit", "parsec", "anydesk", "teamviewer", "rustdesk",
              "sunshine", "bluetooth", "defender", "security", "antivirus", "kaspersky", "eset", "avast", "avg",
              "bitdefender", "norton", "mcafee", "malwarebytes", "printer", "clicktorun", "office", "discord",
              "obs", "streamlabs", "spotify", "teams", "zoom", "slack", "whatsapp", "telegram", "zdge",
              # lo que se rompe o pierde trabajo si se para a medias: copias de seguridad, sincronización, máquinas
              # virtuales, gestores de contraseñas y el equipo de streaming o iluminación
              "backup", "macrium", "veeam", "acronis", "sync", "dropbox", "googledrive", "onedrive", "nextcloud",
              "vmware", "virtualbox", "vbox", "docker", "1password", "bitwarden", "keeper", "elgato", "streamdeck",
              "nzxt", "icue", "openrgb", "signalrgb", "voicemeeter", "vb-audio", "wallpaper"]


# carpetas genéricas que no dicen de quién es el servicio (y en las que "rog", "ea"... aparecerían por casualidad)
_GENERIC = ("program files (x86)", "program files", "common files", "programdata", "windowsapps", "appdata")


# Más servicios de Windows que el modo ligero pausa: diagnóstico, telemetría, sincronización de correo y calendario,
# ubicación, el seguimiento de accesos directos, la salud de Update y la IA de Windows 11 (WSAIFabricSvc). Ninguno
# está en el camino de un juego, de la red, del audio ni de los mandos (reports/Servicios de Windows al jugar.md);
# los que no están en marcha no se tocan. Advanced SystemCare y Razer Cortex paran listas parecidas.
LIGHT_WINDOWS = ["DPS", "WdiServiceHost", "WdiSystemHost", "diagsvc", "TrkWks", "dmwappushservice", "lfsvc",
                 "WMPNetworkSvc", "uhssvc", "OneSyncSvc", "MessagingService", "WSAIFabricSvc", "SEMgrSvc", "wisvc",
                 "RetailDemo", "RemoteRegistry", "Fax", "MicrosoftEdgeElevationService"]


# Procesos que el modo ligero pausa solos (además de los que elijas): actualizadores y los widgets y Enlace Móvil de
# Windows. Esperan sin hacer nada útil durante la partida y despiertan a descargar o indexar; pausados no gastan CPU,
# disco ni red, y al cerrar el juego siguen donde estaban. Nada se cierra: no se pierde trabajo. Nunca los de las
# tiendas de juegos, los que cuelgan del propio juego ni los que tienen una ventana visible (un proceso congelado con
# ventana cuelga a quien le mande un mensaje). Los gestores de cierres (crashpad, crashhandler) tampoco: congelado,
# el cierre de una app se convertía en un cuelgue.
LIGHT_SUSPEND = ("update", "updater", "widgets.exe", "widgetservice.exe",
                 "phoneexperiencehost.exe", "yourphone", "adobearm", "jusched")


# la ventana de ZDGE y su motor: pausarlos dejaría la app congelada en plena partida
NEVER_SUSPEND = {"zdge.exe", "pythonw.exe", "msedgewebview2.exe"}
