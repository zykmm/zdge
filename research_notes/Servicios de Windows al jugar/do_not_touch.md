# Windows 11 services that must NOT be stopped during a gaming session (anti-cheat, launchers, controllers, voice, networking)

Scope note: About 21 tool calls; 30+ distinct URLs cited. Official vendor pages were used where they could be reached. The FACEIT support pages and easy.ac both returned HTTP 403 to fetches, so those claims rest on search-result snippets and are marked as such. A key source is Microsoft's "Security guidelines for system services in Windows Server 2016" (updated 2026-02-16). It describes per-service impact ("If you stop this service...") for the same service binaries Windows 11 ships. Its "OK to disable" recommendations are for servers and do not apply to gaming desktops.

## 1. Anti-cheat requirements (Vanguard, EAC, BattlEye, FACEIT, Ricochet, EA Javelin)

### Takeaway
Every modern kernel anti-cheat depends on (a) its own service/driver (vgc/vgk, EasyAntiCheat, BEService, FACEIT, EA Javelin), which must never be stopped, and (b) boot-time platform features (TPM 2.0, Secure Boot, and for some VBS/HVCI/IOMMU). Stopping a Windows service at runtime cannot turn on or off the features in (b); they are firmware/boot settings. No vendor documents a hard requirement on WinDefend, Winmgmt, CryptSvc, BFE or wscsvc as named services. Indirect dependencies do exist: Windows Update state (FACEIT, Vanguard), root certificates and system integrity (BattlEye), and unrestricted network/firewall access for anti-cheat updates (BattlEye).

### Cited Findings
**Riot Vanguard (VALORANT, LoL, 2XKO)**
- Vanguard requires TPM 2.0 and Secure Boot to be running before it recognizes a system's trusted state. Disabling either causes VAN 9001 / VAN 9003. — [MakeUseOf summary of Riot guidance](https://www.makeuseof.com/fix-vanguard-requires-tpm-secure-boot-enabled-error-windows/); [Riot: enable TPM 2.0](https://support.riotgames.com/riot/client/enable-tpm-20)
- A discrete TPM 2.0 satisfies VAN 9001. "VAN: RESTRICTION" requires firmware TPM (Intel PTT / AMD fTPM). TPM 1.2 is not supported. — [Riot TPM 2.0 guide](https://support.riotgames.com/riot/client/tpm-20-guide)
- Riot's VAN error index lists codes such as VAN 9001-9006, 9051, 9090, 9100, 9101, VAN: RESTRICTION (1, 3, 4, 5), STATUS_VMD_9001, STATUS_SB_POLICY, VAN 57, 68, 84, 1067, 2266 and VAN -81, -104. It says some need "a specific Windows, Vanguard, or security setting adjustment". — [Riot VAN 9001/9003/9090 troubleshooting index](https://support.riotgames.com/valorant/support-tools/troubleshooting-the-van-9001-van-9003-or-van-9090-error-on-windows-11-valorant)
- VAN 1067: "Having Vanguard installed won't do much good if it's not running when you try to play." Fix: set the Vanguard (vgc) service to Automatic, unless you use Vanguard Pre-Check for on-demand mode. Riot also says "Windows updates can include security and system service changes Vanguard relies on," and recommends installing all updates and restarting. — [Riot: VAN 1067](https://support.riotgames.com/en-us/riot/performance/error-van-1067)
- VAN 68 usually means Vanguard lost the connection or session it needs while the game was launching or running. Fix: restart the PC, or reinstall Vanguard. — [Riot: VAN 68](https://support.riotgames.com/en-us/riot/performance/error-van-68)
- VAN 57 = "Vanguard service not running". Fix: restart the PC and set vgc to Automatic. Vanguard's kernel component loads at Windows boot, so restarting only the game never fixes these errors. (Third-party source.) — [ExitLag VAN guide](https://www.exitlag.com/blog/valorant-van-error-codes-guide/)
- Riot also publishes Memory Integrity (HVCI) enablement guidance for VAN restrictions. — [Riot: enabling Memory Integrity](https://support.riotgames.com/en-us/riot/support-tools/enabling-memory-integrity)
- Edge case: TPM and Secure Boot showed as enabled but the user still got "UEFI Secure Boot verification failure" (VAN: RESTRICTION: 1). — [HP Community thread](https://h30434.www3.hp.com/t5/Desktop-Boot-and-Lockup/OMEN-875-Secure-Boot-verification-failure-despite-Secure/m-p/9567859)

**FACEIT**
- FACEIT: Memory Integrity (HVCI) only needs enabling if the anti-cheat specifically asks for it (search snippet; page returned 403). — [FACEIT: Enabling Memory Integrity (HVCI)](https://support.faceit.com/hc/en-us/articles/8546882512284-Enabling-Memory-Integrity-HVCI)
- FACEIT has a dedicated error, "Your system is missing important Windows security updates". This ties play to Windows Update state. — [FACEIT support article](https://support.faceit.com/hc/en-us/articles/360014237719-Your-system-is-missing-important-Windows-security-updates); [Appuals explainer](https://appuals.com/faceit-missing-windows-security-updates)
- IOMMU and VBS became mandatory above 3,000 Elo from August 2025, with a wave rollout for other players (third-party). — [LIS-SKINS guide](https://lis-skins.com/blog/how-to-enable-faceit-anti-cheat/)
- Stripped "modified" Windows builds that remove updates, Defender and system services stop the anti-cheat from verifying that Windows is genuine. This is a third-party claim, not an official FACEIT requirement. — [Habr article](https://habr.com/ru/articles/1009386)
- Unverified: a Russian blog claims Windows 11 is mandatory on FACEIT from Oct 14, 2026. LIS-SKINS lists Win10 22H2+ or Win11. The two conflict and I could not confirm either on an official page. — [cyber.sports.ru](https://cyber.sports.ru/cs/blogs/3565333.html); [FACEIT pre-check article](https://support.faceit.com/hc/en-us/articles/23117375791772-How-can-I-check-if-I-need-to-make-any-changes-to-my-PC-before-using-the-FACEIT-Anti-Cheat)

**Call of Duty RICOCHET**
- From Black Ops 7 onward, PC players must have both TPM 2.0 and Secure Boot enabled (also Warzone). Older CoD titles do not require them. — [Activision support: TPM 2.0 and Secure Boot](https://support.activision.com/articles/trusted-platform-module-and-secure-boot); [CoD blog: RICOCHET BO7 Beta update](https://www.callofduty.com/blog/2025/09/call-of-duty-black-ops-7-beta-ricochet-anti-cheat-update); [Tom's Hardware](https://www.tomshardware.com/video-games/pc-gaming/call-of-duty-black-ops-7-will-require-tpm-2-0-windows-secure-boot-for-black-ops-7-activision-testing-ricochet-anti-cheat-update-in-upcoming-season)

**EA Javelin (Battlefield 6, F1 25)**
- Secure Boot is mandatory for Battlefield 6 on PC. Its purpose is to protect against cheats that target the Windows boot process. — [EA: Battlefield 6 Secure Boot information](https://www.ea.com/games/battlefield/battlefield-6/news/secure-boot-information)
- Forum-reported Javelin service errors: 87, (7)(1053), (17)(1060) and "service not starting". Win32 1053 means the service did not respond in time; 1060 means the service does not exist. These are usually fixed by reinstalling the anticheat or restarting. There are also false "Secure Boot not enabled" reports with GRUB dual-boot. — [EA forum: error 7-1053](https://forums.ea.com/discussions/battlefield-6-technical-issues-en/ea-javelin-anticheat-error-code-7-1053-strange-issue-/13379396); [EA forum: 17-1060](https://forums.ea.com/discussions/battlefield-6-technical-issues-en/ea-javelin-anticheat-17-1060-error/13634747); [EA forum: service not starting](https://forums.ea.com/discussions/battlefield-6-technical-issues-en/ea-javelin-anticheat-service-not-starting/13828488); [EA forum: GRUB](https://forums.ea.com/discussions/battlefield-6-technical-issues-en/bf6-secureboot-is-not-enabled-but-it-is-enabled-%e2%80%94-dual-bootgrub-is-the-cause/13568958)

**BattlEye**
- Errors include "Failed to install/start BattlEye Service", a launcher stuck at "Starting BattlEye Service..." and a "Bad Service Version" kick. Causes are security software blocking the service or permission problems. — [BattlEye FAQ](https://battleye.com/support/faq); [Epic: BattlEye stuck at Starting BattlEye Service](https://www.epicgames.com/help/technical-support-c-36624475/third-party-support-c-40714782/battleye-launcher-stuck-at-starting-battleye-service-a22151729)
- Per the BattlEye FAQ, BE "needs to be able to download updates prior to launching the game", and the fix is unrestricted internet and firewall access. Broken root certificates break it (fix: KB2813430). "Corrupted System Integrity" means core OS security functions are broken. Error 1275 means BEDaisy.sys is blocked by Kernel-mode Hardware-enforced Stack Protection. Test-signing, kernel debugging and Driver Verifier are unsupported. — [BattlEye FAQ](https://battleye.com/support/faq)

**Easy Anti-Cheat (EAC)**
- The Easy Anti-Cheat service is a prerequisite for the EAC driver to load. Disabling it in Windows Services produces "EAC is not installed" (search snippets). — [easy.ac: EAC is not installed](https://easy.ac/support/articles/error-eac-is-not-installed); [Appuals](https://appuals.com/easy-anti-cheat-fails-to-start)
- Error 20006 and similar mean something is blocking an EAC service operation, usually antivirus. — [Fatshark support](https://support.fatshark.se/hc/en-us/articles/360007853137--PC-How-to-Resolve-Easy-Anti-Cheat-Errors); [Helldivers wiki](https://helldivers.wiki.gg/wiki/EAC_Troubleshooting)
- "CreateService failed with 1072" means the EAC service is marked for deletion. A Windows restart fixes it. — [Microsoft Q&A](https://learn.microsoft.com/en-us/answers/questions/5950465/easy-anti-cheat-error-createservice-failed-with-10)
- EAC has an error for Kernel Patch Protection (PatchGuard) being disabled. — [Epic: EAC Kernel Patch Protection Disabled](https://www.epicgames.com/help/c-202300000001639/c-202300000001736/easy-anti-cheat-eac-error-kernel-patch-protection-disabled-a202300000016286)

**Windows services that anti-cheat relies on indirectly (Microsoft descriptions)**
- Winmgmt (WMI): "If you stop this service, most Windows-based software will not function properly." — [MS Learn service guidelines](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- CryptSvc confirms the signatures of Windows files, manages Trusted Root CAs and does automatic root certificate updates "and enable scenarios such as SSL". If stopped, these functions fail. — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- BFE: "Stopping or disabling the BFE service significantly reduces system security and causes unpredictable behavior in IPsec management and firewall applications." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- wuauserv: if disabled, "programs will not be able to use the Windows Update Agent (WUA) API". — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)

### Inferences
- Never stop vgc, vgk, EasyAntiCheat / EasyAntiCheat_EOS, BEService, the FACEIT service or the EA Javelin service. Stopping any of them mid-match will kick or crash the game. Vanguard's kernel part is boot-loaded, so it also needs a reboot to recover.
- Treat Winmgmt, CryptSvc, BFE/MpsSvc, WinDefend/wscsvc and the Windows Update stack (wuauserv, BITS, UsoSvc) as do-not-touch while an anti-cheat game is running. The evidence is indirect but consistent: WMI is used widely, CryptSvc handles signatures and root certificates, BFE handles firewall and anti-cheat traffic, and FACEIT and Vanguard check update and security state. Stopping wuauserv or WinDefend is also low-value, since both are idle during gameplay.
- TPM, Secure Boot, VBS, HVCI and IOMMU cannot be affected by stopping services at runtime. Optimizers should simply never change them.

### Gaps
- No official Riot, EAC, BattlEye or FACEIT page names WinDefend, wscsvc, Winmgmt or CryptSvc as a hard requirement. FACEIT and easy.ac pages returned 403, so I relied on snippets.
- I found no official EA list of Javelin service dependencies.

## 2. Xbox controllers, Game Pass and the Xbox app (XboxGipSvc, XboxNetApiSvc, XblAuthManager, XblGameSave, GamingServices, GameInput, bthserv)

### Takeaway
XblAuthManager (Xbox Live sign-in), XblGameSave (cloud saves), GamingServices (Game Pass/Store game runtime), GameInput (controller input for GDK games) and bthserv (Bluetooth controllers) must stay running during play. Most are Manual/trigger-start, so they come back on demand. Stopping them mid-game, though, can break sign-in, saves or input until the app is restarted.

### Cited Findings
- XblAuthManager "Provides authentication and authorization services for interacting with Xbox Live. If you stop this service, some applications may not operate correctly." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- XblGameSave: "If you stop this service, game save data will not upload to or download from Xbox Live." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- bthserv: "Stopping or disabling this service may cause already installed Bluetooth devices to fail to operate properly and prevent new devices from being discovered or associated." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- XboxGipSvc (Xbox Accessory Management Service) has been reported stuck in "Starting" after a tweak tool changed it. — [ChrisTitusTech winutil issue #1733](https://github.com/ChrisTitusTech/winutil/issues/1733)
- GameInput Service (GameInputSvc) translates raw controller input for games. If it is disabled, games that need it can fail to detect the controller or will reinstall the package. A Game Pass "Initialization Failed" error was traced to GameInput. Gameinput.dll load failures break Fortnite launches. — [Techdows](https://techdows.com/what-is-gameinput-redist-service-on-windows-11.html); [Age of Empires forum](https://forums.ageofempires.com/t/initialization-failed-on-gamepass/261015); [MS Q&A GameInput crashes](https://learn.microsoft.com/en-ca/answers/questions/5812656/microsoft-gameinput-crashes)
- Gaming Services startup problems block Game Pass games (forum). — [MS Q&A: Gaming Service startup issue](https://learn.microsoft.com/en-us/answers/questions/4340819/gaming-service-startup-issue)
- Xbox Live Networking Service (XboxNetApiSvc) is restarted alongside IP Helper as a party chat fix. — [Windows Club](https://www.thewindowsclub.com/multiplayer-server-connectivity-xbox-app-blocked)

### Inferences
- Do not stop these during play: XblAuthManager, XblGameSave, XboxNetApiSvc, GamingServices/GamingServicesNet, GameInputSvc, XboxGipSvc (wired, dongle and GIP controllers) and bthserv (any Bluetooth pad or headset). They are only safe to stop when no Xbox/Store/GDK game or Xbox controller is in use. Even then, set them back to Manual rather than Disabled, so trigger-start can bring them back.

### Gaps
- I found no official Microsoft page on XboxGipSvc behaviour when it is stopped mid-session, or on whether the controller reconnects automatically. Community reports suggest a restart or re-pair is often needed.

## 3. Bluetooth headsets and voice chat (BTAGService, Audiosrv, AudioEndpointBuilder, camsvc, MMCSS)

### Takeaway
Audiosrv and AudioEndpointBuilder are absolute do-not-touch services: all sound stops. BTAGService is required for a Bluetooth headset's microphone (Hands-Free Profile). camsvc (Capability Access Manager) gates microphone and camera permission for apps, so stopping it removes mic access for Discord and in-game voice.

### Cited Findings
- Audiosrv: "If you stop this service, audio devices and effects stop functioning properly." AudioEndpointBuilder has the same wording and says dependents cannot start. — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- CIS L2 hardening recommends disabling BTAGService, but warns that Bluetooth hands-free devices then will not function properly. — [Tenable CIS Win11 audit item](https://www.tenable.com/audits/items/CIS_Microsoft_Intune_for_Windows_11_v4.0.0_L2.audit:fae48b27f4710ab59c49716f582067bf)
- A user who disabled BTAGService found the headset mic "completely useless". Microsoft's answer suggests restarting bthserv, then stopping and starting BTAGService, and rebooting if it hangs in "Stopping". — [MS Q&A](https://learn.microsoft.com/en-us/answers/a/7867807); [Teams community thread](https://techcommunity.microsoft.com/discussions/microsoftteams/bluetooth-audio-out-stops-when-using-teams/1425454/replies/1602797)
- camsvc: on Win11 24H2 with KB5066835, camsvc deadlocks and apps freeze. Disabling camsvc stops the freeze but also removes camera and microphone access. — [Microsoft Tech Community](https://techcommunity.microsoft.com/discussions/windows11/windows-11-24h2-build-26100-6899-kb5066835-%e2%80%94-apps-freeze-when-accessing-camera-o/4461912)
- PhoneSvc is "Used by modern Voice over Internet Protocol (VoIP) apps." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)

### Inferences
- Do not touch Audiosrv, AudioEndpointBuilder, camsvc, BTAGService (if a BT headset mic is used) or bthserv during voice chat. MMCSS is a dependency of Audiosrv on Windows, so stopping it is risky. I found no gaming-specific source for MMCSS.

### Gaps
- I found no source on the consequences of stopping MMCSS at runtime on Windows 11.

## 4. Networking (NlaSvc, iphlpsvc/Teredo, Dnscache, BFE, Dhcp, WinHttpAutoProxySvc, RasMan)

### Takeaway
The whole network stack is do-not-touch during online play. Stopping Dhcp loses the lease, and BFE takes down the firewall and IPsec. NlaSvc drives the "No Internet" indicator (NCSI) that apps read, and stopping it makes some apps go offline. iphlpsvc provides Teredo, which Xbox party chat and multiplayer need. Microsoft explicitly says "Do not disable" WinHttpAutoProxySvc.

### Cited Findings
- NlaSvc "notifies programs when [network config] is modified. If you stop this service, configuration information might be unavailable." Dependents cannot start. — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- NLA determines connectivity type, and NCSI settings live under the NlaSvc\Parameters\Internet key. — [MS Learn: troubleshoot NCSI](https://learn.microsoft.com/en-us/troubleshoot/windows-server/networking/troubleshoot-ncsi-guidance); [NCSI FAQ](https://learn.microsoft.com/en-us/windows-server/networking/ncsi/ncsi-frequently-asked-questions)
- A false "No Internet" status from NCSI makes some apps malfunction. Spotify and GeForce Experience show as offline while browsers work. — [Puget Systems](https://www.pugetsystems.com/labs/support-software/Network-Connectivity-Status-Indicator-NCSI-Showing-No-Internet---Solved-1844/); [MS Q&A](https://learn.microsoft.com/answers/a/12792213)
- iphlpsvc "Provides tunnel connectivity using IPv6 transition technologies (6to4, ISATAP, Port Proxy, and Teredo) and IP-HTTPS." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- Without a Teredo address you cannot use party chat or multiplayer on Xbox Live. Teredo requires IP Helper to be Automatic and running, and PC optimizers that disable it break party chat. — [MS Q&A](https://learn.microsoft.com/en-us/answers/a/4553681); [MS Q&A](https://learn.microsoft.com/en-us/answers/a/4211460); [Windows Club](https://www.thewindowsclub.com/multiplayer-server-connectivity-xbox-app-blocked); [NANOG: Xbox Live and Teredo (Microsoft engineer)](https://mailman.nanog.org/pipermail/nanog/2018-January/093829.html)
- A user reported that restarting IP Helper fixed party chat only temporarily, so runtime restarts are unreliable. — [Microsoft answers Xbox forum](https://answers.microsoft.com/en-us/xbox/forum/all/xbox-live-server-connectivity-blocked/035a26dc-aaae-491e-9259-b8c283e79238)
- Dnscache: when stopped, resolution continues but is not cached. Dependents do not start. Dhcp: if stopped, the computer "doesn't receive dynamic IP addresses and DNS updates". — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- WinHttpAutoProxySvc: "Do not disable. Anything that uses the network stack can have a functional dependency on this service." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- RasMan "Manages dial-up and VPN connections" and its dependents cannot start. — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)

### Inferences
- Do not touch during online play: Dhcp, Dnscache, NlaSvc, nsi, BFE, MpsSvc, WinHttpAutoProxySvc, iphlpsvc (Xbox party chat and Game Pass multiplayer) and RasMan (if a VPN or gaming tunnel is used).

### Gaps
- No source directly ties a stopped NlaSvc to Steam or Epic dropping into offline mode. Only the general NCSI-to-apps-offline effect is documented.

## 5. Microsoft Store and sign-in (wlidsvc, TokenBroker, ClipSVC, LicenseManager, InstallService) and safe-to-stop list

### Takeaway
ClipSVC and LicenseManager handle licensing for Store and Game Pass content. If they are disabled, purchased apps and games "don't behave correctly". wlidsvc handles Microsoft account sign-in. All three are on-demand (Manual), so stopping them mid-session can break licence checks or sign-in. Leave them at Manual and do not stop them while a Store or Game Pass title runs.

### Cited Findings
- ClipSVC: "if disabled, applications bought using Microsoft Store don't behave correctly." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- LicenseManager: "if disabled then content acquired through the Microsoft Store will not function properly." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- wlidsvc: "If you stop this service, users can't sign in to the computer with their Microsoft account." — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)
- Commonly stopped services that are irrelevant to anti-cheat and peripherals according to Microsoft's descriptions: Spooler (printing), MapsBroker, lfsvc (geolocation), WSearch (indexing) and DiagTrack (telemetry). Note that Themes is marked "Do not disable". — [MS Learn](https://learn.microsoft.com/en-us/windows-server/security/windows-services/security-guidelines-for-disabling-system-services-in-windows-server)

### Inferences
- Runtime vs boot: Manual/trigger-start services (Xbl*, ClipSVC, LicenseManager, GameInput, BTAGService, camsvc) generally restart on demand if left at Manual. Setting them to Disabled prevents recovery. Kernel anti-cheat (vgk, BEDaisy, EAC driver) and boot features need a reboot. Riot and ExitLag both say restarting only the game does not fix Vanguard service errors.
- Plausible "safe to stop while gaming" candidates, which no anti-cheat or peripheral source ties to gaming: Spooler, WSearch, SysMain, DiagTrack, MapsBroker, lfsvc, Fax and RetailDemo. Stopping DiagTrack has no documented anti-cheat effect.

### Gaps
- I found no Microsoft description of TokenBroker (Web Account Manager) or InstallService. Both are believed to be needed for Store sign-in and installs, but I have no citation.
