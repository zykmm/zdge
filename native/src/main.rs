// ZDGE: ventana nativa en Rust (Slint), sin WebView. La ventana es solo la cara: el trabajo lo sigue haciendo el motor
// de ZDGE en Python (ui_server.py --api-only), igual que con la interfaz web. Cada pantalla de ui/src/*.jsx tiene aquí
// su módulo en pages/, con los mismos datos, cálculos y textos. GPL-3.0-only.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

/// Una lista de la interfaz se actualiza en su sitio (solo las filas que cambian) en vez de crear otra: con una lista
/// nueva Slint destruye y vuelve a crear todos sus elementos, y cada clic hacía «desaparecer y aparecer» el panel,
/// reiniciaba los hover y movía las cosas de sitio. Uso: put!(datos, set_x, get_x, vec).
macro_rules! put {
    ($d:expr, $set:ident, $get:ident, $v:expr $(,)?) => {{
        let v = $v;
        if let Some(m) = $crate::pages::sync($d.$get(), v) {
            $d.$set(m);
        }
    }};
}

mod app;
mod card;
mod charts;
mod desktop;
mod engine;
mod fmt;
mod launch;
mod shots;
mod pages;

use std::process::Child;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use slint::ComponentHandle;

use app::App;
use fmt::b;

slint::include_modules!();

#[link(name = "kernel32")]
extern "system" {
    fn GetUserDefaultUILanguage() -> u16;
}

/// Idioma: el que eligió la última vez; si no, el de Windows (español si Windows está en español).
fn load_lang() -> bool {
    if let Some(saved) = app::prefs_dir().and_then(|d| std::fs::read_to_string(d.join("lang")).ok()) {
        return saved.trim() == "en";
    }
    // SAFETY: función de Win32 sin argumentos ni efectos.
    let lang = unsafe { GetUserDefaultUILanguage() };
    lang & 0x3ff != 0x0a
}

fn save_lang(en: bool) {
    if let Some(d) = app::prefs_dir() {
        let _ = std::fs::create_dir_all(&d);
        let _ = std::fs::write(d.join("lang"), if en { "en" } else { "es" });
    }
}

thread_local! {
    static WINDOW: std::cell::RefCell<Option<(slint::Weak<AppWindow>, App)>> = const { std::cell::RefCell::new(None) };
    /// Arranque con Windows: la interfaz (ui_server) no se lanza hasta que abres la ventana por primera vez.
    static DEFERRED: std::cell::RefCell<Option<Box<dyn FnOnce()>>> = const { std::cell::RefCell::new(None) };
}

/// Trae la ventana al frente (desde la bandeja o al abrir ZDGE otra vez) y vuelve a pedir datos al motor.
fn reveal() {
    let _ = slint::invoke_from_event_loop(|| {
        WINDOW.with(|w| {
            let Some((ui, app)) = w.borrow().clone() else { return };
            let Some(ui) = ui.upgrade() else { return };
            if let Some(start) = DEFERRED.with(|d| d.borrow_mut().take()) {
                start();
            }
            let _ = ui.show();
            ui.window().set_minimized(false);
            use slint::winit_030::WinitWindowAccessor;
            ui.window().with_winit_window(|win| win.focus_window());
            set_visible(&app, true);
        })
    });
}

/// Solo desarrollo (ZDGE_NATIVE_OFFSCREEN): la ventana vive fuera de la pantalla para capturas, y nunca se da por tapada.
fn offscreen() -> bool {
    std::env::var_os("ZDGE_NATIVE_OFFSCREEN").is_some() || std::env::var_os("ZDGE_NATIVE_SHOT").is_some()
}

fn set_visible(app: &App, v: bool) {
    let was = std::mem::replace(&mut app.st.lock().unwrap().visible, v);
    if v && !was {
        let route = app.st.lock().unwrap().route.clone();
        pages::enter(app, &route);
        app.repaint();
    }
}

fn main() -> Result<(), slint::PlatformError> {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("--engine") => std::process::exit(desktop::run_engine(args.get(2).cloned())),
        // lo que pide permiso de administrador: así el aviso de Windows dice «ZDGE», no «Python»
        Some("--zdge") => std::process::exit(desktop::run_zdge(&args[2..])),
        Some("--card") => std::process::exit(card::run(args.get(2).cloned(), args.get(3).cloned(), args.get(4).cloned())),
        Some("--osd") => std::process::exit(card::run_osd(args.get(2).cloned(), args.get(3).cloned())),
        _ => {}
    }
    // `--start` es lo que ejecuta Windows al iniciar sesión (Administrador de tareas › Aplicaciones de arranque):
    // arranca el motor y ZDGE se queda en la bandeja, junto al reloj, sin abrir ninguna ventana
    let background = args.get(1).map(String::as_str) == Some("--start");
    if background && desktop::start_task() != 0 {
        // sin tarea programada (instalado sin permisos en un PC con políticas): el motor se lanza desde aquí
        if let Ok(me) = std::env::current_exe() {
            use std::os::windows::process::CommandExt;
            let _ = std::process::Command::new(me).arg("--engine").creation_flags(0x0800_0000).spawn();
        }
    }
    {
        // el icono de la barra de tareas sale del .ico de ZDGE.exe (recurso 1), que trae un dibujo para cada tamaño: un
        // PNG grande encogido por Windows se veía fino y borroso a 24-32 px
        use slint::winit_030::winit::{dpi::PhysicalPosition, platform::windows::{IconExtWindows, WindowAttributesExtWindows}, window::Icon};
        let hidden = offscreen();
        let _ = slint::BackendSelector::new()
            .with_winit_window_attributes_hook(move |a| {
                let a = a.with_window_icon(Icon::from_resource(1, None).ok()).with_taskbar_icon(Icon::from_resource(1, None).ok());
                // solo desarrollo: capturas sin tapar la pantalla de nadie (fuera de la pantalla, sin activarse ni salir
                // en la barra de tareas)
                if hidden { a.with_active(false).with_position(PhysicalPosition::new(-20000, -20000)).with_skip_taskbar(true) } else { a }
            })
            .select();
    }
    let ui = AppWindow::new()?;
    // ZDGE ya abierto: se le pide que se enseñe (si no es el arranque con Windows) y este proceso se va
    // ZDGE_NATIVE_ROUTE (solo desarrollo: abrir una pantalla para probarla) convive con el ZDGE instalado
    if std::env::var_os("ZDGE_NATIVE_ROUTE").is_none() && !offscreen() && !desktop::single_instance(reveal, background) {
        return Ok(());
    }
    let app = App::new(&ui);
    WINDOW.with(|w| *w.borrow_mut() = Some((ui.as_weak(), app.clone())));
    {
        let mut st = app.st.lock().unwrap();
        st.visible = !background;
        st.en = load_lang();
        st.low_end = desktop::low_end();
        // para probar una pantalla concreta sin tocar la ventana
        st.route = std::env::var("ZDGE_NATIVE_ROUTE").unwrap_or_else(|_| "home".into());
    }
    ui.set_route(app.st.lock().unwrap().route.clone().into());
    ui.set_version(format!("v{}", env!("CARGO_PKG_VERSION")).into());
    pages::render(&ui, &app.st.lock().unwrap());

    // ventana sin marco: arrastrar, minimizar, maximizar y cerrar a mano (como la de Tauri)
    let w = ui.as_weak();
    ui.on_drag(move || {
        if let Some(ui) = w.upgrade() {
            use slint::winit_030::WinitWindowAccessor;
            ui.window().with_winit_window(|win| {
                let _ = win.drag_window();
            });
        }
    });
    let w = ui.as_weak();
    ui.on_minimize(move || {
        if let Some(ui) = w.upgrade() {
            ui.window().set_minimized(true);
        }
    });
    let w = ui.as_weak();
    ui.on_maximize(move || {
        if let Some(ui) = w.upgrade() {
            let m = ui.window().is_maximized();
            ui.window().set_maximized(!m);
        }
    });
    // la X esconde la ventana en la bandeja; «Salir» en el menú del icono cierra ZDGE (y el motor de la ventana)
    let (w, a) = (ui.as_weak(), app.clone());
    ui.on_close_window(move || {
        if let Some(ui) = w.upgrade() {
            let _ = ui.hide();
        }
        set_visible(&a, false);
    });
    let a = app.clone();
    ui.window().on_close_requested(move || {
        set_visible(&a, false);
        slint::CloseRequestResponse::HideWindow
    });
    // minimizada (o tapada del todo): nada que pintar ni que pedir
    {
        use slint::winit_030::{winit, EventResult, WinitWindowAccessor};
        let a = app.clone();
        ui.window().on_winit_window_event(move |_, e| {
            if let winit::event::WindowEvent::Occluded(hidden) = e {
                if !offscreen() {
                    set_visible(&a, !hidden);
                }
            }
            EventResult::Propagate
        });
    }
    let a = app.clone();
    let _tray = desktop::tray(
        reveal,
        || {
            let _ = slint::invoke_from_event_loop(|| {
                let _ = slint::quit_event_loop();
            });
        },
        move || {
            // el mismo interruptor que el de la ventana: Inicio y la barra lateral lo ven cambiar
            let a = a.clone();
            let _ = slint::invoke_from_event_loop(move || {
                if let Some(ui) = a.ui.upgrade() {
                    let on = matches!(pages::home::engine_mode(&a.st.lock().unwrap()), "ready" | "active" | "starting");
                    ui.global::<HomeData>().invoke_run(if on { "gm_power_off".into() } else { "gm_power_on".into() });
                }
            });
        },
    );
    let a = app.clone();
    ui.on_set_lang(move |en| {
        save_lang(en);
        a.update(|st| st.en = en);
    });
    let (a, w) = (app.clone(), ui.as_weak());
    ui.global::<Api>().on_go(move |r| {
        if let Some(ui) = w.upgrade() {
            ui.set_route(r.clone());
            ui.set_scroll_y(0.0);
        }
        a.update(|st| st.route = r.to_string());
        pages::enter(&a, &r);
    });
    let a = app.clone();
    ui.global::<Api>().on_open_url(move |url| a.call("open_url", json!({ "url": url.as_str() }), |_, _| {}));
    pages::bind(&ui, &app);

    // motor
    let child: Arc<Mutex<Option<Child>>> = Arc::default();
    if background {
        let (a, c) = (app.clone(), child.clone());
        DEFERRED.with(|d| *d.borrow_mut() = Some(Box::new(move || start_engine(&a, &c))));
    } else {
        start_engine(&app, &child);
    }
    let a = app.clone();
    ui.on_update_now(move || {
        let busy = a.st.lock().unwrap().update.as_ref().is_some_and(|u| {
            matches!(u.get("state").and_then(Value::as_str), Some("downloading" | "starting"))
        });
        if !busy {
            a.update(|st| merge_update(st, json!({ "state": "downloading", "pct": 0, "error": "" })));
            a.call("update_install", json!({}), |st, r| match r {
                Ok(v) => merge_update(st, v),
                Err(e) => merge_update(st, json!({ "state": "error", "error": e })),
            });
        }
    });
    let (a, c) = (app.clone(), child.clone());
    ui.on_retry(move || {
        if let Some(mut old) = c.lock().unwrap().take() {
            let _ = old.kill();
        }
        *a.eng.lock().unwrap() = None;
        a.update(|st| {
            st.lost = false;
            st.error.clear();
            st.connected = false;
        });
        start_engine(&a, &c);
    });

    if !background {
        ui.show()?;
    }
    shots::start(&ui, &app);
    slint::run_event_loop_until_quit()?;
    if let Some(mut c) = child.lock().unwrap().take() {
        let _ = c.kill();
    }
    Ok(())
}

fn start_engine(app: &App, child: &Arc<Mutex<Option<Child>>>) {
    let (a, ch) = (app.clone(), child.clone());
    std::thread::spawn(move || {
        let Some(root) = engine::zdge_root() else {
            return a.update(|st| st.error = "No encuentro ui_server.py: deja ZDGE junto a sus archivos.".into());
        };
        let (e, mut c) = match engine::start(&root) {
            Ok(x) => x,
            Err(msg) => return a.update(|st| st.error = msg),
        };
        if let Err(msg) = e.wait_ready(&mut c) {
            let _ = c.kill();
            return a.update(|st| st.error = msg);
        }
        *ch.lock().unwrap() = Some(c);
        *a.eng.lock().unwrap() = Some(e.clone());
        a.update(|st| st.connected = true);
        listen_events(a.clone(), e.clone());
        let route = a.st.lock().unwrap().route.clone();
        pages::enter(&a, &route);
        poll(a, e, ch);
    });
}

/// Veces que la interfaz local (ui_server) se ha relanzado sola en esta sesión: con un motor que muere una y otra vez
/// se para y queda el botón Reintentar.
static AUTO_RESTARTS: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);

/// Avisos del motor (el progreso de la limpieza). Si la conexión se corta, se vuelve a abrir mientras el motor siga.
fn listen_events(app: App, e: engine::Engine) {
    std::thread::spawn(move || loop {
        let _ = e.listen(|ev, payload| {
            if ev == "cleanup://progress" {
                app.update(|st| pages::tools::on_progress(st, payload));
            } else if ev == "update://progress" {
                app.update(|st| merge_update(st, payload));
            }
        });
        std::thread::sleep(Duration::from_secs(2));
        if app.engine().is_none_or(|cur| cur.port != e.port) {
            return;
        }
    });
}

/// Los mismos ritmos que la página: Game Mode cada 3 s (la barra lateral lo enseña siempre); el PC en directo cada
/// 2 s y la actividad cada 1-5 s, solo mientras se ven. Si el motor deja de contestar, se avisa y se para.
/// Junta el avance de la actualización con lo último que se supo de GitHub.
fn merge_update(st: &mut app::State, v: Value) {
    match (st.update.as_mut(), v) {
        (Some(Value::Object(cur)), Value::Object(new)) => cur.extend(new),
        (_, v) => st.update = Some(v),
    }
}

fn poll(app: App, e: engine::Engine, child: Arc<Mutex<Option<Child>>>) {
    let long_ago = Instant::now() - Duration::from_secs(3600);
    // ¿versión nueva en GitHub? a los pocos segundos de abrir y luego cada 30 min (el motor guarda 6 h de caché)
    let mut last_update = Instant::now() - Duration::from_secs(30 * 60 - 4);
    let (mut last_status, mut last_act, mut last_mon) = (long_ago, long_ago, long_ago);
    let mut act_every = Duration::from_secs(5);
    let mut fails = 0;
    loop {
        // otra ventana del motor (Reintentar) sustituye a esta: este bucle se retira
        if app.engine().is_none_or(|cur| cur.port != e.port) {
            return;
        }
        let (route, visible, was_covered) = {
            let st = app.st.lock().unwrap();
            (st.route.clone(), st.visible, st.covered)
        };
        // jugando a pantalla completa con ZDGE abierto detrás: la ventana se queda quieta y callada
        let covered = visible && !offscreen() && desktop::other_fullscreen();
        if covered != was_covered {
            app.update(|st| st.covered = covered);
        }
        if !visible || covered {
            std::thread::sleep(Duration::from_millis(500));
            continue;
        }
        if last_status.elapsed() >= Duration::from_secs(3) {
            last_status = Instant::now();
            match e.poll("gm_get_status", json!({})) {
                Ok(v) => {
                    fails = 0;
                    app.update(|st| {
                        st.status = Some(v);
                        st.connected = true;
                        st.lost = false;
                    });
                }
                Err(_) => {
                    fails += 1;
                    // murió o no contesta: se relanza sola (hasta 3 veces) en vez de dejar la ventana sin datos
                    if fails >= 2 && AUTO_RESTARTS.fetch_add(1, std::sync::atomic::Ordering::Relaxed) < 3 {
                        if let Some(mut old) = child.lock().unwrap().take() {
                            let _ = old.kill();
                        }
                        *app.eng.lock().unwrap() = None;
                        app.update(|st| st.connected = false);
                        start_engine(&app, &child);
                        return;
                    }
                    if fails >= 2 {
                        app.update(|st| {
                            st.connected = false;
                            st.lost = true;
                        });
                    }
                }
            }
        }
        if last_update.elapsed() >= Duration::from_secs(30 * 60) {
            last_update = Instant::now();
            let e2 = e.clone();
            let a2 = app.clone();
            std::thread::spawn(move || {
                if let Ok(v) = e2.invoke("update_check", json!({})) {
                    a2.update(|st| merge_update(st, v));
                }
            });
        }
        // Monitor: una muestra por segundo; al volver de una partida llegan de golpe las que grabó el motor
        if route == "monitor" && last_mon.elapsed() >= Duration::from_millis(1000) {
            last_mon = Instant::now();
            let since = app.st.lock().unwrap().mon.last_t;
            if let Ok(v) = e.poll("mon_sample", json!({ "since": since })) {
                app.update(|st| pages::monitor::merge(st, v));
            }
        }
        if route == "home" && last_act.elapsed() >= act_every {
            last_act = Instant::now();
            match e.poll("gm_activity", json!({})) {
                Ok(v) => {
                    act_every = Duration::from_secs(if b(&v, "active") { 1 } else { 5 });
                    app.update(|st| st.activity = Some(v));
                }
                Err(_) => act_every = Duration::from_secs(5),
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}

