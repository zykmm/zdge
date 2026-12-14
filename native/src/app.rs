//! Lo que comparten todas las pantallas: el estado que llega del motor, las llamadas al motor (siempre en un hilo
//! aparte, para que la ventana no se congele nunca) y los iconos de juegos y apps.
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde_json::{json, Value};
use slint::{ComponentHandle, Image};

use crate::engine::Engine;
use crate::pages;
use crate::AppWindow;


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
    pub sessions: Option<Vec<Value>>,
    pub sessions_err: String,
    pub activity: Option<Value>,
    pub scan: Option<Value>,
    pub scan_reveal: i32, // cada «Revisar»: Inicio baja hasta el panel del análisis
    pub drawer: Option<String>, // la ficha abierta en Inicio: el ejecutable del juego, en minúsculas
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
    pub mon: pages::monitor::MonState,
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
    static IMAGES: RefCell<HashMap<String, Option<(Image, bool)>>> = RefCell::new(HashMap::new());
}

/// Icono de una app ya descargado (solo en el hilo de la ventana): (imagen, hay icono).
pub fn icon(st: &State, exe: &str) -> (Image, bool) {
    let (img, has, _) = icon_shaped(st, exe);
    (img, has)
}

/// Como `icon`, y además si el icono tiene forma propia (un círculo, un marco: `cutout`), que se enseña tal cual,
/// sin casilla debajo. Ver `shape_icon`.
pub fn icon_shaped(st: &State, exe: &str) -> (Image, bool, bool) {
    let Some(p) = st.meta.get(&exe.to_lowercase()).and_then(|m| m.get("png")).and_then(Value::as_str) else {
        return (Image::default(), false, false);
    };
    IMAGES.with(|c| {
        let mut c = c.borrow_mut();
        let img = c.entry(p.to_string()).or_insert_with(|| Image::load_from_path(std::path::Path::new(p)).ok().map(shape_icon));
        match img {
            Some((i, cut)) => (i.clone(), true, *cut),
            None => (Image::default(), false, false),
        }
    })
}

/// Deja cada icono con su forma final, para que ninguna casilla negra asome detrás:
/// - opaco hasta las esquinas (CS2, Fortnite): se le redondean las esquinas en la propia imagen;
/// - con margen transparente (el círculo de Deadlock, el marco de VALORANT, osu!): se recorta al dibujo y se
///   centra en un cuadrado, sin fondo (`true`: se pinta sin casilla).
fn shape_icon(img: Image) -> (Image, bool) {
    let Some(buf) = img.to_rgba8() else { return (img, false) };
    let (w, h) = (buf.width() as usize, buf.height() as usize);
    if w < 8 || h < 8 {
        return (img, false);
    }
    let px = buf.as_slice();
    let a = |x: usize, y: usize| px[y * w + x].a;
    let opaque = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)].iter().all(|&(x, y)| a(x, y) > 200);
    if opaque {
        let r = 0.22 * w.min(h) as f32;
        let mut out = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::new(w as u32, h as u32);
        for (i, o) in out.make_mut_slice().iter_mut().enumerate() {
            let (x, y) = ((i % w) as f32 + 0.5, (i / w) as f32 + 0.5);
            let cx = x.clamp(r, w as f32 - r);
            let cy = y.clamp(r, h as f32 - r);
            let d = r - ((x - cx).powi(2) + (y - cy).powi(2)).sqrt();
            let k = (d + 0.5).clamp(0.0, 1.0);
            let p = px[i];
            *o = slint::Rgba8Pixel { a: (p.a as f32 * k).round() as u8, ..p };
        }
        return (Image::from_rgba8(out), false);
    }
    // lo que tiene dibujo (alfa > 24)
    let (mut x0, mut y0, mut x1, mut y1) = (w, h, 0, 0);
    for y in 0..h {
        for x in 0..w {
            if a(x, y) > 24 {
                x0 = x0.min(x);
                y0 = y0.min(y);
                x1 = x1.max(x);
                y1 = y1.max(y);
            }
        }
    }
    if x1 < x0 || y1 < y0 {
        return (img, true);
    }
    let (bw, bh) = (x1 - x0 + 1, y1 - y0 + 1);
    let side = bw.max(bh);
    let pad = side / 40;
    let s = side + 2 * pad;
    let (ox, oy) = ((s - bw) / 2, (s - bh) / 2);
    let mut out = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::new(s as u32, s as u32);
    let dst = out.make_mut_slice();
    for y in 0..bh {
        for x in 0..bw {
            dst[(oy + y) * s + ox + x] = px[(y0 + y) * w + x0 + x];
        }
    }
    (Image::from_rgba8(out), true)
}

thread_local! {
    static GLOWS: RefCell<HashMap<String, Image>> = RefCell::new(HashMap::new());
}

/// El brillo de fondo de una tarjeta de juego, hecho con los colores de su icono: se reduce a 14 × 9 píxeles, se
/// satura y se oscurece, y se agranda suavizado. Ya sale difuminado: pintarlo cuesta lo que cualquier imagen (nada de
/// desenfoques en directo). Se calcula una vez por icono.
pub fn glow(st: &State, exe: &str) -> Image {
    let path = st.meta.get(&exe.to_lowercase()).and_then(|m| m.get("png")).and_then(Value::as_str).map(String::from);
    let key = path.clone().unwrap_or_default();
    if let Some(img) = GLOWS.with(|g| g.borrow().get(&key).cloned()) {
        return img;
    }
    let src = path.as_deref().and_then(|p| Image::load_from_path(std::path::Path::new(p)).ok()).and_then(|i| i.to_rgba8());
    let img = make_glow(src.as_ref().map(|b| (b.width() as usize, b.height() as usize, b.as_bytes())));
    GLOWS.with(|g| g.borrow_mut().insert(key, img.clone()));
    img
}

fn make_glow(src: Option<(usize, usize, &[u8])>) -> Image {
    const SW: usize = 14;
    const SH: usize = 9;
    // 1. reducir a 14 × 9 (media de cada zona; lo transparente no cuenta)
    let mut small = [[0f32; 3]; SW * SH];
    match src {
        Some((w, h, px)) if w > 0 && h > 0 => {
            for (j, cell) in small.iter_mut().enumerate() {
                let (cx, cy) = (j % SW, j / SW);
                let (x0, x1) = (cx * w / SW, ((cx + 1) * w / SW).max(cx * w / SW + 1).min(w));
                let (y0, y1) = (cy * h / SH, ((cy + 1) * h / SH).max(cy * h / SH + 1).min(h));
                let (mut acc, mut n) = ([0f32; 3], 0f32);
                for y in y0..y1 {
                    for x in x0..x1 {
                        let i = (y * w + x) * 4;
                        let a = px[i + 3] as f32 / 255.0;
                        for c in 0..3 {
                            acc[c] += px[i + c] as f32 * a;
                        }
                        n += a;
                    }
                }
                *cell = if n > 0.0 { [acc[0] / n, acc[1] / n, acc[2] / n] } else { [10.0, 10.0, 10.0] };
            }
        }
        // sin icono: un brillo lima muy oscuro
        _ => {
            for (j, cell) in small.iter_mut().enumerate() {
                let f = 1.0 - (j % SW) as f32 / SW as f32 * 0.7;
                *cell = [70.0 * f, 90.0 * f, 20.0 * f];
            }
        }
    }
    // 2. saturar ×1,35 y oscurecer ×0,45 (más, y un juego rojo parecía un error)
    for c in small.iter_mut() {
        let l = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2];
        for v in c.iter_mut() {
            *v = ((l + (*v - l) * 1.35) * 0.45).clamp(0.0, 255.0);
        }
    }
    // 3. agrandar (bilineal) y difuminar: tres pasadas de caja de radio 14, casi una gaussiana
    // del tamaño de una tarjeta (se pinta «fill»): así sus esquinas cortadas caen donde las de la tarjeta
    const OW: usize = 232;
    const OH: usize = 190;
    const CUT: f32 = 16.0;
    let mut img = vec![[0f32; 3]; OW * OH];
    for y in 0..OH {
        let fy = ((y as f32 + 0.5) / OH as f32 * SH as f32 - 0.5).clamp(0.0, (SH - 1) as f32);
        let (y0, ty) = (fy.floor() as usize, fy.fract());
        let y1 = (y0 + 1).min(SH - 1);
        for x in 0..OW {
            let fx = ((x as f32 + 0.5) / OW as f32 * SW as f32 - 0.5).clamp(0.0, (SW - 1) as f32);
            let (x0, tx) = (fx.floor() as usize, fx.fract());
            let x1 = (x0 + 1).min(SW - 1);
            for c in 0..3 {
                let top = small[y0 * SW + x0][c] * (1.0 - tx) + small[y0 * SW + x1][c] * tx;
                let bot = small[y1 * SW + x0][c] * (1.0 - tx) + small[y1 * SW + x1][c] * tx;
                img[y * OW + x][c] = top * (1.0 - ty) + bot * ty;
            }
        }
    }
    let blur = |img: &mut Vec<[f32; 3]>, w: usize, h: usize, horizontal: bool| {
        const R: isize = 14;
        let (n, m) = if horizontal { (h, w) } else { (w, h) };
        let at = |a: usize, b: usize| if horizontal { a * w + b } else { b * w + a };
        let mut line = vec![[0f32; 3]; m];
        for a in 0..n {
            for (b, v) in line.iter_mut().enumerate() {
                *v = img[at(a, b)];
            }
            let mut acc = [0f32; 3];
            for k in -R..=R {
                let v = line[k.clamp(0, m as isize - 1) as usize];
                for c in 0..3 {
                    acc[c] += v[c];
                }
            }
            for b in 0..m {
                for c in 0..3 {
                    img[at(a, b)][c] = acc[c] / (2 * R + 1) as f32;
                }
                let out = line[(b as isize - R).clamp(0, m as isize - 1) as usize];
                let inn = line[(b as isize + R + 1).clamp(0, m as isize - 1) as usize];
                for c in 0..3 {
                    acc[c] += inn[c] - out[c];
                }
            }
        }
    };
    for _ in 0..3 {
        blur(&mut img, OW, OH, true);
        blur(&mut img, OW, OH, false);
    }
    let mut buf = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::new(OW as u32, OH as u32);
    for (i, (o, v)) in buf.make_mut_slice().iter_mut().zip(img.iter()).enumerate() {
        // esquinas cortadas (arriba a la derecha y abajo a la izquierda, como CutPanel), con borde suave
        let (x, y) = ((i % OW) as f32 + 0.5, (i / OW) as f32 + 0.5);
        let d = ((OW as f32 - x) + y).min(x + (OH as f32 - y)) / std::f32::consts::SQRT_2 - CUT / std::f32::consts::SQRT_2;
        let a = (d + 0.5).clamp(0.0, 1.0);
        // el velo oscuro de abajo (antes una capa semitransparente encima) va ya dentro de la imagen: la tarjeta es una
        // sola imagen opaca. Con capas semitransparentes, al repintar solo un trozo (el brillo del botón al pasar el
        // ratón) el velo se volvía a sumar y dejaba un rectángulo oscuro
        let keep = 1.0 - (0.05 + 0.5 * y / OH as f32);
        *o = slint::Rgba8Pixel {
            r: (v[0] * keep).round() as u8, g: (v[1] * keep).round() as u8, b: (v[2] * keep).round() as u8,
            a: (a * 255.0).round() as u8,
        };
    }
    Image::from_rgba8(buf)
}

/// Nombre bonito de una app (el de su ficha) o el del ejecutable sin «.exe».
/// El nombre de un juego como en Inicio: el de la tienda si está en la biblioteca, si no el nombre legible del
/// programa (sus datos de app), y si tampoco, `fallback`.
pub fn game_title(st: &State, exe: &str, fallback: &str) -> String {
    let lib = st.my_games.as_deref().unwrap_or(&[]).iter()
        .find(|x| !exe.is_empty() && x.get("name").and_then(Value::as_str).is_some_and(|n| n.eq_ignore_ascii_case(exe)))
        .and_then(|x| x.get("title").and_then(Value::as_str)).filter(|t| !t.is_empty()).map(String::from);
    lib.or_else(|| st.meta.get(&exe.to_lowercase()).and_then(|m| m.get("title")).and_then(Value::as_str)
            .filter(|t| !t.is_empty()).map(String::from))
        .unwrap_or_else(|| fallback.to_string())
}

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
