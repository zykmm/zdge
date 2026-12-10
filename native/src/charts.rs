//! Las cuentas de charts.jsx (LineChart, BarChart): ejes, etiquetas, zonas y formas. Las formas van en un lienzo de
//! 1000 × 1000 que Slint estira al área del gráfico (fit: fill), así que no dependen del ancho de la ventana.
use slint::{Color, ModelRc, SharedString, VecModel};

use crate::fmt::{fmt_num, nice_domain, nice_max};
use crate::{BarChartData, Band, ChartBar, ChartLine, ChartPoint, LineChartData, TipRow, XLabel, YTick};

pub const PAPER: Color = Color::from_rgb_u8(0xf5, 0xf5, 0xf2);
pub const ASH: Color = Color::from_rgb_u8(0x9b, 0x9b, 0x96);
pub const AMBER: Color = Color::from_rgb_u8(0xfb, 0xbf, 0x24);
pub const DIM: Color = Color::from_rgb_u8(0x6e, 0x6e, 0x69);

pub struct Point {
    pub label: String,
    pub sub: String,
    pub values: Vec<Option<f64>>,
}

pub struct Series {
    pub name: String,
    pub tone: Color,
    pub area: bool,
    pub dashed: bool,
    pub thin: bool,
}

fn model<T: Clone + 'static>(v: Vec<T>) -> ModelRc<T> {
    ModelRc::new(VecModel::from(v))
}

/// Tramos seguidos sin huecos de una serie.
fn runs(pts: &[Option<(f64, f64)>]) -> Vec<Vec<(f64, f64)>> {
    let mut out = Vec::new();
    let mut cur = Vec::new();
    for p in pts {
        match p {
            Some(p) => cur.push(*p),
            None if !cur.is_empty() => out.push(std::mem::take(&mut cur)),
            None => {}
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

fn path(seg: &[(f64, f64)]) -> String {
    let mut d = String::new();
    for (i, (x, y)) in seg.iter().enumerate() {
        d.push_str(&format!("{}{:.1},{:.1}", if i == 0 { "M" } else { "L" }, x, y));
    }
    d
}

/// Línea discontinua «6 5» hecha de trozos (Slint no tiene stroke-dasharray). `ppx`/`ppy`: píxeles por unidad.
fn dashed(seg: &[(f64, f64)], ppx: f64, ppy: f64) -> String {
    let (dash, gap): (f64, f64) = (6.0, 5.0);
    let mut d = String::new();
    let mut on = true;
    let mut left = dash;
    for w in seg.windows(2) {
        let ((x0, y0), (x1, y1)) = (w[0], w[1]);
        let len = (((x1 - x0) * ppx).powi(2) + ((y1 - y0) * ppy).powi(2)).sqrt();
        if len == 0.0 {
            continue;
        }
        let mut pos = 0.0;
        while pos < len {
            let step = left.min(len - pos);
            if on {
                let (a, b) = (pos / len, (pos + step) / len);
                d.push_str(&format!(
                    "M{:.1},{:.1}L{:.1},{:.1}",
                    x0 + (x1 - x0) * a,
                    y0 + (y1 - y0) * a,
                    x0 + (x1 - x0) * b,
                    y0 + (y1 - y0) * b
                ));
            }
            pos += step;
            left -= step;
            if left <= 0.0 {
                on = !on;
                left = if on { dash } else { gap };
            }
        }
    }
    d
}

/// Qué etiquetas del eje X se escriben: una cada `every` puntos y la última, sin repetir texto.
fn x_labels(labels: &[String], every: usize) -> Vec<usize> {
    let n = labels.len();
    let mut out: Vec<usize> = Vec::new();
    for i in 0..n {
        if i % every != 0 && i != n - 1 {
            continue;
        }
        if let Some(&prev) = out.last() {
            if labels[prev] == labels[i] {
                if i == n - 1 {
                    *out.last_mut().unwrap() = i;
                }
                continue;
            }
            if i == n - 1 && (i - prev) * 2 < every {
                out.pop();
            }
        }
        out.push(i);
    }
    out
}

/// LineChart. `plot_w`/`plot_h`: tamaño aproximado del área en píxeles (para las etiquetas y la discontinua).
#[allow(clippy::too_many_arguments)]
pub fn line_chart(
    points: &[Point],
    series: &[Series],
    domain: Option<(f64, f64, f64)>,
    zero: bool,
    bands: &[(usize, usize, String)],
    unit: &str,
    en: bool,
    plot_w: f64,
    plot_h: f64,
) -> LineChartData {
    let n = points.len();
    let (lo, hi, step) = domain.unwrap_or_else(|| {
        let vals: Vec<f64> = points.iter().flat_map(|p| p.values.iter().flatten().copied()).collect();
        if zero {
            let m = nice_max(vals.iter().cloned().fold(1.0, f64::max) * 1.08);
            (0.0, m, m / 4.0)
        } else {
            nice_domain(&vals, 5.0)
        }
    });
    let span = if hi - lo == 0.0 { 1.0 } else { hi - lo };
    let fx = |i: usize| if n > 1 { i as f64 / (n - 1) as f64 } else { 0.5 };
    let fy = |v: f64| 1.0 - (v.clamp(lo, hi) - lo) / span;

    let mut yticks = Vec::new();
    let mut tk = lo;
    while tk <= hi + step / 2.0 {
        let v = (tk * 100.0).round() / 100.0;
        yticks.push(YTick { y: fy(v) as f32, label: fmt_num(v, if step < 1.0 { 1 } else { 0 }, en).into() });
        tk += step;
    }

    let labels: Vec<String> = points.iter().map(|p| p.label.clone()).collect();
    let every = if n == 0 { 1 } else { (n as f64 / ((plot_w / 90.0).floor().max(2.0))).ceil().max(1.0) as usize };
    let xlabels = x_labels(&labels, every)
        .into_iter()
        .map(|i| XLabel { x: fx(i) as f32, label: labels[i].clone().into() })
        .collect::<Vec<_>>();

    let half = if n > 1 { 0.5 / (n - 1) as f64 } else { 0.0 };
    let bands = bands
        .iter()
        .map(|(a, z, label)| {
            let x0 = (fx(*a) - half).max(0.0);
            let x1 = (fx(*z) + half).min(1.0);
            Band { x0: x0 as f32, x1: x1 as f32, label: label.clone().into() }
        })
        .collect::<Vec<_>>();

    let lines = series
        .iter()
        .enumerate()
        .map(|(k, s)| {
            let pts: Vec<Option<(f64, f64)>> = points
                .iter()
                .enumerate()
                .map(|(i, p)| p.values[k].map(|v| (fx(i) * 1000.0, fy(v) * 1000.0)))
                .collect();
            let segs = runs(&pts);
            let line = if s.dashed {
                segs.iter().map(|g| dashed(g, plot_w / 1000.0, plot_h / 1000.0)).collect::<String>()
            } else {
                segs.iter().map(|g| path(g)).collect::<String>()
            };
            let area = if s.area {
                segs.iter()
                    .filter(|g| g.len() > 1)
                    .map(|g| format!("{}L{:.1},1000L{:.1},1000Z", path(g), g[g.len() - 1].0, g[0].0))
                    .collect::<String>()
            } else {
                String::new()
            };
            ChartLine {
                line: line.into(),
                area: area.into(),
                tone: s.tone,
                width: if s.thin { 1.5 } else if s.dashed { 1.75 } else { 2.5 },
                faint: s.thin,
            }
        })
        .collect::<Vec<_>>();

    let points_out = points
        .iter()
        .enumerate()
        .map(|(i, p)| {
            let rows = series
                .iter()
                .zip(&p.values)
                .filter_map(|(s, v)| {
                    v.map(|v| TipRow {
                        name: s.name.clone().into(),
                        value: if unit.is_empty() { fmt_num(v, 0, en) } else { format!("{} {unit}", fmt_num(v, 0, en)) }.into(),
                        tone: s.tone,
                    })
                })
                .collect::<Vec<_>>();
            let ys = p.values.iter().map(|v| v.map(|v| fy(v) as f32).unwrap_or(-1.0)).collect::<Vec<_>>();
            ChartPoint {
                x: fx(i) as f32,
                title: if p.sub.is_empty() { p.label.clone() } else { p.sub.clone() }.into(),
                rows: model(rows),
                ys: model(ys),
            }
        })
        .collect::<Vec<_>>();

    LineChartData {
        lines: model(lines),
        yticks: model(yticks),
        xlabels: model(xlabels),
        bands: model(bands),
        points: model(points_out),
        dots: n <= 24,
    }
}

pub struct Bar {
    pub label: String,
    pub sub: String,
    pub value: f64,
    pub tone: Color,
}

/// BarChart: una partida desastrosa no aplasta a las demás (si una barra triplica a la siguiente, se corta el eje).
pub fn bar_chart(data: &[Bar], unit: &str, threshold: Option<f64>, digits: usize, en: bool, plot_w: f64) -> BarChartData {
    let n = data.len();
    let mut sorted: Vec<f64> = data.iter().map(|d| d.value).collect();
    sorted.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
    let outlier = n >= 3 && sorted[1] > 0.0 && sorted[0] > 2.5 * sorted[1];
    let top = if outlier {
        (sorted[1] * 1.3).max(threshold.unwrap_or(0.0) * 1.4)
    } else {
        sorted.first().copied().unwrap_or(0.0).max(threshold.unwrap_or(0.0))
    };
    let max = nice_max(top.max(1.0) * 1.08);
    let slot = plot_w / n.max(1) as f64;
    let every = (n as f64 / (plot_w / 64.0).floor().max(2.0)).ceil().max(1.0) as usize;
    let bars = data
        .iter()
        .enumerate()
        .map(|(i, d)| ChartBar {
            h: (d.value.min(max) / max).max(0.0) as f32,
            label: d.label.clone().into(),
            show_label: i % every == 0 || i == n - 1,
            value: fmt_num(d.value, digits, en).into(),
            tone: d.tone,
            title: if d.sub.is_empty() { d.label.clone() } else { d.sub.clone() }.into(),
            tip: format!("{} {unit}", fmt_num(d.value, digits, en)).into(),
            broken: d.value > max,
        })
        .collect::<Vec<_>>();
    let yticks = [0.0, 0.5, 1.0]
        .iter()
        .map(|f| YTick { y: (1.0 - f) as f32, label: SharedString::from(format!("{}", (max * f).round() as i64)) })
        .collect::<Vec<_>>();
    BarChartData {
        bars: model(bars),
        yticks: model(yticks),
        threshold: threshold.map(|t| (1.0 - t.min(max) / max) as f32).unwrap_or(-1.0),
        show_values: slot >= 30.0,
    }
}
