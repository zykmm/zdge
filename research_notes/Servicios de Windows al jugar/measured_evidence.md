# Measured evidence vs folklore: which Windows 11 services actually cost CPU, wakeups, disk I/O or DPC latency during gaming

Research date: 2026-12-08. Researcher budget: about 17 tool calls. Some sources are Windows 10-era or Insider-only; each is flagged. Several requested sources (Hardware Unboxed, Gamers Nexus, Digital Foundry, ComputerBase, Blur Busters) turned up **no controlled service or debloat frametime test**. Those absences are recorded under Gaps.

## Q1. What does official Microsoft documentation say about service safety, svchost split, trigger-start, and the specific services (DoSvc, SysMain, WSearch, StorSvc, camsvc, InventorySvc, PcaSvc, CDPSvc, DusmSvc, DiagTrack, UsoSvc, WaaSMedicSvc)?

### Takeaway
Microsoft's current service table (Windows IoT Enterprise "Guidance on configuring system services", updated 2026-06-25, covering Windows 11 IoT Enterprise) is the authoritative safety list. It marks **DoSvc, DusmSvc, SysMain, UsoSvc, WaaSMedicSvc, BFE, RpcSs, Power, Schedule and Winmgmt** as "Don't disable". It marks **DiagTrack, CDPSvc, CDPUserSvc, camsvc, PcaSvc, WSearch, wuauserv, BITS, NlaSvc, Audiosrv** as "OK to disable", and **StorSvc** as "No guidance". The guidance concerns *disabling startup* for fixed-function devices and says nothing about gaming performance. Microsoft publishes no frametime or latency numbers for any service.

### Cited Findings
**Guidance definitions and scope**
- The guidance has three categories. "No guidance": "The effect of disabling these services isn't fully evaluated... the default configuration of these services shouldn't be changed." "OK to disable": safe for "security-focused enterprises that don't use it". "Don't disable": "impacts essential functionality". The stated purpose is to "increase the security posture or reduce resource overhead" on fixed-function devices. Applies to Windows 11 IoT Enterprise, Windows 10 IoT Enterprise and LTSC 2021. — [Microsoft Learn: Guidance on configuring system services (IoT Enterprise)](https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services)

**Per-service ratings (same source)**

| Service | Default start | Rating | Microsoft's description |
|---|---|---|---|
| DiagTrack (Connected User Experiences and Telemetry) | Automatic | OK to disable | Event-driven collection and transmission of diagnostic data |
| CDPSvc (Connected Devices Platform) | Automatic | OK to disable | Connected Devices and Universal Glass scenarios |
| CDPUserSvc (per-user) | Automatic | OK to disable | Dependencies include Network Connection Broker, RPC and TCP/IP |
| camsvc (Capability Access Manager) | Manual | OK to disable | "managing UWP apps access to app capabilities" |
| PcaSvc (Program Compatibility Assistant) | Automatic | OK to disable | Monitors programs and detects known compatibility problems |
| WSearch (Windows Search) | Manual (as listed) | OK to disable | Content indexing and property caching |
| wuauserv (Windows Update) | Manual | OK to disable | Disabling prevents Windows Update |
| BITS | Manual | OK to disable | "Transfers files in the background using idle network bandwidth" |
| NlaSvc | Automatic | OK to disable | "If this service is stopped, configuration information might be unavailable" |
| Audiosrv / AudioEndpointBuilder | Manual | OK to disable | Device-scenario rating only. Stopping them stops all audio |
| BcastDVRUserService, CaptureService | Manual | OK to disable | Game recording, screen capture |
| StorSvc (Storage Service) | Automatic (Delayed Start) | No guidance | "storage settings and external storage expansion" |
| netprofm (Network List Service) | Manual | No guidance | Notifies apps when network properties change |
| DoSvc (Delivery Optimization) | Automatic | Don't disable | Content delivery optimization tasks |
| DusmSvc (Data Usage) | Automatic | Don't disable | Data limits and metered networks |
| SysMain | Automatic | Don't disable | "Maintains and improves system performance over time" |
| UsoSvc (Update Orchestrator) | Manual | Don't disable | "Windows Update (incl. WSUS) depends on this service" |
| WaaSMedicSvc (Windows Update Medic) | Manual | Don't disable | No description given |
| BFE, mpssvc, RpcSs, RpcEptMapper, Power, Schedule, EventLog, Winmgmt, BrokerInfrastructure, SystemEventsBroker, TimeBroker, CoreMessagingRegistrar, WpnService, Dhcp, Dnscache, FontCache, GraphicsPerfSvc | various | Don't disable | Core system services |

- **InventorySvc does not appear** in the IoT Enterprise table (searched; no match). — [Microsoft Learn: IoT Enterprise services](https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services)

**svchost split**
- Starting with Windows 10 1703, services are split into their own svchost process. This happens automatically on Client Desktop SKUs with "more than 3.5 GB" of RAM; at 3.5 GB or less they stay grouped. The VM test thresholds are 3484 MB (grouped) and 3486 MB (split).
- Microsoft lists "per-service CPU, I/O and memory management" and per-service diagnostics as benefits. Instance counts run about "17-21 for grouped services, and 67-74 for separated services".
- Exceptions: BFE and mpssvc stay grouped, as do RPC Endpoint Mapper and RPC. These are marked by `SvcHostSplitDisable=1` under HKLM\SYSTEM\CurrentControlSet\Services\<svc>.
- Source: [Microsoft Learn: Service host grouping in Windows 10](https://learn.microsoft.com/en-us/windows/application-management/svchost-service-refactoring) (Windows 10-era page, updated 2025-09-24, still applies to Windows 11).

**Trigger-start**
- A service can register through `ChangeServiceConfig2(SERVICE_CONFIG_TRIGGER_INFO)` to be started or stopped when a trigger event occurs (device interface arrival, firewall port events, and so on). The SCM sends `SERVICE_CONTROL_TRIGGEREVENT` when a trigger fires while the service is running. "A service that has dependent services running cannot be stopped in response to a trigger event." Trigger start/stop is not guaranteed under low memory. sc.exe can query triggers (`sc qtriggerinfo`). Available since Windows 7 / Server 2008 R2. — [Microsoft Learn: Service Trigger Events](https://learn.microsoft.com/en-ie/Windows/Win32/services/service-trigger-events); [SERVICE_TRIGGER structure](https://learn.microsoft.com/en-us/windows/win32/api/winsvc/ns-winsvc-service_trigger)

**Delivery Optimization (DoSvc)**
- "Delivery Optimization only starts when an application or service, integrated with Delivery Optimization, starts a download."
- "when the Delivery Optimization service (dosvc) is idle, it shuts down and hence stops listening on the 7680 port." Idle means no downloads or uploads are in progress.
- Default bandwidth target is "no more than 45% of the available bandwidth during a background download or 90% for an interactive, foreground download". LAN-peer transfers are not throttled.
- Since Windows 11 22H2, DO uses LEDBAT and rLEDBAT (low-priority congestion control) for background transfers.
- Peering is on by default. To turn it off, Microsoft says to set DownloadMode=0; mode 100 (Bypass) is deprecated in Windows 11 and causes error 0x80d03002.
- "Disabling Delivery Optimization doesn't prevent content from downloading."
- Source: [Microsoft Learn: Delivery Optimization FAQ (updated 2026-10-01)](https://learn.microsoft.com/en-us/windows/deployment/do/waas-delivery-optimization-faq)

**Windows Search indexer backoff**
- Microsoft's troubleshooting page lists the status "Indexing speed is reduced because of user activity": the indexer "has slowed its progress because the user is interacting with the device". — [Microsoft Learn: Troubleshoot Windows Search performance](https://learn.microsoft.com/en-us/troubleshoot/windows-client/shell-experience/windows-search-performance-issues)
- The policy `DisableBackoff` (HKLM\SOFTWARE\Policies\Microsoft\Windows\Windows Search, 1 = backoff disabled) controls this. Backoff is on by default. — [TenForums tutorial](https://www.tenforums.com/tutorials/93655-enable-disable-indexer-backoff-windows.html); [NinjaOne](https://www.ninjaone.com/blog/enable-or-disable-indexer-backoff)
- A Windows 10 Insider build (2020) was reported to stop or throttle the indexer when Game Mode is ON, in power-saving mode, or when the display is off. This is Windows 10-era and Insider-only; I found no confirmation that it shipped. — [TechSpot](https://www.techspot.com/news/83454-windows-10-next-major-update-could-improve-system.html)
- Windows 11 users report that backoff is not honored and the indexer uses full resources. This is anecdotal. — [ElevenForum thread](https://www.elevenforum.com/t/indexer-backoff-not-working-indexer-isnt-respecting-user-activity-and-uses-full-resources-as-if-backoff-is-disabled.20765)

**InventorySvc (Inventory and Compatibility Appraisal service)**
- A Microsoft Q&A answer: "InventorySvc is not the Appraiser itself. Instead, it manages when to trigger Appraiser and Inventory tasks". It "remains active for five minutes" after its last RPC call before shutting down. — [Microsoft Q&A](https://learn.microsoft.com/en-us/answers/questions/2258983/inventory-and-compatibility-appraisal-service-in-m)

### Inferences
- Many services gamers target (DoSvc, InventorySvc, WSearch on demand, camsvc, BITS) are **demand- or trigger-started and idle-stop on their own**. Stopping them at game launch mostly stops something that would already be idle, unless it is mid-task.
- Because of the svchost split (more than 3.5 GB RAM), Task Manager, Process Explorer or `tasklist /svc` attribute CPU and I/O to individual services. Users can measure rather than guess.
- The IoT table rates "disable" for fixed-function devices. A "Don't disable" rating for DoSvc and SysMain reflects functional dependencies, not measured gaming cost.

### Gaps
- I did not fetch the older "Guidance on disabling system services on Windows Server 2016 with Desktop Experience" page (learn.microsoft.com/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server). The IoT Enterprise page is the current Windows 11-applicable equivalent.
- I did not fetch the per-user services doc (learn.microsoft.com/windows/application-management/per-user-services-in-windows). Per-user service behavior (the _xxxx suffix and template services) is unverified here.
- No official Microsoft documentation of SysMain/Superfetch behavior under gaming load was found. There is no Microsoft doc on StorSvc's Storage Sense schedule, PcaSvc or DusmSvc CPU cost.

## Q2. What measured tests exist (frametimes, LatencyMon, WPA traces) of stopping services or of debloated Windows (AtlasOS, ReviOS, tiny11) vs stock?

### Takeaway
**No rigorous, independent, multi-game frametime study of service-stopping or debloated Windows 11 vs stock was found.** The strongest numbers come from the AtlasOS project itself (one game, one rig). PCGH's independent AtlasOS test (July 2024) is paywalled. Independent sources report gains of "a few FPS at most, often within run-to-run variance". The best *measured* evidence on services comes from ETW/WPA traces of specific bugs, where a service pins a core for minutes. That is a real but intermittent cost, not a constant tax.

### Cited Findings
**AtlasOS**
- The AtlasOS forum reports a Valorant 1% low of about 665 vs about 801 FPS (Haven map). This is vendor or community data. — [forum.atlasos.net](https://forum.atlasos.net/d/763-atlas-v031-benchmark)
- PCGH relays the project's claim of a Valorant 1% low going from 217.5 to 365.91, and notes it was not extended to other games. — [PCGH Extreme forum](https://extreme.pcgameshardware.de/threads/647174)
- PCGH ran its own test, "AtlasOS: Das Spieler-Windows geprüft – wirklich mehr Fps?" (Richard Engel and Sven Bauduin, 2024-07-03, PCGH 06/2024). The results are behind the PLUS paywall and I could not retrieve them. — [PCGH](https://www.pcgameshardware.de/Windows-Software-277633/Specials/AtlasOS-Windows-11-mit-mehr-Fps-1446790/)
- NJ Tech (YouTube), relayed by Noticias3D, found AtlasOS ahead in each game tested, some by tiny margins (about 1 FPS in Hogwarts Legacy). Methodology unverified. — [Noticias3D](https://www.noticias3d.com/noticia/99377/windows-11-frente-atlasos-gaming.html)

**tiny11 and debloat scripts**
- TechYorker (Windows 11 24H2): "Tiny11 didn't deliver a consistent 'FPS boost,' because it keeps the same core scheduler, drivers, and rendering stack as stock Windows 11." — [TechYorker](https://techyorker.com/tiny11-hands-on-how-much-lighter-is-windows-11-without-the-extra-bloat/)
- Brutal Optimizer reports a few FPS at most, often within variance, and a few hundred MB to about 1 GB less idle RAM. This is a blog with methodology unclear. — [Brutal Optimizer](https://brutaloptimizer.com/blog/are-windows-debloat-scripts-safe-tiny11-atlas)
- A Tom's Hardware forum thread says benchmarks show no gaming benefit from minimal Windows 11 installs. Secondhand. — [Tom's Hardware forum](https://forums.tomshardware.com/threads/installing-tiny-11-on-a-pure-gaming-build.3825244/)

**Traced service CPU bugs (real measured costs)**
- **InventorySvc** (aeinv.dll 10.0.26100.5074, so Windows 11 24H2-era; post dated 2026-01-13). An ETW trace analyzed in WPA shows the service "pegs a core for multiple minutes". `UpdateSoftwareInventoryWTCEx` took 27 s with Defender off, per-app records took 2–10 s each, and with Defender on all cores were pegged for several minutes. The root cause is `File::GetFilesFromCache` copying a 14,732-entry vector (816 B per entry, about 18 MB) on every call, about 9 GB copied for roughly 500 apps. The scheduled task runs every 6 hours. — [bugs.fish: The appraisal service and its vectors](https://bugs.fish/post/the_appraisal_service_and_its_vectors/)
- **Cross Device Service** (Phone Link, related to CDP). In June 2024 Insider builds, Microsoft acknowledged high CPU, reported as "up to 10%" CPU, and said it had identified the cause with no fix yet. This was Insider-only at the time. — [Tom's Hardware](https://www.tomshardware.com/software/windows/windows-11-cross-device-service-bug-eats-cpu-resources-microsoft-identifies-cause-but-no-fix-ready-yet); [BetaNews 2024-06-17](https://betanews.com/2024/06/17/yes-microsoft-cross-device-service-is-causing-high-cpu-usage-in-windows-11-no-there-is-no-fix/); [Neowin](https://www.neowin.net/news/microsoft-windows-11-cross-device-service-high-cpu-usage-bug-is-real/)
- **camsvc**
  - Windows 11 build 26200 (25H2): `CapabilityAccessManager.db-wal` grew about 1.4–1.9 GB/day, which means continuous disk writes. One case was traced to Dell SmartByte repeatedly triggering capability-access checks and stopped after uninstalling it. Thread dated 2026-04 to 2026-08. A volunteer moderator says it was "resolved in the June update"; this is unconfirmed by Microsoft. — [Microsoft Q&A](https://learn.microsoft.com/en-au/answers/questions/5856859/why-is-capability-access-manager-growing-1-9gb-day); [Tech Community WAL fix thread](https://techcommunity.microsoft.com/discussions/windows11/fix-for-capabilityaccessmanager-db-wal-growing-huge-in-windows-11/4524594)
  - Windows 11 24H2 build 26100.6899 (KB5066835): users report app freezes when accessing the camera or mic, tied to camsvc. Disabling camsvc stops the freezes but breaks camera and mic access. — [Tech Community thread](https://techcommunity.microsoft.com/discussions/windows11/windows-11-24h2-build-26100-6899-kb5066835-%E2%80%94-apps-freeze-when-accessing-camera-o/4461912)
  - Separate Q&A reports of camsvc at 80–90% CPU. Anecdotal. — [TheWindowsClub summary](https://www.thewindowsclub.com/capability-access-manager-service-high-cpu-usage)
- **WMI (Winmgmt / WmiPrvSE)**. Microsoft: "In most scenarios, the CPU is consumed by the WmiPrvse.exe process". The usual cause is a *client* app issuing heavy queries, not the service itself. The diagnostic step is `sc config winmgmt type= own` plus the WMI-Activity Operational log to find the querying process. — [Microsoft Learn: Troubleshoot WMI high CPU](https://learn.microsoft.com/en-us/troubleshoot/windows-server/system-management-components/troubleshoot-wmi-high-cpu-issues)

**Timer resolution and wakeups (Bruce Dawson / randomascii)**
- The default timer interval is "15.625 ms" (64 Hz). Before Windows 10 2004, any process's `timeBeginPeriod` raised the rate globally ("lowest-request-sets-the-rules"). From 2004 on, `Sleep(1)` in processes that did not call `timeBeginPeriod` stays at about 64 wakeups per second even when the global resolution is 2 ms.
- Dawson describes "8+ ms" sleep intervals as a good number for idle power efficiency. Chromium caps at 125 Hz (8 ms) on battery.
- The article does not cover Windows 11 changes. Commenters mention `GlobalTimerResolutionRequests`, which is unverified.
- Source: [randomascii: Windows Timer Resolution: The Great Rule Change (2020-10-04)](https://randomascii.wordpress.com/2020/10/04/windows-timer-resolution-the-great-rule-change/)

**DPC/ISR latency**
- No controlled before/after LatencyMon study of stopping services was found.
- Forum LatencyMon reports point at *drivers*: Wdf01000.sys (ISR), dxgkrnl.sys, nvlddmkm.sys, ndis.sys, storport.sys, HDAudBus.sys. — [Microsoft Q&A high DPC in online games](https://learn.microsoft.com/en-us/answers/questions/5519676/high-dpc-latency-issues-in-online-games-ntoskrnl-e); [Intel support article on Wdf01000/dxgkrnl](https://www.intel.com/content/www/us/en/support/articles/000101746.html)
- Wccftech argues "the correct approach is not to disable twenty Windows services and hope for the best". It also says high ndis.sys DPC usually indicates the NIC driver beneath it. — [Wccftech DPC guide](https://wccftech.com/how-to/how-to-diagnose-and-fix-high-dpc-latency-in-windows/)

### Inferences
- DPCs and ISRs run in kernel drivers. User-mode services (svchost-hosted) cannot directly create DPC latency except indirectly, by driving I/O such as network transfers (DoSvc/BITS through ndis) or disk (indexer, SysMain prefetch through storport). The literature found treats drivers, not services, as the DPC culprits.
- The measurable service costs are **episodic** (InventorySvc appraisal every 6 h pinning a core, indexer catch-up, camsvc WAL write storms, Windows Update scans and installs) rather than a steady background tax. A targeted "pause during game" approach fits this evidence better than permanent disabling.
- The debloat-OS FPS claims rest on single-game, vendor-run data. Independent reviewers report no consistent average-FPS benefit.

### Gaps
- No frametime-based service or debloat tests found from Hardware Unboxed, Gamers Nexus, Digital Foundry, TechSpot, ComputerBase, Tom's Hardware (review side) or Blur Busters. These may exist as videos not indexed by search.
- PCGH's AtlasOS numbers are paywalled and unretrieved.
- ReviOS: no measured data found.
- No randomascii post specifically on a Windows service wasting CPU was surfaced by search. His known WMI/search-related posts were not retrieved.
- No measured data on SysMain's effect on frametimes on SSD/NVMe Windows 11 systems was found.

## Q3. Which services restart themselves after being stopped, and on what triggers? Side effects of repeated stopping?

### Takeaway
DoSvc, InventorySvc and similar services are **designed** to start on demand and idle-stop, so they come back whenever a caller (Windows Update, Store, Edge, scheduled tasks) needs them. WaaSMedicSvc exists specifically to "remediate" Windows Update components and can re-enable disabled update services. Microsoft documents this only tersely (rating it "Don't disable" with no description); the details come from community and third-party sources. I found no evidence that a plain runtime `sc stop` (without changing the start type) triggers Medic repair. Medic targets *disabled/broken configuration*, but I could not verify this from official documentation.

### Cited Findings
- DoSvc is demand-started by integrated callers and shuts down when idle. — [Microsoft Learn DO FAQ](https://learn.microsoft.com/en-us/windows/deployment/do/waas-delivery-optimization-faq)
- InventorySvc is RPC-triggered and stays up for 5 minutes after the last call. — [Microsoft Q&A](https://learn.microsoft.com/en-us/answers/questions/2258983/inventory-and-compatibility-appraisal-service-in-m). Its scheduled appraisal runs every 6 hours. — [bugs.fish](https://bugs.fish/post/the_appraisal_service_and_its_vectors/)
- Services can be configured to start or stop on trigger events (device, network, firewall port, group policy, custom ETW). The SCM delivers SERVICE_CONTROL_TRIGGEREVENT. — [Microsoft Learn: Service Trigger Events](https://learn.microsoft.com/en-ie/Windows/Win32/services/service-trigger-events)
- WaaSMedicSvc "enables remediation and protection of Windows Update components... even if you disable Windows Update related Services, this service will at some point in time re-enable them". This is a third-party summary, and Services Manager returns "Access denied" when users try to change it. — [TheWindowsClub](https://thewindowsclub.com/windows-update-medic-service); [Microsoft Q&A on enabling Medic/wuauserv](https://learn.microsoft.com/en-us/answers/questions/121659/how-to-enable-windows-update-medic-service-and-win)
- WaaSMedicSvc and UsoSvc are officially "Don't disable"; wuauserv is "OK to disable" in the IoT context. — [Microsoft Learn IoT services](https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services)
- WaaSMedicAgent.exe can cause high disk usage while it runs. — [How-To Geek](https://www.howtogeek.com/799392/what-is-waasmedic-agent-exe-how-to-fix-high-disk-usage/)
- Cross Device Service: users report that disabling it "often comes back after a reboot". Anecdotal. — [answers.microsoft.com thread](https://answers.microsoft.com/en-us/windows/forum/all/cross-device-service-high-cpu-usage/4544e1da-16c4-4fff-993a-754607aad569)

### Inferences
- In a "stop during gaming, restart after" design, expect wuauserv, BITS, DoSvc and UsoSvc to be restarted by a caller (a UsoSvc scheduled scan, a Store or Edge update) mid-session. A watcher loop or a temporary pause via official policy (pausing Windows Update in Settings, or DO bandwidth limits) is more robust than repeated `sc stop`.
- Each SCM stop or start logs System events 7036/7040 (Service Control Manager). These are benign but add noise. This is not verified by a fetched source and is listed as a gap.

### Gaps
- No official Microsoft documentation of exactly which conditions WaaSMedicSvc checks (start type, ACLs, DLL presence) or how often it runs. No source confirms whether Medic reacts to a stopped (not disabled) wuauserv.
- No source on wuauserv/UsoSvc SCM recovery (failure actions) settings. `sc qfailure <svc>` on the user's machine would answer this.
- No source on WSearch restarting after a stop (its default is Automatic (Delayed) on client Windows 11; the IoT table lists Manual).

## Q4. Is runtime stop/start via SCM safe per service? Which should never be stopped at runtime?

### Takeaway
The "Don't disable" list (RpcSs, RpcEptMapper, DcomLaunch, BFE/mpssvc, Power, Schedule, EventLog, Winmgmt, BrokerInfrastructure, SystemEventsBroker, CoreMessagingRegistrar, Dhcp, Dnscache, ProfSvc, LSM, UserManager) contains services that must never be stopped at runtime. Audiosrv/AudioEndpointBuilder and NlaSvc/netprofm are rated "OK to disable" or "No guidance" for devices, but stopping them **at runtime while a game or Discord is running** breaks audio or makes apps see network-state changes. That is an inference from Microsoft's own descriptions. camsvc stopping breaks mic and camera permission checks.

### Cited Findings
- BFE: "Stopping or disabling the BFE service" reduces security (firewall and IPsec), rated "Don't disable". RpcEptMapper: "If this service is stopped or disabled, programs using Remote Procedure Call (RPC) services doesn't function properly." ProfSvc: "Disabling or stopping User Profile Service prevents user sign-in and sign-out." Winmgmt: "If this service is stopped, most Windows-based software" won't function properly. Schedule hosts "system-critical tasks". — [Microsoft Learn IoT services](https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services)
- Audiosrv: "If this service is stopped, audio devices and effects don't function properly." AudioEndpointBuilder: same. NlaSvc: "If this service is stopped, configuration information might be unavailable" (programs are notified of network config through it). netprofm: "notifies applications when these properties change" (No guidance). — [Microsoft Learn IoT services](https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services)
- BFE+mpssvc and RpcSs+RpcEptMapper are kept co-hosted (SvcHostSplitDisable=1). — [Microsoft Learn svchost grouping](https://learn.microsoft.com/en-us/windows/application-management/svchost-service-refactoring)
- A service with running dependents cannot be stopped by a trigger. The SCM `sc stop` likewise fails with dependents running (ERROR_DEPENDENT_SERVICES_RUNNING); the second part is general SCM behavior, not quoted from a fetched page. — [Microsoft Learn Service Trigger Events](https://learn.microsoft.com/en-ie/Windows/Win32/services/service-trigger-events)
- camsvc: disabling it "also disables the camera and microphone and the whole setting/privacy and security page". — [Tech Community](https://techcommunity.microsoft.com/t5/windows-11/capability-access-manager-service-and-state-repository-service/td-p/3100345)
- DoSvc: stopping it does not stop downloads, since callers fall back or restart it. Microsoft recommends DownloadMode=0 or bandwidth policies instead of removal. — [Microsoft Learn DO FAQ](https://learn.microsoft.com/en-us/windows/deployment/do/waas-delivery-optimization-faq)

### Inferences
**Reasonable runtime "pause during game, restore after" candidates.** These are idle-stopping or optional, with low risk and limited benefit:
- WSearch (stopping it loses search results until restart)
- SysMain (Microsoft rates "Don't disable" as a startup setting, but a runtime stop of a cache prefetcher is functionally reversible; benefit on NVMe unproven)
- DiagTrack
- PcaSvc
- InventorySvc (stops a possible appraisal run that would pin a core)
- BITS, DoSvc, wuauserv. UsoSvc can restart them; better to pause updates via policy.
- CDPSvc/CDPUserSvc (only if Phone Link/Nearby share unused)
- StorSvc (No guidance; Storage Sense is idle-scheduled)

**Do not stop at runtime:**
- RPC, DcomLaunch, BFE/mpssvc, Power, Schedule, EventLog, Winmgmt, the BrokerInfrastructure/TimeBroker/SystemEventsBroker family, CoreMessaging, Dhcp/Dnscache, ProfSvc/LSM/UserManager
- Audiosrv/AudioEndpointBuilder (kills game and Discord audio)
- NlaSvc/netprofm (network-awareness change notifications; apps may react to "network changed/unknown")
- camsvc while Discord/OBS hold the mic or camera
- WaaSMedicSvc (protected; Access denied)
- DusmSvc (Don't disable; metered-network logic)

Expected real gain is small and episodic. The evidence supports stopping things that might *start a heavy task* mid-game (appraisal, indexer catch-up, update scan or install, DO peer upload) more than any steady-state FPS boost.

### Gaps
- No Microsoft documentation found on the consequences of a runtime stop of NlaSvc for apps (for example, the NCSI "No Internet" state). This is an inference from its description only.
- No source measured whether stopping SysMain on Windows 11 with NVMe changes frametimes or load stutter.
- No source on DusmSvc CPU cost. I found no reports of DusmSvc being a gaming-time CPU or I/O consumer.
