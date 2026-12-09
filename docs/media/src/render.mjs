// Fotografía banner.html con un navegador Chromium en modo headless (sin ventanas).
// Uso: node docs/media/src/render.mjs
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const pf = process.env.ProgramFiles ?? "C:/Program Files", pf86 = process.env["ProgramFiles(x86)"] ?? "C:/Program Files (x86)";
const local = process.env.LOCALAPPDATA ?? "";
const browser = [
  join(pf, "Google/Chrome/Application/chrome.exe"), join(local, "Google/Chrome/Application/chrome.exe"),
  join(pf86, "Microsoft/Edge/Application/msedge.exe"), join(pf, "BraveSoftware/Brave-Browser/Application/brave.exe"),
].find(existsSync);
if (!browser) throw new Error("Hace falta Chrome, Edge o Brave");
const page = pathToFileURL(join(here, "banner.html")).href;
for (const [file, scale] of [["banner.png", 2], ["social.png", 1]]) {
  const out = resolve(here, "..", file);
  execFileSync(browser, ["--headless=new", "--hide-scrollbars", "--allow-file-access-from-files",
    `--force-device-scale-factor=${scale}`, "--window-size=1280,640", `--screenshot=${out}`, page], { stdio: "ignore" });
  console.log(out);
}
