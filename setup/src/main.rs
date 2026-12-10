// Instalador de ZDGE: ventana transparente propia, instala en Program Files, registra el motor y se desinstala solo.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;
use std::{env, fs, thread};
use tauri::{AppHandle, Emitter, Manager};

const NO_WINDOW: u32 = 0x0800_0000;
const DETACHED: u32 = 0x0000_0008;
static PAYLOAD: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));
const PAYLOAD_BYTES: &str = env!("ZDGE_PAYLOAD_BYTES");
const VERSION: &str = env!("CARGO_PKG_VERSION");
const UNINSTALL_KEY: &str = r"HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\ZDGE";

fn arg(name: &str) -> bool {
    env::args().any(|a| a == name)
}

fn arg_value(name: &str) -> Option<String> {
    let args: Vec<String> = env::args().collect();
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1).cloned())
}

/// Desinstalar: con --uninstall (lo pasa «Aplicaciones instaladas» de Windows) o al abrir a mano el uninstall.exe
/// que queda en la carpeta de ZDGE, que no recibe argumentos.
fn is_uninstall() -> bool {
    arg("--uninstall")
        || env::current_exe()
            .ok()
            .and_then(|p| p.file_stem().map(|s| s.to_string_lossy().eq_ignore_ascii_case("uninstall")))
            .unwrap_or(false)
}

fn mode() -> &'static str {
    if is_uninstall() {
        "uninstall"
    } else if arg("--demo") || PAYLOAD.is_empty() {
        "demo"
    } else {
        "install"
    }
}

/// Siempre Program Files: solo un administrador puede cambiar lo que el motor (que corre elevado) ejecuta.
fn install_dir() -> PathBuf {
    if let Some(d) = arg_value("--dir") {
        return PathBuf::from(d);
    }
    let pf = env::var("ProgramW6432").or_else(|_| env::var("ProgramFiles")).unwrap_or_else(|_| r"C:\Program Files".into());
    PathBuf::from(pf).join("ZDGE")
}

fn data_dir() -> Option<PathBuf> {
    env::var("LOCALAPPDATA").ok().map(|d| PathBuf::from(d).join("ZDGE"))
}

fn sys32(exe: &str) -> PathBuf {
    let root = env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
    PathBuf::from(root).join("System32").join(exe)
}

fn run_hidden(exe: impl AsRef<Path>, args: &[&str], cwd: Option<&Path>) -> Result<i32, String> {
    let mut c = Command::new(exe.as_ref());
    c.args(args).creation_flags(NO_WINDOW);
    if let Some(d) = cwd {
        c.current_dir(d);
    }
    c.status().map(|s| s.code().unwrap_or(-1)).map_err(|e| format!("{}: {e}", exe.as_ref().display()))
}

fn ps(script: &str) -> Result<i32, String> {
    run_hidden(
        sys32(r"WindowsPowerShell\v1.0\powershell.exe"),
        &["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        None,
    )
}

fn q(s: &str) -> String {
    format!("'{}'", s.replace('\'', "''"))
}

fn dir_size(p: &Path) -> u64 {
    let mut total = 0;
    if let Ok(rd) = fs::read_dir(p) {
        for e in rd.flatten() {
            match e.file_type() {
                Ok(t) if t.is_dir() => total += dir_size(&e.path()),
                Ok(_) => total += e.metadata().map(|m| m.len()).unwrap_or(0),
                _ => {}
            }
        }
    }
    total
}

struct Reporter {
    app: AppHandle,
}

impl Reporter {
    fn step(&self, id: &str, pct: f64) {
        let _ = self.app.emit("progress", json!({ "step": id, "pct": pct.clamp(0.0, 100.0) }));
    }
    fn detail(&self, id: &str, pct: f64, detail: &str) {
        let _ = self.app.emit("progress", json!({ "step": id, "pct": pct.clamp(0.0, 100.0), "detail": detail }));
    }
}

fn game_running() -> bool {
    data_dir().map(|d| d.join("data").join("status.json").is_file()).unwrap_or(false)
}

/// Cierra todo lo que corre desde la carpeta de ZDGE (ZDGE.exe, el motor y la interfaz en runtime\pythonw.exe...):
/// mientras uno siga vivo, Windows no deja borrar la carpeta (os error 32). El motor de la tarea programada corre
/// como administrador y no es hijo de ZDGE.exe, así que taskkill /T no lo alcanza.
fn kill_from_dir(dir: &Path) {
    let script = format!(
        r"$d = {}.TrimEnd('\') + '\'; Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -and $_.ExecutablePath.StartsWith($d, [StringComparison]::OrdinalIgnoreCase) -and $_.ProcessId -ne $PID }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}",
        q(&dir.display().to_string())
    );
    let _ = ps(&script);
}

fn stop_previous(dir: &Path) {
    let py = dir.join("runtime").join("python.exe");
    if py.is_file() && dir.join("zdge.py").is_file() {
        // el motor anterior devuelve procesos y servicios a su estado antes de cambiar los archivos
        let _ = run_hidden(&py, &["-B", "zdge.py", "stop"], Some(dir));
    }
    let _ = run_hidden(sys32("taskkill.exe"), &["/F", "/T", "/IM", "ZDGE.exe"], None);
    kill_from_dir(dir);
    thread::sleep(Duration::from_millis(600));
}

/// Ni el instalador ni el desinstalador se quedan «dentro» de la carpeta que van a borrar.
fn leave_dir() {
    let _ = env::set_current_dir(env::temp_dir());
}

/// ¿Queda algún archivo dentro? Una carpeta sin archivos (solo subcarpetas vacías) ya está desinstalada.
fn has_files(dir: &Path) -> bool {
    fs::read_dir(dir)
        .map(|it| it.flatten().any(|e| e.path().is_file() || (e.path().is_dir() && has_files(&e.path()))))
        .unwrap_or(false)
}

/// Borra la carpeta vacía en cuanto la suelte quien la tenga abierta (p. ej. una ventana del Explorador),
/// sin ventanas y aunque este proceso ya haya terminado.
fn remove_dir_later(dir: &Path) {
    // hasta ~1 min: un intento cada 2 s. raw_arg: cmd.exe no entiende las comillas escapadas al estilo de Rust
    let cmd = format!("/c for /l %i in (1,1,30) do (rd \"{0}\" 2>nul & ping 127.0.0.1 -n 3 > nul & if not exist \"{0}\" exit)", dir.display());
    let _ = Command::new(sys32("cmd.exe"))
        .raw_arg(&cmd)
        .current_dir(env::temp_dir())
        .creation_flags(NO_WINDOW | DETACHED)
        .spawn();
}

fn remove_dir_retry(dir: &Path) -> Result<(), String> {
    for i in 0..10 {
        match fs::remove_dir_all(dir) {
            Ok(()) => return Ok(()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Err(e) if i == 9 => return Err(format!("{}: {e}", dir.display())),
            Err(_) => thread::sleep(Duration::from_millis(400)),
        }
    }
    Ok(())
}

/// Vacía la carpeta para la instalación nueva, sin borrar la carpeta en sí: tras desinstalar suele quedar vacía y
/// retenida por el Explorador o por el borrado diferido (os error 32 al reinstalar). Solo falla si queda un archivo.
fn clear_dir(dir: &Path) -> Result<(), String> {
    if remove_dir_retry(dir).is_ok() {
        return Ok(());
    }
    for i in 0..10 {
        if let Ok(it) = fs::read_dir(dir) {
            for e in it.flatten() {
                let p = e.path();
                let _ = if p.is_dir() { fs::remove_dir_all(&p) } else { fs::remove_file(&p) };
            }
        }
        if !has_files(dir) {
            return Ok(());
        }
        if i < 9 {
            kill_from_dir(dir);
            thread::sleep(Duration::from_millis(500));
        }
    }
    Err(format!("{}: hay un programa usando archivos de esta carpeta. Reinicia el PC y vuelve a instalar.", dir.display()))
}

fn do_install(r: &Reporter, desktop: bool) -> Result<String, String> {
    leave_dir();
    let dir = install_dir();
    r.step("prepare", 2.0);
    if game_running() {
        return Err("game".into());
    }
    stop_previous(&dir);
    r.step("prepare", 8.0);

    // 1. archivos
    let tmp = env::temp_dir().join(format!("zdge-payload-{}.zip", std::process::id()));
    fs::write(&tmp, PAYLOAD).map_err(|e| e.to_string())?;
    clear_dir(&dir)?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let total: u64 = PAYLOAD_BYTES.parse().unwrap_or(0).max(1);
    let done = Arc::new(AtomicBool::new(false));
    let watcher = {
        let (done, dir, app) = (done.clone(), dir.clone(), r.app.clone());
        thread::spawn(move || {
            let r = Reporter { app };
            while !done.load(Ordering::Relaxed) {
                let got = dir_size(&dir);
                let mb = got as f64 / 1_048_576.0;
                r.detail("files", 10.0 + 62.0 * (got as f64 / total as f64).min(1.0), &format!("{mb:.0} MB"));
                thread::sleep(Duration::from_millis(120));
            }
        })
    };
    let tar = sys32("tar.exe");
    let rc = run_hidden(&tar, &["-xf", &tmp.to_string_lossy(), "-C", &dir.to_string_lossy()], None);
    done.store(true, Ordering::Relaxed);
    let _ = watcher.join();
    let _ = fs::remove_file(&tmp);
    match rc {
        Ok(0) => {}
        Ok(c) => return Err(format!("tar.exe: {c}")),
        Err(e) => return Err(e),
    }
    r.step("files", 72.0);

    // 2. desinstalador y entrada en Aplicaciones instaladas
    let me = env::current_exe().map_err(|e| e.to_string())?;
    fs::copy(&me, dir.join("uninstall.exe")).map_err(|e| e.to_string())?;
    let exe = dir.join("ZDGE.exe");
    let kb = (dir_size(&dir) / 1024).to_string();
    let uninst = format!("\"{}\" --uninstall", dir.join("uninstall.exe").display());
    for (name, kind, value) in [
        ("DisplayName", "REG_SZ", "ZDGE".to_string()),
        ("DisplayVersion", "REG_SZ", VERSION.to_string()),
        ("Publisher", "REG_SZ", "ZDGE contributors".to_string()),
        ("DisplayIcon", "REG_SZ", exe.display().to_string()),
        ("InstallLocation", "REG_SZ", dir.display().to_string()),
        ("UninstallString", "REG_SZ", uninst.clone()),
        ("QuietUninstallString", "REG_SZ", uninst),
        ("URLInfoAbout", "REG_SZ", "https://github.com/zykmm/zdge".to_string()),
        ("NoModify", "REG_DWORD", "1".to_string()),
        ("NoRepair", "REG_DWORD", "1".to_string()),
        ("EstimatedSize", "REG_DWORD", kb),
    ] {
        run_hidden(sys32("reg.exe"), &["add", UNINSTALL_KEY, "/v", name, "/t", kind, "/d", &value, "/f"], None)?;
    }
    r.step("shortcuts", 80.0);

    // 3. accesos directos
    let mut script = format!(
        "$w = New-Object -ComObject WScript.Shell; \
         $l = $w.CreateShortcut((Join-Path $env:ProgramData 'Microsoft\\Windows\\Start Menu\\Programs\\ZDGE.lnk')); \
         $l.TargetPath = {exe}; $l.WorkingDirectory = {dir}; $l.IconLocation = {exe}; $l.Save();",
        exe = q(&exe.display().to_string()),
        dir = q(&dir.display().to_string()),
    );
    if desktop {
        script.push_str(&format!(
            " $d = $w.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'ZDGE.lnk')); \
             $d.TargetPath = {exe}; $d.WorkingDirectory = {dir}; $d.IconLocation = {exe}; $d.Save();",
            exe = q(&exe.display().to_string()),
            dir = q(&dir.display().to_string()),
        ));
    }
    let _ = ps(&script);
    r.step("engine", 86.0);

    // 4. motor: tarea programada + arranque con Windows. Ya somos administrador: no sale otro aviso de UAC.
    let py = dir.join("runtime").join("python.exe");
    if !py.is_file() {
        return Err("runtime".into());
    }
    let code = run_hidden(&py, &["-B", "zdge.py", "install"], Some(&dir))?;
    if code != 0 {
        return Err(format!("engine:{code}"));
    }
    r.step("done", 100.0);
    Ok(dir.display().to_string())
}

fn do_uninstall(r: &Reporter, keep_data: bool) -> Result<String, String> {
    leave_dir();
    let dir = install_dir();
    r.step("restore", 5.0);
    if game_running() {
        return Err("game".into());
    }
    let py = dir.join("runtime").join("python.exe");
    if py.is_file() {
        // quita la tarea y el arranque y restaura cualquier sesión que hubiera quedado a medias
        let _ = run_hidden(&py, &["-B", "zdge.py", "uninstall"], Some(&dir));
    }
    r.step("stop", 35.0);
    let _ = run_hidden(sys32("taskkill.exe"), &["/F", "/T", "/IM", "ZDGE.exe"], None);
    kill_from_dir(&dir);
    thread::sleep(Duration::from_millis(500));
    r.step("files", 50.0);
    if let Err(e) = remove_dir_retry(&dir) {
        if has_files(&dir) {
            return Err(e);
        }
        // todo lo de ZDGE ya se borró y solo queda la carpeta vacía, retenida por otro programa: se termina de
        // desinstalar (accesos directos y registro) y la carpeta se va sola en cuanto la suelte
        remove_dir_later(&dir);
    }
    let _ = ps(
        "Remove-Item -LiteralPath (Join-Path $env:ProgramData 'Microsoft\\Windows\\Start Menu\\Programs\\ZDGE.lnk') -ErrorAction SilentlyContinue; \
         Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Desktop')) 'ZDGE.lnk') -ErrorAction SilentlyContinue",
    );
    r.step("registry", 80.0);
    let _ = run_hidden(sys32("reg.exe"), &["delete", UNINSTALL_KEY, "/f"], None);
    if !keep_data {
        if let Some(d) = data_dir() {
            let _ = remove_dir_retry(&d);
        }
    }
    r.step("done", 100.0);
    Ok(dir.display().to_string())
}

/// Demostración: los mismos pasos y tiempos parecidos, sin tocar el sistema.
fn do_demo(r: &Reporter, uninstall: bool) -> Result<String, String> {
    let steps: &[(&str, f64, u64)] = if uninstall {
        &[("restore", 30.0, 900), ("stop", 45.0, 500), ("files", 80.0, 1400), ("registry", 95.0, 500)]
    } else {
        &[("prepare", 8.0, 700), ("files", 72.0, 0), ("shortcuts", 80.0, 500), ("engine", 96.0, 1600)]
    };
    let mut last = 0.0;
    for &(id, to, ms) in steps {
        if id == "files" && !uninstall {
            for i in 0..=60 {
                let p = last + (to - last) * (i as f64 / 60.0);
                r.detail(id, p, &format!("{:.0} MB", 61.4 * i as f64 / 60.0));
                thread::sleep(Duration::from_millis(45));
            }
        } else {
            r.step(id, last + 1.0);
            thread::sleep(Duration::from_millis(ms));
            r.step(id, to);
        }
        last = to;
    }
    r.step("done", 100.0);
    Ok(install_dir().display().to_string())
}

#[tauri::command]
fn info() -> Value {
    let dir = install_dir();
    json!({
        "mode": mode(),
        "demo_of": if is_uninstall() { "uninstall" } else { "install" },
        "version": VERSION,
        "dir": dir.display().to_string(),
        "upgrade": dir.join("ZDGE.exe").is_file(),
        "size_mb": PAYLOAD_BYTES.parse::<u64>().unwrap_or(0) / 1_048_576,
        // solo para capturas del modo demostración: abre directamente una pantalla y un idioma
        "view": if mode() == "demo" { arg_value("--view") } else { None },
        "lang": arg_value("--lang"),
    })
}

#[tauri::command]
async fn install(app: AppHandle, desktop: bool) -> Result<String, String> {
    let r = Reporter { app };
    tauri::async_runtime::spawn_blocking(move || if mode() == "demo" { do_demo(&r, false) } else { do_install(&r, desktop) })
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn uninstall(app: AppHandle, keep_data: bool) -> Result<String, String> {
    let r = Reporter { app };
    let demo = arg("--demo");
    tauri::async_runtime::spawn_blocking(move || if demo { do_demo(&r, true) } else { do_uninstall(&r, keep_data) })
        .await
        .map_err(|e| e.to_string())?
}

/// Abre ZDGE sin heredar los permisos de administrador del instalador (lo lanza el Explorador del usuario).
#[tauri::command]
fn launch() {
    let exe = install_dir().join("ZDGE.exe");
    if exe.is_file() && mode() != "demo" {
        let _ = Command::new(sys32(r"..\explorer.exe")).arg(&exe).creation_flags(NO_WINDOW).spawn();
    }
}

#[tauri::command]
fn open_repo() {
    let _ = Command::new(sys32(r"..\explorer.exe")).arg("https://github.com/zykmm/zdge").creation_flags(NO_WINDOW).spawn();
}

/// El desinstalador no puede borrar la carpeta desde la que corre: se copia a %TEMP% y sigue desde ahí.
fn relaunch_from_temp() -> bool {
    if !is_uninstall() || arg("--dir") {
        return false;
    }
    let Ok(me) = env::current_exe() else { return false };
    let Some(dir) = me.parent() else { return false };
    if !dir.join("zdge.py").is_file() {
        return false;
    }
    let copy = env::temp_dir().join(format!("zdge-uninstall-{}.exe", std::process::id()));
    if fs::copy(&me, &copy).is_err() {
        return false;
    }
    let mut c = Command::new(&copy);
    // la copia NO puede heredar la carpeta de trabajo: al abrir uninstall.exe es la propia carpeta de ZDGE, y un
    // proceso «dentro» de una carpeta impide borrarla (os error 32 con la carpeta ya vacía)
    c.current_dir(env::temp_dir());
    c.args(["--uninstall", "--dir", &dir.display().to_string(), "--cleanup-self"]);
    if arg("--demo") {
        c.arg("--demo");
    }
    c.creation_flags(DETACHED).spawn().is_ok()
}

fn schedule_self_delete() {
    if let Ok(me) = env::current_exe() {
        let cmd = format!("ping 127.0.0.1 -n 3 > nul & del /f /q \"{}\"", me.display());
        let _ = Command::new(sys32("cmd.exe")).args(["/c", &cmd]).creation_flags(NO_WINDOW | DETACHED).spawn();
    }
}

fn main() {
    if relaunch_from_temp() {
        return;
    }
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![info, install, uninstall, launch, open_repo])
        .setup(|app| {
            // la página se muestra sola cuando ha pintado; esto es solo por si el WebView tarda
            let w = app.get_webview_window("main").expect("main");
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(2500));
                let _ = w.show();
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("ZDGE Setup")
        .run(|_, e| {
            if let tauri::RunEvent::Exit = e {
                if arg("--cleanup-self") {
                    schedule_self_delete();
                }
            }
        });
}
