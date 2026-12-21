import Foundation
@main enum Checks {
    static func main() throws {
        if CommandLine.arguments.count == 3 {
            let root = URL(fileURLWithPath: CommandLine.arguments[2])
            if CommandLine.arguments[1] == "save" {
                let rate = Rate(day: "2026-01-01", won: 1350)
                try JSONEncoder().encode(rate).write(to: root.appendingPathComponent("ecb.json"))
                try Currency.toggle(root)
                var settings = Names()
                settings.labels[0] = "Custom"
                try settings.save(root)
            } else {
                let restored = Names.read(root)
                precondition(restored.labels[0] == "Custom")
                precondition(Currency.read(root).amount(2) == "₩2,700")
            }
            return
        }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let registry = directory.appendingPathComponent("display-codes.json")
        precondition(Names.reserved("ABC123", registry: registry))
        try Data(#"{"offline":{"code":"ABC123"}}"#.utf8).write(to: registry)
        precondition(Names.reserved("ABC123", registry: registry))
        precondition(!Names.reserved("DEF456", registry: registry))
        var names = Names.read(directory)
        precondition(names.labels.allSatisfy { $0.isEmpty })
        precondition(!Names.valid("a@b") && !Names.valid("123456789"))
        var legacy = Names()
        legacy.labels = Names.previous
        legacy.labels[2] = "직접설정"
        legacy.version = nil
        try legacy.save(directory)
        let migrated = Names.read(directory)
        precondition(migrated.labels == ["","","직접설정","","",""])
        var edit = AccountEdit(generation: "a", alias: "draft", draft: "test", revealed: "sample")
        precondition(!edit.matches("b") && !edit.matches(nil))
        edit.reset("b", label: "B1A2C3")
        precondition(edit.draft.isEmpty && edit.revealed.isEmpty && edit.alias == "B1A2C3")
        precondition(refreshMessage(success: true, saved: false) == "별칭 저장 실패")
        var gate = DisplayGate()
        precondition(gate.begin() == nil)
        gate.finish(success: true)
        let old = gate.begin()
        gate.refresh()
        precondition(old != nil && gate.request == nil && gate.begin() == nil)
        gate.finish(success: false)
        precondition(gate.begin() == nil)
        gate.finish(success: true)
        precondition(gate.begin() != old)
        names.labels[0] = "업무"
        let row = Row(at: 123, short: nil, week: nil, slot: 3, generation: "first", code: "ABC123")
        names.bind([row])
        var other = row
        other.generation = "second"
        other.code = "XYZ987"
        precondition(names.title(0, row: other) == "XYZ987")
        let summary = Snapshot(local: Money(at: 123, day: nil, month: nil), codex: [row], rows: [])
        let example = "xx••x@xx•••.xx"
        let board = Board(snapshot: summary, now: 123, currency: Currency(rate: nil, requested: false),
                          names: names, displayActive: true, labels: ["0:first": example, "6:first": example, "10:first": example])
        precondition(board.displayLabel(0, row) == example)
        precondition(board.displayLabel(1, row) == nil && board.displayLabel(6, row) == nil)
        precondition(board.displayLabel(7, row) == nil)
        precondition(board.displayLabel(7, other) == nil && board.displayLabel(0, other) == nil)
        var plans = PlanSettings()
        var team = [Row?](repeating: nil, count: 7)
        team[6] = other
        let mixed = Snapshot(local: summary.local, codex: [row], rows: team)
        var cliRow = row
        cliRow.cliSnapshot = true
        cliRow.codexPlan = "Pro"
        func cliTitle(_ source: Row, at time: Double) -> String {
            let data = Snapshot(local: summary.local, codex: [source], rows: [])
            precondition(data.withoutCLI().codex.isEmpty)
            return Board(snapshot:data, now:time, currency:Currency(rate:nil, requested:false),
                         names:names, plans:plans, plansReady:true).plan(7)
        }
        precondition(cliTitle(cliRow, at:123) == "Pro")
        precondition(cliTitle(cliRow, at:1923) == "미확인")
        cliRow.codexPlan = "other"
        precondition(cliTitle(cliRow, at:123) == "미확인")
        cliRow.codexPlan = nil
        precondition(cliTitle(cliRow, at:123) == "미확인")
        precondition(mixed.withoutCLI().codex.count == 1)
        let direct = mixed.planTarget(7, now: 123, revision: plans.revision)!
        let group = mixed.planTarget(6, now: 123, revision: plans.revision)!
        func title(_ i: Int, _ time: Double = 123) -> String {
            Board(snapshot: mixed, now: time, currency: Currency(rate: nil, requested: false),
                  names: names, plans: plans, plansReady: true).plan(i)
        }
        precondition(title(6) == "미확인" && title(7) == "미확인")
        try plans.apply("Pro", to: direct, live: direct, directory: directory)
        try plans.apply("AI Ultra", to: group, live: group, directory: directory)
        precondition(title(6) == "AI Ultra (직접)" && title(7) == "Pro (직접)")
        precondition(title(7,1923) == "미확인" && title(6,122) == "미확인")
        let conflict = Snapshot(local: summary.local, codex: [row,other], rows: [])
        precondition(conflict.planTarget(7, now: 123, revision: plans.revision) == nil)
        let switched = Snapshot(local: summary.local, codex: [other], rows: [])
        let next = switched.planTarget(7, now: 123, revision: plans.revision)!
        precondition(plans.choice(next) == nil)
        do { try plans.apply("Plus", to: direct, live: next, directory: directory); preconditionFailure() } catch {}
        do { try plans.apply("Pro", to: group, live: group, directory: directory); preconditionFailure() } catch {}
        plans.refresh()
        precondition(title(6) == "미확인" && title(7) == "Pro (직접)")
        do { try plans.apply("Plus", to: direct, live: direct, directory: directory); preconditionFailure() } catch {}
        plans = PlanSettings.read(directory)
        precondition(title(7) == "Pro (직접)" && title(6) == "미확인")
        let restoredTarget = mixed.planTarget(7, now: 123, revision: plans.revision)!
        try plans.apply(nil, to: restoredTarget, live: restoredTarget, directory: directory)
        plans = PlanSettings.read(directory)
        precondition(title(7) == "미확인")
        try plans.addProfile("Claude", reserved: ["ABC123"], directory: directory)
        try plans.addProfile("Gemini", reserved: ["ABC123"], directory: directory)
        let personal = plans.profiles.first { $0.service == "Gemini" }!
        try plans.apply("AI Pro", to: personal, live: personal, directory: directory)
        plans = PlanSettings.read(directory)
        let restored = plans.profiles.first { $0.service == "Gemini" }!
        precondition(plans.choice(restored) == "AI Pro" && title(6) == "미확인")
        try plans.apply(nil, to: restored, live: restored, directory: directory)
        precondition(plans.choice(restored) == nil)
        try plans.removeProfile(restored, directory: directory)
        precondition(PlanSettings.read(directory).profiles.count == 1)
        let encoded = try JSONEncoder().encode(summary)
        precondition(!encoded.contains(64))
        try names.save(directory)
        let loaded = Names.read(directory)
        precondition(loaded.title(0, row: row) == "업무" && loaded.title(1, row: other) == "XYZ987")
        let xml = "<Envelope><Cube time='2026-01-01'><Cube currency='USD' rate='2'/><Cube currency='KRW' rate='2701'/></Cube></Envelope>"
        let rate = Rate.parse(Data(xml.utf8))
        precondition(rate?.won == 1350.5)
        precondition(Rate.parse(Data("<x/>".utf8)) == nil)
        precondition(Currency.read(directory).code == "USD")
        try Currency.toggle(directory)
        precondition(Currency.read(directory).requested && Currency.read(directory).code == "USD")
        try JSONEncoder().encode(rate).write(to: directory.appendingPathComponent("ecb.json"))
        let saved = Currency.read(directory)
        precondition(saved.code == "KRW" && saved.amount(1) == "₩1,351")
        precondition(saved.amount(0.00001) == "<₩1")
        try Currency.toggle(directory)
        precondition(Currency.read(directory).amount(1) == "$1.00")
        precondition(Currency.read(directory).rate == rate)
        let future = Snapshot(local: Money(at: 1120, day: 1, month: 2),
                              codex: [Row(at: 1120, short: nil, week: nil)], rows: [])
        precondition(future.today(1000, saved) == "—")
        precondition(future.today(1120, saved) == "₩1,351")
        precondition(future.today(1120, Currency.read(directory)) == "$1.00")
        precondition(future.today(2920, saved) == "—")
        let blocked = directory.appendingPathComponent("currency")
        do { try Currency.toggle(blocked); preconditionFailure() } catch {}
        do { try names.save(blocked); preconditionFailure() } catch {}
        precondition(Currency.read(directory).code == "USD")
        precondition(Names.read(directory).labels == names.labels)
        precondition(!fresh(1120, 1000) && !fresh(1120, 2920))
        let empty = Limit(left: 0, reset: 300)
        let earlier = Limit(left: 50, reset: 100)
        precondition(earlier.text(100) == "재측정 필요")
        precondition(empty.text(100).hasPrefix("0%"))
        precondition(empty.text(300) == "재측정 필요")
        precondition(!fresh(nil, 1) && !fresh(1, 1801) && fresh(1, 1800))
        precondition(Limit(left: 0.4, reset: nil).text(0) == "<1%  미정")
        precondition(Limit(left: 0, reset: nil).percentText() == "0%")
        precondition(Limit(left: -0.5, reset: nil).percentText() == "0%")
        precondition(Money(at: 0, day: 1, month: 2).value(1, 1800, .day) == "—")
        // 0% exhausted quota with future reset must stay visible after 30 minutes (never masked as "오래됨")
        let exhausted = Limit(left: 0, reset: 10_000)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 5_000) == .measured(exhausted))
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 10_000) == .expired)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 1_000, now: 10_500) == .expired)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 0, reset: nil), at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 42, reset: 10_000), at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: Limit(left: 42, reset: 10_000), at: 1_000, now: 2_000) == .measured(Limit(left: 42, reset: 10_000)))
        precondition(QuotaDisplayState.resolve(limit: nil, at: nil, now: 5_000) == .unconfirmed)
        precondition(QuotaDisplayState.resolve(limit: nil, at: 1_000, now: 2_000) == .unmeasured)
        precondition(QuotaDisplayState.resolve(limit: nil, at: 1_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.resolve(limit: exhausted, at: 6_000, now: 5_000) == .stale)
        precondition(QuotaDisplayState.expired.fallbackText == "재측정 필요" && QuotaDisplayState.stale.fallbackText == "오래됨")
        precondition(compactTokens(0) == "0 토큰" && compactTokens(45_200) == "45.2K 토큰" && compactTokens(1_250_000) == "1.25M 토큰")
        // Currency.toggleForUI: offline failure / in-flight re-click must NOT flip requested back to USD
        let toggleDir = directory.appendingPathComponent("currency-toggle", isDirectory: true)
        try FileManager.default.createDirectory(at: toggleDir, withIntermediateDirectories: true)
        let t1 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t1.decision == .fetchRateForKRW && t1.currency.requested && !t1.currency.useWon)
        let t2 = try Currency.toggleForUI(toggleDir, isFetchingRate: true)
        precondition(t2.decision == .alreadyFetchingRate && t2.currency.requested && Currency.read(toggleDir).requested)
        let t3 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t3.decision == .fetchRateForKRW && t3.currency.requested && Currency.read(toggleDir).requested)
        try JSONEncoder().encode(rate).write(to: toggleDir.appendingPathComponent("ecb.json"))
        let t4 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t4.decision == .switchedToUSD && !t4.currency.requested && !t4.currency.useWon)
        let t5 = try Currency.toggleForUI(toggleDir, isFetchingRate: false)
        precondition(t5.decision == .switchedToKRW && t5.currency.requested && t5.currency.useWon)
        // ServiceSummary stale & midnight rollover behavior
        var seoulCal = Calendar(identifier: .gregorian)
        seoulCal.timeZone = TimeZone(identifier: "Asia/Seoul")!
        let beforeMidnight = ISO8601DateFormatter().date(from: "2026-12-10T14:55:00Z")!.timeIntervalSince1970 // 23:55 KST
        let afterMidnight = ISO8601DateFormatter().date(from: "2026-12-10T15:05:00Z")!.timeIntervalSince1970  // 00:05 KST next day
        let sum = ServiceSummary(connected: true, at: beforeMidnight, todayTokens: 500, monthTokens: 5000,
                                 todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5")
        let usd = Currency(rate: nil, requested: false)
        let sameDay = sum.cellDisplay(now: beforeMidnight + 60, period: .day, currency: usd, calendar: seoulCal)
        precondition(sameDay.primary == "500 토큰" && sameDay.secondary == "$0.25" && sameDay.highlighted)
        precondition(sum.claudeSubtitle(now: beforeMidnight + 60, calendar: seoulCal) == "오늘 2회 · 이번 달 12회")
        let rolledDay = sum.cellDisplay(now: afterMidnight, period: .day, currency: usd, calendar: seoulCal)
        let rolledMonth = sum.cellDisplay(now: afterMidnight, period: .month, currency: usd, calendar: seoulCal)
        precondition(rolledDay.primary == "—" && rolledDay.secondary == "오래됨" && !rolledDay.highlighted)
        precondition(rolledMonth.primary == "5,000 토큰" && rolledMonth.secondary == "$2.50")
        precondition(sum.claudeSubtitle(now: afterMidnight, calendar: seoulCal) == "이번 달 12회 응답")
        let staleCell = sum.cellDisplay(now: beforeMidnight + 3600, period: .month, currency: usd, calendar: seoulCal)
        precondition(staleCell.primary == "—" && staleCell.secondary == "오래됨" && !staleCell.highlighted)
        precondition(sum.claudeSubtitle(now: beforeMidnight + 3600, calendar: seoulCal) == "갱신 필요")
        precondition(sum.codexSubtitle(now: beforeMidnight + 3600, calendar: seoulCal) == "갱신 필요 · 한도 대기 중")
        // Rolling 5h window cellDisplay stays active across midnight while fresh, and goes stale after 30m
        let sum5h = ServiceSummary(connected: true, at: beforeMidnight, todayTokens: 500, monthTokens: 5000,
                                   todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                   fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 1)
        let fiveActive = sum5h.cellDisplay(now: afterMidnight, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveActive.primary == "300 토큰" && fiveActive.secondary == "$0.15" && fiveActive.highlighted)
        let fiveStale = sum5h.cellDisplay(now: beforeMidnight + 3600, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveStale.primary == "—" && fiveStale.secondary == "오래됨" && !fiveStale.highlighted)
        // claudeSubtitle 5h fallback at month-start midnight rollover & fresh 0-day/0-month with 5h calls
        let dec31Late = ISO8601DateFormatter().date(from: "2026-12-31T14:55:00Z")!.timeIntervalSince1970 // Dec 31 23:55 KST
        let jan1Early = ISO8601DateFormatter().date(from: "2026-12-31T15:05:00Z")!.timeIntervalSince1970 // Jan 1 00:05 KST
        let monthRollSum = ServiceSummary(connected: true, at: dec31Late, todayTokens: 500, monthTokens: 5000,
                                          todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                          fiveHourTokens: 400, fiveHourCost: 0.20, fiveHourCalls: 4)
        precondition(monthRollSum.claudeSubtitle(now: jan1Early, calendar: seoulCal) == "최근 5시간 4회")
        precondition(monthRollSum.claudeSubtitle(now: dec31Late + 3600, calendar: seoulCal) == "갱신 필요")
        let freshMonthStart = ServiceSummary(connected: true, at: jan1Early, todayTokens: 0, monthTokens: 0,
                                             todayCost: nil, monthCost: nil, todayCalls: 0, monthCalls: 0, recentModel: "Opus 5.5",
                                             fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 3)
        precondition(freshMonthStart.claudeSubtitle(now: jan1Early + 60, calendar: seoulCal) == "최근 5시간 3회")
        // Session filtering and sorting checks
        let s1 = SessionRecord(id: "claude:a", provider: .claude, projectName: "alpha", model: "Opus 5.5", tokens: 1000, cost: 0.50, calls: 3, lastActiveAt: 1000)
        let s2 = SessionRecord(id: "codex:b", provider: .codex, projectName: "beta", model: "Astra 6.3", tokens: 5000, cost: 2.00, calls: 5, lastActiveAt: 900)
        let s3 = SessionRecord(id: "claude:c", provider: .claude, projectName: "gamma", model: nil, tokens: 9000, cost: nil, calls: 1, lastActiveAt: 1100)
        let allS = [s1, s2, s3]
        precondition(allS.filtered(.all, sortedBy: .recent).map(\.id) == ["claude:c", "claude:a", "codex:b"])
        precondition(allS.filtered(.all, sortedBy: .cost).map(\.id) == ["codex:b", "claude:a", "claude:c"])
        precondition(allS.filtered(.all, sortedBy: .cost, limit: 2).map(\.id) == ["codex:b", "claude:a"])
        precondition(allS.filtered(.claude, sortedBy: .recent).map(\.id) == ["claude:c", "claude:a"])
        precondition(allS.filtered(.codex, sortedBy: .cost).map(\.id) == ["codex:b"])
        precondition(relativeStamp(1000, now: 1030) == "방금" && relativeStamp(1000, now: 1600) == "10분 전" && relativeStamp(1000, now: 8200) == "2시간 전")
        // Dynamic account rows (no empty 6-slot padding) + Claude plan/tier & custom alias checks
        let dynClaude1 = Row(at: 123, short: Limit(left: 75, reset: 500), week: Limit(left: 0, reset: 10_000),
                             claudePlan: "Pro", service: "Claude", sourceLabel: "Claude Code", generation: "g1", code: "A1B2C3")
        let dynClaude2 = Row(at: 123, short: Limit(left: 50, reset: 500), week: nil,
                             claudeTier: "Max5x", service: "Claude", generation: "g2", code: "D4E5F6")
        let dynCodex = Row(at: 123, short: nil, week: Limit(left: 0, reset: 10_000),
                           cliSnapshot: true, codexPlan: "Pro", service: "Codex", slot: 0, generation: "g3", code: "G7H8J9")
        let dynSnap = Snapshot(local: Money(at: 123, day: 1.5, month: 10.0), codex: [dynCodex], rows: [dynClaude1, dynClaude2], sessions: allS)
        precondition(dynSnap.isDynamic && !dynSnap.hasFixedSlots)
        precondition(dynSnap.visibleIndices == [0, 1, 2])
        precondition(dynSnap.service(at: 0) == "Claude" && dynSnap.service(at: 1) == "Claude" && dynSnap.service(at: 2) == "Codex")
        var dynNames = Names()
        dynNames.custom = ["g1": "내클로드"]
        try dynNames.save(directory)
        let loadedDynNames = Names.read(directory)
        precondition(loadedDynNames.title(0, row: dynClaude1) == "내클로드" && loadedDynNames.title(1, row: dynClaude2) == "D4E5F6")
        let dynBoard = Board(snapshot: dynSnap, now: 123, currency: usd, names: loadedDynNames, plans: PlanSettings(), plansReady: true)
        precondition(dynBoard.plan(0) == "Pro" && dynBoard.plan(1) == "Max · 5×" && dynBoard.plan(2) == "Pro")
        // Empty non-TeamAI snapshot must show 0 visible rows (no 6 blank Claude + 1 blank Gemini!)
        let emptySnap = Snapshot(local: Money(at: 123, day: nil, month: nil), codex: [], rows: [])
        precondition(emptySnap.visibleIndices.isEmpty)
        let themeSuiteName = "local.theme." + UUID().uuidString
        let themeSuite = UserDefaults(suiteName: themeSuiteName)!
        defer { themeSuite.removePersistentDomain(forName: themeSuiteName) }
        precondition(ThemeMode.read(from: themeSuite) == .system)
        ThemeMode.dark.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .dark)
        ThemeMode.light.save(to: themeSuite)
        precondition(ThemeMode.read(from: themeSuite) == .light)
        precondition(ServiceBrand.forRowIndex(0) == .claude && ServiceBrand.forRowIndex(6) == .gemini && ServiceBrand.forRowIndex(7) == .codex)
        precondition(ServiceBrand.claude.hex(dark: false) == 0xD97757 && ServiceBrand.claude.hex(dark: true) == 0xE08667)
        precondition(ServiceBrand.codex.hex(dark: false) == 0x10A37F && ServiceBrand.codex.hex(dark: true) == 0x19C37D)
        precondition(ServiceBrand.gemini.hex(dark: false) == 0x4285F4 && ServiceBrand.gemini.hex(dark: true) == 0x60A5FA)
        precondition(ServiceBrand.isCriticalQuota(left: 0) && ServiceBrand.isCriticalQuota(left: 10) && !ServiceBrand.isCriticalQuota(left: 11))
        let darkPalette = ShadcnTheme(isDark: true)
        precondition(darkPalette.mutedHex == 0x18181B && darkPalette.secondaryHex == 0x18181B && darkPalette.borderHex == 0x27272A && darkPalette.mutedHex != darkPalette.borderHex)
    }
}
