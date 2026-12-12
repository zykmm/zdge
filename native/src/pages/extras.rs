//! Historial (extras.jsx).
use serde_json::{json, Value};
use slint::ComponentHandle;

use super::model;
use crate::app::{App, State};
use crate::fmt::{fmt_date_time, lt, numz, s};
use crate::{AppWindow, HistRow, HistoryData};

#[derive(Default)]
pub struct HistoryState {
    pub rows: Option<Vec<Value>>,
    pub error: String,
}

pub fn enter_history(app: &App) {
    app.call("history_list", json!({}), |st, r| match r {
        Ok(Value::Array(rows)) => {
            st.history.rows = Some(rows);
            st.history.error.clear();
        }
        Ok(_) => st.history.rows = Some(Vec::new()),
        Err(e) => st.history.error = e,
    });
}

pub fn render_history(ui: &AppWindow, st: &State) {
    let en = st.en;
    let d = ui.global::<HistoryData>();
    let h = &st.history;
    if !h.error.is_empty() {
        d.set_state("error".into());
        d.set_error(h.error.clone().into());
        return;
    }
    let Some(rows) = &h.rows else {
        d.set_state("loading".into());
        return;
    };
    if rows.is_empty() {
        d.set_state("empty".into());
        return;
    }
    d.set_state("ok".into());
    d.set_rows(model(
        rows.iter()
            .map(|r| HistRow { text: lt(r.get("text"), en).into(), time: fmt_date_time(numz(r, "t"), en).into(), tone: s(r, "tone").into() })
            .collect(),
    ));
}
