//! Inicio (home.jsx, gains.jsx, effort.jsx): Game Mode, la última partida, tu evolución, lo que ZDGE está haciendo,
//! la revisión del PC y el PC en directo.
use std::collections::HashMap;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use slint::{ComponentHandle, SharedString};

use super::model;
use crate::app::{icon, App, State};
use crate::fmt::{arr, b, fluidez, fluidez_label, fmt_date, fmt_date_time, fmt_num, fmt_time, lt, now, num, numz, s, spark, t};
use crate::{AppWindow, FeedItem, GameTile, HomeData, ScanStep, Step, Tile};

/// home.jsx engineMode(): sin registrar, apagado en el Administrador de tareas, arrancando, listo o jugando.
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
    app.call("pc_scan_status", json!({}), |st, r| {
        if let Ok(v) = r {
            if !arr(&v, "steps").is_empty() {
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
            let exes: Vec<(String, String)> = list.iter().map(|x| (s(x, "exe").to_string(), String::new())).collect();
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
        a.update(|st| {
            st.home_busy = true;
            st.home_note.clear();
        });
        let a2 = a.clone();
        a.call(&cmd.clone(), json!({}), move |st, r| {
            st.home_busy = false;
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
    h.on_scan_start(move || {
        let a2 = a.clone();
        a.call("pc_scan_start", json!({}), move |st, r| {
            if let Ok(v) = r {
                st.scan = Some(v);
                watch_scan(a2);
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
        "Riot Client" => t(en, "If Riot asks for your password, tick «Stay signed in»: next time it goes straight in",
            "Si Riot pide la contraseña, marca «Mantener sesión iniciada»: la próxima vez entra directo"),
        "Epic Games" => t(en, "Epic opens it without showing its window", "Epic lo abre sin enseñar su ventana"),
        "Steam" => t(en, "Steam opens it straight away", "Steam lo abre directo"),
        "Battle.net" | "Ubisoft Connect" | "Xbox" => t(en, &format!("{via} opens it straight away"), &format!("{via} lo abre directo")),
        "" => t(en, "Opening the game…", "Abriendo el juego…"),
        launcher => t(en, &format!("Press Play in {launcher}"), &format!("Pulsa Jugar en {launcher}")),
    }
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
    let tiles: Vec<GameTile> = my_games(st)
        .into_iter()
        .map(|g| {
            let key = s(g, "name").to_lowercase();
            let (img, has) = icon(st, s(g, "name"));
            let via = s(g, "via");
            let mut sub = match (via.is_empty(), last.get(&key)) {
                (_, Some(&t0)) if t0 > 0.0 => {
                    let d = fmt_date(t0, en);
                    if via.is_empty() { t(en, &format!("Played {d}"), &format!("Jugado el {d}")) } else { format!("{via} · {d}") }
                }
                (false, _) => via.to_string(),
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
                sub = t(en, "ZDGE is boosting it", "ZDGE lo está optimizando");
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
            GameTile { title: s(g, "title").into(), sub: sub.into(), icon: img, has_icon: has, state: state.into(), button: button.into() }
        })
        .collect();
    h.set_games(model(tiles));
    h.set_games_note(t(en, "They open straight from their store, with Game Mode ready", "Se abren directo desde su tienda, con Game Mode listo").into());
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
            t(en, "You turned it off in Task Manager. To turn it back on: Startup apps › ZDGE › Enable.",
                "Lo apagaste en el Administrador de tareas. Para encenderlo: Aplicaciones de arranque › ZDGE › Habilitar."),
        ),
        "starting" => (t(en, "Starting engine", "Arrancando motor"), t(en, "A few seconds and it is ready.", "Unos segundos y estará listo.")),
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
        "starting" => ("dim", t(en, "Starting", "Arrancando")),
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
    h.set_chips(model(chips));
    h.set_busy(st.home_busy);
    h.set_note(st.home_note.clone().into());
    h.set_show_outdated(mode == "active" && b(gs, "running") && b(gs, "outdated"));
    render_games(&h, st);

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
            t(en, &format!("This is what ZDGE did in your last session{g}"), &format!("Esto hizo ZDGE en tu última partida{g}"))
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
                    t(en, "None in this session", "Ninguno en esta partida")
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
        h.set_act_steps(model(steps));
        h.set_act_legacy(b(a, "legacy"));
        let items: Vec<FeedItem> = arr(a, "items")
            .iter()
            .map(|it| FeedItem { text: lt(it.get("text"), en).into(), time: fmt_time(numz(it, "t"), en, true).into(), tone: s(it, "tone").into() })
            .collect();
        h.set_act_items(model(items));
    }

    // ---- revisar mi PC (effort.jsx ScanCard); durante la partida no se ofrece
    h.set_scan_show(!active);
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

    h.set_tiles(model(live_tiles(st)));
}

/// Las cinco fichas del PC en directo («Tu PC ahora» de Inicio).
pub fn live_tiles(st: &State) -> Vec<Tile> {
    let en = st.en;
    let now = st.live.back();
    let series = |f: &dyn Fn(&Value) -> f64| st.live.iter().map(f).collect::<Vec<f64>>();
    let g = |k: &str| now.and_then(|n| num(n, k));
    let pct = |v: &Value| (numz(v, "mem_used") / num(v, "mem_total").unwrap_or(1.0) * 100.0).round();
    let val = |v: Option<f64>| v.map(|x| format!("{}", x.round() as i64)).unwrap_or("–".into());
    let mk = |icon: &str, label: String, value: String, unit: &str, hint: String, values: Vec<f64>, max: Option<f64>, amber: bool| {
        let (line, area) = spark(&values, max, 36.0);
        Tile { icon: icon.into(), label: label.into(), value: value.into(), unit: unit.into(), hint: hint.into(), line: line.into(), area: area.into(), amber }
    };
    let txt = |k: &str| now.map(|n| s(n, k)).filter(|x| !x.is_empty()).map(String::from);
    let gpu_temp = g("gpu_temp");
    let hot = gpu_temp.unwrap_or(0.0) >= 80.0;
    vec![
        mk("cpu", t(en, "Processor", "Procesador"), val(g("cpu")), "%",
           txt("cpu_name").unwrap_or(t(en, "Load across all cores", "Carga de todos los núcleos")),
           series(&|v| numz(v, "cpu")), Some(100.0), false),
        mk("gpu", t(en, "Graphics", "Gráfica"), val(g("gpu")), "%",
           txt("gpu_name").unwrap_or(t(en, "No graphics data", "Sin datos de la gráfica")),
           series(&|v| numz(v, "gpu")), Some(100.0), false),
        mk("memory", "RAM".into(), now.map(|n| format!("{}", pct(n) as i64)).unwrap_or("–".into()), "%",
           now.map(|n| {
               let (u, tt) = (numz(n, "mem_used") / 1073741824.0, numz(n, "mem_total") / 1073741824.0);
               t(en, &format!("{} of {} GB", fmt_num(u, 1, en), fmt_num(tt, 1, en)), &format!("{} de {} GB", fmt_num(u, 1, en), fmt_num(tt, 1, en)))
           }).unwrap_or_default(),
           series(&pct), Some(100.0), false),
        mk("wifi", "Ping".into(), val(g("ping")), "ms",
           txt("ping_host").map(|h| t(en, &format!("to {h}"), &format!("a {h}"))).unwrap_or_default(),
           series(&|v| numz(v, "ping")), None, false),
        mk("activity", t(en, "GPU temp.", "Temp. gráfica"), val(gpu_temp), "°C",
           if hot { t(en, "Hot", "Caliente") } else { t(en, "Normal", "Normal") },
           series(&|v| numz(v, "gpu_temp")), Some(100.0), hot),
    ]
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
