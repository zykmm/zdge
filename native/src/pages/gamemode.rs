//! Game Mode (gamemode-setup.jsx + GameModeRoute de main.jsx): qué hace ZDGE cuando juegas, qué apps pausa y cuándo
//! se activa. Cada cambio se guarda al momento con gm_apply.
use serde_json::{json, Value};
use slint::ComponentHandle;

use crate::app::{app_title, icon, App, State};
use crate::fmt::{arr, b, fmt_num, numz, s, t};
use crate::{AppChip, AppWindow, GmData, RuleRow};

#[derive(Default)]
pub struct GmState {
    pub state: Option<Value>, // gm_get_state: {settings, hybrid, apps, status}
    pub procs: Vec<Value>,
    pub installed: Option<Vec<Value>>,
    pub refreshing: bool,
    pub note: String,
    pub busy: bool,
    pub picking: String, // "" | freeze | games
    pub query: String,
    pub all: bool,
    pub err: String,
}

/// Anticheats: nunca se pausan ni se tratan como juego.
fn anticheat(n: &str) -> bool {
    let n = n.to_lowercase();
    n.contains("anticheat") || n.contains("_eac") || n.starts_with("eac") || n.contains("battleye")
        || n.starts_with("beservice") || n.starts_with("bedaisy")
        || ["vgc.exe", "vgtray.exe", "vgm.exe"].contains(&n.as_str())
        || n.contains("faceit") || n.starts_with("ace-") || n.contains("riot vanguard")
}

fn is_exe(q: &str) -> bool {
    let q = q.trim();
    q.len() > 4 && q.to_lowercase().ends_with(".exe") && !q.chars().any(|c| "\\/:*?\"<>|".contains(c))
}

fn mem(b: f64, en: bool) -> String {
    if b >= 1073741824.0 { format!("{} GB", fmt_num(b / 1073741824.0, 1, en)) } else { format!("{} MB", (b / 1048576.0).round() as i64) }
}

pub(crate) fn settings(st: &State) -> Value {
    st.gm.state.as_ref().and_then(|s| s.get("settings")).cloned().unwrap_or_else(|| {
        json!({ "enabled": true, "trigger": "any_fullscreen", "games": [], "freeze": false, "freeze_apps": [],
                "priority": true, "p_cores": true, "services_basic": true, "services_aggressive": false })
    })
}

fn keys(c: &Value, k: &str) -> Vec<String> {
    arr(c, k).iter().map(|a| s(a, "name").to_lowercase()).collect()
}

pub fn enter(app: &App) {
    load(app);
    let a = app.clone();
    app.call("games_installed", json!({}), move |st, r| {
        let list = match r {
            Ok(Value::Array(l)) => l,
            _ => Vec::new(),
        };
        let metas: Vec<(String, Value)> = list.iter().map(|g| (s(g, "name").to_string(), json!({ "title": s(g, "title"), "icon": g.get("icon") }))).collect();
        st.gm.installed = Some(list);
        let a = a.clone();
        std::thread::spawn(move || a.store_meta(metas));
    });
}

/// gm_get_state y la lista de procesos abiertos (Actualizar hace lo mismo).
pub(crate) fn load(app: &App) {
    app.update(|st| st.gm.refreshing = true);
    let a = app.clone();
    app.call("gm_get_state", json!({}), move |st, r| {
        st.gm.refreshing = false;
        match r {
            Ok(v) => {
                // nombres e iconos de las apps guardadas que el motor ya conoce
                let metas: Vec<(String, Value)> = v.get("apps").and_then(Value::as_object).map(|m| m.iter().map(|(k, x)| (k.clone(), x.clone())).collect()).unwrap_or_default();
                let c = v.get("settings").cloned().unwrap_or(Value::Null);
                let saved: Vec<(String, String)> = arr(&c, "freeze_apps").iter().chain(arr(&c, "games")).map(|x| (s(x, "name").to_string(), s(x, "path").to_string())).collect();
                st.gm.state = Some(v);
                let a = a.clone();
                std::thread::spawn(move || {
                    a.store_meta(metas);
                    a.want_meta(saved);
                });
            }
            Err(e) => st.gm.note = e,
        }
    });
    let a = app.clone();
    app.call("gm_list_processes", json!({}), move |st, r| {
        if let Ok(Value::Array(list)) = r {
            let metas: Vec<(String, Value)> = list.iter().filter(|p| !s(p, "title").is_empty()).map(|p| (s(p, "name").to_string(), json!({ "title": s(p, "title"), "icon": p.get("icon") }))).collect();
            st.gm.procs = list;
            let a = a.clone();
            std::thread::spawn(move || a.store_meta(metas));
        }
    });
}

/// Guarda los ajustes: se ven cambiados al momento y gm_apply devuelve los que quedaron.
pub(crate) fn apply(app: &App, f: impl FnOnce(&mut Value)) {
    let next = {
        let mut st = app.st.lock().unwrap();
        let mut c = settings(&st);
        f(&mut c);
        let entry = st.gm.state.get_or_insert_with(|| json!({}));
        entry["settings"] = c.clone();
        st.gm.busy = true;
        c
    };
    app.repaint();
    app.call("gm_apply", json!({ "settings": next }), |st, r| {
        st.gm.busy = false;
        match r {
            Ok(v) => {
                let entry = st.gm.state.get_or_insert_with(|| json!({}));
                if let Some(c) = v.get("settings") {
                    entry["settings"] = c.clone();
                }
                if let Some(x) = v.get("status") {
                    entry["status"] = x.clone();
                }
            }
            Err(e) => st.gm.note = e,
        }
    });
}

fn add_app(app: &App, list: &str, name: String, path: Option<String>) {
    let list = list.to_string();
    apply(app, move |c| {
        if let Some(a) = c[&list].as_array_mut() {
            a.push(json!({ "name": name, "path": path }));
        }
        if list == "freeze_apps" {
            c["freeze"] = json!(true);
        }
    });
}

fn remove_app(app: &App, list: &str, k: usize) {
    let list = list.to_string();
    apply(app, move |c| {
        if let Some(a) = c[&list].as_array_mut() {
            if k < a.len() {
                a.remove(k);
            }
        }
    });
}

/// Las apps que se pueden añadir ahora mismo (filtradas por la búsqueda).
const PICK_MAX: usize = 18;

fn picker_list(st: &State) -> Vec<&Value> {
    let c = settings(st);
    let (fk, gk) = (keys(&c, "freeze_apps"), keys(&c, "games"));
    let q = st.gm.query.trim().to_lowercase();
    st.gm.procs
        .iter()
        .filter(|p| {
            let n = s(p, "name").to_lowercase();
            !b(p, "protected") && !fk.contains(&n) && !gk.contains(&n) && !anticheat(&n)
                && if q.is_empty() { st.gm.all || b(p, "has_window") } else { format!("{} {}", s(p, "title"), s(p, "name")).to_lowercase().contains(&q) }
        })
        .collect()
}

/// Reglas por juego: los juegos de la lista («Solo mis juegos») o los reconocidos («Automático»): (exe, título, tienda).
fn rule_games(st: &State) -> Vec<(String, String)> {
    let c = settings(st);
    if s(&c, "trigger") == "library" {
        arr(&c, "games").iter().map(|g| (s(g, "name").to_string(), app_title(st, s(g, "name")))).collect()
    } else {
        st.gm.installed.as_deref().unwrap_or(&[]).iter().map(|g| (s(g, "name").to_string(), s(g, "title").to_string())).collect()
    }
}

/// Lo que Game Mode hace en general para cada clave de las reglas (rules.py).
fn rule_default(c: &Value, key: &str) -> bool {
    match key {
        "services" => b(c, "services_basic"),
        "p_cores" => b(c, "p_cores"),
        k => b(c, k),
    }
}

pub(crate) fn set_rule(c: &mut Value, exe: &str, key: &str, v: Option<bool>) {
    let exe = exe.to_lowercase();
    if !c["rules"].is_object() {
        c["rules"] = json!({});
    }
    let general = rule_default(c, key);
    let mut entry = c["rules"].get(&exe).cloned().filter(Value::is_object).unwrap_or_else(|| json!({}));
    match v {
        Some(v) if v != general => entry[key] = json!(v),
        _ => {
            entry.as_object_mut().map(|o| o.remove(key));
        }
    }
    let rules = c["rules"].as_object_mut().unwrap();
    if entry.as_object().is_some_and(|o| o.is_empty()) {
        rules.remove(&exe);
    } else {
        rules.insert(exe, entry);
    }
}

fn free_installed(st: &State) -> Vec<&Value> {
    let gk = keys(&settings(st), "games");
    st.gm.installed.as_deref().unwrap_or(&[]).iter().filter(|g| !gk.contains(&s(g, "name").to_lowercase())).collect()
}

pub fn bind(ui: &AppWindow, app: &App) {
    let d = ui.global::<GmData>();
    let a = app.clone();
    d.on_set(move |key, v| {
        let key = key.to_string();
        apply(&a, move |c| match key.as_str() {
            "services_basic" => {
                c["services_basic"] = json!(v);
                if !v {
                    c["services_aggressive"] = json!(false);
                }
            }
            "library" => c["trigger"] = json!(if v { "library" } else { "any_fullscreen" }),
            k => c[k] = json!(v),
        });
    });
    let a = app.clone();
    d.on_rule_set(move |i, key, v| {
        let exe = rule_games(&a.st.lock().unwrap()).get(i as usize).map(|g| g.0.clone());
        if let Some(exe) = exe {
            let key = key.to_string();
            apply(&a, move |c| set_rule(c, &exe, &key, Some(v)));
        }
    });
    let a = app.clone();
    d.on_rule_reset(move |i| {
        let exe = rule_games(&a.st.lock().unwrap()).get(i as usize).map(|g| g.0.to_lowercase());
        if let Some(exe) = exe {
            apply(&a, move |c| {
                c["rules"].as_object_mut().map(|o| o.remove(&exe));
            });
        }
    });
    let a = app.clone();
    d.on_remove_freeze(move |k| remove_app(&a, "freeze_apps", k as usize));
    let a = app.clone();
    d.on_remove_game(move |k| remove_app(&a, "games", k as usize));
    let a = app.clone();
    d.on_add_installed(move |k| {
        let g = free_installed(&a.st.lock().unwrap()).get(k as usize).map(|g| (s(g, "name").to_string(), s(g, "path").to_string()));
        if let Some((n, p)) = g {
            add_app(&a, "games", n, (!p.is_empty()).then_some(p));
        }
    });
    let a = app.clone();
    d.on_start_pick(move |which| {
        a.update(|st| {
            st.gm.picking = which.to_string();
            st.gm.query.clear();
            st.gm.err.clear();
            st.gm.all = false;
        });
    });
    let a = app.clone();
    d.on_close_pick(move || a.update(|st| st.gm.picking.clear()));
    let a = app.clone();
    d.on_refresh(move || load(&a));
    let a = app.clone();
    d.on_toggle_all(move || a.update(|st| st.gm.all = !st.gm.all));
    let a = app.clone();
    d.on_query_edited(move |q| {
        a.update(|st| {
            st.gm.query = q.to_string();
            st.gm.err.clear();
        })
    });
    let a = app.clone();
    d.on_pick(move |k| {
        let (list, p) = {
            let st = a.st.lock().unwrap();
            let list = if st.gm.picking == "games" { "games" } else { "freeze_apps" };
            (list, picker_list(&st).get(k as usize).map(|p| (s(p, "name").to_string(), s(p, "path").to_string())))
        };
        if let Some((n, path)) = p {
            add_app(&a, list, n, (!path.is_empty()).then_some(path));
        }
    });
    let (a, w) = (app.clone(), ui.as_weak());
    d.on_query_accepted(move |q| {
        let q = q.trim().to_string();
        let (en, list, taken) = {
            let st = a.st.lock().unwrap();
            let c = settings(&st);
            let n = q.to_lowercase();
            (st.en, if st.gm.picking == "games" { "games" } else { "freeze_apps" },
             keys(&c, "freeze_apps").contains(&n) || keys(&c, "games").contains(&n) || anticheat(&n))
        };
        if !is_exe(&q) {
            return a.update(|st| st.gm.err = t(en, "Type the program name ending in .exe, for example chrome.exe", "Escribe el nombre del programa terminado en .exe, por ejemplo chrome.exe"));
        }
        if taken {
            return a.update(|st| st.gm.err = t(en, "That app cannot be added here.", "Esa app no se puede añadir aquí."));
        }
        a.update(|st| {
            st.gm.query.clear();
            st.gm.err.clear();
        });
        if let Some(ui) = w.upgrade() {
            ui.global::<GmData>().set_query("".into());
        }
        a.want_meta(vec![(q.clone(), String::new())]);
        add_app(&a, list, q, None);
    });
}

fn chip(st: &State, name: &str, title: String, sub: String) -> AppChip {
    let (img, has) = icon(st, name);
    AppChip { name: name.into(), title: title.into(), sub: sub.into(), icon: img, has_icon: has }
}

/// El motor de Game Mode se cerró por un fallo: ZDGE.exe lo dejó todo como estaba y lo volvió a lanzar (o se rindió
/// tras varios fallos seguidos). Antes no se decía nada y Game Mode se quedaba apagado.
fn crash_note(state: Option<&Value>, en: bool) -> String {
    let status = state.and_then(|s| s.get("status"));
    let Some(c) = status.and_then(|s| s.get("crash")).filter(|c| c.is_object()) else {
        // ajustes permanentes de una versión anterior que ZDGE ya no hace y deshizo solo (retire.py)
        if status.and_then(|s| s.get("retired")).is_some_and(|r| r.is_object()) {
            return t(en, "ZDGE undid permanent tweaks from an older version that it no longer makes (interrupts, timer, MPO…). Restart Windows to finish.",
                     "ZDGE deshizo ajustes permanentes de una versión anterior que ya no hace (interrupciones, reloj, MPO…). Reinicia Windows para terminar.");
        }
        return String::new();
    };
    if b(c, "gave_up") {
        t(en, "Game Mode's engine crashed several times in a row and stopped. Everything was put back as it was. Turn Game Mode off and on again; if it keeps happening, send data/zdge.log.",
          "El motor de Game Mode falló varias veces seguidas y se detuvo. Todo quedó como estaba. Apaga y enciende Game Mode; si se repite, envía data/zdge.log.")
    } else {
        t(en, "Game Mode's engine closed because of an error. ZDGE put everything back as it was and started it again.",
          "El motor de Game Mode se cerró por un error. ZDGE lo dejó todo como estaba y lo volvió a arrancar.")
    }
}

pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<GmData>();
    let g = &st.gm;
    d.set_loaded(g.state.is_some());
    d.set_note(if g.note.is_empty() { crash_note(g.state.as_ref(), en) } else { g.note.clone() }.into());
    d.set_busy(g.busy);
    let Some(state) = &g.state else { return };
    let c = settings(st);
    d.set_hybrid(b(state, "hybrid"));
    d.set_p_cores(b(&c, "p_cores"));
    d.set_services_basic(b(&c, "services_basic"));
    d.set_services_aggressive(b(&c, "services_aggressive"));
    d.set_priority(b(&c, "priority"));
    d.set_freeze(b(&c, "freeze"));
    d.set_compare(b(&c, "compare"));
    d.set_cpu_awake(b(&c, "cpu_awake"));
    d.set_library(s(&c, "trigger") == "library");
    let saved = |k: &str| -> Vec<AppChip> {
        arr(&c, k).iter().map(|a| {
            let n = s(a, "name");
            chip(st, n, app_title(st, n), n.to_string())
        }).collect()
    };
    put!(d, set_freeze_apps, get_freeze_apps, saved("freeze_apps"));
    put!(d, set_games, get_games, saved("games"));
    let rules = c.get("rules").cloned().unwrap_or_else(|| json!({}));
    put!(d, set_rules, get_rules, rule_games(st).into_iter().take(24).map(|(exe, title)| {
        let r = rules.get(exe.to_lowercase()).cloned().unwrap_or_else(|| json!({}));
        let v = |k: &str| r.get(k).and_then(Value::as_bool).unwrap_or_else(|| rule_default(&c, k));
        RuleRow {
            p_cores: v("p_cores"), services: v("services"), priority: v("priority"), freeze: v("freeze"),
            custom: r.as_object().is_some_and(|o| !o.is_empty()),
            a: chip(st, &exe, title, String::new()),
        }
    }).collect());
    let store = |x: &Value| if s(x, "store") == "Windows" { t(en, "Recognized by Windows", "Reconocido por Windows") } else { s(x, "store").to_string() };
    d.set_installed_loaded(g.installed.is_some());
    put!(d, set_installed, get_installed, g.installed.as_deref().unwrap_or(&[]).iter().map(|x| chip(st, s(x, "name"), s(x, "title").to_string(), store(x))).collect());
    put!(d, set_installed_free, get_installed_free, free_installed(st).into_iter().map(|x| chip(st, s(x, "name"), s(x, "title").to_string(), store(x))).collect());

    // el buscador de apps abiertas
    d.set_picking(g.picking.clone().into());
    d.set_refreshing(g.refreshing);
    d.set_picker_hint(match g.picking.as_str() {
        "games" => t(en, "Open the game and click it here, or type its .exe.", "Abre el juego y tócalo aquí, o escribe su .exe."),
        _ => t(en, "Click an app to pause it while you play.", "Toca una app para pausarla mientras juegas."),
    }.into());
    d.set_picker_err(g.err.clone().into());
    let list = picker_list(st);
    let q = g.query.trim();
    d.set_picker_empty(if !list.is_empty() {
        String::new()
    } else if !q.is_empty() && is_exe(q) {
        t(en, "It is not open. Press Enter to add it by name.", "No está abierta. Pulsa Intro para añadirla por su nombre.")
    } else {
        t(en, "There is nothing else to add.", "No hay nada más que añadir.")
    }.into());
    let (fk, gk) = (keys(&c, "freeze_apps"), keys(&c, "games"));
    let hidden = g.procs.iter().filter(|p| {
        let n = s(p, "name").to_lowercase();
        !b(p, "protected") && !b(p, "has_window") && !fk.contains(&n) && !gk.contains(&n) && !anticheat(&n)
    }).count();
    let over = list.len().saturating_sub(PICK_MAX);
    d.set_picker_more(if over > 0 {
        t(en, &format!("{over} more: type in the search box to find them"), &format!("{over} más: escribe en el buscador para encontrarlas"))
    } else if !q.is_empty() || hidden == 0 {
        String::new()
    } else if g.all {
        t(en, "Show only apps with a window", "Ver solo apps con ventana")
    } else {
        t(en, &format!("Also show {hidden} processes without a window"), &format!("Ver también {hidden} procesos sin ventana"))
    }.into());
    // sin lista con scroll propio dentro de la página (se queda con la rueda del ratón): los primeros, y el buscador
    put!(d, set_picker, get_picker, list.iter().take(PICK_MAX).map(|p| {
        let n = s(p, "name");
        let title = if s(p, "title").is_empty() { n.to_string() } else { s(p, "title").to_string() };
        chip(st, n, title, format!("{n} · {}", mem(numz(p, "memory"), en)))
    }).collect());
}
