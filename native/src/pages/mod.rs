//! Una pantalla por módulo, como en la interfaz web. Solo se pinta la pantalla abierta (y la barra lateral): el resto
//! no gasta nada mientras no se ve.
pub mod extras;
pub mod gamemode;
pub mod home;
pub mod stats;
pub mod tools;

use slint::{ComponentHandle, ModelRc, VecModel};

use crate::app::{App, State};
use crate::fmt::t;
use crate::{AppWindow, Motion, L};

pub fn model<T: Clone + 'static>(v: Vec<T>) -> ModelRc<T> {
    ModelRc::new(VecModel::from(v))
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
    let game = st.status.as_ref().map(|s| crate::fmt::s(s, "game_name")).unwrap_or("");
    let card = match mode {
        "loading" => t(en, "Connecting", "Conectando"),
        "setup" => t(en, "Not active", "Sin activar"),
        "off" => t(en, "Off", "Apagado"),
        "starting" => t(en, "Starting", "Arrancando"),
        "stopped" => t(en, "Stopped", "Parado"),
        "ready" => t(en, "Armed", "Activo"),
        _ if !game.is_empty() => game.to_string(),
        _ => t(en, "Boosting", "Optimizando"),
    };
    ui.set_card_label(card.into());
    ui.set_card_tone(
        match mode {
            "active" | "ready" => "volt",
            "setup" | "stopped" => "heat",
            _ => "paper",
        }
        .into(),
    );
    home::render_rotor(ui, mode);

    match st.route.as_str() {
        "stats" => stats::render(ui, st),
        "game-mode" => gamemode::render(ui, st),
        "resources" => extras::render_monitor(ui, st),
        "history" => extras::render_history(ui, st),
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
}
