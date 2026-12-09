// Ayuda de ZDGE: qué hace, qué no toca y cómo salir de un apuro. Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
import { invoke } from "@tauri-apps/api/core";
import { useT } from "./i18n.js";
import {
  CircleCheckIcon,
  ExternalLinkIcon,
  PlusIcon,
  ShieldCheckIcon,
  TriangleExclamationPointIcon,
  XIcon,
} from "./icons.jsx";

function Section({ title, lead, children }) {
  return (
    <section className="panel cut mt-6 p-7">
      <h2 className="wide text-xl font-semibold">{title}</h2>
      {lead && <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ash">{lead}</p>}
      <div className="mt-5">{children}</div>
    </section>
  );
}

function Faq({ q, a }) {
  return (
    <details className="group rounded-2xl bg-white/5 px-5 py-4 open:bg-white/[0.07]">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-sm font-semibold">
        {q}
        <span className="text-ash transition-transform duration-300 group-open:rotate-45">
          <PlusIcon aria-hidden="true" className="size-4" />
        </span>
      </summary>
      <p className="mt-3 text-sm leading-relaxed text-ash">{a}</p>
    </details>
  );
}

export function HelpPage({ go }) {
  const t = useT();
  return (
    <div className="page">
      <h1 className="display-x text-5xl"><span className="slant">{t("Help", "Ayuda")}</span></h1>
      <p className="lead mt-4">
        {t(
          "ZDGE measures your PC while you play, isolates noise, and puts everything back when you close the game. If something looks wrong, start here.",
          "ZDGE mide tu PC mientras juegas, aparta el ruido y lo deja todo como estaba al cerrar el juego. Si algo va mal, empieza aquí.",
        )}
      </p>

      <Section
        title={t("What ZDGE never does", "Lo que ZDGE nunca hace")}
        lead={t(
          "These rules are hard-coded and override any setting.",
          "Estas reglas están en el código y mandan sobre cualquier ajuste.",
        )}
      >
        <ul className="grid gap-3">
          {[
            t(
              "It never reads or writes game memory or game files.",
              "Nunca lee ni escribe la memoria ni los archivos del juego.",
            ),
            t(
              "It never touches a game process when an anti-cheat is present.",
              "Nunca toca el proceso del juego si hay antitrampas.",
            ),
            t(
              "It never stops networking, audio, Bluetooth, controllers, Defender or anti-cheat services.",
              "Nunca detiene la red, el audio, el Bluetooth, los mandos, Defender ni los servicios de antitrampas.",
            ),
            t(
              "It pauses third-party software for the session only, then restores it.",
              "Solo pausa software de terceros durante la partida y luego lo restaura.",
            ),
          ].map((line) => (
            <li key={line} className="flex items-start gap-3 rounded-2xl bg-white/5 px-4 py-3 text-sm leading-relaxed">
              <ShieldCheckIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-paper" strokeWidth={2} />
              {line}
            </li>
          ))}
        </ul>
      </Section>

      <Section title={t("Common questions", "Preguntas frecuentes")}>
        <div className="grid gap-3">
          <Faq
            q={t("Game Mode is off. How do I turn it back on?", "Game Mode está apagado. ¿Cómo lo enciendo?")}
            a={t(
              "ZDGE stays on unless you disabled it in Task Manager > Startup apps. Open Task Manager, find ZDGE, and choose Enable. Then sign out and back in, or run ZDGE.exe again.",
              "ZDGE sigue activo salvo que lo desactivaras en Administrador de tareas > Aplicaciones de arranque. Abre el Administrador de tareas, busca ZDGE y elige Habilitar. Luego cierra y vuelve a iniciar sesión, o vuelve a ejecutar ZDGE.exe.",
            )}
          />
          <Faq
            q={t("My game is not recognized. What now?", "Mi juego no se reconoce. ¿Y ahora?")}
            a={t(
              "Open the game in fullscreen. ZDGE notices 3D GPU use and remembers it. You can also add the .exe under Game Mode > Only my games. If it is a known launcher game that is missing, open a game-not-detected issue on GitHub with the .exe path.",
              "Abre el juego a pantalla completa. ZDGE nota el uso 3D de la GPU y lo recuerda. También puedes añadir el .exe en Game Mode > Solo con mis juegos. Si es de un launcher conocido y falta, abre una incidencia «game not detected» en GitHub con la ruta del .exe.",
            )}
          />
          <Faq
            q={t("A program is stuck after I closed the game.", "Un programa se ha quedado colgado al cerrar el juego.")}
            a={t(
              "ZDGE restores what it paused when the session ends. If a process is still suspended, open Game Mode and remove it from the pause list, or sign out. The state file is rewritten on the next start, so nothing stays frozen forever.",
              "ZDGE restaura lo que pausó al acabar la sesión. Si un proceso sigue en pausa, abre Game Mode y quítalo de la lista, o cierra sesión. El archivo de estado se reescribe al arrancar, así que nada se queda congelado para siempre.",
            )}
          />
          <Faq
            q={t("Windows undid my tweaks. Is that a bug?", "Windows ha deshecho mis cambios. ¿Es un fallo?")}
            a={t(
              "No. ZDGE pauses services during play instead of disabling them, because Windows 11 re-enables what you disable. That is the design: reversible session isolation, not a permanent debloat.",
              "No. ZDGE pausa los servicios durante la partida en vez de desactivarlos, porque Windows 11 reactiva lo que desactivas. Ese es el diseño: aislamiento reversible por sesión, no un debloat permanente.",
            )}
          />
          <Faq
            q={t("How do I compare two sessions fairly?", "¿Cómo comparo dos sesiones con rigor?")}
            a={t(
              "Play the same route twice before and twice after a change, then run the bench command on the captures. If the 95% confidence interval crosses zero, the change is not proven: revert it.",
              "Juega la misma ruta dos veces antes y dos después de un cambio, y luego ejecuta el comando bench sobre las capturas. Si el intervalo de confianza del 95 % cruza el cero, el cambio no está demostrado: deshazlo.",
            )}
          />
        </div>
      </Section>

      <Section
        title={t("If something went wrong", "Si algo ha salido mal")}
        lead={t(
          "Every change is written to a state file before it is applied. The next start restores anything left mid-session.",
          "Cada cambio se apunta en un archivo de estado antes de aplicarse. El siguiente arranque restaura lo que haya quedado a medias.",
        )}
      >
        <ul className="grid gap-3 text-sm leading-relaxed">
          <li className="flex items-start gap-3 rounded-2xl bg-white/5 px-4 py-3">
            <CircleCheckIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-paper" strokeWidth={2} />
            {t(
              "Close the game and wait a few seconds. Affinities, priorities and services come back automatically.",
              "Cierra el juego y espera unos segundos. Las afinidades, prioridades y servicios vuelven solos.",
            )}
          </li>
          <li className="flex items-start gap-3 rounded-2xl bg-white/5 px-4 py-3">
            <TriangleExclamationPointIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-amber-300" strokeWidth={2} />
            {t(
              "If ZDGE was killed mid-match, run ZDGE.exe again. It restores the snapshot on start.",
              "Si ZDGE se cerró a mitad de partida, vuelve a ejecutar ZDGE.exe. Restaura la foto al arrancar.",
            )}
          </li>
          <li className="flex items-start gap-3 rounded-2xl bg-white/5 px-4 py-3">
            <XIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ash" strokeWidth={2} />
            {t(
              "To remove ZDGE: Settings › Apps › Installed apps › ZDGE › Uninstall. It restores any active session first.",
              "Para quitar ZDGE: Configuración › Aplicaciones › Aplicaciones instaladas › ZDGE › Desinstalar. Antes restaura cualquier sesión activa.",
            )}
          </li>
        </ul>
      </Section>

      <Section
        title={t("Command line", "Línea de comandos")}
        lead={t(
          "For advanced checks. Open a terminal in the install folder; the installer ships its own Python in runtime\\.",
          "Para comprobaciones avanzadas. Abre una terminal en la carpeta de instalación; el instalador trae su propio Python en runtime\\.",
        )}
      >
        <ul className="grid gap-2 font-mono text-sm">
          {[
            "runtime\\python.exe zdge.py clean --apply",
            "runtime\\python.exe zdge.py doctor",
            "runtime\\python.exe zdge.py noise",
            "runtime\\python.exe zdge.py blame",
            "runtime\\python.exe zdge.py history",
            "runtime\\python.exe zdge.py pacing",
          ].map((cmd) => (
            <li key={cmd} className="rounded-xl bg-black/40 px-4 py-3 text-paper">
              {cmd}
            </li>
          ))}
        </ul>
        <p className="mt-4 text-sm text-ash">
          {t("Full guide:", "Guía completa:")}{" "}
          <a
            className="inline-flex items-center gap-1 text-paper underline decoration-transparent underline-offset-2 hover:decoration-paper"
            href="https://github.com/zykmm/zdge"
            onClick={(e) => {
              e.preventDefault();
              invoke("open_url", { url: "https://github.com/zykmm/zdge" });
            }}
          >
            github.com/zykmm/zdge
            <ExternalLinkIcon aria-hidden="true" className="size-3.5" />
          </a>
        </p>
      </Section>

      {go && (
        <button type="button" className="btn btn-solid mt-10 px-6 py-3" onClick={() => go("home")}>
          {t("Back to overview", "Volver al inicio")}
        </button>
      )}
    </div>
  );
}