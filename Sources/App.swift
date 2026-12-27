import Combine
import SwiftUI

@MainActor final class Store: ObservableObject {
    #if BETA
    @Published var configuring = false
    #endif
    @Published var snapshot: Snapshot?
    @Published var names = Names.read()
    @Published var plans = PlanSettings.read()
    @Published var currency = Currency.read()
    @Published var theme = ThemeMode.read()
    @Published var offline = false
    @Published var status = ""
    @Published var gate = DisplayGate()
    @Published var notice = ""
    @Published var saltNoticeState = SaltNoticeState()
    @Published var availableScreenHeight: CGFloat? = nil
    var activeSaltNotice: SaltNotice? { saltNoticeState.active }
    #if !BETA
    private let sessionFallbackSalt: String = {
        var rng = SystemRandomNumberGenerator()
        return (0..<32).map { _ in String(format: "%02x", UInt8.random(in: 0...255, using: &rng)) }.joined()
    }()
    #endif
    private var busy = false
    private var fetchingRate = false
    private var timer: AnyCancellable?
    init() {
        timer = Timer.publish(every: 600, on: .main, in: .common).autoconnect()
            .sink { [weak self] _ in self?.refresh() }
    }
    func setTheme(_ mode: ThemeMode) {
        theme = mode
        mode.save()
    }
    func dismissSaltNotice() {
        saltNoticeState.dismiss()
    }
    func toggleCurrency() {
        let outcome: (currency: Currency, decision: CurrencyToggleDecision)
        do {
            outcome = try Currency.toggleForUI(isFetchingRate: fetchingRate)
        } catch {
            status = "통화 저장 실패"
            return
        }
        currency = outcome.currency
        guard outcome.decision == .fetchRateForKRW else { return }
        #if BETA
        UserDefaults.standard.set(true, forKey: "beta.rates")
        #endif
        fetchingRate = true
        notice = "ECB 환율을 불러오는 중…"
        Task {
            let updated = await Rate.update(Currency.directory)
            currency = Currency.read()
            offline = !updated
            fetchingRate = false
            notice = updated ? "" : "오프라인 · USD 유지"
        }
    }
    func addProfile(_ service: String) {
        let used = Set((snapshot?.accountRows.compactMap { $0?.code } ?? []) + names.allCustomLabels)
        do { try plans.addProfile(service, reserved: used) }
        catch { notice = "직접 계정 저장 실패" }
    }
    func removeProfile(_ target: PlanTarget) {
        do { try plans.removeProfile(target) }
        catch { notice = "직접 계정 설정 해제 실패" }
    }
    func changePlan(_ value: String?, index: Int?, target: PlanTarget) {
        guard gate.ready else { return }
        let paused = activeSaltNotice?.persistencePaused == true
        if paused && (index != nil || !target.generation.hasPrefix("profile:")) {
            notice = "hash-salt 오류로 감지된 계정 플랜 저장이 일시 중단되었습니다"
            return
        }
        let live: PlanTarget?
        if let index {
            live = snapshot?.planTarget(index, now: Date().timeIntervalSince1970, revision: plans.revision)
        } else {
            live = plans.profiles.first { $0 == target }
        }
        do {
            try plans.apply(value, to: target, live: live, persistencePaused: paused)
            notice = value == nil ? "직접 지정 해제" : (target.durable ? "플랜 저장됨" : "이번 조회에만 적용")
        } catch { notice = "플랜 저장 실패 · 계정과 갱신 상태를 확인하세요" }
    }
    func refresh() {
        #if BETA
        guard !configuring else { return }
        #endif
        guard !busy else { return }
        gate.refresh()
        #if !BETA
        snapshot = snapshot?.withoutCLI()
        #endif
        plans.refresh()
        notice = ""
        busy = true
        status = "기록 확인 중…"
        Task {
            #if BETA
            let allowRate = UserDefaults.standard.bool(forKey: "beta.rates")
            async let updated = allowRate ? Rate.update(Currency.directory) : false
            let manual = names.allCustomLabels + plans.profiles.map(\.profileCode)
            let (result, sourceStatus) = await Task.detached(priority: .utility) {
                NativeScan.collect(manual: manual)
            }.value
            offline = await !updated
            #else
            async let updated = Rate.update(Currency.directory)
            let sessionSalt = sessionFallbackSalt
            let result = await Task.detached(priority: .utility) { () -> Snapshot? in
                guard let script = Bundle.main.resourceURL?.appendingPathComponent("usage.py").path,
                      FileManager.default.isReadableFile(atPath: script),
                      let python = PythonRuntime.executable() else { return nil }
                let task = Process(), pipe = Pipe(), inputPipe = Pipe()
                task.executableURL = python
                task.arguments = ["-I", script, "local", "--fallback-salt-stdin"]
                task.standardInput = inputPipe
                task.standardOutput = pipe
                task.standardError = FileHandle.nullDevice
                do {
                    try task.run()
                    if let saltData = (sessionSalt + "\n").data(using: .utf8) {
                        try? inputPipe.fileHandleForWriting.write(contentsOf: saltData)
                    }
                    try? inputPipe.fileHandleForWriting.close()
                    let data = pipe.fileHandleForReading.readDataToEndOfFile()
                    task.waitUntilExit()
                    guard task.terminationStatus == 0 else { return nil }
                    let value = try JSONDecoder().decode(Snapshot.self, from: data)
                    Snapshot.persistCache(data, for: value)
                    return value
                } catch { return nil }
            }.value
            offline = await !updated
            #endif
            currency = Currency.read()
            var saved = true
            if let result {
                if result.saltNotice?.persistencePaused != true {
                    var migrated = names
                    migrated.bind(result.rows)
                    if migrated.bindings != names.bindings {
                        do { try migrated.save(); names = migrated } catch { saved = false }
                    }
                }
                snapshot = result
                saltNoticeState.apply(result.saltNotice)
            }
            #if BETA
            snapshot = result
            status = saved ? sourceStatus : "별칭 저장 실패"
            #else
            status = refreshMessage(success: result != nil, saved: saved)
            #endif
            busy = false
            #if BETA
            gate.finish(success: true)
            #else
            gate.finish(success: result != nil)
            #endif
        }
    }
}
#if !BETA
private enum PythonRuntime {
    static func executable() -> URL? {
        let fm = FileManager.default
        let cltPaths = [
            "/Library/Developer/CommandLineTools/usr/bin/python3",
            "/Applications/Xcode.app/Contents/Developer/usr/bin/python3",
        ]
        if cltPaths.contains(where: { fm.isExecutableFile(atPath: $0) }) {
            return URL(fileURLWithPath: "/usr/bin/python3")
        }
        if let devDir = activeDeveloperDir() {
            let devPython = URL(fileURLWithPath: devDir, isDirectory: true)
                .appendingPathComponent("usr/bin/python3").path
            if fm.isExecutableFile(atPath: devPython) {
                return URL(fileURLWithPath: devPython)
            }
        }
        let fallbacks = [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
        ]
        for path in fallbacks where fm.isExecutableFile(atPath: path) {
            return URL(fileURLWithPath: path)
        }
        // Never fall back to /usr/bin/python3 stub when neither CLT/Xcode nor Homebrew/python.org is installed.
        return nil
    }

    private static func activeDeveloperDir() -> String? {
        let task = Process(), pipe = Pipe()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        task.arguments = ["-p"]
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            guard task.terminationStatus == 0,
                  let raw = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  raw.hasPrefix("/") else { return nil }
            return raw
        } catch { return nil }
    }
}

#endif
struct Panel: View {
    @ObservedObject var store: Store
    @Environment(\.colorScheme) private var colorScheme
    @State private var details = false
    @State private var editing = false

    private var theme: ShadcnTheme {
        ShadcnTheme(scheme: store.theme.colorScheme ?? colorScheme)
    }

    private func planMenu(_ target: PlanTarget, _ label: String, _ index: Int?) -> some View {
        Menu(target.service + " · " + label) {
            if !target.durable { Text("계정 식별 불가 · 다음 갱신까지 적용") }
            ForEach(target.options, id: \.self) { value in
                Button((store.plans.choice(target) == value ? "✓ " : "") + value) {
                    store.changePlan(value, index: index, target: target)
                }
            }
            Divider()
            Button("직접 지정 해제") { store.changePlan(nil, index: index, target: target) }
            if index == nil {
                Button("이 표시 프로필 제거") { store.removeProfile(target) }
            }
        }
    }
    private var planSelector: some View {
        let paused = store.activeSaltNotice?.persistencePaused == true
        return Menu("플랜 설정") {
            if paused {
                Text("hash-salt 오류로 감지된 계정 플랜 저장 일시 중단")
            } else {
                if let snapshot = store.snapshot {
                    let now = Date().timeIntervalSince1970
                    ForEach(Array(snapshot.accountRows.indices), id: \.self) { i in
                        if let target = snapshot.planTarget(i, now: now, revision: store.plans.revision) {
                            planMenu(target, store.names.title(i, row: snapshot.accountRows[i]), i)
                        }
                    }
                }
                Text("측정 계정은 최근 30분 이내만 표시")
            }
            Divider()
            ForEach(store.plans.profiles, id: \.generation) { profile in
                planMenu(profile, profile.profileCode + " · 직접", nil)
            }
            Menu("직접 계정 표시 추가") {
                Text("로컬 표시용 · 로그인이나 한도 연결 없음")
                Button("Claude") { store.addProfile("Claude") }
                #if !BETA
                Button("Gemini") { store.addProfile("Gemini") }
                #endif
            }
        }
        .menuStyle(.borderlessButton)
        .font(.system(size: 12, weight: .medium))
        .foregroundStyle(theme.foreground)
        .padding(.horizontal, 9)
        .padding(.vertical, 5)
        .background(theme.card, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
        .fixedSize()
        .disabled(!store.gate.ready)
        .opacity(store.gate.ready ? 1 : 0.45)
    }

    private func clear() {
        store.notice = ""
    }
    var body: some View {
        Group {
            if editing {
                #if BETA
                BetaSettings(store: store) { editing = false; store.configuring = false; store.refresh() }
                #else
                Accounts(names: $store.names, rows: store.gate.ready ? (store.snapshot?.accountRows ?? []) : [],
                         serviceAt: { i in store.snapshot?.service(at: i) ?? "Claude" },
                         liveGeneration: { i in
                             guard store.gate.ready, let rows = store.snapshot?.accountRows, rows.indices.contains(i) else { return nil }
                             return rows[i]?.generation
                         },
                         reserved: Set(store.snapshot?.accountRows.compactMap { $0?.code } ?? []),
                         persistencePaused: store.activeSaltNotice?.persistencePaused == true) { editing = false }
                #endif
            } else {
                VStack(spacing: 10) {
                    #if BETA
                    if !Source.hasAnyConnection {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("AI 사용량 기록을 연결해 시작하세요")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(theme.foreground)
                            Text("버튼을 누르면 기본 로그 폴더가 바로 열립니다. ‘열기’ 한 번으로 읽기 전용 연결이 완료되며 모든 집계는 이 Mac 안에서만 처리됩니다.")
                                .font(.system(size: 11.5))
                                .foregroundStyle(theme.mutedForeground)
                                .fixedSize(horizontal: false, vertical: true)
                            HStack(spacing: 8) {
                                Button {
                                    store.notice = ""
                                    store.configuring = true
                                    do {
                                        if try Source.claude.choose() {
                                            store.snapshot = nil
                                            store.configuring = false
                                            store.refresh()
                                        } else {
                                            store.configuring = false
                                        }
                                    } catch {
                                        store.configuring = false
                                        store.notice = "projects 폴더를 선택하세요."
                                    }
                                } label: {
                                    HStack(spacing: 6) {
                                        Circle()
                                            .fill(ServiceBrand.claude.color(dark: theme.isDark))
                                            .frame(width: 7, height: 7)
                                        Text("Claude Code 연결")
                                    }
                                }
                                .buttonStyle(ShadcnButtonStyle(variant: .primary, theme: theme))
                                .disabled(!store.gate.ready)
                                .opacity(store.gate.ready ? 1 : 0.45)

                                Button {
                                    store.notice = ""
                                    store.configuring = true
                                    do {
                                        if try Source.codex.choose() {
                                            store.snapshot = nil
                                            store.configuring = false
                                            store.refresh()
                                        } else {
                                            store.configuring = false
                                        }
                                    } catch {
                                        store.configuring = false
                                        store.notice = "sessions 폴더를 선택하세요."
                                    }
                                } label: {
                                    HStack(spacing: 6) {
                                        Circle()
                                            .fill(ServiceBrand.codex.color(dark: theme.isDark))
                                            .frame(width: 7, height: 7)
                                        Text("Codex 연결")
                                    }
                                }
                                .buttonStyle(ShadcnButtonStyle(variant: .outline, theme: theme))
                                .disabled(!store.gate.ready)
                                .opacity(store.gate.ready ? 1 : 0.45)

                                Spacer(minLength: 0)

                                Button("데이터 설정") {
                                    store.configuring = true
                                    editing = true
                                }
                                .buttonStyle(ShadcnButtonStyle(variant: .ghost, theme: theme))
                                .disabled(!store.gate.ready)
                                .opacity(store.gate.ready ? 1 : 0.45)
                            }
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
                    }
                    #endif
                    #if BETA
                    let hasOnboardingBanner = !Source.hasAnyConnection
                    #else
                    let hasOnboardingBanner = false
                    #endif
                    TimelineView(.periodic(from: .now, by: 30)) { context in
                        Board(snapshot: store.snapshot, now: context.date.timeIntervalSince1970, currency: store.currency,
                              names: store.names, plans: store.plans, plansReady: store.gate.ready,
                              themeMode: store.theme, onThemeChange: { store.setTheme($0) },
                              saltNotice: store.activeSaltNotice,
                              onDismissSaltNotice: { store.dismissSaltNotice() },
                              availableScreenHeight: store.availableScreenHeight,
                              hasOnboardingBanner: hasOnboardingBanner) {
                            store.toggleCurrency()
                        }
                    }
                    Rectangle().fill(theme.border).frame(height: 1)
                    HStack(spacing: 8) {
                        if let rate = store.currency.rate {
                            Text("ECB \(rate.day) · 1 USD = \(String(format: "%.2f", rate.won))원" + (store.offline ? " (저장값)" : ""))
                                .foregroundStyle(theme.mutedForeground)
                        } else {
                            #if BETA
                            Text(UserDefaults.standard.bool(forKey: "beta.rates") ? "ECB 환율 없음 · USD 유지" : "로컬 전용 · 네트워크 미사용")
                                .foregroundStyle(theme.mutedForeground)
                            #else
                            Text("ECB 환율 없음 · USD 유지")
                                .foregroundStyle(theme.mutedForeground)
                            #endif
                        }
                        Text(store.notice.isEmpty ? store.status : store.notice)
                            .foregroundStyle(theme.mutedForeground)
                        Spacer()
                    }.font(.system(size: 11).monospacedDigit())
                    HStack(spacing: 6) {
                        planSelector
                        Button("단가") { clear(); details.toggle() }
                            .buttonStyle(ShadcnButtonStyle(variant: .outline, theme: theme))
                            .popover(isPresented: $details) {
                                VStack(alignment: .leading, spacing: 8) {
                                    #if BETA
                                    Text("Claude Code와 Codex 로컬 지원 기록만 집계").bold()
                                    Text("선택한 폴더의 JSONL 로그만 이 Mac에서 읽기 전용으로 계산합니다.")
                                    Text("계정 미확인은 계정을 구별할 수 없는 최신 Codex 한도입니다.")
                                    #else
                                    Text("Claude Code · Codex · Gemini CLI 로컬 지원 기록 집계").bold()
                                    Text("Claude Code OAuth, Codex CLI, Gemini CLI(및 설치 시 TeamAI) 계정 한도를 읽기 전용으로 자동 감지합니다.")
                                    Text("Codex CLI 행은 한 번의 한도 응답에 포함된 계정만 표시하며, 미설치 시 로컬 세션 기록으로 폴백합니다.")
                                    Text("계정 미확인은 계정을 확인할 수 없는 최신 로컬 한도입니다.")
                                    #endif
                                    Text("2026-12-27 표준 USD / 100만 토큰 · 입력 / 출력 / 캐시 읽기")
                                    Text("Fable 5.2  8 / 40 / 0.2")
                                    Text("Opus 5.6·5.5  4 / 20 / 0.2 · Sonnet 5.6·5.5  2 / 10 / 0.1")
                                    Text("Haiku 5.5  0.1 / 0.5 / 0.01 · 10만 초과  0.5 / 2.5 / 0.05")
                                    Text("Opus 5·4.8  5 / 25 / 0.5 · Sonnet 4.6  3 / 15 / 0.3")
                                    Text("Astra 6.3  8 / 40 / 0.4 · 27.2만 초과  16 / 60 / 0.8")
                                    #if !BETA
                                    Text("Gemini 2.5 Pro  1.25 / 10 / 0.125 · 20만 초과  2.5 / 15 / 0.25")
                                    Text("Gemini 2.5 Flash  0.3 / 2.5 / 0.03 · Flash-Lite  0.1 / 0.4 / 0.01")
                                    Text("Gemini 2.0 Flash  0.1 / 0.4 / 0.025 · 2.0 Flash-Lite  0.075 / 0.3 / —")
                                    Text("Gemini 생각 토큰은 출력 단가 · 2.0 Flash-Lite 캐시 미지원")
                                    #endif
                                    Text("Claude 캐시 쓰기 5분 1.25배, 1시간 2배 · 미지원 모델은 토큰만 집계")
                                    Text("Codex에서 시각과 누계가 같고 입출력이 다른 호출은 제외되어\n실제보다 적게 집계될 수 있습니다.").foregroundStyle(theme.mutedForeground)
                                }
                                .font(.system(size: 12).monospacedDigit())
                                .foregroundStyle(theme.foreground)
                                .padding(14)
                                .background(theme.background)
                                .preferredColorScheme(store.theme.colorScheme)
                            }
                        #if BETA
                        Button("데이터 설정") { store.configuring = true; editing = true }
                            .buttonStyle(ShadcnButtonStyle(variant: .outline, theme: theme))
                            .disabled(!store.gate.ready)
                            .opacity(store.gate.ready ? 1 : 0.45)
                        #else
                        Button("계정 설정") { clear(); editing = true }
                            .buttonStyle(ShadcnButtonStyle(variant: .outline, theme: theme))
                        #endif
                        Spacer()
                        Button("종료") { NSApp.terminate(nil) }
                            .buttonStyle(ShadcnButtonStyle(variant: .ghost, theme: theme))
                            .keyboardShortcut("q")
                        Button("새로고침") { clear(); store.refresh() }
                            .buttonStyle(ShadcnButtonStyle(variant: .primary, theme: theme))
                            .keyboardShortcut("r")
                    }
                }
                .padding(16)
                .frame(width: 620)
                .fixedSize(horizontal: false, vertical: true)
                .background(theme.background)
                .onDisappear { clear() }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in clear() }
                .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.screensDidSleepNotification)) { _ in clear() }
                .onReceive(DistributedNotificationCenter.default().publisher(for: Notification.Name("com.apple.screenIsLocked"))) { _ in clear() }
            }
        }
        .preferredColorScheme(store.theme.colorScheme)
    }
}

@MainActor final class PopoverHostingController<Content: View>: NSHostingController<Content> {
    var onSizeChange: ((NSSize) -> Void)?
    private var lastReportedSize: NSSize = .zero
    private var pendingLayoutSync = false

    private func isDifferentSize(_ lhs: NSSize, _ rhs: NSSize) -> Bool {
        abs(lhs.width - rhs.width) > 0.5 || abs(lhs.height - rhs.height) > 0.5
    }

    func primeInitialSize(_ size: NSSize) {
        guard size.width > 0, size.height > 0 else { return }
        lastReportedSize = size
        if isDifferentSize(preferredContentSize, size) {
            preferredContentSize = size
        }
    }

    private func scheduleSizeSync(for size: NSSize) {
        guard size.width > 0, size.height > 0, isDifferentSize(size, lastReportedSize) else { return }
        guard !pendingLayoutSync else { return }
        pendingLayoutSync = true
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.pendingLayoutSync = false
            let latest = self.view.fittingSize
            let target = (latest.width > 0 && latest.height > 0) ? latest : size
            guard self.isDifferentSize(target, self.lastReportedSize) else { return }
            self.lastReportedSize = target
            if self.isDifferentSize(self.preferredContentSize, target) {
                self.preferredContentSize = target
            }
            self.onSizeChange?(target)
        }
    }

    override var preferredContentSize: NSSize {
        didSet {
            scheduleSizeSync(for: preferredContentSize)
        }
    }

    override func viewDidLayout() {
        super.viewDidLayout()
        scheduleSizeSync(for: view.fittingSize)
    }
}

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let store = Store()
    private let popover = NSPopover()
    private var item: NSStatusItem!
    private var observers = Set<AnyCancellable>()

    private func currentVisibleScreenHeight() -> CGFloat? {
        let screen = item?.button?.window?.screen ?? NSScreen.main
        return screen?.visibleFrame.height
    }

    private func syncPopoverSize(_ size: NSSize) {
        guard size.width > 0, size.height > 0 else { return }
        let current = popover.contentSize
        guard abs(current.width - size.width) > 0.5 || abs(current.height - size.height) > 0.5 else { return }
        popover.contentSize = size
    }

    private func applyAppearance(_ mode: ThemeMode) {
        let appearance = mode.nsAppearance
        popover.appearance = appearance
        popover.contentViewController?.view.appearance = appearance
        popover.contentViewController?.view.window?.appearance = appearance
        let statusWindow = item?.button?.window
        for window in NSApp.windows where window !== statusWindow && !(window is NSPanel) {
            window.appearance = appearance
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        guard let button = item.button else { return }
        #if BETA
        button.image = NSImage(systemSymbolName: "bolt.circle.fill", accessibilityDescription: "AiUsageBoard")
        #else
        button.image = NSImage(systemSymbolName: "gauge.with.dots.needle.67percent", accessibilityDescription: "AiUsageBoard")
        #endif
        button.imagePosition = .imageLeading
        button.target = self
        button.action = #selector(togglePanel)
        popover.behavior = .transient
        applyAppearance(store.theme)
        store.$theme.sink { [weak self] mode in
            self?.applyAppearance(mode)
        }.store(in: &observers)
        #if BETA
        store.$configuring.sink { [weak self] editing in
            self?.popover.behavior = editing ? .applicationDefined : .transient
        }.store(in: &observers)
        #endif
        popover.delegate = self
        store.$snapshot.combineLatest(store.$currency)
            .sink { [weak self] snapshot, currency in self?.updateTitle(snapshot, currency) }
            .store(in: &observers)
        Timer.publish(every: 30, on: .main, in: .common).autoconnect()
            .sink { [weak self] _ in
                guard let self else { return }
                self.updateTitle(self.store.snapshot, self.store.currency)
            }.store(in: &observers)
        NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didWakeNotification)
            .receive(on: RunLoop.main).sink { [weak self] _ in self?.store.refresh() }
            .store(in: &observers)
        store.availableScreenHeight = currentVisibleScreenHeight()
        NotificationCenter.default.publisher(for: NSApplication.didChangeScreenParametersNotification)
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                guard let self else { return }
                self.store.availableScreenHeight = self.currentVisibleScreenHeight()
            }
            .store(in: &observers)
        store.refresh()
    }

    private func updateTitle(_ snapshot: Snapshot?, _ currency: Currency) {
        let amount = snapshot?.today(Date().timeIntervalSince1970, currency) ?? "—"
        item.button?.title = " " + amount
        item.button?.toolTip = "AiUsageBoard · 오늘 " + amount
    }

    @objc private func togglePanel() {
        if popover.isShown {
            popover.performClose(nil)
            return
        }
        guard let button = item.button else { return }
        store.availableScreenHeight = currentVisibleScreenHeight()
        let host = PopoverHostingController(rootView: Panel(store: store))
        host.sizingOptions = [.preferredContentSize]
        host.onSizeChange = { [weak self, weak host] size in
            guard let self, let host, self.popover.contentViewController === host else { return }
            self.syncPopoverSize(size)
        }
        popover.contentViewController = host
        applyAppearance(store.theme)
        host.view.layoutSubtreeIfNeeded()
        let initialSize = host.view.fittingSize
        if initialSize.width > 0, initialSize.height > 0 {
            host.primeInitialSize(initialSize)
            syncPopoverSize(initialSize)
        }
        NSApp.activate()
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        applyAppearance(store.theme)
        popover.contentViewController?.view.window?.makeKey()
    }

    func popoverDidClose(_ notification: Notification) {
        store.notice = ""
        (popover.contentViewController as? PopoverHostingController<Panel>)?.onSizeChange = nil
        popover.contentViewController = nil
        popover.contentSize = .zero
        #if BETA
        if store.configuring { store.configuring = false; store.refresh() }
        #endif
    }
}

@main enum UsageApp {
    @MainActor static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = AppDelegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
