//! Limpieza y Apps (extras.jsx CleanupPage, apps.jsx). Nada se borra sin que lo elijas y lo confirmes. El estado vive
//! aquí y no en la pantalla: el escaneo, la limpieza en marcha y una desinstalación siguen aunque cambies de pestaña.
use std::collections::HashSet;
use std::time::Duration;

use serde_json::{json, Value};
use slint::ComponentHandle;

use crate::app::{icon, App, State};
use crate::fmt::{arr, b, fmt_bytes, fmt_date_year, fmt_num, lt, num, numz, s, t};
use crate::{AppRow, AppWindow, AppsData, CleanData, CleanItem, Leftover};

// ---------------------------------------------------------------- Limpieza

#[derive(Default)]
pub struct CleanState {
    pub data: Option<Value>,
    pub picked: HashSet<String>,
    pub error: String,
    pub done: Option<Value>,
    pub scanning: bool,
    pub job: Option<Value>, // progreso de cleanup://progress mientras limpia
    pub confirm: bool,
}

pub fn enter_clean(app: &App) {
    // al volver a la pestaña no se repite: para eso está «Revisar otra vez»
    let st = app.st.lock().unwrap();
    let again = st.clean.data.is_none() && !st.clean.scanning && st.clean.error.is_empty();
    drop(st);
    if again {
        scan(app);
    }
}

fn scan(app: &App) {
    {
        let mut st = app.st.lock().unwrap();
        if st.clean.scanning || st.clean.job.is_some() {
            return;
        }
        st.clean.scanning = true;
        st.clean.error.clear();
        // la lista de antes se queda mientras se revisa (antes desaparecía y volvía a aparecer); llega la nueva y la cambia
        st.clean.done = None;
        st.clean.confirm = false;
    }
    app.repaint();
    let a = app.clone();
    app.call("cleanup_preview", json!({}), move |st, r| {
        st.clean.scanning = false;
        match r {
            Ok(v) => {
                st.clean.picked = arr(&v, "items").iter().filter(|i| b(i, "default")).map(|i| s(i, "id").to_string()).collect();
                // el logo de cada app cuya caché sale en la lista
                let exes: Vec<(String, String)> = arr(&v, "items").iter().filter_map(|i| owner(s(i, "id")))
                    .map(|e| (e.to_string(), String::new())).collect();
                let a = a.clone();
                std::thread::spawn(move || a.want_meta(exes));
                st.clean.data = Some(v);
            }
            Err(e) => st.clean.error = e,
        }
    });
}

/// La app dueña de cada caché de Limpieza, para enseñar su logo (las de Windows llevan una carpeta).
fn owner(id: &str) -> Option<&'static str> {
    Some(match id {
        "chrome" => "chrome.exe",
        "edge" => "msedge.exe",
        "brave" => "brave.exe",
        "opera" => "opera.exe",
        "firefox" => "firefox.exe",
        "discord" => "discord.exe",
        "spotify" => "spotify.exe",
        "teams" => "ms-teams.exe",
        "steam_web" => "steam.exe",
        "epic_web" => "epicgameslauncher.exe",
        _ => return None,
    })
}

fn chosen<'a>(st: &'a State) -> Vec<&'a Value> {
    st.clean.data.as_ref().map(|d| arr(d, "items")).unwrap_or(&[]).iter().filter(|i| st.clean.picked.contains(s(i, "id"))).collect()
}

fn run_clean(app: &App) {
    let ids: Vec<String> = {
        let mut st = app.st.lock().unwrap();
        if st.clean.job.is_some() {
            return;
        }
        let total: f64 = chosen(&st).iter().map(|i| numz(i, "bytes")).sum();
        st.clean.confirm = false;
        st.clean.done = None;
        st.clean.error.clear();
        st.clean.job = Some(json!({ "pct": 0, "bytes": 0, "total": total }));
        st.clean.picked.iter().cloned().collect()
    };
    app.repaint();
    app.call("cleanup_apply", json!({ "ids": ids }), |st, r| {
        st.clean.job = None;
        match r {
            Ok(res) => {
                // lo limpiado sale de la lista sin volver a medir todo; lo que quedó en uso (o sin permiso) se queda
                let by = res.get("by_id").cloned().unwrap_or(Value::Null);
                if let Some(data) = st.clean.data.as_mut() {
                    let items: Vec<Value> = arr(data, "items")
                        .iter()
                        .filter_map(|i| {
                            let Some(r) = by.get(s(i, "id")) else { return Some(i.clone()) };
                            let left = (numz(i, "bytes") - numz(r, "bytes")).max(0.0);
                            if left > 0.0 && (numz(r, "errors") > 0.0 || numz(r, "files") == 0.0) {
                                let mut j = i.clone();
                                j["bytes"] = json!(left);
                                j["files"] = json!(if numz(r, "errors") > 0.0 { numz(r, "errors") } else { numz(i, "files") });
                                Some(j)
                            } else {
                                None
                            }
                        })
                        .collect();
                    let still: HashSet<String> = items.iter().map(|i| s(i, "id").to_string()).collect();
                    st.clean.picked.retain(|id| still.contains(id));
                    data["items"] = Value::Array(items);
                }
                st.clean.done = Some(res);
            }
            Err(e) => st.clean.error = e,
        }
    });
}

/// cleanup://progress del motor.
pub fn on_progress(st: &mut State, payload: Value) {
    if st.clean.job.is_some() {
        st.clean.job = Some(payload);
    }
}

pub fn render_clean(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<CleanData>();
    let c = &st.clean;
    d.set_min_age(c.data.as_ref().and_then(|x| num(x, "min_age_hours")).unwrap_or(24.0) as f32);
    d.set_error(c.error.clone().into());
    d.set_scanning(c.scanning || (c.data.is_none() && c.error.is_empty()));
    d.set_has_data(c.data.is_some());
    d.set_done(c.done.as_ref().map(|x| {
        let files = numz(x, "files");
        let denied = !arr(x, "admin_denied").is_empty();
        let mut out = if files > 0.0 {
            let (fen, fes) = if files == 1.0 { ("file", "archivo") } else { ("files", "archivos") };
            t(en, &format!("Freed {} in {} {fen}.", fmt_bytes(numz(x, "bytes"), en), fmt_num(files, 0, en)),
                &format!("Liberados {} en {} {fes}.", fmt_bytes(numz(x, "bytes"), en), fmt_num(files, 0, en)))
        } else if !denied {
            t(en, "Nothing could be removed.", "No se pudo borrar nada.")
        } else {
            String::new()
        };
        if denied {
            out += &format!(" {}", t(en, "Windows folders stayed because the Windows prompt was declined: try again and accept it.",
                "Las carpetas de Windows se quedaron porque no se aceptó el aviso de Windows: vuelve a intentarlo y acéptalo."));
        } else if numz(x, "errors") > 0.0 {
            let e = fmt_num(numz(x, "errors"), 0, en);
            out += &format!(" {}", t(en, &format!("{e} were in use and stayed."), &format!("{e} estaban en uso y se quedaron.")));
        }
        out.trim().to_string()
    }).unwrap_or_default().into());
    let busy = c.job.is_some();
    d.set_busy(busy);
    if let Some(j) = &c.job {
        d.set_job_label(if b(j, "measuring") {
            t(en, "Measuring what you picked…", "Midiendo lo elegido…")
        } else if b(j, "admin_wait") {
            t(en, "Accept the Windows prompt (it says “Python”: that's the ZDGE engine) to clean Windows folders…",
                "Acepta el aviso de Windows (sale como «Python»: es el motor de ZDGE) para limpiar sus carpetas…")
        } else {
            t(en, "Cleaning…", "Limpiando…")
        }.into());
        let pct = numz(j, "pct");
        d.set_job_pct((pct / 100.0) as f32);
        d.set_job_pct_text(format!("{}%", pct.round() as i64).into());
        d.set_job_bytes(format!("{} / {}", fmt_bytes(numz(j, "bytes"), en), fmt_bytes(numz(j, "total"), en)).into());
    }
    let items = c.data.as_ref().map(|x| arr(x, "items")).unwrap_or(&[]);
    put!(d, set_items, get_items, 
        items.iter()
            .map(|i| {
                let path = match (s(i, "path"), s(i, "group")) {
                    ("", "browsers") => t(en, "Browser cache", "Caché del navegador"),
                    ("", "apps") => t(en, "App cache", "Caché de app"),
                    (p, _) => p.to_string(),
                };
                let (logo, has_logo) = owner(s(i, "id")).map(|e| icon(st, e)).unwrap_or_default();
                CleanItem {
                    icon: logo,
                    has_icon: has_logo,
                    title: lt(i.get("title"), en).into(),
                    path: path.into(),
                    size: fmt_bytes(numz(i, "bytes"), en).into(),
                    files: format!("{} {}", fmt_num(numz(i, "files"), 0, en),
                                   if numz(i, "files") == 1.0 { t(en, "file", "archivo") } else { t(en, "files", "archivos") }).into(),
                    picked: c.picked.contains(s(i, "id")),
                    recycle: b(i, "recycle"),
                    admin: b(i, "admin"),
                    permanent: s(i, "id") == "recycle_bin",
                }
            })
            .collect(),
    );
    let ch = chosen(st);
    let total: f64 = ch.iter().map(|i| numz(i, "bytes")).sum();
    d.set_confirm(c.confirm);
    let files: f64 = ch.iter().filter(|i| !b(i, "recycle")).map(|i| numz(i, "files")).sum();
    let recycle = ch.iter().any(|i| b(i, "recycle"));
    d.set_confirm_text(t(en,
        &format!("Delete {} files for good?{}", fmt_num(files, 0, en), if recycle { " Old installers go to the Recycle Bin." } else { "" }),
        &format!("¿Borrar {} archivos para siempre?{}", fmt_num(files, 0, en), if recycle { " Los instaladores viejos van a la papelera." } else { "" })).into());
    d.set_clean_button(if busy { t(en, "Cleaning…", "Limpiando…") } else { t(en, &format!("Clean {}", fmt_bytes(total, en)), &format!("Limpiar {}", fmt_bytes(total, en))) }.into());
    d.set_can_clean(!busy && !c.scanning && !ch.is_empty()); // no se limpia con la lista de antes mientras se revisa
}

// ---------------------------------------------------------------- Apps

#[derive(Default)]
pub struct AppsState {
    pub data: Option<Value>,
    pub error: String,
    pub query: String,
    pub sort: i32, // 0 peso · 1 nombre · 2 fecha
    pub confirm: Option<String>,
    pub job: Option<Value>, // {id, name, state, leftovers, removed}
    pub picked: HashSet<String>,
    pub removing: bool,
    pub result: Option<Value>,
    pub sizing_watch: bool,
}

pub fn enter_apps(app: &App) {
    let again = app.st.lock().unwrap().apps.data.as_ref().is_none_or(|d| b(d, "sizing"));
    if again {
        load_apps(app);
    }
}

/// apps_list; mientras el motor siga midiendo tamaños, se vuelve a pedir cada 2,5 s (solo con Apps abierta).
fn load_apps(app: &App) {
    let a = app.clone();
    app.call("apps_list", json!({}), move |st, r| match r {
        Ok(v) => {
            let metas: Vec<(String, Value)> = arr(&v, "apps").iter().filter(|x| x.get("icon").is_some_and(|i| !i.is_null()))
                .map(|x| (format!("app:{}", s(x, "id")), json!({ "icon": x.get("icon") }))).collect();
            let sizing = b(&v, "sizing");
            st.apps.data = Some(v);
            let watch = sizing && !st.apps.sizing_watch;
            if watch {
                st.apps.sizing_watch = true;
            }
            let a = a.clone();
            std::thread::spawn(move || {
                a.store_meta(metas);
                if watch {
                    std::thread::sleep(Duration::from_millis(2500));
                    a.update(|st| st.apps.sizing_watch = false);
                    if a.st.lock().unwrap().route == "apps" {
                        load_apps(&a);
                    }
                }
            });
        }
        Err(e) => st.apps.error = e,
    });
}

/// La lista que se ve: filtrada por la búsqueda y ordenada.
fn shown(st: &State) -> Vec<&Value> {
    let q = st.apps.query.trim().to_lowercase();
    let mut list: Vec<&Value> = st.apps.data.as_ref().map(|d| arr(d, "apps")).unwrap_or(&[]).iter()
        .filter(|a| q.is_empty() || format!("{} {}", s(a, "name"), s(a, "publisher")).to_lowercase().contains(&q))
        .collect();
    match st.apps.sort {
        1 => list.sort_by_key(|a| s(a, "name").to_lowercase()),
        2 => list.sort_by(|a, b| numz(b, "installed").total_cmp(&numz(a, "installed"))),
        _ => list.sort_by(|a, b| num(b, "bytes").unwrap_or(-1.0).total_cmp(&num(a, "bytes").unwrap_or(-1.0))),
    }
    list
}

/// Mientras corre un desinstalador, su estado cada 1,5 s.
fn watch_job(app: App, id: String) {
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(1500));
        let still = app.st.lock().unwrap().apps.job.as_ref().is_some_and(|j| s(j, "id") == id && s(j, "state") == "running");
        if !still {
            return;
        }
        if let Ok(v) = app.invoke("apps_status", json!({ "id": id })) {
            if s(&v, "state") != "running" {
                app.update(|st| {
                    st.apps.picked = arr(&v, "leftovers").iter().map(|l| s(l, "id").to_string()).collect();
                    if let (Some(j), Some(m)) = (st.apps.job.as_mut(), v.as_object()) {
                        for (k, x) in m {
                            j[k] = x.clone();
                        }
                    }
                });
                load_apps(&app);
                return;
            }
        }
    });
}

pub fn bind(ui: &AppWindow, app: &App) {
    let c = ui.global::<CleanData>();
    let a = app.clone();
    c.on_toggle(move |i| {
        a.update(|st| {
            let id = st.clean.data.as_ref().and_then(|d| arr(d, "items").get(i as usize)).map(|x| s(x, "id").to_string());
            if let Some(id) = id {
                if !st.clean.picked.remove(&id) {
                    st.clean.picked.insert(id);
                }
            }
        })
    });
    let a = app.clone();
    c.on_ask(move || a.update(|st| st.clean.confirm = true));
    let a = app.clone();
    c.on_cancel(move || a.update(|st| st.clean.confirm = false));
    let a = app.clone();
    c.on_run(move || run_clean(&a));
    let a = app.clone();
    c.on_rescan(move || scan(&a));

    let d = ui.global::<AppsData>();
    let a = app.clone();
    d.on_query_edited(move |q| a.update(|st| st.apps.query = q.to_string()));
    let a = app.clone();
    d.on_set_sort(move |i| a.update(|st| st.apps.sort = i));
    let a = app.clone();
    d.on_ask(move |i| a.update(|st| st.apps.confirm = shown(st).get(i as usize).map(|x| s(x, "id").to_string())));
    let a = app.clone();
    d.on_cancel(move || a.update(|st| st.apps.confirm = None));
    let a = app.clone();
    d.on_uninstall(move |i| {
        let target = shown(&a.st.lock().unwrap()).get(i as usize).map(|x| (s(x, "id").to_string(), s(x, "name").to_string()));
        let Some((id, name)) = target else { return };
        a.update(|st| {
            st.apps.confirm = None;
            st.apps.result = None;
            st.apps.job = Some(json!({ "id": id, "name": name, "state": "running", "leftovers": [] }));
        });
        watch_job(a.clone(), id.clone());
        a.call("apps_uninstall", json!({ "id": id }), |st, r| {
            let failed = match &r {
                Ok(v) => !b(v, "ok"),
                Err(_) => true,
            };
            if failed {
                if let Some(j) = st.apps.job.as_mut() {
                    j["state"] = json!("failed");
                    if let Err(e) = r {
                        j["error"] = json!(e);
                    }
                }
            }
        });
    });
    let a = app.clone();
    d.on_toggle_left(move |i| {
        a.update(|st| {
            let id = st.apps.job.as_ref().and_then(|j| arr(j, "leftovers").get(i as usize)).map(|l| s(l, "id").to_string());
            if let Some(id) = id {
                if !st.apps.picked.remove(&id) {
                    st.apps.picked.insert(id);
                }
            }
        })
    });
    let a = app.clone();
    d.on_remove_left(move || {
        let (id, ids) = {
            let mut st = a.st.lock().unwrap();
            let Some(id) = st.apps.job.as_ref().map(|j| s(j, "id").to_string()) else { return };
            st.apps.removing = true;
            (id, st.apps.picked.iter().cloned().collect::<Vec<_>>())
        };
        a.repaint();
        a.call("apps_remove_leftovers", json!({ "id": id, "ids": ids }), |st, r| {
            st.apps.removing = false;
            match r {
                Ok(res) => {
                    let done: HashSet<String> = arr(&res, "done").iter().filter_map(|x| x.as_str().map(String::from)).collect();
                    if let Some(j) = st.apps.job.as_mut() {
                        let left: Vec<Value> = arr(j, "leftovers").iter().filter(|l| !done.contains(s(l, "id"))).cloned().collect();
                        j["leftovers"] = Value::Array(left);
                    }
                    st.apps.picked.retain(|p| !done.contains(p));
                    st.apps.result = Some(res);
                }
                Err(e) => st.apps.error = e,
            }
        });
    });
    let a = app.clone();
    d.on_close_job(move || {
        a.update(|st| {
            st.apps.job = None;
            st.apps.result = None;
        })
    });
}

pub fn render_apps(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<AppsData>();
    let p = &st.apps;
    d.set_error(p.error.clone().into());
    d.set_loaded(p.data.is_some());
    d.set_sort(p.sort);
    let all = p.data.as_ref().map(|x| arr(x, "apps")).unwrap_or(&[]);
    let total: f64 = all.iter().map(|a| numz(a, "bytes")).sum();
    let max = all.iter().map(|a| numz(a, "bytes")).fold(1.0, f64::max);
    d.set_count(all.len().to_string().into());
    d.set_total(fmt_bytes(total, en).into());
    d.set_sizing(p.data.as_ref().is_some_and(|x| b(x, "sizing")));
    let running = p.job.as_ref().is_some_and(|j| s(j, "state") == "running");
    d.set_job_running(running);
    put!(d, set_apps, get_apps, 
        shown(st)
            .iter()
            .map(|a| {
                let bytes = num(a, "bytes");
                let (img, has) = icon(st, &format!("app:{}", s(a, "id")));
                let mut sub: Vec<String> = [s(a, "publisher"), s(a, "version")].iter().filter(|x| !x.is_empty()).map(|x| x.to_string()).collect();
                if numz(a, "installed") > 0.0 {
                    sub.push(fmt_date_year(numz(a, "installed"), en));
                }
                AppRow {
                    name: s(a, "name").into(),
                    sub: sub.join(" · ").into(),
                    icon: img,
                    has_icon: has,
                    size: bytes.map(|x| fmt_bytes(x, en)).unwrap_or_else(|| "–".into()).into(),
                    measuring: bytes.is_none() && b(a, "measured"),
                    bar: bytes.map(|x| (x / max * 100.0).max(2.0) / 100.0).unwrap_or(0.0) as f32,
                    critical: s(a, "risk") == "critical",
                    shared: s(a, "risk") == "shared",
                    broken: b(a, "broken"),
                    confirm: p.confirm.as_deref() == Some(s(a, "id")),
                }
            })
            .collect(),
    );

    // desinstalación en curso o terminada
    d.set_job(p.job.is_some());
    let Some(j) = &p.job else { return };
    let name = s(j, "name");
    let state = s(j, "state");
    let removed = b(j, "removed");
    let left = arr(j, "leftovers");
    d.set_job_state(state.into());
    d.set_job_removed(removed);
    d.set_job_title(match state {
        "running" => t(en, &format!("Uninstalling {name}"), &format!("Desinstalando {name}")),
        "failed" => t(en, &format!("Couldn't start the uninstaller of {name}"), &format!("No se pudo abrir el desinstalador de {name}")),
        _ if removed => t(en, &format!("{name} is gone"), &format!("{name} desinstalado")),
        _ => t(en, &format!("{name} is still installed"), &format!("{name} sigue instalado")),
    }.into());
    d.set_job_lead(match state {
        "running" => t(en, "Follow the app's own uninstaller window. When it finishes, ZDGE looks for leftovers.",
            "Sigue la ventana del desinstalador de la app. Cuando termine, ZDGE buscará sus restos."),
        "done" if !removed => t(en, "The uninstaller was closed before finishing. Nothing else was touched.", "El desinstalador se cerró antes de terminar. No se tocó nada más."),
        "done" if left.is_empty() => t(en, "No leftovers found.", "No quedaron restos."),
        "done" => t(en, "These still carry its name. Pick what to remove.", "Esto sigue llevando su nombre. Elige qué quitar."),
        _ => String::new(),
    }.into());
    put!(d, set_leftovers, get_leftovers, 
        left.iter()
            .map(|l| Leftover {
                path: s(l, "path").into(),
                folder: s(l, "kind") == "folder",
                size: if s(l, "kind") == "folder" { fmt_bytes(numz(l, "bytes"), en) } else { t(en, "key", "clave") }.into(),
                picked: p.picked.contains(s(l, "id")),
            })
            .collect(),
    );
    let size: f64 = left.iter().filter(|l| p.picked.contains(s(l, "id"))).map(|l| numz(l, "bytes")).sum();
    d.set_removing(p.removing);
    d.set_remove_button(if p.removing { t(en, "Removing…", "Quitando…") } else { t(en, &format!("Remove leftovers · {}", fmt_bytes(size, en)), &format!("Quitar restos · {}", fmt_bytes(size, en))) }.into());
    d.set_can_remove(!p.removing && !p.picked.is_empty());
    d.set_result(p.result.as_ref().map(|r| {
        let (done, failed) = (arr(r, "done").len(), arr(r, "failed").len());
        let mut out = t(en, &format!("Removed {done}."), &format!("Quitados {done}."));
        if failed > 0 {
            out += &format!(" {}", t(en, &format!("{failed} need administrator rights or are in use."), &format!("{failed} necesitan permisos de administrador o están en uso.")));
        }
        out
    }).unwrap_or_default().into());
}
