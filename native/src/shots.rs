//! Solo desarrollo: capturas de la ventana sin enseñarla en ninguna pantalla. Con ZDGE_NATIVE_SHOT=<carpeta> la app
//! sigue el guion de ZDGE_NATIVE_SHOT_PLAN (pasos separados por «;») y guarda cada foto como BMP, hecha por dentro
//! (Window::take_snapshot): nada se dibuja encima de lo que tenga el usuario delante, ni se le roba el foco o el ratón.
//!
//! Pasos: go:<pantalla> · wait:<segundos> · shot:<nombre> · size:<ancho>x<alto> · scroll:<px desde arriba>
//!        click:<x>,<y> · wheel:<x>,<y>,<dy> · quit
use std::path::PathBuf;
use std::time::Duration;

use slint::platform::{PointerEventButton, WindowEvent};
use slint::{ComponentHandle, LogicalPosition, LogicalSize};

use crate::app::App;
use crate::{Api, AppWindow};

fn bmp(path: &PathBuf, w: u32, h: u32, rgba: &[u8]) -> std::io::Result<()> {
    let row = (w * 4) as usize;
    let size = 54 + row * h as usize;
    let mut out = Vec::with_capacity(size);
    out.extend_from_slice(b"BM");
    out.extend_from_slice(&(size as u32).to_le_bytes());
    out.extend_from_slice(&[0; 4]);
    out.extend_from_slice(&54u32.to_le_bytes());
    out.extend_from_slice(&40u32.to_le_bytes());
    out.extend_from_slice(&(w as i32).to_le_bytes());
    out.extend_from_slice(&(-(h as i32)).to_le_bytes()); // de arriba abajo
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&32u16.to_le_bytes());
    out.extend_from_slice(&[0; 24]);
    for px in rgba.chunks_exact(4) {
        out.extend_from_slice(&[px[2], px[1], px[0], 255]);
    }
    std::fs::write(path, out)
}

fn on_ui(f: impl FnOnce() + Send + 'static) {
    let (tx, rx) = std::sync::mpsc::channel();
    let _ = slint::invoke_from_event_loop(move || {
        f();
        let _ = tx.send(());
    });
    let _ = rx.recv_timeout(Duration::from_secs(20));
}

pub fn start(ui: &AppWindow, app: &App) {
    let Some(dir) = std::env::var_os("ZDGE_NATIVE_SHOT").map(PathBuf::from) else { return };
    let plan = std::env::var("ZDGE_NATIVE_SHOT_PLAN").unwrap_or_else(|_| "wait:6;shot:home;quit".into());
    let _ = std::fs::create_dir_all(&dir);
    let (w, _a) = (ui.as_weak(), app.clone());
    std::thread::spawn(move || {
        for step in plan.split(';').map(str::trim).filter(|s| !s.is_empty()) {
            let (cmd, arg) = step.split_once(':').unwrap_or((step, ""));
            let arg = arg.to_string();
            let w = w.clone();
            let click = cmd == "click";
            match cmd {
                "wait" => std::thread::sleep(Duration::from_secs_f64(arg.parse().unwrap_or(1.0))),
                "go" => on_ui(move || {
                    if let Some(ui) = w.upgrade() {
                        ui.global::<Api>().invoke_go(arg.into());
                    }
                }),
                "size" => on_ui(move || {
                    if let (Some(ui), Some((x, y))) = (w.upgrade(), arg.split_once('x')) {
                        ui.window().set_size(LogicalSize::new(x.parse().unwrap_or(1440.0), y.parse().unwrap_or(900.0)));
                    }
                }),
                "scroll" => on_ui(move || {
                    if let Some(ui) = w.upgrade() {
                        ui.set_scroll_y(-arg.parse::<f32>().unwrap_or(0.0));
                    }
                }),
                "click" | "wheel" => on_ui(move || {
                    let v: Vec<f32> = arg.split(',').filter_map(|x| x.trim().parse().ok()).collect();
                    let Some(ui) = w.upgrade() else { return };
                    let pos = LogicalPosition::new(*v.first().unwrap_or(&0.0), *v.get(1).unwrap_or(&0.0));
                    let win = ui.window();
                    win.dispatch_event(WindowEvent::PointerMoved { position: pos });
                    if click {
                        win.dispatch_event(WindowEvent::PointerPressed { position: pos, button: PointerEventButton::Left });
                        win.dispatch_event(WindowEvent::PointerReleased { position: pos, button: PointerEventButton::Left });
                    } else {
                        win.dispatch_event(WindowEvent::PointerScrolled { position: pos, delta_x: 0.0, delta_y: *v.get(2).unwrap_or(&-120.0) });
                    }
                }),
                "shot" => {
                    let path = dir.join(format!("{arg}.bmp"));
                    on_ui(move || {
                        let Some(ui) = w.upgrade() else { return };
                        match ui.window().take_snapshot() {
                            Ok(buf) => {
                                let _ = bmp(&path, buf.width(), buf.height(), buf.as_bytes());
                            }
                            Err(e) => eprintln!("snapshot: {e}"),
                        }
                    });
                }
                "quit" => {
                    let _ = slint::invoke_from_event_loop(|| {
                        let _ = slint::quit_event_loop();
                    });
                    return;
                }
                _ => eprintln!("paso desconocido: {step}"),
            }
        }
    });
}
