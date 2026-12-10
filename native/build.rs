fn main() {
    slint_build::compile("ui/app.slint").expect("no se pudo compilar la interfaz Slint");
    // icono de ZDGE.exe (Explorador, barra de tareas, Administrador de tareas y bandeja: recurso 1)
    let mut res = winresource::WindowsResource::new();
    res.set_icon_with_id("ui/img/icon.ico", "1");
    res.set("FileDescription", "ZDGE");
    res.set("ProductName", "ZDGE");
    res.compile().expect("no se pudo incrustar el icono");
}
