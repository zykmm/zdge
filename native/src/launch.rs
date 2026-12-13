//! «Jugar»: abre un juego como lo haría su acceso directo, con los permisos del usuario. El motor (games.launch_plan)
//! dice cómo: un enlace de su tienda (steam://, com.epicgames.launcher://, uplay://, shell:AppsFolder\...) o un .exe
//! con sus argumentos (Riot Client --launch-product=valorant). Un juego abierto como administrador molesta a los
//! antitrampas y a las tiendas: si esta ventana estuviera elevada, lo abre el Explorador, que nunca lo está.
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;

const NO_WINDOW: u32 = 0x0800_0000;

#[link(name = "shell32")]
extern "system" {
    fn ShellExecuteW(hwnd: isize, op: *const u16, file: *const u16, params: *const u16, dir: *const u16, show: i32) -> isize;
}

type Handle = *mut core::ffi::c_void;

#[link(name = "advapi32")]
extern "system" {
    fn OpenProcessToken(process: Handle, access: u32, token: *mut Handle) -> i32;
    fn GetTokenInformation(token: Handle, class: u32, info: *mut u32, len: u32, ret: *mut u32) -> i32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentProcess() -> Handle;
    fn CloseHandle(h: Handle) -> i32;
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// ¿Esta ventana corre como administrador?
pub fn elevated() -> bool {
    unsafe {
        let mut token: Handle = std::ptr::null_mut();
        if OpenProcessToken(GetCurrentProcess(), 0x0008 /* TOKEN_QUERY */, &mut token) == 0 {
            return false;
        }
        let (mut val, mut len) = (0u32, 0u32);
        let ok = GetTokenInformation(token, 20 /* TokenElevation */, &mut val, 4, &mut len) != 0;
        CloseHandle(token);
        ok && val != 0
    }
}

fn explorer() -> PathBuf {
    PathBuf::from(std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into())).join("explorer.exe")
}

fn ps_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "''"))
}

/// Abre `target` (enlace o .exe) con `args` en `cwd`. Err con un motivo legible si Windows no pudo.
pub fn open(kind: &str, target: &str, args: &str, cwd: &str) -> Result<(), String> {
    if target.is_empty() || kind == "none" {
        return Err("nothing to open".into());
    }
    let shell_uri = target.to_ascii_lowercase().starts_with("shell:");
    if elevated() || shell_uri {
        if args.is_empty() {
            // el Explorador abre enlaces y programas con los permisos del escritorio, no los de esta ventana
            return Command::new(explorer()).arg(target).creation_flags(NO_WINDOW).spawn().map(|_| ()).map_err(|e| e.to_string());
        }
        // con argumentos (Riot Client): un acceso directo temporal que abre el Explorador
        let lnk = std::env::temp_dir().join("ZDGE-play.lnk");
        let script = format!(
            "$l = (New-Object -ComObject WScript.Shell).CreateShortcut({}); $l.TargetPath = {}; $l.Arguments = {}; \
             $l.WorkingDirectory = {}; $l.Save()",
            ps_quote(&lnk.display().to_string()), ps_quote(target), ps_quote(args), ps_quote(cwd)
        );
        let ok = Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", &script])
            .creation_flags(NO_WINDOW)
            .status()
            .is_ok_and(|s| s.success());
        if !ok || !lnk.is_file() {
            return Err("shortcut".into());
        }
        return Command::new(explorer()).arg(&lnk).creation_flags(NO_WINDOW).spawn().map(|_| ()).map_err(|e| e.to_string());
    }
    let (op, file, params, dir) = (wide("open"), wide(target), wide(args), wide(cwd));
    let r = unsafe {
        ShellExecuteW(
            0,
            op.as_ptr(),
            file.as_ptr(),
            if args.is_empty() { std::ptr::null() } else { params.as_ptr() },
            if cwd.is_empty() { std::ptr::null() } else { dir.as_ptr() },
            1, // SW_SHOWNORMAL
        )
    };
    match r {
        r if r > 32 => Ok(()),
        2 | 3 => Err("not_found".into()),        // el programa o su carpeta ya no están
        5 => Err("denied".into()),               // el antivirus o una directiva lo impidió
        31 => Err("no_handler".into()),          // nadie abre ese tipo de enlace: falta la tienda
        r => Err(format!("error {r}")),
    }
}
