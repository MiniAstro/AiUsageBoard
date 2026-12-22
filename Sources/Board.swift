import SwiftUI

extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: opacity
        )
    }
}

enum ThemeMode: String, CaseIterable, Equatable {
    case system, light, dark
    static let storageKey = "app.themeMode"

    var label: String {
        switch self {
        case .system: "시스템"
        case .light: "라이트"
        case .dark: "다크"
        }
    }
    var symbol: String {
        switch self {
        case .system: "circle.lefthalf.filled"
        case .light: "sun.max"
        case .dark: "moon"
        }
    }
    var colorScheme: ColorScheme? {
        switch self {
        case .system: nil
        case .light: .light
        case .dark: .dark
        }
    }
    var nsAppearance: NSAppearance? {
        switch self {
        case .system: nil
        case .light: NSAppearance(named: .aqua)
        case .dark: NSAppearance(named: .darkAqua)
        }
    }
    static func read(from defaults: UserDefaults = .standard) -> ThemeMode {
        guard let raw = defaults.string(forKey: storageKey),
              let mode = ThemeMode(rawValue: raw) else { return .system }
        return mode
    }
    func save(to defaults: UserDefaults = .standard) {
        defaults.set(rawValue, forKey: Self.storageKey)
    }
}

enum ServiceBrand: String, CaseIterable, Equatable {
    case claude, codex, gemini

    static func forService(_ name: String) -> ServiceBrand {
        let lower = name.lowercased()
        if lower.contains("claude") { return .claude }
        if lower.contains("gemini") { return .gemini }
        return .codex
    }

    func hex(dark: Bool) -> UInt32 {
        switch self {
        case .claude: dark ? 0xE08667 : 0xD97757
        case .codex:  dark ? 0x19C37D : 0x10A37F
        case .gemini: dark ? 0x60A5FA : 0x4285F4
        }
    }

    func color(dark: Bool) -> Color {
        Color(hex: hex(dark: dark))
    }

    static func isCriticalQuota(left: Double?) -> Bool {
        guard let left else { return false }
        return left <= 10
    }
}

struct ShadcnTheme {
    let isDark: Bool

    init(scheme: ColorScheme) {
        self.isDark = scheme == .dark
    }
    init(isDark: Bool) {
        self.isDark = isDark
    }

    // Core shadcn/ui Zinc tokens
    var backgroundHex: UInt32 { isDark ? 0x09090B : 0xFFFFFF }
    var cardHex: UInt32 { isDark ? 0x111113 : 0xFFFFFF }
    var mutedHex: UInt32 { isDark ? 0x18181B : 0xF4F4F5 }
    var foregroundHex: UInt32 { isDark ? 0xFAFAFA : 0x09090B }
    var mutedForegroundHex: UInt32 { isDark ? 0xA1A1AA : 0x71717A }
    var borderHex: UInt32 { isDark ? 0x27272A : 0xE4E4E7 }
    var primaryHex: UInt32 { isDark ? 0xFAFAFA : 0x18181B }
    var primaryForegroundHex: UInt32 { isDark ? 0x18181B : 0xFAFAFA }
    var secondaryHex: UInt32 { isDark ? 0x18181B : 0xF4F4F5 }
    var secondaryForegroundHex: UInt32 { isDark ? 0xFAFAFA : 0x18181B }
    var destructiveHex: UInt32 { 0xEF4444 }
    var destructiveSoftHex: UInt32 { isDark ? 0x3B1618 : 0xFEF2F2 }
    var destructiveForegroundHex: UInt32 { isDark ? 0xFCA5A5 : 0xB91C1C }
    var warningSoftHex: UInt32 { isDark ? 0x2E2208 : 0xFFFBEB }
    var warningForegroundHex: UInt32 { isDark ? 0xFCD34D : 0xB45309 }
    var infoSoftHex: UInt32 { isDark ? 0x172554 : 0xEFF6FF }
    var infoForegroundHex: UInt32 { isDark ? 0x93C5FD : 0x1D4ED8 }

    var background: Color { Color(hex: backgroundHex) }
    var card: Color { Color(hex: cardHex) }
    var muted: Color { Color(hex: mutedHex) }
    var foreground: Color { Color(hex: foregroundHex) }
    var mutedForeground: Color { Color(hex: mutedForegroundHex) }
    var border: Color { Color(hex: borderHex) }
    var primary: Color { Color(hex: primaryHex) }
    var primaryForeground: Color { Color(hex: primaryForegroundHex) }
    var secondary: Color { Color(hex: secondaryHex) }
    var secondaryForeground: Color { Color(hex: secondaryForegroundHex) }
    var destructive: Color { Color(hex: destructiveHex) }
    var destructiveSoft: Color { Color(hex: destructiveSoftHex) }
    var destructiveForeground: Color { Color(hex: destructiveForegroundHex) }
    var warning: Color { Color(hex: isDark ? 0xF59E0B : 0xD97706) }
    var warningSoft: Color { Color(hex: warningSoftHex) }
    var warningForeground: Color { Color(hex: warningForegroundHex) }
    var info: Color { Color(hex: isDark ? 0x60A5FA : 0x2563EB) }
    var infoSoft: Color { Color(hex: infoSoftHex) }
    var infoForeground: Color { Color(hex: infoForegroundHex) }
    var success: Color { Color(hex: isDark ? 0x34D399 : 0x059669) }

    var heatmap: [Color] {
        let palette: [UInt32] = isDark
            ? [0x18181B, 0x064E3B, 0x047857, 0x10B981, 0x34D399]
            : [0xF4F4F5, 0xD1FAE5, 0x6EE7B7, 0x10B981, 0x047857]
        return palette.map { Color(hex: $0) }
    }
}

enum ShadcnButtonVariant {
    case primary, secondary, outline, ghost, destructiveOutline
}

struct ShadcnButtonStyle: ButtonStyle {
    let variant: ShadcnButtonVariant
    let theme: ShadcnTheme
    var compact: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        let pressed = configuration.isPressed
        let bg: Color = {
            switch variant {
            case .primary: theme.primary
            case .secondary: theme.secondary
            case .outline: pressed ? theme.muted : theme.card
            case .ghost: pressed ? theme.muted : .clear
            case .destructiveOutline: pressed ? theme.destructiveSoft : theme.card
            }
        }()
        let fg: Color = {
            switch variant {
            case .primary: theme.primaryForeground
            case .secondary: theme.secondaryForeground
            case .outline: theme.foreground
            case .ghost: theme.mutedForeground
            case .destructiveOutline: theme.destructiveForeground
            }
        }()
        let stroke: Color = {
            switch variant {
            case .outline: theme.border
            case .destructiveOutline: theme.destructive.opacity(0.45)
            default: .clear
            }
        }()
        return configuration.label
            .font(.system(size: compact ? 11.5 : 12, weight: variant == .primary ? .semibold : .medium))
            .foregroundStyle(fg)
            .padding(.horizontal, compact ? 8 : 10)
            .padding(.vertical, compact ? 4 : 5)
            .background(bg, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(stroke, lineWidth: 1)
            )
            .opacity(pressed ? 0.84 : 1)
            .contentShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
}

struct ThemeSwitcher: View {
    let mode: ThemeMode
    let theme: ShadcnTheme
    let select: (ThemeMode) -> Void

    var body: some View {
        HStack(spacing: 2) {
            ForEach(ThemeMode.allCases, id: \.self) { option in
                let active = mode == option
                Button {
                    select(option)
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: option.symbol)
                            .font(.system(size: 10, weight: .medium))
                        Text(option.label)
                            .font(.system(size: 10.5, weight: active ? .semibold : .medium))
                    }
                    .foregroundStyle(active ? theme.foreground : theme.mutedForeground)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 3)
                    .background(active ? theme.card : .clear, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 5, style: .continuous)
                            .strokeBorder(active ? theme.border : .clear, lineWidth: 1)
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("테마 " + option.label)
            }
        }
        .padding(2)
        .background(theme.muted, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
    }
}

struct Limit: Codable, Equatable {
    let left: Double
    let reset: Double?
    func text(_ now: Double) -> String {
        if let reset, reset <= now { return "재측정 필요" }
        let percent = left <= 0 ? "0" : (left < 1 ? "<1" : String(Int(left.rounded(.down))))
        return "\(percent)%  " + stamp(reset)
    }
    func percentText() -> String {
        if left <= 0 { return "0%" }
        return left < 1 ? "<1%" : "\(Int(left.rounded(.down)))%"
    }
}
enum QuotaDisplayState: Equatable {
    case unconfirmed
    case unmeasured
    case stale
    case expired
    case measured(Limit)

    static func resolve(limit: Limit?, at: Double?, now: Double) -> QuotaDisplayState {
        guard let at else { return .unconfirmed }
        guard now >= at else { return .stale }
        let isFresh = fresh(at, now)
        guard let limit else {
            return isFresh ? .unmeasured : .stale
        }
        if let reset = limit.reset, reset <= now {
            return .expired
        }
        let exhaustedActive = limit.left <= 0 && (limit.reset.map { $0 > now } ?? false)
        if isFresh || exhaustedActive {
            return .measured(limit)
        }
        return .stale
    }

    var fallbackText: String? {
        switch self {
        case .measured: nil
        case .unconfirmed: "미확인"
        case .unmeasured: "미측정"
        case .stale: "오래됨"
        case .expired: "재측정 필요"
        }
    }
}
enum SummaryWindow: Equatable {
    case fiveHour
    case day
    case month
}

enum SessionProvider: String, Codable, CaseIterable, Equatable {
    case claude
    case codex
    case gemini

    var label: String {
        switch self {
        case .claude: "Claude"
        case .codex: "Codex"
        case .gemini: "Gemini"
        }
    }
    var brand: ServiceBrand {
        switch self {
        case .claude: .claude
        case .codex: .codex
        case .gemini: .gemini
        }
    }
}

struct SessionRecord: Codable, Equatable, Identifiable {
    let id: String
    let provider: SessionProvider
    let projectName: String
    let model: String?
    let tokens: Int
    let cost: Double?
    let calls: Int
    let lastActiveAt: Double
}

enum BoardTab: String, CaseIterable, Equatable {
    case summary
    case sessions
    var label: String {
        switch self {
        case .summary: "요약"
        case .sessions: "세션별"
        }
    }
}

enum SessionFilter: String, CaseIterable, Equatable {
    case all, claude, codex, gemini
    static var availableCases: [SessionFilter] {
        #if BETA
        [.all, .claude, .codex]
        #else
        [.all, .claude, .codex, .gemini]
        #endif
    }
    var label: String {
        switch self {
        case .all: "전체"
        case .claude: "Claude"
        case .codex: "Codex"
        case .gemini: "Gemini"
        }
    }
    func matches(_ record: SessionRecord) -> Bool {
        switch self {
        case .all: true
        case .claude: record.provider == .claude
        case .codex: record.provider == .codex
        case .gemini: record.provider == .gemini
        }
    }
}

enum SessionSort: String, CaseIterable, Equatable {
    case recent, cost
    var label: String {
        switch self {
        case .recent: "최신순"
        case .cost: "비용순"
        }
    }
}

extension Array where Element == SessionRecord {
    func filtered(_ filter: SessionFilter, sortedBy sort: SessionSort, limit: Int? = nil) -> [SessionRecord] {
        let base = filter == .all ? self : self.filter { filter.matches($0) }
        let ordered: [SessionRecord]
        switch sort {
        case .recent:
            ordered = base.sorted {
                if $0.lastActiveAt != $1.lastActiveAt { return $0.lastActiveAt > $1.lastActiveAt }
                if $0.tokens != $1.tokens { return $0.tokens > $1.tokens }
                return $0.id < $1.id
            }
        case .cost:
            ordered = base.sorted {
                let lc = $0.cost ?? -1
                let rc = $1.cost ?? -1
                if lc != rc { return lc > rc }
                if $0.tokens != $1.tokens { return $0.tokens > $1.tokens }
                if $0.lastActiveAt != $1.lastActiveAt { return $0.lastActiveAt > $1.lastActiveAt }
                return $0.id < $1.id
            }
        }
        if let limit {
            return Array(ordered.prefix(limit))
        }
        return ordered
    }
}

func relativeStamp(_ t: Double, now: Double) -> String {
    let diff = now - t
    if diff < 0 { return stamp(t) }
    if diff < 60 { return "방금" }
    if diff < 3600 { return "\(Int(diff / 60))분 전" }
    if diff < 86400 { return "\(Int(diff / 3600))시간 전" }
    return stamp(t)
}

struct ServiceSummary: Codable, Equatable {
    let connected: Bool
    let at: Double?
    let todayTokens: Int
    let monthTokens: Int
    let todayCost: Double?
    let monthCost: Double?
    let todayCalls: Int
    let monthCalls: Int
    let recentModel: String?
    var fiveHourTokens: Int = 0
    var fiveHourCost: Double? = nil
    var fiveHourCalls: Int = 0

    func isActive(now: Double, window: SummaryWindow, calendar: Calendar = .current) -> Bool {
        guard let at, fresh(at, now) else { return false }
        switch window {
        case .fiveHour:
            return true
        case .day:
            return calendar.isDate(
                Date(timeIntervalSince1970: at),
                equalTo: Date(timeIntervalSince1970: now),
                toGranularity: .day
            )
        case .month:
            return calendar.isDate(
                Date(timeIntervalSince1970: at),
                equalTo: Date(timeIntervalSince1970: now),
                toGranularity: .month
            )
        }
    }

    func isActive(now: Double, period: Calendar.Component, calendar: Calendar = .current) -> Bool {
        isActive(now: now, window: period == .day ? .day : .month, calendar: calendar)
    }

    func cellDisplay(
        now: Double,
        window: SummaryWindow,
        currency: Currency,
        calendar: Calendar = .current
    ) -> (primary: String, secondary: String, highlighted: Bool) {
        guard isActive(now: now, window: window, calendar: calendar) else {
            return ("—", at != nil ? "오래됨" : "—", false)
        }
        let tokens: Int
        let cost: Double?
        switch window {
        case .fiveHour:
            tokens = fiveHourTokens
            cost = fiveHourCost
        case .day:
            tokens = todayTokens
            cost = todayCost
        case .month:
            tokens = monthTokens
            cost = monthCost
        }
        let primary = compactTokens(tokens)
        if let cost {
            return (primary, currency.amount(cost), tokens > 0)
        }
        return (primary, tokens > 0 ? "단가 미지원" : "기록 없음", tokens > 0)
    }

    func cellDisplay(
        now: Double,
        period: Calendar.Component,
        currency: Currency,
        calendar: Calendar = .current
    ) -> (primary: String, secondary: String, highlighted: Bool) {
        cellDisplay(now: now, window: period == .day ? .day : .month, currency: currency, calendar: calendar)
    }

    func claudeSubtitle(now: Double, calendar: Calendar = .current) -> String {
        let fiveActive = isActive(now: now, window: .fiveHour, calendar: calendar)
        let dayActive = isActive(now: now, period: .day, calendar: calendar)
        let monthActive = isActive(now: now, period: .month, calendar: calendar)
        guard fiveActive || dayActive || monthActive else {
            return at != nil ? "갱신 필요" : "로컬 기록 연결됨"
        }
        if dayActive && todayCalls > 0 {
            return monthActive ? "오늘 \(todayCalls)회 · 이번 달 \(monthCalls)회" : "오늘 \(todayCalls)회 응답"
        }
        if monthActive && monthCalls > 0 {
            return "이번 달 \(monthCalls)회 응답"
        }
        if fiveActive && fiveHourCalls > 0 {
            return "최근 5시간 \(fiveHourCalls)회"
        }
        return "로컬 기록 연결됨"
    }

    func codexSubtitle(now: Double, calendar: Calendar = .current) -> String {
        guard isActive(now: now, period: .month, calendar: calendar) else {
            return at != nil ? "갱신 필요 · 한도 대기 중" : "로컬 기록 연결됨"
        }
        return monthCalls > 0 ? "이번 달 \(monthCalls)회 · 한도 대기 중" : "로컬 기록 연결됨"
    }
}
func compactTokens(_ count: Int) -> String {
    if count >= 1_000_000 {
        let value = Double(count) / 1_000_000
        return String(format: value >= 10 ? "%.1fM" : "%.2fM", value) + " 토큰"
    }
    if count >= 10_000 {
        return String(format: "%.1fK", Double(count) / 1_000) + " 토큰"
    }
    return count.formatted(.number.grouping(.automatic)) + " 토큰"
}
func stamp(_ t: Double?) -> String {
    guard let t else { return "미정" }
    let formatter = DateFormatter()
    formatter.dateFormat = "M/d HH:mm"
    return formatter.string(from: Date(timeIntervalSince1970: t))
}
func fresh(_ t: Double?, _ now: Double) -> Bool {
    guard let t else { return false }
    return now >= t && now - t < 1800
}
struct Row: Codable {
    let at: Double?
    let short, week: Limit?
    var accountUnverified: Bool? = nil
    var cliSnapshot: Bool? = nil
    var codexPlan: String? = nil
    var claudeTier: String? = nil
    var claudePlan: String? = nil
    var geminiPlan: String? = nil
    var service: String? = nil
    var sourceLabel: String? = nil
    var slot: Int? = nil
    var generation: String? = nil
    var code: String? = nil
    var shortHistory: [QuotaSample]? = nil
    var weekHistory: [QuotaSample]? = nil
}
struct Money: Codable {
    let at, day, month: Double?
    var daily: [String:Int]?
    func value(_ amount: Double?, _ now: Double, _ period: Calendar.Component, _ currency: Currency = Currency(rate: nil, requested: false)) -> String {
        guard let at, fresh(at, now), let amount,
              Calendar.current.isDate(Date(timeIntervalSince1970: at), equalTo: Date(timeIntervalSince1970: now),
                                      toGranularity: period) else { return "—" }
        return currency.amount(amount)
    }
}
enum SaltNoticeCode: String, Codable, Equatable {
    case recreated
    case permissionsRepaired = "permissions_repaired"
    case unsafePermissions = "unsafe_permissions"
    case corrupt
    case unsafeOwner = "unsafe_owner"
    case symlink
    case unreadable
    case unknown

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = try container.decode(String.self)
        self = SaltNoticeCode(rawValue: raw) ?? .unknown
    }
}

enum SaltNoticeSeverity: Equatable {
    case info
    case warning
    case error
}

struct SaltNotice: Codable, Equatable {
    let code: SaltNoticeCode
    let persistent: Bool

    var severity: SaltNoticeSeverity {
        switch code {
        case .permissionsRepaired: .info
        case .recreated: .warning
        case .unsafePermissions, .corrupt, .unsafeOwner, .symlink, .unreadable, .unknown:
            persistent ? .warning : .error
        }
    }

    var isDismissible: Bool {
        persistent
    }

    var persistencePaused: Bool {
        !persistent
    }

    var symbol: String {
        switch severity {
        case .info: "checkmark.shield.fill"
        case .warning: "exclamationmark.triangle.fill"
        case .error: "xmark.shield.fill"
        }
    }

    var title: String {
        switch code {
        case .recreated:
            "기기 식별 키(hash-salt)를 새로 생성했습니다"
        case .permissionsRepaired:
            "hash-salt 파일 권한을 0600으로 복구했습니다"
        case .unsafePermissions:
            "hash-salt 파일 권한을 복구할 수 없습니다"
        case .corrupt:
            "hash-salt 파일이 손상되었습니다"
        case .unsafeOwner:
            "hash-salt 파일 소유자가 올바르지 않습니다"
        case .symlink:
            "hash-salt 파일 경로가 안전하지 않습니다"
        case .unreadable:
            "hash-salt 파일을 읽거나 만들 수 없습니다"
        case .unknown:
            "hash-salt 상태를 확인하세요"
        }
    }

    var detail: String {
        switch code {
        case .recreated:
            "기존 hash-salt가 없어 새 키로 전환했습니다. 기존 이력·기본 코드가 초기화되었으며, 계정 설정에서 기존 별칭을 다시 입력할 수 있습니다."
        case .permissionsRepaired:
            "권한이 느슨했던 기존 hash-salt를 0600으로 자동 복구해 기존 계정 코드와 이력을 그대로 유지했습니다."
        case .unsafePermissions:
            "hash-salt 파일 권한 문제가 있어 이력·별칭 저장이 일시 중단되었습니다. 파일 권한을 0600으로 변경한 뒤 새로고침하세요."
        case .corrupt:
            "hash-salt 파일이 손상되어 이력·별칭 저장이 일시 중단되었습니다. 손상된 파일을 삭제한 뒤 새로고침하면 새 키로 복구됩니다."
        case .unsafeOwner:
            "현재 사용자 소유가 아닌 hash-salt 파일이 감지되어 이력·별칭 저장이 일시 중단되었습니다. 파일 소유자와 권한(0600)을 확인하세요."
        case .symlink:
            "심볼릭 링크 또는 안전하지 않은 경로가 감지되어 이력·별칭 저장이 일시 중단되었습니다. 일반 파일 경로로 복구한 뒤 새로고침하세요."
        case .unreadable:
            "hash-salt 파일에 접근할 수 없어 이력·별칭 저장이 일시 중단되었습니다. 데이터 폴더 권한(0700)과 디스크 상태를 확인하세요."
        case .unknown:
            persistencePaused
                ? "hash-salt 상태 이상으로 이력·별칭 저장이 일시 중단되었습니다. 파일 상태를 확인한 뒤 새로고침하세요."
                : "hash-salt 상태가 변경되었습니다."
        }
    }
}

struct SaltNoticeState: Equatable {
    private(set) var active: SaltNotice? = nil

    mutating func apply(_ incoming: SaltNotice?) {
        if let incoming {
            active = incoming
        } else if active?.persistencePaused == true {
            active = nil
        }
    }

    mutating func dismiss() {
        if active?.isDismissible == true {
            active = nil
        }
    }
}

struct Snapshot: Codable {
    let local: Money
    let codex: [Row]
    let rows: [Row?]
    var claude: ServiceSummary? = nil
    var codexSummary: ServiceSummary? = nil
    var sessions: [SessionRecord]? = nil
    var saltNotice: SaltNotice? = nil
    static var url: URL? {
        Currency.directory?.appendingPathComponent("summary.json")
    }
    func today(_ now: Double, _ currency: Currency) -> String {
        local.value(local.day, now, .day, currency)
    }
    static func load() -> Snapshot? {
        guard let url, let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }
    static func persistCache(_ data: Data, for snapshot: Snapshot, to url: URL? = Snapshot.url) {
        guard snapshot.saltNotice?.persistencePaused != true, let url else { return }
        try? data.write(to: url, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
}

extension Snapshot {
    func withoutCLI() -> Snapshot {
        Snapshot(local: local, codex: codex.filter { $0.cliSnapshot != true }, rows: rows,
                 claude: claude, codexSummary: codexSummary, sessions: sessions, saltNotice: saltNotice)
    }
    var accountRows: [Row?] {
        #if BETA
        codex.map { Optional($0) }
        #else
        rows + codex.map { Optional($0) }
        #endif
    }
    func service(at i: Int) -> String {
        #if BETA
        return "Codex"
        #else
        let all = accountRows
        if all.indices.contains(i), let explicit = all[i]?.service {
            return explicit
        }
        return i < rows.count ? "Claude" : "Codex"
        #endif
    }
    var visibleIndices: [Int] {
        let all = accountRows
        return all.indices.filter { all[$0] != nil }
    }
    func planTarget(_ i: Int, now: Double, revision: UUID) -> PlanTarget? {
        let all = accountRows
        guard all.indices.contains(i), let row = all[i], row.accountUnverified != true, fresh(row.at, now),
              let key = row.generation, !key.isEmpty, let code = row.code, !code.isEmpty,
              all.filter({ $0?.generation == key || $0?.code == code }).count == 1 else { return nil }
        let svc = service(at: i)
        if svc == "Codex", let slot = row.slot, codex.filter({ $0.slot == slot }).count != 1 { return nil }
        return PlanTarget(revision: revision, service: svc, generation: key)
    }
}

struct AccountListLayout: Equatable {
    static let defaultVisibleScreenHeight: CGFloat = 1440
    static let nonListChromeHeight: CGFloat = 442
    static let popoverScreenMargin: CGFloat = 34
    static let saltNoticeBannerHeight: CGFloat = 72
    static let betaOnboardingBannerHeight: CGFloat = 120
    static let betaSummaryHeaderHeight: CGFloat = 30
    static let betaSummaryRowHeight: CGFloat = 45
    static let betaRowVerticalPaddingDelta: CGFloat = 2
    static let forecastRowHeight: CGFloat = 55
    static let compactRowHeight: CGFloat = 39
    static let profileRowHeight: CGFloat = 28
    static let expandedDrawerHeight: CGFloat = 190
    static let minScrollHeight: CGFloat = 120
    static let absoluteMinScrollHeight: CGFloat = 60

    let maxListHeight: CGFloat
    let estimatedContentHeight: CGFloat
    let shouldScroll: Bool

    var scrollViewportHeight: CGFloat? {
        shouldScroll ? maxListHeight : nil
    }

    static func availableListHeight(
        visibleScreenHeight: CGFloat?,
        hasSaltNotice: Bool = false,
        extraChromeHeight: CGFloat = 0
    ) -> CGFloat {
        let screenHeight: CGFloat
        if let height = visibleScreenHeight, height.isFinite, height > 0 {
            screenHeight = height
        } else {
            screenHeight = defaultVisibleScreenHeight
        }
        let extra = (extraChromeHeight.isFinite && extraChromeHeight > 0) ? extraChromeHeight : 0
        let reserved = nonListChromeHeight
            + popoverScreenMargin
            + (hasSaltNotice ? saltNoticeBannerHeight : 0)
            + extra
        let available = (screenHeight - reserved).rounded(.down)
        if available < minScrollHeight {
            return max(absoluteMinScrollHeight, available)
        }
        return available
    }

    static func resolve(
        accountCount: Int,
        forecastRowCount: Int? = nil,
        profileCount: Int = 0,
        hasExpandedDrawer: Bool = false,
        visibleScreenHeight: CGFloat?,
        hasSaltNotice: Bool = false,
        extraChromeHeight: CGFloat = 0,
        rowExtraHeight: CGFloat = 0
    ) -> AccountListLayout {
        let accounts = max(0, accountCount)
        let forecastRows = min(accounts, max(0, forecastRowCount ?? accounts))
        let compactRows = accounts - forecastRows
        let profiles = max(0, profileCount)
        let extraPerRow = (rowExtraHeight.isFinite && rowExtraHeight > 0) ? rowExtraHeight : 0
        let drawer = (hasExpandedDrawer && accounts > 0) ? expandedDrawerHeight : 0

        let contentHeight =
            CGFloat(forecastRows) * (forecastRowHeight + extraPerRow)
            + CGFloat(compactRows) * (compactRowHeight + extraPerRow)
            + CGFloat(profiles) * profileRowHeight
            + drawer

        let maxHeight = availableListHeight(
            visibleScreenHeight: visibleScreenHeight,
            hasSaltNotice: hasSaltNotice,
            extraChromeHeight: extraChromeHeight
        )
        return AccountListLayout(
            maxListHeight: maxHeight,
            estimatedContentHeight: contentHeight,
            shouldScroll: contentHeight > maxHeight
        )
    }
}

struct Board: View {
    let snapshot: Snapshot?
    let now: Double
    var currency = Currency.read()
    var names = Names.read()
    var plans = PlanSettings()
    var plansReady = false
    var themeMode: ThemeMode = .system
    var onThemeChange: ((ThemeMode) -> Void)? = nil
    var saltNotice: SaltNotice? = nil
    var onDismissSaltNotice: (() -> Void)? = nil
    var availableScreenHeight: CGFloat? = nil
    var hasOnboardingBanner: Bool = false
    var toggle: () -> Void = {}
    @Environment(\.colorScheme) private var colorScheme
    @State private var activeTab: BoardTab = .summary
    @State private var sessionFilter: SessionFilter = .all
    @State private var sessionSort: SessionSort = .recent
    @State private var expandedRowID: String? = nil
    @State private var drawerWindow: ForecastWindow = .fiveHour
    @State private var hoveredRowID: String? = nil

    private var theme: ShadcnTheme { ShadcnTheme(scheme: colorScheme) }
    private var rows: [Row?] {
        snapshot?.accountRows ?? []
    }
    func plan(_ i: Int) -> String {
        guard plansReady, let snapshot,
              let target = snapshot.planTarget(i, now: now, revision: plans.revision) else { return "미확인" }
        #if BETA
        if let choice = plans.choice(target) { return choice + " (직접)" }
        return "미확인"
        #else
        let row = snapshot.accountRows[i]
        let svc = snapshot.service(at: i)
        let tier = svc == "Claude" ? row?.claudeTier : nil
        let multiple = tier == "Team" ? " · 5×" : tier == "Max" ? " · 20×" : tier == "Max5x" ? " · 5×" : ""
        if let choice = plans.choice(target) { return choice + " (직접)" + multiple }
        if svc == "Codex", let row, row.cliSnapshot == true,
           let plan = row.codexPlan, target.options.contains(plan) { return plan }
        if svc == "Gemini", let geminiPlan = row?.geminiPlan, target.options.contains(geminiPlan) {
            return geminiPlan
        }
        if let tier, !multiple.isEmpty {
            return (tier == "Max5x" ? "Max" : tier) + multiple
        }
        if svc == "Claude", let claudePlan = row?.claudePlan, target.options.contains(claudePlan) {
            return claudePlan
        }
        return "미확인"
        #endif
    }
    private func chip(_ label: String, symbol: String? = nil) -> some View {
        HStack(spacing: 4) {
            if let symbol {
                Image(systemName: symbol).font(.system(size: 11, weight: .medium))
            }
            Text(label).font(.system(size: 11, weight: .medium))
        }
        .foregroundStyle(theme.foreground)
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(theme.card, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
        .contentShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
    private func forecastTextColor(_ status: ForecastStatus) -> Color {
        switch status {
        case .danger, .exhausted: theme.destructiveForeground
        case .warning: theme.warning
        case .comfortable: theme.success
        case .idle: theme.mutedForeground
        }
    }
    private func rowKey(_ i: Int, row: Row?) -> String {
        if let gen = row?.generation, !gen.isEmpty { return gen }
        return "row:\(i)"
    }
    private func rowForecasts(_ row: Row?) -> (short: BurnForecast?, week: BurnForecast?) {
        let shortForecast = BurnForecast.compute(
            limit: row?.short, window: .fiveHour, measuredAt: row?.at, now: now, history: row?.shortHistory
        )
        let weekForecast = BurnForecast.compute(
            limit: row?.week, window: .weekly, measuredAt: row?.at, now: now, history: row?.weekHistory
        )
        return (shortForecast, weekForecast)
    }
    private func accountListExtraChromeHeight() -> CGFloat {
        #if BETA
        let hasClaude = snapshot?.claude?.connected == true
        let hasCodexSummary = snapshot?.codexSummary?.connected == true
        let hasCodexQuotas = !rows.isEmpty
        let hasSummarySection = hasClaude || (hasCodexSummary && !hasCodexQuotas)
        let summaryRowCount = (hasClaude ? 1 : 0) + (!hasCodexQuotas && hasCodexSummary ? 1 : 0)
        var extra: CGFloat = hasOnboardingBanner ? AccountListLayout.betaOnboardingBannerHeight : 0
        if hasSummarySection {
            if hasCodexQuotas {
                extra += AccountListLayout.betaSummaryHeaderHeight
            }
            extra += CGFloat(summaryRowCount) * AccountListLayout.betaSummaryRowHeight
        }
        return extra
        #else
        return 0
        #endif
    }
    private func accountListRowExtraHeight() -> CGFloat {
        #if BETA
        return AccountListLayout.betaRowVerticalPaddingDelta
        #else
        return 0
        #endif
    }
    func resolvedAccountListLayout(expandedRowID targetExpandedID: String? = nil) -> AccountListLayout {
        let entries = snapshot?.visibleIndices ?? []
        var forecastRowCount = 0
        var hasActiveExpanded = false
        for i in entries {
            let row = rows[i]
            let forecasts = rowForecasts(row)
            let hasForecast = forecasts.short != nil || forecasts.week != nil
            if hasForecast {
                forecastRowCount += 1
                if let targetExpandedID, rowKey(i, row: row) == targetExpandedID {
                    hasActiveExpanded = true
                }
            }
        }
        return AccountListLayout.resolve(
            accountCount: entries.count,
            forecastRowCount: forecastRowCount,
            profileCount: plans.profiles.count,
            hasExpandedDrawer: hasActiveExpanded,
            visibleScreenHeight: availableScreenHeight,
            hasSaltNotice: displayedSaltNotice != nil,
            extraChromeHeight: accountListExtraChromeHeight(),
            rowExtraHeight: accountListRowExtraHeight()
        )
    }
    private func toggleExpanded(_ key: String, shortForecast: BurnForecast?, weekForecast: BurnForecast?) {
        hoveredRowID = nil
        if expandedRowID == key {
            expandedRowID = nil
            return
        }
        expandedRowID = key
        if shortForecast != nil && weekForecast == nil {
            drawerWindow = .fiveHour
        } else if shortForecast == nil && weekForecast != nil {
            drawerWindow = .weekly
        } else if drawerWindow == .weekly && weekForecast == nil {
            drawerWindow = .fiveHour
        }
    }
    private func quotaCell(_ limit: Limit?, _ at: Double?, brand: ServiceBrand, forecast: BurnForecast? = nil) -> some View {
        let state = QuotaDisplayState.resolve(limit: limit, at: at, now: now)
        let measuredLimit: Limit? = {
            if case .measured(let resolved) = state { return resolved }
            return nil
        }()
        let measured = measuredLimit != nil
        let remaining = max(0, min(100, measuredLimit?.left ?? 0))
        let critical = measured && ServiceBrand.isCriticalQuota(left: measuredLimit?.left)
        let barColor = critical ? theme.destructive : brand.color(dark: theme.isDark)
        let idealPct = forecast?.idealRemainingPct

        return VStack(alignment: .trailing, spacing: 2) {
            if let limit = measuredLimit {
                HStack(spacing: 4) {
                    if critical {
                        Text(limit.left <= 0 ? "소진" : "부족")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(theme.destructiveForeground)
                            .padding(.horizontal, 4)
                            .padding(.vertical, 1)
                            .background(theme.destructiveSoft, in: RoundedRectangle(cornerRadius: 4, style: .continuous))
                    }
                    Text(limit.percentText())
                        .font(.system(size: 12, weight: critical ? .bold : .semibold).monospacedDigit())
                        .foregroundStyle(critical ? theme.destructiveForeground : theme.foreground)
                    Text(stamp(limit.reset))
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(theme.mutedForeground)
                }
            } else {
                Text(state.fallbackText ?? "미측정")
                    .font(.system(size: 11.5).monospacedDigit())
                    .foregroundStyle(theme.mutedForeground)
            }
            GeometryReader { geo in
                let width = measured ? geo.size.width * (remaining / 100) : 0
                let fillWidth = geo.size.width > 0 ? min(geo.size.width, max(3, width)) : 0
                ZStack(alignment: .leading) {
                    Capsule(style: .continuous)
                        .fill(theme.muted)
                        .frame(height: 5)
                        .overlay(
                            Capsule(style: .continuous)
                                .strokeBorder(critical && remaining == 0 ? theme.destructive.opacity(0.75) : .clear, lineWidth: 1)
                        )
                    if measured && remaining > 0 && fillWidth > 0 {
                        Capsule(style: .continuous)
                            .fill(barColor)
                            .frame(width: fillWidth, height: 5)
                    }
                    if let idealPct, geo.size.width > 0 {
                        let rawX = geo.size.width * (idealPct / 100)
                        let clampedX = geo.size.width < 3.5
                            ? geo.size.width / 2
                            : min(geo.size.width - 1.75, max(1.75, rawX))
                        ZStack {
                            RoundedRectangle(cornerRadius: 1.25, style: .continuous)
                                .fill(theme.card)
                                .frame(width: 3.5, height: 10)
                            RoundedRectangle(cornerRadius: 0.75, style: .continuous)
                                .fill(theme.foreground.opacity(theme.isDark ? 0.92 : 0.86))
                                .frame(width: 1.75, height: 9)
                        }
                        .position(x: clampedX, y: geo.size.height / 2)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
            }
            .frame(height: 10)
            if let forecast {
                Text(forecast.compactSummary())
                    .font(.system(size: 10, weight: (forecast.status == .danger || forecast.status == .exhausted) ? .semibold : .medium).monospacedDigit())
                    .foregroundStyle(forecastTextColor(forecast.status))
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
                    .truncationMode(.tail)
            }
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
    }
    @ViewBuilder
    private func expandableAccountRow(
        index i: Int,
        row: Row?,
        brand: ServiceBrand,
        titleText: String,
        sourceText: String,
        planText: String?,
        verticalPadding: CGFloat,
        precomputedForecasts: (short: BurnForecast?, week: BurnForecast?)? = nil
    ) -> some View {
        let key = rowKey(i, row: row)
        let forecasts = precomputedForecasts ?? rowForecasts(row)
        let shortForecast = forecasts.short
        let weekForecast = forecasts.week
        let canExpand = shortForecast != nil || weekForecast != nil
        let isExpanded = canExpand && expandedRowID == key
        let isHovered = canExpand && hoveredRowID == key

        let rowContent = HStack(spacing: 10) {
            HStack(spacing: 6) {
                if canExpand {
                    Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: 8.5, weight: .semibold))
                        .foregroundStyle(isExpanded ? theme.foreground : theme.mutedForeground.opacity(0.75))
                        .frame(width: 9)
                } else {
                    Color.clear.frame(width: 9, height: 9)
                }
                Circle()
                    .fill(brand.color(dark: theme.isDark))
                    .frame(width: 7, height: 7)
                HStack(spacing: 4) {
                    Text(titleText)
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.foreground)
                    Text(sourceText)
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(theme.mutedForeground)
                    if let planText {
                        Text(planText)
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.mutedForeground)
                    }
                }
            }
            .frame(width: 204, alignment: .leading)
            quotaCell(row?.short, row?.at, brand: brand, forecast: shortForecast)
            quotaCell(row?.week, row?.at, brand: brand, forecast: weekForecast)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, verticalPadding)
        .background(isHovered && !isExpanded ? theme.muted.opacity(theme.isDark ? 0.35 : 0.45) : .clear)
        .contentShape(Rectangle())

        VStack(spacing: 0) {
            if canExpand {
                Button {
                    toggleExpanded(key, shortForecast: shortForecast, weekForecast: weekForecast)
                } label: {
                    rowContent
                }
                .buttonStyle(.plain)
                .onHover { inside in
                    if inside { hoveredRowID = key } else if hoveredRowID == key { hoveredRowID = nil }
                }
                .accessibilityLabel(titleText + (isExpanded ? " 소진 예측 접기" : " 소진 예측 펼치기"))
            } else {
                rowContent
            }

            if isExpanded {
                Rectangle().fill(theme.border.opacity(0.65)).frame(height: 1)
                BurnForecastDrawer(
                    shortForecast: shortForecast,
                    weekForecast: weekForecast,
                    brand: brand,
                    theme: theme,
                    selectedWindow: $drawerWindow
                )
            }
        }
        .id(key)
    }
    private func summaryCell(_ summary: ServiceSummary, window: SummaryWindow) -> some View {
        let display = summary.cellDisplay(now: now, window: window, currency: currency)
        return VStack(alignment: .trailing, spacing: 2) {
            Text(display.primary)
                .font(.system(size: 12, weight: .semibold).monospacedDigit())
                .foregroundStyle(display.highlighted ? theme.foreground : theme.mutedForeground)
            Text(display.secondary)
                .font(.system(size: 10.5).monospacedDigit())
                .foregroundStyle(theme.mutedForeground)
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
    }
    private var tabBar: some View {
        let sessionCount = snapshot?.sessions?.count ?? 0
        return HStack(spacing: 2) {
            ForEach(BoardTab.allCases, id: \.self) { tab in
                let active = activeTab == tab
                Button {
                    activeTab = tab
                } label: {
                    HStack(spacing: 5) {
                        Text(tab.label)
                            .font(.system(size: 11.5, weight: active ? .semibold : .medium))
                        if tab == .sessions && sessionCount > 0 {
                            Text(sessionCount > 50 ? "50+" : "\(sessionCount)")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(theme.mutedForeground)
                                .padding(.horizontal, 5)
                                .padding(.vertical, 1)
                                .background(theme.muted, in: Capsule(style: .continuous))
                        }
                    }
                    .foregroundStyle(active ? theme.foreground : theme.mutedForeground)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 5)
                    .background(active ? theme.card : .clear, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .strokeBorder(active ? theme.border : .clear, lineWidth: 1)
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(2)
        .background(theme.muted, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
    }

    private var sessionsView: some View {
        let allSessions = snapshot?.sessions ?? []
        let allMatching = allSessions.filtered(sessionFilter, sortedBy: sessionSort)
        let filtered = Array(allMatching.prefix(50))
        #if BETA
        let hasConnection = snapshot?.claude?.connected == true
            || snapshot?.codexSummary?.connected == true
            || !rows.isEmpty
        #else
        let hasConnection = snapshot != nil
        #endif
        return VStack(spacing: 0) {
            // Toolbar: provider filter chips + sort toggle + currency switch
            HStack(spacing: 8) {
                HStack(spacing: 3) {
                    ForEach(SessionFilter.availableCases, id: \.self) { option in
                        let active = sessionFilter == option
                        Button {
                            sessionFilter = option
                        } label: {
                            HStack(spacing: 4) {
                                if option == .claude {
                                    Circle()
                                        .fill(ServiceBrand.claude.color(dark: theme.isDark))
                                        .frame(width: 6, height: 6)
                                } else if option == .codex {
                                    Circle()
                                        .fill(ServiceBrand.codex.color(dark: theme.isDark))
                                        .frame(width: 6, height: 6)
                                } else if option == .gemini {
                                    Circle()
                                        .fill(ServiceBrand.gemini.color(dark: theme.isDark))
                                        .frame(width: 6, height: 6)
                                }
                                Text(option.label)
                                    .font(.system(size: 11, weight: active ? .semibold : .medium))
                            }
                            .foregroundStyle(active ? theme.foreground : theme.mutedForeground)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(active ? theme.card : .clear, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: 5, style: .continuous)
                                    .strokeBorder(active ? theme.border : .clear, lineWidth: 1)
                            )
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                Spacer(minLength: 0)
                HStack(spacing: 2) {
                    ForEach(SessionSort.allCases, id: \.self) { option in
                        let active = sessionSort == option
                        Button {
                            sessionSort = option
                        } label: {
                            Text(option.label)
                                .font(.system(size: 10.5, weight: active ? .semibold : .medium))
                                .foregroundStyle(active ? theme.foreground : theme.mutedForeground)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(active ? theme.card : .clear, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 5, style: .continuous)
                                        .strokeBorder(active ? theme.border : .clear, lineWidth: 1)
                                )
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(2)
                .background(theme.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

                Button(action: toggle) {
                    chip(currency.useWon ? "KRW" : "USD")
                }
                .buttonStyle(.plain)
                .accessibilityLabel(currency.useWon ? "달러로 전환" : "원화로 전환")
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(theme.muted.opacity(theme.isDark ? 0.5 : 0.7))

            Rectangle().fill(theme.border).frame(height: 1)

            if filtered.isEmpty {
                VStack(spacing: 4) {
                    Text(!hasConnection
                         ? "연결된 사용량 폴더가 없습니다"
                         : (allSessions.isEmpty ? "최근 30일간 기록된 작업 세션이 없습니다" : "\(sessionFilter.label) 세션 기록이 없습니다"))
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(theme.foreground)
                    #if BETA
                    Text(!hasConnection
                         ? "Claude Code 또는 Codex 폴더를 연결하면 최근 30일 세션별 사용량이 표시됩니다."
                         : "최근 30일 기준 최대 50개 세션의 토큰과 추정 환산액을 표시합니다.")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.mutedForeground)
                        .lineLimit(2)
                        .multilineTextAlignment(.center)
                    #else
                    Text(!hasConnection
                         ? "Claude Code, Codex 또는 Gemini CLI 기록이 감지되면 최근 30일 세션별 사용량이 표시됩니다."
                         : "최근 30일 기준 최대 50개 세션의 토큰과 추정 환산액을 표시합니다.")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.mutedForeground)
                        .lineLimit(2)
                        .multilineTextAlignment(.center)
                    #endif
                }
                .frame(maxWidth: .infinity)
                .padding(.horizontal, 16)
                .padding(.vertical, 28)
            } else {
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(Array(filtered.enumerated()), id: \.element.id) { idx, session in
                            if idx > 0 {
                                Rectangle().fill(theme.border.opacity(0.45)).frame(height: 1).padding(.leading, 12)
                            }
                            HStack(spacing: 10) {
                                HStack(spacing: 8) {
                                    Circle()
                                        .fill(session.provider.brand.color(dark: theme.isDark))
                                        .frame(width: 7, height: 7)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(session.projectName)
                                            .font(.system(size: 12.5, weight: .semibold))
                                            .foregroundStyle(theme.foreground)
                                            .lineLimit(1)
                                            .truncationMode(.tail)
                                        HStack(spacing: 4) {
                                            Text(session.provider.label)
                                                .font(.system(size: 10.5, weight: .medium))
                                            if let model = session.model {
                                                Text("· " + model)
                                            }
                                            Text("· \(session.calls)회 · " + relativeStamp(session.lastActiveAt, now: now))
                                        }
                                        .font(.system(size: 10.5).monospacedDigit())
                                        .foregroundStyle(theme.mutedForeground)
                                        .lineLimit(1)
                                    }
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)

                                VStack(alignment: .trailing, spacing: 2) {
                                    if let cost = session.cost {
                                        Text(currency.amount(cost))
                                            .font(.system(size: 12.5, weight: .semibold).monospacedDigit())
                                            .foregroundStyle(theme.foreground)
                                    } else {
                                        Text("단가 미지원")
                                            .font(.system(size: 11.5, weight: .medium))
                                            .foregroundStyle(theme.mutedForeground)
                                    }
                                    Text(compactTokens(session.tokens))
                                        .font(.system(size: 10.5).monospacedDigit())
                                        .foregroundStyle(theme.mutedForeground)
                                }
                                .fixedSize(horizontal: true, vertical: false)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7)
                        }
                        if allMatching.count > filtered.count {
                            Rectangle().fill(theme.border.opacity(0.45)).frame(height: 1)
                            Text("최근 30일 상위 \(filtered.count)개 표시 · 전체 \(allMatching.count)개")
                                .font(.system(size: 10.5).monospacedDigit())
                                .foregroundStyle(theme.mutedForeground)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 6)
                        }
                    }
                }
                .frame(maxHeight: 330)
            }
        }
        .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
    }
    func money(_ name: String, _ cost: Money?) -> some View {
        HStack(spacing: 12) {
            Text(name + "  " + (cost?.at.map { stamp($0) } ?? "미연결"))
                .font(.system(size: 12).monospacedDigit())
                .foregroundStyle(theme.mutedForeground)
            Spacer()
            HStack(spacing: 4) {
                Text("오늘").font(.system(size: 11.5)).foregroundStyle(theme.mutedForeground)
                Text(snapshot?.today(now, currency) ?? "—")
                    .font(.system(size: 13, weight: .semibold).monospacedDigit())
                    .foregroundStyle(theme.foreground)
            }
            HStack(spacing: 4) {
                Text("이번 달").font(.system(size: 11.5)).foregroundStyle(theme.mutedForeground)
                Text(cost?.value(cost?.month, now, .month, currency) ?? "—")
                    .font(.system(size: 13, weight: .semibold).monospacedDigit())
                    .foregroundStyle(theme.foreground)
            }
        }
    }
    var displayedSaltNotice: SaltNotice? {
        if onDismissSaltNotice != nil {
            return saltNotice
        }
        return saltNotice ?? snapshot?.saltNotice
    }
    private func saltNoticeBanner(_ notice: SaltNotice) -> some View {
        let bg: Color = {
            switch notice.severity {
            case .info: theme.infoSoft
            case .warning: theme.warningSoft
            case .error: theme.destructiveSoft
            }
        }()
        let accent: Color = {
            switch notice.severity {
            case .info: theme.infoForeground
            case .warning: theme.warningForeground
            case .error: theme.destructiveForeground
            }
        }()
        let border: Color = {
            switch notice.severity {
            case .info: theme.info.opacity(0.45)
            case .warning: theme.warning.opacity(0.45)
            case .error: theme.destructive.opacity(0.45)
            }
        }()
        return HStack(alignment: .top, spacing: 8) {
            Image(systemName: notice.symbol)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(accent)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 2) {
                Text(notice.title)
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(accent)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
                Text(notice.detail)
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.foreground)
                    .lineLimit(nil)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if notice.isDismissible, let onDismissSaltNotice {
                Button("확인", action: onDismissSaltNotice)
                    .buttonStyle(ShadcnButtonStyle(variant: .outline, theme: theme, compact: true))
                    .fixedSize()
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(bg, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(border, lineWidth: 1)
        )
    }
    var body: some View {
        VStack(spacing: 10) {
            // Header
            HStack(spacing: 8) {
                Text("AiUsageBoard")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(theme.foreground)
                Spacer()
                if let onThemeChange {
                    ThemeSwitcher(mode: themeMode, theme: theme, select: onThemeChange)
                }
            }

            if let notice = displayedSaltNotice {
                saltNoticeBanner(notice)
            }

            tabBar

            if activeTab == .sessions {
                sessionsView
            } else {
            // Accounts & Quota / Connected Services Card
            #if BETA
            let hasClaude = snapshot?.claude?.connected == true
            let hasCodexSummary = snapshot?.codexSummary?.connected == true
            let hasCodexQuotas = !rows.isEmpty
            let hasProfiles = !plans.profiles.isEmpty
            let hasSummarySection = hasClaude || (hasCodexSummary && !hasCodexQuotas)
            if hasClaude || hasCodexQuotas || hasCodexSummary || hasProfiles {
                let entries = snapshot?.visibleIndices ?? []
                let entryData = entries.map { i -> (index: Int, row: Row?, forecasts: (short: BurnForecast?, week: BurnForecast?)) in
                    let row = rows[i]
                    return (i, row, rowForecasts(row))
                }
                let forecastRowCount = entryData.filter { $0.forecasts.short != nil || $0.forecasts.week != nil }.count
                let hasActiveExpandedRow = expandedRowID != nil && entryData.contains { item in
                    rowKey(item.index, row: item.row) == expandedRowID
                        && (item.forecasts.short != nil || item.forecasts.week != nil)
                }
                let listLayout = AccountListLayout.resolve(
                    accountCount: entries.count,
                    forecastRowCount: forecastRowCount,
                    profileCount: plans.profiles.count,
                    hasExpandedDrawer: hasActiveExpandedRow,
                    visibleScreenHeight: availableScreenHeight,
                    hasSaltNotice: displayedSaltNotice != nil,
                    extraChromeHeight: accountListExtraChromeHeight(),
                    rowExtraHeight: accountListRowExtraHeight()
                )
                let profileRows = ForEach(Array(plans.profiles.enumerated()), id: \.element.generation) { idx, profile in
                    let brand = ServiceBrand.forService(profile.service)
                    if hasCodexQuotas || idx > 0 {
                        Rectangle().fill(theme.border.opacity(0.6)).frame(height: 1)
                    }
                    HStack(spacing: 7) {
                        Circle()
                            .fill(brand.color(dark: theme.isDark))
                            .frame(width: 7, height: 7)
                        Text(profile.profileCode)
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(theme.foreground)
                        Text(profile.service + " · 직접")
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.mutedForeground)
                        Text(plans.choice(profile) ?? "미확인")
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.mutedForeground)
                        Spacer()
                        Text("로컬 표시")
                            .font(.system(size: 11))
                            .foregroundStyle(theme.mutedForeground)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                }

                VStack(spacing: 0) {
                    if hasCodexQuotas {
                        HStack(spacing: 10) {
                            Text("Codex 계정 · 플랜").frame(width: 204, alignment: .leading)
                            Text("5시간 잔여").frame(maxWidth: .infinity, alignment: .trailing)
                            Text("주간 잔여").frame(maxWidth: .infinity, alignment: .trailing)
                        }
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(theme.mutedForeground)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(theme.muted.opacity(theme.isDark ? 0.5 : 0.7))

                        Rectangle().fill(theme.border).frame(height: 1)

                        let codexListBody = VStack(spacing: 0) {
                            ForEach(Array(entryData.enumerated()), id: \.element.index) { pos, item in
                                let i = item.index
                                let row = item.row
                                if pos > 0 {
                                    Rectangle().fill(theme.border.opacity(0.45)).frame(height: 1).padding(.leading, 12)
                                }
                                expandableAccountRow(
                                    index: i,
                                    row: row,
                                    brand: .codex,
                                    titleText: row?.accountUnverified == true ? "계정 미확인" : names.title(i, row: row),
                                    sourceText: "Codex",
                                    planText: row?.accountUnverified == true ? nil : plan(i),
                                    verticalPadding: 7,
                                    precomputedForecasts: item.forecasts
                                )
                            }
                            if hasProfiles {
                                profileRows
                            }
                        }
                        if listLayout.shouldScroll {
                            ScrollViewReader { proxy in
                                ScrollView {
                                    codexListBody
                                }
                                .frame(height: listLayout.maxListHeight)
                                .onAppear {
                                    if let expandedRowID {
                                        proxy.scrollTo(expandedRowID, anchor: .center)
                                    }
                                }
                                .onChange(of: expandedRowID) { _, newID in
                                    if let newID {
                                        proxy.scrollTo(newID, anchor: .center)
                                    }
                                }
                            }
                        } else {
                            codexListBody
                        }
                    }

                    if hasSummarySection {
                        if hasCodexQuotas {
                            Rectangle().fill(theme.border).frame(height: 1)
                        }
                        HStack(spacing: 10) {
                            Text("연결된 서비스 · 요약").frame(width: 186, alignment: .leading)
                            Text("최근 5시간").frame(maxWidth: .infinity, alignment: .trailing)
                            Text("오늘").frame(maxWidth: .infinity, alignment: .trailing)
                            Text("이번 달").frame(maxWidth: .infinity, alignment: .trailing)
                        }
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(theme.mutedForeground)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(theme.muted.opacity(theme.isDark ? 0.5 : 0.7))

                        Rectangle().fill(theme.border).frame(height: 1)

                        if let claude = snapshot?.claude, claude.connected {
                            HStack(spacing: 10) {
                                HStack(spacing: 7) {
                                    Circle()
                                        .fill(ServiceBrand.claude.color(dark: theme.isDark))
                                        .frame(width: 7, height: 7)
                                    VStack(alignment: .leading, spacing: 1) {
                                        HStack(spacing: 5) {
                                            Text("Claude Code")
                                                .font(.system(size: 12.5, weight: .semibold))
                                                .foregroundStyle(theme.foreground)
                                            if let model = claude.recentModel {
                                                Text(model)
                                                    .font(.system(size: 10.5, weight: .medium))
                                                    .foregroundStyle(theme.mutedForeground)
                                            }
                                        }
                                        Text(claude.claudeSubtitle(now: now))
                                            .font(.system(size: 10.5))
                                            .foregroundStyle(theme.mutedForeground)
                                    }
                                }
                                .frame(width: 186, alignment: .leading)
                                summaryCell(claude, window: .fiveHour)
                                summaryCell(claude, window: .day)
                                summaryCell(claude, window: .month)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7)
                        }

                        if !hasCodexQuotas, let codexSum = snapshot?.codexSummary, codexSum.connected {
                            if hasClaude {
                                Rectangle().fill(theme.border.opacity(0.45)).frame(height: 1).padding(.leading, 12)
                            }
                            HStack(spacing: 10) {
                                HStack(spacing: 7) {
                                    Circle()
                                        .fill(ServiceBrand.codex.color(dark: theme.isDark))
                                        .frame(width: 7, height: 7)
                                    VStack(alignment: .leading, spacing: 1) {
                                        HStack(spacing: 5) {
                                            Text("Codex")
                                                .font(.system(size: 12.5, weight: .semibold))
                                                .foregroundStyle(theme.foreground)
                                            if let model = codexSum.recentModel {
                                                Text(model)
                                                    .font(.system(size: 10.5, weight: .medium))
                                                    .foregroundStyle(theme.mutedForeground)
                                            }
                                        }
                                        Text(codexSum.codexSubtitle(now: now))
                                            .font(.system(size: 10.5))
                                            .foregroundStyle(theme.mutedForeground)
                                    }
                                }
                                .frame(width: 186, alignment: .leading)
                                summaryCell(codexSum, window: .fiveHour)
                                summaryCell(codexSum, window: .day)
                                summaryCell(codexSum, window: .month)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 7)
                        }
                    }

                    if !hasCodexQuotas && hasProfiles {
                        if hasSummarySection {
                            Rectangle().fill(theme.border.opacity(0.6)).frame(height: 1)
                        }
                        let manualListBody = VStack(spacing: 0) {
                            profileRows
                        }
                        if listLayout.shouldScroll {
                            ScrollView {
                                manualListBody
                            }
                            .frame(height: listLayout.maxListHeight)
                        } else {
                            manualListBody
                        }
                    }
                }
                .onChange(of: listLayout.shouldScroll) { _, _ in
                    hoveredRowID = nil
                }
                .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
            }

            // Token Cost Card
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text("토큰 환산액")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.foreground)
                    if currency.requested && currency.rate == nil {
                        Text("환율 없음 · USD 표시")
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.mutedForeground)
                    }
                    Spacer(minLength: 0)
                    Button(action: toggle) {
                        chip(currency.useWon ? "KRW → USD" : "USD → KRW")
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(currency.useWon ? "달러로 전환" : "원화로 전환")
                }
                money("갱신", snapshot?.local)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

            // 12-Week Activity Heatmap Card
            ActivityGrid(daily: snapshot?.local.daily ?? [:], now: Date(timeIntervalSince1970: now), theme: theme)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
            #else
            let entries = snapshot?.visibleIndices ?? []
            let entryData = entries.map { i -> (index: Int, row: Row?, forecasts: (short: BurnForecast?, week: BurnForecast?)) in
                let row = rows[i]
                return (i, row, rowForecasts(row))
            }
            let forecastRowCount = entryData.filter { $0.forecasts.short != nil || $0.forecasts.week != nil }.count
            let hasActiveExpandedRow = expandedRowID != nil && entryData.contains { item in
                rowKey(item.index, row: item.row) == expandedRowID
                    && (item.forecasts.short != nil || item.forecasts.week != nil)
            }
            let listLayout = AccountListLayout.resolve(
                accountCount: entries.count,
                forecastRowCount: forecastRowCount,
                profileCount: plans.profiles.count,
                hasExpandedDrawer: hasActiveExpandedRow,
                visibleScreenHeight: availableScreenHeight,
                hasSaltNotice: displayedSaltNotice != nil,
                extraChromeHeight: accountListExtraChromeHeight(),
                rowExtraHeight: accountListRowExtraHeight()
            )
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Text("계정 · 서비스 · 플랜").frame(width: 204, alignment: .leading)
                    Text("5시간 잔여").frame(maxWidth: .infinity, alignment: .trailing)
                    Text("주간 잔여").frame(maxWidth: .infinity, alignment: .trailing)
                }
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(theme.mutedForeground)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(theme.muted.opacity(theme.isDark ? 0.5 : 0.7))

                Rectangle().fill(theme.border).frame(height: 1)

                let rowsBody = VStack(spacing: 0) {
                    if entries.isEmpty && plans.profiles.isEmpty {
                        HStack {
                            Text(snapshot == nil ? "계정 한도를 확인하는 중…" : "감지된 계정 한도 없음 · Claude Code, Codex 또는 Gemini CLI 로그인 시 자동 표시")
                                .font(.system(size: 11.5))
                                .foregroundStyle(theme.mutedForeground)
                            Spacer()
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                    } else {
                        ForEach(Array(entryData.enumerated()), id: \.element.index) { pos, item in
                            let i = item.index
                            let row = item.row
                            let svc = snapshot?.service(at: i) ?? "Claude"
                            let brand = ServiceBrand.forService(svc)
                            if pos > 0 {
                                let prevIndex = entryData[pos - 1].index
                                let prevSvc = snapshot?.service(at: prevIndex) ?? "Claude"
                                if prevSvc != svc {
                                    Rectangle().fill(theme.border).frame(height: 1)
                                } else {
                                    Rectangle().fill(theme.border.opacity(0.45)).frame(height: 1).padding(.leading, 12)
                                }
                            }
                            expandableAccountRow(
                                index: i,
                                row: row,
                                brand: brand,
                                titleText: row?.accountUnverified == true ? "계정 미확인" : names.title(i, row: row),
                                sourceText: row?.sourceLabel ?? (svc == "Codex" ? (row?.cliSnapshot == true ? "Codex CLI" : "Codex") : svc),
                                planText: row?.accountUnverified == true ? nil : plan(i),
                                verticalPadding: 6,
                                precomputedForecasts: item.forecasts
                            )
                        }
                    }
                    let hasPriorEntries = !entries.isEmpty
                    ForEach(Array(plans.profiles.enumerated()), id: \.element.generation) { idx, profile in
                        let brand = ServiceBrand.forService(profile.service)
                        if hasPriorEntries || idx > 0 {
                            Rectangle().fill(theme.border.opacity(0.6)).frame(height: 1)
                        }
                        HStack(spacing: 7) {
                            Circle()
                                .fill(brand.color(dark: theme.isDark))
                                .frame(width: 7, height: 7)
                            Text(profile.profileCode)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(theme.foreground)
                            Text(profile.service + " · 직접")
                                .font(.system(size: 10.5))
                                .foregroundStyle(theme.mutedForeground)
                            Text(plans.choice(profile) ?? "미확인")
                                .font(.system(size: 10.5))
                                .foregroundStyle(theme.mutedForeground)
                            Spacer()
                            Text("한도 미연결")
                                .font(.system(size: 11))
                                .foregroundStyle(theme.mutedForeground)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                    }
                }
                if listLayout.shouldScroll {
                    ScrollViewReader { proxy in
                        ScrollView {
                            rowsBody
                        }
                        .frame(height: listLayout.maxListHeight)
                        .onAppear {
                            if let expandedRowID {
                                proxy.scrollTo(expandedRowID, anchor: .center)
                            }
                        }
                        .onChange(of: expandedRowID) { _, newID in
                            if let newID {
                                proxy.scrollTo(newID, anchor: .center)
                            }
                        }
                    }
                } else {
                    rowsBody
                }
            }
            .onChange(of: listLayout.shouldScroll) { _, _ in
                hoveredRowID = nil
            }
            .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

            // Token Cost Card
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text("토큰 환산액")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.foreground)
                    if currency.requested && currency.rate == nil {
                        Text("환율 없음 · USD 표시")
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.mutedForeground)
                    }
                    Spacer(minLength: 0)
                    Button(action: toggle) {
                        chip(currency.useWon ? "KRW → USD" : "USD → KRW")
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(currency.useWon ? "달러로 전환" : "원화로 전환")
                }
                money("갱신", snapshot?.local)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))

            // 12-Week Activity Heatmap Card
            ActivityGrid(daily: snapshot?.local.daily ?? [:], now: Date(timeIntervalSince1970: now), theme: theme)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(theme.border, lineWidth: 1))
            #endif
            }
        }
        .font(.system(size: 13).monospacedDigit())
        .foregroundStyle(theme.foreground)
        .lineLimit(1)
        .minimumScaleFactor(0.78)
    }
}

struct ActivityGrid: View {
    let daily: [String: Int]
    let now: Date
    var theme: ShadcnTheme? = nil
    @Environment(\.colorScheme) private var scheme
    @State private var hovered: String?
    @State private var selected: String?
    private let calendar = Calendar(identifier: .gregorian)
    private var resolvedTheme: ShadcnTheme { theme ?? ShadcnTheme(scheme: scheme) }

    static func key(_ date: Date, calendar: Calendar) -> String {
        let c = calendar.dateComponents([.year,.month,.day], from: date)
        return String(format: "%04d-%02d-%02d", c.year!, c.month!, c.day!)
    }
    private func square(_ level: Int?) -> some View {
        let palette = resolvedTheme.heatmap
        return RoundedRectangle(cornerRadius: 3, style: .continuous)
            .fill(level.map { palette[$0] } ?? .clear)
            .overlay(
                RoundedRectangle(cornerRadius: 3, style: .continuous)
                    .strokeBorder(
                        level == nil ? resolvedTheme.border : resolvedTheme.border.opacity(0.5),
                        style: StrokeStyle(lineWidth: 1, dash: level == nil ? [2, 2] : [])
                    )
            )
            .frame(width: 13, height: 13)
    }
    private func value(_ key: String) -> String {
        daily[key].map { $0.formatted(.number.grouping(.automatic)) } ?? "미수집"
    }
    private func tile(_ date: Date, peak: Int) -> some View {
        let key = Self.key(date, calendar: calendar)
        let level = daily[key].map { $0 == 0 ? 0 : min(4, 1 + Int(Double($0) / Double(peak) * 4)) }
        return Button { selected = key } label: {
            square(level).overlay(
                RoundedRectangle(cornerRadius: 3, style: .continuous)
                    .stroke((hovered ?? selected) == key ? resolvedTheme.primary : .clear, lineWidth: 1.5)
            )
            .contentShape(Rectangle())
        }.buttonStyle(.plain)
            .onHover { inside in
                if inside { hovered = key } else if hovered == key { hovered = nil }
            }.accessibilityLabel(key + " " + value(key))
    }
    var body: some View {
        let first = calendar.date(byAdding: .day, value: -83, to: now)!
        let offset = calendar.component(.weekday, from: first) - 1
        let columns = (offset+90)/7
        let today = Self.key(now, calendar: calendar)
        let focus = hovered ?? selected ?? today
        let peak = max(1, daily.values.max() ?? 0)
        HStack(spacing: 18) {
            VStack(alignment: .leading, spacing: 4) {
                Text("최근 12주 · 토큰")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(resolvedTheme.foreground)
                Text("오늘  " + value(today))
                    .font(.system(size: 16, weight: .semibold).monospacedDigit())
                    .foregroundStyle(resolvedTheme.foreground)
                Text(focus + "   " + value(focus))
                    .font(.system(size: 11).monospacedDigit())
                    .foregroundStyle(resolvedTheme.mutedForeground)
                #if BETA
                Text("Claude Code · Codex 기록분")
                    .font(.system(size: 10.5))
                    .foregroundStyle(resolvedTheme.mutedForeground)
                #else
                Text("Claude Code · Codex · Gemini 기록분")
                    .font(.system(size: 10.5))
                    .foregroundStyle(resolvedTheme.mutedForeground)
                #endif
                HStack(spacing: 4) {
                    square(nil)
                    Text("미수집   0")
                    ForEach(0..<5, id: \.self) { square($0) }
                    Text("많음")
                }
                .foregroundStyle(resolvedTheme.mutedForeground)
            }.frame(maxWidth: .infinity, alignment: .leading)
            Grid(horizontalSpacing: 4, verticalSpacing: 3) {
                GridRow {
                    Color.clear.frame(width: 18, height: 12)
                    ForEach(0..<columns, id: \.self) { col in
                        let d = calendar.date(byAdding: .day, value: min(83, col*7+6-offset), to: first)!
                        let month = calendar.component(.month, from: d)
                        let show = col == 0 || (calendar.component(.day, from: d) <= 7 && col*7-offset <= 83)
                        Text(show ? "\(month)월" : "").fixedSize().frame(width: 13)
                    }
                }
                ForEach(0..<7, id: \.self) { r in
                    GridRow {
                        Text(["일","월","화","수","목","금","토"][r])
                        ForEach(0..<columns, id: \.self) { col in
                            let n = col*7+r-offset
                            if (0..<84).contains(n) {
                                tile(calendar.date(byAdding: .day, value: n, to: first)!, peak: peak)
                            } else { Color.clear.frame(width: 13, height: 13) }
                        }
                    }
                }
            }.foregroundStyle(resolvedTheme.mutedForeground)
        }.font(.system(size: 11).monospacedDigit()).padding(.vertical, 2)
    }
}
