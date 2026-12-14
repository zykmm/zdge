//! Sesiones (stats.jsx): cómo van tus juegos, partida a partida, explicado sin jerga.
use std::collections::{HashMap, HashSet};

use serde_json::{json, Value};
use slint::ComponentHandle;

use crate::app::{icon, App, State};
use crate::charts::{bar_chart, line_chart, Bar, Point, Series, AMBER, ASH, DIM, PAPER};
use crate::fmt::{arr, fluidez, fluidez_label, fmt_date, fmt_date_time, fmt_num, fmt_time, nice_domain, num, numz, s, spark, t, wavg};
use crate::{AppWindow, Culprit, GameCardData, KpiData, NoteLine, Reason, SessionRow, StatsData, Trend};

const TREND_MIN: usize = 4; // con menos partidas, «mejor/peor que antes» es casualidad
const STUTTER_OK: f64 = 15.0; // tirones/min a partir de los que se nota
const MIN_MINUTES: f64 = 5.0; // partidas más cortas son ruido (cargas, pruebas)

// tamaño aproximado del área de cada gráfica con la ventana a su tamaño normal (para etiquetas y discontinuas)
const WIDE: f64 = 980.0;

#[derive(Default)]
pub struct StatsState {
    pub game: Option<String>, // None: todos los juegos
    pub pick: Option<f64>,    // partida elegida (su `t`) para verla segundo a segundo
    pub timelines: HashMap<String, Option<Value>>, // csv -> zdge_timeline (None: cargando)
}

pub fn enter(app: &App) {
    crate::pages::home::load_sessions(app);
}

pub fn bind(ui: &AppWindow, app: &App) {
    let d = ui.global::<StatsData>();
    let a = app.clone();
    d.on_pick_tab(move |i| {
        a.update(|st| {
            let games = games(&valid(st));
            st.stats.game = Some(games.get(i as usize).cloned().unwrap_or_else(|| "all".into()));
            st.stats.pick = None;
        });
        need(&a);
    });
    let a = app.clone();
    d.on_pick_session(move |i| {
        a.update(|st| {
            let v = valid(st);
            let sel = selected(st, &v);
            let rows: Vec<&Value> = v.into_iter().filter(|x| sel == "all" || s(x, "game") == sel).collect();
            st.stats.pick = rows.iter().rev().nth(i as usize).map(|x| numz(x, "t"));
        });
        need(&a);
    });
}

/// Pide al motor el detalle segundo a segundo que hace falta: la partida que se ve y la última (para «por qué»).
pub fn need(app: &App) {
    let csvs: Vec<String> = {
        let mut st = app.st.lock().unwrap();
        let v = valid(&st);
        let sel = selected(&st, &v);
        let rows: Vec<&Value> = v.iter().copied().filter(|x| sel == "all" || s(x, "game") == sel).collect();
        let shown = st.stats.pick.and_then(|p| rows.iter().find(|x| numz(x, "t") == p).copied()).or(rows.last().copied());
        let want: Vec<String> = [shown, rows.last().copied()]
            .into_iter()
            .flatten()
            .map(|x| s(x, "csv").to_string())
            .filter(|c| !c.is_empty())
            .collect::<HashSet<_>>()
            .into_iter()
            .collect();
        let fresh: Vec<String> = want.into_iter().filter(|c| !st.stats.timelines.contains_key(c)).collect();
        for c in &fresh {
            st.stats.timelines.insert(c.clone(), None);
        }
        fresh
    };
    for csv in csvs {
        let c = csv.clone();
        app.call("zdge_timeline", json!({ "csv": csv }), move |st, r| {
            st.stats.timelines.insert(c, Some(r.unwrap_or_else(|_| json!({ "points": [] }))));
        });
    }
}

fn valid(st: &State) -> Vec<&Value> {
    st.sessions.as_deref().unwrap_or(&[]).iter().filter(|x| numz(x, "minutes") >= MIN_MINUTES).collect()
}

/// Juegos por minutos jugados, de más a menos.
fn games(valid: &[&Value]) -> Vec<String> {
    let mut m: Vec<(String, f64)> = Vec::new();
    for x in valid {
        match m.iter_mut().find(|(g, _)| g == s(x, "game")) {
            Some(e) => e.1 = e.1.max(numz(x, "t")),
            None => m.push((s(x, "game").to_string(), numz(x, "t"))),
        }
    }
    // el jugado hace menos, primero: el mismo orden que en Inicio
    m.sort_by(|a, b| b.1.total_cmp(&a.1));
    m.into_iter().map(|(g, _)| g).collect()
}

/// Se abre con todos los juegos: abrir en el de la última partida dejaba ver una sola partida y parecía que las
/// demás se habían perdido. Una tarjeta de juego filtra.
fn selected(st: &State, _valid: &[&Value]) -> String {
    st.stats.game.clone().unwrap_or_else(|| "all".into())
}

/// stats.jsx Trend: tus partidas recientes frente a las anteriores. points: diferencia en puntos en vez de %.
fn trend(rows: &[&Value], f: &dyn Fn(&Value) -> f64, higher_better: bool, points: bool, en: bool) -> Trend {
    let plain = |text: String| Trend { text: text.into(), sub: "".into(), good: true, arrow: "".into(), plain: true };
    if rows.len() < TREND_MIN {
        let need = TREND_MIN - rows.len();
        return plain(t(en, &format!("Play {need} more {} to compare", if need == 1 { "match" } else { "matches" }),
            &format!("Juega {need} partida{} más para comparar", if need == 1 { "" } else { "s" })));
    }
    let half = rows.len() / 2;
    let before = wavg(&rows[..half], f);
    let now = wavg(&rows[half..], f);
    if before == 0.0 {
        return plain(String::new());
    }
    let diff = now - before;
    let pct = (diff / before * 100.0).round();
    let size = if points { diff.abs().round() } else { pct.abs() };
    if size < if points { 2.0 } else { 3.0 } {
        return plain(t(en, "Same as before", "Igual que antes"));
    }
    let good = if higher_better { diff > 0.0 } else { diff < 0.0 };
    let how = !points && size >= 50.0;
    let text = match (good, how) {
        (true, true) => t(en, "Much better than before", "Mucho mejor que antes"),
        (true, false) => t(en, "Better than before", "Mejor que antes"),
        (false, true) => t(en, "Much worse than before", "Mucho peor que antes"),
        (false, false) => t(en, "Worse than before", "Peor que antes"),
    };
    let sign = if diff > 0.0 { "+" } else { "−" };
    let sub = if points {
        t(en, &format!("{sign}{size} points"), &format!("{sign}{size} puntos"))
    } else {
        t(en, &format!("{size}%"), &format!("{size} %"))
    };
    Trend { text: text.into(), sub: sub.into(), good, arrow: if diff > 0.0 { "up" } else { "down" }.into(), plain: false }
}

fn sessions_word(n: usize, en: bool) -> String {
    t(en, &format!("{n} {}", if n == 1 { "match" } else { "matches" }), &format!("{n} partida{}", if n == 1 { "" } else { "s" }))
}

pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<StatsData>();
    if !st.sessions_err.is_empty() && st.sessions.is_none() {
        d.set_state("error".into());
        d.set_error(t(en, &format!("Could not read your matches: {}", st.sessions_err), &format!("No se pudieron leer las partidas: {}", st.sessions_err)).into());
        return;
    }
    if st.sessions.is_none() {
        d.set_state("loading".into());
        return;
    }
    let valid = valid(st);
    if valid.is_empty() {
        d.set_state("empty".into());
        return;
    }
    d.set_state("ok".into());
    let games = games(&valid);
    let sel = selected(st, &valid);
    let picked: Vec<&Value> = valid.iter().copied().filter(|x| sel == "all" || s(x, "game") == sel).collect();
    // las partidas «solo medidas» del modo comparación no cuentan para tendencias ni para «por qué fue peor»
    let rows: Vec<&Value> = picked.iter().copied().filter(|x| s(x, "ab") != "off").collect();
    let rows = if rows.is_empty() { picked.clone() } else { rows };
    let one = sel != "all";
    let fl = |x: &Value| fluidez(x) as f64;

    // ---- una tarjeta por juego
    let cards: Vec<GameCardData> = games
        .iter()
        .map(|g| {
            let r: Vec<&Value> = valid.iter().copied().filter(|x| s(x, "game") == g).collect();
            let f = wavg(&r, fl).round() as i64;
            let (label, amber) = fluidez_label(f, en);
            let spark_vals: Vec<f64> = r[r.len().saturating_sub(15)..].iter().map(|x| numz(x, "avg")).collect();
            let (line, area) = spark(&spark_vals, None, 44.0);
            let hours = fmt_num(r.iter().map(|x| numz(x, "minutes")).sum::<f64>() / 60.0, 1, en);
            let (img, has) = icon(st, s(r[0], "exe"));
            let name = shown_name(st, &valid, g);
            GameCardData {
                name: name.into(),
                icon: img,
                has_icon: has,
                flu: f as i32,
                flu_label: label.into(),
                flu_amber: amber,
                avg: format!("{}", wavg(&r, |x| numz(x, "avg")).round() as i64).into(),
                p1: {
                    let p = wavg(&r, |x| numz(x, "p1")).round() as i64;
                    t(en, &format!("{p} FPS in the worst moments"), &format!("{p} FPS en los peores momentos"))
                }
                .into(),
                line: line.into(),
                area: area.into(),
                // la nota es la media de todas sus partidas (en Inicio, la de la última): se dice
                foot: format!("{} {} · {hours} h", t(en, "Average of", "Media de"), sessions_word(r.len(), en)).into(),
                trend: trend(&r, &fl, true, true, en),
                show_trend: r.len() >= TREND_MIN,
                selected: sel == *g,
            }
        })
        .collect();
    put!(d, set_games, get_games, cards);
    let mut tabs: Vec<slint::SharedString> = games.iter().map(|g| shown_name(st, &valid, g).into()).collect();
    tabs.push(t(en, "All", "Todos").into());
    put!(d, set_tabs, get_tabs, tabs);
    d.set_tab(if one { games.iter().position(|g| *g == sel).unwrap_or(games.len()) } else { games.len() } as i32);
    d.set_sel_title(if one { sel.clone() } else { t(en, "All games", "Todos los juegos") }.into());

    // ---- cifras
    let hours = rows.iter().map(|x| numz(x, "minutes")).sum::<f64>() / 60.0;
    let flu = wavg(&rows, fl).round() as i64;
    // FPS y tirones dependen del juego: en «Todos» con varios juegos, «mejor/peor que antes» compararía un juego con
    // otro (jugar a uno ligero después de uno pesado no es que el PC vaya mejor). Ahí solo el índice de fluidez, que
    // sí sirve entre juegos; las demás tendencias, juego a juego.
    let mixed = !one && rows.iter().any(|x| s(x, "game") != s(rows[0], "game"));
    let per_game = |tr: Trend| if mixed {
        Trend { text: t(en, "Pick a game to compare", "Elige un juego para comparar").into(), sub: "".into(), good: true,
                arrow: "".into(), plain: true }
    } else {
        tr
    };
    let kpis = vec![
        KpiData {
            label: t(en, "Smoothness index", "Índice de fluidez").into(),
            value: flu.to_string().into(),
            unit: "/ 100".into(),
            hint: fluidez_label(flu, en).0.into(),
            trend: trend(&rows, &fl, true, true, en),
        },
        KpiData {
            label: t(en, "Average FPS", "FPS de media").into(),
            value: format!("{}", wavg(&rows, |x| numz(x, "avg")).round() as i64).into(),
            unit: "FPS".into(),
            hint: "".into(),
            trend: per_game(trend(&rows, &|x| numz(x, "avg"), true, false, en)),
        },
        KpiData {
            // corto: en dos líneas bajaba su número por debajo del de las otras tres tarjetas
            label: t(en, "Worst moments", "Peores momentos").into(),
            value: format!("{}", wavg(&rows, |x| numz(x, "p1")).round() as i64).into(),
            unit: "FPS".into(),
            hint: t(en, "The closer to the average, the smoother.", "Cuanto más cerca de la media, más suave.").into(),
            trend: per_game(trend(&rows, &|x| numz(x, "p1"), true, false, en)),
        },
        KpiData {
            label: t(en, "Stutters per minute", "Tirones por minuto").into(),
            value: fmt_num(wavg(&rows, |x| numz(x, "stutter")), 1, en).into(),
            unit: "".into(),
            hint: {
                let h = fmt_num(hours, if hours >= 10.0 { 0 } else { 1 }, en);
                t(en, &format!("Lower is better · {}, {h} h", sessions_word(rows.len(), en)),
                    &format!("Menos es mejor · {}, {h} h", sessions_word(rows.len(), en)))
            }
            .into(),
            trend: per_game(trend(&rows, &|x| numz(x, "stutter"), false, false, en)),
        },
    ];
    put!(d, set_kpis, get_kpis, kpis);
    compare(&d, &picked, one, en);

    // ---- por qué tu última partida fue peor (solo con un juego elegido)
    let why = if one { why_worse(st, &rows) } else { None };
    d.set_why_show(why.is_some());
    if let Some((lead, reasons)) = why {
        d.set_why_lead(lead.into());
        put!(d, set_why, get_why, reasons);
    }

    // ---- la partida segundo a segundo
    let shown = st.stats.pick.and_then(|p| rows.iter().find(|x| numz(x, "t") == p).copied()).or(rows.last().copied());
    timeline(&d, st, shown);

    // ---- gráficas
    let last = &rows[rows.len().saturating_sub(30)..];
    let mut per_day: HashMap<String, usize> = HashMap::new();
    for x in last {
        *per_day.entry(fmt_date(numz(x, "t"), en)).or_default() += 1;
    }
    let label = |x: &Value| {
        let day = fmt_date(numz(x, "t"), en);
        if per_day.get(&day).copied().unwrap_or(0) > 1 { format!("{day} {}", fmt_time(numz(x, "t"), en, false)) } else { day }
    };
    d.set_one(one);
    if one {
        let pts: Vec<Point> = last
            .iter()
            .map(|x| Point {
                label: label(x),
                sub: format!("{} · {} {}", fmt_date_time(numz(x, "t"), en), t(en, "smoothness", "fluidez"), fluidez(x)),
                values: vec![num(x, "avg"), num(x, "p1")],
            })
            .collect();
        let series = [
            Series { name: t(en, "Average", "Media"), tone: PAPER, area: true, dashed: false, thin: false },
            Series { name: t(en, "Worst moments", "Peores momentos"), tone: ASH, area: false, dashed: true, thin: false },
        ];
        d.set_fps_chart(line_chart(&pts, &series, None, false, &[], "FPS", en, WIDE, 240.0));
    } else {
        let bars: Vec<Bar> = last
            .iter()
            .map(|x| {
                let f = fluidez(x) as f64;
                Bar { label: label(x), sub: format!("{} · {}", s(x, "game"), fmt_date_time(numz(x, "t"), en)), value: f, tone: if f < 60.0 { AMBER } else { PAPER } }
            })
            .collect();
        d.set_flu_chart(bar_chart(&bars, "/ 100", Some(60.0), 0, en, WIDE));
    }

    // ---- qué causa los tirones
    let mut culprits: Vec<(String, usize)> = Vec::new();
    for x in &rows {
        for c in arr(x, "culprits").iter().filter_map(Value::as_str) {
            match culprits.iter_mut().find(|(n, _)| n == c) {
                Some(e) => e.1 += 1,
                None => culprits.push((c.to_string(), 1)),
            }
        }
    }
    culprits.sort_by(|a, b| b.1.cmp(&a.1));
    put!(d, set_culprits, get_culprits, 
        culprits
            .iter()
            .take(6)
            .map(|(n, c)| Culprit {
                name: n.clone().into(),
                count: t(en, &format!("in {c} {}", if *c == 1 { "match" } else { "matches" }), &format!("en {c} partida{}", if *c == 1 { "" } else { "s" })).into(),
            })
            .collect(),
    );
    let cpu_rows: Vec<&Value> = rows.iter().copied().filter(|x| num(x, "cpu_pct").is_some()).collect();
    d.set_cpu_bold(if cpu_rows.is_empty() {
        String::new()
    } else if wavg(&cpu_rows, |x| numz(x, "cpu_pct")) >= 50.0 {
        "CPU".into()
    } else {
        t(en, "graphics card", "tarjeta gráfica")
    }.into());

    // ---- lista de partidas, las más recientes primero
    let list: Vec<SessionRow> = rows
        .iter()
        .rev()
        .take(60)
        .map(|x| {
            let f = fluidez(x);
            let (fl_label, amber) = fluidez_label(f, en);
            let culprit = arr(x, "culprits").first().and_then(Value::as_str).map(|c| t(en, &format!(" · culprit: {c}"), &format!(" · culpable: {c}"))).unwrap_or_default();
            let (img, has) = icon(st, s(x, "exe"));
            SessionRow {
                game: s(x, "game").into(),
                icon: img,
                has_icon: has,
                sub: format!("{} · {} min{culprit}", fmt_date_time(numz(x, "t"), en), numz(x, "minutes").round() as i64).into(),
                avg: format!("{}", numz(x, "avg").round() as i64).into(),
                stutter: fmt_num(numz(x, "stutter"), 1, en).into(),
                warn: numz(x, "stutter") > STUTTER_OK,
                flu: f as i32,
                flu_label: fl_label.into(),
                flu_amber: amber,
                selected: shown.is_some_and(|y| std::ptr::eq(*x, y)),
            }
        })
        .collect();
    put!(d, set_sessions, get_sessions, list);
}

/// WhyWorse: si la última partida fue claramente peor, qué cambió respecto a las anteriores (con datos).
fn why_worse(st: &State, rows: &[&Value]) -> Option<(String, Vec<Reason>)> {
    let en = st.en;
    if rows.len() < 3 {
        return None;
    }
    let last = *rows.last()?;
    let prev = &rows[..rows.len() - 1];
    let before = wavg(prev, |x| numz(x, "avg"));
    let avg = numz(last, "avg");
    if before == 0.0 || avg >= before * 0.88 {
        return None;
    }
    // el límite de FPS de esa partida sale del detalle segundo a segundo; hasta que llega, no se enseña nada
    let csv = s(last, "csv");
    let cap = if csv.is_empty() {
        None
    } else {
        match st.stats.timelines.get(csv) {
            Some(Some(tl)) => num(tl, "cap"),
            _ => return None,
        }
    };
    let game = s(last, "game");
    let b = before.round() as i64;
    let mut reasons: Vec<(String, String)> = Vec::new();
    if let Some(cap) = cap.filter(|c| before > c * 1.1) {
        let c = cap.round() as i64;
        let still = num(last, "limit_now") == Some(cap);
        let fortnite = s(last, "exe").to_lowercase().contains("fortnite");
        reasons.push((
            t(en, &format!("{game} is capped at {c} FPS"), &format!("{game} está limitado a {c} FPS")),
            t(en,
                &format!("In this match the game did not go past {c} FPS because a frame limit is set. You used to reach about {b}. {}ZDGE does not touch that setting: the game, another app or you changed it. Turn it off in {}.",
                    if still { "It is still set right now. " } else { "" },
                    if fortnite { "Fortnite › Settings › Video › Frame Rate Limit › Unlimited" } else { "the game's video settings" }),
                &format!("En esta partida el juego no pasó de {c} FPS porque tiene puesto un límite de fotogramas. Antes llegabas a unos {b}. {}ZDGE no toca ese ajuste: lo cambió el juego, otra app o se cambió a mano. Quítalo en {}.",
                    if still { "Sigue puesto ahora mismo. " } else { "" },
                    if fortnite { "Fortnite › Ajustes › Vídeo › Límite de fotogramas › Ilimitado" } else { "los ajustes de vídeo del juego" })),
        ));
    }
    let seen: HashSet<String> = prev.iter().flat_map(|r| arr(r, "hogs").iter().map(|h| s(h, "exe").to_lowercase())).collect();
    for h in arr(last, "hogs") {
        if seen.contains(&s(h, "exe").to_lowercase()) {
            continue;
        }
        let (name, pct) = (s(h, "name"), numz(h, "pct").round() as i64);
        let tail_en = if crate::fmt::b(h, "gone") {
            "It is no longer installed on your PC: this will not happen again."
        } else if crate::fmt::b(h, "paused_now") {
            "From now on ZDGE pauses it as soon as it starts using the CPU during play and puts it back when you finish."
        } else {
            "Close it before you play or add it to \"Apps paused while you play\"."
        };
        let tail_es = if crate::fmt::b(h, "gone") {
            "Ya no está instalado en tu PC: no volverá a pasar."
        } else if crate::fmt::b(h, "paused_now") {
            "Desde ahora ZDGE lo pausa en cuanto empiece a gastar durante la partida y lo deja como estaba al terminar."
        } else {
            "Ciérralo antes de jugar o añádelo a «Apps en pausa mientras juegas»."
        };
        reasons.push((
            t(en, &format!("{name} used {pct}% of one core while you played"), &format!("{name} usó el {pct} % de un núcleo mientras jugabas")),
            t(en, &format!("It did not show up in your earlier matches and took CPU away from your game, which causes stutters. {tail_en}"),
                &format!("No aparecía en tus partidas anteriores y le quitó procesador a tu juego, lo que provoca tirones. {tail_es}")),
        ));
    }
    let prev_of = |k: &str| prev.iter().rev().map(|r| s(r, k)).find(|v| !v.is_empty()).unwrap_or("");
    let (build, pbuild) = (s(last, "build"), prev_of("build"));
    if !build.is_empty() && !pbuild.is_empty() && build != pbuild {
        reasons.push((
            t(en, &format!("{game} updated right before this match"), &format!("{game} se actualizó justo antes de esta partida")),
            t(en, "A new game version can raise or lower FPS on its own. The next matches will tell whether it is the game or your PC.",
                "Una versión nueva del juego puede subir o bajar los FPS por sí sola. Las próximas partidas dirán si es el juego o tu PC."),
        ));
    }
    let (drv, pdrv) = (s(last, "driver"), prev_of("driver"));
    if !drv.is_empty() && !pdrv.is_empty() && drv != pdrv {
        reasons.push((t(en, "The graphics driver changed", "Cambió el driver de la tarjeta gráfica"), t(en, &format!("Now: {drv}."), &format!("Ahora: {drv}."))));
    }
    // con límite, la espera del limitador cuenta como CPU: no vale
    if cap.is_none() && numz(last, "cpu_pct") >= 90.0 && numz(last, "cpu_fps") != 0.0 {
        let f = numz(last, "cpu_fps").round() as i64;
        reasons.push((
            t(en, "The limit was the processor, not the graphics card", "El límite fue el procesador, no la gráfica"),
            t(en, &format!("The graphics card had power to spare, but the processor only managed about {f} FPS (estimated from the frame times). Everything that uses the CPU while you play shows up in your FPS."),
                &format!("La tarjeta gráfica iba sobrada, pero el procesador solo daba para unos {f} FPS (estimado a partir de los tiempos de cada frame). Todo lo que gaste CPU mientras juegas se nota en tus FPS.")),
        ));
    }
    if reasons.is_empty() {
        reasons.push((
            t(en, "There is no clear change on your PC", "No hay ningún cambio claro en tu PC"),
            t(en, "It may be another map, game mode or a match with more players. Play a couple more to confirm.",
                "Puede ser otro mapa, modo de juego o una partida con más jugadores. Juega un par más para confirmarlo."),
        ));
    }
    let pct = ((1.0 - avg / before) * 100.0).round() as i64;
    let a = avg.round() as i64;
    let lead = t(en, &format!("{a} FPS on average versus {b} in your earlier {game} matches ({pct}% less). Here is what changed:"),
        &format!("{a} FPS de media frente a {b} en tus partidas anteriores de {game} ({pct} % menos). Esto es lo que cambió:"));
    Some((lead, reasons.into_iter().map(|(title, text)| Reason { title: title.into(), text: text.into() }).collect()))
}

fn phase_label(ph: &str, en: bool) -> String {
    match ph {
        "l" => t(en, "Lobby and menus", "Lobby y menús"),
        "c" => t(en, "Loading screen", "Pantalla de carga"),
        "f" => t(en, "Game minimized", "Juego minimizado"),
        _ => t(en, "Match", "Partida"),
    }
}

fn q(sorted: &[f64], p: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    sorted[((p * sorted.len() as f64).floor() as usize).min(sorted.len() - 1)]
}

/// SessionTimeline: una partida segundo a segundo (lo que la media esconde: bajones, cargas, tirones).
fn timeline(d: &StatsData, st: &State, session: Option<&Value>) {
    let en = st.en;
    let Some(x) = session else {
        d.set_tl_lead("".into());
        d.set_tl_state("none".into());
        return;
    };
    // otra partida aún sin analizar: se queda la gráfica que había (con su texto) hasta que llega la nueva. Cambiarla
    // por «Analizando…» encogía la página y la volvía a estirar con cada clic
    let csv0 = s(x, "csv");
    if !csv0.is_empty() && !matches!(st.stats.timelines.get(csv0), Some(Some(_))) && d.get_tl_state() == "ok" {
        return;
    }
    d.set_tl_lead(t(en,
        &format!("{} · {} · {} min. The white line is your FPS while playing; the dashed line is the slowest second in each stretch. The gray areas are the lobby, menus, loading screens or the game minimized: they show up, but they do not count. Click another match in the list below to see it.",
            s(x, "game"), fmt_date_time(numz(x, "t"), en), numz(x, "minutes").round() as i64),
        &format!("{} · {} · {} min. La línea blanca son tus FPS jugando; la discontinua, el segundo más lento de cada momento. Las zonas grises son el lobby, los menús, las cargas o el juego minimizado: se ven, pero no cuentan. Toca otra partida en la lista de abajo para verla.",
            s(x, "game"), fmt_date_time(numz(x, "t"), en), numz(x, "minutes").round() as i64)).into());
    let csv = s(x, "csv");
    if csv.is_empty() {
        d.set_tl_state("none".into());
        return;
    }
    let Some(Some(data)) = st.stats.timelines.get(csv) else {
        d.set_tl_state("loading".into());
        return;
    };
    let pts = arr(data, "points");
    if pts.len() < 2 {
        d.set_tl_state("few".into());
        return;
    }
    d.set_tl_state("ok".into());
    let ph = |p: &Value| p.get("ph").and_then(Value::as_str).unwrap_or("m").to_string();
    let in_match = |p: &Value| ph(p) == "m";
    let play: Vec<&Value> = pts.iter().filter(|p| in_match(p)).collect();
    let mut fps_sorted: Vec<f64> = play.iter().map(|p| numz(p, "fps")).collect();
    fps_sorted.sort_by(|a, b| a.total_cmp(b));
    let med = q(&fps_sorted, 0.5);
    // la escala sale solo de la partida (sin el 0,5 % más extremo): los FPS de un menú no aplastan la línea
    let domain = (play.len() >= 2).then(|| {
        let mut lows: Vec<f64> = play.iter().map(|p| numz(p, "low")).collect();
        lows.sort_by(|a, b| a.total_cmp(b));
        nice_domain(&[q(&lows, 0.01), q(&fps_sorted, 0.995)], 5.0)
    });
    let mut bands: Vec<(usize, usize, String)> = Vec::new();
    let mut band_ph: Vec<String> = Vec::new();
    for (i, p) in pts.iter().enumerate() {
        if in_match(p) {
            continue;
        }
        let cur = ph(p);
        if let (Some(last), Some(lph)) = (bands.last_mut(), band_ph.last()) {
            if last.1 + 1 == i && *lph == cur {
                last.1 = i;
                continue;
            }
        }
        bands.push((i, i, phase_label(&cur, en)));
        band_ph.push(cur);
    }
    let mmss = |sec: f64| format!("{}:{:02}", (sec / 60.0).floor() as i64, (sec as i64) % 60);
    let points: Vec<Point> = pts
        .iter()
        .map(|p| {
            let sec = numz(p, "s");
            let m = in_match(p);
            Point {
                label: format!("{} min", (sec / 60.0).round() as i64),
                sub: format!("{} · {}", t(en, &format!("Minute {}", mmss(sec)), &format!("Minuto {}", mmss(sec))), phase_label(&ph(p), en)),
                values: if m { vec![None, num(p, "fps"), num(p, "low")] } else { vec![num(p, "fps"), None, None] },
            }
        })
        .collect();
    let series = [
        Series { name: t(en, "Outside the match", "Fuera de partida"), tone: DIM, area: false, dashed: false, thin: true },
        Series { name: "FPS".into(), tone: PAPER, area: true, dashed: false, thin: false },
        Series { name: t(en, "Slowest second", "Segundo más lento"), tone: ASH, area: false, dashed: true, thin: false },
    ];
    d.set_tl_chart(line_chart(&points, &series, domain, false, &bands, "FPS", en, WIDE, 260.0));

    // notas bajo la gráfica
    let mins = |k: &str| (data.get("phases").and_then(|p| num(p, k)).unwrap_or(0.0) / 60.0 * 10.0).round() / 10.0;
    let f1 = |v: f64| fmt_num(v, 1, en);
    let mut notes: Vec<NoteLine> = Vec::new();
    if s(data, "source") == "log" {
        let n = numz(data, "matches") as i64;
        let mut rest = t(en, ", according to the game itself", ", según el propio juego");
        if mins("l") > 0.0 {
            rest += &t(en, &format!(" · {} min in lobby and menus", f1(mins("l"))), &format!(" · {} min en lobby y menús", f1(mins("l"))));
        }
        if mins("c") > 0.0 {
            rest += &t(en, &format!(" · {} min loading", f1(mins("c"))), &format!(" · {} min de cargas", f1(mins("c"))));
        }
        if mins("f") > 0.0 {
            rest += &t(en, &format!(" · {} min minimized", f1(mins("f"))), &format!(" · {} min minimizado", f1(mins("f"))));
        }
        rest += &t(en, ". Your stats count only play time.", ". Tus estadísticas cuentan solo el tiempo de partida.");
        notes.push(NoteLine {
            // «0 partidas · 0,5 min jugando» se contradecía: sin rondas apuntadas por el juego, solo el tiempo
            bold: if n == 0 { t(en, &format!("{} min playing", f1(mins("m"))), &format!("{} min jugando", f1(mins("m")))) } else {
                t(en, &format!("{n} {} · {} min playing", if n == 1 { "match" } else { "matches" }, f1(mins("m"))),
                &format!("{n} partida{} · {} min jugando", if n == 1 { "" } else { "s" }, f1(mins("m")))) }.into(),
            rest: rest.into(),
        });
    } else {
        let mut rest = String::new();
        if mins("l") > 0.0 {
            rest += &t(en, &format!(" · {} min in menus or loading", f1(mins("l"))), &format!(" · {} min de menús o cargas", f1(mins("l"))));
        }
        if mins("f") > 0.0 {
            rest += &t(en, &format!(" · {} min minimized", f1(mins("f"))), &format!(" · {} min minimizado", f1(mins("f"))));
        }
        rest += &t(en, ". This game does not log when the match starts: ZDGE infers it from the FPS (menus run much faster).",
            ". Este juego no apunta cuándo empieza la partida: ZDGE lo deduce por los FPS (los menús van mucho más rápido).");
        notes.push(NoteLine { bold: t(en, &format!("{} min playing", f1(mins("m"))), &format!("{} min jugando", f1(mins("m")))).into(), rest: rest.into() });
    }
    if let Some((_, hi, _)) = domain {
        let spikes: Vec<&Value> = pts.iter().filter(|p| !in_match(p) && numz(p, "fps") > hi).collect();
        if !spikes.is_empty() {
            let max = spikes.iter().map(|p| numz(p, "fps")).fold(0.0, f64::max);
            let mut kinds: Vec<String> = Vec::new();
            for p in &spikes {
                let k = phase_label(&ph(p), en).to_lowercase();
                if !kinds.contains(&k) {
                    kinds.push(k);
                }
            }
            let kinds = kinds.join(&t(en, " and ", " y "));
            notes.push(NoteLine {
                bold: "".into(),
                rest: t(en, &format!("Peaks of up to {} FPS come from {kinds}: they stay gray and pinned to the top so they do not flatten your match line.", fmt_num(max, 0, en)),
                    &format!("Los picos de hasta {} FPS son de {kinds}: quedan en gris arriba del todo para que no aplasten la línea de tu partida.", fmt_num(max, 0, en))).into(),
            });
        }
    }
    if let Some(cap) = num(data, "cap") {
        let c = cap.round() as i64;
        notes.push(NoteLine {
            bold: t(en, &format!("Capped at {c} FPS"), &format!("Limitado a {c} FPS")).into(),
            rest: t(en, " in the game settings: that is why the chart ceiling is a flat line.", " en los ajustes del juego: por eso el techo de la gráfica es una línea recta.").into(),
        });
    }
    // bajón: en plena partida, un momento que iba bien pero tuvo un segundo muy lento
    let dips = play.iter().filter(|p| numz(p, "fps") >= med * 0.5 && numz(p, "low") < med * 0.75).count();
    notes.push(NoteLine {
        bold: "".into(),
        rest: if dips == 0 {
            t(en, "No hard drops while you played: it was steady.", "Sin bajones fuertes mientras jugabas: fue estable.")
        } else {
            t(en, &format!("{dips} {} with a hard drop while you played. Hover over the chart to see the exact minute.", if dips == 1 { "moment" } else { "moments" }),
                &format!("{dips} momento{} con un bajón fuerte mientras jugabas. Pasa el ratón por la gráfica para ver el minuto exacto.", if dips == 1 { "" } else { "s" }))
        }.into(),
    });
    put!(d, set_tl_notes, get_tl_notes, notes);
}


/// Modo comparación (compare.py): partidas «con ZDGE» (ab = on) frente a «solo medidas» (ab = off) del juego elegido.
/// Medias por partida e intervalo del 95 % de Welch; con pocas partidas se dice en vez de dar un veredicto.
fn compare(d: &StatsData, rows: &[&Value], one: bool, en: bool) {
    let long = |x: &&&Value| numz(x, "minutes") >= 5.0 && numz(x, "avg") > 0.0;
    let on: Vec<&Value> = rows.iter().filter(long).filter(|x| s(x, "ab") == "on").copied().collect();
    let off: Vec<&Value> = rows.iter().filter(long).filter(|x| s(x, "ab") == "off").copied().collect();
    let any = rows.iter().any(|x| !s(x, "ab").is_empty());
    d.set_ab_show(one && any);
    if !(one && any) {
        return;
    }
    let mean = |v: &[f64]| v.iter().sum::<f64>() / v.len().max(1) as f64;
    let var = |v: &[f64]| {
        let m = mean(v);
        v.iter().map(|x| (x - m).powi(2)).sum::<f64>() / (v.len().max(2) - 1) as f64
    };
    let (no, nf) = (on.len(), off.len());
    if no == 0 || nf == 0 {
        d.set_ab_lead(t(en, &format!("{no} with ZDGE and {nf} without so far (matches of 5 min or more). It needs at least one of each; 3 or more of each for a reliable answer."),
            &format!("Por ahora {no} con ZDGE y {nf} sin ZDGE (partidas de 5 min o más). Hace falta al menos una de cada; 3 o más de cada para un resultado fiable.")).into());
        put!(d, set_ab_rows, get_ab_rows, Vec::<Reason>::new());
        return;
    }
    d.set_ab_lead(t(en, &format!("{no} matches with ZDGE, {nf} only measured. Each match is a different map and lobby: the range says how sure it is."),
        &format!("{no} partidas con ZDGE y {nf} solo medidas. Cada partida es otro mapa y otra gente: el margen dice cuánto fiarse.")).into());
    let mut out = Vec::new();
    for (key, label_en, label_es, higher) in [("avg", "Average FPS", "FPS de media", true), ("p1", "FPS in the worst moments", "FPS en los peores momentos", true),
                                              ("stutter", "Stutters per minute", "Tirones por minuto", false)] {
        let a: Vec<f64> = on.iter().map(|x| numz(x, key)).collect();
        let b: Vec<f64> = off.iter().map(|x| numz(x, key)).collect();
        let diff = mean(&a) - mean(&b);
        let pct = if mean(&b) != 0.0 { diff / mean(&b) * 100.0 } else { 0.0 };
        let (va, vb) = (var(&a) / a.len() as f64, var(&b) / b.len() as f64);
        let half = if a.len() >= 2 && b.len() >= 2 { Some(2.0 * (va + vb).sqrt()) } else { None };
        let sure = half.is_some_and(|h| diff.abs() > h);
        let better = (diff > 0.0) == higher;
        let verdict = match (half, sure) {
            (None, _) => t(en, "needs 2 or more of each to tell", "faltan 2 o más de cada para saberlo"),
            (Some(_), false) => t(en, "no clear difference yet", "aún sin diferencia clara"),
            (Some(_), true) if better => t(en, "better with ZDGE", "mejor con ZDGE"),
            _ => t(en, "worse with ZDGE", "peor con ZDGE"),
        };
        let range = half.map(|h| format!(" ± {}", fmt_num(h, 1, en))).unwrap_or_default();
        out.push(Reason {
            title: format!("{}: {} → {} ({}{} %) · {verdict}", t(en, label_en, label_es), fmt_num(mean(&b), 1, en), fmt_num(mean(&a), 1, en),
                if diff >= 0.0 { "+" } else { "−" }, fmt_num(pct.abs(), 1, en)).into(),
            text: t(en, &format!("Without ZDGE {} · with ZDGE {} · difference {}{}{range}", fmt_num(mean(&b), 1, en), fmt_num(mean(&a), 1, en),
                if diff >= 0.0 { "+" } else { "−" }, fmt_num(diff.abs(), 1, en)),
                &format!("Sin ZDGE {} · con ZDGE {} · diferencia {}{}{range}", fmt_num(mean(&b), 1, en), fmt_num(mean(&a), 1, en),
                if diff >= 0.0 { "+" } else { "−" }, fmt_num(diff.abs(), 1, en))).into(),
        });
    }
    put!(d, set_ab_rows, get_ab_rows, out);
}

/// El nombre de un juego tal como sale en Inicio (el de su tienda: «VALORANT», «Minecraft · Lunar Client») si está
/// instalado; si no, el que guardó la partida.
fn shown_name(st: &State, rows: &[&Value], game: &str) -> String {
    let exe = rows.iter().find(|x| s(x, "game") == game).map(|x| s(x, "exe")).unwrap_or("");
    st.my_games.as_deref().unwrap_or(&[]).iter()
        .find(|x| !exe.is_empty() && s(x, "name").eq_ignore_ascii_case(exe))
        .map(|x| s(x, "title").to_string())
        .filter(|t| !t.is_empty())
        // fuera de la biblioteca: el nombre legible del programa («Silver Palace Client»), no el del .exe
        .or_else(|| st.meta.get(&exe.to_lowercase()).and_then(|m| m.get("title")).and_then(Value::as_str)
            .filter(|t| !t.is_empty()).map(String::from))
        .unwrap_or_else(|| game.to_string())
}
