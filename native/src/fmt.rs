//! Formatos de la interfaz web (i18n.js, charts.jsx, apps.jsx, stats.jsx): números, fechas, tamaños, fluidez y ejes.
use chrono::{Datelike, Local, TimeZone, Timelike};
use serde_json::Value;

pub fn t(en: bool, en_s: &str, es_s: &str) -> String {
    if en { en_s } else { es_s }.to_string()
}

/// Textos que manda el motor en los dos idiomas ({es, en}); acepta texto plano.
pub fn lt(v: Option<&Value>, en: bool) -> String {
    match v {
        Some(Value::Object(m)) => m
            .get(if en { "en" } else { "es" })
            .or_else(|| m.get("es"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        Some(Value::String(s)) => s.clone(),
        _ => String::new(),
    }
}

pub fn num(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64)
}

pub fn numz(v: &Value, k: &str) -> f64 {
    num(v, k).unwrap_or(0.0)
}

pub fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

pub fn b(v: &Value, k: &str) -> bool {
    v.get(k).and_then(Value::as_bool).unwrap_or(false)
}

pub fn arr<'a>(v: &'a Value, k: &str) -> &'a [Value] {
    v.get(k).and_then(Value::as_array).map(Vec::as_slice).unwrap_or(&[])
}

/// Intl.NumberFormat: es-ES con coma decimal (punto de miles desde 10 000); en-US con punto decimal y coma de miles.
pub fn fmt_num(v: f64, digits: usize, en: bool) -> String {
    if !v.is_finite() {
        return "–".into();
    }
    let txt = format!("{:.*}", digits, v.abs());
    let (int, frac) = match txt.split_once('.') {
        Some((a, b)) => (a.to_string(), Some(b.to_string())),
        None => (txt.clone(), None),
    };
    let group = if en { int.len() > 3 } else { int.len() > 4 };
    let mut out = String::new();
    for (i, ch) in int.chars().enumerate() {
        if group && i > 0 && (int.len() - i) % 3 == 0 {
            out.push(if en { ',' } else { '.' });
        }
        out.push(ch);
    }
    if let Some(f) = frac {
        out.push(if en { '.' } else { ',' });
        out.push_str(&f);
    }
    let negative = v < 0.0 && out.chars().any(|c| c.is_ascii_digit() && c != '0');
    if negative { format!("-{out}") } else { out }
}

/// apps.jsx fmtBytes: GB con un decimal, MB y KB sin decimales.
pub fn fmt_bytes(b: f64, en: bool) -> String {
    const G: f64 = 1073741824.0;
    const M: f64 = 1048576.0;
    if b >= G {
        format!("{} GB", fmt_num(b / G, 1, en))
    } else if b >= M {
        format!("{} MB", fmt_num(b / M, 0, en))
    } else {
        format!("{} KB", fmt_num((b / 1024.0).max(1.0), 0, en))
    }
}

const MES: [&str; 12] = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"];
const MON: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

fn local(t: f64) -> Option<chrono::DateTime<Local>> {
    Local.timestamp_opt(t as i64, 0).single()
}

/// «9 dic» / «Dec 9».
pub fn fmt_date(t: f64, en: bool) -> String {
    let Some(d) = local(t) else { return String::new() };
    if en { format!("{} {}", MON[d.month0() as usize], d.day()) } else { format!("{} {}", d.day(), MES[d.month0() as usize]) }
}

/// «9 dic 2026» / «Dec 9, 2026».
pub fn fmt_date_year(t: f64, en: bool) -> String {
    let Some(d) = local(t) else { return String::new() };
    if en {
        format!("{} {}, {}", MON[d.month0() as usize], d.day(), d.year())
    } else {
        format!("{} {} {}", d.day(), MES[d.month0() as usize], d.year())
    }
}

/// «18:21» / «06:21 PM» (con segundos si `secs`).
pub fn fmt_time(t: f64, en: bool, secs: bool) -> String {
    let Some(d) = local(t) else { return String::new() };
    if en {
        let (pm, h) = d.hour12();
        let ap = if pm { "PM" } else { "AM" };
        if secs { format!("{h:02}:{:02}:{:02} {ap}", d.minute(), d.second()) } else { format!("{h:02}:{:02} {ap}", d.minute()) }
    } else if secs {
        format!("{:02}:{:02}:{:02}", d.hour(), d.minute(), d.second())
    } else {
        format!("{:02}:{:02}", d.hour(), d.minute())
    }
}

/// «9 dic, 18:21» / «Dec 9, 06:21 PM».
pub fn fmt_date_time(t: f64, en: bool) -> String {
    if local(t).is_none() {
        return String::new();
    }
    format!("{}, {}", fmt_date(t, en), fmt_time(t, en, false))
}

/// «Hoy 15:06», «Ayer 22:03» o «11 dic, 22:03»: lo que se lee de un vistazo en una lista de partidas.
pub fn fmt_when(t: f64, en: bool) -> String {
    let Some(d) = local(t) else { return String::new() };
    let today = Local::now().date_naive();
    let day = d.date_naive();
    let time = fmt_time(t, en, false);
    if day == today {
        format!("{} {time}", if en { "Today" } else { "Hoy" })
    } else if today.pred_opt() == Some(day) {
        format!("{} {time}", if en { "Yesterday" } else { "Ayer" })
    } else {
        fmt_date_time(t, en)
    }
}

pub fn now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

// ---------------------------------------------------------------- ejes

pub fn nice_step(v: f64) -> f64 {
    if v <= 0.0 || !v.is_finite() {
        return 1.0;
    }
    let p = 10f64.powf(v.log10().floor());
    for m in [1.0, 2.0, 2.5, 5.0, 10.0] {
        if m * p >= v {
            return m * p;
        }
    }
    10.0 * p
}

/// niceDomain: eje ajustado a los datos (no desde 0), con un 4 % de aire.
pub fn nice_domain(values: &[f64], ticks: f64) -> (f64, f64, f64) {
    let v: Vec<f64> = values.iter().copied().filter(|x| x.is_finite()).collect();
    if v.is_empty() {
        return (0.0, 1.0, 0.25);
    }
    let mut min = v.iter().cloned().fold(f64::MAX, f64::min);
    let mut max = v.iter().cloned().fold(f64::MIN, f64::max);
    if max - min < (max * 0.04).max(1.0) {
        let c = (max + min) / 2.0;
        let half = (c * 0.05).max(1.0);
        min = c - half;
        max = c + half;
    }
    let air = (max - min) * 0.04;
    let step = nice_step((max - min + 2.0 * air) / ticks);
    let lo = (((min - air) / step).floor() * step).max(0.0);
    let hi = ((max + air) / step).ceil() * step;
    (lo, hi, step)
}

pub fn nice_max(v: f64) -> f64 {
    if v <= 0.0 || !v.is_finite() {
        return 1.0;
    }
    let p = 10f64.powf(v.log10().floor());
    for m in [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0] {
        if m * p >= v {
            return m * p;
        }
    }
    10.0 * p
}

/// Sparkline de charts.jsx: (línea, área) en un lienzo de 200 × height que Slint estira al ancho.
pub fn spark(values: &[f64], max: Option<f64>, height: f64) -> (String, String) {
    let n = values.len();
    if n < 2 {
        return (String::new(), String::new());
    }
    let (lo, hi) = match max {
        Some(m) => (0.0, m),
        None => {
            let (lo, hi, _) = nice_domain(values, 2.0);
            (lo, hi)
        }
    };
    let span = if hi - lo == 0.0 { 1.0 } else { hi - lo };
    let mut d = String::new();
    for (i, v) in values.iter().enumerate() {
        let x = i as f64 / (n - 1) as f64 * 200.0;
        let y = height - 3.0 - ((v - lo) / span) * (height - 6.0);
        d.push_str(&format!("{}{:.1},{:.1}", if i == 0 { "M" } else { "L" }, x, y));
    }
    let area = format!("{d}L200,{height}L0,{height}Z");
    (d, area)
}

// ---------------------------------------------------------------- partidas (stats.jsx)

/// Fluidez 0-100: lo cerca que están los peores momentos del FPS medio (60 %) y lo pocos tirones que hay (40 %).
pub fn fluidez(s: &Value) -> i64 {
    let avg = numz(s, "avg");
    let ratio = if avg > 0.0 { numz(s, "p1") / avg } else { 0.0 };
    let stutter = numz(s, "stutter");
    (100.0 * (0.6 * (ratio / 0.7).min(1.0) + 0.4 * (1.0 - stutter / 60.0).max(0.0))).round() as i64
}

/// (texto, ámbar)
pub fn fluidez_label(v: i64, en: bool) -> (String, bool) {
    match v {
        80.. => (t(en, "Very smooth", "Muy fluido"), false),
        60.. => (t(en, "Smooth", "Fluido"), false),
        40.. => (t(en, "A few stutters", "Con algún tirón"), true),
        _ => (t(en, "Many stutters", "Con muchos tirones"), true),
    }
}

/// Media ponderada por minutos jugados.
pub fn wavg(rows: &[&Value], f: impl Fn(&Value) -> f64) -> f64 {
    let m: f64 = rows.iter().map(|r| numz(r, "minutes")).sum();
    if m == 0.0 {
        return 0.0;
    }
    rows.iter().map(|r| f(r) * numz(r, "minutes")).sum::<f64>() / m
}
