//! Una pantalla por módulo, como en la interfaz web. Solo se pinta la pantalla abierta (y la barra lateral): el resto
//! no gasta nada mientras no se ve.
pub mod extras;
pub mod gamemode;
pub mod home;
pub mod monitor;
pub mod net;
pub mod stats;
pub mod tools;

use serde_json::Value;
use slint::{ComponentHandle, ModelRc, VecModel};

use crate::app::{App, State};
use crate::fmt::t;
use crate::{AppWindow, Motion, L};

pub fn model<T: Clone + 'static>(v: Vec<T>) -> ModelRc<T> {
    ModelRc::new(VecModel::from(v))
}

/// La lista `cur` pasa a ser `v` cambiando solo lo distinto. Devuelve un modelo nuevo solo la primera vez (o si `cur`
/// no es un VecModel); después, None: la interfaz conserva sus elementos y solo se redibujan las filas cambiadas.
pub fn sync<T: Clone + PartialEq + 'static>(cur: ModelRc<T>, v: Vec<T>) -> Option<ModelRc<T>> {
    use slint::Model;
    let Some(m) = cur.as_any().downcast_ref::<VecModel<T>>() else { return Some(model(v)) };
    let n = m.row_count();
    for (i, x) in v.iter().enumerate().take(n) {
        if m.row_data(i).as_ref() != Some(x) {
            m.set_row_data(i, x.clone());
        }
    }
    if v.len() > n {
        for x in v.into_iter().skip(n) {
            m.push(x);
        }
    } else {
        for i in (v.len()..n).rev() {
            m.remove(i);
        }
    }
    None
}

/// La tarjeta de actualización de la barra lateral: solo cuando GitHub tiene una versión más nueva.
fn render_update(ui: &AppWindow, st: &State) {
    let en = st.en;
    let u = st.update.as_ref();
    let get = |k: &str| u.map(|v| crate::fmt::s(v, k).to_string()).unwrap_or_default();
    let available = u.is_some_and(|v| crate::fmt::b(v, "available"));
    let (state, latest) = (get("state"), get("latest"));
    let pct = u.and_then(|v| v.get("pct")).and_then(Value::as_f64).unwrap_or(0.0);
    let text = match state.as_str() {
        "downloading" => if en { format!("Downloading {pct:.0} %") } else { format!("Descargando {pct:.0} %") },
        "starting" => t(en, "Opening the installer…", "Abriendo el instalador…"),
        "error" if get("error") == "cancelled" => t(en, "Cancelled · click to retry", "Cancelado · pulsa para reintentar"),
        "error" => t(en, "Could not update · click to retry", "No se pudo · pulsa para reintentar"),
        _ => if en { format!("v{latest} available · click to update") } else { format!("v{latest} disponible · pulsa para actualizar") },
    };
    ui.set_update_show(available);
    ui.set_update_text(text.into());
    ui.set_update_busy(matches!(state.as_str(), "downloading" | "starting"));
    ui.set_update_pct((pct / 100.0) as f32);
}

pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    ui.global::<L>().set_en(en);
    ui.global::<Motion>().set_on(!st.low_end && !st.covered);
    ui.global::<Motion>().set_awake(!st.covered);
    ui.set_connected(st.connected);
    ui.set_lost(st.lost);
    ui.set_error(st.error.clone().into());

    // tarjeta de Game Mode de la barra lateral (main.jsx EngineCard); el rotor lo comparte con Inicio
    let mode = home::engine_mode(st);
    let card = match mode {
        "loading" => t(en, "Connecting", "Conectando"),
        "setup" => t(en, "Not active", "Sin activar"),
        "off" => t(en, "Off", "Apagado"),
        "starting" => t(en, "Turning on", "Encendiendo"),
        "stopped" => t(en, "Stopped", "Parado"),
        "ready" => t(en, "On", "Activo"),
        _ => t(en, "Boosting", "Optimizando"),
    };
    // barra superior: el estado real del Game Mode (antes decía "Motor local conectado", que solo significaba que
    // esta ventana hablaba con su servidor interno, aunque el Game Mode estuviera parado)
    let elevated = st.status.as_ref().is_some_and(|s| crate::fmt::b(s, "elevated"));
    let outdated = st.status.as_ref().is_some_and(|s| crate::fmt::b(s, "outdated"));
    // el interruptor de arriba ya dice encendido / apagado: aquí solo lo que no cabe en él
    let (top, warn) = match mode {
        "ready" | "active" if outdated => (t(en, "Game Mode is running an old version: restart the PC to use the new one.",
            "Game Mode usa una versión antigua: reinicia el PC para usar la nueva."), true),
        "ready" | "active" if !elevated => (t(en, "Game Mode is on without administrator rights: it can't pause Windows services.",
            "Game Mode está encendido sin permisos de administrador: no puede pausar servicios de Windows."), true),
        _ => (String::new(), false),
    };
    render_update(ui, st);
    ui.set_status_text(top.into());
    ui.set_status_warn(warn);
    ui.set_card_label(card.into());
    ui.set_card_tone(
        match mode {
            "active" | "ready" | "starting" => "volt",
            "setup" | "stopped" => "heat",
            _ => "paper",
        }
        .into(),
    );
    home::render_rotor(ui, mode);
    crate::desktop::tray_power(
        match mode {
            "ready" | "active" | "starting" => Some(true),
            "off" | "stopped" => Some(false),
            _ => None,
        },
        en,
    );

    match st.route.as_str() {
        "stats" => stats::render(ui, st),
        "game-mode" => gamemode::render(ui, st),
        "history" => extras::render_history(ui, st),
        "net" => net::render(ui, st),
        "monitor" => monitor::render(ui, st),
        "clean" => tools::render_clean(ui, st),
        "apps" => tools::render_apps(ui, st),
        "help" => {}
        _ => home::render(ui, st),
    }
}

/// Al entrar en una pantalla: lo que pide al motor nada más abrirse (como los useEffect de cada página).
pub fn enter(app: &App, route: &str) {
    match route {
        "stats" => stats::enter(app),
        "game-mode" => gamemode::enter(app),
        "history" => extras::enter_history(app),
        "net" => net::enter(app),
        "monitor" => monitor::enter(app),
        "clean" => tools::enter_clean(app),
        "apps" => tools::enter_apps(app),
        "home" => home::enter(app),
        _ => {}
    }
}

pub fn bind(ui: &AppWindow, app: &App) {
    home::bind(ui, app);
    stats::bind(ui, app);
    gamemode::bind(ui, app);
    tools::bind(ui, app);
    net::bind(ui, app);
    monitor::bind(ui, app);
}
