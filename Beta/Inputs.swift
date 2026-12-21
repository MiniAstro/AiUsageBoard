import Darwin
import SwiftUI

enum PathProbeResult: Equatable {
    case directory
    case nonDirectory
    case missing
    case inaccessible
}

enum RealHome {
    /// Returns the real user home directory outside App Sandbox containers
    /// by reading `getpwuid(getuid())`'s `pw_dir`, falling back safely if unavailable.
    static func directory(
        passwdPath: () -> String? = {
            guard let pw = getpwuid(getuid()), let dir = pw.pointee.pw_dir else { return nil }
            return String(cString: dir)
        },
        fallback: () -> URL = { FileManager.default.homeDirectoryForCurrentUser }
    ) -> URL {
        if let raw = passwdPath()?.trimmingCharacters(in: .whitespacesAndNewlines),
           raw.hasPrefix("/"), raw.count > 1 {
            return URL(fileURLWithPath: raw, isDirectory: true).standardizedFileURL
        }
        return fallback().standardizedFileURL
    }

    /// Probes a path with `lstat` (without following symlinks), distinguishing
    /// genuine absence (`ENOENT`/`ENOTDIR`) from App Sandbox denial (`EPERM`/`EACCES`).
    /// Circular symlinks (`ELOOP`) and all other errors return `.nonDirectory` so callers fall back safely.
    static func probe(_ url: URL) -> PathProbeResult {
        var st = stat()
        if lstat(url.path, &st) == 0 {
            return (st.st_mode & S_IFMT) == S_IFDIR ? .directory : .nonDirectory
        }
        switch errno {
        case ENOENT, ENOTDIR:
            return .missing
        case EPERM, EACCES:
            return .inaccessible
        case ELOOP:
            return .nonDirectory
        default:
            return .nonDirectory
        }
    }

    /// Resolves the deepest safe starting directory top-down from `base` along `relativeComponents`.
    /// Stops immediately and falls back if an intermediate or leaf component is missing, a file,
    /// or a symbolic link. App Sandbox `EPERM`/`EACCES` (`.inaccessible`) continues descending so
    /// out-of-process Powerbox (`NSOpenPanel`) navigates directly to the preferred leaf directory.
    static func resolveDirectory(
        base: URL,
        relativeComponents: [String],
        probe: (URL) -> PathProbeResult = RealHome.probe
    ) -> URL {
        var current = base.standardizedFileURL
        for component in relativeComponents {
            let next = current.appendingPathComponent(component, isDirectory: true)
            switch probe(next) {
            case .directory, .inaccessible:
                current = next
            case .missing, .nonDirectory:
                return current
            }
        }
        return current
    }
}

enum Source: String, CaseIterable {
    case claude, codex, archive
    var title: String {
        switch self {
        case .claude: "Claude Code · projects"
        case .codex: "Codex · sessions"
        case .archive: "Codex · archived_sessions"
        }
    }
    var shortTitle: String {
        switch self {
        case .claude: "Claude Code 연결"
        case .codex: "Codex 연결"
        case .archive: "Codex 보관 세션 연결"
        }
    }
    var subtitle: String {
        switch self {
        case .claude: "오늘·이번 달 토큰, 환산액, 12주 활동 기록"
        case .codex: "5시간·주간 잔여 한도, 토큰, 환산액, 12주 활동 기록"
        case .archive: "선택 사항 · 보관된 이전 Codex 세션 포함"
        }
    }
    var brand: ServiceBrand {
        switch self {
        case .claude: .claude
        case .codex, .archive: .codex
        }
    }
    var relativePathComponents: [String] {
        switch self {
        case .claude: [".claude", "projects"]
        case .codex: [".codex", "sessions"]
        case .archive: [".codex", "archived_sessions"]
        }
    }
    var displaySubpath: String {
        relativePathComponents.joined(separator: "/")
    }
    var key: String { "beta.scope." + rawValue }
    var selected: Bool { isSelected(in: .standard) }
    func isSelected(in defaults: UserDefaults) -> Bool {
        defaults.data(forKey: key) != nil
    }
    func clear(in defaults: UserDefaults = .standard) {
        defaults.removeObject(forKey: key)
    }
    static var hasAnyConnection: Bool {
        hasAnyConnection(in: .standard)
    }
    static func hasAnyConnection(in defaults: UserDefaults) -> Bool {
        allCases.contains { $0.isSelected(in: defaults) }
    }
    func defaultDirectory(
        home: URL = RealHome.directory(),
        probe: (URL) -> PathProbeResult = RealHome.probe
    ) -> URL {
        RealHome.resolveDirectory(base: home, relativeComponents: relativePathComponents, probe: probe)
    }
    var panelMessage: String {
        switch self {
        case .claude:
            "Claude Code · projects 폴더 선택 (읽기 전용)\n기본 경로(" + displaySubpath + ")가 열리면 그대로 ‘열기’를 누르세요."
        case .codex:
            "Codex · sessions 폴더 선택 (읽기 전용)\n기본 경로(" + displaySubpath + ")가 열리면 그대로 ‘열기’를 누르세요."
        case .archive:
            "Codex · archived_sessions 폴더 선택 (읽기 전용)\n기본 경로(" + displaySubpath + ")가 열리면 그대로 ‘열기’를 누르세요."
        }
    }
    func accepts(_ url: URL) -> Bool {
        guard let info = try? url.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey]),
              info.isSymbolicLink == false else { return false }
        let name = self == .claude ? "projects" : self == .archive ? "archived_sessions" : "sessions"
        return info.isDirectory == true && url.lastPathComponent == name
    }
    @MainActor @discardableResult
    func choose(in defaults: UserDefaults = .standard) throws -> Bool {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        panel.resolvesAliases = false
        panel.directoryURL = defaultDirectory(home: RealHome.directory())
        panel.prompt = "열기"
        panel.message = panelMessage
        guard panel.runModal() == .OK, let url = panel.url else { return false }
        guard accepts(url) else { throw CocoaError(.fileReadUnsupportedScheme) }
        let data = try url.bookmarkData(options: [.withSecurityScope, .securityScopeAllowOnlyReadAccess],
                                        includingResourceValuesForKeys: nil, relativeTo: nil)
        defaults.set(data, forKey: key)
        return true
    }
    func access(in defaults: UserDefaults = .standard, _ read: (URL) throws -> Void) throws {
        guard let data = defaults.data(forKey: key) else { return }
        var stale = false
        let url = try URL(resolvingBookmarkData: data, options: [.withSecurityScope, .withoutUI, .withoutMounting],
                          relativeTo: nil, bookmarkDataIsStale: &stale)
        guard !stale, url.startAccessingSecurityScopedResource() else { throw CocoaError(.fileReadNoPermission) }
        defer { url.stopAccessingSecurityScopedResource() }
        guard accepts(url) else { throw CocoaError(.fileReadNoPermission) }
        try read(url)
    }
}

#if !BETA_TEST
struct BetaSettings: View {
    @ObservedObject var store: Store
    let dismiss: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @State private var feedback = ""
    @State private var selected: Set<Source> = []
    @AppStorage("beta.rates") private var rates = false

    private var theme: ShadcnTheme { ShadcnTheme(scheme: colorScheme) }

    private func reloadState() {
        selected = Set(Source.allCases.filter(\.selected))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("AiUsageBoard · 데이터 설정")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(theme.foreground)
                    Text("선택한 폴더 안의 JSONL 사용량 로그만 이 Mac에서 읽기 전용으로 집계합니다. 연결을 해제해도 원본 파일은 그대로입니다.")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                ThemeSwitcher(mode: store.theme, theme: theme) { store.setTheme($0) }
            }

            // One-click individual folder selection card
            VStack(alignment: .leading, spacing: 8) {
                Text("사용량 로그 폴더 연결")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(theme.foreground)
                Text("각 버튼을 누르면 기본 경로가 바로 열립니다. 해당 폴더에서 ‘열기’만 누르면 안전하게 읽기 전용으로 연결됩니다.")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)

                ForEach(Source.allCases, id: \.self) { source in
                    let isConnected = selected.contains(source)
                    HStack(spacing: 8) {
                        Circle()
                            .fill(source.brand.color(dark: theme.isDark))
                            .frame(width: 7, height: 7)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(source.title)
                                    .font(.system(size: 12.5, weight: .medium))
                                    .foregroundStyle(theme.foreground)
                                Text(isConnected ? "연결됨" : "미연결")
                                    .font(.system(size: 10.5, weight: isConnected ? .medium : .regular))
                                    .foregroundStyle(isConnected ? theme.success : theme.mutedForeground)
                            }
                            Text(source.displaySubpath + " · " + source.subtitle)
                                .font(.system(size: 10.5))
                                .foregroundStyle(theme.mutedForeground)
                        }
                        Spacer()
                        if isConnected {
                            Button("연결 해제") {
                                source.clear()
                                reloadState()
                                store.snapshot = nil
                                feedback = source.title + " 연결을 해제했습니다. 원본 파일은 그대로입니다."
                            }
                            .buttonStyle(ShadcnButtonStyle(variant: .ghost, theme: theme, compact: true))
                        }
                        Button(isConnected ? "다시 선택" : "연결") {
                            do {
                                if try source.choose() {
                                    reloadState()
                                    feedback = source.title + " 폴더를 연결했습니다."
                                }
                            } catch {
                                feedback = "지정한 이름(" + source.relativePathComponents.last! + ")의 실제 폴더를 선택하세요."
                            }
                        }
                        .buttonStyle(ShadcnButtonStyle(variant: isConnected ? .outline : .primary, theme: theme, compact: true))
                    }
                    .padding(.vertical, 2)
                }
            }
            .padding(12)
            .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

            // Optional ECB exchange rate toggle card
            VStack(alignment: .leading, spacing: 6) {
                Toggle("ECB 공개 환율 조회 허용 · 사용량 전송 없음", isOn: $rates)
                    .font(.system(size: 12))
                    .foregroundStyle(theme.foreground)
                Text("환율 조회를 켜면 유럽중앙은행(ECB) 일별 공개 환율만 받아와 원화(KRW) 환산액을 표시합니다.")
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(12)
            .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

            HStack {
                Text(feedback)
                    .font(.system(size: 11))
                    .foregroundStyle(theme.mutedForeground)
                Spacer()
                Button("완료") { dismiss() }
                    .buttonStyle(ShadcnButtonStyle(variant: .primary, theme: theme))
            }
        }
        .padding(18)
        .frame(width: 540)
        .background(theme.background)
        .foregroundStyle(theme.foreground)
        .onAppear { reloadState() }
    }
}
#endif
