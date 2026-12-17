//! El motor de ZDGE (ui_server.py) en modo solo datos: lo lanza esta ventana, oculto, en un puerto libre de 127.0.0.1
//! con un token aleatorio, y le habla por HTTP local igual que lo hacía la página web. Sin dependencias: HTTP/1.1
//! mínimo sobre TcpStream (peticiones pequeñas, siempre a 127.0.0.1).
use std::collections::hash_map::RandomState;
use std::hash::{BuildHasher, Hasher};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant, SystemTime};

use serde_json::Value;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const BELOW_NORMAL_PRIORITY_CLASS: u32 = 0x0000_4000;

#[derive(Clone)]
pub struct Engine {
    pub port: u16,
    pub token: String,
}

/// Carpeta de ZDGE: la primera que contenga ui_server.py subiendo desde el .exe.
pub fn zdge_root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut d = exe.parent();
    while let Some(dir) = d {
        if dir.join("ui_server.py").is_file() {
            return Some(dir.to_path_buf());
        }
        d = dir.parent();
    }
    None
}

#[link(name = "bcrypt")]
extern "system" {
    fn BCryptGenRandom(alg: isize, buf: *mut u8, len: u32, flags: u32) -> i32;
}

/// La llave de la API local: 32 bytes del generador criptográfico de Windows (BCRYPT_USE_SYSTEM_PREFERRED_RNG).
fn token() -> String {
    let mut buf = [0u8; 32];
    // SAFETY: buf vive durante la llamada y su longitud es la que se pasa.
    let ok = unsafe { BCryptGenRandom(0, buf.as_mut_ptr(), buf.len() as u32, 2) } == 0;
    if !ok {
        // sin el generador de Windows (no debería pasar): lo de antes, mezclado con la dirección de pila
        for (i, chunk) in buf.chunks_mut(8).enumerate() {
            let mut h = RandomState::new().build_hasher();
            h.write_usize(i);
            h.write_u128(SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0));
            h.write_usize(chunk.as_ptr() as usize);
            chunk.copy_from_slice(&h.finish().to_le_bytes());
        }
    }
    buf.iter().map(|b| format!("{b:02x}")).collect()
}

fn free_port() -> std::io::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

/// Lanza el motor. pythonw del propio ZDGE (runtime\) o, en desarrollo, el Python del sistema. Nunca abre ventanas.
pub fn start(root: &PathBuf) -> Result<(Engine, Child), String> {
    let port = free_port().map_err(|e| format!("Sin puerto libre: {e}"))?;
    let tok = token();
    let script = root.join("ui_server.py");
    let bundled = root.join("runtime").join("pythonw.exe");
    let candidates: Vec<PathBuf> = if bundled.is_file() {
        vec![bundled]
    } else if crate::desktop::protected(root) {
        // instalación en Archivos de programa sin su runtime: nunca el primer python.exe del PATH (lo puede poner
        // cualquier programa del usuario delante); solo un .venv dentro de la carpeta protegida
        vec![root.join(".venv/Scripts/pythonw.exe")]
    } else {
        vec![root.join(".venv/Scripts/pythonw.exe"), "pythonw".into(), "python".into(), "py".into()]
    };
    let mut last = String::from("no hay Python");
    for exe in candidates {
        match Command::new(&exe)
            .arg(&script)
            .args(["--no-window", "--watchdog", "--api-only", "--port", &port.to_string()])
            .current_dir(root)
            .env("ZDGE_UI_TOKEN", &tok)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
            .spawn()
        {
            Ok(child) => return Ok((Engine { port, token: tok }, child)),
            Err(e) => last = format!("{}: {e}", exe.display()),
        }
    }
    Err(format!("No se pudo lanzar Python ({last}). Instala Python 3 y vuelve a abrir ZDGE."))
}

impl Engine {
    /// Espera a que el motor conteste (arranca en 1-3 s; hasta 40 s en un PC cargado).
    pub fn wait_ready(&self, child: &mut Child) -> Result<(), String> {
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(40) {
            if let Ok(Some(status)) = child.try_wait() {
                return Err(format!("El motor de ZDGE se cerró al arrancar ({status})."));
            }
            if self.request_for("POST", "/ping", b"{}", Duration::from_secs(5)).is_ok() {
                return Ok(());
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        Err("El motor de ZDGE no respondió a tiempo.".into())
    }

    // El motor exige «Host: 127.0.0.1:<puerto>» (contra DNS rebinding) y el token en X-ZDGE.
    fn request(&self, method: &str, path: &str, body: &[u8]) -> Result<Vec<u8>, String> {
        self.request_for(method, path, body, Duration::from_secs(120))
    }

    /// Con un tiempo máximo propio: las consultas de cada pocos segundos no esperan 2 minutos a un motor colgado.
    fn request_for(&self, method: &str, path: &str, body: &[u8], limit: Duration) -> Result<Vec<u8>, String> {
        let mut s = TcpStream::connect_timeout(&std::net::SocketAddr::from(([127, 0, 0, 1], self.port)), Duration::from_secs(5))
            .map_err(|e| e.to_string())?;
        s.set_read_timeout(Some(limit)).ok();
        s.set_write_timeout(Some(Duration::from_secs(10))).ok();
        let head = format!(
            "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-ZDGE: {}\r\nContent-Type: application/json\r\n\
             Content-Length: {}\r\nConnection: close\r\n\r\n",
            self.port,
            self.token,
            body.len()
        );
        s.write_all(head.as_bytes()).and_then(|_| s.write_all(body)).map_err(|e| e.to_string())?;
        let mut raw = Vec::new();
        s.read_to_end(&mut raw).map_err(|e| e.to_string())?;
        let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or("respuesta sin cabeceras")?;
        let status = std::str::from_utf8(&raw[..split]).unwrap_or("").split(' ').nth(1).unwrap_or("").to_string();
        if status != "200" {
            return Err(format!("HTTP {status}"));
        }
        Ok(raw[split + 4..].to_vec())
    }

    /// Lo mismo que invoke() de la página: POST /invoke/<cmd> con JSON; devuelve `result` o el error del motor.
    pub fn invoke(&self, cmd: &str, args: Value) -> Result<Value, String> {
        self.invoke_for(cmd, args, Duration::from_secs(120))
    }

    /// invoke() para las consultas periódicas (estado, PC en directo, actividad): 15 s como mucho.
    pub fn poll(&self, cmd: &str, args: Value) -> Result<Value, String> {
        self.invoke_for(cmd, args, Duration::from_secs(15))
    }

    fn invoke_for(&self, cmd: &str, args: Value, limit: Duration) -> Result<Value, String> {
        let body = self.request_for("POST", &format!("/invoke/{cmd}"), args.to_string().as_bytes(), limit)?;
        let v: Value = serde_json::from_slice(&body).map_err(|e| e.to_string())?;
        if let Some(e) = v.get("error") {
            return Err(e.as_str().map(String::from).unwrap_or_else(|| e.to_string()));
        }
        Ok(v.get("result").cloned().unwrap_or(Value::Null))
    }

    /// Bytes de una ruta del motor (iconos de juegos: /icon/<id>.png?t=...).
    pub fn get(&self, path: &str) -> Result<Vec<u8>, String> {
        self.request("GET", path, b"")
    }
}

impl Engine {
    /// Los avisos del motor (/events, text/event-stream): llama a `f(evento, datos)` por cada uno hasta que se corte.
    pub fn listen(&self, mut f: impl FnMut(&str, Value)) -> Result<(), String> {
        use std::io::BufRead;
        let mut s = TcpStream::connect(("127.0.0.1", self.port)).map_err(|e| e.to_string())?;
        let head = format!(
            "GET /events HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-ZDGE: {}\r\nAccept: text/event-stream\r\nConnection: keep-alive\r\n\r\n",
            self.port, self.token
        );
        s.write_all(head.as_bytes()).map_err(|e| e.to_string())?;
        let mut r = std::io::BufReader::new(s);
        let mut line = String::new();
        // cabeceras
        loop {
            line.clear();
            if r.read_line(&mut line).map_err(|e| e.to_string())? == 0 {
                return Err("sin respuesta".into());
            }
            if line.starts_with("HTTP/") && !line.contains(" 200") {
                return Err(line.trim().to_string());
            }
            if line == "\r\n" || line == "\n" {
                break;
            }
        }
        loop {
            line.clear();
            if r.read_line(&mut line).map_err(|e| e.to_string())? == 0 {
                return Ok(());
            }
            if let Some(data) = line.trim_end().strip_prefix("data: ") {
                if let Ok(v) = serde_json::from_str::<Value>(data) {
                    let ev = v.get("event").and_then(Value::as_str).unwrap_or("").to_string();
                    f(&ev, v.get("payload").cloned().unwrap_or(Value::Null));
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn tokens_are_long_and_unique() {
        let (a, b) = (super::token(), super::token());
        assert_eq!(a.len(), 64);
        assert_ne!(a, b);
    }
}
