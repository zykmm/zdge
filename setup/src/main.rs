// Instalador de ZDGE: ventana transparente propia, instala en Program Files, registra el motor y se desinstala solo.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::io::Write;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use std::{env, fs, thread};
use tauri::{AppHandle, Emitter, Manager};

const NO_WINDOW: u32 = 0x0800_0000;
const DETACHED: u32 = 0x0000_0008;
static PAYLOAD: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));
const PAYLOAD_BYTES: &str = env!("ZDGE_PAYLOAD_BYTES");
const VERSION: &str = env!("CARGO_PKG_VERSION");

#[link(name = "shell32")]
extern "system" {
    fn IsUserAnAdmin() -> i32;
}

/// ¿Corre como administrador? Quien no tiene la contraseña (PC del trabajo, de la escuela, de otro) también puede
/// instalar: el manifiesto pide «highestAvailable», así que sin permisos no sale ningún aviso de contraseña y ZDGE se
/// instala solo para ese usuario.
fn elevated() -> bool {
    // SAFETY: sin argumentos.
    unsafe { IsUserAnAdmin() != 0 }
}

#[link(name = "advapi32")]
extern "system" {
    fn RegGetValueW(hkey: isize, sub: *const u16, value: *const u16, flags: u32, ty: *mut u32, data: *mut u8, len: *mut u32) -> i32;
}

const HKCU: isize = 0x8000_0001u32 as i32 as isize;
const HKLM: isize = 0x8000_0002u32 as i32 as isize;
const UNINSTALL_SUB: &str = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ZDGE";

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

/// Un valor de texto del registro (vista de 64 bits), o None.
fn reg_str(hive: isize, sub: &str, name: &str) -> Option<String> {
    let (sub, name) = (wide(sub), wide(name));
    let mut buf = vec![0u16; 1024];
    let mut len = (buf.len() * 2) as u32;
    // SAFETY: búfer propio con su tamaño en bytes; RRF_RT_REG_SZ | RRF_SUBKEY_WOW6464KEY.
    let rc = unsafe {
        RegGetValueW(hive, sub.as_ptr(), name.as_ptr(), 0x2 | 0x1_0000, std::ptr::null_mut(), buf.as_mut_ptr().cast(), &mut len)
    };
    if rc != 0 {
        return None;
    }
    let n = (len as usize / 2).saturating_sub(1).min(buf.len());
    Some(String::from_utf16_lossy(&buf[..n]).trim_end_matches('\0').to_string())
}

/// Una instalación de ZDGE que ya está en el PC: dónde, si es solo de este usuario y qué versión.
struct Existing {
    dir: PathBuf,
    per_user: bool,
    version: String,
}

/// Las instalaciones que hay (la de todo el PC primero). Solo cuentan las que siguen teniendo ZDGE.exe.
fn existing() -> Vec<Existing> {
    [(HKLM, false), (HKCU, true)]
        .into_iter()
        .filter_map(|(hive, per_user)| {
            let dir = PathBuf::from(reg_str(hive, UNINSTALL_SUB, "InstallLocation")?);
            dir.join("ZDGE.exe").is_file().then(|| Existing {
                dir,
                per_user,
                version: reg_str(hive, UNINSTALL_SUB, "DisplayVersion").unwrap_or_default(),
            })
        })
        .collect()
}

/// ¿Esta carpeta es una instalación solo para el usuario (dentro de %LOCALAPPDATA%)? De eso, y no de con qué permisos
/// corre el instalador, depende dónde van la entrada de «Aplicaciones instaladas» y el acceso del menú Inicio: así un
/// administrador que desinstala una copia de usuario no deja restos.
fn per_user(dir: &Path) -> bool {
    env::var("LOCALAPPDATA")
        .map(|l| dir.to_string_lossy().to_lowercase().starts_with(&l.to_lowercase()))
        .unwrap_or(false)
}

/// La entrada de «Aplicaciones instaladas»: de todo el PC o solo de este usuario.
fn uninstall_key(dir: &Path) -> String {
    format!("{}\\{UNINSTALL_SUB}", if per_user(dir) { "HKCU" } else { "HKLM" })
}

/// El menú Inicio de todos o el de este usuario.
fn start_menu_ps(dir: &Path) -> &'static str {
    if per_user(dir) {
        "(Join-Path ([Environment]::GetFolderPath('Programs')) 'ZDGE.lnk')"
    } else {
        "(Join-Path $env:ProgramData 'Microsoft\\Windows\\Start Menu\\Programs\\ZDGE.lnk')"
    }
}

// ZDGE está instalado para todo el PC y este instalador corre sin administrador: actualizar a otra carpeta dejaría
// dos copias (y la tarea del motor seguiría arrancando la vieja). Hace falta el permiso de administrador.
#[link(name = "wtsapi32")]
extern "system" {
    fn WTSQuerySessionInformationW(server: isize, session: u32, class: i32, buf: *mut *mut u16, len: *mut u32) -> i32;
    fn WTSFreeMemory(p: *mut core::ffi::c_void);
}

#[link(name = "advapi32")]
extern "system" {
    fn GetUserNameW(buf: *mut u16, len: *mut u32) -> i32;
}

fn from_wide(p: *const u16) -> String {
    if p.is_null() {
        return String::new();
    }
    // SAFETY: cadena terminada en 0 que devuelve Windows.
    unsafe {
        let mut n = 0;
        while *p.add(n) != 0 {
            n += 1;
        }
        String::from_utf16_lossy(std::slice::from_raw_parts(p, n))
    }
}

/// Elevado con la contraseña de OTRA cuenta (un usuario estándar escribe la de un administrador en el aviso de UAC):
/// el instalador corre como ese administrador y lo dejaría todo en su perfil (datos, tarea, accesos directos), no en
/// el de quien va a jugar. Devuelve (usuario de la sesión, usuario del proceso) si no coinciden.
fn other_account() -> Option<(String, String)> {
    if !elevated() {
        return None;
    }
    let mut buf: *mut u16 = std::ptr::null_mut();
    let mut len = 0u32;
    // SAFETY: WTS_CURRENT_SERVER_HANDLE (0), WTS_CURRENT_SESSION (u32::MAX), WTSUserName (5); se libera con WTSFreeMemory.
    let session = unsafe {
        if WTSQuerySessionInformationW(0, u32::MAX, 5, &mut buf, &mut len) == 0 {
            return None;
        }
        let s = from_wide(buf);
        WTSFreeMemory(buf.cast());
        s
    };
    let mut name = [0u16; 257];
    let mut n = name.len() as u32;
    // SAFETY: buffer y longitud válidos.
    if unsafe { GetUserNameW(name.as_mut_ptr(), &mut n) } == 0 {
        return None;
    }
    let me = from_wide(name.as_ptr());
    (!session.is_empty() && !me.is_empty() && !session.eq_ignore_ascii_case(&me)).then_some((session, me))
}

fn needs_admin() -> bool {
    mode() == "install" && arg_value("--dir").is_none() && !elevated() && existing().iter().any(|e| !e.per_user)
}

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

/// Con administrador, Program Files: solo un administrador puede cambiar lo que el motor (que corre elevado) ejecuta.
/// Sin él, %LOCALAPPDATA%\Programs\ZDGE, como cualquier app por usuario: el motor corre con sus mismos permisos.
/// Si ZDGE ya está instalado, se actualiza donde está (la copia de todo el PC tiene prioridad).
fn install_dir() -> PathBuf {
    if let Some(d) = arg_value("--dir") {
        return PathBuf::from(d);
    }
    let ex = existing();
    if let Some(m) = ex.iter().find(|e| !e.per_user) {
        if elevated() || is_uninstall() {
            return m.dir.clone();
        }
    }
    if !elevated() {
        if let Some(u) = ex.iter().find(|e| e.per_user) {
            return u.dir.clone();
        }
        if let Ok(d) = env::var("LOCALAPPDATA") {
            return PathBuf::from(d).join("Programs").join("ZDGE");
        }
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

/// Registro de la instalación en %TEMP%\ZDGE-setup.log: si algo falla en otro PC, ahí está el porqué (comando, código
/// de salida y lo que escribió).
fn log_path() -> PathBuf {
    env::temp_dir().join("ZDGE-setup.log")
}

fn log_file() -> Option<fs::File> {
    fs::OpenOptions::new().create(true).append(true).open(log_path()).ok()
}

fn log(msg: &str) {
    if let Some(mut f) = log_file() {
        let t = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let _ = writeln!(f, "[{t}] {msg}");
    }
}

/// Lanza sin ventana, con lo que escriba al registro y con un tiempo máximo: un paso colgado no deja el instalador
/// parado para siempre.
fn run_hidden_for(exe: impl AsRef<Path>, args: &[&str], cwd: Option<&Path>, limit: Duration) -> Result<i32, String> {
    let exe = exe.as_ref();
    let shown: Vec<&str> = args.iter().map(|a| if a.len() > 160 { "<script>" } else { a }).collect();
    log(&format!("> {} {}", exe.display(), shown.join(" ")));
    let mut c = Command::new(exe);
    c.args(args).creation_flags(NO_WINDOW).stdin(Stdio::null()).env("PYTHONIOENCODING", "utf-8");
    match (log_file(), log_file()) {
        (Some(a), Some(b)) => c.stdout(a).stderr(b),
        _ => c.stdout(Stdio::null()).stderr(Stdio::null()),
    };
    if let Some(d) = cwd {
        c.current_dir(d);
    }
    let mut child = c.spawn().map_err(|e| {
        log(&format!("  no arrancó: {e}"));
        format!("{}: {e}", exe.display())
    })?;
    let t0 = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(st)) => {
                let code = st.code().unwrap_or(-1);
                log(&format!("  código {code} ({:.1} s)", t0.elapsed().as_secs_f32()));
                return Ok(code);
            }
            Ok(None) if t0.elapsed() > limit => {
                let _ = child.kill();
                let _ = child.wait();
                log(&format!("  sin respuesta en {} s: cancelado", limit.as_secs()));
                return Ok(-2);
            }
            Ok(None) => thread::sleep(Duration::from_millis(100)),
            Err(e) => return Err(e.to_string()),
        }
    }
}

fn run_hidden(exe: impl AsRef<Path>, args: &[&str], cwd: Option<&Path>) -> Result<i32, String> {
    run_hidden_for(exe, args, cwd, Duration::from_secs(120))
}

/// Repite un paso que puede fallar por casualidad (el antivirus revisando un archivo recién escrito, el Programador
/// de tareas ocupado...). Devuelve el último resultado.
fn retry<T>(what: &str, tries: u32, mut f: impl FnMut() -> Result<T, String>) -> Result<T, String> {
    let mut last = Err(String::new());
    for i in 1..=tries {
        last = f();
        match &last {
            Ok(_) => return last,
            Err(e) => log(&format!("{what}: intento {i}/{tries} falló: {e}")),
        }
        if i < tries {
            thread::sleep(Duration::from_millis(800 * i as u64));
        }
    }
    last
}

#[link(name = "kernel32")]
extern "system" {
    fn MoveFileExW(existing: *const u16, new: *const u16, flags: u32) -> i32;
}

/// Que Windows lo borre al reiniciar (lo que hacen los instaladores con archivos en uso).
fn delete_on_reboot(p: &Path) {
    use std::os::windows::ffi::OsStrExt;
    let w: Vec<u16> = p.as_os_str().encode_wide().chain(Some(0)).collect();
    // MOVEFILE_DELAY_UNTIL_REBOOT
    let ok = unsafe { MoveFileExW(w.as_ptr(), std::ptr::null(), 0x4) } != 0;
    log(&format!("borrar al reiniciar {}: {}", p.display(), if ok { "ok" } else { "no" }));
}

/// Un archivo que no se deja borrar (lo tiene abierto un programa o el antivirus) sí se deja mover dentro del mismo
/// disco, aunque esté en uso: se aparta a «ZDGE.old» junto a la carpeta y se borra al reiniciar. Así la carpeta queda
/// libre y la instalación o desinstalación no fallan por un archivo retenido.
fn evict(file: &Path, dir: &Path) -> bool {
    if fs::remove_file(file).is_ok() || !file.exists() {
        return true;
    }
    let trash = dir.with_file_name("ZDGE.old");
    let _ = fs::create_dir_all(&trash);
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let name = file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let to = trash.join(format!("{nanos}-{name}"));
    match fs::rename(file, &to) {
        Ok(()) => {
            log(&format!("en uso, apartado: {} -> {}", file.display(), to.display()));
            delete_on_reboot(&to);
            delete_on_reboot(&trash);
            true
        }
        Err(e) => {
            log(&format!("no se pudo apartar {}: {e}", file.display()));
            false
        }
    }
}

/// Lo que ni se borra ni se aparta: Windows lo quita al reiniciar (primero los archivos, después las carpetas).
fn delete_tree_on_reboot(dir: &Path) {
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                delete_tree_on_reboot(&p);
            } else {
                delete_on_reboot(&p);
            }
        }
    }
    delete_on_reboot(dir);
}

/// Vacía la carpeta archivo por archivo, apartando los que estén en uso. true si no queda ningún archivo.
fn empty_dir(dir: &Path, root: &Path) -> bool {
    let Ok(rd) = fs::read_dir(dir) else { return true };
    let mut ok = true;
    for e in rd.flatten() {
        let p = e.path();
        if p.is_dir() {
            ok &= empty_dir(&p, root);
            let _ = fs::remove_dir(&p);
        } else {
            if let Ok(m) = p.metadata() {  // un archivo de solo lectura tampoco se deja borrar
                let mut perm = m.permissions();
                #[allow(clippy::permissions_set_readonly_false)]
                perm.set_readonly(false);
                let _ = fs::set_permissions(&p, perm);
            }
            ok &= evict(&p, root);
        }
    }
    ok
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
        let _ = run_hidden_for(&py, &["-B", "zdge.py", "stop"], Some(dir), Duration::from_secs(90));
    }
    // solo lo que se ejecuta desde esta carpeta (no cualquier ZDGE.exe del PC, de otra copia o de otro usuario)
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
        // solo CREATE_NO_WINDOW: con DETACHED_PROCESS Windows lo ignora, cmd queda sin consola y el ping.exe que lanza
        // abre una ventana negra nueva (la que se veía unos segundos al desinstalar)
        .creation_flags(NO_WINDOW)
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

/// ¿Se puede vaciar esta carpeta? Solo si no existe, está vacía o es una instalación de ZDGE (zdge.py junto a ZDGE.exe
/// o runtime). Con `--dir` se puede apuntar a cualquier carpeta: nunca se borra una que tenga archivos de otra cosa, y
/// nunca la raíz de una unidad.
fn owned_dir(dir: &Path) -> bool {
    if dir.parent().map_or(true, |p| p.parent().is_none()) {
        return false; // C:\ o una carpeta directamente en la raíz no
    }
    let Ok(mut it) = fs::read_dir(dir) else { return !dir.exists() };
    if it.next().is_none() {
        return true;
    }
    dir.join("zdge.py").is_file() && (dir.join("ZDGE.exe").is_file() || dir.join("runtime").is_dir())
}

fn guard(dir: &Path) -> Result<(), String> {
    if owned_dir(dir) {
        Ok(())
    } else {
        Err(format!("{} tiene archivos que no son de ZDGE: elige una carpeta vacía", dir.display()))
    }
}

/// Vacía la carpeta para la instalación nueva, sin borrar la carpeta en sí: tras desinstalar suele quedar vacía y
/// retenida por el Explorador o por el borrado diferido (os error 32 al reinstalar). Solo falla si queda un archivo.
fn clear_dir(dir: &Path) -> Result<(), String> {
    if remove_dir_retry(dir).is_ok() {
        return Ok(());
    }
    for i in 0..6 {
        if empty_dir(dir, dir) && !has_files(dir) {
            return Ok(());
        }
        kill_from_dir(dir);
        thread::sleep(Duration::from_millis(300 + 200 * i));
    }
    log(&format!("{} sigue con archivos bloqueados", dir.display()));
    Err("locked".into())
}

fn do_install(r: &Reporter, desktop: bool) -> Result<String, String> {
    let res = install_steps(r, desktop);
    match &res {
        Ok(_) => log("instalación completa"),
        Err(e) => log(&format!("instalación fallida: {e}")),
    }
    res
}

fn install_steps(r: &Reporter, desktop: bool) -> Result<String, String> {
    leave_dir();
    if needs_admin() {
        return Err("admin".into());
    }
    if let Some((session, me)) = other_account() {
        log(&format!("elevado como {me} en la sesión de {session}: no se instala"));
        return Err("account".into());
    }
    let dir = install_dir();
    log(&format!("=== ZDGE {VERSION}: instalar en {} (administrador: {})", dir.display(), elevated()));
    r.step("prepare", 2.0);
    // con un juego abierto también: `zdge stop`/`uninstall` devuelven apps y servicios antes de tocar nada
    stop_previous(&dir);
    // un administrador instala en Program Files: la copia solo de este usuario se retira, no quedan dos ZDGE
    for old in existing().into_iter().filter(|e| e.per_user && e.dir != dir) {
        retire(&old.dir);
    }
    r.step("prepare", 8.0);

    // 1. archivos
    let tmp = env::temp_dir().join(format!("zdge-payload-{}.zip", std::process::id()));
    retry("paquete", 3, || fs::write(&tmp, PAYLOAD).map_err(|e| format!("space:{e}")))?;
    guard(&dir)?;
    save_data(&dir);
    clear_dir(&dir)?;
    retry("carpeta", 3, || fs::create_dir_all(&dir).map_err(|e| e.to_string()))?;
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
    // si el antivirus retiene un archivo recién escrito, tar falla: se vacía la carpeta y se vuelve a descomprimir
    let mut first = true;
    let rc = retry("descomprimir", 3, || {
        if !first {
            kill_from_dir(&dir);
            clear_dir(&dir)?;
            let _ = fs::create_dir_all(&dir);
        }
        first = false;
        match run_hidden_for(&tar, &["-xf", &tmp.to_string_lossy(), "-C", &dir.to_string_lossy()], None, Duration::from_secs(300)) {
            Ok(0) => Ok(()),
            Ok(c) => Err(format!("extract:{c}")),
            Err(e) => Err(format!("extract:{e}")),
        }
    });
    done.store(true, Ordering::Relaxed);
    let _ = watcher.join();
    let _ = fs::remove_file(&tmp);
    rc?;
    r.step("files", 72.0);

    // 2. desinstalador y entrada en Aplicaciones instaladas
    let me = env::current_exe().map_err(|e| e.to_string())?;
    retry("uninstall.exe", 4, || fs::copy(&me, dir.join("uninstall.exe")).map(|_| ()).map_err(|e| e.to_string()))?;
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
        // la entrada de «Aplicaciones instaladas» no impide usar ZDGE: si falla se anota y se sigue (queda uninstall.exe)
        let _ = retry("registro", 3, || match run_hidden(sys32("reg.exe"), &["add", &uninstall_key(&dir), "/v", name, "/t", kind, "/d", &value, "/f"], None) {
            Ok(0) => Ok(()),
            Ok(c) => Err(format!("reg {name}: {c}")),
            Err(e) => Err(e),
        });
    }
    r.step("shortcuts", 80.0);

    // 3. accesos directos
    let mut script = format!(
        "$w = New-Object -ComObject WScript.Shell; \
         $l = $w.CreateShortcut({menu}); \
         $l.TargetPath = {exe}; $l.WorkingDirectory = {dir}; $l.IconLocation = {exe}; $l.Save();",
        menu = start_menu_ps(&dir),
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

    // 4. motor: tarea programada + arranque con Windows. Con administrador, ya aceptado: no sale otro aviso de UAC.
    // Sin él, la tarea corre con los permisos del usuario (zdge.py install lo decide).
    let py = dir.join("runtime").join("python.exe");
    if !py.is_file() {
        return Err("runtime".into());
    }
    // el Programador de tareas a veces está ocupado (actualizaciones de Windows, otro instalador): se reintenta
    retry("motor", 3, || match run_hidden_for(&py, &["-B", "zdge.py", "install"], Some(&dir), Duration::from_secs(90))? {
        0 => Ok(()),
        c => Err(format!("engine:{c}")),
    })?;
    // la app vuelve a la bandeja ya (la instalación la cerró); al actualizar desde la app, la interfaz la reabre
    if !arg("--update") {
        start_tray(&exe);
    }
    r.step("done", 100.0);
    Ok(dir.display().to_string())
}

/// Hasta la 1.2.8, una instalación sin administrador guardaba las partidas dentro de su carpeta, y cada actualización
/// la vaciaba. Antes de vaciarla o retirarla: el historial se copia a %LOCALAPPDATA%\ZDGE\import (el motor lo junta
/// con el suyo al arrancar, migrate.py) y config.json pasa a %LOCALAPPDATA%\ZDGE si allí no hay uno.
fn save_data(dir: &Path) {
    let Some(local) = data_dir() else { return };
    if dir.starts_with(&local) {
        return; // la carpeta de datos misma: nada que salvar
    }
    let src = dir.join("data");
    if src.join("sessions.jsonl").is_file() {
        let t = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let dst = local.join("import").join(format!("install-{t}")).join("data");
        let mut n = 0;
        let mut copy = |from: &Path, to: &Path| {
            if fs::create_dir_all(to.parent().unwrap_or(to)).is_ok() && fs::copy(from, to).is_ok() {
                n += 1;
            }
        };
        copy(&src.join("sessions.jsonl"), &dst.join("sessions.jsonl"));
        for sub in ["reports", "timeline"] {  // las capturas que citan las partidas
            for e in fs::read_dir(src.join(sub)).into_iter().flatten().flatten() {
                if e.path().is_file() {
                    copy(&e.path(), &dst.join(sub).join(e.file_name()));
                }
            }
        }
        log(&format!("historial de {} guardado en {} ({n} archivos)", dir.display(), dst.display()));
    }
    let cfg = dir.join("config.json");
    if cfg.is_file() && !local.join("config.json").exists() {
        let _ = fs::create_dir_all(&local);
        let _ = fs::copy(&cfg, local.join("config.json"));
    }
}

/// Quita una instalación anterior en otra carpeta: restaura, borra sus archivos, su entrada y su acceso directo.
fn retire(dir: &Path) {
    if !owned_dir(dir) {
        log(&format!("no se retira {}: no es una carpeta de ZDGE", dir.display()));
        return;
    }
    log(&format!("retirando la instalación anterior en {}", dir.display()));
    save_data(dir);
    let py = dir.join("runtime").join("python.exe");
    if py.is_file() {
        let _ = run_hidden_for(&py, &["-B", "zdge.py", "uninstall"], Some(dir), Duration::from_secs(90));
    }
    kill_from_dir(dir);
    if remove_dir_retry(dir).is_err() && clear_dir(dir).is_err() {
        delete_tree_on_reboot(dir);
    }
    let _ = run_hidden(sys32("reg.exe"), &["delete", &uninstall_key(dir), "/f"], None);
    let _ = ps(&format!("Remove-Item -LiteralPath {} -ErrorAction SilentlyContinue", start_menu_ps(dir)));
}

/// ZDGE en la bandeja, sin ventana, con los permisos del usuario (nunca los del instalador): con administrador se
/// pide al Explorador que abra un acceso directo con `--start`.
fn start_tray(exe: &Path) {
    if !elevated() {
        let _ = Command::new(exe).arg("--start").creation_flags(NO_WINDOW).spawn();
        return;
    }
    let lnk = env::temp_dir().join("ZDGE-start.lnk");
    let _ = ps(&format!(
        "$l = (New-Object -ComObject WScript.Shell).CreateShortcut({}); $l.TargetPath = {}; $l.Arguments = '--start'; \
         $l.WorkingDirectory = {}; $l.Save()",
        q(&lnk.display().to_string()),
        q(&exe.display().to_string()),
        q(&exe.parent().map(|p| p.display().to_string()).unwrap_or_default()),
    ));
    if lnk.is_file() {
        let _ = Command::new(sys32(r"..\explorer.exe")).arg(&lnk).creation_flags(NO_WINDOW).spawn();
    }
}

fn do_uninstall(r: &Reporter, keep_data: bool) -> Result<String, String> {
    let res = uninstall_steps(r, keep_data);
    match &res {
        Ok(_) => log("desinstalación completa"),
        Err(e) => log(&format!("desinstalación fallida: {e}")),
    }
    res
}

fn uninstall_steps(r: &Reporter, keep_data: bool) -> Result<String, String> {
    leave_dir();
    let dir = install_dir();
    log(&format!("=== ZDGE {VERSION}: desinstalar {}", dir.display()));
    guard(&dir)?;
    r.step("restore", 5.0);
    // con un juego abierto también: `zdge stop`/`uninstall` devuelven apps y servicios antes de tocar nada
    let py = dir.join("runtime").join("python.exe");
    if py.is_file() {
        // quita la tarea y el arranque y restaura cualquier sesión que hubiera quedado a medias
        let _ = run_hidden_for(&py, &["-B", "zdge.py", "uninstall"], Some(&dir), Duration::from_secs(90));
    }
    r.step("stop", 35.0);
    // solo lo que se ejecuta desde esta carpeta (no cualquier ZDGE.exe del PC, de otra copia o de otro usuario)
    kill_from_dir(&dir);
    thread::sleep(Duration::from_millis(500));
    r.step("files", 50.0);
    if keep_data {
        save_data(&dir);
    }
    if remove_dir_retry(&dir).is_err() {
        // lo que siga en uso se aparta y se borra al reiniciar: la desinstalación termina igual
        if clear_dir(&dir).is_err() {
            delete_tree_on_reboot(&dir);
        }
        // todo lo de ZDGE ya se borró y solo queda la carpeta vacía, retenida por otro programa: se termina de
        // desinstalar (accesos directos y registro) y la carpeta se va sola en cuanto la suelte
        remove_dir_later(&dir);
    }
    let _ = ps(&format!(
        "Remove-Item -LiteralPath {} -ErrorAction SilentlyContinue; \
         Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Desktop')) 'ZDGE.lnk') -ErrorAction SilentlyContinue",
        start_menu_ps(&dir)
    ));
    r.step("registry", 80.0);
    let _ = run_hidden(sys32("reg.exe"), &["delete", &uninstall_key(&dir), "/f"], None);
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
        // la versión que se reemplaza, para «Actualizar 1.2.3 → 1.2.4»
        "from": existing().into_iter().find(|e| e.dir == dir).map(|e| e.version).unwrap_or_default(),
        // lanzado por la propia app para actualizarse: instala solo y vuelve a abrir ZDGE
        "auto": arg("--update"),
        "desktop_exists": Path::new(&env::var("USERPROFILE").unwrap_or_default()).join("Desktop").join("ZDGE.lnk").is_file()
            || env::var("OneDrive").is_ok_and(|o| Path::new(&o).join("Desktop").join("ZDGE.lnk").is_file()),
        "needs_admin": needs_admin(),
        "other_account": other_account().map(|(s, _)| s),
        "size_mb": PAYLOAD_BYTES.parse::<u64>().unwrap_or(0) / 1_048_576,
        // solo para capturas del modo demostración: abre directamente una pantalla y un idioma
        "view": if mode() == "demo" { arg_value("--view") } else { None },
        "lang": arg_value("--lang"),
        "log": log_path().display().to_string(),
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
        let _ = Command::new(sys32("cmd.exe")).args(["/c", &cmd]).creation_flags(NO_WINDOW).spawn(); // ver remove_dir_later
    }
}

#[link(name = "shell32")]
extern "system" {
    fn ShellExecuteW(hwnd: isize, op: *const u16, file: *const u16, params: *const u16, dir: *const u16, show: i32) -> isize;
}

/// Un argumento con las reglas de CommandLineToArgvW: el proceso elevado recibe exactamente el mismo argumento (una
/// carpeta que acabe en \ o un " no lo parten en otros).
fn quote_arg(a: &str) -> String {
    if !a.is_empty() && !a.contains([' ', '\t', '\n', '\x0b', '"']) {
        return a.to_string();
    }
    let mut out = String::from("\"");
    let mut slashes = 0;
    for c in a.chars() {
        match c {
            '\\' => slashes += 1,
            '"' => {
                out.extend(std::iter::repeat('\\').take(slashes * 2 + 1));
                out.push('"');
                slashes = 0;
            }
            _ => {
                out.extend(std::iter::repeat('\\').take(slashes));
                out.push(c);
                slashes = 0;
            }
        }
    }
    out.extend(std::iter::repeat('\\').take(slashes * 2));
    out.push('"');
    out
}

/// ZDGE está instalado para todo el PC: este instalador se vuelve a abrir con el aviso de administrador para
/// actualizarlo en su sitio. Si se cancela (sin la contraseña), sigue abierto y explica qué falta.
fn relaunch_elevated() -> bool {
    if !needs_admin() || arg("--no-elevate") {
        return false;
    }
    let Ok(me) = env::current_exe() else { return false };
    let params: Vec<String> = env::args().skip(1).chain(["--no-elevate".to_string()]).map(|a| quote_arg(&a)).collect();
    let (op, file, params) = (wide("runas"), wide(&me.display().to_string()), wide(&params.join(" ")));
    // SAFETY: cadenas terminadas en 0 que viven durante la llamada.
    unsafe { ShellExecuteW(0, op.as_ptr(), file.as_ptr(), params.as_ptr(), std::ptr::null(), 1) > 32 }
}

fn main() {
    if relaunch_from_temp() || relaunch_elevated() {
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

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        let d = env::temp_dir().join(format!("zdge-setup-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn only_empty_or_zdge_folders_are_wiped() {
        let empty = tmp("empty");
        assert!(owned_dir(&empty));
        assert!(owned_dir(&empty.join("missing")));

        let other = tmp("other");
        fs::write(other.join("thesis.docx"), b"x").unwrap();
        assert!(!owned_dir(&other), "una carpeta con archivos ajenos nunca se vacía");
        assert!(guard(&other).is_err());

        let zdge = tmp("zdge");
        fs::write(zdge.join("zdge.py"), b"").unwrap();
        fs::write(zdge.join("ZDGE.exe"), b"").unwrap();
        assert!(owned_dir(&zdge));

        assert!(!owned_dir(Path::new(r"C:\")));
        assert!(!owned_dir(Path::new(r"C:\Windows")));
        for d in [empty, other, zdge] {
            let _ = fs::remove_dir_all(d);
        }
    }

    #[test]
    fn elevated_args_survive_quoting() {
        assert_eq!(quote_arg("--dir"), "--dir");
        assert_eq!(quote_arg(r"C:\Mis juegos\"), r#""C:\Mis juegos\\""#);
        assert_eq!(quote_arg(r#"a"b"#), r#""a\"b""#);
        assert_eq!(quote_arg(""), r#""""#);
    }

    #[test]
    fn same_account_is_not_flagged() {
        // en el PC de pruebas el proceso y la sesión son la misma cuenta (sin elevar, ni se mira)
        assert!(other_account().is_none());
    }

    #[test]
    fn debug_builds_do_not_ask_for_admin() {
        // build.rs: el ejecutable de pruebas es asInvoker; si no, este test ni arrancaría (os error 740)
        assert!(include_str!("../setup.manifest").contains("highestAvailable"));
    }
}
