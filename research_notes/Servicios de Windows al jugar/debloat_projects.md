# Windows 11 services in the major open-source optimization and debloat projects (state as of Dec 2026)

Method: most claims come from the projects' own source files, downloaded with curl/GitHub API on 2026-12-08 and grepped/parsed, plus a few GitHub issues, PRs and commits. Each claim links its file. Branch links (main/master/HEAD) point at the version read on 2026-12-08 and may change later.

Startup values used below: 2 = Automatic, 3 = Manual, 4 = Disabled. "Stop" means stopped at runtime without changing the startup type.

## Q1. Which services does each project disable, set to Manual or stop?

### Takeaway
By late 2026 the two most visible projects had pulled back hard. AtlasOS now leaves almost every service at its Windows default and requires VM evidence before any new startup override. winutil cut its 191-service "Set to Manual" list down to 5 entries in April 2026. The aggressive end is still there: the FR33THY guide's "Services: Off" script (read from a fork, because the original repo now returns 404) disables 228 services, including EventLog, Schedule, BFE/mpssvc, Dnscache, WlanSvc, Themes and PlugPlay. ReviOS disables a short list of telemetry and diagnostics services and drivers. The rest (privacy.sexy, Sophia, hellzerg optimizer, optimizerDuck, Win11Debloat, tiny11) mostly touch telemetry services, plus opt-in feature toggles (Xbox, Bluetooth, print, search).

### Per-service matrix (current source unless noted)
Legend: D = Disabled, M = Manual, A = Automatic, ADS = Automatic (Delayed Start), Stop = runtime stop, opt = only through an optional toggle the user picks, "-" = not touched or not found in source. "winutil-old" is the list in place until April 2026.

| Service | Atlas 2026 | Atlas 0.4.1 (old) | ReviOS | winutil now | winutil-old (to Apr 2026) | privacy.sexy | Sophia (W11) | hellzerg optimizer | optimizerDuck | Win11Debloat | tiny11 | FR33THY "Services Off" | GameShift |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| WSearch | Indexing "Minimal" by default; Disable opt | same (Minimal) | - | D (opt tweak, added Nov 2026) | ADS | not found | - | D (opt) | D (opt) | - | - | D | Stop during game |
| SysMain | D opt (SuperFetch toggle, default stays on) | opt | - | - | A (left alone) | not found | - | D (opt "DisableSuperfetch") | - | - | - | D | - |
| DoSvc | policy DODownloadMode=0 only | - | - | - | not listed | D in registry, rec=none ("breaks Windows Update & Store downloads") | - | service disable commented out; policy only | - | policy .reg | - | D | Stop during game |
| wuauserv | default (Update toggles use policy) | - | - | - | M | D script, not recommended | stopped only temporarily inside cleanup task | - | - | - | Core: D + RunOnce disable | D | Stop during game |
| UsoSvc | default | - | - | - | M (orig A) | D, rec=none, caution | - | - | - | - | Core: key deleted | D | Stop during game |
| BITS | default | - | - | - | ADS | under "disable scheduled automatic updates", caution | - | - | - | - | - | D | Stop during game |
| WaaSMedicSvc | default | - | - | - | not listed | D in registry, rec=none, caution (KB5005322) | - | - | - | - | Core: key deleted | D | - |
| WerSvc | policy, no startup change | D | D | D (Telemetry tweak) | M | not found as service | D (ErrorReporting -Disable) | D | - (has a separate Error Reporting item) | - | - | D | - |
| DiagTrack | D + stop (re-added Nov 2026) | D | D | D (Services + Telemetry tweaks) | D | D, rec=standard | D + firewall block | D | (Telemetry category) | - | - | D | - |
| MapsBroker | D (Location default-off) | D via Location | - | M (orig A) | ADS | D, rec=standard | - | - | - | - | - | D | - |
| lfsvc | D (Location default-off) | D via Location | - | D (Location tweak, Apr 2026) | M | app access policy only | - | config Status=0 | - | policy DisableLocation | - | D | - |
| StorSvc | default | - | - | M (orig A) | M | - | - | - | - | - | - | D | - |
| camsvc | default | - | - | - | M (orig A) | - | - | - | - | - | - | D | - |
| InventorySvc | default | - | - | - | M (orig A) | - | - | - | - | - | - | D | - |
| PcaSvc | D (disable-pca tweak) | D | D | - | M (orig A) | D, rec=standard | - | D (opt) | - | - | - | D | - |
| CDPSvc | default | - | - | - | M (orig A) | - | - | - | - | - | - | D | - |
| DusmSvc | default | - | - | - | not listed | - | - | - | - | - | - | D | - |
| WpnService | default | - (old notifications toggle) | - | - | M (orig A) | D, rec=strict, breaks notifications | - | - | - | - | - | D | - |
| TextInputManagementService | default | - | - | - | not listed | - | - | - | - | - | - | **A (kept)** | - |
| XboxGipSvc | default | - | - | - | M | - | - | D (opt DisableXboxLive) | D (opt) | - | - | D | - |
| XboxNetApiSvc / XblAuthManager / XblGameSave | default | - | - | - | M | D, rec=standard, caution | - | D (opt) | D (opt) | - | - | D | - |
| GameInputSvc | default | - | - | - | not listed | - | - | - | - | - | - | D | - |
| bthserv / BTAGService | Bluetooth toggle disables devices, not services | opt | - | - | M | - | - | - | D (opt) | - | - | D | - |
| NlaSvc | default (set to M by Enable Network Discovery) | - | - | - | M | D, rec=none (breaks connectivity status) | - | - | - | - | - | D | in never-stop list |
| Spooler | D opt (Disable Printing) | opt | - | - | A | not found | - | D (opt) | D (opt) | - | - | D | named in README as an example |
| iphlpsvc | default | - | - | - | A | - | - | - | - | - | - | D | - |
| DPS / WdiServiceHost / WdiSystemHost | default | - | WdiServiceHost + WdiSystemHost D | - | DPS A, Wdi M | DPS only stopped/started around SRUM cleanup | - | - | - | - | - | D | - |
| FontCache | default | - | - | - | A | - | - | - | - | - | - | D | - |
| wlidsvc | default | - | - | - | M | D, rec=strict ("breaks Microsoft Store and Microsoft Account sign-in") | - | - | - | - | - | D | - |
| TrkWks | default (reverted) | D | - | - | A | not found | - | - | - | - | - | D | - |
| OneSyncSvc | default (reverted) | D | - | - | not listed | D per-user, rec=strict | - | - | - | - | - | D | - |
| RasMan | default | - | - | - | M | - | - | - | - | - | - | D | - |
| LanmanWorkstation | default; Disable opt toggle | opt | - | - | A | - | - | SMB toggles | - (LanmanServer opt) | - | - | D | - |
| NVDisplay.ContainerLocalSystem | default; Disable opt with warning | opt | - | - | - | - | - | - | - | - | - | D (also NvContainerLocalSystem) | - |
| dmwappushservice | default | - | - | - | M | D, rec=standard | - | D (telemetry) | - | - | D (both scripts) | D | - |
| diagnosticshub.standardcollector | default (reverted) | D | D | - | M | D, rec=standard | - | D | - | - | - | D | - |
| UCPD / GpuEnergyDrv / NetBT / "Telemetry" (Intel) | NetBT D through File Sharing; others default (reverted) | all D | all D (UCPD + its velocity task too) | - | - | - | - | - | - | - | - | - | - |
| WSAIFabricSvc | - | - | - | - | - | - | - | - | - | M ("Disable_AI_Service_Auto_Start") | - | - | - |

### Cited findings by project

**AtlasOS (Atlas-OS/Atlas, 2026 native PowerShell rewrite)**
- Policy, quoted: "Atlas leaves most service and driver startup values at their Windows defaults... A generic startup override changes how Windows features behave, so it isn't a harmless performance tweak." — [services-startup-policy.md](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)
- The only startup changes Atlas makes: the File Sharing default-off sets the NetBT driver to 4; the Location default-off sets lfsvc and MapsBroker to Disabled and stops them; `disable-pca` sets PcaSvc to Disabled; `disallow-data-collection` disables and stops DiagTrack; and any toggles the user runs (for example Printing disables Spooler and PrintWorkFlowUserSvc). — [services-startup-policy.md](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)
- The install's services phase backs up all service startup values to `%windir%\AtlasModules\Other\winServices.reg` and then applies only FileSharing=Disable, Location=Disable and Indexing=Minimal. The code comment reads "Generic Windows service and driver startup values stay at their Windows defaults." — [Invoke-ServicesPhase.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Scripts/Install/Phases/Invoke-ServicesPhase.ps1)
- Reviewed-and-kept-default table, with reasons:
  - OneSyncSvc: Microsoft says mail, contacts and calendar break.
  - TrkWks: keeps shortcuts and OLE links working; disabling is "recommended only for fixed-function IoT".
  - diagnosticshub.standardcollector: IoT guidance says "Don't disable".
  - WerSvc: uses the ErrorReporting `Disabled` policy, "not a startup change".
  - wercplsupport and GpuEnergyDrv: left at default.
  - UCPD: "Protection stays on".
  - "Telemetry" (generic name, possibly vendor software): left at default.
  — [services-startup-policy.md](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)
- "VM gate": any new startup override needs a disposable-VM evidence record across all supported releases on x64 and ARM64. The record must cover update/repair flows, sleep, WER, default-app protection, file sharing and per-user provisioning. Advice written for VDI, Server or IoT "doesn't automatically apply to a general-purpose Windows 11 PC." — [services-startup-policy.md](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)
- Opt-in toggles:
  - SuperFetch: Disable sets SysMain to 4 and removes the rdyboost lower filter; Enable restores SysMain to 2. — [SuperFetch.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Toggles/Services/SuperFetch.ps1)
  - Printing: Spooler to 4, PrintWorkFlowUserSvc to 4, and the DISM printing features removed. — [Printing.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Toggles/Services/Printing.ps1)
  - Bluetooth: now disables the Bluetooth *devices* through PnP rather than changing service startup. — [Bluetooth.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Toggles/Services/Bluetooth.ps1)
  - NVIDIA Display Container LS: Disable sets 4 and stops it, with a warning that it "stops the NVIDIA Control Panel and most other NVIDIA driver features. It is meant for stripped drivers". — [NVidiaDisplayContainer.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Toggles/Services/NVidiaDisplayContainer.ps1)
  - Enable Network Discovery: sets eventlog to 2 and fdPHost, FDResPub, lmhosts, netman, NlaSvc and SSDPSRV to 3. — [NetworkDiscovery.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Toggles/Services/NetworkDiscovery.ps1)
- Delivery Optimization is handled by policy (`DODownloadMode=0`), not by disabling DoSvc. — [disable-delivery-optimization.psd1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Scripts/Tweaks/qol/windows-update/disable-delivery-optimization.psd1)
- Old Atlas 0.4.1 `services.yml` (Windows 10/11 era, header "Mostly upon IoT recommandation", citing the VDI, Server and IoT docs) set these to 4: OneSyncSvc, TrkWks, PcaSvc, DiagTrack, diagnosticshub.standardcollector.service, WerSvc, wercplsupport, UCPD, GpuEnergyDrv, NetBT, Telemetry. Its own comments flagged DiagTrack/diagnosticshub as "Microsoft recommendation - 'Do not disable'". — [Atlas 0.4.1 services.yml](https://github.com/Atlas-OS/Atlas/blob/0.4.1/src/playbook/Configuration/atlas/services.yml)

**ReviOS (meetrevision/playbook)**
- Sets to 4: dam, GpuEnergyDrv, NetBT, Telemetry (Intel), diagnosticshub.standardcollector.service, WerSvc, DiagTrack, wisvc, PcaSvc, WdiServiceHost, WdiSystemHost, tcpipreg (marked "experimental"), Wecsvc, UCPD (plus the "UCPD velocity" scheduled task).
- Commented out, so not applied: Beep, GraphicsPerfSvc, bam, Ndu.
- edgeupdate goes to Manual only, because "Disabling it breaks WebView installation via Visual Studio".
- condrv is forced to Automatic to fix error 0xd000003a (#184).
- It does not touch SysMain, WSearch, the Update services or Xbox.
— [services.yml](https://github.com/meetrevision/playbook/blob/main/src/Configuration/Tasks/services.yml)

**ChrisTitusTech/winutil**
- Current "Services - Set to Manual" (WPFTweaksServices): CscService=Disabled, DiagTrack=Disabled, MapsBroker=Manual, StorSvc=Manual, SharedAccess=Disabled. Each entry records its OriginalType for undo. Despite the name, 3 of the 5 entries set Disabled. — [tweaks.json](https://github.com/ChrisTitusTech/winutil/blob/main/config/tweaks.json); docs: [winutil.christitus.com services tweak](https://winutil.christitus.com/dev/tweaks/essential-tweaks/services/)
- Other service changes in winutil:
  - Telemetry tweak: DiagTrack and WerSvc to Disabled.
  - Location tweak: lfsvc to Disabled.
  - Search Indexing tweak (new): WSearch to Disabled, with the warning "file searches in Explorer and the Start menu become much slower... mainly useful on mechanical hard drives".
  — [tweaks.json](https://github.com/ChrisTitusTech/winutil/blob/main/config/tweaks.json); [PR #5223](https://github.com/ChrisTitusTech/winutil/pull/5223)
- Pre-April-2026 list (191 entries: 149 Manual, 28 Automatic, 11 Disabled, 3 AutomaticDelayedStart):
  - Disabled: AppVClient, AssignedAccessManagerSvc, DiagTrack, DialogBlockingService, NetTcpPortSharing, RemoteAccess, RemoteRegistry, UevAgentService, shpamsvc, ssh-agent, tzautoupdate.
  - Automatic Delayed Start: WSearch, BITS, MapsBroker.
  - Manual: UsoSvc, StorSvc, camsvc, InventorySvc, PcaSvc, CDPSvc and WpnService (all originally Automatic).
  - Left at Automatic: SysMain, Spooler, iphlpsvc, DPS, FontCache, TrkWks, LanmanWorkstation.
  — [tweaks.json at 9f972fd (parent of reduction commit)](https://github.com/ChrisTitusTech/winutil/blob/9f972fdac10440fafebe58c7b5b595c2af52f0b1/config/tweaks.json)

**privacy.sexy (undergroundwires)**, scripts with recommendation levels:
- `recommend: standard`: DiagTrack, MapsBroker ("may affect apps that rely on downloaded maps"), PcaSvc, XboxNetApiSvc/XblAuthManager/XblGameSave ("could impact apps needing Xbox Live login"), dmwappushservice, diagnosticshub.
- `recommend: strict`: WpnService (a compatibility table marks it as breaking on some builds), wlidsvc ("breaks Microsoft Store and Microsoft Account sign-in"), OneSyncSvc ("Mail and other applications... may not perform as intended").
- No recommendation, meaning opt-in only, with a caution:
  - DoSvc: "Big impact: breaks Windows Updates and Store downloads if not configured along with the related setting".
  - UsoSvc and WaaSMedicSvc (cites KB5005322).
  - wuauserv/BITS ("may lead to missed critical security patches").
  - NlaSvc: "breaks auto-reconnect, connectivity status, network identification".
- No service-disable scripts were found for WSearch, SysMain, Spooler, TrkWks or WerSvc.
— [windows.yaml](https://github.com/undergroundwires/privacy.sexy/blob/master/src/application/collections/windows.yaml)

**Sophia Script (farag2), Windows 11 module**
- `DiagTrackService -Disable` stops and disables DiagTrack and blocks its outbound firewall traffic. NOTE: "may prevent you from getting XBOX achievements and affect Feedback Hub".
- `ErrorReporting -Disable` stops WerSvc and sets it to Disabled; Enable puts it back to Manual. `RecommendedTroubleshooting` also resets WerSvc to Manual if it is disabled.
- The restore-point function re-enables VSS/swprv if they are Disabled.
- No SysMain, WSearch or DoSvc service changes were found in the W11 module.
— [Sophia.psm1 (W11)](https://github.com/farag2/Sophia-Script-for-Windows/blob/main/src/Sophia_Script_for_Windows_11/Module/Sophia.psm1)

**hellzerg/optimizer**, all opt-in toggles:
- Telemetry services: DiagTrack, diagnosticshub, dmwappushservice, DcpSvc.
- DisablePrintService: Spooler. DisableSuperfetch: SysMain.
- DisableCompatibilityAssistant: PcaSvc. DisableSearch: WSearch.
- DisableErrorReporting: WerSvc, wercplsupport.
- DisableXboxLive: XboxNetApiSvc, XblAuthManager, XblGameSave, XboxGipSvc, xbgm.
- Also SensorService, Fax and WMPNetworkSvc.
- Also SMB enable/disable (LanmanServer/LanmanWorkstation).
- DisableAutomaticUpdates uses policies (NoAutoUpdate/AUOptions=2, DODownloadMode=0). Its DoSvc `Start=4` and StopService lines are **commented out**. The Enable path carries the note "enable silent app install (Store app install/update is broken otherwise)".
— [OptimizeHelper.cs](https://github.com/hellzerg/optimizer/blob/master/Optimizer/OptimizeHelper.cs)

**optimizerDuck (itsfatduck)**
- "DisableUnusedLegacyServices" (comment: "Strictly DowngradeOnly"): Disables Fax, RemoteRegistry, RetailDemo, AJRouter, shpamsvc, AppVClient, AssignedAccessManagerSvc, DialogBlockingService, UevAgentService, NetTcpPortSharing and RemoteAccess. Sets CscService to Manual.
- Configurable "DisableOptionalFeatureServices":
  - Print: Spooler, PrintNotify.
  - Bluetooth: bthserv, BthAvctpSvc, BTAGService, BthHFSrv.
  - Xbox: XblAuthManager, XblGameSave, XboxGipSvc, XboxNetApiSvc.
  - Sharing: LanmanServer, FDResPub, fdPHost, SSDPSRV, upnphost, WMPNetworkSvc.
  - Biometrics: WbioSrvc.
  - Remote Desktop: TermService, UmRdpService, SessionEnv.
- Separate items: DisableSearchIndexing (WSearch) and Edge background (edgeupdate/edgeupdatem to Manual).
— [BloatwareAndServices.cs](https://github.com/itsfatduck/optimizerDuck/blob/HEAD/optimizerDuck/Domain/Optimizations/Categories/BloatwareAndServices.cs)
- Its docs describe changing startup types (for example Fax to Manual so it "only starts when you actually need it") rather than removing services. — [optimizerDuck "how it works"](https://optimizerduck.vercel.app/docs/guides/how-it-works)

**Raphire/Win11Debloat**
- The only service Start value it writes is WSAIFabricSvc=3 (Manual), in "Disable_AI_Service_Auto_Start". — [Disable_AI_Service_Auto_Start.reg](https://github.com/Raphire/Win11Debloat/blob/master/Regfiles/Disable_AI_Service_Auto_Start.reg)
- Location and telemetry are handled by policy/HKCU values, for example `DisableLocation=1`. — [Disable_Location_Services.reg](https://github.com/Raphire/Win11Debloat/blob/master/Regfiles/Disable_Location_Services.reg); [Disable_Telemetry.reg](https://github.com/Raphire/Win11Debloat/blob/master/Regfiles/Disable_Telemetry.reg)

**ntdevlabs/tiny11builder**
- tiny11maker sets only dmwappushservice to 4 in the offline image. — [tiny11maker.ps1](https://github.com/ntdevlabs/tiny11builder/blob/main/tiny11maker.ps1)
- tiny11Coremaker (described as "not suitable for regular use due to its lack of serviceability"):
  - sets wuauserv to 4 offline and again through RunOnce after OOBE;
  - points the WU UpdateServiceUrlAlternate at localhost;
  - **deletes** the WaaSMedicSvc and UsoSvc service keys;
  - sets the Defender services to 4.
  — [tiny11Coremaker.ps1](https://github.com/ntdevlabs/tiny11builder/blob/main/tiny11Coremaker.ps1)

**FR33THY Ultimate-Windows-Optimization-Guide, "8 Advanced/9 Services.ps1"**
- The original repo `FR33THYFR33THY/Ultimate-Windows-Optimization-Guide` returned 404 from the GitHub API on 2026-12-08. This analysis uses a fork: [gold-1337 fork, 9 Services.ps1](https://github.com/gold-1337/Ultimate-Windows-Optimization-Guide/blob/HEAD/8%20Advanced/9%20Services.ps1)
- "Services: Off" uses PowerRun (downloaded from sordum.org) to import a .reg file that sets 228 services to 4, 16 to 3 and 21 to 2. The script warns:
  - "This script does not support Wi-Fi."
  - "This script will intentionally run minimal services. Certain programs, settings and options may encounter issues or fail to run."
  - "If Windows fails to boot or log in... access your restore point".
- Disabled includes every service in the matrix (WSearch, SysMain, DoSvc, wuauserv, UsoSvc, BITS, WaaSMedicSvc, WerSvc, DiagTrack, MapsBroker, StorSvc, camsvc, InventorySvc, PcaSvc, CDPSvc, DusmSvc, WpnService, XboxGipSvc, XboxNetApiSvc, GameInputSvc, bthserv, BTAGService, NlaSvc, Spooler, iphlpsvc, DPS, WdiServiceHost, FontCache, wlidsvc, TrkWks, OneSyncSvc, lfsvc, RasMan, LanmanWorkstation, NVDisplay.ContainerLocalSystem, NvContainerLocalSystem). It also disables core services: EventLog, Schedule, BFE, mpssvc, Dnscache, PlugPlay, Themes, WlanSvc, VSS, sppsvc, TokenBroker, ClipSVC, Netlogon.
- Kept Automatic: AudioEndpointBuilder, Audiosrv, BrokerInfrastructure, CoreMessagingRegistrar, CryptSvc, DcomLaunch, DeviceInstall, Dhcp, LSM, Power, ProfSvc, RpcEptMapper, RpcSs, SENS, SystemEventsBroker, **TextInputManagementService**, UserManager, Wcmsvc, Winmgmt, gpsvc, nsi.
- "Services: Default" restores the full set.
— [fork, 9 Services.ps1](https://github.com/gold-1337/Ultimate-Windows-Optimization-Guide/blob/HEAD/8%20Advanced/9%20Services.ps1)

**lhceist41/GameShift**: see Q3.

**Microsoft baseline that projects cite**: The [Windows IoT Enterprise services guidance](https://learn.microsoft.com/windows/iot/iot-enterprise/optimize/services) is written for fixed-function devices. Atlas notes that its "No guidance" label means "leave the default" ([Atlas policy](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)).

### Inferences
- Projects agree on very little beyond DiagTrack (disabled by nearly all of them) and dmwappushservice/diagnosticshub (most). PcaSvc and WerSvc are common but contested; Atlas now handles WerSvc by policy only.
- Every project except FR33THY's guide and tiny11-Core avoids disabling the Windows Update stack (wuauserv/UsoSvc/WaaSMedicSvc/DoSvc/BITS) permanently. They use policies, or, in GameShift's case, stop the services temporarily.
- No project in this set touches TextInputManagementService (FR33THY explicitly keeps it Automatic, which suggests it is needed for keyboard input). DusmSvc and GameInputSvc are touched only by FR33THY.
- Comparing the matrices, the 2026 trend is toward feature-scoped, reversible toggles (Location, Printing, Bluetooth, Search) and away from bulk startup-type lists.

### Gaps
- **O&O ShutUp10++**: closed-source freeware, not an open-source repo. I did not fetch its setting list, so it is not in the matrix.
- **FR33THY**: the original repo was unreachable (404), and I could not confirm whether the fork matches FR33THY's latest version.
- **Not individually verified**: Sophia's Windows 10 modules and Sophia's older "Services" function, which historically disabled a list of services on Windows 10. Also hellzerg's full Win11 option set and optimizerDuck's Telemetry, Error Reporting and Location categories (only BloatwareAndServices.cs was read).
- **ReviOS**: its repo matched only `services.yml` by name. Other ReviOS files may change services inline (not checked).

## Q2. Which changes were later reverted, and why?

### Takeaway
There were three big reversals. (1) **winutil** dropped its long "Set to Manual" list in April 2026 (commit "tweak service reduction"), and in May removed the Disabled entries for RemoteAccess, RemoteRegistry and ssh-agent because "it dosen't make sense" for a "Manual" tweak to disable things. (2) **Atlas** went from disabling 11 services and drivers (0.4.1) to Windows defaults for most of them, under a written evidence policy. It then re-added DiagTrack disabling in Nov 2026. (3) **hellzerg optimizer** commented out its DoSvc disable, and ReviOS keeps edgeupdate at Manual to avoid breaking WebView installs.

### Cited findings
- winutil commit `87a5779f` "tweak service reduction" (2026-04-21) removed most entries from WPFTweaksServices (384 changed Name/StartupType lines). The old description being replaced read: "Turns a bunch of system services to manual that don't need to be running all the time. This is pretty harmless as if the service is needed, it will simply start on demand." — [commit 87a5779f](https://github.com/ChrisTitusTech/winutil/commit/87a5779f0b610743b090fd0d72fb0ab179b97101); old text in [tweaks.json @ 9f972fd](https://github.com/ChrisTitusTech/winutil/blob/9f972fdac10440fafebe58c7b5b595c2af52f0b1/config/tweaks.json)
- winutil PR #4466 "Make WPFTweaksServices do what it says" (merged 2026-05-12, resolves #4471):
  - removed RemoteAccess=Disabled, RemoteRegistry=Disabled, ssh-agent=Disabled, TermService=Manual, TroubleshootingSvc=Manual and seclogon=Manual;
  - reason given: the tweak promises Manual, so it shouldn't "disable ssh or ensure attack vectors are disabled imagine you ran winutil than wanted to connect to someones else machine than boom you can't".
  — [commit 2d605f18 / PR #4466](https://github.com/ChrisTitusTech/winutil/commit/2d605f1875159364257b448de4ca2a71dc057b50)
- winutil also moved the `SvcHostSplitThresholdInKB` registry tweak into WPFTweaksServices (#4364, Apr 2026) and then back out of it (#5170, Oct 2026). — [commit list for tweaks.json](https://github.com/ChrisTitusTech/winutil/commits/main/config/tweaks.json)
- winutil added lfsvc=Disabled to the Location tweak in #4307 (Apr 2026). The value was written as "Disable" (invalid), with a trailing space in the name "lfsvc ", and was fixed to canonical "Disabled" in #4972 (Aug 2026). — [commit 3ceea1b9](https://github.com/ChrisTitusTech/winutil/commit/3ceea1b9c1266428b85c629347ba007f12784827); [commit 87a0eb86](https://github.com/ChrisTitusTech/winutil/commit/87a0eb863779b703d0767bba85350758db068e9e)
- Older winutil issue #1733: XboxGipSvc set to Manual by winutil stuck in "Starting". Resetting the apps fixed it; no root cause was confirmed. — [issue #1733](https://github.com/ChrisTitusTech/winutil/issues/1733)
- Atlas 0.4.1 disabled OneSyncSvc, TrkWks, diagnosticshub, WerSvc, wercplsupport, UCPD, GpuEnergyDrv and Telemetry ([0.4.1 services.yml](https://github.com/Atlas-OS/Atlas/blob/0.4.1/src/playbook/Configuration/atlas/services.yml)). In the 2026 policy all of these are "Windows default", or policy-only for WerSvc, with reasons such as mail/calendar breakage and shortcut/OLE link tracking ([services-startup-policy.md](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md)). The policy doc dates from the July 2026 "complete native PowerShell rewrite" ([commit c90feb96](https://github.com/Atlas-OS/Atlas/commit/c90feb961f7f402793662602652321b404783b20)).
- Atlas commit `bbfacd3a` "fix(privacy): disable the DiagTrack service" (2026-11-23) re-added DiagTrack disabling. Atlas commits `7ea8d0b9`/`68241686` (2026-11-26): File Sharing now starts a stopped firewall service (mpssvc) for its rule changes and leaves it running. — [Atlas commit history for the policy doc](https://github.com/Atlas-OS/Atlas/commits/main/docs/services-startup-policy.md)
- Atlas user-reported breakage tied to its defaults:
  - [#1587 "Location Services"](https://github.com/Atlas-OS/Atlas/issues/1587): maps can't locate the user even after Enable Location; closed as completed.
  - [#1675](https://github.com/Atlas-OS/Atlas/issues/1675): Store error 0x80073CF9 blocks Gaming Services updates; closed as duplicate.
  - [#1285](https://github.com/Atlas-OS/Atlas/issues/1285): "Enable Network Discovery Services doesn't work".
  - [PR #1600](https://github.com/Atlas-OS/Atlas/pull/1600): fixes services-stage indexing and file-sharing script behavior.
  - Community [PR #1266](https://github.com/Atlas-OS/Atlas/pull/1266) "Disabled more services & scheduled tasks" (2024) was closed. The current policy shows the project moved the opposite way.
- Atlas ships a "Set services to defaults.cmd" troubleshooting script and a backup of all startup values (winServices.reg). — [Atlas repo tree, 9. Troubleshooting](https://github.com/Atlas-OS/Atlas/tree/main/package/Executables/AtlasDesktop); [Invoke-ServicesPhase.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Scripts/Install/Phases/Invoke-ServicesPhase.ps1)
- hellzerg optimizer keeps the DoSvc `Start=4`/`StopService("DoSvc")` lines in DisableAutomaticUpdates as comments, so they don't run. Its re-enable path notes that Store app install/update "is broken otherwise". — [OptimizeHelper.cs](https://github.com/hellzerg/optimizer/blob/master/Optimizer/OptimizeHelper.cs)
- ReviOS documents its compromises in code comments:
  - edgeupdate is set to Manual, not Disabled ("breaks WebView installation via Visual Studio");
  - Beep, GraphicsPerfSvc, bam and Ndu disables are commented out;
  - condrv is forced to Automatic to fix 0xd000003a (issue #184).
  — [ReviOS services.yml](https://github.com/meetrevision/playbook/blob/main/src/Configuration/Tasks/services.yml)
- privacy.sexy keeps the Update-stack and NlaSvc disables unrecommended and documents the breakage inline, such as DoSvc "breaks Windows Update & Store downloads". — [windows.yaml](https://github.com/undergroundwires/privacy.sexy/blob/master/src/application/collections/windows.yaml)

### Inferences
- Atlas's DiagTrack history (disabled in 0.4.1, re-added as a "fix" in Nov 2026 after the July rewrite) suggests the rewrite may briefly have left DiagTrack at its default. This is unverified; I did not diff the July rewrite.
- The common thread in the reverts is breakage of features users expect: remote access, mail/calendar sync, Store/WebView/Gaming Services installs, location and network discovery. Measured performance problems were not the reason.

### Gaps
- I did not find a winutil PR body or issue explaining *why* the 191-entry list was cut in 87a5779f. The commit message is just "tweak service reduction", and the GitHub API returned no linked PR.
- I did not read the text of winutil issue #4471 (only PR #4466's body).
- I did not search exhaustively for issues about Atlas 0.4.x TrkWks/OneSyncSvc breakage. The reasons above come from the policy doc, not from issues.

## Q3. Does any project stop services only during gaming, instead of disabling them permanently?

### Takeaway
Yes. GameShift is the clear case. During a game session it stops a fixed set (wuauserv, UsoSvc, DoSvc, BITS, WSearch), journals the original state, refuses to stop a never-stop list (including NlaSvc, Dnscache, Audio and anti-cheat services), and restarts everything on exit or after a crash. None of the playbooks or debloaters does session-scoped stopping; they change startup types permanently, though usually reversibly.

### Cited findings
- GameShift `ServiceSuppressor` "Pauses the Windows services that can start downloads, installs or indexing during a game: Windows Update, Update Orchestrator, Delivery Optimization, BITS and Windows Search." — [ServiceSuppressor.cs](https://github.com/lhceist41/GameShift/blob/HEAD/src/GameShift.Core/Optimization/ServiceSuppressor.cs)
- It keeps a never-stop list, quoted as "stopping any of these causes system instability, networking failure, or audio loss":
  - core: RpcSs ("instant freeze"), RpcEptMapper, DcomLaunch, LSM, CoreMessagingRegistrar, Winmgmt, BrokerInfrastructure, Power, EventLog;
  - networking: NlaSvc ("breaks networking"), Wcmsvc, nsi, Dhcp, Dnscache;
  - audio: AudioSrv, AudioEndpointBuilder;
  - anti-cheat: vgc (Vanguard), BEService, EasyAntiCheat, EasyAntiCheat_EOS.
  — [ServiceSuppressor.cs](https://github.com/lhceist41/GameShift/blob/HEAD/src/GameShift.Core/Optimization/ServiceSuppressor.cs)
- It enumerates running dependents before stopping. It refuses to cascade into never-stop services and records the restart list *before* the stop, so a crash mid-stop is still undone. A test harness found that stopping a tier service "left its dependent WdiSystemHost stopped after the session". — [ServiceSuppressor.cs](https://github.com/lhceist41/GameShift/blob/HEAD/src/GameShift.Core/Optimization/ServiceSuppressor.cs)
- The README describes pausing non-essential services during gameplay, naming telemetry, indexing and Print Spooler as examples. It defers scheduled tasks, saves and restores original start types when the game closes, and uses a lockfile (`%AppData%/GameShift/active_session.json`) for crash recovery. Requirements: Windows 10 2004+/11, admin, .NET 9. — [GameShift README](https://github.com/lhceist41/GameShift) (via search summary)
- Contrast: the playbooks and debloaters (Atlas, ReviOS, winutil, privacy.sexy, Sophia, optimizer, optimizerDuck, FR33THY, tiny11) all write persistent `Start` values. Most provide an undo path:
  - winutil stores `OriginalType` ([tweaks.json](https://github.com/ChrisTitusTech/winutil/blob/main/config/tweaks.json));
  - Atlas backs up winServices.reg ([Invoke-ServicesPhase.ps1](https://github.com/Atlas-OS/Atlas/blob/main/package/Executables/AtlasModules/Scripts/Install/Phases/Invoke-ServicesPhase.ps1));
  - FR33THY has "Services: Default" ([fork](https://github.com/gold-1337/Ultimate-Windows-Optimization-Guide/blob/HEAD/8%20Advanced/9%20Services.ps1)).
- Sophia stops wuauserv only temporarily, inside its SoftwareDistribution cleanup task (it waits for the "Stopped" status). That is maintenance, not gaming. — [Sophia.psm1](https://github.com/farag2/Sophia-Script-for-Windows/blob/main/src/Sophia_Script_for_Windows_11/Module/Sophia.psm1)

### Inferences
- GameShift's code and README differ. The code's session list covers Update/BITS/Search, while the README also names telemetry and Spooler. Other tiers may exist elsewhere; I read only ServiceSuppressor.cs.
- GameShift's never-stop list amounts to a practical "do not touch while gaming" list (networking, audio, RPC, anti-cheat). It conflicts directly with FR33THY disabling Dnscache, NlaSvc and EventLog.

### Gaps
- I did not read GameShift's tier configuration or ScheduledTaskSuppressor, so I can't confirm whether Spooler or telemetry stops happen in the current build.
- I found no other open-source project in this list with session-scoped service stopping.

## Q4. Does winutil set most services to Manual instead of Disabled, and what reasoning does it give?

### Takeaway
It did until April 2026: 149 of 191 entries were Manual, with only 11 Disabled. The stated rationale was "pretty harmless as if the service is needed, it will simply start on demand." The current tweak has only 5 entries, and 3 of them are Disabled. The reasoning from PR #4466 is that a "Manual" tweak should not hard-disable things users may need.

### Cited findings
- Old description: "Turns a bunch of system services to manual that don't need to be running all the time. This is pretty harmless as if the service is needed, it will simply start on demand." Count: Manual 149, Automatic 28, Disabled 11, AutomaticDelayedStart 3. — [tweaks.json @ 9f972fd](https://github.com/ChrisTitusTech/winutil/blob/9f972fdac10440fafebe58c7b5b595c2af52f0b1/config/tweaks.json)
- Notable: the old list *kept* several services Automatic (SysMain, Spooler, FontCache, DPS, TrkWks, iphlpsvc, LanmanWorkstation) and used Delayed Start for WSearch, BITS and MapsBroker. So it was not purely "everything to Manual". — [tweaks.json @ 9f972fd](https://github.com/ChrisTitusTech/winutil/blob/9f972fdac10440fafebe58c7b5b595c2af52f0b1/config/tweaks.json)
- Current content and title: "Services - Set to Manual" / "Sets some services to Manual startup." Entries: CscService D, DiagTrack D, MapsBroker M, StorSvc M, SharedAccess D. — [tweaks.json](https://github.com/ChrisTitusTech/winutil/blob/main/config/tweaks.json); [winutil docs](https://winutil.christitus.com/dev/tweaks/essential-tweaks/services/)
- PR #4466 reasoning (removing Disabled for ssh-agent, RemoteRegistry, RemoteAccess): the tweak says Manual, so it "dosen't make sense for it to do something like disable ssh". — [PR #4466 / commit 2d605f18](https://github.com/ChrisTitusTech/winutil/commit/2d605f1875159364257b448de4ca2a71dc057b50)
- Microsoft's own position (used by Atlas as a counterpoint) is that "Manual" in service tables does not make a service unnecessary, and that IoT/VDI/Server tables apply only to their own deployment types. — [Atlas policy](https://github.com/Atlas-OS/Atlas/blob/main/docs/services-startup-policy.md); [MS IoT services](https://learn.microsoft.com/windows/iot/iot-enterprise/optimize/services)

### Inferences
- The "Manual = harmless, starts on demand" argument only holds for trigger- or demand-started services. For services with no trigger, and that nothing calls through COM/RPC, Manual is effectively Disabled until something starts them. That is likely why winutil still left some services Automatic.
- winutil's own Disabled entries in today's "Manual" tweak (DiagTrack, CscService, SharedAccess) mean the tweak's name no longer fully matches what it does.

### Gaps
- I found no winutil maintainer statement explaining the April 2026 reduction itself.
- Measurements: none of the projects publish benchmarks showing gaming gains from their service changes. I found no measured data in any of the sources.
