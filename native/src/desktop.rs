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
