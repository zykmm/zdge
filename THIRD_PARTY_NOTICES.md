# Third-party components

ZDGE's code and visual design are GPL-3.0-only. The visual language (monochrome glass surfaces, raised white controls, wide Archivo display type) comes from Ghost Tune, an earlier app by the same author, and is published here under the same license. Dependencies retain their own licenses; their full texts are in `licenses/`, which ships with every release.

| Component | License | Source |
| --- | --- | --- |
| Python embedded runtime | PSF and bundled component licenses | https://www.python.org/ |
| psutil | BSD-3-Clause | https://github.com/giampaolo/psutil |
| Pillow | HPND and bundled component licenses | https://github.com/python-pillow/Pillow |
| React | MIT | https://github.com/facebook/react |
| Lucide (icons copied into `ui/src/icons.jsx`) | ISC | https://github.com/lucide-icons/lucide |
| Archivo (variable font) | SIL OFL 1.1 | https://fonts.google.com/specimen/Archivo |
| Tauri | MIT / Apache-2.0 | https://github.com/tauri-apps/tauri |
| Tailwind CSS (build tool; generated CSS ships) | MIT | https://github.com/tailwindlabs/tailwindcss |
| PresentMon (downloaded on demand) | MIT | https://github.com/GameTechDev/PresentMon |

The packaged Python runtime includes LICENSE.txt. Python wheels include their license files in their dist-info directories. Frontend and Rust dependency versions are recorded in ui/package-lock.json, app/Cargo.lock and setup/Cargo.lock. The installer (`setup/`) is ZDGE's own code built on Tauri. Distribution scripts and corresponding ZDGE source accompany each release through its Git tag and source archive.

Game names and icons extracted from locally installed games belong to their respective owners. No game artwork is bundled. ZDGE is not affiliated with these publishers, Microsoft or Intel.
