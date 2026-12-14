//! Monitor: lo que pasa en el PC mientras juegas, en directo (sensors.py + livefps.py en el motor). Aquí: el catálogo
//! de datos, las gráficas (que se deslizan suave: ver Slide en monitor.slint), qué te limita y lo que eliges ver
//! (se guarda en %LOCALAPPDATA%\ZDGE\monitor.json).
use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::rc::Rc;

use serde_json::{json, Value};
use slint::{ComponentHandle, Model, ModelRc, VecModel};

use crate::app::{App, State};
use crate::fmt::{arr, b, fmt_num, lt, num, s, t};
use crate::{AppWindow, MonCard, MonData, MonPick};

const KEEP: usize = 900; // 15 min a una muestra por segundo
const FRAMES_KEEP: usize = 4000;
const FT_SPAN_S: f64 = 6.0; // la gráfica de fotogramas: los últimos 6 s
const RANGES: [usize; 3] = [60, 300, 900];

struct Def {
    id: &'static str,
    group: &'static str,
    en: &'static str,
    es: &'static str,
    unit: &'static str,
    icon: &'static str,
    digits: i32,
    lo: f64,
    hi: Option<f64>, // None: escala automática
}

const DEFS: &[Def] = &[
    Def { id: "fps", group: "game", en: "FPS", es: "FPS", unit: "FPS", icon: "gamepad", digits: 0, lo: 0.0, hi: None },
    Def { id: "ft", group: "game", en: "Frame time", es: "Tiempo de fotograma", unit: "ms", icon: "timer", digits: 1, lo: 0.0, hi: None },
    Def { id: "p1", group: "game", en: "1% low", es: "1 % bajo", unit: "FPS", icon: "gamepad", digits: 0, lo: 0.0, hi: None },
    Def { id: "p01", group: "game", en: "0.1% low", es: "0,1 % bajo", unit: "FPS", icon: "gamepad", digits: 0, lo: 0.0, hi: None },
    Def { id: "gpu_util", group: "gpu", en: "GPU usage", es: "Uso de la gráfica", unit: "%", icon: "gpu", digits: 0, lo: 0.0, hi: Some(100.0) },
    Def { id: "gpu_temp", group: "gpu", en: "GPU temperature", es: "Temperatura gráfica", unit: "°C", icon: "snowflake", digits: 0, lo: 25.0, hi: Some(95.0) },
    Def { id: "gpu_clock", group: "gpu", en: "GPU clock", es: "Reloj de la gráfica", unit: "MHz", icon: "zap", digits: 0, lo: 0.0, hi: None },
    Def { id: "gpu_mem_clock", group: "gpu", en: "VRAM clock", es: "Reloj de la VRAM", unit: "MHz", icon: "zap", digits: 0, lo: 0.0, hi: None },
    Def { id: "vram", group: "gpu", en: "VRAM used", es: "VRAM usada", unit: "GB", icon: "memory", digits: 1, lo: 0.0, hi: None },
    Def { id: "gpu_power", group: "gpu", en: "GPU power", es: "Consumo de la gráfica", unit: "W", icon: "zap", digits: 0, lo: 0.0, hi: None },
    Def { id: "gpu_power_pct", group: "gpu", en: "Power limit", es: "Límite de potencia", unit: "%", icon: "zap", digits: 0, lo: 0.0, hi: Some(110.0) },
    Def { id: "gpu_fan", group: "gpu", en: "GPU fan", es: "Ventilador gráfica", unit: "%", icon: "activity", digits: 0, lo: 0.0, hi: Some(100.0) },
    Def { id: "gpu_fan_rpm", group: "gpu", en: "GPU fan (RPM)", es: "Ventilador gráfica (RPM)", unit: "RPM", icon: "activity", digits: 0, lo: 0.0, hi: None },
    Def { id: "cpu_util", group: "cpu", en: "CPU usage", es: "Uso del procesador", unit: "%", icon: "cpu", digits: 0, lo: 0.0, hi: Some(100.0) },
    Def { id: "cpu_core_max", group: "cpu", en: "Busiest thread", es: "Hilo más cargado", unit: "%", icon: "cpu", digits: 0, lo: 0.0, hi: Some(100.0) },
    Def { id: "cpu_clock", group: "cpu", en: "CPU clock", es: "Reloj del procesador", unit: "MHz", icon: "zap", digits: 0, lo: 0.0, hi: None },
    Def { id: "cpu_temp", group: "cpu", en: "CPU temperature", es: "Temperatura procesador", unit: "°C", icon: "snowflake", digits: 0, lo: 25.0, hi: Some(100.0) },
    Def { id: "ram", group: "mem", en: "RAM used", es: "RAM usada", unit: "GB", icon: "memory", digits: 1, lo: 0.0, hi: None },
    Def { id: "commit", group: "mem", en: "Committed memory", es: "Memoria comprometida", unit: "GB", icon: "memory", digits: 1, lo: 0.0, hi: None },
    Def { id: "disk_read", group: "mem", en: "Disk read", es: "Lectura de disco", unit: "MB/s", icon: "folder", digits: 1, lo: 0.0, hi: None },
    Def { id: "disk_write", group: "mem", en: "Disk write", es: "Escritura de disco", unit: "MB/s", icon: "folder", digits: 1, lo: 0.0, hi: None },
    Def { id: "ping", group: "net", en: "Ping", es: "Ping", unit: "ms", icon: "wifi", digits: 0, lo: 0.0, hi: None },
    Def { id: "net_down", group: "net", en: "Download", es: "Descarga", unit: "Mb/s", icon: "wifi", digits: 1, lo: 0.0, hi: None },
    Def { id: "net_up", group: "net", en: "Upload", es: "Subida", unit: "Mb/s", icon: "wifi", digits: 1, lo: 0.0, hi: None },
];
const CORES: &str = "cores";
const DEFAULT: &[&str] = &["fps", "gpu_util", "gpu_temp", "gpu_clock", "vram", "gpu_power", "cpu_util", "cpu_core_max", "cpu_clock",
    "ram", "ping", "net_down", CORES];

#[derive(Default)]
pub struct MonState {
    pub samples: VecDeque<Value>,
    pub frames: VecDeque<(f64, f64)>, // (hora del fotograma en s, ms)
    pub last_t: f64,
    pub sel: Vec<String>,
    pub range: usize,
    pub custom: bool,
    pub osd_on: bool,
    pub osd_no_hotkey: bool, // Ctrl+Mayús+O apagado (por defecto encendido)
    pub osd_corner: String,
    pub osd_items: Vec<String>,
    pub overlay: Value, // ui_server._overlay_status: texto, tono, botones
    pub fix_busy: bool,
    pub fix_msg: String,
    loaded: bool,
}

// lo que puede salir en el overlay (sensors.OSD_ITEMS son los de serie)
const OSD_ALL: &[(&str, &str, &str)] = &[
    ("fps", "FPS", "FPS"), ("p1", "1% low", "1 % bajo"), ("ft", "Frame time", "Tiempo de fotograma"),
    ("ft_graph", "Frame time graph", "Gráfica de fotogramas"), ("gpu_util", "GPU usage", "Uso de la gráfica"),
    ("gpu_temp", "GPU temperature", "Temperatura gráfica"), ("gpu_clock", "GPU clock", "Reloj de la gráfica"),
    ("gpu_power", "GPU power", "Consumo de la gráfica"), ("vram", "VRAM", "VRAM"), ("cpu_util", "CPU usage", "Uso del procesador"),
    ("cpu_core_max", "Busiest thread", "Hilo más cargado"), ("cpu_clock", "CPU clock", "Reloj del procesador"),
    ("ram", "RAM", "RAM"), ("ping", "Ping", "Ping"), ("net_down", "Download", "Descarga"),
];
const OSD_DEFAULT: &[&str] = &["fps", "p1", "ft", "gpu_util", "gpu_temp", "cpu_util", "cpu_core_max", "vram", "ram"];

thread_local! {
    static CARDS: RefCell<Option<Rc<VecModel<MonCard>>>> = const { RefCell::new(None) };
    static CORE_BARS: RefCell<Option<Rc<VecModel<f32>>>> = const { RefCell::new(None) };
    static SHOWN_T: Cell<f64> = const { Cell::new(0.0) };
}

fn prefs() -> Option<std::path::PathBuf> {
    crate::app::prefs_dir().map(|d| d.join("monitor.json"))
}

fn load(st: &mut MonState) {
    if st.loaded {
        return;
    }
    st.loaded = true;
    let saved = prefs().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|t| serde_json::from_str::<Value>(&t).ok());
    st.sel = match saved.as_ref().map(|v| arr(v, "sel")) {
        Some(list) if !list.is_empty() => list.iter().filter_map(Value::as_str).filter(|id| *id == CORES || DEFS.iter().any(|d| d.id == *id)).map(String::from).collect(),
        _ => DEFAULT.iter().map(|x| x.to_string()).collect(),
    };
    st.range = saved.as_ref().and_then(|v| v.get("range")).and_then(Value::as_u64).map(|r| (r as usize).min(2)).unwrap_or(0);
    let osd = saved.as_ref().and_then(|v| v.get("osd")).cloned().unwrap_or(Value::Null);
    st.osd_on = b(&osd, "on");
    st.osd_no_hotkey = osd.get("hotkey_on").and_then(Value::as_bool) == Some(false);
    st.osd_corner = match s(&osd, "corner") { c @ ("tl" | "tr" | "bl" | "br") => c.to_string(), _ => "tl".into() };
    st.osd_items = match osd.get("items").and_then(Value::as_array) {
        Some(a) if !a.is_empty() => a.iter().filter_map(Value::as_str).filter(|id| OSD_ALL.iter().any(|o| o.0 == *id)).map(String::from).collect(),
        _ => OSD_DEFAULT.iter().map(|x| x.to_string()).collect(),
    };
}

fn save(st: &MonState) {
    if let Some(p) = prefs() {
        let _ = std::fs::create_dir_all(p.parent().unwrap_or(&p));
        // el motor lee "osd" (sensors.osd_prefs) para encender el overlay en la próxima partida o en la que esté en marcha
        let _ = std::fs::write(p, json!({ "sel": st.sel, "range": st.range,
                                          "osd": { "on": st.osd_on, "hotkey_on": !st.osd_no_hotkey, "corner": st.osd_corner,
                                                   "items": st.osd_items } }).to_string());
    }
}

pub fn enter(app: &App) {
    app.update(|st| load(&mut st.mon));
}

/// Las muestras nuevas del motor (mon_sample con since = la última que ya tenemos).
pub fn merge(st: &mut State, v: Value) {
    let m = &mut st.mon;
    // Ctrl+Mayús+O en partida enciende o apaga el overlay desde el motor: el interruptor enseña cómo quedó
    if let (true, Some(on)) = (m.loaded, v.get("osd_on").and_then(Value::as_bool)) {
        m.osd_on = on;
    }
    if let Some(o) = v.get("overlay") {
        m.overlay = o.clone();
    }
    for x in arr(&v, "samples") {
        let tt = num(x, "t").unwrap_or(0.0);
        if tt <= m.last_t {
            continue;
        }
        // los fotogramas del último segundo de esta muestra, con su hora (repartidos hacia atrás desde tt)
        let frames: Vec<f64> = arr(x, "frames").iter().filter_map(Value::as_f64).collect();
        let mut at = tt;
        let mut stamped: Vec<(f64, f64)> = frames.iter().rev().map(|ms| {
            let p = (at, *ms);
            at -= ms / 1000.0;
            p
        }).collect();
        stamped.reverse();
        let newest = m.frames.back().map(|f| f.0).unwrap_or(0.0);
        m.frames.extend(stamped.into_iter().filter(|f| f.0 > newest + 1e-6));
        while m.frames.len() > FRAMES_KEEP {
            m.frames.pop_front();
        }
        m.last_t = tt;
        m.samples.push_back(x.clone());
        while m.samples.len() > KEEP {
            m.samples.pop_front();
        }
    }
}

pub fn bind(ui: &AppWindow, app: &App) {
    let d = ui.global::<MonData>();
    let a = app.clone();
    d.on_set_range(move |i| {
        a.update(|st| {
            st.mon.range = (i.max(0) as usize).min(2);
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_toggle(move |id| {
        a.update(|st| {
            let id = id.to_string();
            if let Some(i) = st.mon.sel.iter().position(|x| *x == id) {
                st.mon.sel.remove(i);
            } else {
                st.mon.sel.push(id);
            }
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_customize(move |on| a.update(|st| st.mon.custom = on));
    let a = app.clone();
    d.on_osd_toggle(move |on| {
        a.update(|st| {
            st.mon.osd_on = on;
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_osd_hotkey_toggle(move |on| {
        a.update(|st| {
            st.mon.osd_no_hotkey = !on;
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_osd_set_corner(move |c| {
        a.update(|st| {
            st.mon.osd_corner = c.to_string();
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_osd_item(move |id| {
        a.update(|st| {
            let id = id.to_string();
            if let Some(i) = st.mon.osd_items.iter().position(|x| *x == id) {
                st.mon.osd_items.remove(i);
            } else {
                // en el orden del catálogo, no en el del clic
                st.mon.osd_items.push(id);
                st.mon.osd_items.sort_by_key(|x| OSD_ALL.iter().position(|o| o.0 == x).unwrap_or(99));
            }
            save(&st.mon);
        });
    });
    let a = app.clone();
    d.on_fix_run(move || overlay_fix(&a, "apply"));
    let a = app.clone();
    d.on_fix_undo_run(move || overlay_fix(&a, "undo"));
    let a = app.clone();
    d.on_reset(move || {
        a.update(|st| {
            st.mon.sel = DEFAULT.iter().map(|x| x.to_string()).collect();
            save(&st.mon);
        });
    });
}

/// «Hacerlo visible» / «Quitar»: el motor lo hace (o pide permiso a Windows si no está en marcha).
fn overlay_fix(app: &App, op: &str) {
    let (fix, exe) = {
        let st = app.st.lock().unwrap();
        (s(&st.mon.overlay, "fix").to_string(), s(&st.mon.overlay, "exe").to_string())
    };
    if exe.is_empty() && fix.is_empty() {
        return;
    }
    app.update(|st| {
        st.mon.fix_busy = true;
        st.mon.fix_msg.clear();
    });
    app.call("overlay_fix", json!({ "op": op, "fix": fix, "exe": exe }), |st, r| {
        st.mon.fix_busy = false;
        let en = st.en;
        st.mon.fix_msg = match r {
            Ok(v) if v.get("ok").and_then(Value::as_bool) == Some(true) => String::new(),
            Ok(v) if s(&v, "error") == "uac" => t(en, "Windows needs your permission: accept the prompt to apply it.",
                                                  "Windows necesita tu permiso: acepta el aviso para aplicarlo."),
            Ok(v) => format!("{} {}", t(en, "It couldn't be applied:", "No se pudo aplicar:"), s(&v, "error")),
            Err(e) => format!("{} {e}", t(en, "It couldn't be applied:", "No se pudo aplicar:")),
        };
        st.mon.overlay = Value::Null; // el estado nuevo llega con la próxima muestra
    });
}

fn val(x: &Value, id: &str) -> Option<f64> {
    let v = x.get("m").and_then(|m| m.get(id)).and_then(Value::as_f64)?;
    Some(if id == "vram" { v / 1024.0 } else { v })
}

fn nice_ceil(v: f64) -> f64 {
    if v <= 0.0 {
        return 1.0;
    }
    let p = 10f64.powf(v.log10().floor());
    for k in [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0] {
        if k * p >= v {
            return k * p;
        }
    }
    10.0 * p
}

/// Línea y área de los últimos `n`+2 valores para el deslizamiento (ver Slide): viewbox 1000 × 100, el más nuevo
/// pegado al borde derecho; un hueco (sin dato) corta la línea.
fn paths(vals: &[Option<f64>], n: usize, lo: f64, hi: f64) -> (String, String) {
    let k = vals.len();
    // con 2-4 lecturas la línea era una rayita suelta en la esquina: la gráfica sale a partir de 5
    if vals.iter().filter(|v| v.is_some()).count() < 5 || hi <= lo {
        return (String::new(), String::new());
    }
    let step = 1000.0 / (n as f64 + 1.0);
    let y = |v: f64| 96.0 - ((v - lo) / (hi - lo)).clamp(0.0, 1.0) * 90.0;
    let (mut line, mut area) = (String::new(), String::new());
    let mut seg: Vec<(f64, f64)> = Vec::new();
    let flush = |seg: &mut Vec<(f64, f64)>, line: &mut String, area: &mut String| {
        if seg.len() >= 2 {
            for (i, (x, yy)) in seg.iter().enumerate() {
                line.push_str(&format!("{}{x:.1} {yy:.1} ", if i == 0 { "M" } else { "L" }));
            }
            let (x0, xn) = (seg[0].0, seg[seg.len() - 1].0);
            area.push_str(&format!("M{x0:.1} 100 "));
            for (x, yy) in seg.iter() {
                area.push_str(&format!("L{x:.1} {yy:.1} "));
            }
            area.push_str(&format!("L{xn:.1} 100 Z "));
        }
        seg.clear();
    };
    for (j, v) in vals.iter().enumerate() {
        let x = 1000.0 - (k - 1 - j) as f64 * step;
        match v {
            Some(v) => seg.push((x, y(*v))),
            None => flush(&mut seg, &mut line, &mut area),
        }
    }
    flush(&mut seg, &mut line, &mut area);
    (line, area)
}

fn reason(code: &str, en: bool) -> String {
    match code {
        "driver" => t(en, "Windows only gives it through a low-level driver that anti-cheats block. ZDGE installs no drivers.",
            "Windows solo la da con un driver de bajo nivel que los antitrampas bloquean. ZDGE no instala drivers."),
        "gpu" => t(en, "Your graphics card doesn't report it.", "Tu gráfica no informa de este dato."),
        "no_game" => t(en, "Shows up while you play with Game Mode on.", "Sale mientras juegas con Game Mode encendido."),
        _ => t(en, "Not available on this PC.", "No disponible en este PC."),
    }
}

fn warn(id: &str, v: f64, info: &Value) -> bool {
    match id {
        "gpu_temp" => v >= 83.0,
        "cpu_temp" => v >= 90.0,
        "cpu_core_max" => v >= 95.0,
        "gpu_power_pct" => v >= 99.0,
        "ping" => v >= 80.0,
        "ft" => v >= 33.4,
        "vram" => num(info, "vram_total").is_some_and(|tot| tot > 0.0 && v * 1024.0 >= 0.92 * tot),
        "ram" => num(info, "ram_total").is_some_and(|tot| tot > 0.0 && v >= 0.92 * tot),
        _ => false,
    }
}

/// Qué limita los FPS ahora mismo, con los datos de la última muestra. (frase, ¿aviso?)
fn verdict(last: &Value, en: bool) -> (String, bool) {
    let info = last.get("info").cloned().unwrap_or(Value::Null);
    let (gpu, core, fps) = (val(last, "gpu_util"), val(last, "cpu_core_max"), val(last, "fps"));
    if fps.is_none() {
        return (String::new(), false);
    }
    match s(&info, "limit") {
        "thermal" => return (t(en, "Your graphics card is lowering its clock because of temperature: clean the dust or improve the airflow.",
            "Tu gráfica está bajando el reloj por temperatura: limpia el polvo o mejora el flujo de aire."), true),
        "power" if gpu.unwrap_or(0.0) >= 90.0 => return (t(en, "Your graphics card is at its power limit: it gives everything it can.",
            "Tu gráfica está en su límite de potencia: da todo lo que puede."), false),
        _ => {}
    }
    match (gpu, core) {
        (Some(g), _) if g >= 95.0 => (t(en, "Your graphics card is at its maximum: it sets your FPS (normal in demanding games).",
            "Tu gráfica va al máximo: ella pone el límite de tus FPS (normal en juegos exigentes)."), false),
        (Some(g), Some(c)) if c >= 90.0 && g < 85.0 => (t(en, &format!("One processor thread is at {c:.0} % and the graphics card at {g:.0} %: the processor limits your FPS."),
            &format!("Un hilo del procesador va al {c:.0} % y la gráfica al {g:.0} %: el procesador limita tus FPS.")), true),
        (Some(g), Some(c)) if g < 80.0 && c < 80.0 => (t(en, "Neither the graphics card nor the processor is at its limit: a cap sets your FPS (the game's, V-Sync or the driver's).",
            "Ni la gráfica ni el procesador van al límite: tus FPS los fija un tope (del juego, V-Sync o el driver)."), false),
        _ => (String::new(), false),
    }
}

fn set_cards(d: &MonData, cards: Vec<MonCard>) {
    CARDS.with(|c| {
        let mut c = c.borrow_mut();
        // mismas tarjetas: se cambian en su sitio, y así sus números y gráficas se animan
        if let Some(m) = c.as_ref() {
            if m.row_count() == cards.len() && (0..cards.len()).all(|i| m.row_data(i).is_some_and(|r| r.id == cards[i].id)) {
                for (i, card) in cards.into_iter().enumerate() {
                    m.set_row_data(i, card);
                }
                return;
            }
        }
        let m = Rc::new(VecModel::from(cards));
        d.set_cards(ModelRc::from(m.clone()));
        *c = Some(m);
    });
}

fn set_cores(d: &MonData, cores: Vec<f32>) {
    CORE_BARS.with(|c| {
        let mut c = c.borrow_mut();
        if let Some(m) = c.as_ref() {
            if m.row_count() == cores.len() {
                for (i, v) in cores.into_iter().enumerate() {
                    m.set_row_data(i, v);
                }
                return;
            }
        }
        let m = Rc::new(VecModel::from(cores));
        d.set_cores(ModelRc::from(m.clone()));
        *c = Some(m);
    });
}

pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<MonData>();
    let m = &st.mon;
    let n = RANGES[m.range.min(2)];
    d.set_range(m.range as i32);
    d.set_points(n as i32);
    d.set_custom(m.custom);
    let null = Value::Null;
    let last = m.samples.back().unwrap_or(&null);
    d.set_warming(m.samples.is_empty());
    let info = last.get("info").cloned().unwrap_or(Value::Null);
    let missing = last.get("missing").cloned().unwrap_or(Value::Null);

    // ---- tarjetas
    let visible: Vec<&Value> = m.samples.iter().rev().take(n + 2).collect::<Vec<_>>().into_iter().rev().collect();
    let window: Vec<&Value> = m.samples.iter().rev().take(n).collect();
    // sin juego, las tarjetas del juego (FPS, fotograma…) solo repetirían «abre un juego» del panel de arriba
    let playing = val(last, "fps").is_some();
    let cards: Vec<MonCard> = m.sel.iter().filter_map(|id| DEFS.iter().find(|d| d.id == id))
        .filter(|def| playing || def.group != "game").map(|def| {
        let vals: Vec<Option<f64>> = visible.iter().map(|x| val(x, def.id)).collect();
        let seen: Vec<f64> = window.iter().filter_map(|x| val(x, def.id)).collect();
        let cur = val(last, def.id);
        let hi = match def.id {
            "vram" => num(&info, "vram_total").map(|v| v / 1024.0).unwrap_or(8.0),
            "ram" | "commit" => num(&info, "ram_total").map(|v| if def.id == "commit" { v * 1.5 } else { v }).unwrap_or(16.0),
            _ => def.hi.unwrap_or_else(|| nice_ceil(seen.iter().cloned().fold(0.0, f64::max).max(match def.id {
                "fps" | "p1" | "p01" => 60.0,
                "ft" => 20.0,
                "ping" => 40.0,
                "gpu_clock" | "cpu_clock" | "gpu_mem_clock" => 1000.0,
                _ => 1.0,
            }) * 1.12)),
        };
        let (line, area) = paths(&vals, n, def.lo, hi);
        let digits = def.digits as usize;
        let sub = if seen.is_empty() {
            String::new()
        } else {
            let (mn, mx) = seen.iter().fold((f64::MAX, f64::MIN), |(a, b), v| (a.min(*v), b.max(*v)));
            let avg = seen.iter().sum::<f64>() / seen.len() as f64;
            t(en, &format!("min {} · avg {} · max {}", fmt_num(mn, digits, en), fmt_num(avg, digits, en), fmt_num(mx, digits, en)),
              &format!("mín {} · media {} · máx {}", fmt_num(mn, digits, en), fmt_num(avg, digits, en), fmt_num(mx, digits, en)))
        };
        let code = missing.get(def.id).and_then(Value::as_str).unwrap_or(if m.samples.is_empty() { "" } else { "na" });
        MonCard {
            id: def.id.into(),
            label: t(en, def.en, def.es).into(),
            unit: def.unit.into(),
            icon: def.icon.into(),
            value: cur.unwrap_or(0.0) as f32,
            digits: def.digits,
            has: cur.is_some(),
            text: "–".into(),
            sub: sub.into(),
            line: line.into(),
            area: area.into(),
            warn: cur.is_some_and(|v| warn(def.id, v, &info)),
            hint: if m.samples.is_empty() { t(en, "Reading…", "Leyendo…") } else { reason(code, en) }.into(),
        }
    }).collect();
    set_cards(&d, cards);

    // ---- hilos del procesador
    let cores: Vec<f32> = arr(last, "cores").iter().filter_map(Value::as_f64).map(|v| v as f32).collect();
    d.set_show_cores(m.sel.iter().any(|x| x == CORES) && !cores.is_empty());
    let busy = cores.iter().filter(|v| **v >= 90.0).count();
    d.set_cores_sub(if cores.is_empty() { String::new() } else if busy > 0 {
        t(en, &format!("{} threads · {busy} at the limit", cores.len()), &format!("{} hilos · {busy} al límite", cores.len()))
    } else {
        t(en, &format!("{} threads", cores.len()), &format!("{} hilos", cores.len()))
    }.into());
    set_cores(&d, cores);

    // ---- la partida
    let fps = val(last, "fps");
    let gs = st.status.as_ref().unwrap_or(&null);
    let game = s(gs, "game_name");
    d.set_has_game(fps.is_some());
    d.set_fps(fps.unwrap_or(0.0) as f32);
    let opt = |id: &str, digits: usize| val(last, id).map(|v| fmt_num(v, digits, en)).unwrap_or("–".into());
    d.set_ft(opt("ft", 1).into());
    d.set_p1(opt("p1", 0).into());
    d.set_p01(opt("p01", 0).into());
    d.set_api(if fps.is_some() { s(last, "api").to_string() } else { String::new() }.into());
    let mode = crate::pages::home::engine_mode(st);
    d.set_game_text(if fps.is_some() {
        if game.is_empty() { t(en, "Your game", "Tu juego") } else { game.to_string() }
    } else if b(gs, "active") {
        t(en, &format!("Reading the frames of {game}…"), &format!("Leyendo los fotogramas de {game}…"))
    } else if mode == "off" {
        t(en, "Game Mode is off: turn it on to measure your FPS live.", "Game Mode está apagado: enciéndelo para medir tus FPS en directo.")
    } else if st.status.is_some() && !b(gs, "elevated") && b(gs, "running") {
        t(en, "Live FPS need Game Mode with administrator rights.", "Los FPS en directo necesitan Game Mode con permisos de administrador.")
    } else {
        t(en, "Open a game: as soon as Game Mode detects it, its FPS show up here.", "Abre un juego: en cuanto Game Mode lo detecte, verás aquí sus FPS.")
    }.into());
    let (v, vw) = verdict(last, en);
    d.set_verdict(v.into());
    d.set_verdict_warn(vw);

    // ---- tiempo de fotograma: los últimos segundos, cada fotograma un punto; los tirones en ámbar
    let newest = m.frames.back().map(|f| f.0).unwrap_or(0.0);
    let recent: Vec<(f64, f64)> = if fps.is_some() { m.frames.iter().filter(|f| f.0 >= newest - FT_SPAN_S).cloned().collect() } else { Vec::new() };
    if recent.len() >= 2 {
        let mut sorted: Vec<f64> = recent.iter().map(|f| f.1).collect();
        sorted.sort_by(|a, b| a.total_cmp(b));
        let median = sorted[sorted.len() / 2];
        let p99 = sorted[(sorted.len() * 99 / 100).min(sorted.len() - 1)];
        let top = nice_ceil((p99 * 1.4).max(median * 2.2).max(8.0)).min(250.0);
        let t0 = newest - FT_SPAN_S;
        let x = |tt: f64| ((tt - t0) / FT_SPAN_S * 1000.0).clamp(0.0, 1000.0);
        let y = |ms: f64| 100.0 - (ms / top).clamp(0.0, 1.0) * 96.0;
        let mut line = String::new();
        for (i, (tt, ms)) in recent.iter().enumerate() {
            line.push_str(&format!("{}{:.1} {:.1} ", if i == 0 { "M" } else { "L" }, x(*tt), y(*ms)));
        }
        let spike = (median * 2.5).max(median + 8.0);
        let mut spikes = String::new();
        for (tt, ms) in recent.iter().filter(|f| f.1 >= spike) {
            spikes.push_str(&format!("M{:.1} 100 L{:.1} {:.1} ", x(*tt), x(*tt), y(*ms)));
        }
        d.set_ft_line(line.into());
        d.set_ft_spikes(spikes.into());
        d.set_ft_top(format!("{} ms", fmt_num(top, 0, en)).into());
    } else {
        d.set_ft_line("".into());
        d.set_ft_spikes("".into());
        d.set_ft_top("".into());
    }

    // ---- personalizar
    let mut picks: Vec<MonPick> = DEFS.iter().map(|def| {
        let code = missing.get(def.id).and_then(Value::as_str).unwrap_or("");
        let can = !matches!(code, "driver" | "gpu" | "na") || m.samples.is_empty() && code.is_empty();
        MonPick {
            id: def.id.into(),
            group: def.group.into(),
            label: t(en, def.en, def.es).into(),
            on: m.sel.iter().any(|x| x == def.id),
            can,
            reason: if can { String::new() } else { reason(code, en) }.into(),
        }
    }).collect();
    picks.insert(
        DEFS.iter().position(|d| d.id == "cpu_temp").unwrap_or(picks.len()) + 1,
        MonPick { id: CORES.into(), group: "cpu".into(), label: t(en, "Processor threads", "Hilos del procesador").into(),
                  on: m.sel.iter().any(|x| x == CORES), can: true, reason: "".into() },
    );
    // en su sitio: se pinta con cada muestra (1 s) y, recreada, el panel «Personalizar» abierto parpadeaba
    put!(d, set_catalog, get_catalog, picks);
    d.set_osd_on(m.osd_on);
    d.set_osd_hotkey(!m.osd_no_hotkey);
    d.set_fix_text(lt(m.overlay.get("text"), en).into());
    d.set_fix_tone(s(&m.overlay, "tone").into());
    d.set_fix_action(lt(m.overlay.get("action"), en).into());
    d.set_fix_undo(lt(m.overlay.get("undo"), en).into());
    d.set_fix_busy(m.fix_busy);
    d.set_fix_msg(m.fix_msg.clone().into());
    d.set_osd_corner(m.osd_corner.clone().into());
    put!(d, set_osd_catalog, get_osd_catalog, OSD_ALL.iter().map(|(id, e, es)| MonPick {
        id: (*id).into(), group: "osd".into(), label: t(en, e, es).into(), on: m.osd_items.iter().any(|x| x == id), can: true, reason: "".into(),
    }).collect::<Vec<_>>());

    // ---- deslizamiento: avanza un paso por muestra nueva
    if m.last_t > SHOWN_T.with(Cell::get) {
        SHOWN_T.with(|c| c.set(m.last_t));
        d.set_snap(true);
        d.set_shift(0.0);
        let w = ui.as_weak();
        slint::Timer::single_shot(std::time::Duration::from_millis(16), move || {
            if let Some(ui) = w.upgrade() {
                let d = ui.global::<MonData>();
                d.set_snap(false);
                d.set_shift(1.0);
            }
        });
    }
}
