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

/// `ZDGE.exe --engine [pythonw]`: lo que ejecuta la tarea. El motor de Python corre oculto debajo de este proceso,
/// así que en el Administrador de tareas se ve «ZDGE» con su icono. «Finalizar tarea» sobre ZDGE lo apaga: el motor
/// lo nota, deja todo como estaba y se cierra.
pub fn run_engine(python: Option<String>) -> i32 {
    let Some(root) = crate::engine::zdge_root() else { return 2 };
    let script = root.join("zdge.py");
    let bundled = root.join("runtime").join("pythonw.exe");
    let candidates: Vec<String> = if bundled.is_file() {
        vec![bundled.to_string_lossy().into_owned()]
    } else {
        python.into_iter().chain(["pythonw".into(), "python".into()]).collect()
    };
    loop {
        let child = candidates
            .iter()
            .find_map(|exe| quiet(Command::new(exe).arg(&script).args(["service", "--engine"]).current_dir(&root)).spawn().ok());
        let Some(mut child) = child else { return 3 };
        let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(1);
        if code != EXIT_UPDATED {
            return code;
        }
    }
}

// ---------------------------------------------------------------- una sola ventana

type Handle = *mut core::ffi::c_void;

#[link(name = "kernel32")]
extern "system" {
    fn CreateEventW(attrs: *const core::ffi::c_void, manual_reset: i32, initial: i32, name: *const u16) -> Handle;
    fn SetEvent(h: Handle) -> i32;
    fn WaitForSingleObject(h: Handle, ms: u32) -> u32;
    fn GetLastError() -> u32;
}

const ERROR_ALREADY_EXISTS: u32 = 183;
const INFINITE: u32 = 0xFFFF_FFFF;

/// Si ZDGE ya está abierto, le pide que se enseñe y devuelve false (este proceso debe salir). Si no, devuelve true
/// y llama a `show` cada vez que otro ZDGE.exe pida la ventana.
pub fn single_instance(show: impl Fn() + Send + 'static) -> bool {
    let name: Vec<u16> = "Local\\ZDGE-window".encode_utf16().chain([0]).collect();
    // SAFETY: llamadas Win32 con un nombre terminado en 0; el handle vive lo que el proceso.
    unsafe {
        let h = CreateEventW(std::ptr::null(), 0, 0, name.as_ptr());
        if h.is_null() {
            return true; // sin evento no hay aviso, pero la ventana abre igual
        }
        if GetLastError() == ERROR_ALREADY_EXISTS {
            SetEvent(h);
            return false;
        }
        let h = h as usize;
        std::thread::spawn(move || loop {
            if WaitForSingleObject(h as Handle, INFINITE) != 0 {
                return;
            }
            show();
        });
    }
    true
}

// ---------------------------------------------------------------- bandeja

/// Icono junto al reloj: clic para abrir, menú con Abrir y Salir. Hay que guardarlo vivo mientras dure la app.
pub fn tray(show: impl Fn() + Send + Sync + 'static, quit: impl Fn() + Send + Sync + 'static) -> Option<TrayIcon> {
    let open = MenuItem::new("Abrir ZDGE", true, None);
    let exit = MenuItem::new("Salir", true, None);
    let menu = Menu::new();
    menu.append(&open).ok()?;
    menu.append(&exit).ok()?;
    let (open_id, exit_id) = (open.id().clone(), exit.id().clone());
    let show = std::sync::Arc::new(show);
    let s2 = show.clone();
    MenuEvent::set_event_handler(Some(std::sync::Arc::new(move |e: MenuEvent| {
        if e.id == open_id {
            s2();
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
