# Latency and stutter levers on Windows 11 beyond stopping services, and how competing game-mode tools work

Scope: changes a game-mode tool could apply for the length of a session and then undo. Each finding is marked **[MEASURED]** (controlled numbers exist), **[DOC]** (vendor or Microsoft documentation, describes what something does, not how much it helps) or **[ANECDOTAL]** (forum or user report, or a guide with no data). The date of the evidence is flagged where it matters. Research date: 2026-12-08.

---

## 1. Evidence-ranked summary (what actually moves frametime variance, input latency or 1% lows)

| Rank | Lever | Evidence quality | Measured effect | Can be toggled for a session? |
|---|---|---|---|---|
| 1 | VBS / HVCI (Memory Integrity) | MEASURED (ComputerBase 2023, Tom's Hardware 2022-23) | HVCI on: -6% avg FPS and -8% 1% lows overall (CPU-bound, 720p, Ryzen 7 5800X); worst case Diablo 2 R -26% 1% lows | **No.** Needs a reboot. Lowers security. Not suitable for a temporary game mode, so at most recommend it to the user |
| 2 | Windows Game Mode | MEASURED, but small and contradictory | Mostly affects 1% lows. Older Win10 tests found little or no gain; one 2025-26 Win11 test found Game Mode *hurt* CPU-bound 1% lows by up to 13% | Yes (per-user setting, applies automatically) |
| 3 | Defender taking over Intel performance counters (8th-11th gen) | MEASURED (single examples, 2022) | -6% Cinebench on i9-10850K, about -4% elsewhere; WoW frame-time spikes reported | Yes: reset the counters (ThrottleStop "Windows Defender Boost", Counter Control "Reset"). Lasts until reboot |
| 4 | Background CPU hogs restrained (ProBalance-style priority lowering, EcoQoS) | DOC plus vendor demo; no independent frametime data | Vendor says foreground responsiveness improves while background jobs finish in about the same time | Yes, reversible per process |
| 5 | Power plan / core parking (High/Ultimate/Bitsum Highest Performance) | ANECDOTAL; no controlled Win11 1% low data found | Claimed: fewer micro-stutters from core wake-up, minimal avg FPS change | Yes (powercfg /setactive and restore) |
| 6 | Timer resolution (1 ms / 0.5 ms) | DOC on mechanism; no controlled game-frametime data found | Win10 2004+ made it per-process. Win11 needs GlobalTimerResolutionRequests for global effect. Costs power | Yes, via a held request (the global registry value needs a reboot) |
| 7 | HAGS | MEASURED (GamersNexus, Tom's, PCGH, 2020) | Frametimes "nearly identical" on vs off. Needed for DLSS Frame Generation | Needs a reboot, so not a session lever |
| 8 | MPO disable | ANECDOTAL; NVIDIA supplies .reg files | Fixes flicker or stutter on some setups; regressions possible | Needs a reboot or DWM restart, so not a session lever |
| 9 | Defender folder exclusions for game folders | ANECDOTAL; no controlled benchmark found | Plausible gain during shader compilation and asset streaming, but no published numbers | Technically yes (Add-MpPreference / Remove-MpPreference), but this is a security trade-off |
| 10 | Pausing scheduled and maintenance tasks | DOC on mechanism; no stutter measurements found | Automatic Maintenance already stops on user input. Real risk is non-maintenance triggers (logon, time, idle) and Defender scans | Yes (schtasks /change /disable then /enable; MaintenanceDisabled) |
| 11 | MMCSS SystemResponsiveness / NetworkThrottlingIndex | No measurements found | Unknown, widely repeated tweak | Registry; MMCSS reads it at service start |
| 12 | ETW autologgers / WMI | DOC only | No gaming CPU-cost data found | Autologgers take effect at boot, so not a session lever |

---

## 2. Scheduled tasks that fire during play: can they be paused, and is there evidence of stutter?

### Takeaway
Windows Automatic Maintenance is built to stop when the user interacts with the PC, so maintenance-flagged tasks are a weaker stutter source than people assume. Tasks with time, logon or idle triggers outside the maintenance framework, and Defender scheduled scans (which by default run unthrottled when idle), are the more likely culprits. A tool can disable specific tasks with `schtasks /change /tn ... /disable` and re-enable them afterward. I found no controlled measurement linking any specific task (CompatTelRunner, ScheduledDefrag, NGEN, etc.) to in-game stutter.

### Cited Findings
- [DOC] Automatic Maintenance: "If the user interacts with the computer during Automatic Maintenance, any tasks in process will be ended until the next idle period." — [Microsoft Learn, Automatic Maintenance (W8 cookbook)](https://learn.microsoft.com/zh-tw/windows/win32/w8cookbook/automatic-maintenance); [MSDN Automatic Maintenance](https://msdn.microsoft.com/en-us/library/hh848037(v=vs.85).aspx)
- [DOC] A maintenance task's Period is the cycle on which it must run (for example, every 5 days). Deadline is how long the scheduler can fail to complete it before notifying the user or running *emergency maintenance*. It must be longer than Period, the minimum is 1 day, and a task with no Deadline is not started during emergency maintenance. — [Microsoft Learn, Deadline element](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-deadline-element); [MaintenanceSettings element](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-maintenancesettings-maintenancesettingstype-element); [IMaintenanceSettings](https://learn.microsoft.com/en-us/windows/win32/api/taskschd/nn-taskschd-imaintenancesettings)
  - Implication: emergency maintenance after a missed deadline is the one maintenance path that may not wait for idle. Long gaming sessions that keep blocking idle maintenance could make deadline overruns more likely (inference, not measured).
- [DOC/ANECDOTAL] `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance` → DWORD `MaintenanceDisabled = 1` turns off Automatic Maintenance. Setting it to 0 or deleting it restores the default. — [Winaero](https://winaero.com/how-to-disable-automatic-maintenance-in-windows-10). It also blocks manually started maintenance — [Appuals](https://appuals.com/how-to-turn-off-automatic-maintenance-in-windows-10/). One commenter on a fully patched Win10 reported that maintenance still ran with the value set — [WinHelpOnline comments](https://www.winhelponline.com/blog/automatic-maintenance-disable-schedule-windows-8-10/). Reliability on current Win11 is unverified. An ElevenForum tutorial covers Win11 — [ElevenForum](https://elevenforum.com/t/enable-or-disable-automatic-maintenance-in-windows-11.22666/)
- [DOC] Defender scheduled scans: `ScanOnlyIfIdleEnabled` defaults to $true (scheduled scans wait for idle). `DisableCpuThrottleOnIdleScans` defaults to $true, which means idle scheduled scans ignore `ScanAvgCPULoadFactor`. `ScanAvgCPULoadFactor` (5-100, default 50) is "not a hard limit", and manual scans ignore it. — [Microsoft Learn, Set-MpPreference](https://learn.microsoft.com/powershell/module/defender/set-mppreference); [Schedule antivirus scans with PowerShell](https://learn.microsoft.com/en-us/defender-endpoint/schedule-antivirus-scans-powershell)
- [ANECDOTAL] A user set the load factor to 1% and still saw Defender reach about 68% CPU — [Microsoft Tech Community thread](https://techcommunity.microsoft.com/t5/windows-security/limit-windows-defender-cpu-usage/m-p/2270013)
- [ANECDOTAL] CompatTelRunner.exe (Compatibility Appraiser / telemetry) is a known source of high CPU. The suggested fixes are service refresh, SFC, or disabling it via Group Policy. No link to in-game stutter is documented. — [Make Tech Easier](https://maketecheasier.com/?p=699811)
- [DOC] Windows Game Mode says Windows Update "might pre-load resources" and that Game Mode "temporarily reallocates the resources dedicated to those processes and disables their notifications". It does not claim to stop scheduled tasks. — [Microsoft Learn training: performance gaming features](https://learn.microsoft.com/en-us/training/modules/optimize-windows-gaming/4-performance-gaming-features). Since the Oct 2018 update, Game Mode blocks Windows Update driver installs and restart notifications during play — [PC Gamer](https://www.pcgamer.com/latest-windows-10-update-stops-future-updates-interrupting-your-game)

### Inferences
- The safest reversible design is to record each targeted task's state (`schtasks /query /tn X /xml`), disable it, then re-enable only the tasks the tool itself disabled. A good first list: Defrag\ScheduledDefrag, Application Experience\Microsoft Compatibility Appraiser and ProgramDataUpdater, Customer Experience Improvement Program\*, Windows Defender\Windows Defender Scheduled Scan, .NET Framework NGEN v4.x tasks, MicrosoftEdgeUpdateTaskMachine*, GoogleUpdateTaskMachine*, Servicing\StartComponentCleanup. Many of these are TrustedInstaller/SYSTEM-protected, and disabling them may fail without elevation. That matters given the project's non-elevated default. (Inference; task names are standard Windows paths, but the permissions need verification on the target build.)
- Setting MaintenanceDisabled for a session is lower value than it looks, because maintenance already yields to user input. The more useful levers are Defender scan deferral and blocking non-maintenance triggers.

### Gaps
- No controlled frametime capture (PresentMon/CapFrameX) found that shows any of the listed tasks causing stutter mid-game.
- Unverified whether `MaintenanceDisabled` is honored on Win11 24H2/25H2.
- I did not confirm, per task, whether disabling succeeds from a non-elevated or elevated (but not SYSTEM) context.

---

## 3. ETW autologgers and WMI providers: CPU cost

### Takeaway
There is no published data on what ETW autologgers or WMI providers cost during gaming. Autologgers are configured in the registry and start at boot, so they are not a per-session lever. Microsoft's guidance for WMI CPU spikes is to trace and find the specific provider rather than disable WMI.

### Cited Findings
- [DOC] AutoLogger providers are switched by the REG_DWORD `Enabled` (1 = on, 0 = off). The session starts at boot. — [Microsoft Learn, Configuring and starting an AutoLogger session](https://learn.microsoft.com/en-us/windows/win32/etw/configuring-and-starting-an-autologger-session)
- [DOC] The QPC (performance-counter) clock type is more resource-intensive than system time for ETW sessions. — [MSFT_AutologgerConfig](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/etwmgmt/msft-autologgerconfig?redirectedfrom=MSDN)
- [DOC] WMI high CPU almost always shows up in WmiPrvSE.exe, and the fix is to identify the provider DLL (with WPR/xperf or Process Explorer). Microsoft recommends short captures. — [Microsoft Learn, Troubleshoot WMI high CPU](https://learn.microsoft.com/en-us/troubleshoot/windows-server/system-management-components/troubleshoot-wmi-high-cpu-issues); [High CPU in WmiPrvSE at regular intervals](https://learn.microsoft.com/en-us/troubleshoot/windows-server/system-management-components/high-cpu-usage-wmiprvse-process-regular-intervals); [AskPerf blog](https://techcommunity.microsoft.com/blog/askperf/wmi-how-to-troubleshoot-high-cpu-usage-by-wmi-components/375494)
- [DOC] To measure DPC time with xperf, use the DPC kernel flag and the WPA overlay. — [Peter Wieland, Measuring DPC time](https://learn.microsoft.com/en-us/archive/blogs/peterwie/measuring-dpc-time)
- [ANECDOTAL] A gaming PC with WMI Provider Host at high CPU was fixed by removing the GeForce Experience overlay, not by touching WMI. — [Microsoft Q&A](https://learn.microsoft.com/en-us/answers/a/7612966)
- [ANECDOTAL] Hardware monitoring software that polls WMI or sensors frequently is a common practical WMI load (inference from the above; no direct source).

### Inferences
- For a game-mode tool, the actionable WMI item is to pause your *own* and other polling monitors (overlays, RGB/sensor apps) during play. GameShift does this: it pauses its own CPU/GPU/ping readings during gameplay ([GameShift README](https://github.com/lhceist41/GameShift)).

### Gaps
- No measured CPU or frametime cost found for default Win11 autologgers (DiagTrack-Listener, etc.).

---

## 4. Timer resolution and MMCSS: measured effects and myths

### Takeaway
Since Windows 10 2004, `timeBeginPeriod` mostly affects only the calling process. On Windows 11 a process that is minimized or occluded may lose its requested resolution unless it opts out. The `GlobalTimerResolutionRequests` registry value (Win11/Server 2022+) restores the old global behavior, and Bruce Dawson advises against using it outside testing. Higher resolution costs power. I found no controlled study showing timer-resolution tools improve game 1% lows on Win11, since games that need 1 ms already request it themselves. MMCSS SystemResponsiveness/NetworkThrottlingIndex tweaks have no measurements in any source found.

### Cited Findings
- [MEASURED, 2020] Before 2004, one process calling `timeBeginPeriod(2)` raised another process's `Sleep(1)` loop from about 64 to about 500 wakeups/s. On 2004, clockres reports 2 ms, but the other process still wakes about 64 times/s. At an 8 ms interval, `Sleep(1)` averages about 14.5 ms. Some multi-process products broke as a result. — [Bruce Dawson, "Windows Timer Resolution: The Great Rule Change"](https://randomascii.wordpress.com/2020/10/04/windows-timer-resolution-the-great-rule-change/)
- [DOC] "Starting with Windows 10, version 2004, this function no longer affects global timer resolution." On Windows 11, a window-owning process that is fully occluded, minimized or otherwise invisible may not get the requested resolution; `PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION` opts out. — [Microsoft Learn, timeBeginPeriod](https://learn.microsoft.com/windows/win32/api/timeapi/nf-timeapi-timebeginperiod) (the occlusion detail and flag are from this doc page; the flag appeared in SDK 22000 per comments on Dawson's post)
- [DOC/ANECDOTAL] `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\kernel\GlobalTimerResolutionRequests = 1` restores global behavior on Win11/Server 2022+ only (not Win10). Dawson advises against setting it except for testing. — [Dawson post comments](https://randomascii.wordpress.com/2020/10/04/windows-timer-resolution-the-great-rule-change/); [valleyofdoom/amitxv TimerResolution repo](https://github.com/amitxv/TimerResolution); [Wagnardsoft forum](https://www.wagnardsoft.com/forums/viewtopic.php?p=12471)
- [DOC] Chromium caps timer frequency at 125 Hz (8 ms) on battery, and higher frequencies waste power. — [Dawson](https://randomascii.wordpress.com/2020/10/04/windows-timer-resolution-the-great-rule-change/); AtlasOS docs also note that higher timer resolution costs power — [AtlasOS docs](https://docs.atlasos.net/getting-started/post-installation/atlas-folder/general-configuration/)
- [DOC] Process Lasso offers a per-process timer-resolution rule and notes the 2004 change. — [Bitsum timer resolution docs](https://bitsum.com/apps/process-lasso/docs/rules/timer-resolution/)
- [ANECDOTAL] Driver-side side effect: WDFTIMER precision loss reported since build 26100 (24H2). — [OSR community](https://community.osr.com/t/wdftimer-precision-loss-since-10-0-26100/59723)
- [DOC] MMCSS raises multimedia threads' priority while reserving some CPU for lower-priority work. — [Wikipedia, MMCSS](https://en.wikipedia.org/wiki/Multimedia_Class_Scheduler_Service)

### Inferences
- A tool that holds a 1 ms (or 0.5 ms via `NtSetTimerResolution`) request from its own process does **not** speed up the game's timers on Win11 unless GlobalTimerResolutionRequests=1 is set (which needs a reboot). GameShift's 1 ms request from a "dedicated windowless thread" therefore likely does nothing for the game on stock Win11 (inference; the README makes no measured claim). Hone and AtlasOS also gate their timer features to Win11, which suggests they rely on that registry value.
- Treat the SystemResponsiveness and NetworkThrottlingIndex tweaks as unproven. My recollection of Microsoft's MMCSS documentation is that SystemResponsiveness defaults to 20 and values below 10 are treated as 10, but I did not re-fetch it this session, so verify at learn.microsoft.com ("Multimedia Class Scheduler Service") before relying on it.

### Gaps
- No PresentMon/CapFrameX study found that isolates timer resolution's effect on game 1% lows on Win11.
- No measurements at all for the SystemResponsiveness/NetworkThrottlingIndex tweaks.

---

## 5. Power, VBS/HVCI, HAGS, Game Mode, MPO, fullscreen optimizations: measured numbers

### Takeaway
The only lever with solid, repeatable measured cost is HVCI/VBS (about 5-10% average, larger on 1% lows in CPU-bound cases), and it needs a reboot. Game Mode and HAGS measure near zero, and in some recent tests Game Mode had a negative effect. Power plan and core parking claims are plausible but lack controlled Win11 data. MPO is a bug workaround, not a performance lever.

### Cited Findings
- [MEASURED, Mar 2023] ComputerBase, Ryzen 7 5800X + RX 7900 XTX, 720p, VBS on both runs, HVCI off→on: geomean avg 151.0→142.0 FPS (-6%), 1% lows 100.7→92.9 (-8%). Diablo 2 R 1% lows 227→169 (-26%), Witcher 3 -13%, RE Village -12%, Forspoken about 0. Impact is smaller when GPU-bound. — [ComputerBase](https://www.computerbase.de/2023-03/windows-11-vbs-hvci-spiele-benchmarks/)
- [MEASURED, 2021] An earlier ComputerBase test: F1 2020 about 235 vs about 188 FPS with HVCI. — [ComputerBase 2021](https://www.computerbase.de/2021-09/windows-11-ul-benchmarks-weist-auf-leistungsverlust-durch-vbs-hin/)
- [MEASURED, 2022-23] Tom's Hardware: default VBS slows games "up to 10%, even on RTX 4090"; deltas vary by title, and HVCI costs more than VBS alone. — [Tom's Hardware, RTX 4090 VBS](https://www.tomshardware.com/news/windows-vbs-harms-performance-rtx-4090); [Tom's Hardware, Win11 security benchmarks](https://www.tomshardware.com/news/windows-11-gaming-benchmarks-performance-vbs-hvci-security). PCWorld found results "a wash" for the most part — [PCWorld](https://www.pcworld.com/article/541137/tested-does-windows-11-nuke-gaming-performance.html). PCGH covered the original UL report — [PCGH](https://www.pcgameshardware.de/Windows-11-Software-277633/News/VBS-verursacht-Leistungsverlust-in-Benchmarks-1380614/)
- [DOC, 2023] Microsoft published gaming tips suggesting gamers can turn off Memory Integrity and Virtual Machine Platform, with a security trade-off. — [Tom's Hardware report](https://www.tomshardware.com/news/microsoft-windows-11-gaming-boost-tips) (article body not retrievable this session; headline and widely reported content only)
- [MEASURED, 2017] Win10 Game Mode: PC Gamer found no benefit on an i7-7700K, but better minimums when background load was present ("good for minimum fps, bad for multitasking"). — [PC Gamer](https://pcgamer.com/windows-10-game-mode-tested-good-for-minimum-fps-bad-for-multitasking); [PCWorld: makes unplayable games playable sometimes](https://www.pcworld.com/article/406291/tested-windows-10s-game-mode-makes-unplayable-games-playable-sometimes.html); [TechRadar](https://techradar.com/news/windows-10-game-mode-gut-check-a-clear-benefit-youll-barely-notice)
- [MEASURED, secondary, Win11 ~2025-26] Ryzen 5 5600, 3 games: disabling Game Mode raised avg FPS by up to 5.7% and 1% lows by up to 13% in two titles. This is one AM4 system, reported by an aggregator from a MakeUseOf test. — [WindowsForum summary](https://windowsforum.com/windows-news.4/windows-11-game-mode-can-hurt-cpu-bound-fps-in-some-games.441277/). A separate laptop write-up found that Game Mode protects 1% lows rather than averages — [WindowsForum](https://windowsforum.com/news/windows-11-game-mode-raises-1-lows-not-average-fps.437707/). These two conflict.
- [MEASURED, 2020] HAGS: GamersNexus frametimes "nearly identical" on vs off. Tom's tested five games. PCGH tested GeForce and Radeon. — [GamersNexus](https://gamersnexus.net/guides/3599-windows-10-hardware-accelerated-gpu-scheduling-benchmarks); [Tom's Hardware](https://www.tomshardware.com/uk/news/gpu-hardware-scheduling-tested); [PCGH GeForce](https://www.pcgameshardware.de/Windows-Software-277633/Specials/HAGS-Benchmark-Test-1352947/); [PCGH Radeon](https://www.pcgameshardware.de/Windows-Software-277633/Specials/Radeon-Software-HWS-Benchmark-HAGS-Test-1353191/); [PCWorld 2024](https://www.pcworld.com/article/2339130/should-you-enable-hardware-accelerated-gpu-scheduling-in-windows-11.html)
- [ANECDOTAL] Power plans and core parking: guides say Ultimate Performance disables core parking and reduces micro-stutter, with minimal FPS gain. No controlled data found. — [Pureinfotech](https://pureinfotech.com/enable-ultimate-performance-power-mode-windows-10/); [Overclock.net Intel power plans](https://www.overclock.net/threads/intel-custom-power-plans-for-windows.1802309/?u=487066); [valleyofdoom PC-Tuning](https://github.com/valleyofdoom/PC-Tuning)
- [DOC] GameShift deliberately keeps dual-CCD Ryzen X3D on Balanced, since the AMD chipset driver's CCD parking depends on it. That is a caveat for forcing High Performance. — [GameShift README](https://github.com/lhceist41/GameShift)
- [DOC/ANECDOTAL] MPO: `HKLM\SOFTWARE\Microsoft\Windows\Dwm\OverlayTestMode = 5` disables it. NVIDIA ships mpo_disable.reg / mpo_restore.reg. Microsoft does not document the value as supported. Reports conflict on whether it still works on 24H2. — [NVIDIA support (MPO article)](https://nvidia.custhelp.com/app/answers/detail/a_id/5157/); [TechPowerUp thread 2025](https://www.techpowerup.com/forums/threads/disabling-mpo-multiplane-overlay-in-2025.331858/page-2); [Neowin](https://neowin.net/news/microsoft-amd-nvidia-are-all-sleeping-on-windows-11-mpo-display-issues)

### Inferences
- For a temporary game mode, the levers that work without a reboot are the power plan swap, process priority and EcoQoS, Defender counter reset and scan deferral, task disabling, and pausing services. VBS/HVCI, HAGS, MPO and GlobalTimerResolutionRequests all need a reboot, so they belong in a "one-time recommendations" panel, not the session toggle.

### Gaps
- No Win11 24H2/25H2 re-test of HVCI cost found (the best data is from 2023).
- No controlled test of Ultimate vs High vs Balanced (1% lows) on Win11 found.
- Fullscreen optimizations: no measured data retrieved this session.

---

## 6. Defender: exclusions vs disabling, risk and measured effect

### Takeaway
No published benchmark measures game-folder exclusions. The one measured Defender performance issue (Intel PMU counter takeover, 2022) can be fixed without disabling or excluding anything. Disabling real-time protection is broadly discouraged, and broad permanent exclusions are a real security risk.

### Cited Findings
- [MEASURED, single examples, Jun 2022] Defender can take over all Intel hardware performance counters unpredictably: -6% Cinebench on an i9-10850K, about -4% in other cases. Affects 8th-11th gen Intel desktop and mobile; AMD is not affected. Counter Control status 0x222 is the indicator. The fix is ThrottleStop 9.5 "Windows Defender Boost" or the Counter Control "Reset" button. Disabling real-time protection also works but is "highly not recommended". — [TechPowerUp](https://www.techpowerup.com/295877/windows-defender-can-significantly-impact-intel-cpu-performance-we-have-the-fix); [PC Gamer](https://pcgamer.com/windows-defender-is-reportedly-hindering-performance-on-intel-cpus); [HotHardware](https://hothardware.com/news/defender-allegedly-gimping-intel-cpu-performance)
- [ANECDOTAL, Feb 2023] A WoW player on Win11 22H2 with an i3-10100 reports consistent frame-time spikes fixed by toggling ThrottleStop's Defender Boost, which lasts until reboot. — [Blizzard forums](https://us.forums.blizzard.com/en/wow/t/windows-defender-counters-causing-consistent-stuttering-that-can-be-quickly-fixed-with-an-external-program/1516717)
- [ANECDOTAL] Guides claim exclusions reduce CPU and I/O spikes during shader compilation and asset streaming, with no figures. One guide says exclusions won't fix GPU bottlenecks or shader compilation itself, and that a broad permanent exclusion is "a genuine security risk". — [FlyAway Simulation](https://flyawaysimulation.com/ask/answers/exclude-flight-sim-folder-windows-defender/); [MSFS forum](https://forums.flightsimulator.com/t/windows-defender-users-feels-better-with-process-exception/266791); [Microsoft Q&A](https://learn.microsoft.com/answers/a/8062742)
- [DOC] Game publishers recommend adding game folders to exclusions for stability (Saber Interactive). — [Saber support](https://support.saber.games/hc/en/world-war-z-aftermath/articles/adding-game-folder-to-the-exception-list-of-windows-defender-and-antivirus-software-pc-9)
- [MEASURED context] Even games that precompile shaders can still stutter from shader compilation. Defender is at most one contributor. — [TechSpot](https://www.techspot.com/review/3189-fix-shader-compilation-stutter/)

### Inferences
- The order of preference for a tool: (1) defer or avoid Defender scheduled and full scans during the session; (2) on Intel 8th-11th gen, detect and reset the counter state; (3) offer, but do not default to, a *session-scoped* exclusion for the game's install folder, removed at session end, with a clear warning. Never disable real-time protection. Note that Tamper Protection may block programmatic Set-MpPreference changes on Win11 (unverified this session).

### Gaps
- No controlled frametime study of Defender exclusions found.
- Not verified whether Microsoft fixed the counter behavior in later Defender platform versions (no 2023+ confirmation found).

---

## 7. How competitors implement game modes

### Takeaway
Most tools rely on four things: raising the game's priority or lowering background priority (ProBalance, EcoQoS), switching the power plan (often to a custom High Performance clone with core parking off), pausing a short list of update and indexing services, and optionally requesting a timer resolution. None of the tools publishes controlled frametime benchmarks. The only independent booster benchmark found is from 2015 and found negligible gains.

### Cited Findings
- **Process Lasso (Bitsum)** [DOC]
  - ProBalance temporarily lowers the priority *class* of CPU-hogging background processes (default Below Normal) and restores it when conditions clear. It never touches the foreground process. Thresholds are configurable, regex exclusions are supported, and Efficiency Mode for restrained processes is optional and off by default. Bitsum says it avoids raising apps to High/Realtime and offers a CPUEater demo; there are no game-specific claims. — [Bitsum ProBalance docs](https://bitsum.com/apps/process-lasso/docs/algorithms/probalance/); [ProBalance overview](https://bitsum.com/?p=2922); [FAQ](https://bitsum.com/pl-faq/)
  - Performance Mode switches to the "Bitsum Highest Performance" plan (a High Performance clone with core parking and frequency scaling disabled) while chosen programs run, then switches back. It does not override Efficiency Mode. Automatic game detection has been off by default for new installs since 12.4.4.20. Legacy "Gaming Mode" = BHP plan plus ProBalance tweaks. — [Bitsum gaming docs](https://bitsum.com/docs/pl/gaming/); [Bitsum Highest Performance](https://bitsum.com/bhp/); [Performance Mode post](https://bitsum.com/?p=2924); [Softpedia changelog](https://www.softpedia.com/progChangelog/Process-Lasso-Server-Changelog-194928.html); ParkControl handles core parking separately — [ParkControl](https://bitsum.com/parkcontrol/)
  - Per-process timer resolution rule — [Bitsum](https://bitsum.com/apps/process-lasso/docs/rules/timer-resolution/)
- **GameShift (open-source, lhceist41)** [DOC, no benchmarks, very low adoption]
  - Detects games via ETW kernel process events. Raises the game to High priority, using an IFEO PerfOptions fallback for kernel anti-cheat titles. Pauses Windows Update, UsoSvc, Delivery Optimization, BITS and Windows Search, then restarts them without changing their start type. Optional 1 ms timer request. Switches Balanced→High Performance (but leaves dual-CCD X3D alone). Optional P-core/V-Cache CCD pinning via CPU Sets (Win11 22H2+). Puts background processes into EcoQoS and disables power throttling for the game. Measures DPC during play. Reverts LIFO from an atomic journal (`%ProgramData%\GameShift\state.json`) with crash recovery at next start. — [GameShift GitHub](https://github.com/lhceist41/GameShift)
- **Razer Cortex** [DOC/ANECDOTAL]
  - Vendor: "micro-managing your Windows OS and non-essential applications", stops non-essential processes and apps when gaming, with no FPS figures. — [Razer Cortex Booster](https://www.razer.com/cortex/booster). A user reports no FPS change — [Razer Insider](https://insider.razer.com/razer-cortex-39/razer-game-booster-82)
  - [MEASURED, 2015] Ghacks compared game boosters (Star Swarm, RE6, 3DMark) and found Razer lacked service-disable and process-kill features that rivals had. Gains were negligible (old evidence). — [Ghacks](https://www.google.hu/amp/www.ghacks.net/2015/05/23/do-game-boosters-improve-pc-gaming-performance/)
- **Hone.gg** [DOC] Says it cannot guarantee FPS gains. Timer resolution optimization is Win11-only. Advises users to apply only the "Hone recommended" set. — [Hone support](https://support.hone.gg/hc/en-gb/articles/4758238924959-Recommended-Optimizations-to-Use)
- **AtlasOS** [DOC] A permanently modified Windows build (strips services and telemetry), not a session toggle. Its timer resolution script is Win11-only and points to valleyofdoom's TimerResolution. Notes the power cost. GameUtil can set timer resolution, kill DWM or explorer, and disable CPU idle states before a game. — [AtlasOS docs](https://docs.atlasos.net/getting-started/post-installation/atlas-folder/general-configuration/); [Atlas-OS utilities](https://github.com/Atlas-OS/utilities). Mixed user reports, including FPS drops — [Trustpilot](https://uk.trustpilot.com/review/atlasos.net?page=2)
- **Windows Game Mode** [DOC + MEASURED small] Reallocates resources from background tasks such as Windows Update, suppresses notifications, blocks WU driver installs and restart prompts. Measured gains are small and sometimes negative (see section 5). — [Microsoft Learn](https://learn.microsoft.com/en-us/training/modules/optimize-windows-gaming/4-performance-gaming-features); [PC Gamer 2018](https://www.pcgamer.com/latest-windows-10-update-stops-future-updates-interrupting-your-game)
- **Ghost Tune** — no reliable documentation or benchmarks found.
- **Community guides** — Blur Busters "Sweaty Optimization Guide" lists many tweaks without controlled data — [Blur Busters forum](https://forums.blurbusters.com/viewtopic.php?p=90132)

### Inferences
- Differentiators that are defensible on evidence: (a) journaled, verified revert (as GameShift does); (b) a ProBalance-style approach of lowering background work instead of boosting the game; (c) Intel Defender counter detection and reset; (d) Defender scan deferral and targeted task disabling; (e) honest messaging that reboot-only levers (HVCI, HAGS, MPO, global timer) are outside session scope, with measured numbers shown for HVCI.
- Raising the game to High priority (GameShift) goes against Bitsum's guidance, and there is no benchmark for it. Treat it as optional.

### Gaps
- No independent 2024-2026 frametime benchmark of Process Lasso, Razer Cortex, Hone or GameShift found.
- Ghost Tune: no sources found.
- Hone's full optimization list could not be fetched (the page returned 404).
