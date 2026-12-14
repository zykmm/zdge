//! Inicio (home.jsx, gains.jsx, effort.jsx): Game Mode, la última partida, tu evolución, lo que ZDGE está haciendo,
//! la revisión del PC y el PC en directo.
use std::collections::HashMap;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use slint::{ComponentHandle, SharedString};

use crate::app::{app_title, glow, icon, App, State};
use crate::fmt::{arr, b, fluidez, fluidez_label, fmt_bytes, fmt_date_time, fmt_num, fmt_time, fmt_when, lt, now, num, numz, s, spark, t};
use crate::{Api, AppWindow, FeedItem, GameSession, GameTile, HomeData, ScanStep, Step, Todo};

/// home.jsx engineMode(): sin registrar, apagado con el botón, arrancando, listo o jugando.
const FEED_ROWS: usize = 6;
const SPINUP: Duration = Duration::from_millis(2600);

pub fn engine_mode(st: &State) -> &'static str {
    let Some(s) = &st.status else { return "loading" };
    if b(s, "active") {
        return "active";
    }
    if !b(s, "installed") {
        return "setup";
    }
    if !b(s, "enabled") {
        return "off";
    }
    // recién encendido: el rotor gira deprisa en verde (como el instalador) aunque el motor arranque al instante
    if st.requested_at.is_some_and(|t| t.elapsed() < SPINUP) {
        return "starting";
    }
    if b(s, "running") {
        return "ready";
    }
    if st.requested_at.is_some_and(|t| t.elapsed() < Duration::from_secs(40)) { "starting" } else { "stopped" }
}

pub fn render_rotor(ui: &AppWindow, mode: &str) {
    let h = ui.global::<HomeData>();
    h.set_mode(mode.into());
    h.set_rotor_mode(
        match mode {
            "active" => "active",
            "ready" => "ready",
            "setup" | "stopped" => "warn",
            "starting" => "spinup",
            _ => "off",
        }
        .into(),
    );
}

pub fn enter(app: &App) {
    load_sessions(app);
    let a = app.clone();
    app.call("games_installed", json!({}), move |st, r| {
        if let Ok(Value::Array(list)) = r {
            let metas: Vec<(String, Value)> =
                list.iter().map(|g| (s(g, "name").to_string(), json!({ "title": s(g, "title"), "icon": g.get("icon") }))).collect();
            st.my_games = Some(list);
            let a = a.clone();
            std::thread::spawn(move || a.store_meta(metas));
        }
    });
    // los ajustes de Game Mode: el interruptor de cada juego (la ficha) los necesita antes de poder usarse
    if app.st.lock().unwrap().gm.state.is_none() {
        app.call("gm_get_state", json!({}), |st, r| {
            if let (Ok(v), None) = (r, &st.gm.state) {
                st.gm.state = Some(v);
            }
        });
    }
    // lo que se puede limpiar (una vez por sesión de la app; «Limpieza» lo repite si quieres)
    crate::pages::tools::enter_clean(app);
    // una revisión en marcha (se lanzó y se cambió de pantalla): se sigue enseñando. Las de otro día no ocupan Inicio.
    app.call("pc_scan_status", json!({}), |st, r| {
        if let Ok(v) = r {
            if b(&v, "running") && !arr(&v, "steps").is_empty() {
                st.scan = Some(v);
            }
        }
    });
}

/// zdge_stats: las partidas medidas (Inicio y Sesiones las comparten).
pub fn load_sessions(app: &App) {
    let a = app.clone();
    app.call("zdge_stats", json!({}), move |st, r| match r {
        Ok(Value::Array(list)) => {
            // los juegos y los programas que causaron tirones: sus iconos y nombres para Inicio y Partidas
            let exes: Vec<(String, String)> = list.iter()
                .flat_map(|x| std::iter::once(s(x, "exe").to_string()).chain(arr(x, "culprits").iter().filter_map(Value::as_str).filter(|c| c.to_lowercase().ends_with(".exe")).map(String::from)))
                .map(|e| (e, String::new()))
                .collect();
            st.sessions = Some(list);
            st.sessions_err.clear();
            let a = a.clone();
            std::thread::spawn(move || {
                a.want_meta(exes);
                crate::pages::stats::need(&a);
            });
        }
        Ok(_) => st.sessions = Some(Vec::new()),
        Err(e) => st.sessions_err = e,
    });
}

pub fn bind(ui: &AppWindow, app: &App) {
    let h = ui.global::<HomeData>();
    let a = app.clone();
    h.on_run(move |cmd| {
        let cmd = cmd.to_string();
        // un clic mientras la orden anterior aún no ha vuelto no hace nada: si no, una respuesta tardía podía
        // devolver el interruptor a como estaba (encendido → apagado → encendido)
        if cmd.starts_with("gm_power") && a.st.lock().unwrap().home_busy {
            return;
        }
        // el interruptor de Game Mode (Inicio y barra lateral): gm_power con on=true/false
        let (call, args) = match cmd.as_str() {
            "gm_power_on" => ("gm_power", json!({ "on": true })),
            "gm_power_off" => ("gm_power", json!({ "on": false })),
            c => (c, json!({})),
        };
        let call = call.to_string();
        a.update(|st| {
            st.home_busy = true;
            st.home_note.clear();
            if cmd == "gm_power_on" {
                st.requested_at = Some(Instant::now()); // el rotor gira deprisa en verde hasta que el motor arranca
            }
            if let (Some(s), Some(on)) = (st.status.as_mut(), args.get("on").and_then(Value::as_bool)) {
                s["enabled"] = json!(on); // se ve al instante; gm_power devuelve el estado real
                if !on {
                    s["running"] = json!(false);
                    s["active"] = json!(false);
                }
            }
        });
        if cmd == "gm_power_on" {
            let a3 = a.clone(); // al terminar el giro de encendido, se repinta en su estado real
            std::thread::spawn(move || {
                std::thread::sleep(SPINUP + Duration::from_millis(50));
                a3.update(|_| {});
            });
        }
        let a2 = a.clone();
        a.call(&call, args, move |st, r| {
            st.home_busy = false;
            if let Ok(v) = &r {
                if v.get("enabled").is_some() {
                    st.status = Some(v.clone());
                }
            }
            match r {
                Ok(_) if cmd == "gm_install" => {
                    st.requested_at = Some(Instant::now());
                    st.home_note = t(st.en, "Accept the Windows prompt. Game Mode starts right after.",
                        "Acepta el aviso de Windows. Game Mode arranca justo después.");
                }
                Ok(_) => {}
                Err(e) => st.home_note = e,
            }
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(2500));
                if let Ok(v) = a2.invoke("gm_get_status", json!({})) {
                    a2.update(|st| st.status = Some(v));
                }
            });
        });
    });
    let a = app.clone();
    h.on_play(move |i| play(&a, i as usize));
    let a = app.clone();
    h.on_open_game(move |i| {
        a.update(|st| {
            st.drawer = my_games(st).get(i as usize).map(|g| s(g, "name").to_lowercase());
        });
    });
    let a = app.clone();
    h.on_close_game(move || a.update(|st| st.drawer = None));
    let a = app.clone();
    h.on_game_gm(move |on| {
        let exe = a.st.lock().unwrap().drawer.clone();
        if let Some(exe) = exe {
            crate::pages::gamemode::apply(&a, move |c| crate::pages::gamemode::set_rule(c, &exe, "off", Some(!on)));
        }
    });
    let a = app.clone();
    h.on_game_stats(move || {
        a.update(|st| {
            let game = st.drawer.as_ref().and_then(|exe| {
                st.sessions.as_deref().unwrap_or(&[]).iter().rev().find(|x| s(x, "exe").eq_ignore_ascii_case(exe)).map(|x| s(x, "game").to_string())
            });
            st.drawer = None;
            st.stats.game = game;
            st.stats.pick = None;
        });
        if let Some(ui) = a.ui.upgrade() {
            ui.global::<Api>().invoke_go("stats".into());
        }
    });
    let a = app.clone();
    h.on_scan_start(move || {
        let a2 = a.clone();
        // al momento: el panel sale ya «revisando» y la página baja hasta él (sin esperar al motor)
        a.update(|st| {
            st.scan = Some(json!({ "running": true, "steps": [] }));
            st.scan_reveal += 1;
        });
        a.call("pc_scan_start", json!({}), move |st, r| {
            match r {
                Ok(v) => {
                    st.scan = Some(v);
                    watch_scan(a2);
                }
                Err(_) => st.scan = None, // el panel «revisando» de antes no se queda colgado
            }
        });
    });
}

/// Tus juegos en el orden de Inicio: los jugados hace menos primero, luego por nombre.
fn my_games(st: &State) -> Vec<&Value> {
    let mut last: HashMap<String, f64> = HashMap::new();
    for x in st.sessions.as_deref().unwrap_or(&[]) {
        let e = last.entry(s(x, "exe").to_lowercase()).or_insert(0.0);
        *e = e.max(numz(x, "t"));
    }
    let when = |g: &Value| last.get(&s(g, "name").to_lowercase()).copied().unwrap_or(0.0);
    let mut v: Vec<&Value> = st.my_games.as_deref().unwrap_or(&[]).iter().collect();
    v.sort_by(|a, b| when(b).total_cmp(&when(a)).then_with(|| s(a, "title").to_lowercase().cmp(&s(b, "title").to_lowercase())));
    v
}

/// «Jugar»: el motor dice si ya está abierto y cómo pedírselo a su tienda; esta ventana lo abre (launch.rs).
fn play(app: &App, i: usize) {
    let exe = {
        let st = app.st.lock().unwrap();
        match my_games(&st).get(i) {
            Some(g) => s(g, "name").to_string(),
            None => return,
        }
    };
    let key = exe.to_lowercase();
    app.update(|st| {
        st.play.insert(key.clone(), (Instant::now(), "opening".into(), String::new()));
    });
    let a = app.clone();
    app.call("game_play", json!({ "exe": exe }), move |st, r| {
        let plan = match r {
            Ok(v) if b(&v, "running") => {
                st.play.insert(key, (Instant::now(), "already".into(), String::new()));
                return;
            }
            Ok(v) => v.get("plan").cloned().unwrap_or(Value::Null),
            Err(e) => {
                st.play.insert(key, (Instant::now(), "error".into(), e));
                return;
            }
        };
        if s(&plan, "kind") == "none" {
            st.play.insert(key, (Instant::now(), "error".into(), s(&plan, "why").to_string()));
            return;
        }
        std::thread::spawn(move || {
            let res = crate::launch::open(s(&plan, "kind"), s(&plan, "target"), s(&plan, "args"), s(&plan, "cwd"));
            a.update(|st| {
                let v = match res {
                    Ok(()) => (Instant::now(), "opening".to_string(), s(&plan, "via").to_string()),
                    Err(e) => (Instant::now(), "error".to_string(), e),
                };
                st.play.insert(key, v);
            });
        });
    });
}

fn play_error(why: &str, en: bool) -> String {
    match why {
        "epic_missing" => t(en, "Epic Games Launcher is needed to open it", "Hace falta Epic Games Launcher para abrirlo"),
        "riot_missing" => t(en, "Riot Client is needed to open it", "Hace falta Riot Client para abrirlo"),
        "not_found" => t(en, "Windows can't find the game. Was it uninstalled?", "Windows no encuentra el juego. ¿Se desinstaló?"),
        "no_handler" => t(en, "The store that opens this game is missing", "Falta la tienda que abre este juego"),
        "denied" => t(en, "Windows or the antivirus blocked it", "Windows o el antivirus no dejó abrirlo"),
        e => t(en, &format!("Could not open it ({e})"), &format!("No se pudo abrir ({e})")),
    }
}

/// Mientras se abre: lo que hace su tienda, y lo único que puede pedir (iniciar sesión).
fn play_hint(via: &str, en: bool) -> String {
    match via {
        "Riot Client" => t(en, "If Riot asks for your password, tick “Stay signed in”: next time it goes straight in",
            "Si Riot pide la contraseña, marca «Mantener sesión iniciada»: la próxima vez entra directo"),
        "Epic Games" => t(en, "Epic opens it without showing its window", "Epic lo abre sin enseñar su ventana"),
        "Steam" => t(en, "Steam opens it straight away", "Steam lo abre directo"),
        "Battle.net" | "Ubisoft Connect" | "Xbox" => t(en, &format!("{via} opens it straight away"), &format!("{via} lo abre directo")),
        "" => t(en, "Opening the game…", "Abriendo el juego…"),
        launcher => t(en, &format!("Press Play in {launcher}"), &format!("Pulsa Jugar en {launcher}")),
    }
}

/// Game Mode apagado para este juego (la regla «off» de rules.py: solo se miden sus FPS).
fn game_off(st: &State, exe: &str) -> bool {
    let c = crate::pages::gamemode::settings(st);
    c.get("rules").and_then(|r| r.get(exe.to_lowercase())).is_some_and(|r| b(r, "off"))
}

/// Las partidas de un juego, las más recientes primero.
fn sessions_of<'a>(st: &'a State, exe: &str) -> Vec<&'a Value> {
    st.sessions.as_deref().unwrap_or(&[]).iter().rev().filter(|x| s(x, "exe").eq_ignore_ascii_case(exe)).collect()
}

fn tone(f: i64) -> &'static str {
    match f {
        80.. => "ok",
        60.. => "ok2",
        40.. => "mid",
        _ => "bad",
    }
}

/// «7z.exe causó el 94 % de los tirones» (o solo el nombre si el motor no midió la parte).
/// Partes de Windows que no se pueden cerrar: no se les echa la culpa (no hay nada que el usuario pueda hacer).
fn system_part(name: &str) -> bool {
    let n = name.to_lowercase();
    n.starts_with("kernel") || n == "system" || n == "registry" || n == "idle" || n.starts_with("nvdisplay.container")
        || ["dwm.exe", "csrss.exe", "audiodg.exe", "svchost.exe", "fontdrvhost.exe", "lsass.exe", "wininit.exe", "services.exe",
            "smss.exe", "explorer.exe", "searchindexer.exe", "msmpeng.exe", "memcompression",
            // consolas y Python: ZDGE las usa para su trabajo (red, pruebas), así que culparlas podía señalar a ZDGE
            "powershell.exe", "pwsh.exe", "conhost.exe", "cmd.exe", "python.exe", "pythonw.exe"].contains(&n.as_str())
}

/// Nombre que la gente reconoce de los culpables más comunes (su .exe no siempre está abierto para leerlo).
fn known_name(exe: &str) -> Option<&'static str> {
    Some(match exe.to_lowercase().trim_end_matches(".exe") {
        "7z" | "7zg" | "7zfm" => "7-Zip",
        "winrar" | "rar" => "WinRAR",
        "brave" => "Brave",
        "chrome" => "Google Chrome",
        "msedge" => "Microsoft Edge",
        "msedgewebview2" => "Microsoft Edge WebView2",
        "firefox" => "Firefox",
        "opera" | "opera_gx" => "Opera",
        "discord" => "Discord",
        "spotify" => "Spotify",
        "steamwebhelper" | "steam" => "Steam",
        "epicgameslauncher" => "Epic Games Launcher",
        "obs64" | "obs32" => "OBS Studio",
        "onedrive" => "OneDrive",
        "teams" | "ms-teams" => "Microsoft Teams",
        "wallpaper32" | "wallpaper64" => "Wallpaper Engine",
        "medal" => "Medal",
        "overwolf" => "Overwolf",
        _ => return None,
    })
}

/// El primer culpable que el usuario puede cerrar: ni partes de Windows, ni ZDGE, ni el propio juego.
/// (exe, frase, porcentaje, nombre legible)
fn culprit_text(st: &State, x: &Value, en: bool) -> Option<(String, String, i64, String)> {
    let game = s(x, "exe").to_lowercase();
    let shares = arr(x, "culprit_shares");
    let (i, exe) = arr(x, "culprits").iter().filter_map(Value::as_str).enumerate().find(|(_, c)| {
        let l = c.to_lowercase();
        !system_part(c) && !l.starts_with("zdge") && l != game
    })?;
    let exe = exe.to_string();
    let c = match known_name(&exe) {
        Some(n) => n.to_string(),
        None if exe.to_lowercase().ends_with(".exe") => app_title(st, &exe),
        None => exe.clone(),
    };
    // las partidas guardadas antes solo traen el porcentaje del primero
    let share = shares.get(i).and_then(Value::as_f64).unwrap_or(if i == 0 { numz(x, "culprit_share") } else { 0.0 }).round() as i64;
    let text = if share > 0 {
        t(en, &format!("{c} caused {share} % of the stutters"), &format!("{c} causó el {share} % de los tirones"))
    } else {
        t(en, &format!("{c} lined up with the stutters"), &format!("{c} coincidió con los tirones"))
    };
    Some((exe, text, share, c))
}

fn render_games(h: &HomeData, st: &State) {
    let en = st.en;
    let null = Value::Null;
    let gs = st.status.as_ref().unwrap_or(&null);
    let playing = if b(gs, "active") { s(gs, "game").to_lowercase() } else { String::new() };
    let mut last: HashMap<String, f64> = HashMap::new();
    for x in st.sessions.as_deref().unwrap_or(&[]) {
        let e = last.entry(s(x, "exe").to_lowercase()).or_insert(0.0);
        *e = e.max(numz(x, "t"));
    }
    let mine = my_games(st);
    let tiles: Vec<GameTile> = mine
        .iter()
        .map(|g| {
            let key = s(g, "name").to_lowercase();
            let (img, has, cut) = crate::app::icon_shaped(st, s(g, "name"));
            let off = game_off(st, &key);
            let via = s(g, "via");
            // la fecha y el veredicto, de la misma partida: la última de 5 min o más (si no hay, la última a secas)
            let lastx = sessions_of(st, &key).into_iter().find(|x| numz(x, "minutes") >= 5.0);
            let shown_t = lastx.map(|x| numz(x, "t")).or_else(|| last.get(&key).copied());
            let mut sub = match shown_t {
                Some(t0) if t0 > 0.0 => {
                    // «Última: hoy 15:06» (en minúscula tras los dos puntos)
                    let w = fmt_when(t0, en).replacen("Hoy", "hoy", 1).replacen("Ayer", "ayer", 1)
                        .replacen("Today", "today", 1).replacen("Yesterday", "yesterday", 1);
                    t(en, &format!("Last: {w}"), &format!("Última: {w}"))
                }
                _ if !via.is_empty() => via.to_string(),
                _ => s(g, "store").to_string(),
            };
            let (mut state, mut button) = ("", t(en, "Play", "Jugar"));
            if !b(g, "can_play") {
                state = "off";
                sub = play_error(s(g, "why"), en);
            }
            if key == playing {
                state = "running";
                button = t(en, "Playing", "Jugando");
                sub = if off { t(en, "Only measuring its FPS", "Solo se miden sus FPS") } else { t(en, "ZDGE is boosting it", "ZDGE lo está optimizando") };
            } else if let Some((at, what, text)) = st.play.get(&key) {
                let age = at.elapsed();
                match what.as_str() {
                    "opening" if age < Duration::from_secs(45) => {
                        state = "opening";
                        button = t(en, "Opening…", "Abriendo…");
                        sub = play_hint(text, en);
                    }
                    "already" if age < Duration::from_secs(10) => sub = t(en, "It's already open", "Ya está abierto"),
                    "error" if age < Duration::from_secs(30) => {
                        state = "error";
                        button = t(en, "Retry", "Reintentar");
                        sub = play_error(text, en);
                    }
                    _ => {}
                }
            }
            let f = lastx.map(|x| fluidez(x)).unwrap_or(0);
            GameTile {
                title: s(g, "title").into(), sub: sub.into(), icon: img, has_icon: has, icon_cut: cut, glow: glow(st, s(g, "name")),
                state: state.into(), button: button.into(), gm_off: off,
                has_score: lastx.is_some(), score: f as i32, label: fluidez_label(f, en).0.into(), tone: tone(f).into(),
            }
        })
        .collect();

    // ---- la ficha abierta
    let open = st.drawer.as_ref().and_then(|exe| mine.iter().position(|g| s(g, "name").eq_ignore_ascii_case(exe)));
    h.set_drawer_open(open.is_some());
    if let (Some(i), Some(exe)) = (open, st.drawer.as_deref()) {
        let g = mine[i];
        h.set_drawer_index(i as i32);
        h.set_drawer_game(tiles[i].clone());
        let via = s(g, "via");
        let store = if via.is_empty() { s(g, "store") } else { via };
        let real = !store.is_empty() && !store.eq_ignore_ascii_case("windows");
        h.set_drawer_store(if real { t(en, &format!("Opens from {store}"), &format!("Se abre desde {store}")) } else { String::new() }.into());
        let ready = st.gm.state.is_some();
        let on = !game_off(st, exe);
        h.set_drawer_gm_ready(ready);
        h.set_drawer_gm(on);
        let global = matches!(engine_mode(st), "ready" | "active" | "starting");
        h.set_drawer_gm_text(if !global {
            t(en, "Game Mode is off for every game (switch at the top right).", "Game Mode está apagado para todos los juegos (interruptor de arriba a la derecha).")
        } else if on {
            t(en, "Clears the PC when it opens and undoes it all when it closes.", "Le despeja el PC al abrirlo y lo deshace todo al cerrarlo.")
        } else {
            t(en, "Off: this game opens without ZDGE touching anything. Its FPS are still measured.",
                "Apagado: este juego se abre sin que ZDGE toque nada. Sus FPS se siguen midiendo.")
        }.into());
        // solo partidas de 5 min o más, como en Partidas (una carga de 1 min no dice nada)
        let all: Vec<&Value> = sessions_of(st, exe).into_iter().filter(|x| numz(x, "minutes") >= 5.0).collect();
        let rows: Vec<GameSession> = all
            .iter()
            .take(4)
            .map(|x| {
                let f = fluidez(x);
                let mins = numz(x, "minutes").round() as i64;
                let (culprit, (cimg, chas)) = match culprit_text(st, x, en) {
                    Some((c, text, _, _)) => (text, icon(st, &c)),
                    None => (String::new(), (Default::default(), false)),
                };
                GameSession {
                    when: fmt_when(numz(x, "t"), en).into(),
                    meta: format!("{mins} min · {} FPS", numz(x, "avg").round() as i64).into(),
                    score: f as i32,
                    label: fluidez_label(f, en).0.into(),
                    tone: tone(f).into(),
                    culprit: culprit.into(),
                    culprit_icon: cimg,
                    has_culprit_icon: chas,
                }
            })
            .collect();
        put!(h, set_drawer_sessions, get_drawer_sessions, rows);
        let n = all.len();
        h.set_drawer_count(if n == 0 { String::new() } else {
            t(en, &format!("{n} saved"), &format!("{n} guardada{}", if n == 1 { "" } else { "s" }))
        }.into());
        // lo que pone el techo de FPS en este juego, según su última partida
        let tip = all.first().map(|x| {
            let avg = numz(x, "avg");
            if let Some(cap) = num(x, "cap").filter(|c| *c > 0.0 && (avg - c).abs() <= c * 0.08) {
                t(en, &format!("Your FPS stop at {cap:.0}: a limit in the game or the driver sets that ceiling, not your PC."),
                    &format!("Tus FPS se quedan en {cap:.0}: ese techo lo pone un límite del juego o del driver, no tu PC."))
            } else if numz(x, "cpu_pct") >= 60.0 && numz(x, "cpu_fps") > 0.0 {
                let f = numz(x, "cpu_fps").round() as i64;
                t(en, &format!("Here the processor sets the pace (about {f} FPS at most). The graphics card has room to spare."),
                    &format!("Aquí manda el procesador (unos {f} FPS como mucho). La tarjeta gráfica va sobrada."))
            } else {
                String::new()
            }
        }).unwrap_or_default();
        h.set_drawer_tip(tip.into());
    }
    put!(h, set_games, get_games, tiles);
    h.set_games_note(Default::default());
}

/// Lo que conviene hacer ahora: el culpable de la última partida con tirones, lo que se puede limpiar y revisar el PC.
fn render_todos(h: &HomeData, st: &State) {
    let en = st.en;
    let mut v: Vec<Todo> = Vec::new();
    // la partida más reciente (de 5 min o más, de los últimos 3 días) en la que un programa causó buena parte de los tirones
    let since = now() - 3.0 * 86400.0;
    if let Some(x) = st.sessions.as_deref().unwrap_or(&[]).iter().rev()
        .filter(|x| numz(x, "t") >= since && numz(x, "minutes") >= 5.0)
        .find(|x| culprit_text(st, x, en).is_some_and(|c| c.2 >= 40))
    {
        if let Some((c, text, _, name)) = culprit_text(st, x, en) {
            let (img, has) = icon(st, &c);
            let game = s(x, "game");
            v.push(Todo {
                kind: "culprit".into(),
                title: t(en, &format!("{text} in {game}"), &format!("{text} en {game}")).into(),
                text: t(en, &format!("Close {name} before playing, or let Game Mode pause it."),
                    &format!("Cierra {name} antes de jugar o deja que Game Mode lo ponga en pausa.")).into(),
                button: t(en, "See the match", "Ver la partida").into(),
                app_icon: img,
                has_app_icon: has,
            });
        }
    }
    if let Some(d) = &st.clean.data {
        let bytes: f64 = arr(d, "items").iter().filter(|i| b(i, "default")).map(|i| numz(i, "bytes")).sum();
        if bytes >= 50.0 * 1048576.0 {
            let mut names: Vec<String> = arr(d, "items").iter().filter(|i| b(i, "default")).take(3).map(|i| lt(i.get("title"), en)).filter(|n| !n.is_empty()).collect();
            names.dedup();
            v.push(Todo {
                kind: "clean".into(),
                title: t(en, &format!("{} you no longer use", fmt_bytes(bytes, en)), &format!("{} que ya no se usan", fmt_bytes(bytes, en))).into(),
                text: if names.is_empty() { t(en, "Caches and temporary files.", "Cachés y archivos temporales.") } else { format!("{}.", names.join(", ")) }.into(),
                button: t(en, "See what to clean", "Ver qué limpiar").into(),
                app_icon: Default::default(),
                has_app_icon: false,
            });
        }
    }
    v.push(Todo {
        kind: "scan".into(),
        title: t(en, "Check my PC", "Revisar mi PC").into(),
        text: t(en, "8 checks for what slows your games. A few seconds.", "8 comprobaciones de lo que frena tus juegos. Unos segundos.").into(),
        button: t(en, "Check", "Revisar").into(),
        app_icon: Default::default(),
        has_app_icon: false,
    });
    put!(h, set_todos, get_todos, v);
}

/// Mientras la revisión corre, su estado cada 250 ms (como ScanCard).
fn watch_scan(app: App) {
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(250));
        match app.invoke("pc_scan_status", json!({})) {
            Ok(v) => {
                let running = b(&v, "running");
                app.update(|st| st.scan = Some(v));
                if !running {
                    return;
                }
            }
            Err(_) => return,
        }
    });
}



pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    let h = ui.global::<HomeData>();
    let mode = engine_mode(st);
    let null = Value::Null;
    let gs = st.status.as_ref().unwrap_or(&null);
    let game_name = s(gs, "game_name");

    // ---- Game Mode
    let (title, lead) = match mode {
        "loading" => (t(en, "Connecting…", "Conectando…"), String::new()),
        "setup" => (
            t(en, "Activate Game Mode", "Activa Game Mode"),
            t(en, "One click and every game you open gets more FPS, on its own.", "Un clic y cada juego que abras irá con más FPS, solo."),
        ),
        "off" => (
            t(en, "Game Mode is off", "Game Mode apagado"),
            t(en, "Your games run without ZDGE. Turn it back on whenever you want: one click.",
                "Tus juegos van sin ZDGE. Vuelve a encenderlo cuando quieras: un clic."),
        ),
        "starting" => (t(en, "Turning Game Mode on", "Encendiendo Game Mode"), t(en, "A few seconds and it is ready.", "Unos segundos y estará listo.")),
        "stopped" => (
            t(en, "Engine stopped", "Motor parado"),
            t(en, "Start it again with one click.", "Vuelve a arrancarlo con un clic."),
        ),
        "ready" => (
            t(en, "Armed. Open a game.", "Listo. Abre un juego."),
            t(en, "Open any game: ZDGE kicks in on its own and you'll see every move here.", "Abre cualquier juego: ZDGE se activa solo y aquí verás cada paso."),
        ),
        _ => (
            if game_name.is_empty() { t(en, "Boosting", "Optimizando") } else { format!("{} {game_name}", t(en, "Boosting", "Optimizando")) },
            t(en, "Your game gets the fast cores. Everything else waits.", "Tu juego tiene los núcleos rápidos. Todo lo demás espera."),
        ),
    };
    let (badge_kind, badge) = match mode {
        "loading" => ("dim", t(en, "Connecting", "Conectando")),
        "setup" => ("heat", t(en, "Not active", "Sin activar")),
        "off" => ("dim", t(en, "Off", "Apagado")),
        "starting" => ("volt", t(en, "Turning on", "Encendiendo")),
        "stopped" => ("heat", t(en, "Stopped", "Parado")),
        "ready" => ("volt", t(en, "Armed", "Activo")),
        _ => (
            "volt",
            match s(gs, "phase") {
                "m" => t(en, "In match", "En partida"),
                "l" => t(en, "In the lobby", "En el lobby"),
                "c" => t(en, "Loading", "Cargando"),
                "f" => t(en, "Minimized", "Minimizado"),
                _ => t(en, "Playing", "Jugando"),
            },
        ),
    };
    h.set_hero_title(title.to_uppercase().into());
    h.set_hero_lead(lead.into());
    h.set_badge_text(badge.to_uppercase().into());
    h.set_badge_kind(badge_kind.into());
    let mut chips: Vec<SharedString> = Vec::new();
    if mode == "active" {
        let n = |k| numz(gs, k) as i64;
        chips.push(t(en, &format!("{} processes set aside", n("processes")), &format!("{} procesos apartados", n("processes"))).to_uppercase().into());
        if n("frozen") > 0 {
            chips.push(t(en, &format!("{} paused", n("frozen")), &format!("{} en pausa", n("frozen"))).to_uppercase().into());
        }
        if arr(gs, "applied").iter().any(|x| x == "services") {
            chips.push(t(en, "services paused", "servicios en pausa").to_uppercase().into());
        }
    }
    put!(h, set_chips, get_chips, chips);
    h.set_busy(st.home_busy);
    h.set_note(st.home_note.clone().into());
    h.set_show_outdated(mode == "active" && b(gs, "running") && b(gs, "outdated"));
    render_games(&h, st);
    render_todos(&h, st);

    // ---- última partida (de 5 min o más) y la tendencia del mismo juego
    let sessions: &[Value] = st.sessions.as_deref().unwrap_or(&[]);
    let long: Vec<&Value> = sessions.iter().filter(|x| numz(x, "minutes") >= 5.0).collect();
    if let Some(last) = long.last() {
        let game = s(last, "game");
        h.set_has_last(true);
        h.set_last_game(game.into());
        h.set_last_when(format!("{} · {} min", fmt_date_time(numz(last, "t"), en), numz(last, "minutes").round() as i64).into());
        let f = fluidez(last);
        h.set_last_score(f.to_string().into());
        h.set_last_score_label(fluidez_label(f, en).0.into());
        let opt = |k: &str| num(last, k).filter(|v| *v != 0.0).map(|v| format!("{}", v.round() as i64)).unwrap_or("–".into());
        h.set_last_avg(opt("avg").into());
        h.set_last_p1(opt("p1").into());
        let stut = num(last, "stutter").unwrap_or(f64::NAN);
        h.set_last_stutter(fmt_num(stut, 1, en).into());
        h.set_stutter_warn(stut > 15.0);
        // solo el mismo juego: mezclar juegos dibuja subidas y bajadas que no significan nada
        let trend: Vec<f64> = long.iter().filter(|x| s(x, "game") == game).map(|x| numz(x, "avg")).collect();
        let trend = &trend[trend.len().saturating_sub(12)..];
        let (line, area) = spark(trend, None, 48.0);
        h.set_trend_n(trend.len() as i32);
        h.set_trend_line(line.into());
        h.set_trend_area(area.into());
        let (img, has) = icon(st, s(last, "exe"));
        h.set_last_icon(img);
        h.set_has_icon(has);
    } else {
        h.set_has_last(false);
    }

    // ---- ZDGE trabajando / lo que hizo (effort.jsx ActivityPanel)
    let a = st.activity.as_ref();
    let active = a.is_some_and(|a| b(a, "active"));
    h.set_act_show(a.is_some_and(|a| active || !arr(a, "items").is_empty()));
    if let Some(a) = a {
        let tnow = now();
        let game = s(a, "game");
        h.set_act_active(active);
        h.set_act_title(if active {
            t(en, &format!("ZDGE is working for {game}"), &format!("ZDGE está trabajando para {game}"))
        } else {
            let g = if game.is_empty() { String::new() } else { format!(" ({game})") };
            t(en, &format!("This is what ZDGE did in your last match{g}"), &format!("Esto hizo ZDGE en tu última partida{g}"))
        }.into());
        let minutes = num(a, "since").map(|x| ((tnow - x) / 60.0).round().max(0.0) as i64).unwrap_or(0);
        h.set_act_minutes(t(en, &format!("{minutes} min of play"), &format!("{minutes} min de partida")).into());
        let (done, total, stopped) = (numz(a, "svc_done"), numz(a, "svc_total"), numz(a, "svc_stopped"));
        let wait_until = numz(a, "svc_wait_until");
        let waiting = active && done == 0.0 && wait_until > tnow;
        let svc_running = active && total > 0.0 && done < total && !waiting;
        let legacy_svc = b(a, "svc_legacy");
        let apps = numz(a, "apps");
        let frozen = numz(a, "frozen") as i64;
        let wait_s = (wait_until - tnow).ceil() as i64;
        let cur = lt(a.get("svc_current"), en);
        let cur = if cur.is_empty() { "…".to_string() } else { cur };
        let steps = vec![
            Step {
                icon: "cpu".into(),
                title: t(en, "Background processes kept away from the game", "Procesos de fondo apartados del juego").into(),
                value: format!("{}", apps as i64).into(),
                sub: {
                    // un navegador son decenas de procesos: el número de apps distintas dice lo que el usuario reconoce
                    let names = numz(a, "app_names") as i64;
                    let of = if names > 0 { t(en, &format!("from {names} apps"), &format!("de {names} apps")) } else { String::new() };
                    let rest = if frozen > 0 { t(en, &format!("{frozen} paused"), &format!("{frozen} en pausa")) } else { t(en, "to the efficiency cores", "a los núcleos de ahorro") };
                    if of.is_empty() { rest } else { format!("{of} · {rest}") }
                }.into(),
                bar: if apps > 0.0 { 1.0 } else { 0.0 },
                pulse: false,
            },
            Step {
                icon: "pause".into(),
                title: t(en, "Services paused", "Servicios en pausa").into(),
                value: if total > 0.0 { format!("{}", stopped as i64) } else if legacy_svc { t(en, "Yes", "Sí") } else { "–".into() }.into(),
                sub: if waiting {
                    t(en, &format!("They start in {wait_s} s (waiting for the anti-cheat)"), &format!("Empiezan en {wait_s} s (espera al anticheat)"))
                } else if svc_running {
                    t(en, &format!("Pausing {cur} ({}/{})", done as i64, total as i64), &format!("Pausando {cur} ({}/{})", done as i64, total as i64))
                } else if total > 0.0 {
                    t(en, &format!("{} of {} checked", done as i64, total as i64), &format!("{} revisados de {}", done as i64, total as i64))
                } else if legacy_svc {
                    t(en, "They come back when you close the game", "Vuelven al cerrar el juego")
                } else if active {
                    t(en, "None yet", "Aún ninguno")
                } else {
                    t(en, "None in this match", "Ninguno en esta partida")
                }.into(),
                bar: if legacy_svc { 1.0 } else if total > 0.0 { (done / total).min(1.0) as f32 } else { 0.0 },
                pulse: waiting,
            },
            Step {
                icon: if active { "timer" } else { "snowflake" }.into(),
                title: if active { t(en, "Measuring your FPS", "Midiendo tus FPS") } else { t(en, "When the game closes", "Al cerrar el juego") }.into(),
                value: if active { t(en, "In progress", "En curso") } else { t(en, "Restored", "Restaurado") }.into(),
                sub: if active { t(en, "The result comes when you close the game", "El resultado sale al cerrar el juego") } else { t(en, "Everything went back to how it was", "Todo volvió a como estaba") }.into(),
                bar: if active { 0.0 } else { 1.0 },
                pulse: active,
            },
        ];
        put!(h, set_act_steps, get_act_steps, steps);
        h.set_act_legacy(b(a, "legacy"));
        // los últimos pasos, sin lista con scroll propio dentro de la página (se quedaba con la rueda del ratón y no
        // dejaba bajar al final de Inicio); el resto, en «Historial completo»
        let items: Vec<FeedItem> = arr(a, "items")
            .iter()
            .take(if active { FEED_ROWS } else { 4 })
            .map(|it| FeedItem { text: lt(it.get("text"), en).into(), time: fmt_time(numz(it, "t"), en, true).into(), tone: s(it, "tone").into() })
            .collect();
        put!(h, set_act_items, get_act_items, items);
    }

    // ---- revisar mi PC (effort.jsx ScanCard); durante la partida no se ofrece
    h.set_scan_reveal(st.scan_reveal);
    h.set_scan_show(!active && st.scan.is_some()); // el panel sale al pulsar «Revisar mi PC» (y si ya está en marcha)
    let sc = st.scan.as_ref();
    h.set_scan_started(sc.is_some());
    let running = sc.is_some_and(|x| b(x, "running"));
    h.set_scan_running(running);
    // las 8 comprobaciones están desde el principio y se marcan en su sitio: nada cambia de tamaño
    const KEYS: [&str; 8] = ["pc", "apps", "cores", "services", "ram", "clean", "games", "service"];
    let title = |k: &str| match k {
        "pc" => t(en, "YOUR PC", "TU PC"),
        "apps" => t(en, "BACKGROUND APPS", "APPS DE FONDO"),
        "cores" => t(en, "PROCESSOR", "PROCESADOR"),
        "services" => t(en, "WINDOWS SERVICES", "SERVICIOS DE WINDOWS"),
        "ram" => t(en, "MEMORY", "MEMORIA"),
        "clean" => t(en, "CLEANUP", "LIMPIEZA"),
        "games" => t(en, "YOUR FPS", "TUS FPS"),
        _ => "GAME MODE".to_string(),
    };
    match sc {
        None => {
            h.set_scan_title(t(en, "Check my PC", "Revisar mi PC").into());
            h.set_scan_sub(t(en, "8 checks in a few seconds: what slows your games.", "8 comprobaciones en segundos: qué frena a tus juegos.").into());
            h.set_scan_button(t(en, "Check now", "Revisar ahora").into());
            h.set_scan_pct(0.0);
            set_scan_rows(&h, Vec::new());
        }
        Some(x) => {
            let steps = arr(x, "steps");
            let warns = steps.iter().filter(|y| s(y, "tone") == "warn").count();
            let pct = ((steps.len() as f64 + if running { 0.5 } else { 0.0 }) / KEYS.len() as f64 * 100.0).round().min(100.0);
            h.set_scan_title(if running {
                t(en, "Checking your PC…", "Revisando tu PC…")
            } else if warns > 0 {
                t(en, &format!("{warns} {} to improve", if warns == 1 { "thing" } else { "things" }),
                    &format!("{warns} cosa{} que mejorar", if warns > 1 { "s" } else { "" }))
            } else {
                t(en, "Your PC is ready to play", "Tu PC está listo para jugar")
            }.into());
            h.set_scan_sub(if running {
                t(en, &format!("{} of 8 checks", steps.len()), &format!("{} de 8 comprobaciones", steps.len()))
            } else {
                t(en, "Done. Run it again whenever you want.", "Hecho. Repítela cuando quieras.")
            }.into());
            h.set_scan_button(if running { format!("{pct} %") } else { t(en, "Check again", "Revisar otra vez") }.into());
            h.set_scan_pct((pct / 100.0) as f32);
            let rows: Vec<ScanStep> = KEYS
                .iter()
                .enumerate()
                .map(|(i, k)| match steps.iter().find(|y| s(y, "key") == *k) {
                    Some(y) => ScanStep {
                        title: title(k).into(),
                        text: lt(y.get("text"), en).into(),
                        tone: s(y, "tone").into(),
                        clean: s(y, "action") == "clean",
                        state: "done".into(),
                    },
                    None => ScanStep {
                        title: title(k).into(),
                        text: Default::default(),
                        tone: Default::default(),
                        clean: false,
                        state: if running && i == steps.len() { "run" } else { "wait" }.into(),
                    },
                })
                .collect();
            set_scan_rows(&h, rows);
        }
    }


}

thread_local! {
    static SCAN_ROWS: std::rc::Rc<slint::VecModel<ScanStep>> = std::rc::Rc::new(slint::VecModel::default());
}

/// Cambia solo las filas que cambian (el mismo modelo siempre): sin recrear la lista, las animaciones no se reinician
/// y nada parpadea en cada consulta.
fn set_scan_rows(h: &HomeData, rows: Vec<ScanStep>) {
    use slint::Model;
    SCAN_ROWS.with(|m| {
        if m.row_count() != rows.len() {
            m.set_vec(rows);
        } else {
            for (i, r) in rows.into_iter().enumerate() {
                if m.row_data(i).as_ref() != Some(&r) {
                    m.set_row_data(i, r);
                }
            }
        }
        h.set_scan_steps(slint::ModelRc::from(m.clone()));
    });
}
