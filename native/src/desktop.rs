//! Lo que ZDGE.exe hace además de la ventana (antes lo hacía la app de Tauri): los modos de arranque de la tarea
//! «ZDGE», una sola ventana abierta y el icono junto al reloj.
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};

use tray_icon::menu::{Menu, MenuEvent, MenuItem};
use tray_icon::{Icon, MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn quiet(cmd: &mut Command) -> &mut Command {
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).creation_flags(CREATE_NO_WINDOW)
}

/// `ZDGE.exe --start`: la entrada «ZDGE» de Administrador de tareas › Aplicaciones de arranque. Solo pide a Windows
/// lanzar la tarea «ZDGE», que arranca el motor con permisos de administrador sin aviso de UAC. Sin ventanas.
pub fn start_task() -> i32 {
    quiet(Command::new("schtasks").args(["/Run", "/TN", "ZDGE"])).status().map_or(1, |s| s.code().unwrap_or(1))
}

/// El motor pide que se le vuelva a lanzar: ZDGE se actualizó y ya no hay ninguna partida en marcha.
const EXIT_UPDATED: i32 = 75;

/// ¿Está ZDGE en Archivos de programa (solo los administradores pueden cambiarlo)?
pub(crate) fn protected(root: &std::path::Path) -> bool {
    let low = root.to_string_lossy().to_lowercase();
    ["ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"].iter().filter_map(|v| std::env::var(v).ok()).any(|r| {
        let r = r.trim_end_matches('\\').to_lowercase();
        !r.is_empty() && low.starts_with(&format!("{r}\\"))
    })
}

/// Con qué Python se ejecuta lo que puede ir con administrador. Nunca el primero que aparezca en el PATH de una
/// instalación protegida: cualquier programa del usuario puede poner su propio python.exe delante en el PATH.
/// 1. el de ZDGE (runtime\, dentro de la carpeta protegida);
/// 2. la ruta absoluta que apuntó la instalación en la tarea (`--engine "C:\...\pythonw.exe"`);
/// 3. solo desde el código fuente (carpeta sin proteger, donde el código ya lo puede cambiar el usuario y la tarea no
///    lleva privilegios máximos): pythonw o python del PATH.
fn pythons(root: &std::path::Path, python: Option<String>) -> Vec<String> {
    let bundled = root.join("runtime").join("pythonw.exe");
    if bundled.is_file() {
        return vec![bundled.to_string_lossy().into_owned()];
    }
    if let Some(p) = python.filter(|p| std::path::Path::new(p).is_absolute() && std::path::Path::new(p).is_file()) {
        return vec![p];
    }
    if protected(root) {
        return Vec::new();
    }
    vec!["pythonw".into(), "python".into()]
}

/// `ZDGE.exe --engine [pythonw]`: lo que ejecuta la tarea. El motor de Python corre oculto debajo de este proceso,
/// así que en el Administrador de tareas se ve «ZDGE» con su icono. «Finalizar tarea» sobre ZDGE lo apaga: el motor
/// lo nota, deja todo como estaba y se cierra.
pub fn run_engine(python: Option<String>) -> i32 {
    let Some(root) = crate::engine::zdge_root() else { return 2 };
    let script = root.join("zdge.py");
    let candidates = pythons(&root, python);
    // Si el motor muere a mitad de partida (un fallo de Python, falta de memoria), lo que apartó (apps en pausa,
    // servicios, plan de energía) se quedaría así: se ejecuta `zdge.py restore` con los mismos permisos y el motor se
    // vuelve a lanzar (al arrancar también restaura, por si `restore` falló). Antes no se relanzaba y Game Mode se
    // quedaba apagado sin que nadie lo dijera. Como mucho MAX_CRASHES fallos en CRASH_WINDOW: después se para y lo
    // dice (data/engine_crash.json, que la app enseña). Apagarlo con el botón sale con 0 y no se relanza; «Finalizar
    // tarea» sobre ZDGE cierra este mismo proceso.
    let mut crashes: Vec<std::time::Instant> = Vec::new();
    loop {
        let child = candidates
            .iter()
            .find_map(|exe| quiet(Command::new(exe).arg(&script).args(["service", "--engine"]).current_dir(&root)).spawn().ok());
        let Some(mut child) = child else { return 3 };
        let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(1);
        if code == EXIT_UPDATED {
            continue;
        }
        if code == 0 {
            return 0;
        }
        crashes.retain(|t| t.elapsed() < CRASH_WINDOW);
        crashes.push(std::time::Instant::now());
        let give_up = crashes.len() >= MAX_CRASHES;
        let restored = candidates.iter().find_map(|exe| {
            quiet(Command::new(exe).arg(&script).arg("restore").current_dir(&root))
                .env("ZDGE_ENGINE_CRASHES", crashes.len().to_string())
                .env("ZDGE_ENGINE_GAVE_UP", if give_up { "1" } else { "0" })
                .spawn()
                .ok()
        });
        if let Some(mut r) = restored {
            let _ = r.wait();
        }
        if give_up {
            return code;
        }
        std::thread::sleep(std::time::Duration::from_secs(5));
    }
}

/// Fallos seguidos del motor que se relanzan solos antes de pararlo y avisar.
const MAX_CRASHES: usize = 3;
const CRASH_WINDOW: std::time::Duration = std::time::Duration::from_secs(600);

/// `ZDGE.exe --zdge <args>`: ejecuta `zdge.py <args>` con el Python que trae ZDGE, sin ventanas, y devuelve su código.
/// La interfaz eleva este ejecutable (y no pythonw.exe) para que el aviso de UAC muestre ZDGE con su icono.
pub fn run_zdge(args: &[String]) -> i32 {
    let Some(root) = crate::engine::zdge_root() else { return 2 };
    for exe in pythons(&root, None) {
        if let Ok(mut c) = quiet(Command::new(&exe).arg(root.join("zdge.py")).args(args).current_dir(&root)).spawn() {
            return c.wait().ok().and_then(|s| s.code()).unwrap_or(1);
        }
    }
    3
}

// ---------------------------------------------------------------- una sola ventana

type Handle = *mut core::ffi::c_void;

#[link(name = "kernel32")]
extern "system" {
    fn CreateEventW(attrs: *const core::ffi::c_void, manual_reset: i32, initial: i32, name: *const u16) -> Handle;
    fn SetEvent(h: Handle) -> i32;
    fn ResetEvent(h: Handle) -> i32;
    fn WaitForSingleObject(h: Handle, ms: u32) -> u32;
    fn GetLastError() -> u32;
    fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
    fn TerminateProcess(h: Handle, code: u32) -> i32;
    fn QueryFullProcessImageNameW(h: Handle, flags: u32, name: *mut u16, size: *mut u32) -> i32;
    fn CloseHandle(h: Handle) -> i32;
}

const ERROR_ALREADY_EXISTS: u32 = 183;
const INFINITE: u32 = 0xFFFF_FFFF;

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

/// Dónde deja su PID la ventana abierta, para que otra pueda relevarla si se queda colgada.
fn pid_file() -> std::path::PathBuf {
    std::env::temp_dir().join("zdge-window.pid")
}

/// Cierra la ventana de ZDGE colgada: solo si ese PID sigue siendo este mismo ZDGE.exe (nunca otro programa).
fn end_hung(pid: u32) -> bool {
    let Ok(me) = std::env::current_exe() else { return false };
    // SAFETY: handle propio, cerrado al final; el búfer es nuestro y su tamaño va en `n`.
    unsafe {
        let h = OpenProcess(0x0001 | 0x1000 | 0x0010_0000, 0, pid); // TERMINATE | QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if h.is_null() {
            return false;
        }
        let mut buf = [0u16; 1024];
        let mut n = buf.len() as u32;
        let same = QueryFullProcessImageNameW(h, 0, buf.as_mut_ptr(), &mut n) != 0
            && std::path::PathBuf::from(String::from_utf16_lossy(&buf[..n as usize])) == me;
        let ok = same && TerminateProcess(h, 1) != 0 && WaitForSingleObject(h, 5000) == 0;
        CloseHandle(h);
        ok
    }
}

/// Si ZDGE ya está abierto, le pide que se enseñe (salvo `quiet`: el arranque con Windows no abre nada) y devuelve
/// false (este proceso debe salir). Si no, devuelve true y llama a `show` cada vez que otro ZDGE.exe pida la ventana.
/// Si la ventana abierta no contesta en 6 s (colgada), se cierra y este proceso ocupa su lugar: abrir ZDGE siempre
/// abre algo.
pub fn single_instance(show: impl Fn() + Send + 'static, quiet: bool) -> bool {
    let (name, ack_name) = (wide("Local\\ZDGE-window"), wide("Local\\ZDGE-window-ack"));
    // SAFETY: llamadas Win32 con nombres terminados en 0; los handles viven lo que el proceso.
    unsafe {
        let h = CreateEventW(std::ptr::null(), 0, 0, name.as_ptr());
        if h.is_null() {
            return true; // sin evento no hay aviso, pero la ventana abre igual
        }
        let exists = GetLastError() == ERROR_ALREADY_EXISTS;
        let ack = CreateEventW(std::ptr::null(), 0, 0, ack_name.as_ptr());
        if exists {
            if quiet {
                return false;
            }
            if !ack.is_null() {
                ResetEvent(ack);
            }
            SetEvent(h);
            // la ventana viva contesta desde su bucle de eventos; una colgada no
            if ack.is_null() || WaitForSingleObject(ack, 6000) == 0 {
                return false;
            }
            let old = std::fs::read_to_string(pid_file()).ok().and_then(|s| s.trim().parse::<u32>().ok());
            if !old.is_some_and(end_hung) {
                return false; // no se pudo relevar: mejor no abrir una segunda ventana
            }
            ResetEvent(h); // el aviso que no atendió la colgada
        }
        let _ = std::fs::write(pid_file(), std::process::id().to_string());
        let (h, ack) = (h as usize, ack as usize);
        std::thread::spawn(move || loop {
            if WaitForSingleObject(h as Handle, INFINITE) != 0 {
                return;
            }
            show();
            // detrás de la petición de mostrar: solo se ejecuta si el bucle de eventos responde
            let _ = slint::invoke_from_event_loop(move || {
                if ack != 0 {
                    SetEvent(ack as Handle);
                }
            });
        });
    }
    true
}

// ---------------------------------------------------------------- bandeja

thread_local! {
    // «Apagar/Encender Game Mode» del menú: su texto sigue al estado real (tray_power, desde el hilo de la ventana)
    static POWER: std::cell::RefCell<Option<(MenuItem, Option<bool>)>> = const { std::cell::RefCell::new(None) };
}

/// Icono junto al reloj: clic para abrir; menú con Abrir, Encender/Apagar Game Mode y Salir. Hay que guardarlo vivo
/// mientras dure la app. toggle: se llama al elegir Encender/Apagar.
pub fn tray(
    show: impl Fn() + Send + Sync + 'static,
    quit: impl Fn() + Send + Sync + 'static,
    toggle: impl Fn() + Send + Sync + 'static,
) -> Option<TrayIcon> {
    let open = MenuItem::new("Abrir ZDGE", true, None);
    let power = MenuItem::new("Game Mode", false, None);
    let exit = MenuItem::new("Salir", true, None);
    let menu = Menu::new();
    menu.append(&open).ok()?;
    menu.append(&power).ok()?;
    menu.append(&tray_icon::menu::PredefinedMenuItem::separator()).ok()?;
    menu.append(&exit).ok()?;
    let (open_id, power_id, exit_id) = (open.id().clone(), power.id().clone(), exit.id().clone());
    POWER.with(|p| *p.borrow_mut() = Some((power, None)));
    let show = std::sync::Arc::new(show);
    let s2 = show.clone();
    MenuEvent::set_event_handler(Some(std::sync::Arc::new(move |e: MenuEvent| {
        if e.id == open_id {
            s2();
        } else if e.id == power_id {
            toggle();
        } else if e.id == exit_id {
            quit();
        }
    })));
    TrayIconEvent::set_event_handler(Some(move |e: TrayIconEvent| {
        if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
            show();
        }
    }));
    TrayIconBuilder::new()
        .with_tooltip("ZDGE")
        .with_menu(Box::new(menu))
        .with_menu_on_left_click(false)
        .with_icon(Icon::from_resource(1, Some((32, 32))).ok()?)
        .build()
        .ok()
}

/// El texto del interruptor del menú de la bandeja. on: None mientras no se sabe (conectando, sin instalar).
pub fn tray_power(on: Option<bool>, en: bool) {
    POWER.with(|p| {
        if let Some((item, last)) = p.borrow_mut().as_mut() {
            if *last == on {
                return;
            }
            *last = on;
            item.set_enabled(on.is_some());
            item.set_text(match (on, en) {
                (Some(true), false) => "Apagar Game Mode",
                (Some(true), true) => "Turn Game Mode off",
                (Some(false), false) => "Encender Game Mode",
                (Some(false), true) => "Turn Game Mode on",
                (None, _) => "Game Mode",
            });
        }
    });
}

// ---------------------------------------------------------------- no estorbar al juego

#[repr(C)]
struct Rect {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
}

#[repr(C)]
struct MonitorInfo {
    size: u32,
    monitor: Rect,
    work: Rect,
    flags: u32,
}

#[repr(C)]
struct MemoryStatus {
    length: u32,
    load: u32,
    total_phys: u64,
    avail_phys: u64,
    total_page: u64,
    avail_page: u64,
    total_virtual: u64,
    avail_virtual: u64,
    avail_ext: u64,
}

#[link(name = "user32")]
extern "system" {
    fn GetForegroundWindow() -> Handle;
    fn GetWindowRect(h: Handle, r: *mut Rect) -> i32;
    fn MonitorFromWindow(h: Handle, flags: u32) -> Handle;
    fn GetMonitorInfoW(m: Handle, mi: *mut MonitorInfo) -> i32;
    fn GetWindowThreadProcessId(h: Handle, pid: *mut u32) -> u32;
    fn GetClassNameW(h: Handle, buf: *mut u16, len: i32) -> i32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GlobalMemoryStatusEx(m: *mut MemoryStatus) -> i32;
}

/// ¿Hay otra app (un juego) ocupando la pantalla entera en primer plano? Entonces la ventana de ZDGE no se ve: no se
/// pinta ni se pide nada al motor. El escritorio y la barra de tareas no cuentan (mismo criterio que el motor).
pub fn other_fullscreen() -> bool {
    // SAFETY: llamadas de Win32 con estructuras propias inicializadas y tamaños correctos; los handles no se guardan.
    unsafe {
        let h = GetForegroundWindow();
        if h.is_null() {
            return false;
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(h, &mut pid);
        if pid == std::process::id() {
            return false;
        }
        let mut cls = [0u16; 64];
        let n = GetClassNameW(h, cls.as_mut_ptr(), 64).max(0) as usize;
        let cls = String::from_utf16_lossy(&cls[..n]);
        if matches!(cls.as_str(), "Progman" | "WorkerW" | "Shell_TrayWnd" | "Windows.UI.Core.CoreWindow") {
            return false;
        }
        let mut r = Rect { left: 0, top: 0, right: 0, bottom: 0 };
        let mut mi = MonitorInfo {
            size: std::mem::size_of::<MonitorInfo>() as u32,
            monitor: Rect { left: 0, top: 0, right: 0, bottom: 0 },
            work: Rect { left: 0, top: 0, right: 0, bottom: 0 },
            flags: 0,
        };
        let mon = MonitorFromWindow(h, 2);
        if GetWindowRect(h, &mut r) == 0 || mon.is_null() || GetMonitorInfoW(mon, &mut mi) == 0 {
            return false;
        }
        let m = &mi.monitor;
        r.left <= m.left && r.top <= m.top && r.right >= m.right && r.bottom >= m.bottom
    }
}

/// PC modesto (≤ 4 hilos o ≤ 8 GB de RAM): ahí cada fotograma del rotor es CPU que le falta al juego.
pub fn low_end() -> bool {
    // ZDGE_LOW_END=1/0 lo fuerza (para probarlo en un PC potente, o si alguien prefiere la ventana quieta)
    if let Ok(v) = std::env::var("ZDGE_LOW_END") {
        return v == "1";
    }
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get());
    let mut m = MemoryStatus {
        length: std::mem::size_of::<MemoryStatus>() as u32,
        load: 0,
        total_phys: 0,
        avail_phys: 0,
        total_page: 0,
        avail_page: 0,
        total_virtual: 0,
        avail_virtual: 0,
        avail_ext: 0,
    };
    // SAFETY: estructura propia con su tamaño en `length`, como pide la API.
    let ram_gb = if unsafe { GlobalMemoryStatusEx(&mut m) } != 0 { m.total_phys as f64 / (1u64 << 30) as f64 } else { 16.0 };
    threads <= 4 || ram_gb <= 8.5
}
