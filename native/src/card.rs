//! `ZDGE.exe --card <activity.jsonl> <desde>`: la tarjeta de unos segundos al abrir un juego. Lo lanza el motor.
//! El porcentaje sale de lo que el motor ya hizo (sus líneas de activity.jsonl), no de un temporizador: si algo no se
//! pudo hacer, no se cuenta. Nunca roba el foco ni los clics: el juego sigue delante y recibiendo ratón y teclado.
use std::collections::HashSet;
use std::io::{Read, Seek, SeekFrom};
use std::path::PathBuf;
use std::time::{Duration, Instant};

use serde_json::Value;
use slint::ComponentHandle;

use crate::{BoostCard, CardLine, OsdLine, OsdPanel};

const STEPS: f32 = 5.0; // prioridad, RAM, procesos apartados, medición de FPS, servicios
const QUIET: Duration = Duration::from_millis(4500); // sin pasos nuevos tanto tiempo: ya está todo
const MAX: Duration = Duration::from_secs(8); // a los 8 s se da por terminado lo que haya
const FADE: (f32, f32) = (2.3, 2.45); // segundos tras el 100 %: card.slint ya subió y se desvaneció; aquí solo se cierra

#[derive(Default, Debug, PartialEq)]
pub struct Progress {
    pub game: String,
    pub prio: Option<bool>, // Some(true): subida; Some(false): juego con antitrampas, se fijó al abrirlo
    pub ram_mb: Option<i64>,
    pub procs: HashSet<String>, // cada proceso apartado una vez (por pid), como cuenta Inicio
    pub names: HashSet<String>, // las apps distintas a las que pertenecen
    pub measure: bool,
    pub svc_wait: Option<(i64, i64)>, // (segundos, cuántos)
    pub svc: i64,
    lines: usize,
}

impl Progress {
    pub fn feed(&mut self, ev: &Value) {
        self.lines += 1;
        let name = ev.get("name").and_then(Value::as_str).unwrap_or("");
        let n = |k: &str| ev.get(k).and_then(Value::as_i64).unwrap_or(0);
        match ev.get("kind").and_then(Value::as_str).unwrap_or("") {
            "start" => self.game = pretty(name),
            "prio" | "prio_launch" | "prio_next" => self.prio = Some(true),
            "anticheat" | "prio_denied" => self.prio = self.prio.or(Some(false)),
            "ram" => self.ram_mb = Some(n("mb")),
            "app" | "frozen" | "voice" => {
                let id = ev.get("pid").and_then(Value::as_i64).map(|p| p.to_string()).unwrap_or(format!("#{}", self.lines));
                self.procs.insert(id);
                if !name.is_empty() {
                    self.names.insert(name.to_lowercase());
                }
            }
            "measure" => self.measure = true,
            "svc_wait" => self.svc_wait = Some((n("seconds"), n("n"))),
            "svc" if ev.get("result").and_then(Value::as_str) == Some("stopped") => self.svc += 1,
            _ => {}
        }
    }

    pub fn done(&self) -> f32 {
        [self.prio.is_some(), self.ram_mb.is_some(), !self.procs.is_empty(), self.measure, self.svc > 0 || self.svc_wait.is_some()]
            .iter()
            .filter(|x| **x)
            .count() as f32
    }

    fn procs_text(&self, en: bool) -> String {
        let n = self.names.len();
        let apps = if n == 1 { "1 app".to_string() } else { format!("{n} apps") };
        match (en, n) {
            (true, 0) => "background processes set aside".into(),
            (true, _) => format!("background processes set aside ({apps})"),
            (false, 0) => "procesos de fondo apartados".into(),
            (false, _) => format!("procesos de fondo apartados ({apps})"),
        }
    }

    /// «OPTIMIZANDO Valorant» y después cada paso hecho, en el orden en que pasan, como (cifra, resto). Las cifras
    /// siguen subiendo en su línea (procesos que se apartan) sin volver a rodar.
    pub fn lines(&self, en: bool) -> Vec<(String, String)> {
        let t = |a: &str, b: &str| if en { a.to_string() } else { b.to_string() };
        let game = if self.game.is_empty() { t("your game", "tu juego") } else { self.game.clone() };
        let mut out = vec![(game.to_uppercase(), t("ZDGE optimizing your match", "ZDGE optimizando tu partida"))];
        match self.prio {
            Some(true) => out.push((t("HIGH", "ALTA"), if en { format!("priority for {game}") } else { format!("prioridad para {game}") })),
            Some(false) => out.push((t("ANTI-CHEAT", "ANTITRAMPAS"), t("priority set at launch", "prioridad al abrir el juego"))),
            None => {}
        }
        match self.ram_mb {
            Some(mb) if mb >= 64 => out.push((mem(mb, en), t("of RAM freed", "de RAM liberada"))),
            Some(_) => out.push(("RAM".into(), t("ready: nothing to free", "lista: no hacía falta liberar"))),
            None => {}
        }
        if !self.procs.is_empty() {
            out.push((self.procs.len().to_string(), self.procs_text(en)));
        }
        if self.measure {
            out.push(("FPS".into(), t("real measurement running", "medición real en marcha")));
        }
        if self.svc > 0 {
            out.push((self.svc.to_string(), t("services paused (Update, downloads)", "servicios en pausa (Update, descargas)")));
        } else if let Some((s, _)) = self.svc_wait.filter(|w| w.1 > 0) {
            out.push(("UPDATE".into(), if en { format!("and downloads paused in {s} s") } else { format!("y descargas: en pausa en {s} s") }));
        }
        out
    }

    /// Al llegar al 100 %: «LISTO» y lo que se hizo, en una línea.
    pub fn summary(&self, en: bool) -> (String, String) {
        let ram = self.ram_mb.filter(|m| *m >= 64).map(|m| mem(m, en));
        let n = self.procs.len();
        let what = match (n, ram) {
            (0, Some(r)) => if en { format!("{r} of RAM freed") } else { format!("{r} de RAM liberada") },
            (0, None) => if en { "go play".into() } else { "a jugar".into() },
            (n, Some(r)) => if en { format!("{n} processes set aside · {r} freed") } else { format!("{n} procesos apartados · {r} liberada") },
            (n, None) => if en { format!("{n} processes set aside") } else { format!("{n} procesos apartados") },
        };
        (if en { "READY".into() } else { "LISTO".into() }, what)
    }
}

fn mem(mb: i64, en: bool) -> String {
    let gb = format!("{:.1}", mb as f64 / 1024.0);
    if mb >= 1024 { format!("{} GB", if en { gb } else { gb.replace('.', ",") }) } else { format!("{mb} MB") }
}

fn pretty(exe: &str) -> String {
    let base = exe.rsplit_once('.').map(|(a, _)| a).unwrap_or(exe).replace("-Win64-Shipping", "").replace('_', " ");
    match base.to_lowercase().replace(' ', "").as_str() {
        "fortniteclient" => "Fortnite".into(),
        "valorant" => "Valorant".into(),
        "left4dead2" => "Left 4 Dead 2".into(),
        "javaw" => "Minecraft".into(),
        "cs2" => "Counter-Strike 2".into(),
        "r5apex" => "Apex Legends".into(),
        "project8" | "deadlock" => "Deadlock".into(),
        _ => base,
    }
}

// ---------------------------------------------------------------- ventana
//
// La tarjeta pinta sus propios píxeles (renderizador de software de Slint, sin GPU) con transparencia por píxel
// (UpdateLayeredWindow): bordes suaves y un aura de luz que se mezclan de verdad con el juego. Dibuja un fotograma cada
// 8 ms como mucho (120 por segundo, con un temporizador de alta resolución) y duerme entre medias. Un hilo aparte es
// dueño de la ventana y la mantiene delante del juego (window_thread).

use slint::platform::software_renderer::{MinimalSoftwareWindow, PremultipliedRgbaColor, RepaintBufferType};
use std::cell::Cell;
use std::rc::Rc;

type Hwnd = *mut core::ffi::c_void;

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct Rect { l: i32, t: i32, r: i32, b: i32 }
#[repr(C)]
struct Point { x: i32, y: i32 }
#[repr(C)]
struct Size { cx: i32, cy: i32 }
#[repr(C)]
struct Blend { op: u8, flags: u8, alpha: u8, format: u8 }
#[repr(C)]
#[derive(Default)]
struct MonitorInfo { size: u32, monitor: Rect, work: Rect, flags: u32 }
#[repr(C)]
struct BitmapInfo { size: u32, width: i32, height: i32, planes: u16, bits: u16, compression: u32, image: u32, xppm: i32, yppm: i32, used: u32, important: u32, colors: u32 }
#[repr(C)]
struct Msg { hwnd: Hwnd, message: u32, wparam: usize, lparam: isize, time: u32, pt: Point, private: u32 }
type WndProc = unsafe extern "system" fn(Hwnd, u32, usize, isize) -> isize;
type WinEventProc = unsafe extern "system" fn(Hwnd, u32, Hwnd, i32, i32, u32, u32);
#[repr(C)]
struct WndClass { style: u32, proc_: WndProc, cls_extra: i32, wnd_extra: i32, instance: Hwnd, icon: Hwnd, cursor: Hwnd, brush: Hwnd, menu: *const u16, name: *const u16 }

#[link(name = "user32")]
extern "system" {
    fn EnumWindows(cb: extern "system" fn(Hwnd, isize) -> i32, l: isize) -> i32;
    fn GetWindowThreadProcessId(hwnd: Hwnd, pid: *mut u32) -> u32;
    fn IsWindowVisible(hwnd: Hwnd) -> i32;
    fn IsIconic(hwnd: Hwnd) -> i32;
    fn GetWindow(hwnd: Hwnd, cmd: u32) -> Hwnd;
    fn GetWindowRect(hwnd: Hwnd, r: *mut Rect) -> i32;
    fn GetClientRect(hwnd: Hwnd, r: *mut Rect) -> i32;
    fn ClientToScreen(hwnd: Hwnd, p: *mut Point) -> i32;
    fn MonitorFromWindow(hwnd: Hwnd, flags: u32) -> Hwnd;
    fn MonitorFromPoint(p: Point, flags: u32) -> Hwnd;
    fn GetMonitorInfoW(mon: Hwnd, info: *mut MonitorInfo) -> i32;
    fn SetWindowPos(hwnd: Hwnd, after: Hwnd, x: i32, y: i32, cx: i32, cy: i32, flags: u32) -> i32;
    fn GetDpiForWindow(hwnd: Hwnd) -> u32;
    fn GetDpiForSystem() -> u32;
    fn SetProcessDpiAwarenessContext(ctx: isize) -> i32;
    fn RegisterClassW(c: *const WndClass) -> u16;
    fn CreateWindowExW(ex: u32, class: *const u16, title: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32,
                       parent: Hwnd, menu: Hwnd, inst: Hwnd, param: *mut core::ffi::c_void) -> Hwnd;
    fn DefWindowProcW(h: Hwnd, m: u32, w: usize, l: isize) -> isize;
    fn DestroyWindow(h: Hwnd) -> i32;
    fn PeekMessageW(m: *mut Msg, h: Hwnd, min: u32, max: u32, remove: u32) -> i32;
    fn TranslateMessage(m: *const Msg) -> i32;
    fn DispatchMessageW(m: *const Msg) -> isize;
    fn UpdateLayeredWindow(h: Hwnd, dst_dc: Hwnd, dst: *const Point, size: *const Size, src_dc: Hwnd, src: *const Point,
                           key: u32, blend: *const Blend, flags: u32) -> i32;
    fn GetDC(h: Hwnd) -> Hwnd;
    fn MsgWaitForMultipleObjects(n: u32, handles: *const Hwnd, all: i32, ms: u32, mask: u32) -> u32;
    fn SetWinEventHook(min: u32, max: u32, module: Hwnd, cb: WinEventProc, pid: u32, tid: u32, flags: u32) -> Hwnd;
    fn UnhookWinEvent(h: Hwnd) -> i32;
    fn ShowWindowAsync(h: Hwnd, cmd: i32) -> i32;
    fn ReleaseDC(h: Hwnd, dc: Hwnd) -> i32;
    fn GetForegroundWindow() -> Hwnd;
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateCompatibleDC(dc: Hwnd) -> Hwnd;
    fn CreateDIBSection(dc: Hwnd, bi: *const BitmapInfo, usage: u32, bits: *mut *mut u32, section: Hwnd, offset: u32) -> Hwnd;
    fn SelectObject(dc: Hwnd, obj: Hwnd) -> Hwnd;
    fn DeleteObject(obj: Hwnd) -> i32;
    fn DeleteDC(dc: Hwnd) -> i32;
}

#[link(name = "kernel32")]
extern "system" {
    fn CreateEventW(attrs: *const core::ffi::c_void, manual: i32, initial: i32, name: *const u16) -> *mut core::ffi::c_void;
    fn GetLastError() -> u32;
    fn GetModuleHandleW(name: *const u16) -> Hwnd;
    fn GetCurrentProcess() -> Hwnd;
    fn CreateWaitableTimerExW(attrs: *const core::ffi::c_void, name: *const u16, flags: u32, access: u32) -> Hwnd;
    fn SetWaitableTimer(timer: Hwnd, due: *const i64, period: i32, cb: *const core::ffi::c_void, arg: *const core::ffi::c_void, resume: i32) -> i32;
    fn CloseHandle(h: Hwnd) -> i32;
    fn WaitForSingleObject(h: Hwnd, ms: u32) -> u32;
    fn SetThreadPriority(thread: Hwnd, priority: i32) -> i32;
    fn GetCurrentThread() -> Hwnd;
    fn SetPriorityClass(process: Hwnd, class: u32) -> i32;
}

/// Un fotograma cada 8 ms como mucho (≈120 por segundo; algo menos que 8,33 para no perder un refresco a 120 Hz).
const FRAME: Duration = Duration::from_micros(7_800);
const W: f64 = 600.0; // tamaño lógico de la ventana de card.slint
const OPEN: f64 = 520.0; // ancho de la píldora abierta

/// La ventana principal del juego: la visible, sin dueño, más grande de su proceso.
fn game_window(pid: u32) -> Option<Hwnd> {
    struct Find { pid: u32, best: Option<(Hwnd, i64)> }
    extern "system" fn cb(h: Hwnd, l: isize) -> i32 {
        // SAFETY: l es el &mut Find de abajo, vivo durante EnumWindows; h es una ventana que da el sistema.
        unsafe {
            let f = &mut *(l as *mut Find);
            let mut pid = 0u32;
            GetWindowThreadProcessId(h, &mut pid);
            if pid == f.pid && IsWindowVisible(h) != 0 && GetWindow(h, 4).is_null() {
                let mut r = Rect::default();
                GetWindowRect(h, &mut r);
                let area = if IsIconic(h) != 0 { 1 } else { (r.r - r.l) as i64 * (r.b - r.t) as i64 };
                if f.best.is_none_or(|(_, a)| area > a) {
                    f.best = Some((h, area));
                }
            }
        }
        1
    }
    if pid == 0 {
        return None;
    }
    let mut f = Find { pid, best: None };
    // SAFETY: el callback solo usa &mut f mientras dura la llamada.
    unsafe { EnumWindows(cb, &mut f as *mut Find as isize) };
    f.best.map(|b| b.0)
}

fn work_area(mon: Hwnd) -> Option<Rect> {
    let mut mi = MonitorInfo { size: std::mem::size_of::<MonitorInfo>() as u32, ..Default::default() };
    // SAFETY: mi con su tamaño puesto, como pide GetMonitorInfoW.
    (!mon.is_null() && unsafe { GetMonitorInfoW(mon, &mut mi) } != 0).then_some(mi.work)
}

/// Dónde va la píldora, en píxeles físicos: (x, y de la ventana, ancho abierto en px lógicos).
/// - Juego en ventana (Minecraft): arriba al centro de su ventana, tan ancha como quepa.
/// - Pantalla completa: arriba al centro de esa pantalla (su ventana la ocupa entera).
/// - Juego minimizado (Alt+Tab desde pantalla completa) o sin ventana aún: arriba al centro del monitor donde estaba.
fn place(game: Option<Hwnd>, last_mon: &mut Hwnd, scale: f64) -> (i32, i32, f64) {
    // SAFETY: llamadas de consulta sobre ventanas y monitores que da el sistema; los búferes son nuestros.
    unsafe {
        if let Some(g) = game {
            *last_mon = MonitorFromWindow(g, 2);
            if IsIconic(g) == 0 {
                let mut c = Rect::default();
                let mut o = Point { x: 0, y: 0 };
                if GetClientRect(g, &mut c) != 0 && ClientToScreen(g, &mut o) != 0 && c.r > 200 && c.b > 120 {
                    let cx = o.x + c.r / 2;
                    let wmax = (c.r as f64 / scale - 40.0).clamp(260.0, OPEN);
                    return (cx - (W * scale / 2.0) as i32, o.y + (4.0 * scale) as i32, wmax);
                }
            }
        }
        if last_mon.is_null() {
            *last_mon = MonitorFromPoint(Point { x: 0, y: 0 }, 1);
        }
        let r = work_area(*last_mon).unwrap_or(Rect { l: 0, t: 0, r: 1920, b: 1040 });
        ((r.l + r.r) / 2 - (W * scale / 2.0) as i32, r.t + (4.0 * scale) as i32, OPEN)
    }
}

/// ¿Hay una ventana visible encima de la tarjeta que la tape? (solo se recorren las que están por encima en el orden
/// de Windows: con la tarjeta «siempre encima», son pocas)
fn covered(h: Hwnd) -> bool {
    // SAFETY: consultas de ventanas que da el sistema; búferes propios.
    unsafe {
        let mut me = Rect::default();
        GetWindowRect(h, &mut me);
        let mut w = GetWindow(h, 3); // GW_HWNDPREV: la de justo encima
        let mut n = 0;
        while !w.is_null() && n < 64 {
            let mut r = Rect::default();
            if IsWindowVisible(w) != 0 && IsIconic(w) == 0 && GetWindowRect(w, &mut r) != 0
                && r.l < me.r && r.r > me.l && r.t < me.b && r.b > me.t {
                return true;
            }
            w = GetWindow(w, 3);
            n += 1;
        }
        false
    }
}

/// El lienzo de la ventana por capas: un mapa de bits BGRA premultiplicado que Windows mezcla con lo que hay debajo.
struct Surface { dc: Hwnd, bmp: Hwnd, old: Hwnd, bits: *mut u32, w: i32, h: i32 }

impl Surface {
    fn new(w: i32, h: i32) -> Option<Surface> {
        let bi = BitmapInfo { size: 40, width: w, height: -h, planes: 1, bits: 32, compression: 0, image: 0, xppm: 0, yppm: 0, used: 0, important: 0, colors: 0 };
        let mut bits = std::ptr::null_mut();
        // SAFETY: DC y DIB propios; `bits` apunta a w*h píxeles de 32 bits mientras viva el DIB (lo libera Drop).
        unsafe {
            let screen = GetDC(std::ptr::null_mut());
            let dc = CreateCompatibleDC(screen);
            let bmp = CreateDIBSection(screen, &bi, 0, &mut bits, std::ptr::null_mut(), 0);
            ReleaseDC(std::ptr::null_mut(), screen);
            if dc.is_null() || bmp.is_null() || bits.is_null() {
                return None;
            }
            let old = SelectObject(dc, bmp);
            Some(Surface { dc, bmp, old, bits, w, h })
        }
    }

    fn copy(&self, px: &[PremultipliedRgbaColor]) {
        // SAFETY: el DIB tiene exactamente w*h píxeles, como `px`.
        let out = unsafe { std::slice::from_raw_parts_mut(self.bits, (self.w * self.h) as usize) };
        for (o, c) in out.iter_mut().zip(px) {
            *o = (c.alpha as u32) << 24 | (c.red as u32) << 16 | (c.green as u32) << 8 | c.blue as u32;
        }
    }

    fn present(&self, h: Hwnd, x: i32, y: i32, alpha: u8) {
        let blend = Blend { op: 0, flags: 0, alpha, format: 1 }; // AC_SRC_OVER con alfa por píxel
        // SAFETY: ventana y DC propios.
        unsafe {
            UpdateLayeredWindow(h, std::ptr::null_mut(), &Point { x, y }, &Size { cx: self.w, cy: self.h }, self.dc,
                                &Point { x: 0, y: 0 }, 0, &blend, 2); // ULW_ALPHA
        }
    }
}

impl Drop for Surface {
    fn drop(&mut self) {
        // SAFETY: objetos creados en new().
        unsafe {
            SelectObject(self.dc, self.old);
            DeleteObject(self.bmp);
            DeleteDC(self.dc);
        }
    }
}

struct CardPlatform { window: Rc<MinimalSoftwareWindow>, t0: Instant }

impl slint::platform::Platform for CardPlatform {
    fn create_window_adapter(&self) -> Result<Rc<dyn slint::platform::WindowAdapter>, slint::PlatformError> {
        Ok(self.window.clone())
    }
    fn duration_since_start(&self) -> Duration {
        self.t0.elapsed()
    }
}

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

/// La ventana de la tarjeta (la usa la llamada de los avisos de Windows, que no recibe datos propios).
static CARD: AtomicUsize = AtomicUsize::new(0);
static CARD_SHOWN: AtomicBool = AtomicBool::new(false);

/// Vuelve delante si algo la tapa. Desde el hilo de la ventana, así no espera a nadie.
fn keep_on_top() {
    let h = CARD.load(Ordering::Relaxed) as Hwnd;
    if !h.is_null() && CARD_SHOWN.load(Ordering::Relaxed) && covered(h) {
        // SAFETY: nuestra ventana; HWND_TOPMOST, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE (el juego conserva el foco).
        unsafe { SetWindowPos(h, -1isize as Hwnd, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010) };
    }
}

unsafe extern "system" fn on_win_event(_hook: Hwnd, _ev: u32, _hwnd: Hwnd, _obj: i32, _child: i32, _thread: u32, _time: u32) {
    keep_on_top();
}

/// El hilo dueño de la ventana: no dibuja nada, solo la mantiene delante. Windows le avisa al instante cuando otra
/// ventana pasa al primer plano (un clic en el juego, Alt+Tab) y, para lo demás (un juego que se pone «siempre encima»),
/// por si acaso, lo comprueba cada 4 ms (un refresco a 240 Hz) con un temporizador de alta resolución. Así la tarjeta no parpadea nunca.
/// El dibujo (UpdateLayeredWindow) lo hace el hilo principal sobre esta misma ventana.
fn window_thread(x: i32, y: i32, w: i32, h: i32, game: u32, quit: std::sync::Arc<AtomicBool>, ready: std::sync::mpsc::Sender<usize>) {
    let hwnd = create_window(x, y, w, h);
    CARD.store(hwnd as usize, Ordering::Relaxed);
    let _ = ready.send(hwnd as usize);
    if hwnd.is_null() {
        return;
    }
    // SAFETY: llamadas Win32 sobre objetos de este hilo; se liberan al salir.
    unsafe {
        SetThreadPriority(GetCurrentThread(), 2); // THREAD_PRIORITY_HIGHEST: reacciona antes del siguiente refresco
        // EVENT_SYSTEM_FOREGROUND (un clic en el juego, Alt+Tab), de todos los procesos, y EVENT_OBJECT_REORDER solo
        // del proceso del juego (de todos llegaban miles por segundo y gastaban CPU). Sin inyectar nada: OUTOFCONTEXT.
        let hooks = [
            SetWinEventHook(0x0003, 0x0003, std::ptr::null_mut(), on_win_event, 0, 0, 0),
            if game != 0 { SetWinEventHook(0x8004, 0x8004, std::ptr::null_mut(), on_win_event, game, 0, 0) } else { std::ptr::null_mut() },
        ];
        // CREATE_WAITABLE_TIMER_HIGH_RESOLUTION: un tic cada 4 ms de verdad (sin él, Windows redondea a 15,6 ms)
        let timer = CreateWaitableTimerExW(std::ptr::null(), std::ptr::null(), 0x2, 0x1F_0003);
        let due: i64 = -40_000; // 4 ms, en unidades de 100 ns (negativo = relativo)
        if !timer.is_null() {
            SetWaitableTimer(timer, &due, 4, std::ptr::null(), std::ptr::null(), 0);
        }
        let mut msg = Msg { hwnd: std::ptr::null_mut(), message: 0, wparam: 0, lparam: 0, time: 0, pt: Point { x: 0, y: 0 }, private: 0 };
        while !quit.load(Ordering::Relaxed) {
            let n = if timer.is_null() { 0 } else { 1 };
            MsgWaitForMultipleObjects(n, &timer, 0, if timer.is_null() { 2 } else { 100 }, 0x04FF); // QS_ALLINPUT
            while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, 1) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            keep_on_top();
        }
        for hk in hooks {
            if !hk.is_null() {
                UnhookWinEvent(hk);
            }
        }
        if !timer.is_null() {
            CloseHandle(timer);
        }
        CARD.store(0, Ordering::Relaxed);
        DestroyWindow(hwnd);
    }
}

/// Ventana sin marco, por capas: los clics la atraviesan, nunca se activa, siempre encima, fuera de la barra de tareas.
fn create_window(x: i32, y: i32, w: i32, h: i32) -> Hwnd {
    let class: Vec<u16> = "ZDGE.Card".encode_utf16().chain([0]).collect();
    // SAFETY: clase y ventana propias; DefWindowProcW como procedimiento.
    unsafe {
        let inst = GetModuleHandleW(std::ptr::null());
        let wc = WndClass { style: 0, proc_: DefWindowProcW, cls_extra: 0, wnd_extra: 0, instance: inst, icon: std::ptr::null_mut(),
                            cursor: std::ptr::null_mut(), brush: std::ptr::null_mut(), menu: std::ptr::null(), name: class.as_ptr() };
        RegisterClassW(&wc);
        const EX: u32 = 0x0008_0000 | 0x0000_0020 | 0x0800_0000 | 0x0000_0008 | 0x0000_0080; // LAYERED|TRANSPARENT|NOACTIVATE|TOPMOST|TOOLWINDOW
        CreateWindowExW(EX, class.as_ptr(), class.as_ptr(), 0x8000_0000, x, y, w, h, std::ptr::null_mut(), std::ptr::null_mut(), inst,
                        std::ptr::null_mut()) // WS_POPUP
    }
}

fn lang_en() -> bool {
    crate::app::prefs_dir()
        .and_then(|d| std::fs::read_to_string(d.join("lang")).ok())
        .map(|s| s.trim() == "en")
        .unwrap_or(false)
}

pub fn run(activity: Option<String>, since: Option<String>, game_pid: Option<String>) -> i32 {
    let Some(path) = activity.map(PathBuf::from) else { return 2 };
    let since: f64 = since.and_then(|s| s.parse().ok()).unwrap_or(0.0);
    // una sola tarjeta a la vez (dos juegos seguidos, o el motor que se reinicia)
    let name: Vec<u16> = "Local\\ZDGE-card".encode_utf16().chain([0]).collect();
    // SAFETY: nombre terminado en 0; el handle vive lo que el proceso. Píxeles físicos en cada monitor (PMv2).
    unsafe {
        let h = CreateEventW(std::ptr::null(), 0, 0, name.as_ptr());
        if !h.is_null() && GetLastError() == 183 {
            return 0;
        }
        SetProcessDpiAwarenessContext(-4);
        // el juego primero: la tarjeta solo usa la CPU que le sobra
        SetPriorityClass(GetCurrentProcess(), 0x4000); // BELOW_NORMAL_PRIORITY_CLASS
    }
    let pid: u32 = game_pid.and_then(|s| s.parse().ok()).unwrap_or(0);
    let mut last_mon: Hwnd = std::ptr::null_mut();
    // SAFETY: consulta sin argumentos.
    let sys_scale = unsafe { GetDpiForSystem() }.max(96) as f64 / 96.0;
    let (x, y, wmax0) = place(game_window(pid), &mut last_mon, sys_scale);
    let size = |scale: f64| ((W * scale).round() as i32, (130.0 * scale).round() as i32);
    let (pw, ph) = size(sys_scale);
    let win_quit = std::sync::Arc::new(AtomicBool::new(false));
    let (tx, rx) = std::sync::mpsc::channel();
    let win_thread = {
        let q = win_quit.clone();
        std::thread::spawn(move || window_thread(x, y, pw, ph, pid, q, tx))
    };
    let hwnd = rx.recv().unwrap_or(0) as Hwnd;
    if hwnd.is_null() {
        return 3;
    }
    // SAFETY: nuestra ventana.
    let mut scale = unsafe { GetDpiForWindow(hwnd) }.max(96) as f64 / 96.0;

    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    if slint::platform::set_platform(Box::new(CardPlatform { window: window.clone(), t0: Instant::now() })).is_err() {
        return 3;
    }
    let Ok(ui) = BoostCard::new() else { return 3 };
    let en = lang_en();
    ui.set_wmax(wmax0 as f32);
    let set_scale = |s: f64| {
        let (w, h) = size(s);
        window.dispatch_event(slint::platform::WindowEvent::ScaleFactorChanged { scale_factor: s as f32 });
        window.set_size(slint::PhysicalSize::new(w as u32, h as u32));
        (Surface::new(w, h), vec![PremultipliedRgbaColor::default(); (w * h) as usize])
    };
    let (mut surface, mut buf) = set_scale(scale);
    let _ = ui.show();

    let quit = Rc::new(Cell::new(false));
    let alpha = Rc::new(Cell::new(255u8));
    let pos = Rc::new(Cell::new((x, y)));
    let want_scale = Rc::new(Cell::new(scale));

    let mut prog = Progress::default();
    let mut fpos = 0u64;
    let t0 = Instant::now();
    let mut complete_at: Option<Instant> = None;
    let mut shown_lines: Vec<(String, String)> = Vec::new();
    let mut last_change = Instant::now();
    let mut done_at: Option<Instant> = None;
    let mut placed_at = Instant::now();
    let w = ui.as_weak();
    let (q, a, ps, ws) = (quit.clone(), alpha.clone(), pos.clone(), want_scale.clone());
    let timer = slint::Timer::default();
    // este temporizador solo lee el motor y coloca la ventana: el movimiento lo dibuja Slint a cada fotograma
    timer.start(slint::TimerMode::Repeated, Duration::from_millis(33), move || {
        let Some(ui) = w.upgrade() else { return };
        // sigue a la ventana del juego (se mueve, cambia de tamaño, se minimiza con Alt+Tab), 5 veces por segundo
        if placed_at.elapsed() > Duration::from_millis(200) {
            placed_at = Instant::now();
            // SAFETY: nuestra ventana, viva.
            let s = unsafe { GetDpiForWindow(hwnd) }.max(96) as f64 / 96.0;
            let (nx, ny, wmax) = place(game_window(pid), &mut last_mon, s);
            ui.set_wmax(wmax as f32);
            ws.set(s);
            ps.set((nx, ny)); // la posición la aplica cada fotograma UpdateLayeredWindow; el orden, el hilo de la ventana
        }
        // líneas nuevas del motor
        if let Ok(mut f) = std::fs::File::open(&path) {
            let len = f.metadata().map(|m| m.len()).unwrap_or(0);
            if len < fpos {
                fpos = 0;
            }
            if len > fpos && f.seek(SeekFrom::Start(fpos)).is_ok() {
                let mut text = String::new();
                if f.read_to_string(&mut text).is_ok() {
                    let before = (prog.done(), prog.procs.len());
                    // solo líneas completas: la última puede estar a medio escribir
                    let complete = text.rfind('\n').map(|i| i + 1).unwrap_or(0);
                    for line in text[..complete].lines() {
                        if let Ok(ev) = serde_json::from_str::<Value>(line) {
                            if ev.get("t").and_then(Value::as_f64).unwrap_or(0.0) >= since - 2.0 {
                                prog.feed(&ev);
                            }
                        }
                    }
                    fpos += complete as u64;
                    if (prog.done(), prog.procs.len()) != before {
                        last_change = Instant::now();
                    }
                }
            }
        }
        let t = t0.elapsed();
        let quiet = last_change.elapsed() > QUIET && t > Duration::from_secs(2);
        let complete = prog.done() >= STEPS || quiet || t > MAX;
        // el porcentaje arranca cuando la píldora ya está abierta
        let target = if t.as_secs_f32() < 0.9 { 0.0 } else if complete { 100.0 } else { (prog.done() / STEPS * 100.0).min(96.0) };
        ui.set_target(target);
        if target >= 100.0 && complete_at.is_none() {
            complete_at = Some(Instant::now());
        }
        // la animación del 100 % (650 ms en card.slint) termina antes de empezar el cierre
        if done_at.is_none() && complete_at.is_some_and(|c| c.elapsed() > Duration::from_millis(750)) {
            done_at = Some(Instant::now());
            ui.set_done(true);
        }
        let end = done_at.map(|d| d.elapsed().as_secs_f32());
        let mut lines = prog.lines(en);
        if end.is_some() {
            lines.push(prog.summary(en));
        }
        if lines != shown_lines {
            ui.set_lines(super::pages::model(lines.iter().map(|(big, small)| CardLine { big: big.into(), small: small.into() }).collect()));
            ui.set_idx(lines.len() as i32 - 1);
            shown_lines = lines;
        }
        if let Some(e) = end {
            if e > FADE.0 {
                a.set(((1.0 - (e - FADE.0) / (FADE.1 - FADE.0)).clamp(0.0, 1.0) * 255.0) as u8);
            }
            if e > FADE.1 + 0.05 {
                q.set(true);
            }
        }
        if t > MAX + Duration::from_secs(6) {
            q.set(true);
        }
    });

    let mut shown = false;
    let mut last_frame = Instant::now() - FRAME;
    // SAFETY: CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS; se cierra al salir.
    let frame_timer = unsafe { CreateWaitableTimerExW(std::ptr::null(), std::ptr::null(), 0x2, 0x1F_0003) };
    let mut last = (0, 0, 0u8);
    let mut msg = Msg { hwnd: std::ptr::null_mut(), message: 0, wparam: 0, lparam: 0, time: 0, pt: Point { x: 0, y: 0 }, private: 0 };
    while !quit.get() {
        // SAFETY: bombeo de mensajes de este hilo.
        unsafe {
            while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, 1) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        if (want_scale.get() - scale).abs() > 0.01 {
            scale = want_scale.get();
            (surface, buf) = set_scale(scale);
        }
        slint::platform::update_timers_and_animations();
        let Some(surf) = surface.as_ref() else { break };
        // como mucho FRAME (120 por segundo): igual de fluido a la vista y la mitad de CPU que a 240, que un juego
        // limitado por la CPU sí nota. Entre medias solo se espera al siguiente refresco.
        // como mucho FRAME (120 por segundo): se duerme de verdad hasta el siguiente fotograma con un temporizador de
        // alta resolución. (DwmFlush volvía al instante con la pantalla quieta y el bucle daba vueltas gastando CPU.)
        let left = FRAME.saturating_sub(last_frame.elapsed());
        if !left.is_zero() {
            if frame_timer.is_null() {
                std::thread::sleep(left);
            } else {
                let due = -((left.as_micros() as i64) * 10); // unidades de 100 ns, relativo
                // SAFETY: temporizador propio.
                unsafe {
                    SetWaitableTimer(frame_timer, &due, 0, std::ptr::null(), std::ptr::null(), 0);
                    WaitForSingleObject(frame_timer, 50);
                }
            }
            continue;
        }
        last_frame = Instant::now();
        let drew = window.draw_if_needed(|r| {
            buf.fill(PremultipliedRgbaColor::default());
            r.render(&mut buf, surf.w as usize);
        });
        if drew {
            surf.copy(&buf);
        }
        let (px, py) = pos.get();
        if drew || last != (px, py, alpha.get()) {
            last = (px, py, alpha.get());
            surf.present(hwnd, px, py, alpha.get());
            if !shown {
                shown = true;
                // SAFETY: SW_SHOWNOACTIVATE: se ve sin quitarle el foco al juego.
                unsafe { ShowWindowAsync(hwnd, 4) };
                CARD_SHOWN.store(true, Ordering::Relaxed);
            }
        }
    }
    drop(timer);
    if !frame_timer.is_null() {
        // SAFETY: temporizador propio.
        unsafe { CloseHandle(frame_timer) };
    }
    // la ventana la cierra su propio hilo
    win_quit.store(true, Ordering::Relaxed);
    let _ = win_thread.join();
    0
}

// ---------------------------------------------------------------- overlay en el juego

const OSD_W: f64 = 280.0; // tamaño lógico de osd.slint
const OSD_H: f64 = 460.0;
const OSD_MARGIN: f64 = 14.0;

/// Dónde va el overlay: la esquina elegida de la ventana del juego (o de su monitor si está minimizado).
fn osd_place(game: Option<Hwnd>, last_mon: &mut Hwnd, corner: &str, scale: f64) -> (i32, i32) {
    let (w, h, m) = ((OSD_W * scale) as i32, (OSD_H * scale) as i32, (OSD_MARGIN * scale) as i32);
    let at = |l: i32, t: i32, r: i32, b: i32| -> (i32, i32) {
        let x = if corner.ends_with('r') { r - w - m } else { l + m };
        let y = if corner.starts_with('b') { b - h - m } else { t + m };
        (x, y)
    };
    // SAFETY: consultas sobre ventanas y monitores que da el sistema; búferes propios.
    unsafe {
        if let Some(g) = game {
            *last_mon = MonitorFromWindow(g, 2);
            if IsIconic(g) == 0 {
                let mut c = Rect::default();
                let mut o = Point { x: 0, y: 0 };
                if GetClientRect(g, &mut c) != 0 && ClientToScreen(g, &mut o) != 0 && c.r > 320 && c.b > 240 {
                    return at(o.x, o.y, o.x + c.r, o.y + c.b);
                }
            }
        }
        if last_mon.is_null() {
            *last_mon = MonitorFromPoint(Point { x: 0, y: 0 }, 1);
        }
        let r = work_area(*last_mon).unwrap_or(Rect { l: 0, t: 0, r: 1920, b: 1040 });
        at(r.l, r.t, r.r, r.b)
    }
}

fn osd_num(v: f64, digits: usize, en: bool) -> String {
    let s = format!("{v:.digits$}");
    if en { s } else { s.replace('.', ",") }
}

/// Lo que se ve en el overlay a partir de data/osd.json (sensors.Feed en el motor): «Columna precisa», una fila por
/// dato elegido, por grupos (partida, gráfica, procesador, memoria, red) con un separador fino entre ellos.
fn osd_apply(ui: &OsdPanel, doc: &Value, en: bool) {
    let m = doc.get("m").cloned().unwrap_or(Value::Null);
    let info = doc.get("info").cloned().unwrap_or(Value::Null);
    let get = |k: &str| m.get(k).and_then(Value::as_f64);
    let items: Vec<String> = doc.get("items").and_then(Value::as_array).map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default();
    let has = |k: &str| items.iter().any(|x| x == k);
    let t = |e: &str, s: &str| if en { e.to_string() } else { s.to_string() };
    ui.set_corner(doc.get("corner").and_then(Value::as_str).unwrap_or("tl").into());
    let fps = get("fps");
    let vram_total = info.get("vram_total").and_then(Value::as_f64);
    // (grupo, id, etiqueta, decimales, unidad)
    let rows: [(u8, &str, String, usize, &str); 13] = [
        (0, "fps", "FPS".into(), 0, ""),
        (0, "p1", "1 %".into(), 0, "fps"),
        (0, "ft", t("FRAME", "TIEMPO"), 1, "ms"),
        (1, "gpu_util", "GPU".into(), 0, "%"),
        (1, "gpu_temp", "TEMP".into(), 0, "°C"),
        (1, "gpu_clock", t("CLOCK", "RELOJ"), 0, "MHz"),
        (1, "gpu_power", t("POWER", "WATTS"), 0, "W"),
        (2, "cpu_util", "CPU".into(), 0, "%"),
        (2, "cpu_core_max", t("THREAD", "HILO"), 0, "%"),
        (2, "cpu_clock", t("CLOCK", "RELOJ"), 0, "MHz"),
        (3, "vram", "VRAM".into(), 1, "GB"),
        (3, "ram", "RAM".into(), 1, "GB"),
        (4, "ping", "PING".into(), 0, "ms"),
    ];
    let mut lines = Vec::new();
    let mut last_group: Option<u8> = None;
    let extra = [(4u8, "net_down", t("DOWN", "BAJADA"), 1usize, "Mb/s")];
    for (group, id, label, digits, unit) in rows.into_iter().chain(extra) {
        if !has(id) {
            continue;
        }
        let v = if id == "vram" { get(id).map(|x| x / 1024.0) } else { get(id) };
        let warn = match id {
            "gpu_temp" => v.unwrap_or(0.0) >= 83.0,
            "cpu_core_max" => v.unwrap_or(0.0) >= 95.0,
            "ping" => v.unwrap_or(0.0) >= 80.0,
            "vram" => vram_total.is_some_and(|tot| get("vram").unwrap_or(0.0) >= 0.92 * tot),
            _ => false,
        };
        lines.push(OsdLine {
            label: label.into(),
            value: v.map(|x| if id == "fps" { format!("{}", x.round() as i64) } else { osd_num(x, digits, en) }).unwrap_or("–".into()).into(),
            unit: unit.into(),
            warn: v.is_some() && warn,
            big: id == "fps",
            sep: last_group.is_some_and(|g| g != group),
            live: fps.is_some(),
        });
        last_group = Some(group);
    }
    ui.set_lines(super::pages::model(lines));
    ui.set_note(if fps.is_none() && has("fps") {
        if doc.get("why").and_then(Value::as_str) == Some("admin") {
            t("Live FPS need Game Mode with admin rights", "Los FPS en directo necesitan administrador")
        } else {
            t("Waiting for frames…", "Esperando fotogramas…")
        }
    } else {
        String::new()
    }.into());
    // tiempo de fotograma de los últimos 3 s
    let frames: Vec<f64> = doc.get("frames").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_f64).collect()).unwrap_or_default();
    ui.set_show_graph(has("ft_graph"));
    if frames.len() >= 2 && has("ft_graph") {
        let total: f64 = frames.iter().sum::<f64>().max(1.0);
        let mut sorted = frames.clone();
        sorted.sort_by(|a, b| a.total_cmp(b));
        let median = sorted[sorted.len() / 2];
        let top = (sorted[(sorted.len() * 99 / 100).min(sorted.len() - 1)] * 1.4).max(median * 2.2).max(8.0);
        let (mut line, mut spikes, mut acc) = (String::new(), String::new(), 0.0);
        for (i, ms) in frames.iter().enumerate() {
            acc += ms;
            let x = acc / total * 1000.0;
            let y = 100.0 - (ms / top).clamp(0.0, 1.0) * 96.0;
            line.push_str(&format!("{}{x:.0} {y:.0} ", if i == 0 { "M" } else { "L" }));
            if *ms >= (median * 2.5).max(median + 8.0) {
                spikes.push_str(&format!("M{x:.0} 100 L{x:.0} {y:.0} "));
            }
        }
        ui.set_graph(line.into());
        ui.set_spikes(spikes.into());
    } else {
        ui.set_graph("".into());
        ui.set_spikes("".into());
    }
}

/// `ZDGE.exe --osd <data> <pid>`: el overlay en el juego. Lo lanza el motor con el overlay encendido; se cierra solo
/// cuando el motor deja de escribir data/osd.json (fin de la partida o overlay apagado).
pub fn run_osd(data: Option<String>, game_pid: Option<String>) -> i32 {
    let Some(doc_path) = data.map(|d| PathBuf::from(d).join("osd.json")) else { return 2 };
    let name: Vec<u16> = "Local\\ZDGE-osd".encode_utf16().chain([0]).collect();
    // SAFETY: nombre terminado en 0; el handle vive lo que el proceso.
    unsafe {
        let h = CreateEventW(std::ptr::null(), 0, 0, name.as_ptr());
        if !h.is_null() && GetLastError() == 183 {
            return 0; // ya hay uno
        }
        SetProcessDpiAwarenessContext(-4);
        SetPriorityClass(GetCurrentProcess(), 0x4000); // BELOW_NORMAL: el juego primero
    }
    let pid: u32 = game_pid.and_then(|s| s.parse().ok()).unwrap_or(0);
    let read = |p: &PathBuf| -> Option<Value> { std::fs::read_to_string(p).ok().and_then(|t| serde_json::from_str(&t).ok()) };
    let mut doc = read(&doc_path).unwrap_or(Value::Null);
    let mut corner = doc.get("corner").and_then(Value::as_str).unwrap_or("tl").to_string();
    let mut last_mon: Hwnd = std::ptr::null_mut();
    // SAFETY: consulta sin argumentos.
    let sys_scale = unsafe { GetDpiForSystem() }.max(96) as f64 / 96.0;
    let mut game_hwnd = game_window(pid);
    let (x, y) = osd_place(game_hwnd, &mut last_mon, &corner, sys_scale);
    let size = |s: f64| ((OSD_W * s).round() as i32, (OSD_H * s).round() as i32);
    let (pw, ph) = size(sys_scale);
    let win_quit = std::sync::Arc::new(AtomicBool::new(false));
    let (tx, rx) = std::sync::mpsc::channel();
    let win_thread = {
        let q = win_quit.clone();
        std::thread::spawn(move || window_thread(x, y, pw, ph, pid, q, tx))
    };
    let hwnd = rx.recv().unwrap_or(0) as Hwnd;
    if hwnd.is_null() {
        return 3;
    }
    // SAFETY: nuestra ventana.
    let mut scale = unsafe { GetDpiForWindow(hwnd) }.max(96) as f64 / 96.0;
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    if slint::platform::set_platform(Box::new(CardPlatform { window: window.clone(), t0: Instant::now() })).is_err() {
        return 3;
    }
    let Ok(ui) = OsdPanel::new() else { return 3 };
    let en = lang_en();
    // Ctrl+Mayús+O lo lleva el motor (gamemode.OsdHotkey): enciende y apaga el overlay. Aquí solo se recuerda, si el
    // motor pudo registrarlo (otro programa puede tenerlo ya)
    let keys = |d: &Value| if d.get("hotkey").and_then(Value::as_bool).unwrap_or(false) {
        if en { "Ctrl+Shift+O turns it off" } else { "Ctrl+Mayús+O lo quita" }
    } else {
        ""
    };
    ui.set_keys(keys(&doc).into());
    ui.set_hint(true);
    let hint_until = Instant::now() + Duration::from_secs(4); // el atajo se enseña al aparecer y se va
    let set_scale = |s: f64| {
        let (w, h) = size(s);
        window.dispatch_event(slint::platform::WindowEvent::ScaleFactorChanged { scale_factor: s as f32 });
        window.set_size(slint::PhysicalSize::new(w as u32, h as u32));
        (Surface::new(w, h), vec![PremultipliedRgbaColor::default(); (w * h) as usize])
    };
    let (mut surface, mut buf) = set_scale(scale);
    osd_apply(&ui, &doc, en);
    let _ = ui.show();
    let mut pos = (x, y);
    let mut last_doc_t = doc.get("t").and_then(Value::as_f64).unwrap_or(0.0);
    let mut stale_since: Option<Instant> = None;
    let mut last_read = Instant::now();
    let mut placed_at = Instant::now();
    let mut shown = false;
    let mut last_present = (0, 0, false);
    // solo encima del juego: con el juego minimizado o detrás de otra ventana (Alt+Tab al escritorio), invisible
    let mut over_game = true;
    // SAFETY: temporizador de alta resolución propio; se cierra al salir.
    let tick = unsafe { CreateWaitableTimerExW(std::ptr::null(), std::ptr::null(), 0x2, 0x1F_0003) };
    let mut msg = Msg { hwnd: std::ptr::null_mut(), message: 0, wparam: 0, lparam: 0, time: 0, pt: Point { x: 0, y: 0 }, private: 0 };
    loop {
        // SAFETY: bombeo de mensajes de este hilo.
        unsafe {
            while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, 1) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        if last_read.elapsed() >= Duration::from_millis(250) {
            last_read = Instant::now();
            match read(&doc_path) {
                Some(d) => {
                    let tt = d.get("t").and_then(Value::as_f64).unwrap_or(0.0);
                    if tt > last_doc_t {
                        last_doc_t = tt;
                        stale_since = None;
                        doc = d;
                        corner = doc.get("corner").and_then(Value::as_str).unwrap_or("tl").to_string();
                        ui.set_keys(keys(&doc).into());
                        osd_apply(&ui, &doc, en);
                    } else if stale_since.is_none() {
                        stale_since = Some(Instant::now());
                    }
                }
                // sin archivo: el motor apagó el overlay (Ctrl+Mayús+O, el interruptor) o acabó la partida: fuera ya
                None if last_doc_t > 0.0 && !doc_path.exists() => break, // (antes del primer dato, el motor aún arranca)
                None if stale_since.is_none() => stale_since = Some(Instant::now()),
                None => {}
            }
            // el motor dejó de escribir (fin de la partida, overlay apagado): fuera
            if stale_since.is_some_and(|s| s.elapsed() > Duration::from_secs(4)) {
                break;
            }
        }
        if placed_at.elapsed() >= Duration::from_millis(500) {
            placed_at = Instant::now();
            // SAFETY: nuestra ventana, viva.
            let s = unsafe { GetDpiForWindow(hwnd) }.max(96) as f64 / 96.0;
            if (s - scale).abs() > 0.01 {
                scale = s;
                (surface, buf) = set_scale(scale);
            }
            game_hwnd = game_window(pid);
            pos = osd_place(game_hwnd, &mut last_mon, &corner, scale);
        }
        // SAFETY: consultas sobre ventanas que da el sistema.
        unsafe {
            let fg = GetForegroundWindow();
            if !fg.is_null() {  // nulo un instante al cambiar de ventana: se queda como estaba
                let mut fpid = 0u32;
                GetWindowThreadProcessId(fg, &mut fpid);
                over_game = fpid == pid && game_hwnd.is_some_and(|g| IsIconic(g) == 0);
            }
        }
        if ui.get_hint() && Instant::now() >= hint_until {
            ui.set_hint(false);
        }
        slint::platform::update_timers_and_animations();
        let Some(surf) = surface.as_ref() else { break };
        let drew = window.draw_if_needed(|r| {
            buf.fill(PremultipliedRgbaColor::default());
            r.render(&mut buf, surf.w as usize);
        });
        if drew {
            surf.copy(&buf);
            // solo desarrollo: ZDGE_OSD_SHOT=<archivo.bmp> guarda lo dibujado sobre gris (sin capturar la pantalla) y sale
            if let Some(shot) = std::env::var_os("ZDGE_OSD_SHOT") {
                let (w, h) = (surf.w as usize, surf.h as usize);
                let mut out = Vec::with_capacity(54 + w * h * 4);
                out.extend_from_slice(b"BM");
                out.extend_from_slice(&((54 + w * h * 4) as u32).to_le_bytes());
                out.extend_from_slice(&[0, 0, 0, 0, 54, 0, 0, 0, 40, 0, 0, 0]);
                out.extend_from_slice(&(w as i32).to_le_bytes());
                out.extend_from_slice(&(-(h as i32)).to_le_bytes());
                out.extend_from_slice(&[1, 0, 32, 0]);
                out.extend_from_slice(&[0; 24]);
                let bg: u32 = std::env::var("ZDGE_OSD_BG").ok().and_then(|v| v.parse().ok()).unwrap_or(70);
                for c in &buf {
                    // fondo liso (ZDGE_OSD_BG, 0-255): así se ve la transparencia del panel sobre escenas oscuras y claras
                    let mix = |v: u8| ((v as u32) + bg * (255 - c.alpha as u32) / 255).min(255) as u8;
                    out.extend_from_slice(&[mix(c.blue), mix(c.green), mix(c.red), 255]);
                }
                let _ = std::fs::write(shot, out);
                break;
            }
        }
        if drew || last_present != (pos.0, pos.1, over_game) {
            last_present = (pos.0, pos.1, over_game);
            surf.present(hwnd, pos.0, pos.1, if over_game { 255 } else { 0 });
            if !shown {
                shown = true;
                // SAFETY: SW_SHOWNOACTIVATE: se ve sin quitarle el foco al juego.
                unsafe { ShowWindowAsync(hwnd, 4) };
                CARD_SHOWN.store(true, Ordering::Relaxed);
            }
        }
        // ~30 vueltas por segundo como mucho: solo hay que leer el archivo, mover la ventana y la animación de esconder
        let due: i64 = -330_000;
        // SAFETY: temporizador propio.
        unsafe {
            if tick.is_null() {
                std::thread::sleep(Duration::from_millis(33));
            } else {
                SetWaitableTimer(tick, &due, 0, std::ptr::null(), std::ptr::null(), 0);
                MsgWaitForMultipleObjects(1, &tick, 0, 50, 0x04FF);
            }
        }
    }
    // SAFETY: lo propio de este hilo.
    unsafe {
        if !tick.is_null() {
            CloseHandle(tick);
        }
    }
    win_quit.store(true, Ordering::Relaxed);
    let _ = win_thread.join();
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn steps_count_only_what_happened() {
        let mut p = Progress::default();
        for ev in [json!({"kind": "start", "name": "VALORANT-Win64-Shipping.exe"}), json!({"kind": "anticheat"}),
                   json!({"kind": "ram", "mb": 1536})] {
            p.feed(&ev);
        }
        assert_eq!(p.game, "Valorant");
        assert_eq!(p.lines(false).last().unwrap(), &("1,5 GB".to_string(), "de RAM liberada".to_string()));
        // 3 procesos de chrome y 1 de discord; el de discord se pausa luego: no cuenta doble
        for (pid, name, kind) in [(10, "chrome.exe", "app"), (11, "chrome.exe", "app"), (12, "chrome.exe", "app"),
                                  (20, "Discord.exe", "app"), (20, "Discord.exe", "frozen")] {
            p.feed(&json!({"kind": kind, "name": name, "pid": pid}));
        }
        assert_eq!(p.procs.len(), 4);
        assert_eq!(p.lines(false).last().unwrap(), &("4".to_string(), "procesos de fondo apartados (2 apps)".to_string()));
        assert_eq!(p.lines(false)[0], ("VALORANT".to_string(), "ZDGE optimizando tu partida".to_string()));
        assert_eq!(p.done(), 3.0); // sin medición ni servicios todavía
        p.feed(&json!({"kind": "svc_wait", "seconds": 41, "n": 9}));
        assert_eq!(p.lines(true).last().unwrap().0, "UPDATE");
        p.feed(&json!({"kind": "svc", "name": "wuauserv", "result": "stopped"}));
        p.feed(&json!({"kind": "svc", "name": "BITS", "result": "failed"}));
        assert_eq!(p.lines(true).last().unwrap().0, "1");
        assert_eq!(p.summary(false), ("LISTO".into(), "4 procesos apartados · 1,5 GB liberada".into()));
    }

    #[test]
    fn old_engine_lines_without_pid_still_count() {
        let mut p = Progress::default();
        p.feed(&json!({"kind": "app", "name": "a.exe"}));
        p.feed(&json!({"kind": "app", "name": "a.exe"}));
        assert_eq!(p.procs.len(), 2);
    }
}
