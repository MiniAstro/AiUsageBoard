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
                settings.setAlias("Custom", for: "gen1")
                try settings.save(root)
            } else {
                let restored = Names.read(root)
                precondition(restored.custom?["gen1"] == "Custom")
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
        var edit = AccountEdit(generation: "a", alias: "draft")
        precondition(!edit.matches("b") && !edit.matches(nil))
        edit.reset("b", label: "B1A2C3")
        precondition(edit.alias == "B1A2C3" && edit.matches("b"))
        precondition(refreshMessage(success: true, saved: false) == "별칭 저장 실패")
        var gate = DisplayGate()
        precondition(!gate.ready)
        gate.finish(success: true)
        precondition(gate.ready)
        gate.refresh()
        precondition(!gate.ready)
        gate.finish(success: false)
        precondition(!gate.ready)
        gate.finish(success: true)
        precondition(gate.ready)

        let row = Row(at: 123, short: nil, week: nil, service: "Codex", slot: 0, generation: "first", code: "ABC123")
        var gemRow = Row(at: 123, short: Limit(left: 60, reset: 500), week: Limit(left: 40, reset: 10_000),
                         geminiPlan: "AI Pro", service: "Gemini", sourceLabel: "Gemini CLI", generation: "second", code: "XYZ987")
        names.setAlias("내코덱스", for: "first")
        precondition(names.title(0, row: row) == "내코덱스" && names.title(1, row: gemRow) == "XYZ987")
        names.setAlias(nil, for: "first")
        precondition(names.title(0, row: row) == "ABC123")
        names.setAlias("업무", for: "first")
        try names.save(directory)
        let loaded = Names.read(directory)
        precondition(loaded.title(0, row: row) == "업무" && loaded.title(1, row: gemRow) == "XYZ987")

        let summary = Snapshot(local: Money(at: 123, day: nil, month: nil), codex: [row], rows: [])
        var plans = PlanSettings()
        let mixed = Snapshot(local: summary.local, codex: [row], rows: [gemRow])
        var cliRow = row
        cliRow.cliSnapshot = true
        cliRow.codexPlan = "Pro"
        func cliTitle(_ source: Row, at time: Double) -> String {
            let data = Snapshot(local: summary.local, codex: [source], rows: [])
            precondition(data.withoutCLI().codex.isEmpty)
            return Board(snapshot: data, now: time, currency: Currency(rate: nil, requested: false),
                         names: names, plans: plans, plansReady: true).plan(0)
        }
        precondition(cliTitle(cliRow, at: 123) == "Pro")
        precondition(cliTitle(cliRow, at: 1923) == "미확인")
        cliRow.codexPlan = "other"
        precondition(cliTitle(cliRow, at: 123) == "미확인")
        cliRow.codexPlan = nil
        precondition(cliTitle(cliRow, at: 123) == "미확인")
        precondition(mixed.withoutCLI().codex.count == 1)

        // Standalone Gemini row plan detection + durable override
        let gemTarget = mixed.planTarget(0, now: 123, revision: plans.revision)!
        let codexTarget = mixed.planTarget(1, now: 123, revision: plans.revision)!
        precondition(gemTarget.service == "Gemini" && gemTarget.durable)
        precondition(codexTarget.service == "Codex" && codexTarget.durable)
        func title(_ i: Int, _ time: Double = 123) -> String {
            Board(snapshot: mixed, now: time, currency: Currency(rate: nil, requested: false),
                  names: names, plans: plans, plansReady: true).plan(i)
        }
        precondition(title(0) == "AI Pro" && title(1) == "미확인")
        try plans.apply("AI Ultra", to: gemTarget, live: gemTarget, directory: directory)
        try plans.apply("Pro", to: codexTarget, live: codexTarget, directory: directory)
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        precondition(title(1, 1923) == "미확인" && title(0, 122) == "미확인")
        plans.refresh()
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        plans = PlanSettings.read(directory)
        precondition(title(0) == "AI Ultra (직접)" && title(1) == "Pro (직접)")
        let restoredCodex = mixed.planTarget(1, now: 123, revision: plans.revision)!
        let restoredGem = mixed.planTarget(0, now: 123, revision: plans.revision)!
        try plans.apply(nil, to: restoredCodex, live: restoredCodex, directory: directory)
        try plans.apply(nil, to: restoredGem, live: restoredGem, directory: directory)
        plans = PlanSettings.read(directory)
        precondition(title(0) == "AI Pro" && title(1) == "미확인")

        // Conflict / duplicate slot rejected
        gemRow.slot = 0
        let conflict = Snapshot(local: summary.local, codex: [row, gemRow], rows: [])
        precondition(conflict.planTarget(0, now: 123, revision: plans.revision) == nil)
        let switched = Snapshot(local: summary.local, codex: [gemRow], rows: [])
        let next = switched.planTarget(0, now: 123, revision: plans.revision)!
        precondition(plans.choice(next) == nil)
        do { try plans.apply("Plus", to: codexTarget, live: next, directory: directory); preconditionFailure() } catch {}
        do { try plans.apply("Pro", to: gemTarget, live: gemTarget, directory: directory); preconditionFailure() } catch {}

        try plans.addProfile("Claude", reserved: ["ABC123"], directory: directory)
        try plans.addProfile("Gemini", reserved: ["ABC123"], directory: directory)
        let personal = plans.profiles.first { $0.service == "Gemini" }!
        try plans.apply("AI Pro", to: personal, live: personal, directory: directory)
        plans = PlanSettings.read(directory)
        let restored = plans.profiles.first { $0.service == "Gemini" }!
        precondition(plans.choice(restored) == "AI Pro")
        try plans.apply(nil, to: restored, live: restored, directory: directory)
        precondition(plans.choice(restored) == nil)
        try plans.removeProfile(restored, directory: directory)
        precondition(PlanSettings.read(directory).profiles.count == 1)

        let encoded = try JSONEncoder().encode(summary)
        precondition(!encoded.contains(64))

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

        // 0% exhausted quota with future reset must stay visible after 30 minutes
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

        // Currency.toggleForUI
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
        let beforeMidnight = ISO8601DateFormatter().date(from: "2026-12-10T14:55:00Z")!.timeIntervalSince1970
        let afterMidnight = ISO8601DateFormatter().date(from: "2026-12-10T15:05:00Z")!.timeIntervalSince1970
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

        let sum5h = ServiceSummary(connected: true, at: beforeMidnight, todayTokens: 500, monthTokens: 5000,
                                   todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                   fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 1)
        let fiveActive = sum5h.cellDisplay(now: afterMidnight, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveActive.primary == "300 토큰" && fiveActive.secondary == "$0.15" && fiveActive.highlighted)
        let fiveStale = sum5h.cellDisplay(now: beforeMidnight + 3600, window: .fiveHour, currency: usd, calendar: seoulCal)
        precondition(fiveStale.primary == "—" && fiveStale.secondary == "오래됨" && !fiveStale.highlighted)

        let dec31Late = ISO8601DateFormatter().date(from: "2026-12-31T14:55:00Z")!.timeIntervalSince1970
        let jan1Early = ISO8601DateFormatter().date(from: "2026-12-31T15:05:00Z")!.timeIntervalSince1970
        let monthRollSum = ServiceSummary(connected: true, at: dec31Late, todayTokens: 500, monthTokens: 5000,
                                          todayCost: 0.25, monthCost: 2.50, todayCalls: 2, monthCalls: 12, recentModel: "Opus 5.5",
                                          fiveHourTokens: 400, fiveHourCost: 0.20, fiveHourCalls: 4)
        precondition(monthRollSum.claudeSubtitle(now: jan1Early, calendar: seoulCal) == "최근 5시간 4회")
        precondition(monthRollSum.claudeSubtitle(now: dec31Late + 3600, calendar: seoulCal) == "갱신 필요")
        let freshMonthStart = ServiceSummary(connected: true, at: jan1Early, todayTokens: 0, monthTokens: 0,
                                             todayCost: nil, monthCost: nil, todayCalls: 0, monthCalls: 0, recentModel: "Opus 5.5",
                                             fiveHourTokens: 300, fiveHourCost: 0.15, fiveHourCalls: 3)
        precondition(freshMonthStart.claudeSubtitle(now: jan1Early + 60, calendar: seoulCal) == "최근 5시간 3회")

        // Session filtering and sorting checks across Claude, Codex, and Gemini (4 chips)
        precondition(SessionFilter.availableCases == [.all, .claude, .codex, .gemini])
        precondition(SessionProvider.gemini.label == "Gemini" && SessionProvider.gemini.brand == .gemini)
        let s1 = SessionRecord(id: "claude:a", provider: .claude, projectName: "alpha", model: "Opus 5.5", tokens: 1000, cost: 0.50, calls: 3, lastActiveAt: 1000)
        let s2 = SessionRecord(id: "codex:b", provider: .codex, projectName: "beta", model: "Astra 6.3", tokens: 5000, cost: 2.00, calls: 5, lastActiveAt: 900)
        let s3 = SessionRecord(id: "claude:c", provider: .claude, projectName: "gamma", model: nil, tokens: 9000, cost: nil, calls: 1, lastActiveAt: 1100)
        let s4 = SessionRecord(id: "gemini:d", provider: .gemini, projectName: "delta", model: "Gemini 2.5 Pro", tokens: 4000, cost: 1.25, calls: 4, lastActiveAt: 1050)
        let allS = [s1, s2, s3, s4]
        precondition(allS.filtered(.all, sortedBy: .recent).map(\.id) == ["claude:c", "gemini:d", "claude:a", "codex:b"])
        precondition(allS.filtered(.all, sortedBy: .cost).map(\.id) == ["codex:b", "gemini:d", "claude:a", "claude:c"])
        precondition(allS.filtered(.all, sortedBy: .cost, limit: 2).map(\.id) == ["codex:b", "gemini:d"])
        precondition(allS.filtered(.claude, sortedBy: .recent).map(\.id) == ["claude:c", "claude:a"])
        precondition(allS.filtered(.codex, sortedBy: .cost).map(\.id) == ["codex:b"])
        precondition(allS.filtered(.gemini, sortedBy: .recent).map(\.id) == ["gemini:d"])
        precondition(relativeStamp(1000, now: 1030) == "방금" && relativeStamp(1000, now: 1600) == "10분 전" && relativeStamp(1000, now: 8200) == "2시간 전")

        // Standalone 3-provider dynamic rows (Claude + Gemini + Codex, zero blank padding)
        let dynClaude = Row(at: 123, short: Limit(left: 75, reset: 500), week: Limit(left: 0, reset: 10_000),
                            claudePlan: "Pro", service: "Claude", sourceLabel: "Claude Code", generation: "g1", code: "A1B2C3")
        let dynGemini = Row(at: 123, short: Limit(left: 0, reset: 10_000), week: nil,
                            geminiPlan: "AI Pro", service: "Gemini", sourceLabel: "Gemini CLI", generation: "g2", code: "D4E5F6")
        let dynCodex = Row(at: 123, short: nil, week: Limit(left: 0, reset: 10_000),
                           cliSnapshot: true, codexPlan: "Pro", service: "Codex", slot: 0, generation: "g3", code: "G7H8J9")
        let dynSnap = Snapshot(local: Money(at: 123, day: 1.5, month: 10.0), codex: [dynCodex], rows: [dynClaude, dynGemini], sessions: allS)
        precondition(dynSnap.visibleIndices == [0, 1, 2])
        precondition(dynSnap.service(at: 0) == "Claude" && dynSnap.service(at: 1) == "Gemini" && dynSnap.service(at: 2) == "Codex")
        var dynNames = Names()
        dynNames.setAlias("내클로드", for: "g1")
        dynNames.setAlias("내제미나이", for: "g2")
        try dynNames.save(directory)
        let loadedDynNames = Names.read(directory)
        precondition(loadedDynNames.title(0, row: dynClaude) == "내클로드" && loadedDynNames.title(1, row: dynGemini) == "내제미나이")
        let dynBoard = Board(snapshot: dynSnap, now: 123, currency: usd, names: loadedDynNames, plans: PlanSettings(), plansReady: true)
        precondition(dynBoard.plan(0) == "Pro" && dynBoard.plan(1) == "AI Pro" && dynBoard.plan(2) == "Pro")

        // Optional TeamAI dynamic N Claude accounts + unregistered standalone Claude + TeamAI Gemini + Codex CLI
        var mergedRows: [Row?] = []
        for idx in 0..<6 {
            mergedRows.append(Row(
                at: 123,
                short: Limit(left: 70, reset: 500),
                week: Limit(left: idx == 1 ? 0 : 80, reset: 10_000),
                claudeTier: idx == 4 ? "Max" : (idx % 2 == 0 ? "Max5x" : nil), claudePlan: idx % 2 == 0 ? "Max" : "Pro", service: "Claude",
                generation: "team-\(idx)", code: "T\(idx)A2B3"
            ))
        }
        mergedRows.append(Row(
            at: 123, short: nil, week: Limit(left: 0, reset: 10_000),
            claudeTier: "Max", claudePlan: "Max", service: "Claude",
            generation: "team-6", code: "T6A2B3"
        ))
        mergedRows.append(Row(
            at: 123, short: Limit(left: 90, reset: 600), week: Limit(left: 60, reset: 12_000),
            claudePlan: "Pro", service: "Claude", sourceLabel: "Claude Code",
            generation: "solo-7", code: "S7C4D5"
        ))
        mergedRows.append(Row(
            at: 123, short: Limit(left: 85, reset: 700), week: Limit(left: 23, reset: 15_000),
            service: "Gemini", generation: "gem-models", code: "G7E8F9"
        ))
        let mergedSnap = Snapshot(local: Money(at: 123, day: 2.0, month: 20.0), codex: [dynCodex], rows: mergedRows, sessions: allS)
        precondition(mergedSnap.visibleIndices == Array(0..<10))
        for i in 0..<8 { precondition(mergedSnap.service(at: i) == "Claude") }
        precondition(mergedSnap.service(at: 8) == "Gemini" && mergedSnap.service(at: 9) == "Codex")
        var mergedNames = Names()
        mergedNames.setAlias("단독계정", for: "solo-7")
        mergedNames.setAlias("팀제미니", for: "gem-models")
        try mergedNames.save(directory)
        let loadedMergedNames = Names.read(directory)
        precondition(loadedMergedNames.title(7, row: mergedRows[7]) == "단독계정")
        precondition(loadedMergedNames.title(8, row: mergedRows[8]) == "팀제미니")
        let mergedBoard = Board(snapshot: mergedSnap, now: 123, currency: usd, names: loadedMergedNames, plans: PlanSettings(), plansReady: true)
        precondition(mergedBoard.plan(0) == "Max · 5×" && mergedBoard.plan(6) == "Max · 20×"
                     && mergedBoard.plan(7) == "Pro" && mergedBoard.plan(8) == "미확인" && mergedBoard.plan(9) == "Pro")
        precondition(QuotaDisplayState.resolve(limit: mergedRows[6]?.week, at: 123, now: 5_000) == .measured(Limit(left: 0, reset: 10_000)))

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
        precondition(ServiceBrand.forService("Claude") == .claude && ServiceBrand.forService("Gemini") == .gemini && ServiceBrand.forService("Codex") == .codex)
        precondition(ServiceBrand.claude.hex(dark: false) == 0xD97757 && ServiceBrand.claude.hex(dark: true) == 0xE08667)
        precondition(ServiceBrand.codex.hex(dark: false) == 0x10A37F && ServiceBrand.codex.hex(dark: true) == 0x19C37D)
        precondition(ServiceBrand.gemini.hex(dark: false) == 0x4285F4 && ServiceBrand.gemini.hex(dark: true) == 0x60A5FA)
        precondition(ServiceBrand.isCriticalQuota(left: 0) && ServiceBrand.isCriticalQuota(left: 10) && !ServiceBrand.isCriticalQuota(left: 11))
        let darkPalette = ShadcnTheme(isDark: true)
        precondition(darkPalette.mutedHex == 0x18181B && darkPalette.secondaryHex == 0x18181B && darkPalette.borderHex == 0x27272A && darkPalette.mutedHex != darkPalette.borderHex)
    }
}
