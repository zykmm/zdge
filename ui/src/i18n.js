// Idioma de la interfaz ZDGE: español e inglés. GPL-3.0-only.
import { createContext, createElement, useContext, useMemo, useState } from "react";

export const Language = createContext("es");

function detect() {
  try {
    const saved = localStorage.getItem("zdge.lang");
    if (saved === "es" || saved === "en") return saved;
  } catch {}
  return typeof navigator !== "undefined" && navigator.language?.startsWith("es") ? "es" : "en";
}

export function useLang() {
  return useContext(Language);
}

/** t(en, es) — el idioma del contexto elige la cadena. */
export function useT() {
  const lang = useLang();
  return useMemo(() => (en, es) => (lang === "en" ? en : es), [lang]);
}

export function numberFmt(value, lang = "es", digits = 0) {
  if (value == null || !Number.isFinite(Number(value))) return "–";
  return new Intl.NumberFormat(lang === "en" ? "en-US" : "es-ES", {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(Number(value));
}

export function dateFmt(t, lang = "es", opts = { day: "numeric", month: "short" }) {
  return new Date(t * 1000).toLocaleDateString(lang === "en" ? "en-US" : "es-ES", opts);
}

export function dateTimeFmt(t, lang = "es") {
  return new Date(t * 1000).toLocaleString(lang === "en" ? "en-US" : "es-ES", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function timeFmt(t, lang = "es", opts = { hour: "2-digit", minute: "2-digit", second: "2-digit" }) {
  return new Date(t * 1000).toLocaleTimeString(lang === "en" ? "en-US" : "es-ES", opts);
}

/** Proveedor de idioma con persistencia local. */
export function LanguageProvider({ children, value, onChange }) {
  const [lang, setLang] = useState(value ?? detect);
  const set = (next) => {
    setLang(next);
    try {
      localStorage.setItem("zdge.lang", next);
    } catch {}
    onChange?.(next);
  };
  return createElement(Language.Provider, { value: lang }, typeof children === "function" ? children(lang, set) : children);
}
/** Textos que manda el motor en los dos idiomas ({es, en}): elige el de la interfaz. Acepta texto plano también. */
export function useL() {
  const lang = useLang();
  return useMemo(() => (v) => (v && typeof v === "object" ? (v[lang] ?? v.es ?? "") : (v ?? "")), [lang]);
}
