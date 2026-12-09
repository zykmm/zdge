// Mete el paquete de la app (zip) dentro del instalador. Sin ZDGE_PAYLOAD se compila el modo demostración.
use std::{env, fs, path::PathBuf};

fn main() {
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let dst = out.join("payload.zip");
    match env::var("ZDGE_PAYLOAD") {
        Ok(p) if !p.is_empty() => {
            fs::copy(&p, &dst).expect("ZDGE_PAYLOAD no existe");
        }
        _ => fs::write(&dst, b"").unwrap(),
    }
    println!("cargo:rerun-if-env-changed=ZDGE_PAYLOAD");
    println!("cargo:rerun-if-env-changed=ZDGE_PAYLOAD_BYTES");
    println!("cargo:rustc-env=ZDGE_PAYLOAD_BYTES={}", env::var("ZDGE_PAYLOAD_BYTES").unwrap_or_else(|_| "0".into()));
    // Pide permisos de administrador: instala en Program Files, donde nadie sin admin puede cambiar el código
    // que el motor ejecuta con privilegios.
    let manifest = include_str!("setup.manifest");
    let attrs = tauri_build::Attributes::new()
        .windows_attributes(tauri_build::WindowsAttributes::new().app_manifest(manifest));
    tauri_build::try_build(attrs).expect("tauri-build");
}
