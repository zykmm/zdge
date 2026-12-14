//! Red: prueba de conexión (router frente a Internet) y ajustes de red reversibles (netopt.py). Aplicar y deshacer
//! van elevados (aviso de UAC) en otro proceso: aquí se espera a que escriba su resultado y se enseña.
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use slint::ComponentHandle;

use crate::app::{game_title, App, State};
use crate::fmt::{arr, b, num, numz, s, t};
use crate::{AppWindow, NetData, NetItem, NetProbe};

#[derive(Default)]
pub struct NetState {
    pub data: Option<Value>,
    pub error: String,
    pub loading: bool,
    pub busy: Option<String>, // "apply" | "undo" mientras se espera al proceso elevado
    pub result: Option<Value>,
    pub testing: bool,
    pub test: Option<Value>,
    pub test_err: String,
    pub checking: bool, // «Volver a revisar» en curso
    pub rechecked: bool, // ya se revisó a mano: se dice el resultado
    pub fetched: Option<Instant>, // cuándo se leyó la red por última vez
}

pub fn enter(app: &App) {
    let st = app.st.lock().unwrap();
    // leer la red cuesta (el motor pregunta a Windows por cada tarjeta y regla: ~7 s de un núcleo): al volver a la
    // pestaña se reutiliza lo leído hace menos de 5 minutos. «Volver a revisar» la lee siempre
    let fresh = st.net.data.is_some() && st.net.fetched.is_some_and(|t| t.elapsed() < Duration::from_secs(300));
    let again = !st.net.loading && st.net.busy.is_none() && !fresh;
    drop(st);
    if again {
        refresh(app);
    }
}

fn refresh(app: &App) {
    app.update(|st| {
        st.net.loading = st.net.data.is_none();
        st.net.error.clear();
    });
    let a = app.clone();
    app.call("net_status", json!({}), move |st, r| {
        st.net.loading = false;
        st.net.checking = false;
        match r {
            Ok(v) => {
                // los nombres legibles de los juegos de la prioridad de red
                let exes: Vec<(String, String)> = ["items", "applied"].iter().flat_map(|k| arr(&v, k).iter())
                    .filter(|i| s(i, "kind") == "qos" && !s(i, "exe").is_empty()).map(|i| (s(i, "exe").to_string(), String::new())).collect();
                let a = a.clone();
                std::thread::spawn(move || a.want_meta(exes));
                st.net.data = Some(v);
                st.net.fetched = Some(Instant::now());
            }
            Err(e) => st.net.error = e,
        }
    });
}

/// Aplicar o deshacer: el motor lanza `zdge net --apply/--undo` elevado y vuelve enseguida; el resultado llega a
/// data/net_result.json. Se mira cada segundo y medio (hasta 2 min: el aviso de UAC puede quedarse esperando).
fn request(app: &App, cmd: &'static str) {
    {
        let mut st = app.st.lock().unwrap();
        if st.net.busy.is_some() {
            return;
        }
        st.net.busy = Some(cmd.to_string());
        st.net.result = None;
    }
    app.repaint();
    let a = app.clone();
    std::thread::spawn(move || {
        let asked = match a.invoke(if cmd == "apply" { "net_apply" } else { "net_undo" }, json!({})) {
            Ok(v) => numz(&v, "requested"),
            Err(e) => {
                a.update(|st| {
                    st.net.busy = None;
                    st.net.result = Some(json!({ "error": e }));
                });
                return;
            }
        };
        let t0 = Instant::now();
        // aplicar espera hasta 30 s a que vuelva Internet y PowerShell puede ir lento: margen de sobra
        while t0.elapsed() < Duration::from_secs(240) {
            std::thread::sleep(Duration::from_millis(1500));
            if let Ok(v) = a.invoke("net_status", json!({})) {
                let last = v.get("last").cloned().unwrap_or(Value::Null);
                if numz(&last, "ts") >= asked - 2.0 {
                    a.update(|st| {
                        st.net.data = Some(v);
                        st.net.result = Some(last);
                        st.net.busy = None;
                    });
                    return;
                }
            }
        }
        a.update(|st| {
            st.net.busy = None;
            st.net.result = Some(json!({ "timeout": true }));
        });
    });
}

fn test(app: &App) {
    {
        let mut st = app.st.lock().unwrap();
        if st.net.testing {
            return;
        }
        st.net.testing = true;
        st.net.test_err.clear();
    }
    app.repaint();
    app.call("net_test", json!({}), |st, r| {
        st.net.testing = false;
        match r {
            Ok(v) => st.net.test = Some(v),
            Err(e) => st.net.test_err = e,
        }
    });
}

fn item(en: bool, i: &Value) -> NetItem {
    let ad = s(i, "adapter");
    let (title, why) = match s(i, "kind") {
        "prop" => (
            format!("{} ({ad})", s(i, "name")),
            t(en, "Power saving on the network card: the link takes time to wake up, which shows up as ping spikes.",
              "Ahorro de energía de la tarjeta de red: el enlace tarda en despertar y eso son picos de ping."),
        ),
        "pm" => (
            t(en, &format!("Windows may turn off the card ({ad})"), &format!("Windows puede apagar la tarjeta ({ad})")),
            t(en, "If Windows turns it off to save power, the connection drops. Takes effect after a restart.",
              "Si Windows la apaga para ahorrar energía, se corta la conexión. Cuenta tras reiniciar."),
        ),
        "wifi_power" => (
            t(en, "Wi-Fi power saving (plugged in)", "Ahorro de energía del Wi-Fi (enchufado)"),
            t(en, "In power saving mode the Wi-Fi sleeps between packets: 50–200 ms spikes.",
              "En modo ahorro el Wi-Fi se duerme entre paquetes: picos de 50-200 ms."),
        ),
        "qos" => (
            t(en, &format!("Network priority for {}", s(i, "exe")), &format!("Prioridad de red para {}", s(i, "exe"))),
            t(en, "DSCP 46: over Wi-Fi its packets go out before the PC's downloads. Over cable it only helps if the router honours it.",
              "DSCP 46: por Wi-Fi sus paquetes salen antes que las descargas del PC. Por cable solo ayuda si el router lo respeta."),
        ),
        _ => (s(i, "title").to_string(), String::new()),
    };
    NetItem { title: title.into(), why: why.into(), drift: b(i, "drift") }
}

/// Una fila por ajuste, salvo la prioridad de los juegos: una sola fila con todos.
fn rows(st: &State, en: bool, items: &[Value]) -> Vec<NetItem> {
    let mut out: Vec<NetItem> = items.iter().filter(|i| s(i, "kind") != "qos").map(|i| item(en, i)).collect();
    let games: Vec<String> = items
        .iter()
        .filter(|i| s(i, "kind") == "qos")
        // «Geometry Dash», no «GeometryDash»: el mismo nombre que en Inicio
        .map(|i| {
            let raw = if s(i, "game").is_empty() { s(i, "exe").trim_end_matches(".exe").to_string() } else { s(i, "game").to_string() };
            game_title(st, s(i, "exe"), &raw)
        })
        .collect();
    if !games.is_empty() {
        let mut first = item(en, items.iter().find(|i| s(i, "kind") == "qos").unwrap());
        first.title = t(en, &format!("Network priority for your games ({})", games.join(", ")),
                        &format!("Prioridad de red para tus juegos ({})", games.join(", "))).into();
        first.drift = items.iter().any(|i| s(i, "kind") == "qos" && b(i, "drift"));
        out.push(first);
    }
    out
}

/// Lo que Game Mode hace con la conexión en cada partida, con los datos de la última. (texto, ¿visto de verdad?)
fn in_game(en: bool, g: Option<&Value>) -> (String, bool) {
    let general = t(en, "In every match, Game Mode pauses what downloads in the background over your connection: Windows Update, BITS and Delivery Optimization (which also uploads updates to other PCs). They come back when you close the game.",
                    "En cada partida, Game Mode pausa lo que descarga por tu conexión sin pedirlo: Windows Update, BITS y Optimización de distribución (que además sube actualizaciones a otros PCs). Vuelven al cerrar el juego.");
    let Some(g) = g.filter(|g| !g.is_null()) else { return (general, false) };
    let names: Vec<&str> = arr(g, if en { "en" } else { "es" }).iter().filter_map(Value::as_str).collect();
    if names.is_empty() {
        return (general, false);
    }
    let game = s(g, "game");
    let list = names.join(", ");
    let text = match (b(g, "running"), num(g, "minutes")) {
        (true, _) => t(en, &format!("Right now, while you play {game}: {list} paused."), &format!("Ahora mismo, mientras juegas a {game}: {list} en pausa.")),
        (false, Some(m)) if m >= 1.0 => t(en, &format!("Last match ({game}): {list} paused for {m:.0} min, then back to normal."),
                                         &format!("Última partida ({game}): {list} en pausa durante {m:.0} min, y luego de vuelta a la normalidad.")),
        _ => t(en, &format!("Last match ({game}): {list} paused, then back to normal."), &format!("Última partida ({game}): {list} en pausa, y luego de vuelta a la normalidad.")),
    };
    (text, true)
}

fn ms(v: Option<f64>) -> String {
    v.map(|x| if x < 10.0 { format!("{x:.1} ms") } else { format!("{x:.0} ms") }).unwrap_or("–".into())
}

/// Dónde está el problema, en una frase. Umbrales: lo que se nota jugando, no lo que dice un test de velocidad.
fn verdict(en: bool, wifi: bool, router: Option<&Value>, net: Option<&Value>) -> (String, bool) {
    let bad_home = router.is_some_and(|r| {
        numz(r, "loss") > 0.0 || num(r, "avg").unwrap_or(999.0) > if wifi { 8.0 } else { 3.0 } || numz(r, "jitter") > if wifi { 6.0 } else { 2.0 }
    });
    if bad_home {
        let fix = if wifi {
            t(en, "Your home network adds the delay: the Wi-Fi is the weak link. Get closer to the router, use 5 GHz, or better, a cable.",
              "El retraso lo pone tu red de casa: el Wi-Fi es el eslabón débil. Acércate al router, usa 5 GHz o, mejor, un cable.")
        } else {
            t(en, "Your home network adds the delay even over cable: check the cable, the router or what else is using the connection.",
              "El retraso lo pone tu red de casa aunque vayas por cable: revisa el cable, el router o qué más está usando la conexión.")
        };
        return (fix, false);
    }
    let Some(n) = net else { return (String::new(), true) };
    if numz(n, "loss") > 0.0 {
        return (t(en, "Your home network is fine, but packets are lost on the way to the Internet: that is your provider (or the line).",
                  "Tu red de casa va bien, pero se pierden paquetes camino a Internet: es tu proveedor (o la línea)."), false);
    }
    if num(n, "avg").unwrap_or(999.0) > 60.0 || numz(n, "jitter") > 10.0 {
        return (t(en, "Your home network is fine; the delay appears at your provider. No PC setting changes that.",
                  "Tu red de casa va bien; el retraso aparece en tu proveedor. Ningún ajuste del PC cambia eso."), false);
    }
    (t(en, "All good: the network isn't costing you anything. If a game feels laggy, it's the game server, not your connection.",
       "Todo bien: la red no te está quitando nada. Si un juego va con lag, es el servidor del juego, no tu conexión."), true)
}

fn result_text(en: bool, r: &Value) -> (String, bool) {
    if let Some(e) = r.get("error").and_then(Value::as_str) {
        return (e.to_string(), false);
    }
    if b(r, "timeout") {
        return (t(en, "Windows didn't answer (was the permission prompt closed?). Nothing was changed.",
                  "Windows no respondió (¿se cerró el aviso de permiso?). No se cambió nada."), false);
    }
    let errs = arr(r, "errors").len();
    let errs_txt = if errs > 0 {
        t(en, &format!(" {errs} could not be changed on this card (left as they were)."),
          &format!(" {errs} no se pudieron cambiar en esta tarjeta (se quedan como estaban)."))
    } else {
        String::new()
    };
    match s(r, "action") {
        "undo" if b(r, "ok") => (t(en, "Network restored: everything is as it was before ZDGE.", "Red restablecida: todo está como antes de ZDGE."), true),
        "undo" => (t(en, "Some settings could not be restored yet; press the button again.", "Algún ajuste no se pudo devolver aún; pulsa el botón otra vez."), false),
        _ if b(r, "reverted") => (t(en, "The Internet didn't come back after the change, so ZDGE undid everything by itself. Your network is as before.",
                                    "Internet no volvió tras el cambio, así que ZDGE lo deshizo todo solo. Tu red está como antes."), false),
        _ if arr(r, "done").is_empty() && errs == 0 => (t(en, "Everything was already applied: nothing needed changing.",
                                                            "Ya estaba todo aplicado: no hacía falta cambiar nada."), true),
        _ => {
            let n = arr(r, "done").len();
            (t(en, &format!("Applied {n} settings. If anything feels off, press “Restore network as it was”.{errs_txt}"),
               &format!("Aplicados {n} ajustes. Si notas algo raro, pulsa «Restablecer red como estaba».{errs_txt}")), errs == 0)
        }
    }
}

pub fn render(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<NetData>();
    let n = &st.net;
    d.set_state(if n.data.is_some() { "ok" } else if !n.error.is_empty() { "error" } else { "loading" }.into());
    d.set_error(n.error.clone().into());
    let data = n.data.as_ref();
    let adapters = data.map(|v| arr(v, "adapters")).unwrap_or(&[]);
    let wifi = adapters.iter().any(|a| b(a, "wifi"));
    let conn = adapters
        .iter()
        .map(|a| format!("{} · {} · {}", if b(a, "wifi") { "Wi-Fi".to_string() } else { t(en, "Cable", "Cable") }, s(a, "speed"), s(a, "desc")))
        .collect::<Vec<_>>()
        .join("  /  ");
    d.set_conn(if conn.is_empty() { t(en, "No connected network card", "Ninguna tarjeta de red conectada") } else { conn }.into());
    put!(d, set_items, get_items, rows(st, en, data.map(|v| arr(v, "items")).unwrap_or(&[])));
    put!(d, set_applied, get_applied, rows(st, en, data.map(|v| arr(v, "applied")).unwrap_or(&[])));
    let (during, seen) = in_game(en, data.and_then(|v| v.get("in_game")));
    d.set_during(during.into());
    d.set_during_seen(seen);
    d.set_busy(n.busy.is_some());
    d.set_busy_text(
        match n.busy.as_deref() {
            Some("undo") => t(en, "Restoring your network (accept Windows' permission prompt)…", "Restableciendo tu red (acepta el aviso de permiso de Windows)…"),
            _ => t(en, "Applying and checking the Internet still works (accept Windows' permission prompt)…",
                   "Aplicando y comprobando que Internet sigue funcionando (acepta el aviso de permiso de Windows)…"),
        }
        .into(),
    );
    let drift = data.map(|v| numz(v, "drift") as usize).unwrap_or(0);
    let applied_n = data.map(|v| arr(v, "applied").len()).unwrap_or(0);
    d.set_checking(n.checking);
    d.set_checked(match data.map(|v| numz(v, "checked")).filter(|c| *c > 0.0) {
        Some(c) => {
            let ago = (crate::fmt::now() - c).max(0.0);
            if ago < 60.0 {
                t(en, "Checked just now", "Revisado ahora mismo")
            } else {
                let m = (ago / 60.0).round() as i64;
                t(en, &format!("Checked {m} min ago"), &format!("Revisado hace {m} min"))
            }
        }
        None => String::new(),
    }.into());
    let (res, ok) = if n.busy.is_none() && n.result.is_none() && drift > 0 {
        (t(en, &format!("{drift} setting(s) changed outside ZDGE (by hand, a driver or a Windows update). Press “Optimize network” to apply them again."),
           &format!("{drift} ajuste(s) se cambiaron fuera de ZDGE (a mano, un driver o una actualización de Windows). Pulsa «Optimizar red» para volver a aplicarlos.")), false)
    } else if n.busy.is_none() && n.result.is_none() && n.rechecked {
        if applied_n > 0 {
            (t(en, "Checked: everything is still as ZDGE left it.", "Revisado: todo sigue como lo dejó ZDGE."), true)
        } else {
            (t(en, "Checked: nothing has changed.", "Revisado: no ha cambiado nada."), true)
        }
    } else {
        n.result.as_ref().map(|r| result_text(en, r)).unwrap_or_default()
    };
    d.set_result_ok(ok || res.is_empty());
    d.set_result(res.into());
    d.set_testing(n.testing);
    let router = n.test.as_ref().and_then(|v| v.get("router"));
    let net = n.test.as_ref().and_then(|v| v.get("internet"));
    let probe = |p: &Value, label: String, sub: String| NetProbe {
        label: label.into(),
        sub: sub.into(),
        avg: ms(num(p, "avg")).into(),
        jitter: ms(num(p, "jitter")).into(),
        worst: ms(num(p, "max")).into(),
        loss: format!("{}%", numz(p, "loss") as i64).into(),
        bad: numz(p, "loss") > 0.0 || num(p, "avg").is_none(),
    };
    let mut probes = Vec::new();
    if let Some(r) = router {
        probes.push(probe(r, t(en, "Your router", "Tu router"),
                          format!("{} · {}", s(r, "host"), if wifi { "Wi-Fi" } else { "cable" })));
    }
    if let Some(p) = net {
        probes.push(probe(p, "Internet".into(), format!("{} · {}", s(p, "host"), t(en, "your provider", "tu proveedor"))));
    }
    put!(d, set_probes, get_probes, probes);
    let (v, vok) = if !n.test_err.is_empty() { (n.test_err.clone(), false) } else { verdict(en, wifi, router, net) };
    d.set_verdict(v.into());
    d.set_verdict_ok(vok);
}

pub fn bind(ui: &AppWindow, app: &App) {
    let d = ui.global::<NetData>();
    let a = app.clone();
    d.on_apply(move || request(&a, "apply"));
    let a = app.clone();
    d.on_undo(move || request(&a, "undo"));
    let a = app.clone();
    d.on_test(move || test(&a));
    let a = app.clone();
    d.on_recheck(move || {
        let busy = {
            let mut st = a.st.lock().unwrap();
            let busy = st.net.checking || st.net.busy.is_some();
            if !busy {
                st.net.checking = true;
                st.net.rechecked = true;
                st.net.result = None;
            }
            busy
        };
        if !busy {
            a.repaint();
            refresh(&a);
        }
    });
}
