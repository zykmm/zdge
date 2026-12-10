// ZDGE: ventana nativa (Tauri + WebView2) de la interfaz.
//
// La ventana es solo la cara: el trabajo lo hace el motor de ZDGE en Python (ui_server.py), que se lanza oculto en un
// puerto libre de 127.0.0.1 con un token aleatorio. La X esconde la ventana en la bandeja; «Salir» en el menú del icono
// cierra la ventana y el motor de la interfaz con ella; si esta ventana
// muriera sin avisar, el motor se apaga solo a los pocos segundos al ver que ZDGE.exe ya no está (--watchdog).
//
// Con la ventana escondida (X) o minimizada, la página DUERME (WebView2: IsVisible=false + TrySuspend): no dibuja
// animaciones ni ejecuta nada. Antes seguía animando a escondidas y WebView2 gastaba ~1 núcleo, también jugando.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::collections::hash_map::RandomState;
use std::hash::{BuildHasher, Hasher};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime};

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x0000_4000;

struct Engine(Mutex<Option<Child>>);

/// Carpeta de ZDGE: la primera que contenga ui_server.py subiendo desde el .exe (ZDGE.exe vive junto a zdge.py),
/// o la del código fuente si se ejecuta desde app/target.
fn zdge_root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut dir = exe.parent();
    while let Some(d) = dir {
        if d.join("ui_server.py").is_file() {
            return Some(d.to_path_buf());
        }
        dir = d.parent();
    }
    let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent()?.to_path_buf();
    src.join("ui_server.py").is_file().then_some(src)
}

fn token() -> String {
    let mut out = String::new();
    for i in 0..2u64 {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(i);
        h.write_u32(std::process::id());
        h.write_u128(SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map_or(0, |d| d.as_nanos()));
        out.push_str(&format!("{:016x}", h.finish()));
    }
    out
}

fn free_port() -> std::io::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

fn start_engine(root: &PathBuf, port: u16, token: &str) -> std::io::Result<Child> {
    let script = root.join("ui_server.py");
    let mut last = None;
    // pythonw no abre consola; python como respaldo (sin ventana igualmente gracias a CREATE_NO_WINDOW)
    let bundled = root.join("runtime").join("pythonw.exe");
    let candidates: Vec<PathBuf> = if bundled.is_file() {
        vec![bundled]
    } else {
        vec![root.join(".venv/Scripts/pythonw.exe"), "pythonw".into(), "python".into(), "py".into()]
    };
    for exe in candidates {
        match Command::new(exe)
            .arg(&script)
            .args(["--no-window", "--watchdog", "--port", &port.to_string()])
            .current_dir(root)
            .env("ZDGE_UI_TOKEN", token)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
            .spawn()
        {
            Ok(c) => return Ok(c),
            Err(e) => last = Some(e),
        }
    }
    Err(last.unwrap())
}

fn wait_ready(port: u16, child: &mut Child) -> Result<(), String> {
    let addr: SocketAddr = ([127, 0, 0, 1], port).into();
    let t0 = Instant::now();
    while t0.elapsed() < Duration::from_secs(20) {
        if TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok() {
            return Ok(());
        }
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!(
                "El motor de ZDGE se cerró al arrancar ({status}).\nPrueba en una terminal: python ui_server.py --no-window"
            ));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Err("El motor de ZDGE no respondió en 20 s.".into())
}

fn show_error(win: &tauri::WebviewWindow, msg: &str) {
    let js = format!("window.zdgeError({})", serde_json_string(msg));
    let _ = win.eval(&js);
}

fn serde_json_string(s: &str) -> String {
    let mut o = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn quiet(cmd: &mut Command) -> &mut Command {
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).creation_flags(CREATE_NO_WINDOW)
}

/// `ZDGE.exe --start`: la entrada «ZDGE» de Administrador de tareas › Aplicaciones de arranque. Solo pide a Windows
/// lanzar la tarea «ZDGE», que arranca el motor con permisos de administrador sin aviso de UAC. Sin ventanas.
fn start_task() -> i32 {
    quiet(Command::new("schtasks").args(["/Run", "/TN", "ZDGE"]))
        .status()
        .map_or(1, |s| s.code().unwrap_or(1))
}

/// El motor pide que se le vuelva a lanzar: ZDGE se actualizó y ya no hay ninguna partida en marcha.
const EXIT_UPDATED: i32 = 75;

/// `ZDGE.exe --engine [pythonw]`: lo que ejecuta la tarea. El motor de Python corre oculto debajo de este proceso,
/// así que en el Administrador de tareas se ve «ZDGE» con su icono. «Finalizar tarea» sobre ZDGE lo apaga: el motor
/// lo nota, deja todo como estaba y se cierra.
fn run_engine(python: Option<String>) -> i32 {
    let Some(root) = zdge_root() else { return 2 };
    let script = root.join("zdge.py");
    let bundled = root.join("runtime").join("pythonw.exe");
    let candidates: Vec<String> = if bundled.is_file() {
        vec![bundled.to_string_lossy().into_owned()]
    } else {
        python.into_iter().chain(["pythonw".into(), "python".into()]).collect()
    };
    loop {
        let child = candidates.iter().find_map(|exe| {
            quiet(Command::new(exe).arg(&script).args(["service", "--engine"]).current_dir(&root)).spawn().ok()
        });
        let Some(mut child) = child else { return 3 };
        let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(1);
        if code != EXIT_UPDATED {
            return code;
        }
    }
}

static ASLEEP: AtomicBool = AtomicBool::new(false);

/// Duerme o despierta la página. Dormida: WebView2 la trata como oculta (sin dibujar, sin temporizadores) y, si puede,
/// la congela y suelta memoria. Las peticiones en curso (una limpieza, por ejemplo) siguen en el motor y su
/// respuesta llega al despertar.
fn set_awake(app: &tauri::AppHandle, awake: bool) {
    if ASLEEP.swap(!awake, Ordering::SeqCst) == !awake {
        return; // ya estaba así
    }
    let Some(w) = app.get_webview_window("main") else { return };
    let _ = w.with_webview(move |pw| unsafe {
        use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2_3;
        use webview2_com::TrySuspendCompletedHandler;
        use windows::core::Interface;
        let c = pw.controller();
        let wv3 = c.CoreWebView2().ok().and_then(|w| w.cast::<ICoreWebView2_3>().ok());
        if awake {
            let _ = c.SetIsVisible(true);
            if let Some(w) = wv3 {
                let _ = w.Resume();
            }
        } else {
            let _ = c.SetIsVisible(false);
            if let Some(w) = wv3 {
                let _ = w.TrySuspend(&TrySuspendCompletedHandler::create(Box::new(|_, _| Ok(()))));
            }
        }
    });
}

/// Trae la ventana al frente (desde la bandeja o al abrir ZDGE otra vez).
fn reveal(app: &tauri::AppHandle) {
    set_awake(app, true);
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Icono junto al reloj: clic para abrir, menú con Abrir y Salir. Cerrar con la X solo esconde la ventana.
fn tray(app: &tauri::App) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Abrir ZDGE", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Salir", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &quit])?;
    let mut b = TrayIconBuilder::with_id("zdge")
        .tooltip("ZDGE")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, e| match e.id().as_ref() {
            "open" => reveal(app),
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|t, e| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
                reveal(t.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        b = b.icon(icon.clone());
    }
    b.build(app)?;
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("--start") => std::process::exit(start_task()),
        Some("--engine") => std::process::exit(run_engine(args.get(2).cloned())),
        _ => {}
    }
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| reveal(app)))
        .manage(Engine(Mutex::new(None)))
        .on_window_event(|w, e| match e {
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                let _ = w.hide();
                set_awake(w.app_handle(), false);
            }
            // minimizar / restaurar desde la barra de tareas
            WindowEvent::Resized(_) => set_awake(w.app_handle(), !w.is_minimized().unwrap_or(false)),
            WindowEvent::Focused(true) => set_awake(w.app_handle(), true),
            _ => {}
        })
        .setup(|app| {
            tray(app)?;
            let win = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("ZDGE")
                .inner_size(1440.0, 900.0)
                .min_inner_size(1100.0, 700.0)
                .decorations(false)
                .center()
                .build()?;
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                let Some(root) = zdge_root() else {
                    return show_error(&win, "No encuentro ui_server.py. Deja ZDGE.exe en la carpeta de ZDGE.");
                };
                let (tok, port) = (token(), match free_port() {
                    Ok(p) => p,
                    Err(e) => return show_error(&win, &format!("Sin puerto libre: {e}")),
                });
                let mut child = match start_engine(&root, port, &tok) {
                    Ok(c) => c,
                    Err(e) => return show_error(&win, &format!("No se pudo lanzar Python: {e}\nInstala Python 3 y vuelve a abrir ZDGE.")),
                };
                let ready = wait_ready(port, &mut child);
                *handle.state::<Engine>().0.lock().unwrap() = Some(child);
                match ready {
                    Ok(()) => {
                        let url = format!("http://127.0.0.1:{port}/?t={tok}");
                        if let Ok(u) = url.parse() {
                            let _ = win.navigate(u);
                        }
                    }
                    Err(msg) => show_error(&win, &msg),
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("no se pudo crear la ventana de ZDGE");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut c) = handle.state::<Engine>().0.lock().unwrap().take() {
                let _ = c.kill();
            }
        }
    });
}
