//! Lo que comparten todas las pantallas: el estado que llega del motor, las llamadas al motor (siempre en un hilo
//! aparte, para que la ventana no se congele nunca) y los iconos de juegos y apps.
use std::cell::RefCell;
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde_json::{json, Value};
use slint::{ComponentHandle, Image};

use crate::engine::Engine;
use crate::pages;
use crate::AppWindow;

pub const HISTORY: usize = 40;

#[derive(Default)]
pub struct State {
    pub en: bool,
    pub route: String,
    pub visible: bool, // escondida en la bandeja o minimizada: no se pide nada al motor
    pub covered: bool,  // un juego a pantalla completa delante: ni fotogramas ni peticiones
    pub low_end: bool,  // PC modesto: los adornos (rotor, puntos que laten) se quedan quietos
    pub connected: bool,
    pub lost: bool,
    pub error: String,
    // versión nueva en GitHub (update_check del motor, más el avance de update://progress)
    pub update: Option<Value>,
    // Game Mode (lo usan la barra lateral e Inicio)
    pub status: Option<Value>,
    pub requested_at: Option<Instant>,
    // Inicio
    pub live: VecDeque<Value>,
    pub sessions: Option<Vec<Value>>,
    pub sessions_err: String,
    pub activity: Option<Value>,
    pub scan: Option<Value>,
    pub home_note: String,
    pub home_busy: bool,
    // Tus juegos: los instalados (games_installed) y el «Jugar» de cada uno: exe -> (cuándo, estado, texto)
    pub my_games: Option<Vec<Value>>,
    pub play: HashMap<String, (Instant, String, String)>,
    // el resto de pantallas
    pub stats: pages::stats::StatsState,
    pub gm: pages::gamemode::GmState,
    pub history: pages::extras::HistoryState,
    pub clean: pages::tools::CleanState,
    pub apps: pages::tools::AppsState,
    pub net: pages::net::NetState,
    // iconos: nombre del ejecutable en minúsculas -> lo que dijo gm_app_meta (+ "png": ruta local del icono)
    pub meta: HashMap<String, Value>,
    pub meta_asked: HashSet<String>,
}

pub type Shared = Arc<Mutex<State>>;

#[derive(Clone)]
pub struct App {
    pub ui: slint::Weak<AppWindow>,
    pub st: Shared,
    pub eng: Arc<Mutex<Option<Engine>>>,
    dirty: Arc<AtomicBool>,
}

impl App {
    pub fn new(ui: &AppWindow) -> Self {
        App { ui: ui.as_weak(), st: Arc::default(), eng: Arc::default(), dirty: Arc::default() }
    }

    pub fn engine(&self) -> Option<Engine> {
        self.eng.lock().unwrap().clone()
    }

    /// Cambia el estado desde cualquier hilo y pide un repintado. Varios cambios seguidos se pintan una sola vez.
    pub fn update(&self, f: impl FnOnce(&mut State)) {
        f(&mut self.st.lock().unwrap());
        self.repaint();
    }

    pub fn repaint(&self) {
        if self.dirty.swap(true, Ordering::AcqRel) {
            return;
        }
        let app = self.clone();
        let _ = slint::invoke_from_event_loop(move || {
            app.dirty.store(false, Ordering::Release);
            if let Some(ui) = app.ui.upgrade() {
                let st = app.st.lock().unwrap();
                pages::render(&ui, &st);
            }
        });
    }

    /// invoke() en un hilo; `done` recibe el resultado con el estado bloqueado y luego se repinta.
    pub fn call(&self, cmd: &str, args: Value, done: impl FnOnce(&mut State, Result<Value, String>) + Send + 'static) {
        let app = self.clone();
        let cmd = cmd.to_string();
        std::thread::spawn(move || {
            let r = match app.engine() {
                Some(e) => e.invoke(&cmd, args),
                None => Err("El motor de ZDGE aún no está listo.".into()),
            };
            app.update(|st| done(st, r));
        });
    }

    /// Lo mismo, sin bloquear nada más: para quien ya está en un hilo propio.
    pub fn invoke(&self, cmd: &str, args: Value) -> Result<Value, String> {
        match self.engine() {
            Some(e) => e.invoke(cmd, args),
            None => Err("El motor de ZDGE aún no está listo.".into()),
        }
    }

    /// Pide al motor nombre e icono de unas apps (una vez por app) y guarda los iconos en %TEMP%.
    /// `apps`: (nombre del ejecutable, ruta si se conoce).
    pub fn want_meta(&self, apps: Vec<(String, String)>) {
        let fresh: Vec<(String, String)> = {
            let mut st = self.st.lock().unwrap();
            apps.into_iter()
                .filter(|(n, _)| !n.is_empty() && st.meta_asked.insert(n.to_lowercase()))
                .collect()
        };
        if fresh.is_empty() {
            return;
        }
        let app = self.clone();
        std::thread::spawn(move || {
            let list: Vec<Value> = fresh
                .iter()
                .map(|(n, p)| if p.is_empty() { json!({ "name": n }) } else { json!({ "name": n, "path": p }) })
                .collect();
            if let Ok(Value::Object(map)) = app.invoke("gm_app_meta", json!({ "apps": list })) {
                app.store_meta(map.into_iter().collect());
            }
        });
    }

    /// Guarda fichas de apps que ya traen nombre e icono (procesos abiertos, juegos instalados) y baja sus iconos.
    /// Llamar desde un hilo propio: descarga.
    pub fn store_meta(&self, list: Vec<(String, Value)>) {
        let e = self.engine();
        let dir = std::env::temp_dir().join("zdge-native-icons");
        let _ = std::fs::create_dir_all(&dir);
        let mut got = Vec::new();
        for (k, mut m) in list {
            if let (Some(url), Some(e)) = (m.get("icon").and_then(Value::as_str).map(String::from), &e) {
                let id: String = url.trim_start_matches("/icon/").split(['.', '?']).next().unwrap_or("").chars()
                    .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').collect();
                if !id.is_empty() {
                    let p = dir.join(format!("{id}.png"));
                    if p.is_file() || e.get(&url).ok().is_some_and(|png| std::fs::write(&p, png).is_ok()) {
                        m["png"] = Value::String(p.to_string_lossy().into_owned());
                    }
                }
            }
            got.push((k.to_lowercase(), m));
        }
        self.update(|st| {
            for (k, m) in got {
                st.meta_asked.insert(k.clone());
                let keep = st.meta.get(&k).is_some_and(|old| old.get("png").is_some() && m.get("png").is_none());
                if !keep {
                    st.meta.insert(k, m);
                }
            }
        });
    }
}

thread_local! {
    static IMAGES: RefCell<HashMap<String, Option<Image>>> = RefCell::new(HashMap::new());
}

/// Icono de una app ya descargado (solo en el hilo de la ventana): (imagen, hay icono).
pub fn icon(st: &State, exe: &str) -> (Image, bool) {
    let Some(p) = st.meta.get(&exe.to_lowercase()).and_then(|m| m.get("png")).and_then(Value::as_str) else {
        return (Image::default(), false);
    };
    IMAGES.with(|c| {
        let mut c = c.borrow_mut();
        let img = c.entry(p.to_string()).or_insert_with(|| Image::load_from_path(std::path::Path::new(p)).ok());
        match img {
            Some(i) => (i.clone(), true),
            None => (Image::default(), false),
        }
    })
}

/// Nombre bonito de una app (el de su ficha) o el del ejecutable sin «.exe».
pub fn app_title(st: &State, exe: &str) -> String {
    st.meta
        .get(&exe.to_lowercase())
        .and_then(|m| m.get("title"))
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .map(String::from)
        .unwrap_or_else(|| exe.trim_end_matches(".exe").trim_end_matches(".EXE").to_string())
}

/// Carpeta donde la ventana guarda sus preferencias (idioma).
pub fn prefs_dir() -> Option<PathBuf> {
    std::env::var_os("LOCALAPPDATA").map(|d| PathBuf::from(d).join("ZDGE"))
}
